# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mensagens JSON do protocolo interno (v1).

Somente o necessario para a Fase 1: HELLO/HELLO_OK, PING/PONG, ERROR e a
recusa explicita de CAPTURE/INPUT enquanto o modo privilegiado esta desligado.
Nada aqui aceita caminho de arquivo, comando, shell ou URL.
"""

from __future__ import annotations

import json
from typing import Any

from . import framing

PROTOCOL_VERSION = 1
NONCE_MIN = 16
NONCE_MAX = 128
MAX_TEXT = 512


class ProtocolError(ValueError):
    """Payload JSON invalido para o tipo esperado."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _encode(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _decode(payload: bytes) -> dict[str, Any]:
    try:
        obj = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("bad_json", "payload nao e' JSON valido") from exc
    if not isinstance(obj, dict):
        raise ProtocolError("bad_json", "payload precisa ser um objeto")
    return obj


def _int(obj: dict[str, Any], key: str, minimum: int = 0, maximum: int | None = None) -> int:
    value = obj.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProtocolError("bad_field", f"{key} precisa ser inteiro")
    if value < minimum or (maximum is not None and value > maximum):
        raise ProtocolError("bad_field", f"{key} fora da faixa")
    return value


def _text(obj: dict[str, Any], key: str, *, minimum: int = 1, maximum: int = MAX_TEXT) -> str:
    value = obj.get(key)
    if not isinstance(value, str):
        raise ProtocolError("bad_field", f"{key} precisa ser texto")
    if not minimum <= len(value) <= maximum:
        raise ProtocolError("bad_field", f"{key} com tamanho invalido")
    return value


def hello(pid: int, session: int, nonce: str, caps: dict[str, Any] | None = None) -> bytes:
    return _encode(
        {
            "v": PROTOCOL_VERSION,
            "pid": pid,
            "session": session,
            "nonce": nonce,
            "caps": caps or {},
        }
    )


def parse_hello(payload: bytes, expected_session: int | None = None) -> dict[str, Any]:
    obj = _decode(payload)
    if _int(obj, "v", 1, 1) != PROTOCOL_VERSION:
        raise ProtocolError("bad_version", "versao do protocolo nao suportada")
    pid = _int(obj, "pid", 1)
    session = _int(obj, "session", 0)
    nonce = _text(obj, "nonce", minimum=NONCE_MIN, maximum=NONCE_MAX)
    caps = obj.get("caps", {})
    if not isinstance(caps, dict):
        raise ProtocolError("bad_field", "caps precisa ser um objeto")
    if expected_session is not None and session != expected_session:
        raise ProtocolError("bad_session", "sessao diferente da sessao do agente")
    return {"v": PROTOCOL_VERSION, "pid": pid, "session": session, "nonce": nonce, "caps": caps}


def hello_ok(session: int, desktop: str, caps: dict[str, Any]) -> bytes:
    return _encode({"v": PROTOCOL_VERSION, "session": session, "desktop": desktop, "caps": caps})


def parse_hello_ok(payload: bytes) -> dict[str, Any]:
    obj = _decode(payload)
    if _int(obj, "v", 1, 1) != PROTOCOL_VERSION:
        raise ProtocolError("bad_version", "versao do protocolo nao suportada")
    session = _int(obj, "session", 0)
    desktop = _text(obj, "desktop", maximum=64)
    caps = obj.get("caps", {})
    if not isinstance(caps, dict):
        raise ProtocolError("bad_field", "caps precisa ser um objeto")
    return {"v": PROTOCOL_VERSION, "session": session, "desktop": desktop, "caps": caps}


def ping(timestamp: int = 0) -> bytes:
    return _encode({"ts": int(timestamp)})


def parse_ping(payload: bytes) -> dict[str, Any]:
    obj = _decode(payload)
    return {"ts": _int(obj, "ts", 0)}


def pong(timestamp: int = 0) -> bytes:
    return ping(timestamp)


def error(code: str, message: str) -> bytes:
    code = str(code)[:64]
    message = str(message)[:MAX_TEXT]
    return _encode({"code": code, "msg": message})


def parse_error(payload: bytes) -> dict[str, str]:
    obj = _decode(payload)
    return {
        "code": _text(obj, "code", maximum=64),
        "msg": _text(obj, "msg", maximum=MAX_TEXT),
    }


def encode(mtype: int, payload: bytes = b"") -> bytes:
    return framing.pack(mtype, payload)
