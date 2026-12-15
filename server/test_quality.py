#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes da qualidade adaptativa pela latencia (sem rede nem celular).

Uso:  .venv\\Scripts\\python.exe test_quality.py
"""

from __future__ import annotations

import asyncio
import json
import time

import quality

falhas = 0


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


class FakeConn:
    """So' o suficiente para o PONG do ping."""

    def __init__(self) -> None:
        self.enviados: list[tuple[int, bytes]] = []

    async def send(self, mtype: int, payload: bytes = b"", *, drain: bool = True):
        self.enviados.append((mtype, payload))

    async def send_json(self, mtype: int, obj: dict, *, drain: bool = True):
        await self.send(mtype, json.dumps(obj).encode(), drain=drain)


async def _ping_tests() -> None:
    """O ping do app guarda o RTT na sessao (e ignora lixo)."""
    import server

    print("8) ping do app entrega o RTT medido")
    sessao = server.Session()
    conn = FakeConn()
    await server.Server.handle_input(  # type: ignore[arg-type]
        None, conn, sessao, {"t": "ping", "ts": 1234, "rtt": 150}
    )
    check("rtt guardado", sessao.rtt_ms == 150.0)
    check("horario guardado", sessao.rtt_at > 0)
    check("respondeu PONG", conn.enviados[0][0] == server.MSG_PONG)
    pong = json.loads(conn.enviados[0][1])
    check("PONG devolve o ts", pong.get("ts") == 1234)

    antes = sessao.rtt_ms
    await server.Server.handle_input(  # type: ignore[arg-type]
        None, conn, sessao, {"t": "ping", "ts": 1, "rtt": -5}
    )
    check("rtt negativo ignorado", sessao.rtt_ms == antes)
    await server.Server.handle_input(  # type: ignore[arg-type]
        None, conn, sessao, {"t": "ping", "ts": 1, "rtt": "x"}
    )
    check("rtt invalido ignorado", sessao.rtt_ms == antes)
    await server.Server.handle_input(  # type: ignore[arg-type]
        None, conn, sessao, {"t": "ping", "ts": 1}
    )
    check("app antigo nao apaga a medida", sessao.rtt_ms == antes)

    print("9) medida velha nao vale para a adaptacao")
    sessao.rtt_at = time.perf_counter() - 60
    fresco = sessao.rtt_at and (time.perf_counter() - sessao.rtt_at) <= 6.0
    check("fora da janela de 6 s", not fresco)

    print("10) preset do app e' o teto da adaptacao")
    check("sessao nasce no preset", (sessao.preset_fps, sessao.preset_bitrate) == (30, 4_000_000))
    check("degrau inicial 0", sessao.gov.step == 0)

    print("11) campos malformados do app nao derrubam a sessao")
    check("float invalido vira 0", server._float_field("x") == 0.0)
    check("NaN rejeitado", server._float_field("nan") == 0.0)
    check("inf rejeitado", server._float_field(float("inf")) == 0.0)
    check("bool rejeitado", server._float_field(True, 7.5) == 7.5)
    check("mods nao-lista vira vazia", server._mod_list("ctrl") == [])
    check(
        "mods limitados a 4 validos",
        server._mod_list(["CTRL", "alt", "shift", "win", "hyper", "ctrl"]) == ["ctrl", "alt", "shift", "win"],
    )
    check("clamp aceita lixo", server._clamp_int("x", 42, 1, 99) == 42)
    check("clamp limita", server._clamp_int(999, 1, 1, 99) == 99)

    class FakeMouse:
        def __init__(self) -> None:
            self.acoes: list[tuple] = []

        def set_bbox(self, bbox) -> None:
            pass

        def move_abs(self, x: float, y: float) -> None:
            self.acoes.append(("abs", x, y))

        def move_rel(self, dx: float, dy: float) -> None:
            self.acoes.append(("rel", dx, dy))

        def button(self, btn: str, down: bool) -> None:
            self.acoes.append(("btn", btn, down))

        def click(self, btn: str = "left") -> None:
            self.acoes.append(("click", btn))

        def double_click(self, btn: str = "left") -> None:
            self.acoes.append(("double", btn))

        def scroll(self, dy: float, dx: float = 0.0) -> None:
            self.acoes.append(("scroll", dy, dx))

    class FakeKeyboard:
        def __init__(self) -> None:
            self.acoes: list[tuple] = []

        def tap(self, key: str, mods: list[str] | None = None) -> None:
            self.acoes.append((key, list(mods or [])))

        def type_text(self, text: str) -> None:
            self.acoes.append(("texto", text))

    class FakeGrabber:
        bbox = (0, 0, 100, 100)

        def bump(self) -> None:
            pass

        def monitors(self) -> list[dict]:
            return [{"left": 0, "top": 0, "width": 100, "height": 100}]

        def monitors_cached(self) -> list[dict]:
            return self.monitors()

    class FakeServer:
        def __init__(self) -> None:
            self.mouse = FakeMouse()
            self.keyboard = FakeKeyboard()
            self.grabber = FakeGrabber()
            self.secure = None
            self._input_at = 0.0

    fake = FakeServer()
    sessao = server.Session()
    for msg in (
        {"t": "m", "x": "nan", "y": {}},
        {"t": "mr", "dx": "x", "dy": None},
        {"t": "c", "count": "x"},
        {"t": "c", "count": 2},
        {"t": "s", "dy": "inf", "dx": "x"},
        {"t": "k", "key": "a", "mods": "ctrl"},
        {"t": "k", "key": "a", "mods": ["ctrl", "hyper"]},
        {"t": "mon", "i": "x"},
    ):
        await server.Server.handle_input(  # type: ignore[arg-type]
            fake, conn, sessao, msg
        )
    check(
        "clique invalido nao derruba",
        ("click", "left") in fake.mouse.acoes and ("double", "left") in fake.mouse.acoes,
    )
    check("scroll invalido vira 0", ("scroll", 0.0, 0.0) in fake.mouse.acoes)
    check(
        "mods validados",
        fake.keyboard.acoes == [("a", []), ("a", ["ctrl"])],
    )


def main() -> int:
    print("1) app antigo: sem rtt mantem o degrau")
    g = quality.LatencyGovernor()
    check("sem sinal nao mexe", all(g.feed(None) == 0 for _ in range(10)))
    check("continua no preset", g.step == 0)

    print("2) app antigo: congestao local desce a qualidade")
    g = quality.LatencyGovernor()
    check("primeira janela espera", g.feed(None, congested=True) == 0)
    check("segunda janela desce", g.feed(None, congested=True) == -1)
    check("degrau 1", g.step == 1)
    check("sem rtt nao sobe sozinho", g.feed(None) == 0 and g.step == 1)

    print("3) rtt alto desce em dois degraus e para no piso")
    g = quality.LatencyGovernor()
    g.feed(400)
    check("primeira alta espera", g.step == 0)
    check("segunda alta desce", g.feed(400) == -1 and g.step == 1)
    g.feed(400)
    check("desce de novo", g.feed(400) == -1 and g.step == 2)
    g.feed(400)
    check("nao passa do piso", g.feed(400) == 0 and g.step == 2)

    print("4) rtt bom sobe depois de varias janelas")
    g = quality.LatencyGovernor()
    g.feed(400)
    g.feed(400)
    baixos = [g.feed(50) for _ in range(5)]
    check("espera 6 janelas", baixos == [0, 0, 0, 0, 0] and g.step == 1)
    check("sexta janela sobe", g.feed(50) == 1 and g.step == 0)
    check("no topo nao sobe mais", all(g.feed(50) == 0 for _ in range(8)))

    print("5) zona morta entre os limites nao acumula")
    g = quality.LatencyGovernor()
    g.feed(400)
    meio = [g.feed(150) for _ in range(5)]
    check("nao desce nem sobe", meio == [0, 0, 0, 0, 0] and g.step == 0)
    check("contador zerado", g.strikes == 0 and g.oks == 0)

    print("6) alvo por degrau (preset como teto)")
    check("degrau 0 = preset", quality.target(60, 6_000_000, 0) == (60, 6_000_000))
    check(
        "degrau 1 = bitrate menor, 60 fps",
        quality.target(60, 6_000_000, 1) == (60, 4_200_000),
    )
    check(
        "degrau 2 = bitrate menor e 30 fps",
        quality.target(60, 6_000_000, 2) == (30, 4_200_000),
    )
    check("30 fps no preset nao vira 60", quality.target(30, 4_000_000, 0)[0] == 30)
    check("piso de bitrate", quality.target(60, 1_000_000, 2)[1] == quality.FLOOR_BITRATE)

    print("7) reset volta ao preset")
    g = quality.LatencyGovernor()
    g.feed(400)
    g.feed(400)
    g.reset()
    check("degrau 0", g.step == 0)
    check("contadores zerados", g.strikes == 0 and g.oks == 0)

    asyncio.run(_ping_tests())

    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes de qualidade passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
