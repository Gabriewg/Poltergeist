#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes da task de cursor independente do video.

Uso:  .venv\\Scripts\\python.exe test_cursor.py
"""

from __future__ import annotations

import asyncio
import struct

import server

falhas = 0


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


class FakeConn:
    def __init__(self) -> None:
        self.enviados: list[tuple[int, bytes]] = []
        self.infos: list[tuple[int, dict]] = []
        self.fechado = False

    async def send(self, mtype: int, payload: bytes = b"", *, drain: bool = True):
        if self.fechado:
            raise ConnectionError("fechado")
        self.enviados.append((mtype, payload))

    async def send_json(self, mtype: int, payload: dict, *, drain: bool = True):
        if self.fechado:
            raise ConnectionError("fechado")
        self.infos.append((mtype, payload))


class FakeGrabber:
    bbox = (0, 0, 100, 100)


class FakeServer:
    secure = None
    grabber = FakeGrabber()
    _cursor_norm = staticmethod(server.Server._cursor_norm)
    _sleep_until = staticmethod(server.Server._sleep_until)


async def _cursor_tests() -> None:
    print("1) cursor anda entre quadros e nao repete posicao")
    pos = [50, 25]
    original = server.wininput.cursor_pos

    def fake_pos() -> tuple[int, int]:
        return pos[0], pos[1]

    server.wininput.cursor_pos = fake_pos
    try:
        conn = FakeConn()
        fake = FakeServer()
        task = asyncio.create_task(
            server.Server.cursor_loop(fake, conn, server.Session())
        )
        await asyncio.sleep(0.12)
        await asyncio.sleep(0.12)
        pos[0], pos[1] = 75, 50
        await asyncio.sleep(0.12)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        cursores = [
            struct.unpack(">HH", payload)
            for mtype, payload in conn.enviados
            if mtype == server.MSG_CURSOR
        ]
        check("enviou posicao inicial", (32767, 16383) in cursores)
        check("enviou posicao nova", (49151, 32767) in cursores)
        check(
            "nao reenviou a mesma posicao a cada tick",
            len(cursores) <= 4,
        )
        sizes = {len(p) for _, p in conn.enviados}
        check("payload de cursor tem 4 bytes", sizes == {4})
        fgs = [
            payload for mtype, payload in conn.infos
            if mtype == server.MSG_INFO and payload.get("t") == "fg"
        ]
        rect = fgs[0].get("rect") if fgs else None
        check(
            "manda a janela em primeiro plano para a mira",
            isinstance(rect, list) and len(rect) == 4
            and all(0.0 <= float(v) <= 1.0 for v in rect)
            and len(fgs) <= 2,
        )
    finally:
        server.wininput.cursor_pos = original


def main() -> int:
    asyncio.run(_cursor_tests())
    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes de cursor passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
