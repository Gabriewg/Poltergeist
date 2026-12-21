#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes do servico (Fases 1 e 2) sem admin e sem instalar nada.

Cobre o que da' para testar de forma segura no CI: enquadramento, protocolo,
SDDL, identidade, configuracao, maquina de estados do broker, gate do
`consent.exe` do agente (com backend falso) e um round-trip real no named pipe
com o SID do usuario atual.

Uso:  .venv\\Scripts\\python.exe test_service.py
"""

from __future__ import annotations

import os
import queue
import sys
import tempfile
import threading
import time
from pathlib import Path

from service import (
    acl,
    agent,
    broker,
    config,
    desktop,
    framing,
    identity,
    pipe,
    protocol,
    uia,
    winsvc,
)
from service import client as service_client

FALHAS = 0


def check(nome: str, condicao: bool, detalhe: str = "") -> None:
    global FALHAS
    marca = "OK" if condicao else "FALHOU"
    extra = f" {detalhe}" if detalhe and not condicao else ""
    print(f"  [{marca}] {nome}{extra}")
    if not condicao:
        FALHAS += 1


def espera_erro(funcao, *args, **kwargs) -> bool:
    try:
        funcao(*args, **kwargs)
    except (ValueError, OSError):
        return True
    return False


# ------------------------------------------------------------------ framing


def testes_framing() -> None:
    print("1) enquadramento")
    for tipo in (framing.HELLO, framing.PING, framing.ERROR):
        bruto = framing.pack(tipo, b'{"x":1}')
        check(f"ida e volta {tipo:#x}", framing.unpack(bruto) == (tipo, b'{"x":1}'))
    check(
        "limite de controle",
        espera_erro(framing.pack, framing.HELLO, b"x" * framing.MAX_CONTROL),
    )
    check("tipo desconhecido", espera_erro(framing.pack, 0x99))
    check("payload nao-bytes", espera_erro(framing.pack, framing.PING, "texto"))
    bruto = framing.pack(framing.PING, b"{}")
    check("truncado", espera_erro(framing.unpack, bruto[:-1]))
    check("cabecalho zero", espera_erro(framing.unpack, b"\x00\x00\x00\x00x"))
    check(
        "cabecalho gigante",
        espera_erro(framing.unpack, b"\x7f\xff\xff\xff" + b"x" * 8),
    )
    check(
        "tamanho acima de max_size",
        espera_erro(framing.unpack, framing.pack(framing.PING, b"x" * 100), max_size=50),
    )


# ----------------------------------------------------------------- protocolo


def testes_protocolo() -> None:
    print("2) protocolo")
    nonce = "n" * 32
    payload = protocol.hello(1234, 1, nonce, {"x": True})
    dados = protocol.parse_hello(payload, expected_session=1)
    check("HELLO valido", dados["pid"] == 1234 and dados["session"] == 1)
    check("HELLO sem versao", espera_erro(protocol.parse_hello, b'{"pid":1}'))
    check("HELLO versao errada", espera_erro(protocol.parse_hello, b'{"v":2,"pid":1,"session":1,"nonce":"' + nonce.encode() + b'"}'))
    check("HELLO sessao errada", espera_erro(protocol.parse_hello, payload, expected_session=2))
    check("HELLO nonce curto", espera_erro(protocol.parse_hello, b'{"v":1,"pid":1,"session":1,"nonce":"curto"}'))
    check("HELLO json invalido", espera_erro(protocol.parse_hello, b"nao json"))
    check("HELLO lista", espera_erro(protocol.parse_hello, b"[]"))
    ok = protocol.hello_ok(3, "Default", {"capture": False})
    dados_ok = protocol.parse_hello_ok(ok)
    check("HELLO_OK", dados_ok["session"] == 3 and dados_ok["caps"]["capture"] is False)
    check("HELLO_OK errado", espera_erro(protocol.parse_hello_ok, b'{"v":1}'))
    erro = protocol.parse_error(protocol.error("x", "y"))
    check("ERROR", erro == {"code": "x", "msg": "y"})
    check("PING", protocol.parse_ping(protocol.ping(7))["ts"] == 7)

    # Fase 2: CAPTURE, DESKTOP_INFO, FRAME e INPUT.
    pedido = protocol.parse_capture(protocol.capture(9999, 300, 99))
    check(
        "CAPTURE limitado",
        pedido["max_w"] == protocol.CAPTURE_MAX_WIDTH
        and pedido["quality"] == 95
        and pedido["fps"] == 15,
    )
    check("CAPTURE invalido", espera_erro(protocol.parse_capture, b'{"max_w":1}'))
    info = protocol.parse_desktop_info(
        protocol.desktop_info("Winlogon", secure=True, uac=True, elevated=False)
    )
    check("DESKTOP_INFO", info["uac"] and info["secure"] and not info["elevated"])
    check(
        "DESKTOP_INFO booleano invalido",
        espera_erro(
            protocol.parse_desktop_info,
            b'{"name":"Default","secure":1,"uac":false,"elevated":false}',
        ),
    )
    cabecalho = protocol.frame_header(7, 2, 2, 123)
    quadro = protocol.parse_frame(cabecalho + bytes(range(16)))
    check(
        "FRAME ida e volta",
        quadro["seq"] == 7
        and (quadro["w"], quadro["h"]) == (2, 2)
        and len(quadro["data"]) == 16,
    )
    check("FRAME truncado", espera_erro(protocol.parse_frame, cabecalho + b"\x00" * 15))
    check(
        "FRAME dimensoes erradas",
        espera_erro(protocol.frame_header, 1, 0, 2),
    )
    evento = protocol.parse_input(
        protocol.input_event({"t": "m", "x": 0.25, "y": 1.0})
    )
    check("INPUT mouse", evento["t"] == "m" and evento["x"] == 0.25)
    tecla = protocol.parse_input(
        protocol.input_event({"t": "k", "key": "Enter", "mods": ["ctrl"]})
    )
    check("INPUT tecla", tecla["key"] == "enter" and tecla["mods"] == ["ctrl"])
    presa = protocol.parse_input(
        protocol.input_event({"t": "kh", "key": "W", "down": True})
    )
    check("INPUT tecla presa", presa["key"] == "w" and presa["down"] is True)
    solta = protocol.parse_input(
        protocol.input_event({"t": "kh", "key": "space", "down": False})
    )
    check("INPUT tecla solta", solta["key"] == "space" and solta["down"] is False)
    check(
        "INPUT tecla presa invalida",
        espera_erro(
            protocol.parse_input,
            protocol.input_event({"t": "kh", "key": "naoexiste", "down": True}),
        ),
    )
    check(
        "INPUT coordenada fora da faixa",
        espera_erro(
            protocol.parse_input, protocol.input_event({"t": "m", "x": 1.5, "y": 0})
        ),
    )
    check(
        "INPUT botao desconhecido",
        espera_erro(
            protocol.parse_input,
            protocol.input_event({"t": "b", "btn": "x", "down": True}),
        ),
    )
    check(
        "INPUT texto grande",
        espera_erro(
            protocol.parse_input,
            protocol.input_event({"t": "kt", "text": "x" * 513}),
        ),
    )
    ack = protocol.parse_input_ack(protocol.input_ack(False, "denied"))
    check("INPUT_ACK", ack == {"ok": False, "code": "denied"})

    # Fase 4: detalhes do UAC (programa/editor/botoes) e decisao semantica.
    detalhe = protocol.parse_uac_info(
        protocol.uac_info(
            token="a" * 16,
            pid=123,
            title="Controle de Conta de Usuario",
            program="Windows Command Processor",
            publisher="Microsoft Windows",
            path=r"C:\Windows\System32\cmd.exe",
            texts=["Você deseja permitir?", "Windows Command Processor"],
            buttons=[{"name": "Sim", "id": "YesButton"}, {"name": "Não", "id": "NoButton"}],
            can_decide=True,
            approve="Sim",
            deny="Não",
            expires_in=58,
        )
    )
    check(
        "UAC_INFO ida e volta",
        detalhe["program"] == "Windows Command Processor"
        and detalhe["can_decide"]
        and detalhe["buttons"][1]["name"] == "Não"
        and detalhe["expires_in"] == 58,
    )
    check("UAC_INFO token curto", espera_erro(protocol.parse_uac_info, b'{"token":"x"}'))
    check(
        "UAC_INFO lista invalida",
        espera_erro(
            protocol.parse_uac_info,
            protocol.uac_info(token="b" * 16).replace(b'"texts":[]', b'"texts":[1]'),
        ),
    )
    decisao = protocol.parse_uac_decide(protocol.uac_decide(True, "a" * 16))
    check("UAC_DECIDE ida e volta", decisao["approve"] and decisao["token"] == "a" * 16)
    resultado = protocol.parse_uac_result(protocol.uac_result(False, "uac_changed", "outro"))
    check("UAC_RESULT", resultado == {"ok": False, "code": "uac_changed", "msg": "outro"})
    caps = protocol.parse_caps(
        protocol.caps(
            {
                "capture": True,
                "input": True,
                "elevated": True,
                "uac": True,
                "phase": 3,
            }
        )
    )
    check(
        "CAPS ida e volta",
        caps["uac"] and caps["elevated"] and caps["phase"] == 3,
    )
    check(
        "CAPS booleano invalido",
        espera_erro(protocol.parse_caps, b'{"capture":1}'),
    )


# ----------------------------------------------------------------------- ACL


def testes_acl() -> None:
    print("3) ACL/SDDL")
    sid = "S-1-5-21-1111-2222-3333-1001"
    sddl = acl.build_sddl(sid)
    check("dono SYSTEM", sddl.startswith("O:SYG:SY"))
    check("usuario na DACL", sid in sddl)
    check("SY e BA na DACL", "(A;;GA;;;SY)" in sddl and "(A;;GA;;;BA)" in sddl)
    check("validate_sddl aceita", acl.validate_sddl(sddl) == sddl)
    check("recusa Everyone", espera_erro(acl.build_sddl, "S-1-1-0"))
    check(
        "recusa Authenticated Users na SDDL",
        espera_erro(acl.validate_sddl, sddl.replace("(A;;GA;;;BA)", "(A;;GA;;;AU)")),
    )
    check(
        "recusa sem SID de usuario",
        espera_erro(
            acl.validate_sddl,
            "O:SYG:SYD:P(A;;GA;;;SY)(A;;GA;;;BA)",
        ),
    )
    check("SID invalido", espera_erro(acl.validate_sid, "S-1-"))
    dono_usuario = acl.build_sddl(sid, owner=sid)
    check("dono alternativo (teste)", acl.validate_sddl(dono_usuario) == dono_usuario)
    sistema = acl.build_system_sddl()
    check(
        "SDDL do agente (SY/BA)",
        acl.validate_sddl(sistema, require_user=False) == sistema,
    )
    check(
        "SDDL do agente exige require_user=False",
        espera_erro(acl.validate_sddl, sistema),
    )
    for nome, sddl in (
        ("pasta instalada", winsvc.INSTALL_DIR_SDDL),
        ("binarios instalados", winsvc.INSTALL_FILE_SDDL),
        ("manifesto", winsvc.MANIFEST_SDDL),
    ):
        check(
            f"{nome}: leitura/execucao para Users",
            "BU" in sddl and acl.validate_sddl(sddl, require_user=False) == sddl,
        )
    check(
        "pasta de dados: Administradores herdam escrita",
        "(A;OICI;GA;;;BA)" in config._DIR_SDDL
        and acl.validate_sddl(config._DIR_SDDL, require_user=False) == config._DIR_SDDL,
    )
    # O app sem elevacao precisa consultar o processo do broker (imagem/hash).
    acl.allow_process_query(acl.current_sid())
    check(
        "processo do broker consultavel apos allow_process_query",
        identity.process_image(os.getpid()).casefold().endswith(".exe"),
    )


# ----------------------------------------------------------------- identidade


def testes_identidade() -> None:
    print("4) identidade")
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp) / "Poltergeist"
        raiz.mkdir()
        exe = raiz / "Poltergeist.exe"
        exe.write_bytes(b"conteudo de teste")
        digest = identity.file_sha256(str(exe))
        check("sha256 estavel", digest == identity.file_sha256(str(exe)))
        check("is_under positivo", identity.is_under(str(exe), str(raiz)))
        check("is_under negativo", not identity.is_under(r"C:\Windows\System32\cmd.exe", str(raiz)))
        check("caminho relativo", espera_erro(identity.normalize_path, "Poltergeist.exe"))
        quem = identity.Identity(
            pid=1, session=2, sid="S-1-5-21-1-2-3-1001", image=str(exe), sha256=digest
        )
        check(
            "identidade valida",
            identity.validate_identity(
                quem,
                expected_sid="S-1-5-21-1-2-3-1001",
                expected_session=2,
                allowed_dir=str(raiz),
                expected_sha256=digest,
            )
            is quem,
        )
        for rotulo, campos in (
            ("sessao", {"expected_session": 3}),
            ("sid", {"expected_sid": "S-1-5-21-1-2-3-2002"}),
            ("pasta", {"allowed_dir": str(Path(tmp) / "Outra")}),
            ("nome", {"allowed_name": "Outro.exe"}),
            ("hash", {"expected_sha256": "0" * 64}),
        ):
            kwargs = {
                "expected_sid": "S-1-5-21-1-2-3-1001",
                "expected_session": 2,
                "allowed_dir": str(raiz),
            }
            kwargs.update(campos)
            check(f"recusa {rotulo}", espera_erro(identity.validate_identity, quem, **kwargs))

        from service import client as service_client

        servidor = identity.Identity(
            pid=99, session=0, sid="S-1-5-18", image=str(exe), sha256=digest
        )
        check(
            "servidor SYSTEM valido",
            service_client.verify_server(
                servidor, allowed_dir=str(raiz), allowed_name="Poltergeist.exe"
            )
            is servidor,
        )
        intruso = identity.Identity(
            pid=99, session=0, sid="S-1-5-21-1-2-3-1001", image=str(exe), sha256=digest
        )
        check(
            "servidor nao-SYSTEM recusado",
            espera_erro(
                service_client.verify_server,
                intruso,
                allowed_dir=str(raiz),
                allowed_name="Poltergeist.exe",
            ),
        )


# ---------------------------------------------------------------- configuracao


def testes_config() -> None:
    print("5) configuracao")
    cfg = config.ServiceConfig()
    check("padrao desligado", not cfg.enabled and not cfg.uac and not cfg.elevated)
    check(
        "caps desligadas",
        all(
            v is False
            for k, v in cfg.capabilities().items()
            if k not in ("phase", "idle_minutes")
        ),
    )
    so_captura = config.ServiceConfig(enabled=True).capabilities()
    check(
        "ligado: so' captura",
        so_captura["capture"] is True
        and so_captura["input"] is False
        and so_captura["elevated"] is False
        and so_captura["uac"] is False
        and so_captura["phase"] == 3,
    )
    elevado = config.ServiceConfig(enabled=True, elevated=True).capabilities()
    check(
        "elevado: entrada em janela elevada",
        elevado["capture"] is True
        and elevado["input"] is True
        and elevado["elevated"] is True
        and elevado["uac"] is False,
    )
    uac_desligado = config.ServiceConfig(enabled=False, uac=True).capabilities()
    check(
        "UAC sem enabled nao liga nada",
        not any(
            v for k, v in uac_desligado.items() if k not in ("phase", "idle_minutes")
        ),
    )
    uac_travado = config.ServiceConfig(enabled=True, uac=True).capabilities()
    check(
        "UAC exige o interruptor elevado",
        uac_travado["uac"] is False and uac_travado["input"] is False,
    )
    uac_ligado = config.ServiceConfig(
        enabled=True, elevated=True, uac=True
    ).capabilities()
    check(
        "UAC liberado na fase 3",
        uac_ligado["uac"] is True
        and uac_ligado["input"] is True
        and uac_ligado["phase"] == 3,
    )
    with tempfile.TemporaryDirectory() as tmp:
        destino = Path(tmp) / "service.json"
        check("ausente = padrao", config.load(destino) == config.ServiceConfig())
        destino.write_text("{ nao json", encoding="utf-8")
        check("corrompido = padrao", config.load(destino) == config.ServiceConfig())
        destino.write_text('{"schema":1,"enabled":true,"uac":true}', encoding="utf-8")
        lido = config.load(destino)
        check("le ligado", lido.enabled and lido.uac)
        destino.write_text('{"schema":2,"enabled":true}', encoding="utf-8")
        check("schema desconhecido = padrao", config.load(destino) == config.ServiceConfig())
        saida = config.save(config.ServiceConfig(enabled=True, elevated=True), destino)
        check("grava", saida.exists() and config.load(destino).elevated)

    # Hardening: desligamento automatico por ociosidade.
    cfg_idle = config.ServiceConfig(enabled=True, idle_minutes=15)
    check("idle nas capacidades", cfg_idle.capabilities()["idle_minutes"] == 15)
    with tempfile.TemporaryDirectory() as tmp:
        destino = Path(tmp) / "service.json"
        destino.write_text(
            '{"schema":1,"enabled":true,"idle_minutes":45}', encoding="utf-8"
        )
        check("le idle", config.load(destino).idle_minutes == 45)
        destino.write_text(
            '{"schema":1,"enabled":true,"idle_minutes":"45"}', encoding="utf-8"
        )
        check("idle invalido = 0", config.load(destino).idle_minutes == 0)
        destino.write_text(
            '{"schema":1,"enabled":true,"idle_minutes":99999}', encoding="utf-8"
        )
        check(
            "idle limitado ao teto",
            config.load(destino).idle_minutes == config.IDLE_MAX_MINUTES,
        )


# ------------------------------------------------------------- maquina de estados


class FakeAgent:
    """Agente de mentira: devolve uma resposta fixa e registra os pedidos."""

    def __init__(self, resposta: tuple[int, bytes]) -> None:
        self.resposta = resposta
        self.pedidos: list[tuple[int, bytes]] = []
        self.fechado = False

    def request(self, mtype: int, payload: bytes) -> tuple[int, bytes]:
        self.pedidos.append((mtype, payload))
        return self.resposta

    def close(self) -> None:
        self.fechado = True


def testes_broker() -> None:
    print("6) broker (maquina de estados)")
    cfg = config.ServiceConfig(enabled=True)
    sessao = broker.BrokerSession(cfg, session=4)
    mtype, payload = sessao.handle(
        framing.HELLO, protocol.hello(os.getpid(), 4, "n" * 32)
    )
    check("HELLO -> HELLO_OK", mtype == framing.HELLO_OK)
    caps = protocol.parse_hello_ok(payload)["caps"]
    check(
        "caps do modo so' captura",
        caps["capture"] is True
        and caps["uac"] is False
        and caps["elevated"] is False,
    )
    mtype, payload = sessao.handle(framing.CAPS, b"{}")
    caps = protocol.parse_caps(payload)
    check(
        "CAPS sem criar agente",
        mtype == framing.CAPS and caps["phase"] == 3 and caps["uac"] is False,
    )
    mtype, payload = sessao.handle(framing.PING, protocol.ping(9))
    check("PING -> PONG", mtype == framing.PONG and protocol.parse_ping(payload)["ts"] == 9)
    for tipo in (framing.CAPTURE, framing.INPUT, framing.DESKTOP):
        mtype, payload = sessao.handle(tipo, b"{}")
        check(
            f"{tipo:#x} sem agente",
            mtype == framing.ERROR
            and protocol.parse_error(payload)["code"] == "unavailable",
        )
    mtype, payload = sessao.handle(0x99 if 0x99 in framing.KNOWN_TYPES else framing.FRAME, b"")
    check("tipo nao permitido", mtype == framing.ERROR)
    check("STOP encerra", sessao.handle(framing.STOP, b"{}") is None and sessao.closed)

    # Ponte para o agente: o broker so' repassa, sem reinterpretar o payload.
    resposta = (framing.DESKTOP_INFO, protocol.desktop_info(
        "Winlogon", secure=True, uac=True, elevated=False
    ))
    falso = FakeAgent(resposta)
    ponte = broker.BrokerSession(cfg, session=4, agent=falso)  # type: ignore[arg-type]
    ponte.handle(framing.HELLO, protocol.hello(os.getpid(), 4, "n" * 32))
    mtype, payload = ponte.handle(framing.DESKTOP, b"{}")
    check(
        "DESKTOP repassado",
        (mtype, payload) == resposta and falso.pedidos[0][0] == framing.DESKTOP,
    )
    ponte.handle(framing.STOP, b"{}")
    check("STOP fecha o agente", falso.fechado)

    # UAC_INFO/UAC_DECIDE tambem passam pelo broker (o agente decide no fim).
    resposta_uac = (framing.UAC_INFO, protocol.uac_info(token="z" * 16, can_decide=True))
    falso_uac = FakeAgent(resposta_uac)
    ponte_uac = broker.BrokerSession(
        config.ServiceConfig(enabled=True, elevated=True, uac=True),
        session=4,
        agent=falso_uac,  # type: ignore[arg-type]
    )
    ponte_uac.handle(framing.HELLO, protocol.hello(os.getpid(), 4, "n" * 32))
    mtype, payload = ponte_uac.handle(framing.UAC_INFO, b"{}")
    check(
        "UAC_INFO repassado",
        mtype == framing.UAC_INFO
        and protocol.parse_uac_info(payload)["token"] == "z" * 16
        and falso_uac.pedidos[0][0] == framing.UAC_INFO,
    )
    ponte_uac.handle(framing.UAC_DECIDE, protocol.uac_decide(True, "z" * 16))
    check("UAC_DECIDE repassado", falso_uac.pedidos[-1][0] == framing.UAC_DECIDE)
    # Sem o interruptor uac o broker recusa a decisao sem incomodar o agente.
    sem_uac = broker.BrokerSession(
        config.ServiceConfig(enabled=True, elevated=True),
        session=4,
        agent=falso_uac,  # type: ignore[arg-type]
    )
    sem_uac.handle(framing.HELLO, protocol.hello(os.getpid(), 4, "n" * 32))
    mtype, payload = sem_uac.handle(
        framing.UAC_DECIDE, protocol.uac_decide(True, "z" * 16)
    )
    check(
        "broker recusa decisao sem uac",
        mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "denied",
    )

    # Desligado: nem com agente o broker aceita captura/entrada.
    desligado = broker.BrokerSession(config.ServiceConfig(), session=4, agent=falso)
    desligado.handle(framing.HELLO, protocol.hello(os.getpid(), 4, "n" * 32))
    mtype, payload = desligado.handle(framing.CAPTURE, b"{}")
    check(
        "CAPTURE recusado com modo desligado",
        mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "disabled",
    )

    nova = broker.BrokerSession(cfg, session=4)
    mtype, payload = nova.handle(framing.PING, protocol.ping(1))
    check("exige HELLO", mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "hello_required")
    errada = broker.BrokerSession(cfg, session=4)
    mtype, payload = errada.handle(framing.HELLO, protocol.hello(1, 5, "n" * 32))
    check("recusa outra sessao", mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "bad_session")


# ------------------------------------------------------------- agente (fase 2)


class FakeDesktop:
    """Backend do agente sem Windows: estado fixo, captura e entrada falsas."""

    def __init__(
        self,
        estado: dict,
        quadro: tuple[bytes, int, int] | None = None,
        *,
        uac: dict | None = None,
    ) -> None:
        self.estado = dict(estado)
        self.quadro = quadro or (bytes(range(16)), 2, 2)
        self.capturas = 0
        self.eventos: list[dict] = []
        self.fechado = False
        self.decisoes: list[tuple[str, bool]] = []
        self.uac = dict(
            uac
            or {
                "token": "t" * 16,
                "pid": 99,
                "title": "Controle de Conta de Usuário",
                "program": "Windows Command Processor",
                "publisher": "Microsoft Windows",
                "path": r"C:\Windows\System32\cmd.exe",
                "texts": ["Você deseja permitir que este aplicativo faça alterações?"],
                "buttons": [
                    {"name": "Sim", "id": "YesButton"},
                    {"name": "Não", "id": "NoButton"},
                ],
                "can_decide": True,
                "approve": "Sim",
                "deny": "Não",
                "expires_in": 60,
                "reason": "",
            }
        )

    def state(self) -> dict:
        return dict(self.estado)

    def capture(self, max_width: int) -> tuple[bytes, int, int]:
        self.capturas += 1
        return self.quadro

    def inject(self, evento: dict) -> None:
        self.eventos.append(evento)

    def uac_info(self) -> dict:
        return dict(self.uac)

    def uac_decide(self, token: str, approve: bool) -> dict:
        if token != self.uac.get("token"):
            raise desktop.DesktopError("uac_changed", "outro pedido de UAC esta' aberto")
        self.decisoes.append((token, approve))
        return {
            "ok": True,
            "approve": approve,
            "button": "Sim" if approve else "Não",
            "program": self.uac.get("program", ""),
            "publisher": self.uac.get("publisher", ""),
            "pid": self.uac.get("pid", 0),
        }

    def close(self) -> None:
        self.fechado = True


ESTADO_UAC = {"name": "Winlogon", "secure": True, "uac": True, "elevated": False}
ESTADO_LOGIN = {"name": "Winlogon", "secure": True, "uac": False, "elevated": False}
ESTADO_ELEVADO = {"name": "Default", "secure": False, "uac": False, "elevated": True}
ESTADO_NORMAL = {"name": "Default", "secure": False, "uac": False, "elevated": False}


def testes_agente() -> None:
    print("7) agente e gate do consent.exe")
    uac = desktop.classify("Winlogon", r"C:\Windows\System32\consent.exe", False)
    check("classify UAC", uac["secure"] and uac["uac"] and not uac["elevated"])
    login = desktop.classify("Winlogon", r"C:\Windows\System32\LogonUI.exe", True)
    check(
        "classify login (nunca UAC)",
        login["secure"] and not login["uac"] and not login["elevated"],
    )
    normal = desktop.classify("Default", r"C:\Windows\explorer.exe", True)
    check("classify janela elevada", normal["elevated"] and not normal["secure"])
    check(
        "classify Default comum",
        desktop.classify("Default", r"C:\Windows\explorer.exe", False)
        == {"secure": False, "uac": False, "elevated": False},
    )

    # UAC: captura liberada, entrada NAO (fase 2, interruptor uac desligado).
    backend = FakeDesktop(ESTADO_UAC)
    cfg = config.ServiceConfig(enabled=True, elevated=True)
    sessao = agent.AgentSession(7, backend, cfg)  # type: ignore[arg-type]
    mtype, payload = sessao.handle(
        framing.HELLO, protocol.hello(os.getpid(), 7, "a" * 32)
    )
    check("agente HELLO", mtype == framing.HELLO_OK)
    info = protocol.parse_desktop_info(sessao.handle(framing.DESKTOP, b"{}")[1])
    check("agente DESKTOP uac", info["uac"] and info["name"] == "Winlogon")
    mtype, payload = sessao.handle(framing.CAPTURE, protocol.capture(1280, 70, 8))
    quadro = protocol.parse_frame(payload) if mtype == framing.FRAME else None
    check(
        "agente CAPTURE no UAC",
        quadro is not None and quadro["data"] == bytes(range(16)) and backend.capturas == 1,
    )
    mtype, payload = sessao.handle(
        framing.INPUT, protocol.input_event({"t": "m", "x": 0.5, "y": 0.5})
    )
    check(
        "UAC sem o interruptor de aprovacao",
        mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "denied",
    )
    check("nada injetado no UAC", backend.eventos == [])

    # Mesmo com `uac:true` no JSON, sem o interruptor elevado nao clica no UAC.
    travado = agent.AgentSession(  # type: ignore[arg-type]
        7, FakeDesktop(ESTADO_UAC), config.ServiceConfig(enabled=True, uac=True)
    )
    travado.handle(framing.HELLO, protocol.hello(os.getpid(), 7, "h" * 32))
    mtype, payload = travado.handle(
        framing.INPUT, protocol.input_event({"t": "m", "x": 0.5, "y": 0.5})
    )
    check(
        "UAC travado sem elevado",
        mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "denied",
    )

    # Fase 3: com os tres interruptores, o clique no UAC e' aceito e auditado.
    liberado_backend = FakeDesktop(ESTADO_UAC)
    liberado = agent.AgentSession(  # type: ignore[arg-type]
        7,
        liberado_backend,
        config.ServiceConfig(enabled=True, elevated=True, uac=True),
    )
    liberado.handle(framing.HELLO, protocol.hello(os.getpid(), 7, "i" * 32))
    mtype, payload = liberado.handle(
        framing.INPUT,
        protocol.input_event(
            {"t": "c", "btn": "left", "count": 1, "bbox": [0, 0, 1920, 1080]}
        ),
    )
    check(
        "UAC com interruptor injeta",
        mtype == framing.INPUT_ACK
        and protocol.parse_input_ack(payload)["ok"]
        and liberado_backend.eventos
        and liberado_backend.eventos[-1]["t"] == "c",
    )

    # Rajada de cliques e' limitada; movimento continua livre.
    rajada_backend = FakeDesktop(ESTADO_UAC)
    rajada = agent.AgentSession(  # type: ignore[arg-type]
        7,
        rajada_backend,
        config.ServiceConfig(enabled=True, elevated=True, uac=True),
    )
    rajada.handle(framing.HELLO, protocol.hello(os.getpid(), 7, "j" * 32))
    respostas = [
        rajada.handle(
            framing.INPUT, protocol.input_event({"t": "c", "btn": "left", "count": 1})
        )[0]
        for _ in range(10)
    ]
    check(
        "limite de rajada no UAC",
        respostas[:8] == [framing.INPUT_ACK] * 8
        and respostas[8] == framing.ERROR
        and protocol.parse_error(
            rajada.handle(
                framing.INPUT,
                protocol.input_event({"t": "c", "btn": "left", "count": 1}),
            )[1]
        )["code"]
        == "rate_limited",
    )
    mtype, _ = rajada.handle(
        framing.INPUT, protocol.input_event({"t": "m", "x": 0.2, "y": 0.2})
    )
    check("movimento nao entra no limite", mtype == framing.INPUT_ACK)

    # Gamepad: tecla mantida (kh) entra no limite, mas SOLTAR nunca e' barrado.
    mtype, payload = rajada.handle(
        framing.INPUT, protocol.input_event({"t": "kh", "key": "w", "down": True})
    )
    check(
        "kh pressionar entra no limite do UAC",
        mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "rate_limited",
    )
    mtype, payload = rajada.handle(
        framing.INPUT, protocol.input_event({"t": "kh", "key": "w", "down": False})
    )
    check(
        "kh soltar nunca e' barrado",
        mtype == framing.INPUT_ACK
        and protocol.parse_input_ack(payload)["ok"]
        and rajada_backend.eventos[-1] == {"t": "kh", "key": "w", "down": False},
    )
    mtype, payload = rajada.handle(
        framing.INPUT, protocol.input_event({"t": "b", "btn": "left", "down": False})
    )
    check(
        "botao soltar nunca e' barrado",
        mtype == framing.INPUT_ACK
        and rajada_backend.eventos[-1] == {"t": "b", "btn": "left", "down": False},
    )

    # Agente guarda o que prendeu e solta em STOP / falha / ociosidade.
    presos_backend = FakeDesktop(ESTADO_ELEVADO)
    presos = agent.AgentSession(  # type: ignore[arg-type]
        7,
        presos_backend,
        config.ServiceConfig(enabled=True, elevated=True),
    )
    presos.handle(framing.HELLO, protocol.hello(os.getpid(), 7, "k" * 32))
    for evento in (
        {"t": "kh", "key": "w", "down": True},
        {"t": "kh", "key": "d", "down": True},
        {"t": "kh", "key": "w", "down": False},
        {"t": "b", "btn": "left", "down": True},
    ):
        presos.handle(framing.INPUT, protocol.input_event(evento))
    check(
        "agente acompanha presas",
        presos._held_keys == {"d"} and presos._held_buttons == {"left"},
    )
    presos.handle(framing.STOP, b"{}")
    check(
        "STOP solta teclas e botoes presos",
        presos._held_keys == set()
        and presos._held_buttons == set()
        and presos_backend.eventos[-2:]
        == [
            {"t": "kh", "key": "d", "down": False},
            {"t": "b", "btn": "left", "down": False},
        ],
    )
    presos.release_inputs()
    check("soltar de novo e' inofensivo", len(presos_backend.eventos) == 6)

    # Falha de injecao nao registra a tecla como presa.
    class BackendFalho(FakeDesktop):
        def inject(self, evento: dict) -> None:
            if evento.get("t") == "kh" and evento.get("down"):
                raise desktop.DesktopError("inject_failed", "falhou")
            super().inject(evento)

    falho_backend = BackendFalho(ESTADO_ELEVADO)
    falho = agent.AgentSession(  # type: ignore[arg-type]
        7, falho_backend, config.ServiceConfig(enabled=True, elevated=True)
    )
    falho.handle(framing.HELLO, protocol.hello(os.getpid(), 7, "l" * 32))
    falho.handle(
        framing.INPUT, protocol.input_event({"t": "kh", "key": "w", "down": True})
    )
    check("kh com falha nao fica preso", falho._held_keys == set())

    # Fase 4: detalhes do UAC e decisao semantica (com backend falso).
    sem_backend = FakeDesktop(ESTADO_UAC)
    sem = agent.AgentSession(  # type: ignore[arg-type]
        7,
        sem_backend,
        config.ServiceConfig(enabled=True, elevated=True, uac=True),
    )
    sem.handle(framing.HELLO, protocol.hello(os.getpid(), 7, "u" * 32))
    mtype, payload = sem.handle(framing.UAC_INFO, b"{}")
    detalhe = protocol.parse_uac_info(payload) if mtype == framing.UAC_INFO else None
    check(
        "UAC_INFO pelo agente",
        detalhe is not None
        and detalhe["can_decide"]
        and detalhe["program"] == "Windows Command Processor"
        and detalhe["token"] == "t" * 16,
    )

    # Token errado nunca clica; o prompt pode ter mudado.
    mtype, payload = sem.handle(
        framing.UAC_DECIDE, protocol.uac_decide(True, "x" * 16)
    )
    resultado = protocol.parse_uac_result(payload) if mtype == framing.UAC_RESULT else None
    check(
        "decisao com token errado recusada",
        resultado is not None and not resultado["ok"] and resultado["code"] == "uac_changed"
        and sem_backend.decisoes == [],
    )
    mtype, payload = sem.handle(
        framing.UAC_DECIDE, protocol.uac_decide(True, "t" * 16)
    )
    resultado = protocol.parse_uac_result(payload) if mtype == framing.UAC_RESULT else None
    check(
        "aprovacao semantica aceita",
        resultado is not None and resultado["ok"]
        and sem_backend.decisoes == [("t" * 16, True)],
    )
    mtype, payload = sem.handle(
        framing.UAC_DECIDE, protocol.uac_decide(False, "t" * 16)
    )
    resultado = protocol.parse_uac_result(payload) if mtype == framing.UAC_RESULT else None
    check(
        "negacao semantica aceita",
        resultado is not None and resultado["ok"]
        and sem_backend.decisoes[-1] == ("t" * 16, False),
    )
    # O limitador do agente e' a ultima barreira contra rajadas.
    mtype, payload = sem.handle(
        framing.UAC_DECIDE, protocol.uac_decide(True, "t" * 16)
    )
    resultado = protocol.parse_uac_result(payload) if mtype == framing.UAC_RESULT else None
    check(
        "rajada de decisoes limitada",
        resultado is not None
        and not resultado["ok"]
        and resultado["code"] == "rate_limited"
        and len(sem_backend.decisoes) == 2,
    )

    # Sem o interruptor `uac`, nem os detalhes nem a decisao passam.
    so_leitura = agent.AgentSession(  # type: ignore[arg-type]
        7,
        FakeDesktop(ESTADO_UAC),
        config.ServiceConfig(enabled=True, elevated=True),
    )
    so_leitura.handle(framing.HELLO, protocol.hello(os.getpid(), 7, "v" * 32))
    mtype, payload = so_leitura.handle(
        framing.UAC_DECIDE, protocol.uac_decide(True, "t" * 16)
    )
    resultado = protocol.parse_uac_result(payload) if mtype == framing.UAC_RESULT else None
    check(
        "UAC sem interruptor nao decide",
        resultado is not None and not resultado["ok"] and resultado["code"] == "denied",
    )

    # Leitura de uma janela sem UAC (logon) tambem e' recusada.
    sem_login = agent.AgentSession(  # type: ignore[arg-type]
        7, FakeDesktop(ESTADO_LOGIN), cfg
    )
    sem_login.handle(framing.HELLO, protocol.hello(os.getpid(), 7, "w" * 32))
    mtype, payload = sem_login.handle(framing.UAC_INFO, b"{}")
    check(
        "UAC_INFO recusado no login",
        mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "not_uac",
    )

    # LogonUI: nem captura nem entrada; o backend nem e' chamado.
    login_backend = FakeDesktop(ESTADO_LOGIN)
    login_sessao = agent.AgentSession(7, login_backend, cfg)  # type: ignore[arg-type]
    login_sessao.handle(framing.HELLO, protocol.hello(os.getpid(), 7, "b" * 32))
    mtype, payload = login_sessao.handle(framing.CAPTURE, protocol.capture())
    check(
        "login nao captura",
        mtype == framing.ERROR
        and protocol.parse_error(payload)["code"] == "not_uac"
        and login_backend.capturas == 0,
    )
    mtype, payload = login_sessao.handle(
        framing.INPUT, protocol.input_event({"t": "k", "key": "enter"})
    )
    check(
        "login nao aceita entrada",
        mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "denied",
    )
    check("logonui sem injecao", login_backend.eventos == [])

    # Janela elevada: entrada so' com o interruptor elevado ligado.
    elevado_backend = FakeDesktop(ESTADO_ELEVADO)
    desligado = agent.AgentSession(  # type: ignore[arg-type]
        7, elevado_backend, config.ServiceConfig(enabled=True)
    )
    desligado.handle(framing.HELLO, protocol.hello(os.getpid(), 7, "c" * 32))
    mtype, payload = desligado.handle(
        framing.INPUT, protocol.input_event({"t": "b", "btn": "left", "down": True})
    )
    check(
        "elevado desligado recusa",
        mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "denied",
    )
    ligado = agent.AgentSession(7, elevado_backend, cfg)  # type: ignore[arg-type]
    ligado.handle(framing.HELLO, protocol.hello(os.getpid(), 7, "d" * 32))
    mtype, payload = ligado.handle(
        framing.INPUT,
        protocol.input_event(
            {"t": "b", "btn": "left", "down": True, "bbox": [10, 20, 800, 600]}
        ),
    )
    check(
        "elevado ligado injeta",
        mtype == framing.INPUT_ACK
        and protocol.parse_input_ack(payload)["ok"]
        and elevado_backend.eventos
        and elevado_backend.eventos[-1]["bbox"] == [10, 20, 800, 600],
    )

    # O agente relê a configuracao a cada pedido (interruptor em tempo real).
    estado = {"cfg": config.ServiceConfig(enabled=True)}
    dinamico = agent.AgentSession(  # type: ignore[arg-type]
        7, elevado_backend, cfg_provider=lambda: estado["cfg"]
    )
    dinamico.handle(framing.HELLO, protocol.hello(os.getpid(), 7, "e" * 32))
    mtype, _ = dinamico.handle(
        framing.INPUT, protocol.input_event({"t": "m", "x": 0.1, "y": 0.1})
    )
    check("interruptor lido a cada pedido", mtype == framing.ERROR)
    estado["cfg"] = config.ServiceConfig(enabled=True, elevated=True)
    mtype, _ = dinamico.handle(
        framing.INPUT, protocol.input_event({"t": "m", "x": 0.1, "y": 0.1})
    )
    check("interruptor ligado em tempo real", mtype == framing.INPUT_ACK)

    # Modo desligado e sessao errada.
    sem_modo = agent.AgentSession(7, FakeDesktop(ESTADO_UAC), config.ServiceConfig())
    sem_modo.handle(framing.HELLO, protocol.hello(os.getpid(), 7, "f" * 32))
    mtype, payload = sem_modo.handle(framing.CAPTURE, protocol.capture())
    check(
        "captura com modo desligado",
        mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "disabled",
    )
    outra = agent.AgentSession(7, FakeDesktop(ESTADO_UAC), cfg)  # type: ignore[arg-type]
    mtype, payload = outra.handle(framing.HELLO, protocol.hello(os.getpid(), 8, "g" * 32))
    check(
        "agente recusa outra sessao",
        mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "bad_session",
    )
    check("STOP no agente", sessao.handle(framing.STOP, b"{}") is None and sessao.closed)

    # Token bucket: rajada curta passa, excesso espera repor.
    relogio = [0.0]
    limiter = agent.InputLimiter(rate=2.0, burst=2.0, clock=lambda: relogio[0])
    check(
        "limiter rajada",
        limiter.allow() and limiter.allow() and not limiter.allow(),
    )
    relogio[0] = 0.25
    check("limiter repoe devagar", not limiter.allow())
    relogio[0] = 0.5
    check("limiter repoe", limiter.allow())


# --------------------------------------------------------------- pipe de verdade


def testes_pipe() -> None:
    print("8) pipe local (round-trip)")
    if os.name != "nt":
        print("  [pulado] nao e' Windows")
        return
    sid = acl.current_sid()
    sddl = acl.build_sddl(sid, owner=sid)
    nome = f"poltergeist-test-{os.getpid()}-{int(time.time() * 1000)}"
    stop = threading.Event()
    servidor = pipe.PipeServer(nome, sddl=sddl, stop=stop, buffer=framing.MAX_FRAME)
    fila: queue.Queue = queue.Queue()

    def aceitar() -> None:
        try:
            fila.put(("ok", servidor.accept(timeout_ms=10000)))
        except Exception as exc:  # pragma: no cover - diagnostico
            fila.put(("erro", exc))

    thread = threading.Thread(target=aceitar, daemon=True)
    thread.start()
    try:
        handle = service_client._open(servidor.path, 5000)
        cliente = pipe.PipeConnection(handle)
    except Exception as exc:  # pragma: no cover - diagnostico
        servidor.close()
        check("conectar no pipe", False, str(exc))
        return
    check("dono do pipe", acl.pipe_owner_sid(handle) == sid)
    check(
        "identidade do servidor pelo dono do pipe",
        identity.describe_pipe_server(handle).sid == sid,
    )
    estado, item = fila.get(timeout=10)
    check("servidor aceitou", estado == "ok")
    if estado != "ok":
        cliente.close()
        servidor.close()
        check("pipe", False, str(item))
        return
    servidor_conn = item
    try:
        check(
            "identidade do cliente",
            servidor_conn.client_identity().pid == os.getpid(),
        )
        check(
            "identidade do servidor",
            cliente.server_pid() == os.getpid(),
        )
        sessao = broker.BrokerSession(config.ServiceConfig(enabled=True), session=identity.process_session(os.getpid()))
        cliente.send_message(framing.HELLO, protocol.hello(os.getpid(), sessao.session, "p" * 32))
        mtype, payload = servidor_conn.recv_message()
        resposta = sessao.handle(mtype, payload)
        check("HELLO recebido", resposta is not None and resposta[0] == framing.HELLO_OK)
        servidor_conn.send_message(*resposta)
        mtype, payload = cliente.recv_message()
        check("HELLO_OK no cliente", mtype == framing.HELLO_OK)
        cliente.send_message(framing.PING, protocol.ping(42))
        mtype, payload = servidor_conn.recv_message()
        servidor_conn.send_message(*sessao.handle(mtype, payload))
        mtype, payload = cliente.recv_message()
        check(
            "PING/PONG no pipe",
            mtype == framing.PONG and protocol.parse_ping(payload)["ts"] == 42,
        )
        cliente.send_message(framing.CAPTURE, b"{}")
        mtype, payload = servidor_conn.recv_message()
        servidor_conn.send_message(*sessao.handle(mtype, payload))
        mtype, payload = cliente.recv_message()
        check(
            "CAPTURE recusado no pipe (sem agente)",
            mtype == framing.ERROR
            and protocol.parse_error(payload)["code"] == "unavailable",
        )
        # Quadros de video passam do limite de controle (64 KiB); o pipe tem
        # que aceitar FRAME ate' MAX_FRAME sem fechar a conexao.
        grande = b"F" * (framing.MAX_CONTROL + 4096)
        servidor_conn.send_message(framing.FRAME, grande)
        mtype, payload = cliente.recv_message(max_bytes=framing.MAX_FRAME)
        check(
            "FRAME acima do limite de controle",
            mtype == framing.FRAME and payload == grande,
        )
        try:
            servidor_conn.send_message(
                framing.PING, b"x" * (framing.MAX_CONTROL + 1)
            )
        except framing.FrameError:
            recusado = True
        else:
            recusado = False
        check("controle acima do limite ainda recusado", recusado)
    finally:
        cliente.close()
        servidor_conn.close()
        servidor.close()


def testes_uia() -> None:
    print("9) UAC semantico (UI Automation, funcoes puras)")
    from service.uia import Button

    ingles = uia.summarize(
        "User Account Control",
        [
            "Do you want to allow this app to make changes to your device?",
            "Windows Command Processor",
            "Verified publisher: Microsoft Windows",
        ],
        [Button("Yes", "YesButton"), Button("No", "NoButton")],
    )
    check(
        "resumo em ingles",
        ingles["program"] == "Windows Command Processor"
        and ingles["publisher"] == "Microsoft Windows"
        and ingles["can_decide"]
        and ingles["approve_name"] == "Yes"
        and ingles["deny_name"] == "No",
    )
    portugues = uia.summarize(
        "Controle de Conta de Usuário",
        [
            "Você deseja permitir que este aplicativo faça alterações no seu dispositivo?",
            "Windows Command Processor",
            "Editor verificado: Microsoft Windows",
            r"Origem do arquivo: C:\Windows\System32\cmd.exe",
        ],
        [Button("&Sim"), Button("Não")],
    )
    check(
        "resumo em portugues",
        portugues["program"] == "Windows Command Processor"
        and portugues["publisher"] == "Microsoft Windows"
        and portugues["path"] == r"C:\Windows\System32\cmd.exe"
        and portugues["can_decide"],
    )
    so_um = uia.summarize(
        "UAC",
        ["Aplicativo desconhecido"],
        [Button("OK")],
    )
    check("sem Sim/Nao nao decide", not so_um["can_decide"])
    token_a = uia.token_for(10, 20, "UAC", ingles)
    token_b = uia.token_for(10, 20, "UAC", ingles)
    token_c = uia.token_for(11, 20, "UAC", ingles)
    check("token estavel por prompt", token_a == token_b and token_a != token_c)
    check(
        "resumo nao inventa programa",
        uia.summarize("UAC", ["Deseja permitir?"], [])["program"] == "",
    )


def testes_idle() -> None:
    print("10) hardening: desligamento por ociosidade")
    agora = 100_000.0
    cfg = config.ServiceConfig(enabled=True, idle_minutes=15)
    check("uso recente nao desliga", not broker.idle_expired(cfg, agora - 60, agora))
    check("ocioso desliga", broker.idle_expired(cfg, agora - 15 * 60, agora))
    check(
        "modo desligado nunca expira",
        not broker.idle_expired(
            config.ServiceConfig(enabled=False, idle_minutes=15), agora - 10**6, agora
        ),
    )
    check(
        "idle 0 = so' manual",
        not broker.idle_expired(
            config.ServiceConfig(enabled=True), agora - 10**6, agora
        ),
    )


def testes_securelink() -> None:
    print("9) ponte do servidor (sem pipe)")
    try:
        import securelink
    except Exception as exc:  # pragma: no cover - diagnostico
        check("importar securelink", False, str(exc))
        return
    jpeg = securelink.encode_jpeg(bytes(4 * 4 * 4), 4, 4, 70)
    check("BGRA cru -> JPEG", jpeg[:2] == b"\xff\xd8" and jpeg[-2:] == b"\xff\xd9")
    try:
        securelink.encode_jpeg(b"curto", 4, 4, 70)
    except securelink.SecureError:
        erro = True
    else:
        erro = False
    check("quadro com tamanho errado", erro)


def main() -> int:
    try:
        sys.stdout.reconfigure(errors="replace")  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        pass
    testes_framing()
    testes_protocolo()
    testes_acl()
    testes_identidade()
    testes_config()
    testes_broker()
    testes_agente()
    testes_pipe()
    testes_uia()
    testes_idle()
    testes_securelink()
    print()
    if FALHAS:
        print(f"{FALHAS} teste(s) falharam")
        return 1
    print("todos os testes do servico passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
