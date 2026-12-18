#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Qualidade de video adaptativa: latencia, vazao medida e escada de resolucao.

O app mede o RTT do ping (700 ms a cada ~2,2 s) e manda o valor junto do
proximo ping. O servidor guarda a ultima medida e, a cada janela de 2 s do
video H.264, decide se baixa ou sobe a qualidade. Assim a rede lenta deixa de
ser tratada so' pelo backlog local: o RTT inclui a ida e a volta de verdade
(ping, fila do proprio celular e decode).

Sinais por janela:

- RTT acima de `high_ms` (ou congestionamento local no backlog): rede ruim;
- custo de captura/encode acima do intervalo do quadro: maquina sem folga
  (cai direto para a proxima resolucao, porque cortar bitrate nao ajuda CPU);
- RTT abaixo de `low_ms` sem congestao nem custo: janela boa.

Regras (com histerese para nao oscilar):

- sinal ruim por `down_after` janelas: AIMD multiplicativo no bitrate (x0,7),
  limitado pela vazao realmente enviada quando houve congestionamento local;
- ao chegar no piso de multiplicador (0,5), desce um degrau da escada de
  resolucao e reorganiza o multiplicador para manter o bitrate mais baixo;
- so' depois do ultimo degrau de resolucao (640px de largura) e' que o fps
  cai para 30 (presets que ja' sao 30 fps nao mudam);
- sinal bom por `up_after` janelas: AIMD aditivo no bitrate (+0,2), depois
  devolve o fps e por fim sobe a resolucao, sempre com multiplicador reduzido
  para nao dar um salto de banda;
- entre os dois limites de RTT: mantem (zona morta, nao acumula nada);
- app antigo (sem `rtt`): a congestao local vista no backlog e o custo
  continuam valendo como sinal ruim, mas nunca sobe sozinho.
"""

from __future__ import annotations

from dataclasses import dataclass

# Piso de bitrate: abaixo disso ate' 640p fica com blocos visiveis.
FLOOR_BITRATE = 1_500_000

# Escada de resolucao (larguras abaixo do preset, na ordem em que cai).
RES_WIDTHS = (1280, 960, 640)

# Multiplicador minimo antes de descer um degrau de resolucao.
MIN_SCALE = 0.5

# Fatores AIMD e de fps.
DOWN_FACTOR = 0.7
UP_STEP = 0.2
FPS_DOWN_FACTOR = 0.7
RUNG_UP_SCALE = 0.7


def resolution_widths(preset_width: int) -> tuple[int, ...]:
    """Larguras da escada: preset e depois 1280/960/640, sem repetir/subir."""
    base = max(320, int(preset_width))
    out = [base]
    for w in RES_WIDTHS:
        if w < out[-1]:
            out.append(w)
    return tuple(out)


def rung_width(preset_width: int, rung: int) -> int:
    """Largura do degrau (degraus fora da faixa sao limitados ao extremo)."""
    widths = resolution_widths(preset_width)
    return widths[min(max(0, int(rung)), len(widths) - 1)]


def rung_bitrate(
    preset_bitrate: int, preset_width: int, width: int, *, floor: int = FLOOR_BITRATE
) -> int:
    """Bitrate base de uma resolucao, proporcional a area (largura^2)."""
    ratio = min(1.0, max(0.0, float(width)) / max(1, int(preset_width)))
    return max(int(floor), int(int(preset_bitrate) * ratio * ratio))


@dataclass
class QualityGovernor:
    """Decide resolucao, fps e bitrate a partir de RTT/vazao/custo."""

    high_ms: float = 220.0
    low_ms: float = 90.0
    down_after: int = 2
    up_after: int = 6
    down_factor: float = DOWN_FACTOR
    up_step: float = UP_STEP
    min_scale: float = MIN_SCALE
    fps_down_factor: float = FPS_DOWN_FACTOR
    rung_up_scale: float = RUNG_UP_SCALE

    strikes: int = 0
    oks: int = 0
    rung: int = 0
    scale: float = 1.0
    fps_down: bool = False

    def reset(self) -> None:
        self.strikes = 0
        self.oks = 0
        self.rung = 0
        self.scale = 1.0
        self.fps_down = False

    # ------------------------------------------------------------- calculo

    def _base_bitrate(
        self, preset_width: int, preset_fps: int, preset_bitrate: int
    ) -> int:
        width = rung_width(preset_width, self.rung)
        base = rung_bitrate(preset_bitrate, preset_width, width)
        if self.fps_down and int(preset_fps) > 30:
            base = max(
                FLOOR_BITRATE, int(round(base * self.fps_down_factor))
            )
        return base

    def plan(
        self,
        preset_width: int,
        preset_fps: int,
        preset_bitrate: int,
    ) -> tuple[int, int, int]:
        """(largura, fps, bitrate) correspondentes ao estado atual."""
        width = rung_width(preset_width, self.rung)
        fps = max(5, min(60, int(preset_fps)))
        base = self._base_bitrate(preset_width, preset_fps, preset_bitrate)
        if self.fps_down and fps > 30:
            fps = 30
        bitrate = max(FLOOR_BITRATE, int(round(base * self.scale)))
        return width, fps, bitrate

    def _scale_after_rung_down(self, old_scale: float, ratio_sq: float) -> float:
        """Multiplicador ao descer de resolucao: mantem a queda de bitrate."""
        novo = old_scale / max(ratio_sq, 1e-6) * self.down_factor
        return max(self.min_scale, min(1.0, round(novo, 4)))

    # ------------------------------------------------------------- decisao

    def _down(
        self,
        *,
        cost_high: bool,
        congested: bool,
        throughput_kbps: float | None,
        preset_width: int,
        preset_fps: int,
        preset_bitrate: int,
    ) -> int:
        widths = resolution_widths(preset_width)
        # Custo de captura/encode: cortar bitrate nao resolve; desce a
        # resolucao direto (e o fps so' depois do ultimo degrau).
        if cost_high:
            if self.rung < len(widths) - 1:
                old_w = rung_width(preset_width, self.rung)
                old_scale = self.scale
                self.rung += 1
                new_w = rung_width(preset_width, self.rung)
                ratio_sq = (new_w / max(1, old_w)) ** 2
                self.scale = self._scale_after_rung_down(old_scale, ratio_sq)
                return -1
            if not self.fps_down and int(preset_fps) > 30:
                self.fps_down = True
                return -1

        # AIMD multiplicativo no bitrate.
        novo = max(self.min_scale, round(self.scale * self.down_factor, 4))
        if throughput_kbps is not None and throughput_kbps > 0 and congested:
            # Vazao medida sob backlog: o que passou pela rede e' o teto real.
            base = self._base_bitrate(
                preset_width, preset_fps, preset_bitrate
            )
            cap_scale = (float(throughput_kbps) * 1000.0 * 0.9) / max(1, base)
            novo = max(self.min_scale, min(novo, cap_scale))
        if novo < self.scale - 1e-6:
            self.scale = novo
            return -1

        # Multiplicador no piso: escada de resolucao antes de fps.
        if self.rung < len(widths) - 1:
            old_w = rung_width(preset_width, self.rung)
            old_scale = self.scale
            self.rung += 1
            new_w = rung_width(preset_width, self.rung)
            ratio_sq = (new_w / max(1, old_w)) ** 2
            self.scale = self._scale_after_rung_down(old_scale, ratio_sq)
            return -1
        if not self.fps_down and int(preset_fps) > 30:
            self.fps_down = True
            return -1
        return 0

    def _up(
        self,
        *,
        preset_width: int,
        preset_fps: int,
        preset_bitrate: int,
    ) -> int:
        # Recupera na ordem inversa: fps primeiro, depois bitrate (aditivo) e
        # por ultimo a resolucao.
        if self.fps_down:
            self.fps_down = False
            return 1
        if self.scale < 1.0 - 1e-6:
            self.scale = min(1.0, round(self.scale + self.up_step, 4))
            return 1
        if self.rung > 0:
            self.rung -= 1
            self.scale = self.rung_up_scale
            return 1
        return 0

    def feed(
        self,
        rtt_ms: float | None,
        *,
        congested: bool = False,
        cost_high: bool = False,
        throughput_kbps: float | None = None,
        preset_width: int = 1920,
        preset_fps: int = 60,
        preset_bitrate: int = 6_000_000,
    ) -> int:
        """Registra uma janela. Devolve -1 (desceu), +1 (subiu) ou 0.

        `rtt_ms=None` significa app antigo/sem medida: usa `congested` e
        `cost_high` como sinal ruim, mas nunca sobe de volta sozinho.
        `throughput_kbps` e' a vazao realmente enviada na janela; so' limita o
        corte quando houve congestionamento local (backlog), onde ela reflete
        o que a rede conseguiu absorver.
        """
        sem_rtt = rtt_ms is None or rtt_ms <= 0
        if sem_rtt:
            bad = congested or cost_high
            good = False
        else:
            high = rtt_ms > self.high_ms
            low = rtt_ms < self.low_ms
            bad = congested or cost_high or high
            good = not congested and not cost_high and low
            if not bad and not good:
                # Zona morta: nao acumula para nenhum dos lados.
                self.strikes = 0
                self.oks = 0
                return 0

        if not bad and not good:
            # App antigo sem sinal ruim: mantem o degrau sem acumular.
            self.strikes = 0
            self.oks = 0
            return 0

        if bad:
            self.strikes += 1
            self.oks = 0
            if self.strikes < self.down_after:
                return 0
            self.strikes = 0
            return self._down(
                cost_high=cost_high,
                congested=congested,
                throughput_kbps=throughput_kbps,
                preset_width=preset_width,
                preset_fps=preset_fps,
                preset_bitrate=preset_bitrate,
            )

        self.oks += 1
        self.strikes = 0
        if self.oks < self.up_after:
            return 0
        self.oks = 0
        return self._up(
            preset_width=preset_width,
            preset_fps=preset_fps,
            preset_bitrate=preset_bitrate,
        )


# Nome antigo mantido para nao quebrar imports externos.
LatencyGovernor = QualityGovernor
