# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cliente web: HTTP + WebSocket na mesma porta TLS do servidor.

O navegador fala HTTPS/WSS usando o mesmo certificado do app Android. Para
separar os dois protocolos sem abrir outra porta, o handshake TLS anuncia
ALPN `http/1.1`: navegadores escolhem esse protocolo e caem aqui; o app e o
cliente Python nao anunciam ALPN e continuam no protocolo binario de sempre.

Depois do upgrade para WebSocket, cada conexao vira um transporte virtual
(`_VirtualReader`/`_VirtualWriter`) ligado ao `Server.handle_client`: o
navegador passa pelas mesmas regras de PIN, TLS, confianca, aprovacao no PC,
bloqueio, modo viagem e limites de sessao do app Android. Nada de autenticacao
paralela ou porta extra.

Protocolo no WebSocket: o mesmo binario do servidor (`[tam][tipo][payload]`)
em frames binarios; o JavaScript junta os bytes e interpreta as mensagens.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import struct
from pathlib import Path
from urllib.parse import urlsplit

WEB_ROOT = Path(__file__).resolve().parent / "web"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

MAX_HEADER_BYTES = 16 * 1024
MAX_WS_MESSAGE = 2 * 1024 * 1024
DRAIN_HIGH = 64 * 1024
HTTP_TIMEOUT = 10.0

_ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/fantasma.png": ("fantasma.png", "image/png"),
    "/icone.png": ("icone.png", "image/png"),
    "/pixelify-sans.ttf": ("pixelify-sans.ttf", "font/ttf"),
}

_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' blob: data:; "
    "connect-src 'self' wss:; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


# ------------------------------------------------------------------ HTTP


def _response(
    status: int,
    reason: str,
    body: bytes = b"",
    content_type: str = "text/plain; charset=utf-8",
    extra: dict[str, str] | None = None,
    *,
    head: bool = False,
) -> bytes:
    headers = {
        "Content-Type": content_type,
        "Content-Length": str(len(body)),
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
    }
    if content_type.startswith("text/html"):
        headers["Content-Security-Policy"] = _CONTENT_SECURITY_POLICY
    if extra:
        headers.update(extra)
    lines = [f"HTTP/1.1 {status} {reason}"]
    lines.extend(f"{key}: {value}" for key, value in headers.items())
    head_bytes = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
    return head_bytes + (b"" if head else body)


async def _read_request(reader: asyncio.StreamReader) -> tuple[str, str, dict[str, str]]:
    data = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HTTP_TIMEOUT)
    if len(data) > MAX_HEADER_BYTES:
        raise ValueError("cabecalho grande demais")
    text = data.decode("latin-1", errors="replace")
    linhas = text.split("\r\n")
    if not linhas or not linhas[0]:
        raise ValueError("requisicao vazia")
    partes = linhas[0].split(" ")
    if len(partes) < 2:
        raise ValueError("linha de requisicao invalida")
    method, target = partes[0].upper(), partes[1]
    headers: dict[str, str] = {}
    for linha in linhas[1:]:
        if not linha or ":" not in linha:
            continue
        nome, valor = linha.split(":", 1)
        chave = nome.strip().lower()
        if chave:
            headers[chave] = valor.strip()
    return method, target, headers


def _asset_bytes(nome: str) -> bytes | None:
    caminho = (WEB_ROOT / nome).resolve()
    try:
        caminho.relative_to(WEB_ROOT.resolve())
    except ValueError:
        return None
    try:
        return caminho.read_bytes()
    except OSError:
        return None


async def _send(
    writer: asyncio.StreamWriter,
    data: bytes,
) -> None:
    writer.write(data)
    try:
        await writer.drain()
    except (ConnectionError, OSError):
        pass


async def _close_writer(writer: asyncio.StreamWriter) -> None:
    try:
        writer.close()
        await writer.wait_closed()
    except Exception:  # noqa: BLE001
        pass


async def handle_http(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    server,
    ip: str,
    port: int,
) -> None:
    """Atende uma requisicao HTTP(S): pagina estatica, assets ou WebSocket."""
    try:
        try:
            method, target, headers = await _read_request(reader)
        except (
            asyncio.TimeoutError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            ValueError,
        ):
            return

        caminho = urlsplit(target).path
        head = method == "HEAD"

        if caminho == "/ws":
            await _handle_upgrade(reader, writer, headers, server, ip, port)
            return

        if method not in ("GET", "HEAD"):
            await _send(
                writer,
                _response(405, "Method Not Allowed", b"metodo nao permitido",
                          extra={"Allow": "GET, HEAD"}),
            )
            return

        if caminho == "/health":
            await _send(
                writer,
                _response(200, "OK", b"ok", extra={"Content-Type": "text/plain"}),
                )
            return

        if caminho == "/favicon.ico":
            await _send(writer, _response(204, "No Content", b"", "text/plain"))
            return

        rota = _ASSETS.get(caminho)
        if rota is None:
            await _send(writer, _response(404, "Not Found", b"nao encontrado"))
            return

        nome, content_type = rota
        corpo = _asset_bytes(nome)
        if corpo is None:
            await _send(
                writer,
                _response(503, "Service Unavailable", b"cliente web ausente"),
            )
            return
        await _send(writer, _response(200, "OK", corpo, content_type, head=head))
    except (ConnectionError, OSError):
        pass
    finally:
        await _close_writer(writer)


# ------------------------------------------------------------------ WebSocket


async def _ws_send_frame(
    writer: asyncio.StreamWriter,
    lock: asyncio.Lock,
    opcode: int,
    payload: bytes = b"",
) -> None:
    tamanho = len(payload)
    if tamanho < 126:
        header = bytes((0x80 | opcode, tamanho))
    elif tamanho <= 0xFFFF:
        header = struct.pack(">BBH", 0x80 | opcode, 126, tamanho)
    else:
        header = struct.pack(">BBQ", 0x80 | opcode, 127, tamanho)
    async with lock:
        writer.write(header + payload)
        await writer.drain()


async def _ws_close(
    writer: asyncio.StreamWriter,
    lock: asyncio.Lock,
    code: int = 1000,
    reason: str = "",
) -> None:
    try:
        await _ws_send_frame(writer, lock, 0x8, struct.pack(">H", code) + reason.encode())
    except Exception:  # noqa: BLE001
        pass


async def _ws_read_frame(
    reader: asyncio.StreamReader,
) -> tuple[bool, int, bytes]:
    head = await reader.readexactly(2)
    b1, b2 = head[0], head[1]
    fin = bool(b1 & 0x80)
    if b1 & 0x70:
        raise ValueError("bits reservados ligados")
    opcode = b1 & 0x0F
    mascarado = bool(b2 & 0x80)
    if not mascarado:
        raise ValueError("frame do cliente sem mascara")
    tamanho = b2 & 0x7F
    if tamanho == 126:
        (tamanho,) = struct.unpack(">H", await reader.readexactly(2))
    elif tamanho == 127:
        (tamanho,) = struct.unpack(">Q", await reader.readexactly(8))
    if tamanho > MAX_WS_MESSAGE:
        raise ValueError("frame grande demais")
    mascara = await reader.readexactly(4)
    payload = await reader.readexactly(tamanho) if tamanho else b""
    if payload:
        dados = bytearray(payload)
        for i in range(len(dados)):
            dados[i] ^= mascara[i & 3]
        payload = bytes(dados)
    return fin, opcode, payload


class _VirtualReader:
    """StreamReader em memoria alimentado pelos frames do WebSocket."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._event = asyncio.Event()
        self._eof = False

    def feed(self, data: bytes) -> None:
        if not data:
            return
        self._buf.extend(data)
        self._event.set()

    def eof(self) -> None:
        self._eof = True
        self._event.set()

    async def readexactly(self, n: int) -> bytes:
        if n < 0:
            raise ValueError("leitura negativa")
        while len(self._buf) < n:
            if self._eof:
                parcial = bytes(self._buf)
                self._buf.clear()
                raise asyncio.IncompleteReadError(parcial, n)
            self._event.clear()
            if len(self._buf) >= n or self._eof:
                continue
            await self._event.wait()
        dados = bytes(self._buf[:n])
        del self._buf[:n]
        return dados


class _BacklogTransport:
    def __init__(self, owner: "_VirtualWriter") -> None:
        self._owner = owner

    def get_write_buffer_size(self) -> int:
        return self._owner.backlog()


class _VirtualWriter:
    """StreamWriter em memoria: bytes do protocolo viram frames binarios."""

    def __init__(self, ip: str, port: int) -> None:
        self.ip = ip
        self.port = port
        self.transport = _BacklogTransport(self)
        self._pending = bytearray()
        self._inflight = 0
        self._data = asyncio.Event()
        self._space = asyncio.Event()
        self._closed = False
        self._closed_event = asyncio.Event()

    def get_extra_info(self, name: str, default=None):
        if name == "peername":
            return (self.ip, self.port)
        return default

    def write(self, data: bytes) -> None:
        if self._closed or not data:
            return
        self._pending.extend(data)
        self._data.set()

    async def drain(self) -> None:
        while not self._closed and self.backlog() > DRAIN_HIGH:
            self._space.clear()
            if self.backlog() <= DRAIN_HIGH or self._closed:
                break
            await self._space.wait()
        if self._closed:
            raise ConnectionResetError("conexao web encerrada")

    def close(self) -> None:
        self._closed = True
        self._closed_event.set()
        self._data.set()
        self._space.set()

    def is_closing(self) -> bool:
        return self._closed

    async def wait_closed(self) -> None:
        await self._closed_event.wait()

    def backlog(self) -> int:
        return len(self._pending) + self._inflight

    def take(self) -> bytes | None:
        if not self._pending:
            return None
        chunk = bytes(self._pending)
        self._pending.clear()
        self._inflight = len(chunk)
        self._data.clear()
        return chunk

    def sent(self) -> None:
        self._inflight = 0
        self._space.set()


async def _pump_virtual_out(
    vwriter: _VirtualWriter,
    writer: asyncio.StreamWriter,
    lock: asyncio.Lock,
) -> None:
    while True:
        if vwriter._pending:  # noqa: SLF001 - mesmo modulo
            chunk = vwriter.take()
            if chunk:
                try:
                    await _ws_send_frame(writer, lock, 0x2, chunk)
                finally:
                    vwriter.sent()
            continue
        if vwriter._closed:
            return
        vwriter._data.clear()
        if vwriter._pending or vwriter._closed:
            continue
        await vwriter._data.wait()


async def _pump_ws_in(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    lock: asyncio.Lock,
    vreader: _VirtualReader,
) -> None:
    fragmento: bytearray | None = None
    fragmento_binario = False
    try:
        while True:
            fin, opcode, payload = await _ws_read_frame(reader)
            if opcode == 0x8:  # close
                vreader.eof()
                return
            if opcode == 0x9:  # ping
                if len(payload) <= 125:
                    await _ws_send_frame(writer, lock, 0xA, payload)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode in (0x1, 0x2):
                if fragmento is not None:
                    await _ws_close(writer, lock, 1002, "fragmentacao invalida")
                    vreader.eof()
                    return
                if opcode == 0x1:
                    # O cliente web so manda binario; texto e' recusado.
                    await _ws_close(writer, lock, 1003, "use frames binarios")
                    vreader.eof()
                    return
                if fin:
                    vreader.feed(payload)
                else:
                    fragmento = bytearray(payload)
                    fragmento_binario = True
                    if len(fragmento) > MAX_WS_MESSAGE:
                        raise ValueError("mensagem grande demais")
                continue
            if opcode == 0x0:
                if fragmento is None or not fragmento_binario:
                    await _ws_close(writer, lock, 1002, "continuacao inesperada")
                    vreader.eof()
                    return
                fragmento.extend(payload)
                if len(fragmento) > MAX_WS_MESSAGE:
                    raise ValueError("mensagem grande demais")
                if fin:
                    vreader.feed(bytes(fragmento))
                    fragmento = None
                continue
            await _ws_close(writer, lock, 1002, "opcode invalido")
            vreader.eof()
            return
    except (asyncio.IncompleteReadError, ConnectionError, OSError):
        vreader.eof()
    except asyncio.CancelledError:
        vreader.eof()
        raise
    except Exception:  # noqa: BLE001
        try:
            await _ws_close(writer, lock, 1002, "frame invalido")
        except Exception:  # noqa: BLE001
            pass
        vreader.eof()


async def _handle_upgrade(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    headers: dict[str, str],
    server,
    ip: str,
    port: int,
) -> None:
    upgrade = headers.get("upgrade", "").lower()
    conexao = headers.get("connection", "").lower()
    chave = headers.get("sec-websocket-key", "")
    versao = headers.get("sec-websocket-version", "")
    host = headers.get("host", "")
    origem = headers.get("origin", "")

    if (
        upgrade != "websocket"
        or "upgrade" not in conexao
        or not chave
        or versao != "13"
        or not host
    ):
        await _send(
            writer,
            _response(400, "Bad Request", b"upgrade websocket invalido"),
        )
        return

    # Impede que uma pagina de outro site use o navegador para falar com o PC.
    esperado = f"https://{host}"
    if origem and origem.rstrip("/") != esperado:
        await _send(
            writer,
            _response(403, "Forbidden", b"origem nao permitida"),
        )
        return

    accept = base64.b64encode(
        hashlib.sha1((chave + WS_GUID).encode("ascii")).digest()
    ).decode("ascii")
    resposta = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n"
        "\r\n"
    ).encode("latin-1")
    await _send(writer, resposta)

    lock = asyncio.Lock()
    vreader = _VirtualReader()
    vwriter = _VirtualWriter(ip, port)
    in_task = asyncio.create_task(_pump_ws_in(reader, writer, lock, vreader))
    out_task = asyncio.create_task(_pump_virtual_out(vwriter, writer, lock))

    try:
        await server.handle_client(vreader, vwriter)
    except Exception:  # noqa: BLE001 - a sessao ja' fecha no finally dela
        pass
    finally:
        vreader.eof()
        vwriter.close()
        try:
            await asyncio.wait_for(out_task, timeout=3.0)
        except Exception:  # noqa: BLE001
            out_task.cancel()
        await _ws_close(writer, lock, 1000, "")
        in_task.cancel()
        try:
            await in_task
        except BaseException:  # noqa: BLE001
            pass
