#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes da qualidade adaptativa (RTT, vazao medida e escada de resolucao).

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
    sessao = server.Session()
    check(
        "sessao nasce no preset",
        (sessao.preset_fps, sessao.preset_bitrate) == (30, 4_000_000),
    )
    check(
        "governador no topo",
        sessao.gov.plan(
            sessao.preset_width, sessao.preset_fps, sessao.preset_bitrate
        )
        == (sessao.width, sessao.fps, sessao.bitrate),
    )

    print("11) campos malformados do app nao derrubam a sessao")
    check("float invalido vira 0", server._float_field("x") == 0.0)
    check("NaN rejeitado", server._float_field("nan") == 0.0)
    check("inf rejeitado", server._float_field(float("inf")) == 0.0)
    check("bool rejeitado", server._float_field(True, 7.5) == 7.5)
    check("mods nao-lista vira vazia", server._mod_list("ctrl") == [])
    check(
        "mods limitados a 4 validos",
        server._mod_list(["CTRL", "alt", "shift", "win", "hyper", "ctrl"])
        == ["ctrl", "alt", "shift", "win"],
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
        ("click", "left") in fake.mouse.acoes
        and ("double", "left") in fake.mouse.acoes,
    )
    check("scroll invalido vira 0", ("scroll", 0.0, 0.0) in fake.mouse.acoes)
    check(
        "mods validados",
        fake.keyboard.acoes == [("a", []), ("a", ["ctrl"])],
    )

    print("12) 'r' com preset novo reinicia a escada; so' latencia nao")
    class FakeServerPreset:
        encoder = "libx264"

        def _send_screen(self, conn, session, *, auto: bool = False) -> None:
            pass

    fake_r = FakeServerPreset()
    sessao = server.Session(width=1920, fps=60, bitrate=12_000_000)
    sessao.preset_width = 1920
    sessao.preset_fps = 60
    sessao.preset_bitrate = 12_000_000
    sessao.gov.rung = 2
    sessao.gov.scale = 0.5
    sessao.gov.fps_down = True
    await server.Server.handle_input(  # type: ignore[arg-type]
        fake_r, conn, sessao, {"t": "r", "latency": "min"}
    )
    check("latencia sozinha nao reseta a escada", sessao.gov.rung == 2)
    check("latencia sozinha pede keyframe", sessao.key_request is True)
    await server.Server.handle_input(  # type: ignore[arg-type]
        fake_r,
        conn,
        sessao,
        {"t": "r", "width": 1280, "fps": 30, "bitrate": 4_000_000},
    )
    check(
        "preset novo zera a escada",
        sessao.gov.rung == 0
        and sessao.gov.scale == 1.0
        and not sessao.gov.fps_down,
    )
    check(
        "preset novo aplicado",
        (sessao.width, sessao.fps, sessao.bitrate) == (1280, 30, 4_000_000)
        and sessao.preset_width == 1280,
    )


def main() -> int:
    print("1) app antigo: sem rtt mantem o degrau")
    preset = (1920, 60, 6_000_000)
    g = quality.QualityGovernor()
    check("sem sinal nao mexe", all(g.feed(None) == 0 for _ in range(10)))
    check("continua no preset", g.plan(*preset) == preset)

    print("2) app antigo: congestao local desce o bitrate e nao sobe sozinho")
    g = quality.QualityGovernor()
    check("primeira janela espera", g.feed(None, congested=True) == 0)
    check("segunda janela desce", g.feed(None, congested=True) == -1)
    check("bitrate a 70%", g.plan(*preset) == (1920, 60, 4_200_000))
    check("sem rtt nao sobe sozinho", all(g.feed(None) == 0 for _ in range(20)))
    check("continuou em 70%", g.scale == 0.7 and g.rung == 0)

    print("3) rtt alto desce em AIMD")
    g = quality.QualityGovernor()
    check("primeira alta espera", g.feed(400) == 0)
    check("segunda alta desce", g.feed(400) == -1)
    check("escala 0,7", abs(g.scale - 0.7) < 1e-6)
    check("bitrate 4,2 Mbps", g.plan(*preset) == (1920, 60, 4_200_000))

    print("4) zona morta entre os limites nao acumula")
    g = quality.QualityGovernor()
    check("alta isolada", g.feed(400) == 0)
    check("meio zera", g.feed(150) == 0 and g.strikes == 0 and g.oks == 0)
    check("outra alta isolada nao desce", g.feed(400) == 0)
    check("degrau intacto", g.plan(*preset) == preset)

    print("5) rtt bom sobe aditivo depois de varias janelas")
    g = quality.QualityGovernor()
    g.feed(400)
    g.feed(400)
    baixos = [g.feed(50) for _ in range(5)]
    check("espera 6 janelas", baixos == [0, 0, 0, 0, 0] and g.scale == 0.7)
    check("sexta sobe +0,2", g.feed(50) == 1 and abs(g.scale - 0.9) < 1e-6)
    for _ in range(6):
        r = g.feed(50)
    check("volta ao preset", r == 1 and g.plan(*preset) == preset)
    check(
        "no topo nao sobe mais",
        all(g.feed(50) == 0 for _ in range(8)) and g.plan(*preset) == preset,
    )

    print("6) escada de resolucao antes de cair os fps")
    check(
        "larguras da escada",
        quality.resolution_widths(1920) == (1920, 1280, 960, 640)
        and quality.resolution_widths(1280) == (1280, 960, 640)
        and quality.resolution_widths(640) == (640,),
    )
    check(
        "largura do degrau limita nas pontas",
        quality.rung_width(1920, 99) == 640 and quality.rung_width(1920, -2) == 1920,
    )
    check(
        "bitrate proporcional a area e com piso",
        quality.rung_bitrate(12_000_000, 1920, 1280)
        == int(12_000_000 * (1280 / 1920) ** 2)
        and quality.rung_bitrate(1_000_000, 1920, 640)
        == quality.FLOOR_BITRATE,
    )

    g = quality.QualityGovernor()
    preset_alto = (1920, 60, 12_000_000)
    transicoes: list[tuple[int, int, int]] = []
    anterior = g.plan(*preset_alto)
    for _ in range(90):
        g.feed(
            400,
            preset_width=preset_alto[0],
            preset_fps=preset_alto[1],
            preset_bitrate=preset_alto[2],
        )
        atual = g.plan(*preset_alto)
        if atual != anterior:
            transicoes.append(atual)
            anterior = atual
    larguras = []
    for w, _fps, _b in transicoes:
        if not larguras or larguras[-1] != w:
            larguras.append(w)
    check("desce 1920 -> 1280 -> 960 -> 640", larguras == [1920, 1280, 960, 640])
    check(
        "fps 60 em toda a escada de resolucao",
        all(fps == 60 for w, fps, _b in transicoes if w != 640),
    )
    check("so' depois do ultimo degrau cai para 30 fps", transicoes[-1][1] == 30)
    check("para no ultimo degrau", g.rung == 3 and g.fps_down)
    check("bitrate final no piso", transicoes[-1][2] == quality.FLOOR_BITRATE)
    final = transicoes[-1]
    for _ in range(20):
        g.feed(
            400,
            preset_width=preset_alto[0],
            preset_fps=preset_alto[1],
            preset_bitrate=preset_alto[2],
        )
    check("nao degrada alem do fundo", g.plan(*preset_alto) == final)

    print("7) recuperacao: fps primeiro, depois bitrate, resolucao por ultimo")
    subidas: list[tuple[int, int, int]] = []
    anterior = g.plan(*preset_alto)
    for _ in range(240):
        g.feed(
            50,
            preset_width=preset_alto[0],
            preset_fps=preset_alto[1],
            preset_bitrate=preset_alto[2],
        )
        atual = g.plan(*preset_alto)
        if atual != anterior:
            subidas.append(atual)
            anterior = atual
    check(
        "primeira subida devolve 60 fps no 640",
        subidas and subidas[0] == (640, 60, quality.FLOOR_BITRATE),
    )
    larguras_subida = []
    for w, _fps, _b in subidas:
        if not larguras_subida or larguras_subida[-1] != w:
            larguras_subida.append(w)
    check(
        "sobe 640 -> 960 -> 1280 -> 1920",
        larguras_subida == [640, 960, 1280, 1920],
    )
    check("volta ao preset", g.plan(*preset_alto) == preset_alto)

    print("8) custo de captura/encode desce resolucao direto")
    g = quality.QualityGovernor()
    check(
        "primeira janela espera",
        g.feed(50, cost_high=True, preset_width=1920,
               preset_fps=60, preset_bitrate=6_000_000) == 0,
    )
    check(
        "segunda desce resolucao sem cortar fps",
        g.feed(50, cost_high=True, preset_width=1920,
               preset_fps=60, preset_bitrate=6_000_000) == -1,
    )
    w, fps, b = g.plan(1920, 60, 6_000_000)
    check("foi para 1280 mantendo 60 fps", (w, fps) == (1280, 60))
    check(
        "bitrate acompanhou a area",
        b <= quality.rung_bitrate(6_000_000, 1920, 1280),
    )
    g2 = quality.QualityGovernor()
    g2.feed(None, cost_high=True)
    check("app antigo tambem reage ao custo", g2.feed(None, cost_high=True) == -1)

    print("9) vazao medida limita o corte quando ha backlog")
    p10 = (1920, 60, 10_000_000)
    g = quality.QualityGovernor()
    g.feed(400, congested=True, preset_width=1920, preset_fps=60,
           preset_bitrate=10_000_000)
    g.feed(400, congested=True, preset_width=1920, preset_fps=60,
           preset_bitrate=10_000_000)
    check("sem vazao medida: 70%", g.plan(*p10) == (1920, 60, 7_000_000))

    g = quality.QualityGovernor()
    for _ in range(2):
        r = g.feed(
            400,
            congested=True,
            throughput_kbps=6000.0,
            preset_width=1920,
            preset_fps=60,
            preset_bitrate=10_000_000,
        )
    check(
        "vazao de 6 Mbps limita para 5,4 Mbps",
        r == -1 and g.plan(*p10) == (1920, 60, 5_400_000),
    )

    g = quality.QualityGovernor()
    for _ in range(2):
        r = g.feed(
            400,
            congested=True,
            throughput_kbps=100.0,
            preset_width=1920,
            preset_fps=60,
            preset_bitrate=10_000_000,
        )
    check(
        "vazao muito baixa respeita o piso do multiplicador",
        r == -1 and g.plan(*p10) == (1920, 60, 5_000_000),
    )

    g = quality.QualityGovernor()
    for _ in range(2):
        r = g.feed(
            400,
            throughput_kbps=100.0,
            preset_width=1920,
            preset_fps=60,
            preset_bitrate=10_000_000,
        )
    check(
        "sem backlog a vazao baixa nao corta alem do RTT",
        r == -1 and g.plan(*p10) == (1920, 60, 7_000_000),
    )

    print("10) reset volta ao preset")
    g.feed(400)
    g.feed(400)
    g.reset()
    check("degrau e escala no topo", g.rung == 0 and g.scale == 1.0)
    check("sem fps reduzido", not g.fps_down)
    check("contadores zerados", g.strikes == 0 and g.oks == 0)
    check("plano = preset", g.plan(*preset) == preset)

    asyncio.run(_ping_tests())

    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes de qualidade passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
