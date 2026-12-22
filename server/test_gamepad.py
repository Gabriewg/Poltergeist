#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes do gamepad (Fase 1): teclas/botoes presos, `rel` e watchdog.

Uso:  .venv\\Scripts\\python.exe test_gamepad.py
"""

from __future__ import annotations

import asyncio
import time

import server
import wininput

falhas = 0


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


class FakeConn:
    def __init__(self) -> None:
        self.enviados: list[tuple[int, dict]] = []

    async def send_json(self, mtype: int, payload: dict, *, drain: bool = True) -> None:
        self.enviados.append((mtype, payload))


class FakeGrabber:
    def __init__(self) -> None:
        self.bbox = (0, 0, 1000, 500)
        self.bumps = 0

    def bump(self) -> None:
        self.bumps += 1


class FakeMouse:
    def __init__(self) -> None:
        self.calls: list[tuple[str, bool]] = []

    def button(self, btn: str, down: bool) -> None:
        self.calls.append((btn, down))


class FakeKeyboard:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def key_down(self, key: str) -> bool:
        self.calls.append(("down", key))
        return True

    def key_up(self, key: str) -> bool:
        self.calls.append(("up", key))
        return True

    def tap(self, key: str, mods: list[str] | None = None) -> None:
        self.calls.append(("tap", key))


class FakeSecure:
    def __init__(self, *, uac: bool = False, elevated: bool = True, allowed: bool = True) -> None:
        self.info = {"uac": uac, "elevated": elevated, "secure": uac}
        self.allowed = allowed
        self.eventos: list[dict] = []
        self.invalidado = 0
        self.falhar = False

    def snapshot(self) -> dict:
        return dict(self.info)

    def input_allowed(self) -> bool:
        return self.allowed

    def invalidate(self) -> None:
        self.invalidado += 1

    def input(self, evento: dict, bbox: tuple[int, int, int, int]) -> None:
        if self.falhar:
            raise RuntimeError("link caiu")
        self.eventos.append({**evento, "bbox": list(bbox)})


class FakeServer:
    _input_ack = server.Server._input_ack
    release_session_inputs = server.Server.release_session_inputs
    handle_input = server.Server.handle_input
    input_watchdog = server.Server.input_watchdog

    def __init__(self, secure: FakeSecure | None = None) -> None:
        self.mouse = FakeMouse()
        self.keyboard = FakeKeyboard()
        self.grabber = FakeGrabber()
        self.secure = secure
        self._secure_fail_at = 0.0
        self._input_at = 0.0


def nova_sessao() -> object:
    return server.Session()


def eventos_ack(conn: FakeConn) -> list[dict]:
    return [p for t, p in conn.enviados if t == server.MSG_INPUT_ACK]


async def teste_normal() -> None:
    print("1) caminho normal: kh, b, rel e ACK")
    srv = FakeServer()
    conn = FakeConn()
    sess = nova_sessao()

    await srv.handle_input(conn, sess, {"t": "kh", "key": "W", "down": True, "ts": 111})
    check("kh down injeta e prende", srv.keyboard.calls == [("down", "w")] and sess.held_keys == {"w"})
    check("kh down aceita ACK com ts", eventos_ack(conn) == [{"ts": 111}])

    await srv.handle_input(conn, sess, {"t": "kh", "key": "w", "down": True, "ts": 112})
    check("kh down repetido e' idempotente", sess.held_keys == {"w"})

    await srv.handle_input(conn, sess, {"t": "b", "btn": "left", "down": True, "ts": 113})
    await srv.handle_input(conn, sess, {"t": "kh", "key": "d", "down": True, "ts": 114})
    check(
        "tecla + botao presos ao mesmo tempo",
        sess.held_keys == {"w", "d"} and sess.held_buttons == {"left"},
    )

    await srv.handle_input(conn, sess, {"t": "kh", "key": "w", "down": False, "ts": 115})
    check(
        "kh up solta e sai do conjunto",
        ("up", "w") in srv.keyboard.calls and sess.held_keys == {"d"},
    )
    check("kh up tambem mede RTT", len(eventos_ack(conn)) == 5)

    # `rel` solta tudo o que a sessao prendeu, sem ACK.
    antes = len(eventos_ack(conn))
    await srv.handle_input(conn, sess, {"t": "rel"})
    check(
        "rel solta tecla e botao restantes",
        ("up", "d") in srv.keyboard.calls
        and ("left", False) in srv.mouse.calls
        and sess.held_keys == set()
        and sess.held_buttons == set(),
    )
    check("rel nao gera ACK", len(eventos_ack(conn)) == antes)

    # Chave invalida e' ignorada por completo.
    srv.keyboard.calls.clear()
    await srv.handle_input(conn, sess, {"t": "kh", "key": "naoexiste", "down": True, "ts": 200})
    check(
        "kh invalido nao injeta nem prende",
        srv.keyboard.calls == [] and sess.held_keys == set() and len(eventos_ack(conn)) == antes,
    )

    # Tecla de nome especial (space, esc...) tambem passa.
    await srv.handle_input(conn, sess, {"t": "kh", "key": "space", "down": True})
    await srv.handle_input(conn, sess, {"t": "kh", "key": "SPACE", "down": False})
    check(
        "nome especial normalizado",
        ("down", "space") in srv.keyboard.calls and sess.held_keys == set(),
    )

    # `rel` sem nada preso nao faz nada.
    srv.keyboard.calls.clear()
    srv.mouse.calls.clear()
    await srv.handle_input(conn, sess, {"t": "rel"})
    check("rel vazio e' inofensivo", srv.keyboard.calls == [] and srv.mouse.calls == [])


async def teste_elevado() -> None:
    print("2) caminho elevado (agente) e falha de link")
    seguro = FakeSecure()
    srv = FakeServer(secure=seguro)
    conn = FakeConn()
    sess = nova_sessao()

    await srv.handle_input(conn, sess, {"t": "kh", "key": "w", "down": True, "ts": 1})
    recebido = seguro.eventos[-1]
    check(
        "kh elevado vai pelo agente com bbox",
        recebido["t"] == "kh"
        and recebido["key"] == "w"
        and recebido["down"] is True
        and recebido["bbox"] == [0, 0, 1000, 500]
        and srv.keyboard.calls == []
        and sess.held_keys == {"w"},
    )
    check("kh elevado tem ACK", eventos_ack(conn) == [{"ts": 1}])

    await srv.handle_input(conn, sess, {"t": "b", "btn": "left", "down": True, "ts": 2})
    check("botao elevado prende", sess.held_buttons == {"left"})

    # `rel`: solta local (best effort) E pelo agente, sem ACK.
    await srv.handle_input(conn, sess, {"t": "rel"})
    ups = [e for e in seguro.eventos if not e.get("down") and e["t"] in ("kh", "b")]
    check(
        "rel solta pelo agente",
        {"t": "kh", "key": "w", "down": False, "bbox": [0, 0, 1000, 500]} in ups
        and any(e["t"] == "b" and e["btn"] == "left" for e in ups)
        and sess.held_keys == set()
        and sess.held_buttons == set(),
    )
    check(
        "rel tambem tenta o caminho local",
        ("up", "w") in srv.keyboard.calls and ("left", False) in srv.mouse.calls,
    )

    # Se o agente recusar o apertar, nada fica registrado nem recebe ACK.
    seguro.falhar = True
    antes = len(eventos_ack(conn))
    await srv.handle_input(conn, sess, {"t": "kh", "key": "d", "down": True, "ts": 3})
    check(
        "falha no agente nao prende nem confirma",
        sess.held_keys == set() and len(eventos_ack(conn)) == antes,
    )

    # Sem permissao de entrada elevada, nao injeta e nao prende.
    seguro.falhar = False
    seguro.allowed = False
    await srv.handle_input(conn, sess, {"t": "kh", "key": "d", "down": True})
    check("elevado sem permissao nao prende", sess.held_keys == set())

    # Tela de bloqueio (secure sem uac/elevated): nunca cai no caminho normal.
    seguro.info = {"uac": False, "elevated": False, "secure": True}
    seguro.allowed = True
    srv.keyboard.calls.clear()
    await srv.handle_input(conn, sess, {"t": "kh", "key": "d", "down": True})
    check(
        "tela segura nao injeta no desktop normal",
        srv.keyboard.calls == [] and sess.held_keys == set(),
    )


async def teste_watchdog() -> None:
    print("3) watchdog de Wi-Fi silencioso")
    srv = FakeServer()
    conn = FakeConn()
    sess = nova_sessao()
    await srv.handle_input(conn, sess, {"t": "kh", "key": "w", "down": True})
    await srv.handle_input(conn, sess, {"t": "b", "btn": "left", "down": True})

    # Com sinal recente, nao solta.
    original = server.INPUT_HOLD_TIMEOUT
    server.INPUT_HOLD_TIMEOUT = 1.0
    try:
        sess.input_seen_at = time.monotonic()
        srv.keyboard.calls.clear()
        srv.mouse.calls.clear()
        tarefa = asyncio.create_task(srv.input_watchdog(sess))
        # O watchdog acorda aos 0,5 s: com sinal recente (< 1 s), nao solta.
        await asyncio.sleep(0.7)
        check(
            "watchdog respeita sinal recente",
            sess.held_keys == {"w"} and srv.keyboard.calls == [],
        )
        # Apos o timeout sem nenhum sinal, solta tudo na proxima volta.
        sess.input_seen_at = time.monotonic() - 10.0
        await asyncio.sleep(0.7)
        tarefa.cancel()
        try:
            await tarefa
        except asyncio.CancelledError:
            pass
        check(
            "watchdog solta apos silencio",
            sess.held_keys == set()
            and sess.held_buttons == set()
            and ("up", "w") in srv.keyboard.calls
            and ("left", False) in srv.mouse.calls,
        )
    finally:
        server.INPUT_HOLD_TIMEOUT = original

    # Sem nada preso, o watchdog nunca injeta nada.
    srv.keyboard.calls.clear()
    srv.mouse.calls.clear()
    sess.input_seen_at = time.monotonic() - 100.0
    tarefa = asyncio.create_task(srv.input_watchdog(sess))
    await asyncio.sleep(0.65)
    tarefa.cancel()
    try:
        await tarefa
    except asyncio.CancelledError:
        pass
    check("watchdog ocioso nao mexe no PC", srv.keyboard.calls == [] and srv.mouse.calls == [])


def teste_wininput() -> None:
    print("4) wininput: nomes e teclas presas sem enviar ao Windows")
    check("key_name letra", wininput.key_name(" W ") == "w")
    check("key_name digito", wininput.key_name("1") == "1")
    check("key_name especial", wininput.key_name("Space") == "space")
    check("key_name invalido", wininput.key_name("naoexiste") is None)
    check("key_name nao-texto", wininput.key_name(123) is None)

    # Troca o envio nativo por um espião para conferir key_down/key_up/release_all.
    enviados: list[list[object]] = []
    original = wininput._send

    def falso_send(eventos: list[object]) -> None:
        enviados.append(list(eventos))

    wininput._send = falso_send  # type: ignore[assignment]
    try:
        kb = wininput.Keyboard()
        check("key_down valida", kb.key_down("w") and kb._held == {"w"})
        check("key_down invalida", not kb.key_down("naoexiste") and kb._held == {"w"})
        check("key_up", kb.key_up("w") and kb._held == set())
        kb.key_down("w")
        kb.key_down("space")
        enviados.clear()
        kb.release_all()
        check(
            "release_all solta todas",
            kb._held == set() and len(enviados) == 2,
        )
        check("key_up de tecla nao presa e' inofensivo", kb.key_up("a"))

        mouse = wininput.Mouse()
        mouse.button("left", True)
        mouse.button("right", True)
        enviados.clear()
        mouse.release_all()
        check(
            "mouse release_all solta os botoes",
            mouse._buttons == set() and len(enviados) == 2,
        )

        # Touchpad relativo: guarda a fracao e move em pixels absolutos (nao
        # depende da velocidade do ponteiro do Windows).
        original_cursor = wininput.cursor_pos
        wininput.cursor_pos = lambda: (100, 100)  # type: ignore[assignment]
        try:
            rel = wininput.Mouse()
            rel._virtual = (0, 0, 1000, 1000)
            enviados.clear()
            rel.move_rel(0.4, 0.4)
            rel.move_rel(0.4, 0.4)
            check("relativo fracionario ainda nao envia", enviados == [])
            rel.move_rel(0.4, 0.4)
            check("relativo acumula ate 1 px", len(enviados) == 1)
            ev = enviados[0][0]
            esperado = (101 * 65536 + 1000 - 1) // 1000
            check(
                "relativo vira movimento absoluto no pixel seguinte",
                (ev.mi.dwFlags & wininput.MOUSE_ABSOLUTE) != 0
                and ev.mi.dx == esperado
                and ev.mi.dy == esperado
                and (ev.mi.dx * 1000) // 65536 == 101
                and (ev.mi.dy * 1000) // 65536 == 101,
            )
            rel = wininput.Mouse()
            rel._virtual = (0, 0, 1000, 1000)
            enviados.clear()
            rel.move_rel(-0.6, 0.0)
            check("relativo negativo fracionario ainda nao envia", enviados == [])
            rel.move_rel(-0.6, 0.0)
            ev = enviados[0][0]
            check(
                "relativo negativo move 1 px para tras",
                (ev.mi.dwFlags & wininput.MOUSE_ABSOLUTE) != 0
                and ev.mi.dx == (99 * 65536 + 1000 - 1) // 1000
                and (ev.mi.dx * 1000) // 65536 == 99,
            )
        finally:
            wininput.cursor_pos = original_cursor  # type: ignore[assignment]
    finally:
        wininput._send = original  # type: ignore[assignment]


def teste_mira() -> None:
    print("5) mira (Fase 2): janela em primeiro plano normalizada para a captura")
    norm = wininput.fg_rect_norm
    check("sem janela usa a captura inteira", norm((0, 0, 1200, 800), None) == (0.0, 0.0, 1.0, 1.0))
    check(
        "tela cheia = captura inteira",
        norm((0, 0, 1200, 800), (0, 0, 1200, 800)) == (0.0, 0.0, 1.0, 1.0),
    )
    r = norm((0, 0, 1200, 800), (300, 200, 600, 300))
    check(
        "janela no meio",
        all(abs(a - b) < 1e-6 for a, b in zip(r, (0.25, 0.25, 0.5, 0.375), strict=True)),
    )
    r = norm((0, 0, 1000, 500), (-100, -50, 400, 300))
    check(
        "janela saindo da captura e' cortada",
        all(abs(a - b) < 1e-6 for a, b in zip(r, (0.0, 0.0, 0.3, 0.5), strict=True)),
    )
    check(
        "pop-up minusculo nao desloca a mira",
        norm((0, 0, 1000, 500), (10, 10, 40, 30)) == (0.0, 0.0, 1.0, 1.0),
    )
    r = norm((1920, 0, 1920, 1080), (2020, 100, 800, 600))
    check(
        "monitor com origem deslocada",
        all(
            abs(a - b) < 1e-3
            for a, b in zip(
                r, (100 / 1920, 100 / 1080, 800 / 1920, 600 / 1080), strict=True
            )
        ),
    )
    rect = wininput.foreground_client_rect()
    check(
        "leitura da janela real nao levanta excecao",
        rect is None or (len(rect) == 4 and rect[2] > 0 and rect[3] > 0),
    )


def teste_editor_chaves() -> None:
    print("6) editor (Fase 3): teclas oferecidas pelo app sao aceitas pelo servidor")
    import re
    from pathlib import Path

    fonte = (
        Path(__file__).resolve().parent.parent
        / "android" / "app" / "src" / "main" / "java"
        / "io" / "github" / "gabriewg" / "poltergeist" / "GamepadProfile.kt"
    )
    texto = fonte.read_text(encoding="utf-8")
    bloco = texto.split("val SPECIAL: List<String> = listOf(", 1)[1].split(")", 1)[0]
    especiais = re.findall(r'"([a-z0-9]+)"', bloco)
    check("SPECIAL nao esta vazio", len(especiais) >= 30)
    check(
        "toda tecla especial do app existe no servidor",
        all(wininput.key_name(k) == k for k in especiais),
    )
    check(
        "letras e digitos do app existem no servidor",
        all(wininput.key_name(k) == k for k in [*"abcdefghijklmnopqrstuvwxyz", *"0123456789"]),
    )
    bloco_mouse = texto.split("val MOUSE: List<String> = listOf(", 1)[1].split(")", 1)[0]
    botoes = re.findall(r'"([a-z]+)"', bloco_mouse)
    check("botoes de mouse do app", botoes == ["left", "right", "middle"])

    hades = texto.split("fun hades()", 1)[1].split("private fun profiles", 1)[0]
    chaves = re.findall(r'(?:key|holdKey|stickUp|stickDown|stickLeft|stickRight)\s*=\s*"([^"]+)"', hades)
    check(
        "mapeamento do Hades usa teclas validas",
        len(chaves) >= 11 and all(wininput.key_name(k) == k for k in chaves),
    )
    mouse_hades = re.findall(r'mouse\s*=\s*"([^"]+)"', hades)
    check("mapeamento do Hades usa botoes validos", mouse_hades == ["left", "right"])


def main() -> int:
    asyncio.run(teste_normal())
    asyncio.run(teste_elevado())
    asyncio.run(teste_watchdog())
    teste_wininput()
    teste_mira()
    teste_editor_chaves()
    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes do gamepad passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
