# SPDX-License-Identifier: AGPL-3.0-or-later
"""Host e broker do servico do Windows.

A rede **nunca** entra neste pacote: nao ha import de `socket`, `asyncio` de
rede, TLS, PIN ou arquivos do usuario. O unico canal e' o named pipe local.
"""

from __future__ import annotations

__all__ = [
    "acl",
    "agent",
    "agentmgr",
    "broker",
    "config",
    "desktop",
    "framing",
    "identity",
    "pipe",
    "protocol",
    "winsvc",
]
