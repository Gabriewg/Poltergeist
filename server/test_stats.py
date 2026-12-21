#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes do MSG_STATS (HUD de diagnostico) e do RTT de entrada.

Uso:  .venv\\Scripts\\python.exe test_stats.py
"""

from __future__ import annotations

import asyncio
import time

import server

falhas = 0


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


class FakeConn:
    def __init__(self) -> None:
        self.enviados: list[tuple[int, dict]] = []
        self.fila = 0

    async def send_json(self, mtype: int, obj: dict, *, drain: bool = True):
        self.enviados.append((mtype, obj))

    def backlog(self) -> int:
        return self.fila


class FakeMouse:
    def set_bbox(self, bbox) -> None:
        pass

    def click(self, btn: str = "left") -> None:
        pass

    def move_abs(self, x: float, y: float) -> None:
        pass

    def move_rel(self, dx: float, dy: float) -> None:
        pass

    def double_click(self, btn: str = "left") -> None:
        pass

    def button(self, btn: str, down: bool) -> None:
        pass

    def scroll(self, dy: float, dx: float = 0.0) -> None:
        pass


class FakeKeyboard:
    def tap(self, key: str, mods: list[str] | None = None) -> None:
        pass

    def type_text(self, text: str) -> None:
        pass


class FakeGrabber:
    bbox = (0, 0, 1920, 1080)
    last_capture_ms = 3.2
    last_grab_ms = 1.1

    def bump(self) -> None:
        pass

    def monitors_cached(self) -> list[dict]:
        return [
            {"left": 0, "top": 0, "width": 1920, "height": 1080},
            {"left": 0, "top": 0, "width": 1920, "height": 1080},
        ]


class FakeServer:
    encoder = "h264_qsv"
    encoder_hevc = "hevc_qsv"
    secure = None
    _input_at = 0.0
    _stats_payload = server.Server._stats_payload
    _input_ack = server.Server._input_ack

    def __init__(self) -> None:
        self.grabber = FakeGrabber()
        self.mouse = FakeMouse()
        self.keyboard = FakeKeyboard()

    @staticmethod
    def _target_size(session, mon) -> tuple[int, int]:
        return 1280, 720


def main() -> int:
    print("1) payload do MSG_STATS")
    fake = FakeServer()
    conn = FakeConn()
    conn.fila = 1234
    sessao = server.Session(width=1280, fps=60, bitrate=6_000_000, monitor=1)
    sessao.video = "h264"
    sessao.stat_frames = 120
    sessao.stat_bytes = 1_000_000
    sessao.stat_encode_ms = 8.5
    sessao.rtt_ms = 42.0
    sessao.rtt_at = time.perf_counter()
    payload = fake._stats_payload(conn, sessao, 2.0)
    check("fps real", payload["fps"] == 60.0)
    check("kbps real", payload["kbps"] == 4000.0)
    check("encode medio", payload["enc_ms"] == 8.5)
    check("captura", payload["cap_ms"] == 3.2)
    check("grab", payload["grab_ms"] == 1.1)
    check("fila de envio", payload["queue"] == 1234)
    check("rtt recente", payload["rtt"] == 42.0)
    check("encoder", payload["enc"] == "h264_qsv")
    check("codec", payload["codec"] == "h264")
    check("resolucao", (payload["w"], payload["h"]) == (1280, 720))
    check("contadores zerados", sessao.stat_frames == 0 and sessao.stat_bytes == 0)

    sessao.video = "hevc"
    payload = fake._stats_payload(conn, sessao, 1.0)
    check("codec HEVC", payload["codec"] == "hevc")
    check("encoder HEVC", payload["enc"] == "hevc_qsv")
    sessao.video = "jpeg"
    payload = fake._stats_payload(conn, sessao, 1.0)
    check("JPEG nao anuncia encoder de video", payload["enc"] == "")
    sessao.video = "h264"

    print("2) rtt velho vira -1")
    sessao.rtt_at = time.perf_counter() - 30
    payload = fake._stats_payload(conn, sessao, 1.0)
    check("rtt velho", payload["rtt"] == -1.0)
    check("sem frames fps 0", payload["fps"] == 0.0)

    print("3) ack de entrada discreta")
    conn = FakeConn()
    asyncio.run(
        server.Server.handle_input(
            fake, conn, sessao, {"t": "c", "btn": "left", "count": 1, "ts": 12345}
        )
    )  # type: ignore[arg-type]
    acks = [obj for mtype, obj in conn.enviados if mtype == server.MSG_INPUT_ACK]
    check("um ack", len(acks) == 1)
    check("eco do ts", acks and acks[0]["ts"] == 12345)

    conn = FakeConn()
    asyncio.run(
        server.Server.handle_input(
            fake, conn, sessao, {"t": "k", "key": "a", "mods": ["ctrl"], "ts": 99}
        )
    )  # type: ignore[arg-type]
    acks = [obj for mtype, obj in conn.enviados if mtype == server.MSG_INPUT_ACK]
    check("tecla tambem mede", len(acks) == 1 and acks[0]["ts"] == 99)

    conn = FakeConn()
    asyncio.run(
        server.Server.handle_input(
            fake, conn, sessao, {"t": "b", "btn": "left", "down": True}
        )
    )  # type: ignore[arg-type]
    acks = [obj for mtype, obj in conn.enviados if mtype == server.MSG_INPUT_ACK]
    check("sem ts nao gera ack", len(acks) == 0)

    conn = FakeConn()
    asyncio.run(
        server.Server.handle_input(
            fake, conn, sessao, {"t": "m", "x": 0.5, "y": 0.5, "ts": 1}
        )
    )  # type: ignore[arg-type]
    acks = [obj for mtype, obj in conn.enviados if mtype == server.MSG_INPUT_ACK]
    check("movimento nao gera ack", len(acks) == 0)

    print("4) ts malformado e' ignorado")
    conn = FakeConn()
    asyncio.run(
        server.Server.handle_input(
            fake, conn, sessao, {"t": "c", "btn": "left", "count": 1, "ts": "x"}
        )
    )  # type: ignore[arg-type]
    check("sem erro", not any(mtype == server.MSG_INPUT_ACK for mtype, _ in conn.enviados))

    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes de estatisticas passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
