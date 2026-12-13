# SPDX-License-Identifier: AGPL-3.0-or-later
"""Leitura e decisao do `consent.exe` por UI Automation (somente no agente).

O agente roda como `SYSTEM` na sessao do console e prende a thread no desktop
seguro (`Winlogon`) antes de chegar aqui. Nesse contexto, o UI Automation expoe
a arvore do dialogo do UAC: textos (programa, editor, origem) e os botoes
Sim/Nao. O agente nunca decide sozinho: ele apenas le a janela e, quando o app
pede, invoca o botao escolhido pelo usuario.

Este modulo usa COM puro via `ctypes` (sem comtypes/pywin32) para o
`PoltergeistService.exe` continuar pequeno e sem gerar modulos em tempo de
execucao. A API publica e':

    read_window(hwnd) -> WindowInfo       (toca no Windows)
    summarize(...) -> dict                (funcao pura, testavel)
    invoke_button(hwnd, name, auto_id)    (toca no Windows)
"""

from __future__ import annotations

import ctypes
import hashlib
import re
import uuid
from ctypes import wintypes
from dataclasses import dataclass, field

# ---------------------------------------------------------------- constantes

COINIT_MULTITHREADED = 0x0
CLSCTX_INPROC_SERVER = 0x1
VT_EMPTY = 0
VT_NULL = 1
VT_I4 = 3
VT_R8 = 5
VT_BSTR = 8
VT_BOOL = 11

UIA_ControlTypePropertyId = 30003
UIA_NamePropertyId = 30005
UIA_IsEnabledPropertyId = 30010
UIA_AutomationIdPropertyId = 30011
UIA_ClassNamePropertyId = 30012
UIA_NativeWindowHandlePropertyId = 30020
UIA_IsOffscreenPropertyId = 30022

UIA_InvokePatternId = 10000
UIA_LegacyIAccessiblePatternId = 10018

UIA_ButtonControlTypeId = 50000
UIA_TextControlTypeId = 50020
UIA_CustomControlTypeId = 50025
UIA_GroupControlTypeId = 50026
UIA_PaneControlTypeId = 50033

TREE_SCOPE_DESCENDANTS = 0x4

CLSID_CUIAutomation = "{FF48DBA4-60EF-4201-AA87-54103EEF594E}"
IID_IUIAutomation = "{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}"

MAX_LINES = 32
MAX_LINE_CHARS = 300
MAX_BUTTONS = 8

HRESULT = ctypes.c_long


class UiaError(RuntimeError):
    """UI Automation indisponivel ou arvore inesperada."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------- COM basico


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def parse(cls, value: str) -> "GUID":
        u = uuid.UUID(value)
        g = cls()
        g.Data1 = u.time_low
        g.Data2 = u.time_mid
        g.Data3 = u.time_hi_version
        for i, b in enumerate(u.bytes[8:]):
            g.Data4[i] = b
        return g


class VARIANT(ctypes.Structure):
    """VARIANT minimo para ler os tipos usados pelo UIA (x64 e x86)."""

    _fields_ = [
        ("vt", ctypes.c_ushort),
        ("r1", ctypes.c_ushort),
        ("r2", ctypes.c_ushort),
        ("r3", ctypes.c_ushort),
        ("value", ctypes.c_void_p),
        ("extra", ctypes.c_void_p),
    ]


ole32 = ctypes.WinDLL("ole32", use_last_error=True)
oleaut32 = ctypes.WinDLL("oleaut32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)

ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, wintypes.DWORD)
ole32.CoInitializeEx.restype = HRESULT
ole32.CoUninitialize.argtypes = ()
ole32.CoUninitialize.restype = None
ole32.CoCreateInstance.argtypes = (
    ctypes.POINTER(GUID),
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(GUID),
    ctypes.POINTER(ctypes.c_void_p),
)
ole32.CoCreateInstance.restype = HRESULT
oleaut32.VariantClear.argtypes = (ctypes.POINTER(VARIANT),)
oleaut32.VariantClear.restype = HRESULT
user32.GetForegroundWindow.argtypes = ()
user32.GetForegroundWindow.restype = wintypes.HWND
user32.IsWindow.argtypes = (wintypes.HWND,)
user32.IsWindow.restype = wintypes.BOOL


def _method(ptr: int, index: int, restype, *argtypes):
    """Monta uma chamada de vtable COM (indice ja' contando IUnknown)."""
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
    address = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[index]
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(address)


def _release(ptr: int | None) -> None:
    if ptr:
        try:
            _method(ptr, 2, HRESULT)(ptr)
        except Exception:  # noqa: BLE001 - liberar nunca deve derrubar o agente
            pass


def _variant_value(var: VARIANT):
    # vt/reservados ocupam 8 bytes; o valor comeca logo depois.
    addr = ctypes.addressof(var) + 8
    if var.vt == VT_BSTR:
        return ctypes.wstring_at(var.value) if var.value else ""
    if var.vt == VT_BOOL:
        return bool(ctypes.c_short.from_address(addr).value)
    if var.vt == VT_I4:
        return int(ctypes.c_int.from_address(addr).value)
    if var.vt == VT_R8:
        return float(ctypes.c_double.from_address(addr).value)
    return None


def _prop(element: int, prop: int):
    var = VARIANT()
    hr = _method(element, 10, HRESULT, ctypes.c_int, ctypes.POINTER(VARIANT))(
        element, prop, ctypes.byref(var)
    )
    if hr < 0:
        return None
    try:
        return _variant_value(var)
    finally:
        oleaut32.VariantClear(ctypes.byref(var))


# ---------------------------------------------------------------- leitura


@dataclass
class Button:
    name: str
    automation_id: str = ""
    class_name: str = ""
    control_type: int = UIA_ButtonControlTypeId

    def as_dict(self) -> dict[str, str]:
        return {
            "name": self.name[:120],
            "id": self.automation_id[:120],
            "class": self.class_name[:80],
        }


@dataclass
class WindowInfo:
    title: str = ""
    lines: list[str] = field(default_factory=list)
    buttons: list[Button] = field(default_factory=list)
    pid: int = 0
    hwnd: int = 0


def _com_scope():
    class _Scope:
        def __enter__(self):
            hr = ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
            # S_FALSE (1) = ja' inicializado nesta thread. RPC_E_CHANGED_MODE
            # (0x80010106) = a thread ja' esta' em STA: o UI Automation tambem
            # funciona, so' nao somos nos que inicializamos.
            self.owned = hr in (0, 1)
            if not self.owned and (hr & 0xFFFFFFFF) != 0x80010106:
                raise UiaError("uia_init", f"CoInitializeEx falhou ({hr & 0xFFFFFFFF:#x})")
            return self

        def __exit__(self, *_exc):
            if self.owned:
                ole32.CoUninitialize()
            return False

    return _Scope()


def _create_uia() -> int:
    clsid = GUID.parse(CLSID_CUIAutomation)
    iid = GUID.parse(IID_IUIAutomation)
    ptr = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(
        ctypes.byref(clsid), None, CLSCTX_INPROC_SERVER, ctypes.byref(iid), ctypes.byref(ptr)
    )
    if hr < 0 or not ptr.value:
        raise UiaError("uia_create", f"CoCreateInstance falhou ({hr & 0xFFFFFFFF:#x})")
    return int(ptr.value)


def _elements(uia: int, hwnd: int):
    """Itera os descendentes da janela, devolvendo dicts simples."""
    elem = ctypes.c_void_p()
    hr = _method(uia, 6, HRESULT, wintypes.HWND, ctypes.POINTER(ctypes.c_void_p))(
        uia, hwnd, ctypes.byref(elem)
    )
    if hr < 0 or not elem.value:
        raise UiaError("uia_window", "janela nao exposta pelo UI Automation")
    cond = ctypes.c_void_p()
    arr = ctypes.c_void_p()
    try:
        hr = _method(uia, 21, HRESULT, ctypes.POINTER(ctypes.c_void_p))(uia, ctypes.byref(cond))
        if hr < 0 or not cond.value:
            raise UiaError("uia_condition", "condicao do UIA nao criada")
        hr = _method(
            int(elem.value),
            6,
            HRESULT,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )(int(elem.value), TREE_SCOPE_DESCENDANTS, cond, ctypes.byref(arr))
        if hr < 0 or not arr.value:
            raise UiaError("uia_find", "arvore do UIA indisponivel")
        # O FindAll nao inclui a propria janela; leia o nome dela primeiro.
        yield {
            "is_root": True,
            "name": _prop(int(elem.value), UIA_NamePropertyId) or "",
            "id": "",
            "class": "",
            "type": 0,
            "enabled": True,
            "offscreen": False,
            "hwnd": int(elem.value),
        }
        total = ctypes.c_int()
        hr = _method(int(arr.value), 3, HRESULT, ctypes.POINTER(ctypes.c_int))(
            int(arr.value), ctypes.byref(total)
        )
        if hr < 0:
            raise UiaError("uia_count", "contagem do UIA indisponivel")
        for i in range(max(0, int(total.value))):
            child = ctypes.c_void_p()
            hr = _method(
                int(arr.value), 4, HRESULT, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
            )(int(arr.value), i, ctypes.byref(child))
            if hr < 0 or not child.value:
                continue
            try:
                yield {
                    "is_root": False,
                    "name": _prop(int(child.value), UIA_NamePropertyId) or "",
                    "id": _prop(int(child.value), UIA_AutomationIdPropertyId) or "",
                    "class": _prop(int(child.value), UIA_ClassNamePropertyId) or "",
                    "type": _prop(int(child.value), UIA_ControlTypePropertyId) or 0,
                    "enabled": bool(_prop(int(child.value), UIA_IsEnabledPropertyId)),
                    "offscreen": bool(_prop(int(child.value), UIA_IsOffscreenPropertyId)),
                    "hwnd": int(_prop(int(child.value), UIA_NativeWindowHandlePropertyId) or 0),
                }
            finally:
                _release(int(child.value))
    finally:
        _release(int(arr.value) if arr.value else None)
        _release(int(cond.value) if cond.value else None)
        _release(int(elem.value) if elem.value else None)


def read_window(hwnd: int | None = None) -> WindowInfo:
    """Le titulo, textos e botoes visiveis do dialogo do UAC."""
    hwnd = int(hwnd or user32.GetForegroundWindow() or 0)
    if not hwnd or not user32.IsWindow(hwnd):
        raise UiaError("uia_no_window", "nenhuma janela em primeiro plano")
    with _com_scope():
        uia = _create_uia()
        try:
            info = WindowInfo(hwnd=hwnd)
            for item in _elements(uia, hwnd):
                if item["offscreen"]:
                    continue
                name = _clean(str(item["name"]))
                if item["is_root"]:
                    info.title = name
                    continue
                tipo = int(item["type"])
                if tipo == UIA_ButtonControlTypeId and item["enabled"]:
                    if len(info.buttons) < MAX_BUTTONS:
                        info.buttons.append(
                            Button(
                                name=name,
                                automation_id=str(item["id"]),
                                class_name=str(item["class"]),
                                control_type=tipo,
                            )
                        )
                elif name and tipo in (
                    UIA_TextControlTypeId,
                    UIA_CustomControlTypeId,
                    UIA_GroupControlTypeId,
                    UIA_PaneControlTypeId,
                ):
                    if name not in info.lines and len(info.lines) < MAX_LINES:
                        info.lines.append(name[:MAX_LINE_CHARS])
            if not info.title:
                info.title = info.lines[0] if info.lines else ""
            # O UIA costuma repetir o titulo como primeiro texto; remove.
            if info.lines and info.title and info.lines[0] == info.title:
                info.lines = info.lines[1:]
            return info
        finally:
            _release(uia)


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").replace("\u200b", "")).strip()


# ---------------------------------------------------------------- resumo puro

_APPROVE = {
    "yes", "sim", "ja", "ja!", "oui", "si", "sí", "weiter", "continue",
    "continuar", "allow", "permitir", "zulassen", "tillat", "tillåt", "da",
    "да", "是", "はい", "예", "ใช่", "好",
}
_DENY = {
    "no", "não", "nao", "nein", "non", "niet", "cancel", "cancelar",
    "abbrechen", "annuler", "deny", "negar", "nicht zulassen", "否定",
    "いいえ", "아니요", "ไม่", "不要",
}
_PUBLISHER_LABEL = re.compile(
    r"^(?:verified\s+publisher|publisher|editor\s+verificado|editor|"
    r"herausgeber|éditeur|fabricante)\s*[:\-]\s*(.+)$",
    re.IGNORECASE,
)
_PATH = re.compile(r"(?:[A-Za-z]:\\|\\\\)[^\"<>|\r\n]{2,400}")
_QUESTION_HINTS = ("?", "¿", "？")


def _normalize_button(value: str) -> str:
    text = _clean(value).casefold()
    text = text.replace("&", "").strip(" .:!()[]")
    return text


def _match_buttons(buttons: list[Button]) -> tuple[Button | None, Button | None]:
    approve = deny = None
    for button in buttons:
        name = _normalize_button(button.name)
        ident = _normalize_button(button.automation_id).replace(" ", "")
        if approve is None and (
            name in _APPROVE or ident in {"yesbutton", "approvebutton", "allowbutton"}
        ):
            approve = button
        if deny is None and (
            name in _DENY or ident in {"nobutton", "denybutton", "cancelbutton"}
        ):
            deny = button
    return approve, deny


def summarize(title: str, lines: list[str], buttons: list[Button]) -> dict:
    """Extrai programa/editor/caminho e decide se os dois botoes existem.

    E' deliberadamente conservador: se nao reconhecer Sim **e** Nao, devolve
    `can_decide=False` e o app continua no espelho (modo somente leitura).
    """
    title = _clean(title)
    limpos: list[str] = []
    for line in lines:
        texto = _clean(line)
        if texto and texto not in limpos:
            limpos.append(texto[:MAX_LINE_CHARS])
        if len(limpos) >= MAX_LINES:
            break
    publisher = ""
    path = ""
    for line in limpos:
        achado = _PUBLISHER_LABEL.match(line)
        if achado and not publisher:
            publisher = achado.group(1).strip()
        if not path:
            achado_path = _PATH.search(line)
            if achado_path:
                path = achado_path.group(0).strip()
    # Programa: primeira linha "de conteudo" que nao seja a pergunta/titulo.
    program = ""
    for line in limpos:
        if line == title:
            continue
        if any(h in line for h in _QUESTION_HINTS):
            continue
        if _PUBLISHER_LABEL.match(line):
            continue
        if _PATH.search(line):
            continue
        if len(line) < 2:
            continue
        program = line
        break
    approve, deny = _match_buttons(buttons)
    return {
        "title": title[:200],
        "program": program[:200],
        "publisher": publisher[:200],
        "path": path[:400],
        "texts": limpos[:20],
        "buttons": [b.as_dict() for b in buttons[:MAX_BUTTONS]],
        "can_decide": bool(approve is not None and deny is not None),
        "approve_name": approve.name if approve else "",
        "deny_name": deny.name if deny else "",
    }


def token_for(pid: int, hwnd: int, title: str, resumo: dict) -> str:
    base = (
        f"{int(pid)}|{int(hwnd)}|{resumo.get('title', '')}|"
        f"{resumo.get('program', '')}|{resumo.get('approve_name', '')}|"
        f"{resumo.get('deny_name', '')}"
    )
    return hashlib.sha256(base.encode("utf-8", "replace")).hexdigest()[:16]


# ---------------------------------------------------------------- acao


def invoke_button(hwnd: int, name: str, automation_id: str = "") -> None:
    """Invoca o botao Sim/Nao pelo nome/id (InvokePattern ou Legacy)."""
    with _com_scope():
        uia = _create_uia()
        try:
            _invoke_walk(uia, int(hwnd), name, automation_id)
        finally:
            _release(uia)


def _invoke_walk(uia: int, hwnd: int, name: str, automation_id: str) -> None:
    alvo_nome = _normalize_button(name)
    alvo_id = _normalize_button(automation_id).replace(" ", "")
    elem = ctypes.c_void_p()
    hr = _method(uia, 6, HRESULT, wintypes.HWND, ctypes.POINTER(ctypes.c_void_p))(
        uia, hwnd, ctypes.byref(elem)
    )
    if hr < 0 or not elem.value:
        raise UiaError("uia_window", "janela nao exposta pelo UI Automation")
    cond = ctypes.c_void_p()
    arr = ctypes.c_void_p()
    try:
        hr = _method(uia, 21, HRESULT, ctypes.POINTER(ctypes.c_void_p))(uia, ctypes.byref(cond))
        if hr < 0 or not cond.value:
            raise UiaError("uia_condition", "condicao do UIA nao criada")
        hr = _method(
            int(elem.value),
            6,
            HRESULT,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )(int(elem.value), TREE_SCOPE_DESCENDANTS, cond, ctypes.byref(arr))
        if hr < 0 or not arr.value:
            raise UiaError("uia_find", "arvore do UIA indisponivel")
        total = ctypes.c_int()
        _method(int(arr.value), 3, HRESULT, ctypes.POINTER(ctypes.c_int))(
            int(arr.value), ctypes.byref(total)
        )
        for i in range(max(0, int(total.value))):
            child = ctypes.c_void_p()
            hr = _method(
                int(arr.value), 4, HRESULT, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
            )(int(arr.value), i, ctypes.byref(child))
            if hr < 0 or not child.value:
                continue
            ptr = int(child.value)
            achado = False
            try:
                tipo = int(_prop(ptr, UIA_ControlTypePropertyId) or 0)
                if tipo != UIA_ButtonControlTypeId:
                    continue
                if _prop(ptr, UIA_IsOffscreenPropertyId):
                    continue
                nome = _normalize_button(str(_prop(ptr, UIA_NamePropertyId) or ""))
                ident = _normalize_button(
                    str(_prop(ptr, UIA_AutomationIdPropertyId) or "")
                ).replace(" ", "")
                if not ((alvo_id and ident == alvo_id) or (alvo_nome and nome == alvo_nome)):
                    continue
                achado = True
                if _invoke(ptr):
                    return
            finally:
                _release(ptr)
            if achado:
                # O botao existe mas nao aceita Invoke/Legacy: nao adianta
                # procurar outro botao com o mesmo nome.
                raise UiaError("uac_pattern", "botao do UAC sem padrao de acao")
        raise UiaError("uac_button", "botao do UAC nao encontrado")
    finally:
        _release(int(arr.value) if arr.value else None)
        _release(int(cond.value) if cond.value else None)
        _release(int(elem.value) if elem.value else None)


def _invoke(element: int) -> bool:
    # GetCurrentPattern e' o slot 16 de IUIAutomationElement (17 e'
    # GetCachedPattern, que falha sem cache); Invoke e' o slot 3 do padrao.
    pattern = ctypes.c_void_p()
    hr = _method(
        element, 16, HRESULT, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
    )(element, UIA_InvokePatternId, ctypes.byref(pattern))
    if hr >= 0 and pattern.value:
        try:
            hr = _method(int(pattern.value), 3, HRESULT)(int(pattern.value))
            if hr >= 0:
                return True
        finally:
            _release(int(pattern.value))
    # Reserva: alguns botoes do UAC so' expoem o padrao legado
    # (ILegacyIAccessiblePattern::DoDefaultAction tambe' e' o slot 3/4).
    legacy = ctypes.c_void_p()
    hr = _method(
        element, 16, HRESULT, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
    )(element, UIA_LegacyIAccessiblePatternId, ctypes.byref(legacy))
    if hr >= 0 and legacy.value:
        try:
            hr = _method(int(legacy.value), 4, HRESULT)(int(legacy.value))
            if hr >= 0:
                return True
        finally:
            _release(int(legacy.value))
    return False


if __name__ == "__main__":  # diagnostico manual: python -m service.uia
    import sys

    alvo = int(sys.argv[1]) if len(sys.argv) > 1 else user32.GetForegroundWindow()
    dados = read_window(alvo)
    print("titulo:", dados.title)
    print("textos:")
    for linha in dados.lines:
        print("  -", linha)
    print("botoes:")
    for botao in dados.buttons:
        print(f"  - {botao.name!r} id={botao.automation_id!r} class={botao.class_name!r}")
    print("resumo:", summarize(dados.title, dados.lines, dados.buttons))
