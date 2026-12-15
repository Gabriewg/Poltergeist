# SPDX-License-Identifier: AGPL-3.0-or-later
"""Vigia de travamentos do servidor.

O video ja' congelou depois de um UAC de um jeito que so' reiniciar o
`Poltergeist.exe` resolvia, e sem pilha nao havia como saber onde (captura
nativa presa? encoder? um lock?). Este modulo roda em uma thread propria,
verifica se o loop de asyncio e a captura continuam andando e, quando param,
registra a pilha de todas as threads antes de tentar a recuperacao.

As pilhas sao obtidas com `sys._current_frames()`: funciona mesmo quando a
thread esta' parada dentro de uma chamada nativa (dxcam/GDI/QSV), porque o
frame de Python que fez a chamada continua no topo.
"""

from __future__ import annotations

import sys
import threading
import time
import traceback
from collections.abc import Callable


def thread_stacks() -> str:
    """Pilha atual de todas as threads, com o nome de cada uma."""
    nomes = {t.ident: t.name for t in threading.enumerate()}
    linhas: list[str] = []
    for ident, frame in sys._current_frames().items():
        nome = nomes.get(ident, "?")
        linhas.append(f"--- thread {nome} ({ident}) ---")
        for linha in traceback.format_stack(frame):
            linhas.append(linha.rstrip("\n"))
    return "\n".join(linhas)


class StallWatchdog(threading.Thread):
    """Loga as pilhas quando o loop ou a captura param de avançar.

    `beat` devolve o instante do ultimo sinal de vida do loop; `capture_beat`
    (opcional) o da ultima captura. `on_stall` e' chamado (no maximo uma vez a
    cada `recover_interval` s) para o servidor tentar se recuperar sozinho.
    """

    def __init__(
        self,
        *,
        beat: Callable[[], float],
        log: Callable[[str], None],
        capture_beat: Callable[[], float] | None = None,
        on_stall: Callable[[], None] | None = None,
        interval: float = 1.0,
        threshold: float = 8.0,
        recover_interval: float = 30.0,
    ) -> None:
        super().__init__(name="pg-vigia", daemon=True)
        self._beat = beat
        self._log = log
        self._capture_beat = capture_beat
        self._on_stall = on_stall
        self._interval = interval
        self._threshold = threshold
        self._recover_interval = recover_interval
        self._next_recover = 0.0
        self._stop = threading.Event()
        self._avisado_loop = False
        self._avisado_captura = False

    def stop(self) -> None:
        self._stop.set()

    def _talvez_recuperar(self, motivo: str) -> None:
        agora = time.monotonic()
        if self._on_stall is None or agora < self._next_recover:
            return
        self._next_recover = agora + self._recover_interval
        self._log(f"vigia: recuperando ({motivo})")
        try:
            self._on_stall()
        except Exception as exc:  # noqa: BLE001 - o vigia nunca derruba o servidor
            self._log(f"vigia: recuperacao falhou ({exc!r})")

    def run(self) -> None:
        while not self._stop.wait(self._interval):
            agora = time.monotonic()
            parado = agora - self._beat()
            if parado > self._threshold:
                if not self._avisado_loop:
                    self._avisado_loop = True
                    self._log(
                        f"vigia: loop parado ha {parado:.1f}s; pilhas:\n"
                        f"{thread_stacks()}"
                    )
                self._talvez_recuperar("loop")
            elif self._avisado_loop:
                self._avisado_loop = False
                self._log("vigia: o loop voltou a andar")

            if self._capture_beat is None:
                continue
            parado_cap = agora - self._capture_beat()
            if parado_cap > self._threshold:
                if not self._avisado_captura:
                    self._avisado_captura = True
                    self._log(
                        f"vigia: captura parada ha {parado_cap:.1f}s; pilhas:\n"
                        f"{thread_stacks()}"
                    )
                self._talvez_recuperar("captura")
            elif self._avisado_captura:
                self._avisado_captura = False
                self._log("vigia: a captura voltou a andar")
