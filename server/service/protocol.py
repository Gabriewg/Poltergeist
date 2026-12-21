# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mensagens JSON do protocolo interno (v1).

Somente o necessario para a Fase 1: HELLO/HELLO_OK, PING/PONG, ERROR e a
recusa explicita de CAPTURE/INPUT enquanto o modo privilegiado esta desligado.
Nada aqui aceita caminho de arquivo, comando, shell ou URL.
"""

from __future__ import annotations

import hashlib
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


def caps(dados: dict[str, Any]) -> bytes:
    """Capacidades atuais do servico (resposta ao CAPS, sem criar agente)."""
    return _encode(dict(dados))


def parse_caps(payload: bytes) -> dict[str, Any]:
    obj = _decode(payload)
    return {
        "capture": _bool(obj, "capture"),
        "input": _bool(obj, "input"),
        "elevated": _bool(obj, "elevated"),
        "uac": _bool(obj, "uac"),
        "phase": _int(obj, "phase", 0, 99),
    }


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


def _bool(obj: dict[str, Any], key: str, default: bool = False) -> bool:
    value = obj.get(key, default)
    if not isinstance(value, bool):
        raise ProtocolError("bad_field", f"{key} precisa ser booleano")
    return value


def _number(obj: dict[str, Any], key: str, minimum: float, maximum: float) -> float:
    value = obj.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProtocolError("bad_field", f"{key} precisa ser numero")
    value = float(value)
    if not minimum <= value <= maximum:
        raise ProtocolError("bad_field", f"{key} fora da faixa")
    return value


# ---------------------------------------------------------------- captura

CAPTURE_MAX_WIDTH = 1920
CAPTURE_MIN_WIDTH = 320


def capture(max_w: int = 1280, quality: int = 70, fps: int = 8) -> bytes:
    return _encode(
        {
            "max_w": max(CAPTURE_MIN_WIDTH, min(CAPTURE_MAX_WIDTH, int(max_w))),
            "quality": max(20, min(95, int(quality))),
            "fps": max(1, min(15, int(fps))),
        }
    )


def parse_capture(payload: bytes) -> dict[str, Any]:
    obj = _decode(payload)
    return {
        "max_w": _int(obj, "max_w", CAPTURE_MIN_WIDTH, CAPTURE_MAX_WIDTH),
        "quality": _int(obj, "quality", 20, 95),
        "fps": _int(obj, "fps", 1, 15),
    }


# ---------------------------------------------------------------- desktop

DESKTOP_NAME_MAX = 64


def desktop_info(name: str, *, secure: bool, uac: bool, elevated: bool) -> bytes:
    return _encode(
        {
            "name": str(name)[:DESKTOP_NAME_MAX],
            "secure": bool(secure),
            "uac": bool(uac),
            "elevated": bool(elevated),
        }
    )


def parse_desktop_info(payload: bytes) -> dict[str, Any]:
    obj = _decode(payload)
    return {
        "name": _text(obj, "name", maximum=DESKTOP_NAME_MAX),
        "secure": _bool(obj, "secure"),
        "uac": _bool(obj, "uac"),
        "elevated": _bool(obj, "elevated"),
    }


# ---------------------------------------------------------------- quadro
#
# FRAME leva um quadro BGRA cru (o agente nao carrega codec de imagem). O
# servidor codifica em JPEG antes de mandar ao celular. Cabecalho de 16 bytes:
# [4 seq][2 w][2 h][8 ts] seguido de w*h*4 bytes. O campo `ts` (8 bytes) leva
# o tag do pedido de UAC atual (ver `uac_frame_tag`); 0 = sem tag (agente
# antigo), que o app trata como nao pertencente a nenhum pedido.

FRAME_HEADER = 16
FRAME_MAX_BYTES = framing.MAX_FRAME - FRAME_HEADER


def uac_frame_tag(token: str) -> int:
    """Tag de 64 bits nao nulo que amarra o quadro FRAME ao token do UAC.

    Deterministico para o mesmo token; o app calcula o mesmo valor a partir do
    token que recebeu em `uac_req`. `0` fica reservado para "sem tag".
    """
    texto = str(token or "")
    if not texto:
        return 0
    resumo = hashlib.sha256(
        ("poltergeist-uac-frame|" + texto).encode("utf-8")
    ).digest()
    tag = int.from_bytes(resumo[:8], "big")
    return tag or 1


def frame_header(seq: int, width: int, height: int, timestamp: int = 0) -> bytes:
    if not (1 <= width <= 8192) or not (1 <= height <= 8192):
        raise ProtocolError("bad_frame", "dimensoes do quadro invalidas")
    if width * height * 4 > FRAME_MAX_BYTES:
        raise ProtocolError("bad_frame", "quadro grande demais")
    return (
        int(seq & 0xFFFFFFFF).to_bytes(4, "big")
        + int(width).to_bytes(2, "big")
        + int(height).to_bytes(2, "big")
        + int(max(0, timestamp)).to_bytes(8, "big")
    )


def parse_frame(payload: bytes) -> dict[str, Any]:
    if len(payload) < FRAME_HEADER:
        raise ProtocolError("bad_frame", "cabecalho do quadro incompleto")
    seq = int.from_bytes(payload[0:4], "big")
    width = int.from_bytes(payload[4:6], "big")
    height = int.from_bytes(payload[6:8], "big")
    timestamp = int.from_bytes(payload[8:16], "big")
    if not (1 <= width <= 8192) or not (1 <= height <= 8192):
        raise ProtocolError("bad_frame", "dimensoes do quadro invalidas")
    esperado = width * height * 4
    corpo = payload[FRAME_HEADER:]
    if len(corpo) != esperado:
        raise ProtocolError("bad_frame", "tamanho do quadro nao confere")
    return {
        "seq": seq,
        "w": width,
        "h": height,
        "ts": timestamp,
        "data": corpo,
    }


# ---------------------------------------------------------------- entrada

INPUT_KINDS = frozenset({"m", "mr", "b", "c", "s", "k", "kt", "kh"})
BUTTONS = frozenset({"left", "right", "middle"})
KEYS = frozenset(
    {
        "esc", "tab", "enter", "backspace", "delete", "insert", "home", "end",
        "pageup", "pagedown", "left", "up", "right", "down", "space",
        "capslock", "numlock", "printscreen", "win", "apps", "ctrl", "shift",
        "alt", "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10",
        "f11", "f12",
    }
)
MAX_INPUT_TEXT = 512


def _key(value: Any) -> str:
    if not isinstance(value, str):
        raise ProtocolError("bad_input", "tecla precisa ser texto")
    key = value.strip().lower()
    if len(key) == 1 and (key.isalpha() and key.isascii() or key.isdigit()):
        return key
    if key not in KEYS:
        raise ProtocolError("bad_input", "tecla desconhecida")
    return key


def parse_input(payload: bytes) -> dict[str, Any]:
    """Valida um evento de entrada do app (mesmo formato do 0x11 externo)."""
    obj = _decode(payload)
    kind = obj.get("t")
    if kind not in INPUT_KINDS:
        raise ProtocolError("bad_input", "tipo de entrada desconhecido")
    evento: dict[str, Any] = {"t": kind}
    bbox = obj.get("bbox")
    if bbox is not None:
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            raise ProtocolError("bad_input", "bbox invalida")
        try:
            valores = [int(v) for v in bbox]
        except (TypeError, ValueError) as exc:
            raise ProtocolError("bad_input", "bbox invalida") from exc
        if abs(valores[0]) > 100000 or abs(valores[1]) > 100000:
            raise ProtocolError("bad_input", "bbox fora da faixa")
        if not (1 <= valores[2] <= 100000 and 1 <= valores[3] <= 100000):
            raise ProtocolError("bad_input", "bbox fora da faixa")
        evento["bbox"] = valores
    if kind == "m":
        evento["x"] = _number(obj, "x", 0.0, 1.0)
        evento["y"] = _number(obj, "y", 0.0, 1.0)
    elif kind == "mr":
        evento["dx"] = _number(obj, "dx", -100000.0, 100000.0)
        evento["dy"] = _number(obj, "dy", -100000.0, 100000.0)
    elif kind == "b":
        btn = obj.get("btn", "left")
        if btn not in BUTTONS:
            raise ProtocolError("bad_input", "botao desconhecido")
        evento["btn"] = btn
        evento["down"] = _bool(obj, "down")
    elif kind == "c":
        btn = obj.get("btn", "left")
        if btn not in BUTTONS:
            raise ProtocolError("bad_input", "botao desconhecido")
        evento["btn"] = btn
        evento["count"] = 2 if _int(obj, "count", 1, 2) >= 2 else 1
    elif kind == "s":
        evento["dy"] = _number(obj, "dy", -100000.0, 100000.0)
        evento["dx"] = _number(obj, "dx", -100000.0, 100000.0)
    elif kind == "k":
        evento["key"] = _key(obj.get("key"))
        mods = obj.get("mods", [])
        if not isinstance(mods, list) or len(mods) > 4:
            raise ProtocolError("bad_input", "modificadores invalidos")
        evento["mods"] = [_key(m) for m in mods]
    elif kind == "kh":
        # Tecla mantida pressionada (gamepad/analogico). `down=False` solta.
        evento["key"] = _key(obj.get("key"))
        evento["down"] = _bool(obj, "down")
    elif kind == "kt":
        texto = obj.get("text")
        if not isinstance(texto, str):
            raise ProtocolError("bad_input", "texto invalido")
        if len(texto) > MAX_INPUT_TEXT:
            raise ProtocolError("bad_input", "texto grande demais")
        evento["text"] = texto
    return evento


def input_event(evento: dict[str, Any]) -> bytes:
    """Serializa um evento ja' validado por `parse_input` (uso do servidor)."""
    return _encode(dict(evento))


def input_ack(ok: bool = True, code: str = "") -> bytes:
    return _encode({"ok": bool(ok), "code": str(code)[:64]})


def parse_input_ack(payload: bytes) -> dict[str, Any]:
    obj = _decode(payload)
    return {"ok": _bool(obj, "ok"), "code": _text(obj, "code", minimum=0, maximum=64)}


UAC_TOKEN_MIN = 8
UAC_TOKEN_MAX = 64
UAC_TEXT_MAX = 300
UAC_MAX_TEXTS = 20
UAC_MAX_BUTTONS = 8


def _uac_text(obj: dict[str, Any], key: str, *, maximum: int = UAC_TEXT_MAX) -> str:
    value = obj.get(key, "")
    if not isinstance(value, str):
        raise ProtocolError("bad_field", f"{key} precisa ser texto")
    return value[:maximum]


def uac_info(
    *,
    token: str,
    pid: int = 0,
    title: str = "",
    program: str = "",
    publisher: str = "",
    path: str = "",
    texts: list[str] | None = None,
    buttons: list[dict[str, Any]] | None = None,
    can_decide: bool = False,
    approve: str = "",
    deny: str = "",
    expires_in: int = 0,
    reason: str = "",
) -> bytes:
    """Detalhes do `consent.exe` lidos por UI Automation (agente -> servidor)."""
    linhas = []
    for item in (texts or [])[:UAC_MAX_TEXTS]:
        if isinstance(item, str):
            linhas.append(item[:UAC_TEXT_MAX])
    botoes = []
    for item in (buttons or [])[:UAC_MAX_BUTTONS]:
        if not isinstance(item, dict):
            continue
        nome = item.get("name", "")
        ident = item.get("id", "")
        if not isinstance(nome, str) or not isinstance(ident, str):
            continue
        botoes.append({"name": nome[:120], "id": ident[:120]})
    return _encode(
        {
            "token": str(token)[:UAC_TOKEN_MAX],
            "pid": max(0, int(pid)),
            "title": str(title)[:200],
            "program": str(program)[:200],
            "publisher": str(publisher)[:200],
            "path": str(path)[:400],
            "texts": linhas,
            "buttons": botoes,
            "can_decide": bool(can_decide),
            "approve": str(approve)[:120],
            "deny": str(deny)[:120],
            "expires_in": max(0, min(600, int(expires_in))),
            "reason": str(reason)[:200],
        }
    )


def parse_uac_info(payload: bytes) -> dict[str, Any]:
    obj = _decode(payload)
    token = _text(obj, "token", minimum=UAC_TOKEN_MIN, maximum=UAC_TOKEN_MAX)
    textos = obj.get("texts", [])
    if not isinstance(textos, list) or len(textos) > UAC_MAX_TEXTS:
        raise ProtocolError("bad_field", "texts invalido")
    linhas: list[str] = []
    for item in textos:
        if not isinstance(item, str) or len(item) > UAC_TEXT_MAX:
            raise ProtocolError("bad_field", "texts invalido")
        linhas.append(item)
    botoes = obj.get("buttons", [])
    if not isinstance(botoes, list) or len(botoes) > UAC_MAX_BUTTONS:
        raise ProtocolError("bad_field", "buttons invalido")
    lista: list[dict[str, str]] = []
    for item in botoes:
        if not isinstance(item, dict):
            raise ProtocolError("bad_field", "buttons invalido")
        nome = item.get("name", "")
        ident = item.get("id", "")
        if not isinstance(nome, str) or not isinstance(ident, str):
            raise ProtocolError("bad_field", "buttons invalido")
        lista.append({"name": nome[:120], "id": ident[:120]})
    return {
        "token": token,
        "pid": _int(obj, "pid", 0, 1_000_000),
        "title": _uac_text(obj, "title", maximum=200),
        "program": _uac_text(obj, "program", maximum=200),
        "publisher": _uac_text(obj, "publisher", maximum=200),
        "path": _uac_text(obj, "path", maximum=400),
        "texts": linhas,
        "buttons": lista,
        "can_decide": _bool(obj, "can_decide"),
        "approve": _uac_text(obj, "approve", maximum=120),
        "deny": _uac_text(obj, "deny", maximum=120),
        "expires_in": _int(obj, "expires_in", 0, 600),
        "reason": _uac_text(obj, "reason", maximum=200),
    }


def uac_decide(approve: bool, token: str) -> bytes:
    return _encode({"approve": bool(approve), "token": str(token)[:UAC_TOKEN_MAX]})


def parse_uac_decide(payload: bytes) -> dict[str, Any]:
    obj = _decode(payload)
    return {
        "approve": _bool(obj, "approve"),
        "token": _text(obj, "token", minimum=UAC_TOKEN_MIN, maximum=UAC_TOKEN_MAX),
    }


def uac_result(ok: bool, code: str = "", message: str = "") -> bytes:
    return _encode({"ok": bool(ok), "code": str(code)[:64], "msg": str(message)[:MAX_TEXT]})


def parse_uac_result(payload: bytes) -> dict[str, Any]:
    obj = _decode(payload)
    return {
        "ok": _bool(obj, "ok"),
        "code": _text(obj, "code", minimum=0, maximum=64),
        "msg": _text(obj, "msg", minimum=0, maximum=MAX_TEXT),
    }


def encode(mtype: int, payload: bytes = b"") -> bytes:
    return framing.pack(mtype, payload)
