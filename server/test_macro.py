#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes das macros (atalhos personalizados), sem tocar no teclado.

Uso:  .venv\\Scripts\\python.exe test_macro.py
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


class FakeKeyboard:
    def __init__(self) -> None:
        self.teclas: list[tuple[str, list[str]]] = []
        self.textos: list[str] = []

    def tap(self, key: str, mods: list[str] | None = None) -> None:
        self.teclas.append((key, list(mods or [])))

    def type_text(self, text: str) -> None:
        self.textos.append(text)


class FakeGrabber:
    def __init__(self) -> None:
        self.bumps = 0

    def bump(self) -> None:
        self.bumps += 1


class FakeServer:
    """So' o que `run_macro` usa."""

    def __init__(self) -> None:
        self.keyboard = FakeKeyboard()
        self.grabber = FakeGrabber()
        self.secure = None
        self._input_at = 0.0


def testa_parse() -> None:
    print("1) validacao dos passos")
    check(
        "tecla com modificadores",
        server.parse_macro([{"k": "Esc", "mods": ["ctrl", "SHIFT"]}])
        == [{"k": "esc", "mods": ["ctrl", "shift"]}],
    )
    check(
        "modificador desconhecido sai",
        server.parse_macro([{"k": "a", "mods": ["ctrl", "hyper"]}])
        == [{"k": "a", "mods": ["ctrl"]}],
    )
    check("texto", server.parse_macro([{"kt": "oi"}]) == [{"kt": "oi"}])
    check("texto vazio ignorado", server.parse_macro([{"kt": ""}]) == [])
    check("delay limitado", server.parse_macro([{"delay": 99999}]) == [{"delay": 1000}])
    check("delay minimo", server.parse_macro([{"delay": 1}]) == [{"delay": 10}])
    check("delay invalido ignorado", server.parse_macro([{"delay": "x"}]) == [])
    check("tecla vazia ignorada", server.parse_macro([{"k": "  "}]) == [])
    check("passo que nao e' dict ignorado", server.parse_macro(["ctrl+c"]) == [])
    check("lista que nao e' lista", server.parse_macro({"k": "a"}) == [])
    check("texto cortado em 200", len(server.parse_macro([{"kt": "x" * 500}])[0]["kt"]) == 200)
    muitos = [{"k": "a"}] * 50
    check("no maximo 24 passos", len(server.parse_macro(muitos)) == server.MACRO_MAX_STEPS)


async def testa_execucao() -> None:
    print("2) execucao em ordem")
    fake = FakeServer()
    sessao = server.Session()
    await server.Server.run_macro(  # type: ignore[arg-type]
        fake,
        sessao,
        [
            {"k": "r", "mods": ["win"]},
            {"delay": 20},
            {"kt": "notepad"},
            {"k": "enter"},
        ],
    )
    check(
        "teclas na ordem",
        fake.keyboard.teclas == [("r", ["win"]), ("enter", [])],
    )
    check("texto digitado", fake.keyboard.textos == ["notepad"])
    check("tela atualizada", fake.grabber.bumps == 1)
    check("sessao liberada", not sessao.macro_running)

    print("3) macro vazia nao toca no teclado")
    fake2 = FakeServer()
    await server.Server.run_macro(fake2, server.Session(), None)  # type: ignore[arg-type]
    await server.Server.run_macro(fake2, server.Session(), [])  # type: ignore[arg-type]
    check("nada executado", not fake2.keyboard.teclas and not fake2.keyboard.textos)

    print("4) uma macro de cada vez")
    fake3 = FakeServer()
    lenta = server.Session()
    lenta.macro_running = True
    await server.Server.run_macro(fake3, lenta, [{"k": "a"}])  # type: ignore[arg-type]
    check("ignora enquanto roda", not fake3.keyboard.teclas)

    print("5) no desktop seguro e' recusada")
    fake4 = FakeServer()

    class Secure:
        def video_active(self) -> bool:
            return True

    fake4.secure = Secure()  # type: ignore[assignment]
    await server.Server.run_macro(fake4, server.Session(), [{"k": "a"}])  # type: ignore[arg-type]
    check("nao digita no UAC", not fake4.keyboard.teclas)

    print("6) limite de tempo")
    fake5 = FakeServer()
    inicio = time.perf_counter()
    await server.Server.run_macro(  # type: ignore[arg-type]
        fake5, server.Session(), [{"delay": 1000}] * 5
    )
    gasto = time.perf_counter() - inicio
    check("para em ~2 s", 1.9 <= gasto <= 2.6)
    check("executou dois delays", gasto >= 1.9)


def main() -> int:
    testa_parse()
    asyncio.run(testa_execucao())
    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes de macro passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

