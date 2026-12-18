#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes do nome MagicDNS do Tailscale, sem chamar o CLI de verdade.

Uso:  .venv\\Scripts\\python.exe test_magicdns.py
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import magicdns
import server

falhas = 0


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


def status_json(nome: object) -> str:
    return json.dumps({"Self": {"DNSName": nome, "OS": "windows"}, "Peer": []})


def testa_parse() -> None:
    print("1) leitura do JSON do `tailscale status`")
    check(
        "nome do proprio PC",
        magicdns.parse_name(status_json("meu-pc.tail1a2b.ts.net."))
        == "meu-pc.tail1a2b.ts.net",
    )
    check(
        "ponto final e' removido",
        magicdns.parse_name(status_json("pc.cauda.ts.net.")).endswith("ts.net"),
    )
    check(
        "espacos em volta sao ignorados",
        magicdns.parse_name(status_json("  pc.cauda.ts.net  "))
        == "pc.cauda.ts.net",
    )
    check("sem Self", magicdns.parse_name('{"Peer": []}') == "")
    check("Self nao e' objeto", magicdns.parse_name('{"Self": "x"}') == "")
    check(
        "DNSName nao e' texto",
        magicdns.parse_name('{"Self": {"DNSName": 42}}') == "",
    )
    check("DNSName vazio", magicdns.parse_name(status_json("")) == "")
    check("DNSName so' com ponto", magicdns.parse_name(status_json(".")) == "")
    check("nome com espaco no meio", magicdns.parse_name(status_json("meu pc.ts.net")) == "")
    check("nome longo demais", magicdns.parse_name(status_json("a" * 250 + ".ts.net")) == "")
    check("JSON invalido", magicdns.parse_name("{nao e' json") == "")
    check("JSON que nao e' objeto", magicdns.parse_name("[1, 2, 3]") == "")
    check("texto vazio", magicdns.parse_name("") == "")
    check("None", magicdns.parse_name(None) == "")  # type: ignore[arg-type]
    check(
        "nome no limite de 253",
        magicdns.parse_name(status_json("a" * 249 + ".net")) == "a" * 249 + ".net",
    )


def testa_detect() -> None:
    print("2) deteccao com cache")
    magicdns.reset_cache()
    chamadas: list[str] = []

    def bom(comando: str) -> str:
        chamadas.append(comando)
        return status_json("pc.cauda.ts.net.")

    check("detect devolve o nome", magicdns.detect(bom) == "pc.cauda.ts.net")
    check("consulta o CLI uma vez", len(chamadas) == 1)
    check("cache evita nova consulta", magicdns.detect(bom) == "pc.cauda.ts.net")
    check("nenhuma chamada extra", len(chamadas) == 1)

    magicdns.reset_cache()
    magicdns.detect(bom)
    check("reset_cache consulta de novo", len(chamadas) == 2)

    magicdns.reset_cache()
    ruins: list[str] = []

    def ruim(comando: str) -> str:
        ruins.append(comando)
        return ""

    check("sem Tailscale devolve vazio", magicdns.detect(ruim) == "")
    check("vazio tambem fica em cache", magicdns.detect(ruim) == "")
    existentes = [
        c
        for c in magicdns.CANDIDATOS
        if not (c.endswith(".exe") and not Path(c).exists())
    ]
    check(
        "vazio nao martela o CLI a cada SCREEN",
        len(ruins) == len(existentes),
    )

    magicdns.reset_cache()

    def explode(comando: str) -> str:
        raise OSError("sem permissao")

    check("runner com erro devolve vazio", magicdns.detect(explode) == "")

    magicdns.reset_cache()

    def lixo(comando: str) -> str:
        return "{lixo"

    check("saida invalida devolve vazio", magicdns.detect(lixo) == "")
    magicdns.reset_cache()


def testa_roda() -> None:
    print("3) execucao do CLI (sem depender do Tailscale instalado)")
    check(
        "binario inexistente devolve vazio",
        magicdns._roda("poltergeist-binario-que-nao-existe") == "",
    )
    check(
        "codigo de saida diferente de 0 devolve vazio",
        magicdns._roda(sys.executable) == "",
    )
    ok = subprocess.CompletedProcess(
        args=[], returncode=0, stdout=status_json("pc.cauda.ts.net").encode(), stderr=b""
    )
    with mock.patch.object(magicdns.subprocess, "run", return_value=ok):
        saida = magicdns._roda("tailscale")
    check("stdout e' decodificado", "pc.cauda.ts.net" in saida)
    check("parse_name aceita a saida", magicdns.parse_name(saida) == "pc.cauda.ts.net")

    erro = subprocess.CompletedProcess(args=[], returncode=1, stdout=b"", stderr=b"x")
    with mock.patch.object(magicdns.subprocess, "run", return_value=erro):
        check("erro do CLI vira vazio", magicdns._roda("tailscale") == "")

    with mock.patch.object(magicdns.subprocess, "run", side_effect=OSError("boom")):
        check("falha ao executar vira vazio", magicdns._roda("tailscale") == "")
    with mock.patch.object(
        magicdns.subprocess, "run", side_effect=subprocess.TimeoutExpired("tailscale", 2)
    ):
        check("timeout vira vazio", magicdns._roda("tailscale") == "")


class FakeServer:
    """So' o que `_detect_dns` e `_screen_payload` usam."""

    def __init__(self, dns: str = "") -> None:
        self.dns_name = dns
        self.tls_enabled = True
        self.encoder = "nvenc"
        self.secure = None

        class Files:
            @staticmethod
            def pending_count(ip: str) -> int:
                return 0

        self.files = Files()

    @staticmethod
    def _data_saver_ok(session: object) -> bool:
        return False

    @staticmethod
    def _target_size(session: object, mon: dict) -> tuple[int, int]:
        return (640, 360)


def testa_servidor() -> None:
    print("4) integracao com o servidor")
    with mock.patch.object(magicdns, "detect", return_value="pc.cauda.ts.net"):
        check(
            "_detect_dns devolve o nome",
            server.Server._detect_dns(FakeServer()) == "pc.cauda.ts.net",
        )
    with mock.patch.object(magicdns, "detect", side_effect=OSError("sem CLI")):
        check(
            "_detect_dns e' tolerante a falha",
            server.Server._detect_dns(FakeServer()) == "",
        )
    with mock.patch.object(magicdns, "detect", return_value=""):
        check(
            "sem Tailscale o servidor segue vazio",
            server.Server._detect_dns(FakeServer()) == "",
        )

    print("5) anuncio no SCREEN")
    session = server.Session()
    session.monitor = 1
    monitors = [{"width": 1920, "height": 1080}]
    original_clip = server.clipboard.available
    server.clipboard.available = lambda: True  # type: ignore[assignment]
    try:
        com = server.Server._screen_payload(FakeServer("pc.cauda.ts.net"), session, monitors)
        sem = server.Server._screen_payload(FakeServer(""), session, monitors)
    finally:
        server.clipboard.available = original_clip  # type: ignore[assignment]
    check("payload traz o nome quando existe", com.get("dns") == "pc.cauda.ts.net")
    check("sem nome a chave nem aparece", "dns" not in sem)
    check("automatico tambem leva o nome", "dns" in dict(com, auto=True))


def main() -> int:
    print("Testes do MagicDNS (Tailscale)")
    testa_parse()
    testa_detect()
    testa_roda()
    testa_servidor()
    print()
    if falhas:
        print(f"{falhas} verificacao(oes) falharam")
        return 1
    print("todas as verificacoes passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
