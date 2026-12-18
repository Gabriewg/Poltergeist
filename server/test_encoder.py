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

        def _send_screen(self, conn, session) -> None:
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

    print("1b) opcoes do HEVC")
    pix_x265, opt_x265 = h264._options("libx265", 2)
    check("x265 usa yuv420p", pix_x265 == "yuv420p")
    check("x265 com intra-refresh", "intra-refresh=1" in opt_x265["x265-params"])
    check("x265 com tune zerolatency", opt_x265.get("tune") == "zerolatency")
    pix_hqsv, opt_hqsv = h264._options("hevc_qsv", 2, low_latency=False)
    check("hevc_qsv usa nv12", pix_hqsv == "nv12")
    check("hevc_qsv padrao async_depth=2", opt_hqsv["async_depth"] == "2")
    check("hevc_qsv forced_idr", opt_hqsv.get("forced_idr") == "1")
    _, opt_hmin = h264._options("hevc_qsv", 2, low_latency=True)
    check("hevc_qsv latencia minima async_depth=1", opt_hmin["async_depth"] == "1")
    check(
        "H.264 tenta hardware antes de libx264",
        h264.encoder_candidates("h264")[:3] == ("h264_qsv", "h264_nvenc", "h264_amf")
        and h264.encoder_candidates("h264")[-1] == "libx264",
    )
    check(
        "candidatos HEVC sao so' hardware (sem libx265)",
        h264.encoder_candidates("hevc") == ("hevc_qsv", "hevc_nvenc", "hevc_amf")
        and "libx265" not in h264.encoder_candidates("hevc")
        and "libx265" not in h264.encoder_candidates("h264"),
    )

    print("1c) bitstream HEVC e compatibilidade H.264")
    sc = b"\x00\x00\x00\x01"
    vps = b"\x40\x01\x0c\x01"
    sps = b"\x42\x01\x01\x01"
    pps = b"\x44\x01\xc0\xf2"
    idr = b"\x26\x01\xaf\x09"
    trail = b"\x02\x01\x11\x22"
    blob = sc + vps + sc + sps + sc + pps + sc + idr
    check("tipos NAL HEVC (2 bytes)", h264.nal_types(blob, "hevc") == [32, 33, 34, 19])
    csd_hevc = h264.extract_csd(blob, "hevc")
    check(
        "CSD HEVC = VPS+SPS+PPS Annex-B",
        csd_hevc == sc + vps + sc + sps + sc + pps,
    )
    check("IRAP HEVC e' keyframe", h264.is_keyframe(sc + idr, "hevc"))
    check("TRAIL HEVC nao e' keyframe", not h264.is_keyframe(sc + trail, "hevc"))
    avcc = b"".join(len(n).to_bytes(2, "big") + n for n in (vps, sps, pps))
    check("CSD HEVC de extradata AVCC", h264.extract_csd(avcc, "hevc") == csd_hevc)
    hvcc = bytes([1]) + b"\x00" * 21 + bytes([3])
    for t, n in ((32, vps), (33, sps), (34, pps)):
        hvcc += bytes([0x80 | t]) + b"\x00\x01" + len(n).to_bytes(2, "big") + n
    check("CSD HEVC de extradata hvcC", h264.extract_csd(hvcc, "hevc") == csd_hevc)

    h_sps = b"\x67\x42\x00\x1f"
    h_pps = b"\x68\xce\x3c\x80"
    h_idr = b"\x65\x88\x84\x00"
    h_blob = sc + h_sps + sc + h_pps + sc + h_idr
    h_csd = h264.extract_csd(h_blob)
    check("tipos NAL H.264 (1 byte)", h264.nal_types(h_blob) == [7, 8, 5])
    check("CSD H.264 = SPS+PPS", h_csd == sc + h_sps + sc + h_pps)
    check("IDR H.264 e' keyframe", h264.is_keyframe(sc + h_idr))
    wh = (1280).to_bytes(2, "big") + (720).to_bytes(2, "big")
    check("VIDEO_CONFIG H.264 mantem formato legado", h264.csd_for(1280, 720, h_csd) == wh + h_csd)
    check(
        "VIDEO_CONFIG HEVC leva marcador 0x01",
        h264.csd_for(1280, 720, csd_hevc, codec="hevc") == wh + b"\x01" + csd_hevc,
    )

    print("1d) cache de keyframe separado por codec")
    import server

    class FakeVideoCodec:
        def __init__(self, packet: bytes, csd: bytes) -> None:
            self.packet = packet
            self.csd: bytes | None = csd
            self.configs: list[tuple] = []

        def configure(self, width, height, fps, bitrate, low_latency=False) -> bool:
            self.configs.append((width, height, fps, bitrate, low_latency))
            return False

        def encode(self, arr, is_bgr, *, force_key: bool = False):
            return [self.packet]

        def take_csd(self):
            csd = self.csd
            self.csd = None
            return csd

        def current_csd(self):
            return sc + vps + sc + sps + sc + pps

        def close(self) -> None:
            pass

    g = server.Grabber(use_gpu=False)
    try:
        g.h264_name = "libx264"
        g.hevc_name = "hevc_qsv"
        g._video = FakeVideoCodec(sc + idr, csd_hevc)  # type: ignore[assignment]
        g._video_codec = "hevc"
        raw = server.RawFrame(np.zeros((18, 32, 3), dtype=np.uint8), True, True, 0.0)
        chunk = g._encode_h264(raw, 32, 30, 1_000_000, False, codec="hevc")
        check("encode HEVC reconhece keyframe", chunk.keyframe is True)
        check("encode HEVC entrega CSD", chunk.csd == csd_hevc)
        check("cache HEVC disponivel", g.cached_keyframe(32, 18, codec="hevc") is not None)
        check(
            "cache HEVC nao vaza para H.264",
            g.cached_keyframe(32, 18, codec="h264") is None,
        )
        check("cache HEVC guarda o codec", g._key_cache is not None and g._key_cache.get("codec") == "hevc")
    finally:
        g.close()

    print("1e) negociacao HEVC (app novo vs antigo)")
    check(
        "ofertas normalizadas e sem duplicatas",
        server._video_offers({"video": ["HEVC", "h264", "hevc", "jpeg", "bogus", 3]})
        == ("hevc", "h264", "jpeg"),
    )
    check(
        "app antigo so oferece h264",
        server._offers_h264({"video": ["h264", "jpeg"]})
        and not server._offers_codec({"video": ["h264", "jpeg"]}, "hevc"),
    )
    check("app sem campo video e' antigo", server._video_offers({}) == ())
    check(
        "data_saver e' booleano estrito",
        server._wants_data_saver({"data_saver": True})
        and not server._wants_data_saver({"data_saver": "true"})
        and not server._wants_data_saver({}),
    )
    check(
        "hevc_decode e' booleano estrito",
        server._hevc_decodes({"hevc_decode": True})
        and not server._hevc_decodes({"hevc_decode": "true"})
        and not server._hevc_decodes({}),
    )

    class FakeEncoders:
        def __init__(self, enc_h264=None, enc_hevc=None) -> None:
            self.encoder = enc_h264
            self.encoder_hevc = enc_hevc

    choose = server.Server._choose_video
    ambos = FakeEncoders("h264_qsv", "hevc_qsv")
    so_h264 = FakeEncoders("h264_qsv", None)
    so_hevc = FakeEncoders(None, "hevc_qsv")
    nenhum = FakeEncoders(None, None)
    novo = ("hevc", "h264", "jpeg")
    antigo = ("h264", "jpeg")
    check(
        "auto usa H.264 mesmo com app oferecendo HEVC",
        choose(ambos, "auto", novo) == "h264",
    )
    check("auto usa H.264 para app antigo", choose(ambos, "auto", antigo) == "h264")
    check(
        "auto com data_saver usa HEVC",
        choose(ambos, "auto", novo, data_saver=True) == "hevc",
    )
    check(
        "data_saver sem oferta nem capacidade HEVC fica H.264",
        choose(ambos, "auto", antigo, data_saver=True) == "h264",
    )
    check(
        "data_saver com hevc_decode usa HEVC mesmo sem oferta",
        choose(
            ambos, "auto", antigo, data_saver=True, hevc_decode=True
        )
        == "hevc",
    )
    check(
        "hevc_decode sem data_saver continua H.264",
        choose(ambos, "auto", antigo, hevc_decode=True) == "h264",
    )
    check(
        "data_saver sem encoder HEVC fica H.264",
        choose(so_h264, "auto", novo, data_saver=True) == "h264",
    )
    check(
        "auto sem encoder H.264 e sem data_saver fica JPEG",
        choose(so_hevc, "auto", novo) == "jpeg",
    )
    check(
        "data_saver sem H.264 usa HEVC se houver",
        choose(so_hevc, "auto", novo, data_saver=True) == "hevc",
    )
    check("auto sem encoder nenhum fica JPEG", choose(nenhum, "auto", novo) == "jpeg")
    check("app antigo sem encoder fica JPEG", choose(ambos, "auto", ()) == "jpeg")
    check("--video h264 forca H.264", choose(ambos, "h264", novo) == "h264")
    check("--video jpeg forca JPEG", choose(ambos, "jpeg", novo) == "jpeg")
    check("--video hevc usa HEVC para app novo", choose(ambos, "hevc", novo) == "hevc")
    check("--video hevc cai para H.264 se precisa", choose(so_h264, "hevc", antigo) == "h264")

    sessao_ds = server.Session(video="h264", video_offers=novo)
    sessao_cap = server.Session(
        video="h264", video_offers=antigo, hevc_decode=True
    )
    sessao_antiga = server.Session(video="h264", video_offers=antigo)
    check(
        "SCREEN libera data_saver com HEVC hardware e decoder",
        server.Server._data_saver_ok(ambos, sessao_ds),
    )
    check(
        "SCREEN libera data_saver com hevc_decode (H.264 padrao)",
        server.Server._data_saver_ok(ambos, sessao_cap),
    )
    check(
        "SCREEN nao libera data_saver sem decoder HEVC",
        not server.Server._data_saver_ok(ambos, sessao_antiga),
    )
    check(
        "SCREEN nao libera data_saver sem HEVC hardware",
        not server.Server._data_saver_ok(so_h264, sessao_ds),
    )

    async def test_hevc_request() -> None:
        class FakeGrabber:
            def __init__(self) -> None:
                self.invalidated = 0

            async def stop_feeder_now(self) -> None:
                pass

        class FakeServer:
            encoder = "h264_qsv"
            encoder_hevc = "hevc_qsv"

            def __init__(self) -> None:
                self.invalidated = 0
                self.grabber = server.Grabber(use_gpu=False)
                self.grabber.invalidate_video = self._invalidate  # type: ignore[method-assign]

            def _invalidate(self) -> None:
                self.invalidated += 1

            def _send_screen(self, conn, session) -> None:
                pass

        fake = FakeServer()
        try:
            sessao = server.Session(video="h264", video_offers=antigo)
            await server.Server.handle_input(
                fake, None, sessao, {"t": "r", "video": "hevc"}
            )  # type: ignore[arg-type]
            check(
                "app antigo nunca recebe HEVC no request",
                sessao.video == "h264" and not sessao.data_saver,
            )

            fake.invalidated = 0
            sessao = server.Session(video="h264", video_offers=novo)
            await server.Server.handle_input(
                fake, None, sessao, {"t": "r", "video": "hevc"}
            )  # type: ignore[arg-type]
            check("app novo troca para HEVC", sessao.video == "hevc")
            check("pedido HEVC liga data_saver", sessao.data_saver is True)
            check("troca de codec pede keyframe", sessao.key_request is True)
            check("troca de codec invalida encoder", fake.invalidated == 1)

            fake.invalidated = 0
            sessao = server.Session(
                video="h264", video_offers=antigo, hevc_decode=True
            )
            await server.Server.handle_input(
                fake, None, sessao, {"t": "r", "video": "hevc"}
            )  # type: ignore[arg-type]
            check(
                "hevc_decode aceita pedido no meio da sessao",
                sessao.video == "hevc" and sessao.data_saver,
            )
            check("troca via hevc_decode invalida encoder", fake.invalidated == 1)

            await server.Server.handle_input(
                fake, None, sessao, {"t": "r", "video": "h264"}
            )  # type: ignore[arg-type]
            check(
                "voltar para H.264 desliga data_saver",
                sessao.video == "h264" and not sessao.data_saver,
            )

            fake.encoder_hevc = None
            sessao = server.Session(video="h264", video_offers=novo)
            await server.Server.handle_input(
                fake, None, sessao, {"t": "r", "video": "hevc"}
            )  # type: ignore[arg-type]
            check(
                "HEVC indisponivel mantem H.264 (nao cai para JPEG)",
                sessao.video == "h264" and not sessao.data_saver,
            )
        finally:
            fake.grabber.close()

    asyncio.run(test_hevc_request())

    async def test_hevc_stream_fallback() -> None:
        class StopTest(Exception):
            pass

        class FakeConn:
            def __init__(self) -> None:
                self.screens: list[dict] = []

            async def send_json(self, mtype, obj, *, drain=True) -> None:
                if mtype == server.MSG_SCREEN:
                    self.screens.append(obj)

        class FakeGrabber:
            async def stop_feeder_now(self) -> None:
                pass

            def invalidate_video(self) -> None:
                pass

        class FakeServer:
            encoder = "h264_qsv"
            encoder_hevc = "hevc_qsv"
            secure = None

            def __init__(self) -> None:
                self.grabber = FakeGrabber()
                self.vistos: list[str] = []

            def _screen_payload(self, session, monitors):
                return {
                    "codec": session.video,
                    "encoder": server._selected_encoder(self, session.video) or "",
                }

            async def _stream_h264(self, conn, session) -> None:
                self.vistos.append(session.video)
                if session.video == "hevc":
                    raise server.VideoUnavailable("hevc falhou")
                raise StopTest()

        fake = FakeServer()
        conn = FakeConn()
        sessao = server.Session(video="hevc", video_offers=novo, data_saver=True)
        try:
            await server.Server.stream(fake, conn, sessao)  # type: ignore[arg-type]
        except StopTest:
            pass
        check("HEVC e' tentado primeiro", fake.vistos == ["hevc", "h264"])
        check("falha do HEVC cai para H.264", sessao.video == "h264")
        check("falha do HEVC desliga data_saver", sessao.data_saver is False)
        check(
            "SCREEN avisa o codec novo",
            bool(conn.screens)
            and conn.screens[-1]["codec"] == "h264"
            and conn.screens[-1]["encoder"] == "h264_qsv",
        )

    asyncio.run(test_hevc_stream_fallback())

    print("9) conversao de cor: I420/NV12 com scratch")
    rng = np.random.default_rng(17)
    for ch in (3, 4):
        for fmt in ("yuv420p", "nv12"):
            arr = rng.integers(0, 255, (180, 320, ch), dtype=np.uint8)
            sem = h264.to_frame(arr, ch == 3, 160, 90, fmt, fast=True)
            scratch: dict = {}
            com = h264.to_frame(arr, ch == 3, 160, 90, fmt, fast=True, scratch=scratch)
            check(
                f"scratch nao muda o resultado ({ch}ch {fmt})",
                np.array_equal(sem, com),
            )
    arr_a = rng.integers(0, 255, (180, 320, 4), dtype=np.uint8)
    arr_b = rng.integers(0, 255, (180, 320, 4), dtype=np.uint8)
    scratch = {}
    out_a = h264.to_frame(arr_a, False, 160, 90, "nv12", fast=True, scratch=scratch)
    buf = scratch.get("resize")
    copia_a = out_a.copy()
    out_b = h264.to_frame(arr_b, False, 160, 90, "nv12", fast=True, scratch=scratch)
    check("buffer de resize e' reaproveitado", scratch.get("resize") is buf)
    check("saida anterior nao e' corrompida", np.array_equal(out_a, copia_a))
    check("cada quadro gera saida nova", out_a is not out_b and not np.array_equal(out_a, out_b))
    arr_bgr = rng.integers(0, 255, (90, 160, 3), dtype=np.uint8)
    out_bgr = h264.to_frame(arr_bgr, True, 80, 44, "yuv420p", fast=True, scratch=scratch)
    ref_bgr = h264.to_frame(arr_bgr, True, 80, 44, "yuv420p", fast=True)
    check("trocar para BGR/resolucao menor recria o scratch", np.array_equal(out_bgr, ref_bgr))

    w, h = 160, 90
    yuv = rng.integers(0, 255, (h * 3 // 2, w), dtype=np.uint8)
    esperado = np.empty((h * 3 // 2, w), np.uint8)
    flat = yuv.reshape(-1)
    esperado[:h] = flat[: w * h].reshape(h, w)
    u = flat[w * h : w * h + (w * h // 4)].reshape(h // 2, w // 2)
    v = flat[w * h + (w * h // 4) :].reshape(h // 2, w // 2)
    uv = np.empty((h // 2, w), np.uint8)
    uv[:, 0::2] = u
    uv[:, 1::2] = v
    esperado[h:] = uv
    check("NV12 intercala U/V na ordem certa", np.array_equal(
        h264._nv12_from_i420(yuv, w, h), esperado
    ))
    for pw, ph in ((2, 2), (32, 18), (640, 360)):
        yuv_p = rng.integers(0, 255, (ph * 3 // 2, pw), dtype=np.uint8)
        nv = h264._nv12_from_i420(yuv_p, pw, ph)
        check(f"NV12 {pw}x{ph} cabe no buffer", nv.shape == (ph * 3 // 2, pw))

    if not h264.available() or "libx265" not in h264.av.codecs_available:
        print("  (libx265 ausente; testes de encode HEVC pulados)")
    else:
        print("1f) encode HEVC real com libx265")
        stream = h264.H264Stream("libx265", codec="hevc")
        stream.configure(160, 90, 30, 800_000)
        rng = np.random.default_rng(11)
        keys = []
        csd = None
        for i in range(30):
            arr = rng.integers(0, 255, (90, 160, 3), dtype=np.uint8)
            pkts = stream.encode(arr, True, force_key=(i == 25))
            if any(h264.is_keyframe(p, "hevc") for p in pkts):
                keys.append(i)
            if csd is None:
                csd = stream.take_csd()
        atual = stream.current_csd()
        stream.close()
        check("HEVC: keyframe so no inicio e no pedido", keys == [0, 25])
        check(
            "HEVC: CSD tem VPS+SPS+PPS",
            csd is not None and h264.nal_types(csd, "hevc") == [32, 33, 34],
        )
        check("HEVC: current_csd continua disponivel", atual == csd)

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
