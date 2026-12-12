# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cliente do pipe, usado pelo servidor de rede (sem privilegio).

Antes de mandar qualquer coisa, o cliente confere **quem** esta' do outro lado:
o processo dono do pipe precisa ser `SYSTEM`, estar em `%ProgramFiles%\\
Poltergeist` com o nome esperado e, se houver manifesto, com o hash correto.
Assim um pipe falso criado antes do servico nao recebe entrada nenhuma.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from . import acl, identity, protocol
from .pipe import PIPE_PREFIX, PipeConnection, PipeError

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000
ERROR_PIPE_BUSY = 231
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
SYSTEM_SID = "S-1-5-18"

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.WaitNamedPipeW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD)
kernel32.WaitNamedPipeW.restype = wintypes.BOOL
kernel32.CreateFileW.argtypes = (
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.POINTER(acl.SECURITY_ATTRIBUTES),
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
)
kernel32.CreateFileW.restype = wintypes.HANDLE


class ClientError(PipeError):
    """Nao foi possivel conectar ou o servidor nao passou na verificacao."""


def _open(path: str, timeout_ms: int) -> int:
    if not kernel32.WaitNamedPipeW(path, timeout_ms):
        erro = ctypes.get_last_error()
        if erro == ERROR_PIPE_BUSY:
            raise ClientError("pipe ocupado (outro cliente conectado)")
        raise ClientError(f"pipe indisponivel (erro {erro})")
    handle = kernel32.CreateFileW(
        path,
        GENERIC_READ | GENERIC_WRITE,
        0,
        None,
        OPEN_EXISTING,
        FILE_FLAG_OVERLAPPED,
        None,
    )
    if handle == INVALID_HANDLE_VALUE or not handle:
        raise ClientError(f"CreateFileW falhou (erro {ctypes.get_last_error()})")
    return handle


def verify_server(
    quem: identity.Identity,
    *,
    allowed_dir: str,
    allowed_name: str = "PoltergeistService.exe",
    expected_sha256: str | None = None,
) -> identity.Identity:
    return identity.validate_identity(
        quem,
        expected_sid=SYSTEM_SID,
        expected_session=None,
        allowed_dir=allowed_dir,
        allowed_name=allowed_name,
        expected_sha256=expected_sha256,
    )


class BrokerClient:
    def __init__(self, conn: PipeConnection, quem: identity.Identity) -> None:
        self.conn = conn
        self.server_identity = quem
        self.session = 0

    @classmethod
    def connect(
        cls,
        *,
        pipe_name: str = "poltergeist-broker-v1",
        allowed_dir: str,
        allowed_name: str = "PoltergeistService.exe",
        expected_sha256: str | None = None,
        timeout_ms: int = 5000,
    ) -> "BrokerClient":
        path = PIPE_PREFIX + pipe_name
        handle = _open(path, timeout_ms)
        conn = PipeConnection(handle)
        try:
            quem = identity.describe_pipe_server(handle)
            verify_server(
                quem,
                allowed_dir=allowed_dir,
                allowed_name=allowed_name,
                expected_sha256=expected_sha256,
            )
            return cls(conn, quem)
        except BaseException:
            conn.close()
            raise

    def hello(self, pid: int, session: int, nonce: str) -> dict:
        self.conn.send_message(0x01, protocol.hello(pid, session, nonce))
        mtype, payload = self.conn.recv_message(timeout_ms=5000)
        if mtype == 0x7F:
            erro = protocol.parse_error(payload)
            raise ClientError(f"{erro['code']}: {erro['msg']}")
        if mtype != 0x02:
            raise ClientError(f"resposta inesperada ao HELLO: {mtype:#x}")
        dados = protocol.parse_hello_ok(payload)
        self.session = dados["session"]
        return dados

    def ping(self, timestamp: int = 0) -> int:
        self.conn.send_message(0x20, protocol.ping(timestamp))
        mtype, payload = self.conn.recv_message(timeout_ms=5000)
        if mtype == 0x7F:
            erro = protocol.parse_error(payload)
            raise ClientError(f"{erro['code']}: {erro['msg']}")
        if mtype != 0x21:
            raise ClientError(f"resposta inesperada ao PING: {mtype:#x}")
        return protocol.parse_ping(payload)["ts"]

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "BrokerClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
