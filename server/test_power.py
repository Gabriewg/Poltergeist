#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes da energia do PC (sem apagar o monitor de verdade).

Uso:  .venv\\Scripts\\python.exe test_power.py
"""

from __future__ import annotations

import time

import power

falhas = 0


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


def _esperar(condicao, limite: float = 2.0) -> bool:
    fim = time.monotonic() + limite
    while time.monotonic() < fim:
        if condicao():
            return True
        time.sleep(0.01)
    return condicao()


def main() -> int:
    print("1) contador de sessoes")
    chamadas: list[int] = []
    original = power._execution_state
    power._execution_state = lambda flags: chamadas.append(flags) or True
    try:
        check("ninguem segurando", power.active_sessions() == 0)
        power.keep_awake()
        check("uma sessao", power.active_sessions() == 1)
        check(
            "pedido de sistema+display",
            _esperar(
                lambda: (
                    power.ES_CONTINUOUS
                    | power.ES_SYSTEM_REQUIRED
                    | power.ES_DISPLAY_REQUIRED
                )
                in chamadas
            ),
        )
        power.keep_awake()
        check("duas sessoes", power.active_sessions() == 2)
        power.allow_sleep()
        check("uma ainda ativa", power.active_sessions() == 1)
        check(
            "nao solta com sessao viva",
            power.ES_CONTINUOUS not in chamadas,
        )
        power.allow_sleep()
        check("nenhuma sessao", power.active_sessions() == 0)
        check(
            "solta a suspensao ao sair",
            _esperar(lambda: chamadas and chamadas[-1] == power.ES_CONTINUOUS),
        )
        power.allow_sleep()
        check("release extra nao fica negativo", power.active_sessions() == 0)
    finally:
        power._execution_state = original

    print("2) apagar/acender o monitor")
    pedidos: list[int] = []
    original_monitor = power._broadcast_monitor
    power._broadcast_monitor = lambda state: pedidos.append(state) or True
    try:
        check("apaga", power.monitor_off() and pedidos == [power.MONITOR_OFF])
        check("acende", power.monitor_on() and pedidos[-1] == power.MONITOR_ON)
    finally:
        power._broadcast_monitor = original_monitor

    print("3) chamada nativa devolve booleano")
    check("SetThreadExecutionState responde", isinstance(
        power._execution_state(power.ES_CONTINUOUS), bool
    ))

    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes de energia passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
