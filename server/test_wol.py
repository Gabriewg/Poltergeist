#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes do Wake-on-LAN: MACs, pacote magico e anuncio no SCREEN/descoberta.

Uso:  .venv\\Scripts\\python.exe test_wol.py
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
import wol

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


async def recv_msg(reader: asyncio.StreamReader, timeout: float = 8.0):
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


async def connect_pin(port: int, ctx: ssl.SSLContext, pin: str):
    reader, writer = await asyncio.open_connection(
        "127.0.0.1", port, ssl=ctx, server_hostname="poltergeist"
    )
    mtype, payload = await recv_msg(reader)
    if mtype != MSG_CHALLENGE:
        raise RuntimeError(f"esperava CHALLENGE, veio 0x{mtype:02x}")
    chal = json.loads(payload)
    nonce = base64.b64decode(chal["nonce"])
    salt = base64.b64decode(chal["salt"])
    chave = hashlib.pbkdf2_hmac(
        "sha256", pin.encode(), salt, int(chal.get("iter", 210000)), 32
    )
    await send_msg(
        writer,
        MSG_HELLO,
        {
            "v": 5,
            "name": "Celular WOL",
            "width": 800,
            "quality": 50,
            "fps": 5,
            "video": ["jpeg"],
            "mac": mac_b64(chave, nonce),
        },
    )
    return reader, writer


async def wait_screen(reader: asyncio.StreamReader) -> dict:
    for _ in range(80):
        mtype, payload = await recv_msg(reader)
        if mtype == MSG_INFO:
            data = json.loads(payload) if payload else {}
            if data.get("error"):
                raise RuntimeError(f"erro antes do SCREEN: {data['error']}")
        if mtype == MSG_SCREEN:
            return json.loads(payload) if payload else {}
    raise asyncio.TimeoutError("SCREEN nao chegou")


async def udp_query(port: int, data: bytes, timeout: float = 1.2):
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    sock.sendto(data, ("127.0.0.1", port))
    try:
        while True:
            pacote, _ = await asyncio.wait_for(loop.sock_recvfrom(sock, 4096), timeout)
            return json.loads(pacote.decode())
    except asyncio.TimeoutError:
        return None
    finally:
        sock.close()


async def esperar(condicao, timeout: float = 4.0) -> bool:
    fim = time.monotonic() + timeout
    while time.monotonic() < fim:
        if condicao():
            return True
        await asyncio.sleep(0.02)
    return condicao()


async def main() -> int:
    print("1) MAC e pacote magico")
    check("normaliza minusculo com ':'", wol.normalize_mac("AA-BB-CC-DD-EE-FF") == "aa:bb:cc:dd:ee:ff")
    check("aceita espacos nas pontas", wol.normalize_mac("  5c:cd:5b:5d:02:af ") == "5c:cd:5b:5d:02:af")
    check("rejeita vazio", wol.normalize_mac("") is None)
    check("rejeita formato curto", wol.normalize_mac("aa:bb:cc:dd:ee") is None)
    check("rejeita nao-hex", wol.normalize_mac("gg:bb:cc:dd:ee:ff") is None)
    check("rejeita broadcast", wol.normalize_mac("ff:ff:ff:ff:ff:ff") is None)
    check("rejeita tudo zero", wol.normalize_mac("00:00:00:00:00:00") is None)
    check("rejeita multicast", wol.normalize_mac("01:00:5e:00:00:01") is None)
    check("rejeita nao-texto", wol.normalize_mac(None) is None)

    pacote = wol.build_magic_packet("d0:94:66:c1:0a:b6")
    alvo = bytes.fromhex("d09466c10ab6")
    check("pacote tem 102 bytes", len(pacote) == 102)
    check("prefixo de 6x 0xFF", pacote[:6] == b"\xff" * 6)
    check("MAC repetido 16x", pacote[6:] == alvo * 16)
    try:
        wol.build_magic_packet("nao-e-mac")
        invalido_recusado = False
    except ValueError:
        invalido_recusado = True
    check("MAC invalido gera ValueError", invalido_recusado)

    check("placa fisica Ethernet aceita", wol.adapter_usable(6, "Realtek PCIe GbE Family Controller"))
    check("placa fisica Wi-Fi aceita", wol.adapter_usable(71, "Intel(R) Wi-Fi 6 AX201 160MHz"))
    check("adaptador virtual recusado", not wol.adapter_usable(6, "Hyper-V Virtual Ethernet Adapter"))
    check("VPN recusada", not wol.adapter_usable(6, "WireGuard Tunnel"))
    check("TAP recusado", not wol.adapter_usable(6, "TAP-Windows Adapter V9"))
    check("loopback recusado", not wol.adapter_usable(24, "Microsoft Loopback Adapter"))
    check("Bluetooth recusado", not wol.adapter_usable(6, "Bluetooth Device (Personal Area Network)"))

    print("2) MACs da maquina")
    macs_reais = wol.local_macs()
    check("local_macs devolve lista", isinstance(macs_reais, list))
    check(
        "todos os MACs sao normalizados e unicast",
        all(wol.normalize_mac(m) == m for m in macs_reais),
    )

    print("3) anuncio no SCREEN e na descoberta UDP")
    tmp = Path(tempfile.mkdtemp(prefix="lc-wol-"))
    pin = "1234"
    record = security.save_pin(tmp / "pin.txt", pin, tls_enabled=True)
    cert = tmp / "cert.pem"
    key = tmp / "key.pem"
    security.ensure_certificate(cert, key)
    fingerprint = security.spki_fingerprint(cert)
    ctx_srv = security.build_ssl_context(cert, key)
    devices = security.DeviceStore(tmp / "devices.json")
    limiter = security.RateLimiter(tmp / "auth_state.json")
    trust_store = trust.TrustStore(tmp / "trust.json")

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    udp_probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp_probe.bind(("127.0.0.1", 0))
    dport = udp_probe.getsockname()[1]
    udp_probe.close()

    args = argparse.Namespace(
        port=port,
        bind="127.0.0.1",
        discovery_port=dport,
        monitor=1,
        width=1280,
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
        devices=devices,
        fingerprint=fingerprint,
        activity_cb=lambda count, names: None,
        trust_store=trust_store,
        network_cb=lambda info: None,
    )
    srv.wol_macs = ["d0:94:66:c1:0a:b6", "5c:cd:5b:5d:02:af"]
    srv.grabber.monitor_index = 1
    listener = await asyncio.start_server(
        srv.handle_client, "127.0.0.1", port, ssl=ctx_srv, ssl_handshake_timeout=5
    )
    ctx_cli = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx_cli.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx_cli.check_hostname = False
    ctx_cli.verify_mode = ssl.CERT_NONE

    try:
        reader, writer = await connect_pin(port, ctx_cli, pin)
        try:
            screen = await wait_screen(reader)
            check(
                "SCREEN anuncia wol_macs do servidor",
                screen.get("wol_macs") == ["d0:94:66:c1:0a:b6", "5c:cd:5b:5d:02:af"],
            )
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass
        check("sessao encerrada", await esperar(lambda: srv.session_list() == []))

        await srv.discovery()
        resposta = await udp_query(dport, lc_server.DISCOVERY_MAGIC)
        check(
            "descoberta UDP anuncia wol_macs",
            isinstance(resposta, dict)
            and resposta.get("wol_macs") == ["d0:94:66:c1:0a:b6", "5c:cd:5b:5d:02:af"],
        )
        if srv._discovery_transport is not None:  # noqa: SLF001
            srv._discovery_transport.close()
            srv._discovery_transport = None
        await asyncio.sleep(0.05)

        srv.wol_macs = []
        reader, writer = await connect_pin(port, ctx_cli, pin)
        try:
            screen = await wait_screen(reader)
            check("sem MACs a chave wol_macs fica ausente", "wol_macs" not in screen)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass
        check("sessao encerrada no fim", await esperar(lambda: srv.session_list() == []))
    finally:
        listener.close()
        try:
            await listener.wait_closed()
        except Exception:  # noqa: BLE001
            pass

    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes de Wake-on-LAN passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
