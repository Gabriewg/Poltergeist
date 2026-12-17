#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes do perfil de latencia minima, VBV/CBR e intra-refresh do encoder.

Uso:  .venv\\Scripts\\python.exe test_encoder.py
"""

from __future__ import annotations

import asyncio

import numpy as np

import h264

falhas = 0


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


async def test_latency_profile() -> None:
    import server

    print("5) perfil de latencia minima pela sessao")
    sessao = server.Session(width=1280, fps=30, bitrate=4_000_000)
    sessao.video = "h264"
    check("nasce no perfil padrao", sessao.low_latency is False)

    class FakeServer:
        encoder = None

        def _send_screen(self, conn, session, *, auto: bool = False) -> None:
            pass

    fake = FakeServer()
    await server.Server.handle_input(  # type: ignore[arg-type]
        fake, None, sessao, {"t": "r", "latency": "min"}
    )
    check("latency=min liga o perfil", sessao.low_latency is True)
    check("pede keyframe ao trocar", sessao.key_request is True)
    sessao.key_request = False
    await server.Server.handle_input(  # type: ignore[arg-type]
        fake, None, sessao, {"t": "r", "latency": "normal"}
    )
    check("latency=normal desliga", sessao.low_latency is False)
    await server.Server.handle_input(  # type: ignore[arg-type]
        fake, None, sessao, {"t": "r", "low_latency": True}
    )
    check("low_latency=true tambem liga", sessao.low_latency is True)
    await server.Server.handle_input(  # type: ignore[arg-type]
        fake, None, sessao, {"t": "r", "latency": "bogus"}
    )
    check("valor invalido mantem o perfil", sessao.low_latency is True)

    class FakeVideo:
        def __init__(self) -> None:
            self.configs: list[tuple] = []

        def configure(self, width, height, fps, bitrate, low_latency=False) -> bool:
            self.configs.append((width, height, fps, bitrate, low_latency))
            return True

        def encode(self, arr, is_bgr, *, force_key: bool = False):
            return [b"\x00\x00\x00\x01\x65\x88"]

        def take_csd(self):
            return b"\x00\x00\x00\x01\x67\x00\x00\x00\x01\x68"

        def current_csd(self):
            return b"\x00\x00\x00\x01\x67\x00\x00\x00\x01\x68"

    g = server.Grabber(use_gpu=False)
    try:
        g.h264_name = "libx264"
        g._video = FakeVideo()  # type: ignore[assignment]
        raw = server.RawFrame(
            np.zeros((18, 32, 3), dtype=np.uint8), True, True, 0.0
        )
        g._encode_h264(raw, 32, 30, 1_000_000, True, low_latency=True)
        g._encode_h264(raw, 32, 30, 1_000_000, True, low_latency=False)
        configs = g._video.configs  # type: ignore[union-attr]
        check("repassa o perfil ligado", configs[0][4] is True)
        check("repassa o perfil desligado", configs[1][4] is False)
    finally:
        g.close()


def main() -> int:
    asyncio.run(test_latency_profile())

    print("1) opcoes do encoder")
    pix, opt = h264._options("libx264", 2)
    check("x264 usa yuv420p", pix == "yuv420p")
    check(
        "x264 com intra-refresh",
        "intra-refresh=1" in opt["x264-params"],
    )
    _, opt_qsv = h264._options("h264_qsv", 2, low_latency=False)
    check("QSV padrao async_depth=2", opt_qsv["async_depth"] == "2")
    _, opt_min = h264._options("h264_qsv", 2, low_latency=True)
    check("QSV latencia minima async_depth=1", opt_min["async_depth"] == "1")

    if not h264.available() or "libx264" not in h264.av.codecs_available:
        print("  (libx264 ausente; testes de encode pulados)")
    else:
        print("2) VBV/CBR no encoder")
        ctx = h264._open_codec("libx264", 160, 90, 30, 800_000)
        check("teto de taxa = bitrate", ctx.max_bit_rate == 800_000)
        check("buffer VBV = 0,5 s", ctx.rc_buffer_size == 400_000)
        try:
            ctx.encode(None)
        except Exception:
            pass

        print("3) intra-refresh no x264")
        stream = h264.H264Stream("libx264")
        stream.configure(160, 90, 30, 800_000)
        rng = np.random.default_rng(7)
        keys = []
        for i in range(40):
            arr = rng.integers(0, 255, (90, 160, 3), dtype=np.uint8)
            pkts = stream.encode(arr, True)
            if any(h264.is_keyframe(p) for p in pkts):
                keys.append(i)
        check("IDR so no primeiro quadro (sem IDR periodico)", keys == [0])

        print("4) keyframe explicito continua sendo IDR")
        stream2 = h264.H264Stream("libx264")
        stream2.configure(160, 90, 30, 800_000)
        forced = []
        for i in range(25):
            arr = rng.integers(0, 255, (90, 160, 3), dtype=np.uint8)
            pkts = stream2.encode(arr, True, force_key=(i == 20))
            if any(h264.is_keyframe(p) for p in pkts):
                forced.append(i)
        check("IDR no primeiro e no pedido", forced == [0, 20])

        print("6) troca de perfil reabre o encoder")
        stream3 = h264.H264Stream("libx264")
        check("config inicial", stream3.configure(160, 90, 30, 800_000) is True)
        check("mesmo perfil nao reabre", stream3.configure(160, 90, 30, 800_000) is False)
        check(
            "perfil novo reabre",
            stream3.configure(160, 90, 30, 800_000, low_latency=True) is True,
        )
        check("config guarda o perfil", stream3.config[4] is True)

    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes do encoder passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
