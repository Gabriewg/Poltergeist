#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes da reconexao instantanea (periodo de graca + IDR em cache).

Nao abrem tela nem encoder real: usam um Grabber com captura sintetica.
Uso:  .venv\\Scripts\\python.exe test_reconnect.py
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time

import numpy as np

import server

falhas = 0


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


class FakeGrabber(server.Grabber):
    def __init__(self) -> None:
        super().__init__(use_gpu=False)
        self.capturas = 0

    def _acquire(self, heartbeat: bool = False, feeder: bool = False):
        self.capturas += 1
        self.last_capture_ms = 1.0
        arr = np.zeros((18, 32, 3), dtype=np.uint8)
        self._last_arr = arr
        self._last_is_bgr = True
        return arr, True, True

    def _release_capture_objects(self, gen: int | None = None) -> None:
        pass


class FakeConn:
    def __init__(self) -> None:
        self.enviados: list[tuple[int, bytes]] = []
        self.fila = 0

    async def send(self, mtype: int, payload: bytes = b"", *, drain: bool = True):
        self.enviados.append((mtype, payload))

    async def send_json(self, mtype: int, obj: dict, *, drain: bool = True):
        self.enviados.append((mtype, json.dumps(obj).encode()))

    def backlog(self) -> int:
        return self.fila


class FakeVideo:
    csd = b"\x00\x00\x00\x01\x67\x42\x00\x1e\x00\x00\x00\x01\x68\xce"

    def configure(self, width, height, fps, bitrate, low_latency=False) -> bool:
        return False

    def encode(self, arr, is_bgr, *, force_key: bool = False):
        p = b"\x00\x00\x00\x01\x41\x9a"  # NAL nao-IDR
        idr = b"\x00\x00\x00\x01\x65\x88"  # NAL IDR (tipo 5)
        return [p, idr] if force_key else [p]

    def take_csd(self):
        return None

    def current_csd(self):
        return self.csd


async def test_grace() -> None:
    g = FakeGrabber()
    try:
        print("1) periodo de graca mantem a captura viva e cancela ao voltar")
        await g.acquire_h264_feeder()
        await g.prepare_h264_capture()
        g.set_feeder_fps(60)
        await asyncio.sleep(0.05)
        check("capturando", g.capturas > 0)
        await g.release_h264_feeder(0.15)
        check("thread continua apos soltar", g._feeder is not None and g._feeder.is_alive())
        antes = g.capturas
        await asyncio.sleep(0.05)
        check("segue capturando na graca", g.capturas > antes)

        # Volta dentro da graca: cancela a parada adiada.
        await g.acquire_h264_feeder()
        await asyncio.sleep(0.2)
        check("reconectou antes de parar", g._feeder is not None and g._feeder.is_alive())
        check("contador voltou a 1", g._feeder_refs == 1)

        # Dois usuarios: soltar um nao para a captura.
        await g.acquire_h264_feeder()
        await g.release_h264_feeder(0.05)
        await asyncio.sleep(0.15)
        check("ainda ha' outro usuario", g._feeder is not None and g._feeder.is_alive())
        check("refs em 1", g._feeder_refs == 1)

        print("2) ultimo usuario sem reconectar: para depois da graca")
        await g.release_h264_feeder(0.08)
        check("viva no inicio da graca", g._feeder is not None)
        await asyncio.sleep(0.25)
        check("parou depois da graca", g._feeder is None)
        parado = g.capturas
        await asyncio.sleep(0.05)
        check("nao captura mais", g.capturas == parado)

        print("3) troca de codec encerra na hora")
        await g.acquire_h264_feeder()
        await g.prepare_h264_capture()
        await asyncio.sleep(0.03)
        await g.release_h264_feeder(0.0)
        check("parou imediatamente", g._feeder is None)
        await g.acquire_h264_feeder()
        await g.prepare_h264_capture()
        await asyncio.sleep(0.03)
        await g.stop_feeder_now()
        check("stop_feeder_now parou", g._feeder is None)
        check("refs zerados", g._feeder_refs == 0)
    finally:
        await g.stop_feeder_now()
        g.close()


async def test_cache_and_stream() -> None:
    print("4) cache do ultimo IDR e validade")
    g = FakeGrabber()
    try:
        g.h264_name = "h264_qsv"
        g._video = FakeVideo()  # type: ignore[assignment]
        arr = np.zeros((18, 32, 3), dtype=np.uint8)
        raw = server.RawFrame(arr, True, True, time.perf_counter())
        if server.h264 is None:
            print("  (PyAV ausente; teste de encode pulado)")
        else:
            chunk = g._encode_h264(raw, 32, 30, 1_000_000, True)
            check("encode gerou keyframe", chunk.keyframe)
            cache = g._key_cache
            check("cache preenchido", cache is not None)
            if cache:
                check(
                    "so' guardou do IDR em diante",
                    len(cache["packets"]) == 1 and cache["packets"][0][4] & 0x1F == 5,
                )
                check("guardou o CSD", cache["csd"] == FakeVideo.csd)
                check("guardou a resolucao", (cache["width"], cache["height"]) == (32, 18))
            ok = g.cached_keyframe(32, 18)
            check("consulta com mesma resolucao", ok is not None and ok[1] == FakeVideo.csd)
            check("resolucao diferente nao usa", g.cached_keyframe(64, 36) is None)
            g._key_cache["at"] = time.monotonic() - server.KEY_CACHE_AGE - 1
            check("cache velho nao usa", g.cached_keyframe(32, 18) is None)

        print("5) primeiro quadro da reconexao sai do cache")
        g._key_cache = {
            "packets": [b"\x00\x00\x00\x01\x65cache"],
            "csd": FakeVideo.csd,
            "width": 32,
            "height": 18,
            "at": time.monotonic(),
        }

        class FakeServer:
            encoder = "h264_qsv"
            secure = None
            _input_at = 0.0
            grabber = g
            _stream_h264 = server.Server._stream_h264
            _target_size = staticmethod(server.Server._target_size)
            _cursor_norm = staticmethod(lambda bbox: (5, 6))

            async def _send_warning(self, conn, warning_seq, warning_sent):
                return warning_seq, warning_sent

        async def fake_encode(
            raw, width, fps, bitrate, force_key, low_latency=False, codec="h264"
        ):
            await asyncio.sleep(0.05)
            return server.VideoChunk(
                [b"\x00\x00\x00\x01\x65fresh"], None, True, 32, 18, 1.0
            )

        g.encode_h264_frame = fake_encode  # type: ignore[method-assign]
        sessao = server.Session(
            width=32,
            fps=30,
            bitrate=1_000_000,
            monitor=0,
            monitors=[{"left": 0, "top": 0, "width": 32, "height": 18}],
        )
        sessao.video = "h264"
        conn = FakeConn()
        fake = FakeServer()
        task = asyncio.create_task(fake._stream_h264(conn, sessao))  # type: ignore[arg-type]
        await asyncio.sleep(0.03)
        check(
            "mandou VIDEO_CONFIG em cache",
            bool(conn.enviados) and conn.enviados[0][0] == server.MSG_VIDEO_CONFIG,
        )
        if len(conn.enviados) >= 2:
            mtype, payload = conn.enviados[1]
            check(
                "mandou o IDR em cache",
                mtype == server.MSG_VIDEO_H264
                and payload.endswith(b"\x00\x00\x00\x01\x65cache")
                and (payload[4] & 1) == 1,
            )
        else:
            check("mandou o IDR em cache", False)
        await asyncio.sleep(0.12)
        frescos = [
            p
            for t, p in conn.enviados
            if t == server.MSG_VIDEO_H264 and p.endswith(b"fresh")
        ]
        check("depois veio o IDR novo", len(frescos) >= 1)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, BaseException):
            await task
    finally:
        await g.stop_feeder_now()
        g.close()


def main() -> int:
    asyncio.run(test_grace())
    asyncio.run(test_cache_and_stream())
    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes de reconexao passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
