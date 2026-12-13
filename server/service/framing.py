# SPDX-License-Identifier: AGPL-3.0-or-later
"""Enquadramento do protocolo interno do servico (pipe local).

Mesmo formato do protocolo externo, mas com limites proprios:

    [4 bytes tamanho BE][1 byte tipo][payload]

O tamanho inclui o byte de tipo. Tudo e' conferido *antes* de alocar ou ler o
corpo, para que um cliente local nao consiga pedir um buffer gigante.
"""

from __future__ import annotations

import struct

# ---------------------------------------------------------------- limites

MAX_CONTROL = 64 * 1024          # mensagem de controle (JSON)
MAX_FRAME = 8 * 1024 * 1024      # um quadro de video/jpeg (fase 2)
HEADER = 4

# ---------------------------------------------------------------- tipos

HELLO = 0x01
HELLO_OK = 0x02
CAPTURE = 0x10
FRAME = 0x11
INPUT = 0x12
DESKTOP = 0x13
DESKTOP_INFO = 0x14
CAPS = 0x15
INPUT_ACK = 0x16
UAC_INFO = 0x17
UAC_DECIDE = 0x18
UAC_RESULT = 0x19
PING = 0x20
PONG = 0x21
STOP = 0x30
ERROR = 0x7F

KNOWN_TYPES = frozenset(
    {
        HELLO,
        HELLO_OK,
        CAPTURE,
        FRAME,
        INPUT,
        DESKTOP,
        DESKTOP_INFO,
        CAPS,
        INPUT_ACK,
        UAC_INFO,
        UAC_DECIDE,
        UAC_RESULT,
        PING,
        PONG,
        STOP,
        ERROR,
    }
)


class FrameError(ValueError):
    """Mensagem invalida (tamanho, tipo ou truncamento)."""


def pack(mtype: int, payload: bytes = b"", max_size: int = MAX_CONTROL) -> bytes:
    """Monta uma mensagem. Recusa tipo desconhecido e payload acima do limite."""
    if mtype not in KNOWN_TYPES:
        raise FrameError(f"tipo desconhecido: {mtype:#x}")
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise FrameError("payload precisa ser bytes")
    size = len(payload) + 1
    if size > max_size or size > MAX_FRAME:
        raise FrameError(f"mensagem grande demais: {size} bytes")
    return struct.pack(">I", size) + bytes((mtype,)) + bytes(payload)


def header_size(header: bytes) -> int:
    """Valida o cabecalho de 4 bytes e devolve o tamanho declarado."""
    if len(header) != HEADER:
        raise FrameError("cabecalho incompleto")
    (size,) = struct.unpack(">I", header)
    if size < 1 or size > MAX_FRAME:
        raise FrameError(f"tamanho de mensagem invalido: {size}")
    return size


def unpack(data: bytes, max_size: int = MAX_CONTROL) -> tuple[int, bytes]:
    """Valida uma mensagem completa (cabecalho incluso) e separa tipo/payload."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise FrameError("mensagem precisa ser bytes")
    data = bytes(data)
    size = header_size(data[:HEADER])
    if len(data) != HEADER + size:
        raise FrameError(
            f"tamanho nao confere: cabecalho={size} corpo={len(data) - HEADER}"
        )
    if size > max_size:
        raise FrameError(f"mensagem acima do limite: {size} > {max_size}")
    mtype = data[HEADER]
    if mtype not in KNOWN_TYPES:
        raise FrameError(f"tipo desconhecido: {mtype:#x}")
    return mtype, data[HEADER + 1 :]
