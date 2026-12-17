#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes dos controles de confianca (aprovacao no PC, confianca, bloqueio e
limites de sessao).

Uso:  .venv\\Scripts\\python.exe test_trust.py
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import socket
import ssl
import struct
import tempfile
import time
from pathlib import Path

import security
import server as lc_server
import trust

MSG_SCREEN = 0x02
MSG_HELLO = 0x10
MSG_INFO = 0x12
MSG_CHALLENGE = 0x15

falhas = 0


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


def mac_b64(key: bytes, nonce: bytes) -> str:
    return base64.b64encode(hmac.new(key, nonce, hashlib.sha256).digest()).decode()


async def recv_msg(reader: asyncio.StreamReader, timeout: float = 6.0):
    header = await asyncio.wait_for(reader.readexactly(4), timeout=timeout)
    (tamanho,) = struct.unpack(">I", header)
    if tamanho < 1 or tamanho > 16 * 1024 * 1024:
        raise ValueError(f"tamanho invalido: {tamanho}")
    corpo = await asyncio.wait_for(reader.readexactly(tamanho), timeout=timeout)
    return corpo[0], corpo[1:]


async def send_msg(writer: asyncio.StreamWriter, mtype: int, obj: dict) -> None:
    payload = json.dumps(obj).encode()
    writer.write(struct.pack(">I", len(payload) + 1) + bytes((mtype,)) + payload)
    await writer.drain()


async def open_raw(port: int, ctx: ssl.SSLContext, host: str = "127.0.0.1"):
    return await asyncio.open_connection(
        host, port, ssl=ctx, server_hostname="poltergeist"
    )


async def device_hello(
    port: int,
    ctx: ssl.SSLContext,
    rec,
    nome: str = "Celular",
    host: str = "127.0.0.1",
):
    reader, writer = await open_raw(port, ctx, host=host)
    mtype, payload = await recv_msg(reader)
    if mtype != MSG_CHALLENGE:
        raise RuntimeError(f"esperava CHALLENGE, veio 0x{mtype:02x}")
    challenge = json.loads(payload)
    nonce = base64.b64decode(challenge["nonce"])
    await send_msg(
        writer,
        MSG_HELLO,
        {
            "v": 5,
            "name": nome,
            "width": 800,
            "quality": 60,
            "fps": 10,
            "device": rec.id,
            "mac": mac_b64(rec.key, nonce),
        },
    )
    return reader, writer


async def next_error(reader: asyncio.StreamReader, timeout: float = 6.0) -> str:
    fim = time.monotonic() + timeout
    while True:
        resta = fim - time.monotonic()
        if resta <= 0:
            raise asyncio.TimeoutError("sem mensagem de erro")
        try:
            mtype, payload = await recv_msg(reader, timeout=resta)
        except asyncio.IncompleteReadError:
            return ""
        if mtype != MSG_INFO:
            continue
        data = json.loads(payload) if payload else {}
        if data.get("error"):
            return str(data["error"])


async def wait_screen(reader: asyncio.StreamReader, timeout: float = 8.0):
    fim = time.monotonic() + timeout
    vistos: list[tuple[int, dict]] = []
    while True:
        resta = fim - time.monotonic()
        if resta <= 0:
            raise asyncio.TimeoutError("SCREEN nao chegou")
        try:
            mtype, payload = await recv_msg(reader, timeout=resta)
        except asyncio.IncompleteReadError:
            raise RuntimeError(f"EOF antes do SCREEN; vistos={vistos}") from None
        data = json.loads(payload) if payload else {}
        vistos.append((mtype, data))
        if mtype == MSG_SCREEN:
            return data, vistos
        if mtype == MSG_INFO and data.get("error"):
            raise RuntimeError(f"erro antes do SCREEN: {data['error']}")


async def expect_eof(reader: asyncio.StreamReader, timeout: float = 4.0) -> bool:
    async def _drenar() -> bool:
        while True:
            pedaco = await reader.read(65536)
            if not pedaco:
                return True

    try:
        return await asyncio.wait_for(_drenar(), timeout=timeout)
    except (asyncio.TimeoutError, ConnectionError, OSError):
        return True


async def esperar(condicao, timeout: float = 4.0) -> bool:
    fim = time.monotonic() + timeout
    while time.monotonic() < fim:
        if condicao():
            return True
        await asyncio.sleep(0.02)
    return condicao()


async def udp_query(port: int, data: bytes, timeout: float = 1.2):
    """Envia uma consulta UDP de descoberta e devolve a resposta (ou None)."""
    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()

    class Proto(asyncio.DatagramProtocol):
        def datagram_received(self, payload: bytes, addr: tuple) -> None:  # type: ignore[override]
            if not fut.done():
                fut.set_result(payload)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    transport, _ = await loop.create_datagram_endpoint(Proto, sock=sock)
    try:
        transport.sendto(data, ("127.0.0.1", port))
        return await asyncio.wait_for(fut, timeout)
    except asyncio.TimeoutError:
        return None
    finally:
        transport.close()


def teste_unitario(tmp: Path) -> None:
    print("1) TrustStore: padroes, limites e persistencia")
    agora = [1000.0]
    relogio = lambda: agora[0]  # noqa: E731
    caminho = tmp / "unit_trust.json"
    st = trust.TrustStore(caminho, clock=relogio)
    check("aprovacao desligada por padrao (fail-open)", not st.require_approval)
    check("confianca padrao 60 min", st.trust_minutes == 60)
    check("bloqueio padrao 15 min", st.block_minutes == 15)
    check("limites desligados por padrao", st.max_sessions == 0 and st.session_minutes == 0)
    check("modo viagem desligado por padrao", not st.travel_mode)
    check("snapshot traz travel_mode", st.snapshot().get("travel_mode") is False)
    check("chave usa aparelho quando existe", trust.trust_key("abc", "10.0.0.2") == "device:abc")
    check("chave cai no IP sem aparelho", trust.trust_key("", "10.0.0.2") == "ip:10.0.0.2")
    check("Tailscale IPv4 reconhecido", trust.is_tailscale_ip("100.100.1.2"))
    check("Tailscale IPv4 limite superior", trust.is_tailscale_ip("100.127.255.254"))
    check("fora do CGNAT nao e' Tailscale", not trust.is_tailscale_ip("100.128.0.1"))
    check("Tailscale IPv6 reconhecido", trust.is_tailscale_ip("fd7a:115c:a1e0::1"))
    check("IPv6 mapeado do Tailscale reconhecido", trust.is_tailscale_ip("::ffff:100.100.1.2"))
    check("LAN nao e' Tailscale", not trust.is_tailscale_ip("192.168.1.20"))
    check(
        "loopback permitido no modo viagem",
        trust.is_local_or_tailscale("127.0.0.1")
        and trust.is_local_or_tailscale("::1"),
    )
    check("LAN barrada no modo viagem", not trust.is_local_or_tailscale("192.168.1.20"))
    check("IP invalido barrado no modo viagem", not trust.is_local_or_tailscale("nao-e-ip"))

    st.set_require_approval(True)
    st.set_trust_minutes(99999)
    st.set_block_minutes(0)
    st.set_max_sessions(99)
    st.set_session_minutes(-5)
    st.set_travel_mode(True)
    check("confianca limitada a 24h", st.trust_minutes == trust.MAX_TRUST_MINUTES)
    check("bloqueio minimo 1 min", st.block_minutes == 1)
    check("max sessoes limitado", st.max_sessions == trust.MAX_SESSIONS_CAP)
    check("duracao negativa vira sem limite", st.session_minutes == 0)
    st.set_trust_minutes(30)
    st.set_block_minutes(15)
    st.set_max_sessions(2)
    st.set_session_minutes(90)
    check("trust.json gravado", caminho.exists())
    recarregado = trust.TrustStore(caminho, clock=relogio)
    check(
        "politica recarregada",
        recarregado.require_approval
        and recarregado.trust_minutes == 30
        and recarregado.block_minutes == 15
        and recarregado.max_sessions == 2
        and recarregado.session_minutes == 90
        and recarregado.travel_mode,
    )

    print("2) confianca temporaria")
    vence = st.grant_trust("dev-a", "10.0.0.2")
    check("vence em 30 min", vence == agora[0] + 30 * 60)
    check("confiado antes de expirar", st.is_trusted("dev-a", "10.0.0.2"))
    check("outro aparelho nao herda", not st.is_trusted("dev-b", "10.0.0.2"))
    vence_curta = st.grant_trust("dev-b", "10.0.0.3", minutes=5)
    check("duracao explicita", vence_curta == agora[0] + 5 * 60)
    agora[0] += 6 * 60
    check("dev-b expirou", not st.is_trusted("dev-b", "10.0.0.3"))
    check("dev-a continua", st.is_trusted("dev-a", "10.0.0.2"))
    check("snapshot nao lista expirado", "device:dev-b" not in st.snapshot()["trusted"])
    check("revogar remove confianca", st.revoke_trust("dev-a", "10.0.0.2"))
    check("revogar de novo nao acha", not st.revoke_trust("dev-a", "10.0.0.2"))

    print("3) bloqueio por aparelho e por IP")
    st.grant_trust("dev-a", "10.0.0.2")
    venc = st.block("dev-a", "10.0.0.2")
    check("bloqueio vale 15 min", venc == agora[0] + 15 * 60)
    check("aparelho bloqueado", st.is_blocked("dev-a", "10.0.0.2"))
    check("IP bloqueado para outro aparelho", st.is_blocked("dev-b", "10.0.0.2"))
    check("outro IP livre", not st.is_blocked("dev-c", "10.0.0.9"))
    check("tempo restante positivo", 0 < st.blocked_for("dev-a", "10.0.0.2") <= 15 * 60)
    agora[0] += 16 * 60
    check("bloqueio expirou", not st.is_blocked("dev-a", "10.0.0.2"))
    check("snapshot limpa bloqueio expirado", not st.snapshot()["blocked"])
    st.block("", "10.0.0.7", minutes=5)
    check("bloqueio por IP sem aparelho", st.is_blocked("dev-x", "10.0.0.7"))
    check("unblock_all devolve quantidade", st.unblock_all() == 1)
    check("desbloqueado", not st.is_blocked("dev-x", "10.0.0.7"))

    st.grant_trust("dev-a", "10.0.0.2")
    st.grant_trust("dev-b", "10.0.0.3")
    check("clear_trust devolve quantidade", st.clear_trust() == 2)
    check("sem confiancas", not st.is_trusted("dev-a", "10.0.0.2"))

    print("4) arquivo corrompido nao derruba")
    ruim = tmp / "ruim.json"
    ruim.write_text("{nao e json", encoding="utf-8")
    padrao = trust.TrustStore(ruim, clock=relogio)
    check("cai nos padroes", not padrao.require_approval and padrao.trust_minutes == 60)

    print("4b) redes vistas por aparelho")
    redes = trust.TrustStore(tmp / "redes_trust.json", clock=relogio)
    check(
        "primeira rede guardada em silencio",
        not redes.note_network("dev-a", "192.168.0.10"),
    )
    check(
        "mesma rede nao repete alerta",
        not redes.note_network("dev-a", "192.168.0.10"),
    )
    check("rede nova gera alerta", redes.note_network("dev-a", "100.64.0.7"))
    check("outra rede nova gera alerta", redes.note_network("dev-a", "10.0.0.5"))
    check(
        "outro aparelho comeca em silencio",
        not redes.note_network("dev-b", "192.168.0.10"),
    )
    check(
        "redes listadas em ordem",
        redes.known_networks("dev-a")
        == ["192.168.0.10", "100.64.0.7", "10.0.0.5"],
    )
    check("aparelho sem redes", redes.known_networks("dev-x") == [])
    check(
        "entrada vazia nao registra",
        not redes.note_network("", "10.0.0.1")
        and not redes.note_network("dev-a", ""),
    )
    for i in range(30):
        redes.note_network("dev-limit", f"10.0.1.{i}")
    check(
        "lista de redes limitada",
        len(redes.known_networks("dev-limit")) == trust.MAX_KNOWN_NETWORKS,
    )
    recarregada = trust.TrustStore(tmp / "redes_trust.json", clock=relogio)
    check(
        "redes persistem",
        recarregada.known_networks("dev-a")
        == ["192.168.0.10", "100.64.0.7", "10.0.0.5"],
    )
    check("snapshot inclui redes", "dev-a" in recarregada.snapshot().get("networks", {}))
    check(
        "esquecer redes do aparelho",
        recarregada.forget_network("dev-a")
        and recarregada.known_networks("dev-a") == [],
    )
    check(
        "limpar todas as redes",
        recarregada.clear_networks() >= 2
        and recarregada.snapshot().get("networks") == {},
    )


async def teste_integracao(tmp: Path) -> None:
    pin_path = tmp / "pin.txt"
    record = security.save_pin(pin_path, "1234", tls_enabled=True)
    cert = tmp / "cert.pem"
    key = tmp / "key.pem"
    security.ensure_certificate(cert, key)
    fingerprint = security.spki_fingerprint(cert)
    ctx = security.build_ssl_context(cert, key)
    devices = security.DeviceStore(tmp / "devices.json")
    rec = devices.add("Celular de teste")
    limiter = security.RateLimiter(tmp / "auth_state.json")
    tokens = security.PairingTokens(ttl=30)
    trust_store = trust.TrustStore(tmp / "trust.json")
    approvals: list[dict] = []
    network_alerts: list[dict] = []

    def on_approval(info: dict) -> None:
        approvals.append(info)

    def on_network(info: dict) -> None:
        network_alerts.append(info)

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    args = argparse.Namespace(
        port=port,
        bind="127.0.0.1",
        discovery_port=0,
        monitor=1,
        width=1600,
        quality=70,
        fps=30,
        no_gpu=True,
        no_qr=True,
        no_tray=True,
        pair_ttl=30,
        video="jpeg",
    )
    srv = lc_server.Server(
        args,
        record,
        limiter,
        True,
        tokens=tokens,
        devices=devices,
        fingerprint=fingerprint,
        activity_cb=lambda count, names: None,
        approval_cb=on_approval,
        trust_store=trust_store,
        network_cb=on_network,
    )
    srv.grabber.monitor_index = 1

    client_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client_ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    client_ctx.check_hostname = False
    client_ctx.verify_mode = ssl.CERT_NONE

    listener = await asyncio.start_server(
        srv.handle_client, "127.0.0.1", port, ssl=ctx, ssl_handshake_timeout=5
    )

    def reset() -> None:
        trust_store.clear_trust()
        trust_store.unblock_all()
        trust_store.set_require_approval(False)
        trust_store.set_trust_minutes(60)
        trust_store.set_block_minutes(15)
        trust_store.set_max_sessions(0)
        trust_store.set_session_minutes(0)
        trust_store.set_travel_mode(False)
        trust_store.clear_networks()
        network_alerts.clear()
        srv.approval_cb = on_approval
        srv.network_cb = on_network
        approvals.clear()

    try:
        print("5) exigir aprovacao: pendente -> aprovada (confianca temporaria)")
        reset()
        trust_store.set_require_approval(True)
        reader, writer = await device_hello(port, client_ctx, rec)
        mtype, payload = await recv_msg(reader)
        info = json.loads(payload) if payload else {}
        check(
            "cliente recebe approval pendente",
            mtype == MSG_INFO
            and info.get("t") == "approval"
            and info.get("state") == "pending",
        )
        check("nada conectado antes de aprovar", srv.session_list() == [])
        check("callback recebeu o pedido", len(approvals) == 1)
        if approvals:
            pedido = approvals[0]
            check(
                "pedido traz nome, IP e aparelho",
                pedido.get("name") == "Celular"
                and pedido.get("ip") == "127.0.0.1"
                and pedido.get("device") == rec.id,
            )
            check("answer_approval aceita resposta", srv.answer_approval(pedido["id"], True))
        screen, vistos = await wait_screen(reader)
        check("SCREEN chega depois de aprovar", int(screen.get("w", 0)) > 0)
        check(
            "INFO approval approved enviado",
            any(
                m == MSG_INFO and d.get("state") == "approved" for m, d in vistos
            ),
        )
        check("confianca temporaria gravada", trust_store.is_trusted(rec.id, "127.0.0.1"))
        sessoes = srv.session_list()
        check(
            "sessao ativa com device_id",
            len(sessoes) == 1 and sessoes[0].get("device_id") == rec.id,
        )
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass
        check("sessao encerrada", await esperar(lambda: len(srv.session_list()) == 0))

        approvals.clear()
        reader2, writer2 = await device_hello(port, client_ctx, rec)
        mtype2, payload2 = await recv_msg(reader2)
        check("confiado conecta direto no SCREEN", mtype2 == MSG_SCREEN)
        check("nao pede aprovacao de novo", approvals == [])
        writer2.close()
        try:
            await writer2.wait_closed()
        except Exception:  # noqa: BLE001
            pass
        await esperar(lambda: len(srv.session_list()) == 0)

        print("6) negar conexao")
        trust_store.clear_trust()
        approvals.clear()
        reader, writer = await device_hello(port, client_ctx, rec)
        await recv_msg(reader)
        check("pedido pendente registrado", await esperar(lambda: len(approvals) == 1))
        if approvals:
            srv.answer_approval(approvals[0]["id"], False)
        erro = await next_error(reader)
        check("erro de conexao negada", "negada" in erro)
        check("conexao fechada apos negar", await expect_eof(reader))
        check("nao ganhou confianca", not trust_store.is_trusted(rec.id, "127.0.0.1"))
        check("nenhuma sessao criada", srv.session_list() == [])
        writer.close()

        print("7) timeout de aprovacao")
        approvals.clear()
        original_timeout = lc_server.APPROVAL_TIMEOUT
        lc_server.APPROVAL_TIMEOUT = 0.25
        try:
            reader, writer = await device_hello(port, client_ctx, rec)
            mtype, payload = await recv_msg(reader)
            pend = json.loads(payload) if payload else {}
            check(
                "pendente informa timeout curto",
                mtype == MSG_INFO and pend.get("state") == "pending",
            )
            erro = await next_error(reader)
            check("timeout recusa com erro", "expirou" in erro)
            check("fecha depois do timeout", await expect_eof(reader))
            check("fila de aprovacoes limpa", await esperar(lambda: not srv._approvals))
            writer.close()
        finally:
            lc_server.APPROVAL_TIMEOUT = original_timeout

        print("8) bloquear: recusa antes do desafio, derruba sessao ativa")
        reset()
        srv.block_connection(rec.id, "127.0.0.1")
        check("aparelho e IP bloqueados", trust_store.is_blocked(rec.id, "127.0.0.1"))
        r, w = await open_raw(port, client_ctx)
        mtype, payload = await recv_msg(r)
        data = json.loads(payload) if payload else {}
        check(
            "bloqueado recebe erro antes do CHALLENGE",
            mtype == MSG_INFO and "bloqueado no PC" in str(data.get("error", "")),
        )
        check("conexao bloqueada fecha", await expect_eof(r))
        w.close()

        reset()
        reader, writer = await device_hello(port, client_ctx, rec)
        screen, _ = await wait_screen(reader)
        check("sessao aberta antes de bloquear", bool(screen) and len(srv.session_list()) == 1)
        srv.block_connection(rec.id, "127.0.0.1")
        erro = await next_error(reader)
        check("sessao ativa avisada do bloqueio", "bloqueado" in erro)
        check("sessao ativa caiu", await esperar(lambda: len(srv.session_list()) == 0))
        check("confianca revogada ao bloquear", not trust_store.is_trusted(rec.id, "127.0.0.1"))
        check("conexao bloqueada fechou", await expect_eof(reader))
        writer.close()

        reset()
        trust_store.set_require_approval(True)
        reader, writer = await device_hello(port, client_ctx, rec)
        await recv_msg(reader)
        await esperar(lambda: len(approvals) == 1)
        if approvals:
            srv.answer_approval(approvals[0]["id"], False, block=True)
        erro = await next_error(reader)
        check("negar e bloquear recusa", "bloqueado" in erro or "negada" in erro)
        check("negar e bloquear grava bloqueio", await esperar(
            lambda: trust_store.is_blocked(rec.id, "127.0.0.1")
        ))
        check("negado fecha", await expect_eof(reader))
        writer.close()

        print("9) fail-open sem interface ou com callback quebrado")
        reset()
        trust_store.set_require_approval(True)
        srv.approval_cb = None
        reader, writer = await device_hello(port, client_ctx, rec)
        screen, vistos = await wait_screen(reader)
        check("sem interface libera a conexao", int(screen.get("w", 0)) > 0)
        check(
            "sem interface nao registra confianca",
            not trust_store.is_trusted(rec.id, "127.0.0.1"),
        )
        writer.close()
        await esperar(lambda: len(srv.session_list()) == 0)

        def cb_quebrado(_info: dict) -> None:
            raise RuntimeError("janela indisponivel")

        srv.approval_cb = cb_quebrado
        reader, writer = await device_hello(port, client_ctx, rec)
        screen, _ = await wait_screen(reader)
        check("callback quebrado libera a conexao", int(screen.get("w", 0)) > 0)
        writer.close()
        await esperar(lambda: len(srv.session_list()) == 0)
        srv.approval_cb = on_approval

        print("10) limite de sessoes simultaneas")
        reset()
        trust_store.set_max_sessions(1)
        reader, writer = await device_hello(port, client_ctx, rec)
        await wait_screen(reader)
        check("primeira sessao aceita", len(srv.session_list()) == 1)
        reader2, writer2 = await device_hello(port, client_ctx, rec)
        erro = await next_error(reader2)
        check("segunda sessao recusada pelo limite", "limite de sessoes" in erro)
        check("segunda conexao fechada", await expect_eof(reader2))
        writer2.close()
        check("primeira sessao segue ativa", len(srv.session_list()) == 1)
        writer.close()
        await esperar(lambda: len(srv.session_list()) == 0)
        reader3, writer3 = await device_hello(port, client_ctx, rec)
        await wait_screen(reader3)
        check("depois que a vaga abre, conecta", len(srv.session_list()) == 1)
        writer3.close()
        await esperar(lambda: len(srv.session_list()) == 0)

        print("11) duracao maxima da sessao")
        reset()
        trust_store.session_minutes = 0.015  # 0,9 s (direto: testes rapidos)
        inicio = time.monotonic()
        reader, writer = await device_hello(port, client_ctx, rec)
        await wait_screen(reader)
        erro = await next_error(reader, timeout=5.0)
        decorrido = time.monotonic() - inicio
        check("aviso de limite de duracao", "limite de duracao" in erro)
        check("respeitou o tempo minimo", decorrido >= 0.5)
        check("sessao encerrada pelo limite", await esperar(
            lambda: len(srv.session_list()) == 0
        ))
        check("conexao fechada pelo limite", await expect_eof(reader))
        writer.close()

        print("12) modo viagem")
        reset()
        trust_store.set_travel_mode(True)
        reader, writer = await device_hello(port, client_ctx, rec)
        screen, _ = await wait_screen(reader)
        check("modo viagem aceita loopback/USB", int(screen.get("w", 0)) > 0)
        writer.close()
        await esperar(lambda: len(srv.session_list()) == 0)

        ips_reais = lc_server.local_ips()
        original_bind = args.bind
        original_local_ips = lc_server.local_ips
        try:
            args.bind = "0.0.0.0"
            lc_server.local_ips = lambda: ["192.168.1.50", "100.101.102.103"]
            check(
                "modo viagem prefere IP do Tailscale no QR",
                srv.pairing_host() == "100.101.102.103",
            )
            trust_store.set_travel_mode(False)
            check(
                "fora do modo viagem prefere a LAN no QR",
                srv.pairing_host() == "192.168.1.50",
            )
        finally:
            args.bind = original_bind
            lc_server.local_ips = original_local_ips
        trust_store.set_travel_mode(True)

        fora = [ip for ip in ips_reais if not trust.is_local_or_tailscale(ip)]
        if fora:
            alvo = fora[0]
            tmp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            tmp_sock.bind((alvo, 0))
            porta_extra = tmp_sock.getsockname()[1]
            tmp_sock.close()
            extra = await asyncio.start_server(
                srv.handle_client,
                alvo,
                porta_extra,
                ssl=ctx,
                ssl_handshake_timeout=5,
            )
            try:
                r, w = await asyncio.open_connection(
                    alvo, porta_extra, ssl=client_ctx, server_hostname="poltergeist"
                )
                erro = await next_error(r)
                check("modo viagem recusa conexao fora do Tailscale/USB",
                      "modo viagem" in erro)
                check("conexao recusada e fechada", await expect_eof(r))
                w.close()
            finally:
                extra.close()
                try:
                    await extra.wait_closed()
                except Exception:  # noqa: BLE001
                    pass
        else:
            original_policy = trust.is_local_or_tailscale
            trust.is_local_or_tailscale = lambda ip: False
            try:
                r, w = await asyncio.open_connection(
                    "127.0.0.1", port, ssl=client_ctx, server_hostname="poltergeist"
                )
                erro = await next_error(r)
                check("modo viagem recusa conexao fora do Tailscale/USB",
                      "modo viagem" in erro)
                check("conexao recusada e fechada", await expect_eof(r))
                w.close()
            finally:
                trust.is_local_or_tailscale = original_policy

        trust_store.set_travel_mode(False)
        tmp_udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        tmp_udp.bind(("127.0.0.1", 0))
        dport = tmp_udp.getsockname()[1]
        tmp_udp.close()
        old_dport = args.discovery_port
        args.discovery_port = dport
        try:
            await srv.discovery()
            resposta = await udp_query(dport, lc_server.DISCOVERY_MAGIC)
            check(
                "descoberta responde fora do modo viagem",
                resposta is not None
                and json.loads(resposta).get("port") == port,
            )
            trust_store.set_travel_mode(True)
            silencio = await udp_query(dport, lc_server.DISCOVERY_MAGIC, timeout=0.6)
            check("modo viagem cala a descoberta UDP", silencio is None)
        finally:
            args.discovery_port = old_dport
            if srv._discovery_transport is not None:
                srv._discovery_transport.close()
                srv._discovery_transport = None
            trust_store.set_travel_mode(False)

        print("13) alerta de nova rede para aparelho pareado")
        reset()
        reader, writer = await device_hello(port, client_ctx, rec)
        await wait_screen(reader)
        check("primeiro IP nao gera alerta", network_alerts == [])
        writer.close()
        await esperar(lambda: len(srv.session_list()) == 0)

        extra = await asyncio.start_server(
            srv.handle_client, "::1", 0, ssl=ctx, ssl_handshake_timeout=5
        )
        porta_v6 = extra.sockets[0].getsockname()[1]
        try:
            r2, w2 = await device_hello(porta_v6, client_ctx, rec, host="::1")
            await wait_screen(r2)
            check("conexao de outro IP gera alerta", len(network_alerts) == 1)
            if network_alerts:
                aviso = network_alerts[0]
                check(
                    "alerta traz nome, IP e aparelho",
                    aviso.get("name") == "Celular de teste"
                    and aviso.get("ip") == "::1"
                    and aviso.get("device") == rec.id,
                )
            check(
                "rede nova registrada",
                "::1" in trust_store.known_networks(rec.id),
            )
            w2.close()
            await esperar(lambda: len(srv.session_list()) == 0)
            r3, w3 = await device_hello(porta_v6, client_ctx, rec, host="::1")
            await wait_screen(r3)
            check("mesmo IP de novo nao alerta", len(network_alerts) == 1)
            w3.close()
            await esperar(lambda: len(srv.session_list()) == 0)
        finally:
            extra.close()
            try:
                await extra.wait_closed()
            except Exception:  # noqa: BLE001
                pass
    finally:
        listener.close()
        try:
            await listener.wait_closed()
        except Exception:  # noqa: BLE001
            pass


async def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="lc-trust-"))
    teste_unitario(tmp)
    await teste_integracao(tmp)
    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes de confianca passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
