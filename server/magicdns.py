#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Nome do PC no MagicDNS do Tailscale (opcional).

O Tailscale da' a cada aparelho um nome DNS estavel
(`<maquina>.<tailnet>.ts.net`) que resolve de qualquer rede, sem depender do
IP `100.x.y.z` mudar. O servidor le esse nome uma vez (`tailscale status
--json`) e anuncia no `SCREEN`; o app guarda e oferece o nome para conectar
com um toque.

Tudo aqui e' best-effort: sem Tailscale, sem CLI, sem JSON ou com timeout,
`detect()` devolve "" e o servidor segue exatamente como antes.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

# O instalador oficial nao poe o CLI no PATH em todas as versoes.
CANDIDATOS = (
    "tailscale",
    r"C:\Program Files\Tailscale\tailscale.exe",
    r"C:\Program Files (x86)\Tailscale\tailscale.exe",
)

TIMEOUT_S = 2.0

_cache: str | None = None


def parse_name(texto: str) -> str:
    """Extrai `Self.DNSName` do JSON do `tailscale status` ("" se nao houver)."""
    try:
        dados = json.loads(texto)
    except (ValueError, TypeError):
        return ""
    if not isinstance(dados, dict):
        return ""
    self_info = dados.get("Self")
    if not isinstance(self_info, dict):
        return ""
    nome = self_info.get("DNSName")
    if not isinstance(nome, str):
        return ""
    nome = nome.strip().rstrip(".")
    if not nome or len(nome) > 253 or " " in nome:
        return ""
    return nome


def _roda(comando: str) -> str:
    try:
        saida = subprocess.run(
            [comando, "status", "--json"],
            capture_output=True,
            timeout=TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if saida.returncode != 0:
        return ""
    try:
        return saida.stdout.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - decodificar nunca derruba o boot
        return ""


def detect(runner=_roda) -> str:
    """Nome MagicDNS do PC, ou "" (resultado fica em cache, inclusive o vazio)."""
    global _cache
    if _cache is not None:
        return _cache
    for comando in CANDIDATOS:
        if comando.endswith(".exe") and not Path(comando).exists():
            continue
        try:
            saida = runner(comando)
        except Exception:  # noqa: BLE001 - consulta e' best-effort
            continue
        nome = parse_name(saida)
        if nome:
            _cache = nome
            return nome
    _cache = ""
    return ""


def reset_cache() -> None:
    """So' para os testes: esquece o resultado anterior."""
    global _cache
    _cache = None
