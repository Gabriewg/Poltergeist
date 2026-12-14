#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Qualidade de video adaptativa pela latencia medida no app.

O app mede o RTT do ping (700 ms a cada ~2,2 s) e manda o valor junto do
proximo ping. O servidor guarda a ultima medida e, a cada janela de 2 s do
video H.264, decide se baixa ou sobe a qualidade. Assim a rede lenta deixa de
ser tratada so' pelo backlog local: o RTT inclui a ida e a volta de verdade
(ping, fila do proprio celular e decode).

Regras (com histerese para nao oscilar):

- RTT acima de `high_ms` por `down_after` janelas: desce um degrau;
- RTT abaixo de `low_ms` por `up_after` janelas: sobe um degrau;
- entre os dois: mantem (nao acumula nem strikes nem Oks);
- app antigo (sem `rtt`): a congestao local vista no backlog vale como sinal
  alto, para o servidor continuar reagindo (so' que sem subir de volta).

Tres degraus: 0 = preset do app, 1 = bitrate reduzido, 2 = bitrate reduzido e
30 fps. A resolucao continua por conta da adaptacao de custo (captura/encode).
"""

from __future__ import annotations

from dataclasses import dataclass

# Piso de bitrate: abaixo disso o 720p fica com blocos visiveis.
FLOOR_BITRATE = 1_500_000


@dataclass
class LatencyGovernor:
    """Decide o degrau de qualidade a partir do RTT medido no celular."""

    high_ms: float = 220.0
    low_ms: float = 90.0
    down_after: int = 2
    up_after: int = 6

    strikes: int = 0
    oks: int = 0
    step: int = 0

    def reset(self) -> None:
        self.strikes = 0
        self.oks = 0
        self.step = 0

    def feed(self, rtt_ms: float | None, *, congested: bool = False) -> int:
        """Registra uma janela. Devolve -1 (desceu), +1 (subiu) ou 0.

        `rtt_ms=None` significa app antigo/sem medida: usa `congested` como
        sinal ruim, mas nunca sobe de volta sozinho (nao ha' como saber que
        melhorou).
        """
        if rtt_ms is None or rtt_ms <= 0:
            if congested:
                alto, baixo = True, False
            else:
                # Sem medida: mantem o degrau atual sem acumular nada.
                self.strikes = 0
                self.oks = 0
                return 0
        else:
            alto = rtt_ms > self.high_ms
            baixo = rtt_ms < self.low_ms

        if alto:
            self.strikes += 1
            self.oks = 0
            if self.strikes < self.down_after:
                return 0
            self.strikes = 0
            if self.step >= 2:
                return 0
            self.step += 1
            return -1

        if baixo:
            self.oks += 1
            self.strikes = 0
            if self.oks < self.up_after:
                return 0
            self.oks = 0
            if self.step <= 0:
                return 0
            self.step -= 1
            return 1

        # Zona morta: nao acumula para nenhum dos lados.
        self.strikes = 0
        self.oks = 0
        return 0


def target(
    preset_fps: int,
    preset_bitrate: int,
    step: int,
    *,
    floor: int = FLOOR_BITRATE,
) -> tuple[int, int]:
    """(fps, bitrate) para o degrau. O preset e' o teto ao subir."""
    fps = max(5, min(60, int(preset_fps)))
    bitrate = max(floor, int(preset_bitrate))
    if step >= 1:
        bitrate = max(floor, int(bitrate * 0.7))
    if step >= 2:
        fps = min(fps, 30)
    return fps, bitrate
