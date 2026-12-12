# SPDX-License-Identifier: AGPL-3.0-or-later
"""Area de transferencia do Windows via ctypes, sem dependencias externas.

So' texto (CF_UNICODETEXT) por enquanto. As operacoes sao curtas, mas
`OpenClipboard` pode falhar por um instante se outro programa estiver usando o
clipboard: por isso ha' algumas tentativas com espera curta. Quem chama deve
evitar segurar o loop do asyncio (use `asyncio.to_thread`).
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import time

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

_IS_WINDOWS = os.name == "nt"

if _IS_WINDOWS:
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32

    _user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    _user32.OpenClipboard.restype = ctypes.c_bool
    _user32.CloseClipboard.restype = ctypes.c_bool
    _user32.EmptyClipboard.restype = ctypes.c_bool
    _user32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
    _user32.IsClipboardFormatAvailable.restype = ctypes.c_bool
    _user32.GetClipboardData.argtypes = [ctypes.c_uint]
    _user32.GetClipboardData.restype = ctypes.c_void_p
    _user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    _user32.SetClipboardData.restype = ctypes.c_void_p
    _user32.GetClipboardSequenceNumber.restype = ctypes.c_uint

    _kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = ctypes.c_void_p
    _kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    _kernel32.GlobalUnlock.restype = ctypes.c_bool
    _kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    _kernel32.GlobalFree.restype = ctypes.c_void_p


def available() -> bool:
    """O servidor consegue falar com o clipboard desta plataforma?"""
    return _IS_WINDOWS


def sequence() -> int:
    """Numero de sequencia do clipboard (muda a cada alteracao, sem abrir)."""
    if not _IS_WINDOWS:
        return 0
    return int(_user32.GetClipboardSequenceNumber())


def _open(retries: int = 5, delay: float = 0.02) -> bool:
    for _ in range(max(1, retries)):
        if _user32.OpenClipboard(None):
            return True
        time.sleep(delay)
    return False


def read_text() -> str | None:
    """Texto atual do clipboard (None se vazio, sem texto ou ocupado)."""
    if not _IS_WINDOWS or not _open():
        return None
    try:
        if not _user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        handle = _user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            texto = ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(handle)
        return texto or None
    finally:
        _user32.CloseClipboard()


def write_text(texto: str) -> bool:
    """Substitui o clipboard por `texto` (False se nao deu para abrir)."""
    if not _IS_WINDOWS or not _open():
        return False
    dados = texto.encode("utf-16-le") + b"\x00\x00"
    try:
        if not _user32.EmptyClipboard():
            return False
        buffer = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(dados))
        if not buffer:
            return False
        ptr = _kernel32.GlobalLock(buffer)
        if not ptr:
            _kernel32.GlobalFree(buffer)
            return False
        ctypes.memmove(ptr, dados, len(dados))
        _kernel32.GlobalUnlock(buffer)
        # SetClipboardData assume a posse do buffer; nao liberar depois do sucesso.
        if not _user32.SetClipboardData(CF_UNICODETEXT, buffer):
            _kernel32.GlobalFree(buffer)
            return False
        return True
    finally:
        _user32.CloseClipboard()


def hash_text(texto: str | None) -> str:
    """Impressao usada para nao ecoar o mesmo conteudo de volta."""
    if not texto:
        return ""
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()
