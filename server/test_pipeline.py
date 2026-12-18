#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes do pipeline de video H.264 (captura em thread propria).

Nao abrem a tela nem o encoder: substituem `_acquire`/`_encode_h264` para
verificar que a thread de captura continua entregando quadros enquanto o
encode esta' ocupado (sobreposicao) e que ela encerra limpando os objetos.

Uso:  .venv\\Scripts\\python.exe test_pipeline.py
"""

from __future__ import annotations

import asyncio
import threading
import time

import numpy as np

import server

falhas = 0


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


class FakeGrabber(server.Grabber):
    """Grabber sem tela: `_acquire` devolve um quadro sintetico e conta."""

    def __init__(self) -> None:
        super().__init__(use_gpu=False)
        self.capturas = 0
        self.soltou = 0

    def _acquire(self, heartbeat: bool = False, feeder: bool = False):
        self.capturas += 1
        self.last_capture_ms = 1.0
        self._last_arr = np.zeros((18, 32, 3), dtype=np.uint8)
        self._last_is_bgr = True
        return self._last_arr, True, True

    def _release_capture_objects(self, gen: int | None = None) -> None:
        self.soltou += 1


async def exercita() -> None:
    g = FakeGrabber()
    try:
        print("1) thread de captura entrega quadros sozinha")
        avisos = 0

        def avisar() -> None:
            nonlocal avisos
            avisos += 1

        g.set_feeder_notify(avisar)
        await g.prepare_h264_capture()
        g.set_feeder_fps(60)
        await asyncio.sleep(0.2)
        primeiro, seq1 = g.latest_h264_frame()
        capturas1 = g.capturas
        check("quadro disponivel", primeiro is not None)
        check("capturou varias vezes", capturas1 >= 4)
        check("sequencia avancou", seq1 >= 4)
        check("avisou a conexao do quadro novo", avisos >= 4)

        print("2) aviso que falha nao derruba a captura")
        def aviso_ruim() -> None:
            raise RuntimeError("conexao caiu")

        g.set_feeder_notify(aviso_ruim)
        antes_ruim = g.capturas
        await asyncio.sleep(0.15)
        check("segue capturando", g.capturas - antes_ruim >= 3)

        print("3) captura continua durante um encode lento")
        def encode_lento(
            raw, width, fps, bitrate, force_key, low_latency=False, codec="h264"
        ):
            time.sleep(0.2)
            return server.VideoChunk([b"x"], None, True, 32, 18, 200.0)

        g._encode_h264 = encode_lento  # type: ignore[method-assign]
        raw, _ = g.latest_h264_frame()
        antes = g.capturas
        chunk = await g.encode_h264_frame(raw, 32, 30, 1_000_000, True)
        durante = g.capturas - antes
        check("encode devolveu pacote", bool(chunk.packets))
        check("capturou enquanto codificava", durante >= 4)

        print("4) encerrar espera a thread e solta camera/mss")
        await g.stop_h264_feeder()
        check("thread parou", g._feeder is None)
        check("objetos soltos na thread", g.soltou >= 1)
        parado = g.capturas
        await asyncio.sleep(0.1)
        check("nao captura depois de parar", g.capturas == parado)

        print("5) tela segura pausa a thread e ela volta sozinha")
        await g.prepare_h264_capture()
        g.set_feeder_fps(60)
        await asyncio.sleep(0.1)
        g.pause_capture(True)
        await asyncio.sleep(0.05)
        pausado = g.capturas
        await asyncio.sleep(0.2)
        check("nao captura na tela segura", g.capturas == pausado)
        check("segue viva (vigia nao reinicia)", g.h264_capture_alive())
        g.pause_capture(False)
        await asyncio.sleep(0.2)
        check("volta a capturar", g.capturas > pausado)

        print("6) vigia reinicia a captura travada")
        g._feeder_hb = time.monotonic() - server.CAPTURE_STALL - 1.0
        check("detecta travamento", g.feeder_stalled())
        gen_antes = g._feeder_gen
        g.restart_capture()
        await asyncio.sleep(0.1)
        check("nova geracao", g._feeder_gen == gen_antes + 1)
        check("capturando de novo", g.capturas > pausado)
    finally:
        await g.stop_h264_feeder()
        g.close()

    print("7) pause/resume do pool e camera exclusiva da thread H.264")
    so_pool = server.Grabber(use_gpu=False)
    try:
        so_pool.pause_capture(True)
        check("acquire devolve vazio", so_pool._acquire() == (None, True, False))
        so_pool.pause_capture(False)
        check("pede reabertura ao voltar", so_pool._resume_pending)
        # Simula a thread de captura viva: o pool (JPEG) nao pode tocar na
        # camera/mss que pertence a ela.
        so_pool._probe_secure = False
        so_pool._secure_now = False
        viva = threading.Thread(target=lambda: time.sleep(0.3), daemon=True)
        viva.start()
        so_pool._feeder = viva
        so_pool._feeder_hb = time.monotonic()
        so_pool._cap_owner = "feeder"
        check("pool fica de fora", so_pool._acquire() == (None, True, False))
    finally:
        so_pool._feeder = None
        so_pool.close()

    print("8) falha de correspondencia DXGI nao desliga a GPU para sempre")
    gpu = server.Grabber(use_gpu=True)
    original_dxcam = server.dxcam

    class FakeOutput:
        def __init__(self, left: int) -> None:
            self.desc = type(
                "Desc",
                (),
                {
                    "DesktopCoordinates": type(
                        "Rect",
                        (),
                        {
                            "left": left,
                            "top": 0,
                            "right": left + 100,
                            "bottom": 100,
                        },
                    )()
                },
            )()

    class FakeCam:
        def __init__(self, left: int = 0) -> None:
            self._output = FakeOutput(left)
            self.released = False

        def release(self) -> None:
            self.released = True

    class FakeDxcam:
        fail = False
        left = 50

        @staticmethod
        def create(output_idx: int = 0, output_color: str = "BGR"):
            if FakeDxcam.fail:
                raise RuntimeError("duplicador indisponivel")
            return FakeCam(FakeDxcam.left)

    gpu._monitors_cached = lambda: [  # type: ignore[method-assign]
        {"left": 0, "top": 0, "width": 100, "height": 100},
        {"left": 0, "top": 0, "width": 100, "height": 100},
    ]
    server.dxcam = FakeDxcam
    try:
        check("cria mas descarta output errado", gpu._camera(1) is None)
        check("GPU continua habilitada", not gpu._gpu_disabled)
        check("agenda nova tentativa", gpu._gpu_retry_at > time.monotonic())
        check("backend cai para GDI", gpu.backend == "gdi")
        FakeDxcam.fail = True
        gpu._gpu_retry_at = 0.0
        gpu._dxgi_mismatch_logged = False
        check("erro ao criar tambem nao desliga", gpu._camera(1) is None)
        check("continua habilitada sem duplicador", not gpu._gpu_disabled)
        FakeDxcam.fail = False
        FakeDxcam.left = 0
        gpu._gpu_retry_at = 0.0
        cam = gpu._camera(1)
        check("recupera DXGI quando output coincide", cam is not None)
        check("backend volta a DXGI", gpu.backend == "dxgi")
    finally:
        server.dxcam = original_dxcam
        gpu._monitors_cached = server.Grabber._monitors_cached.__get__(gpu)  # type: ignore[method-assign]
        gpu.close()


def main() -> int:
    asyncio.run(exercita())
    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes do pipeline passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
