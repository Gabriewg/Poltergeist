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

    def _acquire(self, heartbeat: bool = False):
        self.capturas += 1
        self.last_capture_ms = 1.0
        self._last_arr = np.zeros((18, 32, 3), dtype=np.uint8)
        self._last_is_bgr = True
        return self._last_arr, True, True

    def _release_capture_objects(self) -> None:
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
        def encode_lento(raw, width, fps, bitrate, force_key):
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
    finally:
        await g.stop_h264_feeder()
        g.close()


def main() -> int:
    asyncio.run(exercita())
    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes do pipeline passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
