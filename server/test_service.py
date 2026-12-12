#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes do servico (Fase 1) sem admin e sem instalar nada.

Cobre o que da' para testar de forma segura no CI: enquadramento, protocolo,
SDDL, identidade, configuracao, maquina de estados do broker e um round-trip
real no named pipe com o SID do usuario atual.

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

from service import acl, broker, config, framing, identity, pipe, protocol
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
    check("caps da fase 1 falsas", all(v is False for k, v in cfg.capabilities().items() if k != "phase"))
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


# ------------------------------------------------------------- maquina de estados


def testes_broker() -> None:
    print("6) broker (maquina de estados)")
    cfg = config.ServiceConfig(enabled=True)
    sessao = broker.BrokerSession(cfg, session=4)
    mtype, payload = sessao.handle(
        framing.HELLO, protocol.hello(os.getpid(), 4, "n" * 32)
    )
    check("HELLO -> HELLO_OK", mtype == framing.HELLO_OK)
    caps = protocol.parse_hello_ok(payload)["caps"]
    check("caps falsas", caps["capture"] is False and caps["uac"] is False)
    mtype, payload = sessao.handle(framing.PING, protocol.ping(9))
    check("PING -> PONG", mtype == framing.PONG and protocol.parse_ping(payload)["ts"] == 9)
    for tipo in (framing.CAPTURE, framing.INPUT, framing.DESKTOP):
        mtype, payload = sessao.handle(tipo, b"{}")
        check(
            f"{tipo:#x} recusado",
            mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "disabled",
        )
    mtype, payload = sessao.handle(0x99 if 0x99 in framing.KNOWN_TYPES else framing.FRAME, b"")
    check("tipo nao permitido", mtype == framing.ERROR)
    check("STOP encerra", sessao.handle(framing.STOP, b"{}") is None and sessao.closed)
    nova = broker.BrokerSession(cfg, session=4)
    mtype, payload = nova.handle(framing.PING, protocol.ping(1))
    check("exige HELLO", mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "hello_required")
    errada = broker.BrokerSession(cfg, session=4)
    mtype, payload = errada.handle(framing.HELLO, protocol.hello(1, 5, "n" * 32))
    check("recusa outra sessao", mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "bad_session")


# --------------------------------------------------------------- pipe de verdade


def testes_pipe() -> None:
    print("7) pipe local (round-trip)")
    if os.name != "nt":
        print("  [pulado] nao e' Windows")
        return
    sid = acl.current_sid()
    sddl = acl.build_sddl(sid, owner=sid)
    nome = f"poltergeist-test-{os.getpid()}-{int(time.time() * 1000)}"
    stop = threading.Event()
    servidor = pipe.PipeServer(nome, sddl=sddl, stop=stop)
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
            "CAPTURE recusado no pipe",
            mtype == framing.ERROR and protocol.parse_error(payload)["code"] == "disabled",
        )
    finally:
        cliente.close()
        servidor_conn.close()
        servidor.close()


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
    testes_pipe()
    print()
    if FALHAS:
        print(f"{FALHAS} teste(s) falharam")
        return 1
    print("todos os testes do servico passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
