# SPDX-License-Identifier: AGPL-3.0-or-later
"""Ciclo de vida do agente: cria na sessao ativa e derruba ao desligar.

O servico roda na sessao 0 (`SYSTEM`) e nao enxerga os desktops da sessao 1. O
agente e' um processo do mesmo executavel (`--agent`) criado com uma copia do
token `SYSTEM` e `TokenSessionId` da sessao ativa. O servico nao abre rede.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

from . import acl, config as service_config

AGENT_PIPE = r"\\.\pipe\poltergeist-agent-v1"
AGENT_ARG = "--agent"
# O broker pede um agente quando precisa (I4: sem cliente, sem agente).
_WAKE = threading.Event()


def request_agent() -> None:
    """Sinaliza ao supervisor que o broker precisa de um agente agora."""
    _WAKE.set()


STILL_ACTIVE = 259
ERROR_FILE_NOT_FOUND = 2
ERROR_PIPE_BUSY = 231
CREATE_UNICODE_ENVIRONMENT = 0x00000400
CREATE_NO_WINDOW = 0x08000000
TOKEN_ASSIGN_PRIMARY = 0x0001
TOKEN_DUPLICATE = 0x0002
TOKEN_QUERY = 0x0008
MAXIMUM_ALLOWED = 0x02000000
SECURITY_IMPERSONATION = 2
TOKEN_PRIMARY = 1
TOKEN_SESSION_ID = 12

advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
userenv = ctypes.WinDLL("userenv", use_last_error=True)


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


kernel32.GetCurrentProcess.argtypes = ()
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
kernel32.GetExitCodeProcess.restype = wintypes.BOOL
kernel32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
kernel32.TerminateProcess.restype = wintypes.BOOL
kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.WaitNamedPipeW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD)
kernel32.WaitNamedPipeW.restype = wintypes.BOOL

advapi32.OpenProcessToken.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.HANDLE),
)
advapi32.OpenProcessToken.restype = wintypes.BOOL
advapi32.DuplicateTokenEx.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.POINTER(wintypes.HANDLE),
)
advapi32.DuplicateTokenEx.restype = wintypes.BOOL
advapi32.SetTokenInformation.argtypes = (
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
)
advapi32.SetTokenInformation.restype = wintypes.BOOL
advapi32.CreateProcessAsUserW.argtypes = (
    wintypes.HANDLE,
    wintypes.LPCWSTR,
    wintypes.LPWSTR,
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.BOOL,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.LPCWSTR,
    ctypes.POINTER(STARTUPINFOW),
    ctypes.POINTER(PROCESS_INFORMATION),
)
advapi32.CreateProcessAsUserW.restype = wintypes.BOOL
userenv.CreateEnvironmentBlock.argtypes = (
    ctypes.POINTER(ctypes.c_void_p),
    wintypes.HANDLE,
    wintypes.BOOL,
)
userenv.CreateEnvironmentBlock.restype = wintypes.BOOL
userenv.DestroyEnvironmentBlock.argtypes = (ctypes.c_void_p,)
userenv.DestroyEnvironmentBlock.restype = wintypes.BOOL


class AgentProcess:
    def __init__(self, pid: int, handle: int, session: int) -> None:
        self.pid = pid
        self.handle = handle
        self.session = session

    def alive(self) -> bool:
        if not self.handle:
            return False
        codigo = wintypes.DWORD(0)
        if not kernel32.GetExitCodeProcess(self.handle, ctypes.byref(codigo)):
            return False
        return codigo.value == STILL_ACTIVE

    def stop(self) -> None:
        if self.handle:
            kernel32.TerminateProcess(self.handle, 0)
            kernel32.WaitForSingleObject(self.handle, 5000)
            kernel32.CloseHandle(self.handle)
            self.handle = None


def agent_pipe_exists() -> bool:
    """O pipe do agente ja' esta' criado? (nao consome a instancia)"""
    if kernel32.WaitNamedPipeW(AGENT_PIPE, 0):
        return True
    return ctypes.get_last_error() == ERROR_PIPE_BUSY


def spawn(session: int, log: logging.Logger) -> AgentProcess | None:
    exe = sys.executable
    if not getattr(sys, "frozen", False):
        log.warning("agente nao pode ser criado fora do .exe (execute --install com o binario)")
        return None
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(),
        TOKEN_DUPLICATE | TOKEN_QUERY | TOKEN_ASSIGN_PRIMARY,
        ctypes.byref(token),
    ):
        log.error("OpenProcessToken falhou (%s)", ctypes.get_last_error())
        return None
    primario = wintypes.HANDLE()
    env = ctypes.c_void_p()
    try:
        if not advapi32.DuplicateTokenEx(
            token,
            MAXIMUM_ALLOWED,
            None,
            SECURITY_IMPERSONATION,
            TOKEN_PRIMARY,
            ctypes.byref(primario),
        ):
            log.error("DuplicateTokenEx falhou (%s)", ctypes.get_last_error())
            return None
        sid = wintypes.DWORD(int(session))
        if not advapi32.SetTokenInformation(
            primario, TOKEN_SESSION_ID, ctypes.byref(sid), ctypes.sizeof(sid)
        ):
            log.error("SetTokenInformation(TokenSessionId) falhou (%s)", ctypes.get_last_error())
            return None
        userenv.CreateEnvironmentBlock(ctypes.byref(env), primario, False)
        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(si)
        si.lpDesktop = "winsta0\\default"
        pi = PROCESS_INFORMATION()
        linha = ctypes.create_unicode_buffer(f'"{exe}" {AGENT_ARG}')
        pasta = str(Path(exe).resolve().parent)
        ok = advapi32.CreateProcessAsUserW(
            primario,
            None,
            linha,
            None,
            None,
            False,
            CREATE_UNICODE_ENVIRONMENT | CREATE_NO_WINDOW,
            env,
            pasta,
            ctypes.byref(si),
            ctypes.byref(pi),
        )
        if not ok:
            log.error("CreateProcessAsUserW falhou (%s)", ctypes.get_last_error())
            return None
        kernel32.CloseHandle(pi.hThread)
        log.info("agente criado pid=%s sessao=%s", pi.dwProcessId, session)
        return AgentProcess(int(pi.dwProcessId), pi.hProcess, int(session))
    finally:
        if env:
            userenv.DestroyEnvironmentBlock(env)
        if primario:
            kernel32.CloseHandle(primario)
        if token:
            kernel32.CloseHandle(token)


class AgentSupervisor:
    """Cria o agente sob demanda e o derruba ao desligar/trocar de sessao."""

    def __init__(self, log: logging.Logger | None = None, interval: float = 1.0) -> None:
        self.log = log or logging.getLogger("poltergeist.service")
        self.interval = interval
        self._child: AgentProcess | None = None
        self._last_error = 0.0

    def serve(self, stop: threading.Event) -> None:
        while not stop.is_set():
            cfg = service_config.load()
            sessao = acl.active_console_session()
            if not cfg.enabled or sessao is None:
                self._stop_child()
                _WAKE.clear()
                stop.wait(self.interval)
                continue
            if self._child is not None and (
                not self._child.alive() or self._child.session != sessao
            ):
                self.log.info("agente encerrou/trocou de sessao; liberando")
                self._stop_child()
            if self._child is not None:
                # Um agente vivo ja' atende; o pedido pendente nao cria outro.
                _WAKE.clear()
            elif agent_pipe_exists():
                _WAKE.clear()
            elif _WAKE.is_set() and time.monotonic() - self._last_error >= 2.0:
                criado = spawn(sessao, self.log)
                if criado is None:
                    self._last_error = time.monotonic()
                else:
                    self._child = criado
                    _WAKE.clear()
            stop.wait(self.interval)
        self._stop_child()

    def _stop_child(self) -> None:
        if self._child is not None:
            self.log.info("encerrando agente pid=%s", self._child.pid)
            self._child.stop()
            self._child = None

    def close(self) -> None:
        self._stop_child()
