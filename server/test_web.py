#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes do cliente web (HTTP + WebSocket na mesma porta TLS do app).

Uso:  .venv\\Scripts\\python.exe test_web.py
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import os
import socket
import ssl
import struct
import tempfile
import time
from pathlib import Path

import security
import server as lc_server
import trust

MSG_VIDEO = 0x01
MSG_SCREEN = 0x02
MSG_HELLO = 0x10
MSG_INPUT = 0x11
MSG_INFO = 0x12
MSG_PONG = 0x14
MSG_CHALLENGE = 0x15

falhas = 0


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


def mac_b64(key: bytes, nonce: bytes) -> str:
    return base64.b64encode(hmac.new(key, nonce, hashlib.sha256).digest()).decode()


def ws_client_frame(opcode: int, payload: bytes) -> bytes:
    """Frame de cliente WebSocket (sempre mascarado, como manda a RFC 6455)."""
    mask = os.urandom(4)
    tamanho = len(payload)
    if tamanho < 126:
        header = bytes((0x80 | opcode, 0x80 | tamanho))
    elif tamanho <= 0xFFFF:
        header = struct.pack(">BBH", 0x80 | opcode, 0x80 | 126, tamanho)
    else:
        header = struct.pack(">BBQ", 0x80 | opcode, 0x80 | 127, tamanho)
    mascarado = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    return header + mask + mascarado


def protocol_packet(mtype: int, obj: dict | None = None, raw: bytes | None = None) -> bytes:
    payload = raw if raw is not None else json.dumps(obj or {}).encode()
    return struct.pack(">I", len(payload) + 1) + bytes((mtype,)) + payload


class WsClient:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader = reader
        self.writer = writer
        self.rx = bytearray()
        self.closed = False

    async def send_frame(self, opcode: int, payload: bytes = b"") -> None:
        self.writer.write(ws_client_frame(opcode, payload))
        await self.writer.drain()

    async def send_msg(self, mtype: int, obj: dict) -> None:
        await self.send_frame(0x2, protocol_packet(mtype, obj))

    async def _read_frame(self, timeout: float = 8.0):
        header = await asyncio.wait_for(self.reader.readexactly(2), timeout=timeout)
        b1, b2 = header[0], header[1]
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        if b2 & 0x80:
            raise RuntimeError("servidor mandou frame mascarado")
        tamanho = b2 & 0x7F
        if tamanho == 126:
            (tamanho,) = struct.unpack(">H", await self.reader.readexactly(2))
        elif tamanho == 127:
            (tamanho,) = struct.unpack(">Q", await self.reader.readexactly(8))
        payload = await self.reader.readexactly(tamanho) if tamanho else b""
        return fin, opcode, payload

    async def recv_msg(self, timeout: float = 8.0):
        fim = time.monotonic() + timeout
        while True:
            if len(self.rx) >= 5:
                size = struct.unpack(">I", bytes(self.rx[:4]))[0]
                if size < 1 or size > 16 * 1024 * 1024:
                    raise ValueError(f"tamanho invalido: {size}")
                if len(self.rx) >= 4 + size:
                    corpo = bytes(self.rx[4 : 4 + size])
                    del self.rx[: 4 + size]
                    return corpo[0], corpo[1:]
            resta = fim - time.monotonic()
            if resta <= 0:
                raise asyncio.TimeoutError("sem mensagem do servidor web")
            try:
                _fin, opcode, payload = await self._read_frame(timeout=resta)
            except asyncio.IncompleteReadError:
                self.closed = True
                raise
            if opcode == 0x2:
                self.rx.extend(payload)
            elif opcode == 0x9:
                await self.send_frame(0xA, payload)
            elif opcode == 0xA:
                continue
            elif opcode == 0x8:
                self.closed = True
                return -1, payload

    async def close(self) -> None:
        try:
            await self.send_frame(0x8, struct.pack(">H", 1000))
        except Exception:  # noqa: BLE001
            pass
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass


async def esperar(condicao, timeout: float = 4.0) -> bool:
    fim = time.monotonic() + timeout
    while time.monotonic() < fim:
        if condicao():
            return True
        await asyncio.sleep(0.02)
    return condicao()


async def http_request(port: int, raw: bytes, *, alpn: str | None = "http/1.1") -> bytes:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    if alpn:
        ctx.set_alpn_protocols([alpn])
    reader, writer = await asyncio.open_connection(
        "127.0.0.1", port, ssl=ctx, server_hostname="poltergeist"
    )
    try:
        writer.write(raw)
        await writer.drain()
        dados = await asyncio.wait_for(reader.read(), timeout=6.0)
        return dados
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass


def parse_http(data: bytes) -> tuple[int, dict[str, str], bytes]:
    cab, _, corpo = data.partition(b"\r\n\r\n")
    linhas = cab.decode("latin-1").split("\r\n")
    status = int(linhas[0].split(" ", 2)[1]) if linhas and len(linhas[0].split(" ")) > 1 else 0
    headers: dict[str, str] = {}
    for linha in linhas[1:]:
        if ":" in linha:
            k, v = linha.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return status, headers, corpo


async def ws_connect(
    port: int,
    *,
    origin: str | None = None,
    alpn: str = "http/1.1",
) -> WsClient:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.set_alpn_protocols([alpn])
    reader, writer = await asyncio.open_connection(
        "127.0.0.1", port, ssl=ctx, server_hostname="poltergeist"
    )
    key = base64.b64encode(os.urandom(16)).decode()
    origem = origin if origin is not None else f"https://127.0.0.1:{port}"
    req = (
        "GET /ws HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        f"Origin: {origem}\r\n"
        "\r\n"
    ).encode("latin-1")
    writer.write(req)
    await writer.drain()
    resposta = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=6.0)
    status, headers, _ = parse_http(resposta + b"\r\n")
    if status != 101:
        writer.close()
        raise RuntimeError(f"upgrade recusado: {status} {headers}")
    esperado = base64.b64encode(
        hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
    ).decode()
    if headers.get("sec-websocket-accept") != esperado:
        writer.close()
        raise RuntimeError("Sec-WebSocket-Accept invalido")
    return WsClient(reader, writer)


async def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="lc-web-"))
    pin = "1234"
    record = security.save_pin(tmp / "pin.txt", pin, tls_enabled=True)
    cert = tmp / "cert.pem"
    key = tmp / "key.pem"
    security.ensure_certificate(cert, key)
    fingerprint = security.spki_fingerprint(cert)
    ctx = security.build_ssl_context(cert, key)
    devices = security.DeviceStore(tmp / "devices.json")
    limiter = security.RateLimiter(tmp / "auth_state.json")
    trust_store = trust.TrustStore(tmp / "trust.json")
    tokens = security.PairingTokens(ttl=30)
    approvals: list[dict] = []

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    args = argparse.Namespace(
        port=port,
        bind="127.0.0.1",
        discovery_port=0,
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
        tokens=tokens,
        devices=devices,
        fingerprint=fingerprint,
        activity_cb=lambda count, names: None,
        approval_cb=lambda info: approvals.append(info),
        trust_store=trust_store,
        network_cb=lambda info: None,
    )
    srv.grabber.monitor_index = 1
    listener = await asyncio.start_server(
        srv.handle_client, "127.0.0.1", port, ssl=ctx, ssl_handshake_timeout=5
    )

    raw_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    raw_ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    raw_ctx.check_hostname = False
    raw_ctx.verify_mode = ssl.CERT_NONE

    try:
        print("1) HTTP no mesmo TLS (ALPN http/1.1)")
        st, hd, corpo = parse_http(
            await http_request(
                port,
                f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode(),
            )
        )
        check("pagina inicial 200", st == 200)
        check("HTML do cliente web", b"Poltergeist" in corpo and b"/app.js" in corpo)
        check("CSP e nosniff presentes", "content-security-policy" in hd and hd.get("x-content-type-options") == "nosniff")
        check("HTML sem cache", "no-store" in hd.get("cache-control", ""))

        st_js, hd_js, corpo_js = parse_http(
            await http_request(
                port,
                f"GET /app.js HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode(),
            )
        )
        check("app.js 200", st_js == 200 and b"WebSocket" in corpo_js)
        check("app.js com MIME javascript", "javascript" in hd_js.get("content-type", ""))
        texto_js = corpo_js.decode("utf-8", "replace")

        st_css, _, corpo_css = parse_http(
            await http_request(
                port,
                f"GET /style.css HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode(),
            )
        )
        check("style.css 200", st_css == 200 and b"#stage" in corpo_css)
        texto_css = corpo_css.decode("utf-8", "replace")
        texto_html = corpo.decode("utf-8", "replace")

        check(
            "controles de touchpad, macros, teclas e ajustes no HTML",
            all(
                trecho in texto_html
                for trecho in (
                    'id="modeBtn"',
                    'id="audioBtn"',
                    'id="kbdBtn"',
                    'id="keysBtn"',
                    'id="macrosBtn"',
                    'id="settingsBtn"',
                    'id="sensRange"',
                    'id="clipAutoBtn"',
                    'id="macroForm"',
                    'data-key="esc"',
                    'data-key="f12"',
                    'data-mod="ctrl"',
                )
            ),
        )
        check(
            "cliente web fala touchpad, macros, ajustes, clipboard e audio",
            all(
                trecho in texto_js
                for trecho in (
                    't: "mr"',
                    't: "macro"',
                    't: "audio"',
                    't: "r"',
                    't: "display"',
                    't: "mon"',
                    "TYPE_AUDIO_CFG",
                    "AudioDecoder",
                    "parseMacroText",
                    "localStorage",
                    "clip_auto",
                    "sensitivity",
                    "copyToChannel",
                )
            ),
        )
        check(
            "visual do cliente mantem a identidade azul-noite e Pixelify",
            "--bg: #0b0c15" in texto_css
            and "--accent: #9dc0ee" in texto_css
            and "Pixelify Sans" in texto_css
            and ".sheet" in texto_css
            and ".toolbar" in texto_css,
        )

        st_ghost, hd_ghost, _ = parse_http(
            await http_request(
                port,
                f"GET /fantasma.png HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode(),
            )
        )
        st_icon, hd_icon, _ = parse_http(
            await http_request(
                port,
                f"GET /icone.png HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode(),
            )
        )
        st_font, hd_font, _ = parse_http(
            await http_request(
                port,
                f"GET /pixelify-sans.ttf HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode(),
            )
        )
        check(
            "assets visuais (fantasma, icone e fonte Pixelify)",
            st_ghost == 200
            and hd_ghost.get("content-type") == "image/png"
            and st_icon == 200
            and hd_icon.get("content-type") == "image/png"
            and st_font == 200
            and "font" in hd_font.get("content-type", ""),
        )

        st_head, hd_head, corpo_head = parse_http(
            await http_request(
                port,
                f"HEAD / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode(),
            )
        )
        check(
            "HEAD sem corpo e com Content-Length",
            st_head == 200 and corpo_head == b"" and int(hd_head.get("content-length", "0")) == len(corpo),
        )

        st_404, _, _ = parse_http(
            await http_request(
                port,
                f"GET /nao-existe HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode(),
            )
        )
        st_trav, _, _ = parse_http(
            await http_request(
                port,
                f"GET /../server.py HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode(),
            )
        )
        check("rota inexistente 404", st_404 == 404)
        check("path traversal nao sai da pasta web", st_trav == 404)

        st_post, hd_post, _ = parse_http(
            await http_request(
                port,
                f"POST / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode(),
            )
        )
        check("POST recusado com 405", st_post == 405 and "GET" in hd_post.get("allow", ""))

        st_ws, _, _ = parse_http(
            await http_request(
                port,
                f"GET /ws HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode(),
            )
        )
        check("GET /ws sem upgrade recusado", st_ws == 400)

        print("2) upgrade WebSocket")
        try:
            await ws_connect(port, origin="https://site-malicioso.example")
            origem_ruim = False
        except RuntimeError as exc:
            origem_ruim = "403" in str(exc)
        check("origem de outro site recusada", origem_ruim)

        # Cliente antigo/sem ALPN continua no protocolo binario cru.
        r_raw, w_raw = await asyncio.open_connection(
            "127.0.0.1", port, ssl=raw_ctx, server_hostname="poltergeist"
        )
        try:
            header = await asyncio.wait_for(r_raw.readexactly(4), timeout=6.0)
            size = struct.unpack(">I", header)[0]
            body = await r_raw.readexactly(size)
            check(
                "sem ALPN continua recebendo CHALLENGE binario",
                body[0] == MSG_CHALLENGE,
            )
        finally:
            w_raw.close()
            try:
                await w_raw.wait_closed()
            except Exception:  # noqa: BLE001
                pass

        print("3) sessao completa pelo WebSocket")
        ws = await ws_connect(port)
        try:
            mtype, payload = await ws.recv_msg()
            check("primeira mensagem e' CHALLENGE", mtype == MSG_CHALLENGE)
            chal = json.loads(payload)
            nonce = base64.b64decode(chal["nonce"])
            salt = base64.b64decode(chal["salt"])
            chave = hashlib.pbkdf2_hmac(
                "sha256", pin.encode(), salt, int(chal.get("iter", 210000)), 32
            )
            await ws.send_msg(
                MSG_HELLO,
                {
                    "v": 5,
                    "name": "Navegador",
                    "width": 1280,
                    "quality": 65,
                    "fps": 30,
                    "bitrate": 4_000_000,
                    "video": ["jpeg"],
                    "clip": False,
                    "mac": mac_b64(chave, nonce),
                },
            )
            screen = None
            vistos: list[int] = []
            for _ in range(40):
                mtype, payload = await ws.recv_msg()
                vistos.append(mtype)
                if mtype == MSG_SCREEN:
                    screen = json.loads(payload)
                    break
                if mtype == MSG_INFO:
                    info = json.loads(payload)
                    if info.get("error"):
                        raise RuntimeError(f"erro antes do SCREEN: {info['error']}")
            check(
                "SCREEN chegou pelo WebSocket (sem ajuste automatico)",
                isinstance(screen, dict)
                and screen.get("w", 0) > 0
                and "auto" not in screen,
            )
            sessoes = srv.session_list()
            check(
                "sessao registrada com IP real e nome do navegador",
                len(sessoes) == 1
                and sessoes[0].get("name") == "Navegador"
                and sessoes[0].get("ip") == "127.0.0.1",
            )

            await ws.send_msg(MSG_INPUT, {"t": "ping", "ts": 424242, "rtt": 12})
            pong = None
            for _ in range(80):
                mtype, payload = await ws.recv_msg()
                if mtype == MSG_PONG:
                    pong = json.loads(payload)
                    break
            check("PONG volta pelo WebSocket", isinstance(pong, dict) and pong.get("ts") == 424242)

            await ws.send_frame(0x9, b"vivo")
            pong_frame = None
            for _ in range(80):
                _fin, opcode, payload = await ws._read_frame()
                if opcode == 0xA:
                    pong_frame = payload
                    break
                if opcode == 0x2:
                    ws.rx.extend(payload)
                    if len(ws.rx) >= 4:
                        size = struct.unpack(">I", bytes(ws.rx[:4]))[0]
                        if size < 1 or size > 16 * 1024 * 1024:
                            raise ValueError("tamanho invalido")
                        if len(ws.rx) >= 4 + size:
                            del ws.rx[: 4 + size]
            check("websocket ping responde pong", pong_frame == b"vivo")

            print("3b) comandos do cliente web pelo WebSocket")
            class FakeMouse:
                def __init__(self) -> None:
                    self.calls: list[tuple] = []

                def set_bbox(self, bbox) -> None:
                    pass

                def move_abs(self, x: float, y: float) -> None:
                    self.calls.append(("m", round(x, 4), round(y, 4)))

                def move_rel(self, dx: float, dy: float) -> None:
                    self.calls.append(("mr", round(dx, 2), round(dy, 2)))

                def button(self, btn: str, down: bool) -> None:
                    self.calls.append(("b", btn, down))

                def click(self, btn: str = "left") -> None:
                    self.calls.append(("c", btn, 1))

                def double_click(self, btn: str = "left") -> None:
                    self.calls.append(("c", btn, 2))

                def scroll(self, dy: float, dx: float = 0.0) -> None:
                    self.calls.append(("s", round(dy, 2), round(dx, 2)))

            class FakeKeyboard:
                def __init__(self) -> None:
                    self.calls: list[tuple] = []

                def tap(self, key: str, mods=None) -> None:
                    self.calls.append(("k", key, tuple(mods or [])))

                def type_text(self, text: str) -> None:
                    self.calls.append(("kt", text))

            fake_mouse = FakeMouse()
            fake_keyboard = FakeKeyboard()
            old_mouse = srv.mouse
            old_keyboard = srv.keyboard
            old_secure = srv.secure
            old_audio = srv.__dict__.get("audio_loop")
            srv.mouse = fake_mouse
            srv.keyboard = fake_keyboard
            srv.secure = None

            async def fake_audio(conn, session) -> None:
                await conn.send_json(
                    lc_server.MSG_AUDIO_CFG,
                    {"ok": True, "codec": "opus", "rate": 48000, "ch": 2, "frame_ms": 20},
                    drain=False,
                )
                await conn.send(lc_server.MSG_AUDIO, b"\xf8\xff\xfe", drain=False)
                try:
                    while session.audio:
                        await asyncio.sleep(0.02)
                except asyncio.CancelledError:
                    raise

            srv.audio_loop = fake_audio
            try:
                await ws.send_msg(MSG_INPUT, {"t": "m", "x": 0.25, "y": 0.75})
                await ws.send_msg(MSG_INPUT, {"t": "mr", "dx": 12, "dy": -8})
                await ws.send_msg(MSG_INPUT, {"t": "b", "btn": "left", "down": True, "ts": 1})
                await ws.send_msg(MSG_INPUT, {"t": "b", "btn": "left", "down": False, "ts": 2})
                await ws.send_msg(MSG_INPUT, {"t": "c", "btn": "right", "count": 2, "ts": 3})
                await ws.send_msg(MSG_INPUT, {"t": "s", "dy": 120, "dx": 0})
                await ws.send_msg(MSG_INPUT, {"t": "k", "key": "c", "mods": ["ctrl"], "ts": 4})
                await ws.send_msg(MSG_INPUT, {"t": "kt", "text": "olá", "ts": 5})
                await ws.send_msg(
                    MSG_INPUT,
                    {"t": "macro", "s": [{"k": "v", "mods": ["ctrl"]}, {"kt": "ok"}]},
                )
                await ws.send_msg(
                    MSG_INPUT,
                    {
                        "t": "r",
                        "width": 1600,
                        "quality": 72,
                        "fps": 60,
                        "bitrate": 10_000_000,
                        "latency": "min",
                    },
                )
                esperado_rato = [
                    ("m", 0.25, 0.75),
                    ("mr", 12.0, -8.0),
                    ("b", "left", True),
                    ("b", "left", False),
                    ("c", "right", 2),
                    ("s", 120.0, 0.0),
                ]
                check(
                    "mouse absoluto, relativo, botoes, clique duplo e rolagem",
                    await esperar(lambda: fake_mouse.calls == esperado_rato),
                )
                esperado_teclado = [
                    ("k", "c", ("ctrl",)),
                    ("kt", "olá"),
                    ("k", "v", ("ctrl",)),
                    ("kt", "ok"),
                ]
                check(
                    "teclas com modificador, texto e macro",
                    await esperar(lambda: fake_keyboard.calls == esperado_teclado),
                )
                sess = next(iter(srv._sessions.values()))
                check(
                    "reconfiguracao de qualidade e latencia",
                    await esperar(
                        lambda: sess.quality == 72
                        and sess.width == 1600
                        and sess.fps == 60
                        and sess.bitrate == 10_000_000
                        and sess.low_latency is True
                    ),
                )

                await ws.send_msg(MSG_INPUT, {"t": "audio", "on": True})
                cfg_ok = False
                pacote_ok = False
                for _ in range(200):
                    mtype, payload = await ws.recv_msg()
                    if mtype == lc_server.MSG_AUDIO_CFG:
                        cfg_ok = json.loads(payload).get("ok") is True
                    elif mtype == lc_server.MSG_AUDIO:
                        pacote_ok = payload == b"\xf8\xff\xfe"
                    if cfg_ok and pacote_ok:
                        break
                check("AUDIO_CFG chega pelo WebSocket", cfg_ok)
                check("pacote Opus chega pelo WebSocket", pacote_ok)
                check("sessao marca o audio ligado", bool(sess.audio))
                await ws.send_msg(MSG_INPUT, {"t": "audio", "on": False})
                check(
                    "audio desliga pelo WebSocket",
                    await esperar(lambda: not sess.audio and sess.audio_task is None),
                )
            finally:
                srv.mouse = old_mouse
                srv.keyboard = old_keyboard
                srv.secure = old_secure
                if old_audio is None:
                    srv.__dict__.pop("audio_loop", None)
                else:
                    srv.audio_loop = old_audio
        finally:
            await ws.close()
        check("fechar WebSocket encerra a sessao", await esperar(lambda: srv.session_list() == []))

        print("4) PIN errado pelo WebSocket")
        ws2 = await ws_connect(port)
        try:
            mtype, payload = await ws2.recv_msg()
            chal = json.loads(payload)
            nonce = base64.b64decode(chal["nonce"])
            salt = base64.b64decode(chal["salt"])
            chave_ruim = hashlib.pbkdf2_hmac(
                "sha256", b"0000", salt, int(chal.get("iter", 210000)), 32
            )
            await ws2.send_msg(
                MSG_HELLO,
                {
                    "v": 5,
                    "name": "Navegador",
                    "video": ["jpeg"],
                    "mac": mac_b64(chave_ruim, nonce),
                },
            )
            erro = ""
            for _ in range(10):
                mtype, payload = await ws2.recv_msg()
                if mtype == MSG_INFO:
                    info = json.loads(payload)
                    erro = str(info.get("error", ""))
                    break
            check("PIN errado recebe erro", "autenticacao falhou" in erro)
        finally:
            await ws2.close()
        check("sessao invalida nao ficou ativa", await esperar(lambda: srv.session_list() == []))

        print("5) controles de confianca valem no cliente web")
        trust_store.set_require_approval(True)
        ws3 = await ws_connect(port)
        try:
            mtype, payload = await ws3.recv_msg()
            chal = json.loads(payload)
            nonce = base64.b64decode(chal["nonce"])
            chave = hashlib.pbkdf2_hmac(
                "sha256", pin.encode(), base64.b64decode(chal["salt"]),
                int(chal.get("iter", 210000)), 32,
            )
            await ws3.send_msg(
                MSG_HELLO,
                {
                    "v": 5,
                    "name": "Navegador",
                    "width": 1280,
                    "quality": 65,
                    "fps": 30,
                    "video": ["jpeg"],
                    "mac": mac_b64(chave, nonce),
                },
            )
            mtype, payload = await ws3.recv_msg()
            info = json.loads(payload) if payload else {}
            check(
                "aprovacao pendente chega no navegador",
                mtype == MSG_INFO
                and info.get("t") == "approval"
                and info.get("state") == "pending",
            )
            check("pedido de aprovacao chegou ao PC", await esperar(lambda: len(approvals) == 1))
            if approvals:
                check("aprovar no PC libera o navegador", srv.answer_approval(approvals[0]["id"], True))
            screen = None
            for _ in range(40):
                mtype, payload = await ws3.recv_msg()
                if mtype == MSG_SCREEN:
                    screen = json.loads(payload)
                    break
            check("SCREEN chega depois de aprovar no PC", isinstance(screen, dict))
        finally:
            await ws3.close()
        trust_store.set_require_approval(False)
        trust_store.clear_trust()
        check("fim da sessao aprovada", await esperar(lambda: srv.session_list() == []))
    finally:
        listener.close()
        try:
            await listener.wait_closed()
        except Exception:  # noqa: BLE001
            pass

    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes do cliente web passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
