# SPDX-License-Identifier: AGPL-3.0-or-later
"""Servidor/cliente do named pipe local (modo mensagem, I/O sobreposto).

O pipe e' exclusivo da maquina (`PIPE_REJECT_REMOTE_CLIENTS`), usa
`FILE_FLAG_FIRST_PIPE_INSTANCE` para impedir que outro processo crie o pipe
antes do servico e recebe a DACL montada em `acl.build_sddl`.
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

from . import acl, framing, identity

PIPE_ACCESS_DUPLEX = 0x00000003
FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
FILE_FLAG_OVERLAPPED = 0x40000000
PIPE_TYPE_MESSAGE = 0x00000004
PIPE_READMODE_MESSAGE = 0x00000002
PIPE_WAIT = 0x00000000
PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
PIPE_UNLIMITED_INSTANCES = 255

ERROR_PIPE_CONNECTED = 535
ERROR_IO_PENDING = 997
ERROR_MORE_DATA = 234
ERROR_BROKEN_PIPE = 109
ERROR_PIPE_NOT_CONNECTED = 233
ERROR_OPERATION_ABORTED = 995
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258

PIPE_PREFIX = r"\\.\pipe\\"
DEFAULT_BUFFER = framing.MAX_CONTROL


class PipeError(RuntimeError):
    """Falha de I/O no pipe."""


class PipeClosed(PipeError):
    """O outro lado desconectou ou o servico esta parando."""


class PipeTimeout(PipeError):
    """Tempo esgotado na operacao."""


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


kernel32.CreateNamedPipeW.argtypes = (
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.POINTER(acl.SECURITY_ATTRIBUTES),
)
kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
kernel32.ConnectNamedPipe.argtypes = (
    wintypes.HANDLE,
    ctypes.POINTER(OVERLAPPED),
)
kernel32.ConnectNamedPipe.restype = wintypes.BOOL
kernel32.DisconnectNamedPipe.argtypes = (wintypes.HANDLE,)
kernel32.DisconnectNamedPipe.restype = wintypes.BOOL
kernel32.ReadFile.argtypes = (
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(OVERLAPPED),
)
kernel32.ReadFile.restype = wintypes.BOOL
kernel32.WriteFile.argtypes = (
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(OVERLAPPED),
)
kernel32.WriteFile.restype = wintypes.BOOL
kernel32.GetOverlappedResult.argtypes = (
    wintypes.HANDLE,
    ctypes.POINTER(OVERLAPPED),
    ctypes.POINTER(wintypes.DWORD),
    wintypes.BOOL,
)
kernel32.GetOverlappedResult.restype = wintypes.BOOL
kernel32.CancelIoEx.argtypes = (wintypes.HANDLE, ctypes.POINTER(OVERLAPPED))
kernel32.CancelIoEx.restype = wintypes.BOOL
kernel32.CreateEventW.argtypes = (
    ctypes.c_void_p,
    wintypes.BOOL,
    wintypes.BOOL,
    wintypes.LPCWSTR,
)
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.ResetEvent.argtypes = (wintypes.HANDLE,)
kernel32.ResetEvent.restype = wintypes.BOOL
kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.CloseHandle.restype = wintypes.BOOL


class _Overlapped:
    def __init__(self) -> None:
        self.event = kernel32.CreateEventW(None, True, False, None)
        if not self.event:
            raise OSError(ctypes.get_last_error(), "CreateEventW falhou")
        self.ov = OVERLAPPED()
        self.ov.hEvent = self.event

    def reset(self) -> None:
        kernel32.ResetEvent(self.event)
        self.ov = OVERLAPPED()
        self.ov.hEvent = self.event

    def wait(self, timeout_ms: int, stop: threading.Event | None) -> str:
        """Aguarda o evento em fatias curtas para conseguir parar o servico."""
        restante = timeout_ms
        fatia = 250 if stop is not None else max(timeout_ms, 1)
        while True:
            if stop is not None and stop.is_set():
                return "stop"
            passo = min(fatia, restante) if restante else fatia
            rc = kernel32.WaitForSingleObject(self.event, passo)
            if rc == WAIT_OBJECT_0:
                return "ok"
            if rc != WAIT_TIMEOUT:
                raise OSError(ctypes.get_last_error(), "WaitForSingleObject falhou")
            if restante:
                restante -= passo
                if restante <= 0:
                    return "timeout"

    def close(self) -> None:
        if self.event:
            kernel32.CloseHandle(self.event)
            self.event = None


class PipeConnection:
    """Uma conexao ja estabelecida."""

    def __init__(
        self,
        handle: int,
        *,
        stop: threading.Event | None = None,
        name: str = "",
        buffer: int = DEFAULT_BUFFER,
    ) -> None:
        self.handle = handle
        self.stop = stop
        self.name = name
        self.buffer = buffer
        self.overlapped = _Overlapped()
        self._closed = False

    # ------------------------------------------------------------ I/O

    def recv(self, *, max_bytes: int = DEFAULT_BUFFER, timeout_ms: int = 5000) -> bytes:
        if max_bytes < 1 or max_bytes > framing.MAX_FRAME:
            raise ValueError("max_bytes fora da faixa")
        self.overlapped.reset()
        buf = ctypes.create_string_buffer(max_bytes)
        lidos = wintypes.DWORD(0)
        ok = kernel32.ReadFile(
            self.handle, buf, max_bytes, ctypes.byref(lidos), ctypes.byref(self.overlapped.ov)
        )
        if not ok:
            erro = ctypes.get_last_error()
            if erro == ERROR_MORE_DATA:
                self._cancel()
                raise framing.FrameError("mensagem maior que o buffer do pipe")
            if erro != ERROR_IO_PENDING:
                self._raise_io(erro, "ReadFile")
            estado = self.overlapped.wait(timeout_ms, self.stop)
            if estado == "timeout":
                self._cancel()
                raise PipeTimeout("timeout de leitura no pipe")
            if estado == "stop":
                self._cancel()
                raise PipeClosed("servico parando")
            if not kernel32.GetOverlappedResult(
                self.handle, ctypes.byref(self.overlapped.ov), ctypes.byref(lidos), False
            ):
                self._raise_io(ctypes.get_last_error(), "GetOverlappedResult(leitura)")
        if lidos.value == 0:
            raise PipeClosed("cliente desconectou")
        return buf.raw[: lidos.value]

    def send(self, data: bytes, *, timeout_ms: int = 5000) -> None:
        if not data:
            raise ValueError("mensagem vazia")
        if len(data) > framing.MAX_FRAME:
            raise framing.FrameError("mensagem grande demais")
        self.overlapped.reset()
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        escritos = wintypes.DWORD(0)
        ok = kernel32.WriteFile(
            self.handle, buf, len(data), ctypes.byref(escritos), ctypes.byref(self.overlapped.ov)
        )
        if not ok:
            erro = ctypes.get_last_error()
            if erro != ERROR_IO_PENDING:
                self._raise_io(erro, "WriteFile")
            estado = self.overlapped.wait(timeout_ms, self.stop)
            if estado == "timeout":
                self._cancel()
                raise PipeTimeout("timeout de escrita no pipe")
            if estado == "stop":
                self._cancel()
                raise PipeClosed("servico parando")
            if not kernel32.GetOverlappedResult(
                self.handle, ctypes.byref(self.overlapped.ov), ctypes.byref(escritos), False
            ):
                self._raise_io(ctypes.get_last_error(), "GetOverlappedResult(escrita)")
        if escritos.value != len(data):
            raise PipeError(f"escrita parcial: {escritos.value}/{len(data)}")

    def send_message(
        self, mtype: int, payload: bytes = b"", *, max_size: int | None = None
    ) -> None:
        # Quadros de video passam do limite de controle (64 KiB): sem isso o
        # agente gerava o quadro e fechava a conexao ao tentar envia-lo.
        if max_size is None:
            max_size = (
                framing.MAX_FRAME if mtype == framing.FRAME else framing.MAX_CONTROL
            )
        self.send(framing.pack(mtype, payload, max_size=max_size))

    def recv_message(
        self, *, max_bytes: int = DEFAULT_BUFFER, timeout_ms: int = 5000
    ) -> tuple[int, bytes]:
        return framing.unpack(
            self.recv(max_bytes=max_bytes, timeout_ms=timeout_ms), max_size=max_bytes
        )

    # ------------------------------------------------------- identidade

    def client_identity(self) -> identity.Identity:
        return identity.describe_pipe_client(self.handle)

    def server_pid(self) -> int:
        return identity.pipe_server_pid(self.handle)

    # ---------------------------------------------------------- fechar

    def _cancel(self) -> None:
        kernel32.CancelIoEx(self.handle, ctypes.byref(self.overlapped.ov))

    def _raise_io(self, erro: int, onde: str) -> None:
        if erro in (ERROR_BROKEN_PIPE, ERROR_PIPE_NOT_CONNECTED, ERROR_OPERATION_ABORTED):
            raise PipeClosed(f"{onde}: conexao encerrada (erro {erro})")
        raise OSError(erro, f"{onde} falhou")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            kernel32.DisconnectNamedPipe(self.handle)
        finally:
            kernel32.CloseHandle(self.handle)
            self.overlapped.close()
            self.handle = None

    def __enter__(self) -> "PipeConnection":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class PipeServer:
    """Cria o pipe com ACL e entrega conexoes uma de cada vez."""

    def __init__(
        self,
        pipe_name: str = "poltergeist-broker-v1",
        *,
        sddl: str,
        stop: threading.Event | None = None,
        buffer: int = DEFAULT_BUFFER,
        require_user: bool = True,
    ) -> None:
        if not pipe_name or "\\" in pipe_name or "/" in pipe_name:
            raise ValueError("nome do pipe invalido")
        self.pipe_name = pipe_name
        self.path = PIPE_PREFIX + pipe_name
        self.sddl = acl.validate_sddl(sddl, require_user=require_user)
        self.require_user = require_user
        self.stop = stop or threading.Event()
        self.buffer = buffer
        self.handle = None
        self._sd = None
        self._first = True
        self._closed = False
        self._lock = threading.Lock()
        self._create()

    def _create(self) -> None:
        sa, sd = acl.make_security_attributes(self.sddl, require_user=self.require_user)
        flags = PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED
        if self._first:
            flags |= FILE_FLAG_FIRST_PIPE_INSTANCE
        modo = PIPE_TYPE_MESSAGE | PIPE_READMODE_MESSAGE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS
        handle = kernel32.CreateNamedPipeW(
            self.path,
            flags,
            modo,
            PIPE_UNLIMITED_INSTANCES,
            self.buffer,
            self.buffer,
            0,
            ctypes.byref(sa),
        )
        if handle == acl.INVALID_HANDLE_VALUE or not handle:
            erro = ctypes.get_last_error()
            acl.free_security_descriptor(sd)
            raise OSError(erro, f"CreateNamedPipeW({self.path}) falhou")
        self.handle = handle
        self._sd = sd
        self._first = False

    def accept(self, *, timeout_ms: int = 0) -> PipeConnection | None:
        """Aguarda um cliente. `timeout_ms=0` espera ate' parar."""
        with self._lock:
            if self._closed:
                raise PipeClosed("pipe fechado")
            handle = self.handle
        if not handle:
            raise PipeClosed("sem instancia do pipe")
        overlapped = _Overlapped()
        try:
            ok = kernel32.ConnectNamedPipe(handle, ctypes.byref(overlapped.ov))
            if not ok:
                erro = ctypes.get_last_error()
                if erro == ERROR_PIPE_CONNECTED:
                    ok = True
                elif erro == ERROR_IO_PENDING:
                    estado = overlapped.wait(timeout_ms, self.stop)
                    if estado == "stop":
                        kernel32.CancelIoEx(handle, ctypes.byref(overlapped.ov))
                        raise PipeClosed("servico parando")
                    if estado == "timeout":
                        kernel32.CancelIoEx(handle, ctypes.byref(overlapped.ov))
                        return None
                    lidos = wintypes.DWORD(0)
                    ok = bool(
                        kernel32.GetOverlappedResult(
                            handle, ctypes.byref(overlapped.ov), ctypes.byref(lidos), False
                        )
                    )
                    if not ok:
                        erro = ctypes.get_last_error()
                        if erro in (ERROR_OPERATION_ABORTED, ERROR_BROKEN_PIPE):
                            raise PipeClosed("conexao cancelada")
                        raise OSError(erro, "ConnectNamedPipe falhou")
                else:
                    raise OSError(erro, "ConnectNamedPipe falhou")
            with self._lock:
                self.handle = None
            conn = PipeConnection(
                handle, stop=self.stop, name=self.pipe_name, buffer=self.buffer
            )
            try:
                self._create()
            except OSError:
                conn.close()
                raise
            return conn
        finally:
            overlapped.close()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            handle, self.handle = self.handle, None
        if handle:
            kernel32.CancelIoEx(handle, None)
            kernel32.CloseHandle(handle)
        if self._sd:
            acl.free_security_descriptor(self._sd)
            self._sd = None

    def __enter__(self) -> "PipeServer":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
