#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Teste da area de transferencia do Windows (sem celular e sem GUI).

Le e escreve o clipboard de verdade via ctypes. O texto que estava copiado e'
restaurado no fim. Em plataformas sem clipboard do Windows, o teste e' pulado.

Uso:  .venv\\Scripts\\python.exe test_clip.py
"""

from __future__ import annotations

import sys

import clipboard

TEXTO = "Poltergeist \u2014 teste \u00e1rea de transfer\u00eancia\nlinha 2 \u2713"


def main() -> int:
    # O console do Windows pode estar em cp1252; nao deixar um acento ou emoji
    # derrubar o teste na hora de imprimir o texto lido.
    try:
        sys.stdout.reconfigure(errors="replace")  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        pass
    if not clipboard.available():
        print("clipboard do Windows indisponivel: teste pulado")
        return 0

    falhas = 0
    original = clipboard.read_text()
    try:
        # ---------------------------------------------------------- 1) ida e volta
        ok = clipboard.write_text(TEXTO)
        lido = clipboard.read_text()
        ok = ok and lido == TEXTO
        print(f"1) ida e volta: {'OK' if ok else 'FALHOU'} {lido!r}")
        falhas += 0 if ok else 1

        # ---------------------------------------------------------- 2) vazio
        ok = clipboard.write_text("")
        lido = clipboard.read_text()
        ok = ok and lido is None
        print(f"2) texto vazio: {'OK' if ok else 'FALHOU'} {lido!r}")
        falhas += 0 if ok else 1

        # ---------------------------------------------------------- 3) sequencia
        antes = clipboard.sequence()
        clipboard.write_text("sequencia 1")
        meio = clipboard.sequence()
        clipboard.write_text("sequencia 2")
        depois = clipboard.sequence()
        ok = meio != antes and depois != meio
        print(f"3) sequencia muda: {'OK' if ok else 'FALHOU'} {antes}->{meio}->{depois}")
        falhas += 0 if ok else 1

        # ---------------------------------------------------------- 4) hash anti-eco
        a = clipboard.hash_text("mesmo texto")
        b = clipboard.hash_text("mesmo texto")
        c = clipboard.hash_text("outro texto")
        ok = a == b and a != c and clipboard.hash_text(None) == ""
        print(f"4) hash anti-eco: {'OK' if ok else 'FALHOU'}")
        falhas += 0 if ok else 1

        # ---------------------------------------------------------- 5) acentos/emoji
        especial = "acentos: \u00e7\u00e3o, \u00e1gua; emoji: \U0001f47b"
        clipboard.write_text(especial)
        ok = clipboard.read_text() == especial
        print(f"5) unicode: {'OK' if ok else 'FALHOU'}")
        falhas += 0 if ok else 1
    finally:
        clipboard.write_text(original if original is not None else "")

    print("\nTUDO OK" if falhas == 0 else f"\n{falhas} FALHA(S)")
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())
