# SPDX-License-Identifier: AGPL-3.0-or-later
"""Energia do PC durante o acesso remoto.

Dois problemas praticos de quem controla o PC de fora de casa:

1. O Windows suspende a maquina ou apaga o monitor por inatividade local,
   mesmo com o app conectado. `keep_awake` mantem o sistema e o display
   acordados enquanto existir pelo menos uma sessao.
2. Quem controla de longe pode nao querer o conteudo visivel no ambiente
   (sala, escritorio). `monitor_off` apaga o monitor fisico; qualquer entrada
   local (mouse/teclado) ou um novo `monitor_on` acende de novo.

Nada aqui depende de privilegio de administrador.
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

# SetThreadExecutionState
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

# WM_SYSCOMMAND / SC_MONITORPOWER
WM_SYSCOMMAND = 0x0112
SC_MONITORPOWER = 0xF170
HWND_BROADCAST = 0xFFFF
MONITOR_ON = -1
MONITOR_OFF = 2

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)

_kernel32.SetThreadExecutionState.argtypes = [wintypes.ULONG]
_kernel32.SetThreadExecutionState.restype = wintypes.ULONG
_user32.SendMessageW.argtypes = [
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
_user32.SendMessageW.restype = wintypes.LPARAM


def _execution_state(flags: int) -> bool:
    return bool(_kernel32.SetThreadExecutionState(flags))


def _broadcast_monitor(state: int) -> bool:
    """Pede ao Windows para ligar/desligar o monitor.

    `SendMessage` para HWND_BROADCAST devolve 0 mesmo quando funciona (nem todo
    receptor responde), entao o retorno nao e' um indicador confiavel. Devolver
    True significa apenas que a chamada foi feita.
    """
    try:
        _user32.SendMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, state)
    except OSError:
        return False
    return True


class _Keeper:
    """Contador de sessoes com uma thread propria.

    `SetThreadExecutionState` vale por thread: o pedido precisa ser refeito
    periodicamente na mesma thread que o registrou. Uma thread daemon unica
    cuida disso e volta ao estado normal quando a ultima sessao cai.
    """

    REFRESH = 30.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self._refs = 0
        self._thread: threading.Thread | None = None
        self._active = False

    def acquire(self) -> None:
        with self._lock:
            self._refs += 1
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name="manter-acordado", daemon=True
                )
                self._thread.start()
            self._wake.notify_all()

    def release(self) -> None:
        with self._lock:
            if self._refs > 0:
                self._refs -= 1
            self._wake.notify_all()

    def _run(self) -> None:
        while True:
            with self._lock:
                while self._refs == 0:
                    if self._active:
                        self._active = False
                        _execution_state(ES_CONTINUOUS)
                    self._wake.wait()
                self._active = True
            _execution_state(
                ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
            )
            with self._lock:
                if self._refs > 0:
                    self._wake.wait(self.REFRESH)


_keeper = _Keeper()


def keep_awake() -> None:
    """Segura a suspensao e o desligamento do monitor (idempotente por sessao)."""
    _keeper.acquire()


def allow_sleep() -> None:
    """Solta o pedido anterior. Chamar mais vezes que `keep_awake` nao quebra."""
    _keeper.release()


def monitor_off() -> bool:
    """Apaga o monitor fisico (a sessao remota continua normalmente)."""
    return _broadcast_monitor(MONITOR_OFF)


def monitor_on() -> bool:
    """Acende o monitor fisico."""
    return _broadcast_monitor(MONITOR_ON)


def active_sessions() -> int:
    """Quantas sessoes estao segurando o PC acordado (para testes/logs)."""
    with _keeper._lock:
        return _keeper._refs
