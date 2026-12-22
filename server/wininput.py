# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Injecao de mouse e teclado no Windows via SendInput.

Nao usa nenhuma dependencia externa: apenas a API nativa do Windows (ctypes).
Isso garante baixa latencia e suporte a movimento absoluto (cursor vai direto
ao ponto tocado no celular), movimento relativo (estilo touchpad) e teclado
com acentos/unicode.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

# ---------------------------------------------------------------- constantes

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSE_MOVE = 0x0001
MOUSE_LEFT_DOWN = 0x0002
MOUSE_LEFT_UP = 0x0004
MOUSE_RIGHT_DOWN = 0x0008
MOUSE_RIGHT_UP = 0x0010
MOUSE_MIDDLE_DOWN = 0x0020
MOUSE_MIDDLE_UP = 0x0040
MOUSE_WHEEL = 0x0800
MOUSE_HWHEEL = 0x1000
MOUSE_ABSOLUTE = 0x8000
MOUSE_VIRTUAL_DESK = 0x4000

KEY_EXTENDED = 0x0001
KEY_UP = 0x0002
KEY_UNICODE = 0x0004
KEY_SCANCODE = 0x0008

MAPVK_VK_TO_VSC = 0

# Area de trabalho / elevacao (deteccao de tela protegida e janela de admin)
DESKTOP_READOBJECTS = 0x0001
UOI_NAME = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION = 20
ERROR_ACCESS_DENIED = 5

# Teclas virtuais (Virtual-Key codes)
VK = {
    "esc": 0x1B,
    "tab": 0x09,
    "enter": 0x0D,
    "backspace": 0x08,
    "delete": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "space": 0x20,
    "capslock": 0x14,
    "numlock": 0x90,
    "printscreen": 0x2C,
    "win": 0x5B,
    "apps": 0x5D,
    "ctrl": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
}

# Teclas que no Windows precisam do flag "extended"
_EXTENDED_VKS = {
    0x25, 0x26, 0x27, 0x28,  # setas
    0x2D, 0x2E, 0x24, 0x23, 0x21, 0x22,  # insert/delete/home/end/pgup/pgdn
    0x5D, 0x5C, 0x2C,       # apps, rwin, printscreen
}


def key_name(value: object) -> str | None:
    """Normaliza um nome de tecla aceito (tabela VK ou letra/digito ASCII)."""
    if not isinstance(value, str):
        return None
    key = value.strip().lower()
    if key in VK:
        return key
    if len(key) == 1 and (("a" <= key <= "z") or ("0" <= key <= "9")):
        return key
    return None


# ---------------------------------------------------------------- estruturas

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
user32.MapVirtualKeyW.restype = wintypes.UINT

# Desktop de entrada (o que recebe mouse/teclado agora). Em UAC, bloqueio ou
# login o Windows troca para uma area segura ("Winlogon"), inacessivel ao
# processo comum; OpenInputDesktop falha ou devolve outro nome.
user32.OpenInputDesktop.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
user32.OpenInputDesktop.restype = wintypes.HANDLE
user32.CloseDesktop.argtypes = (wintypes.HANDLE,)
user32.CloseDesktop.restype = wintypes.BOOL
user32.GetUserObjectInformationW.argtypes = (
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
)
user32.GetUserObjectInformationW.restype = wintypes.BOOL

# Janela em primeiro plano e dono do processo (para achar programas elevados).
user32.GetForegroundWindow.argtypes = ()
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
# Area cliente da janela (mira do gamepad, Fase 2): so' leitura de geometria,
# funciona tambem para janelas elevadas (UIPI so' bloqueia entrada).
user32.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
user32.GetClientRect.restype = wintypes.BOOL
user32.ClientToScreen.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))
user32.ClientToScreen.restype = wintypes.BOOL
user32.IsIconic.argtypes = (wintypes.HWND,)
user32.IsIconic.restype = wintypes.BOOL

kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.CloseHandle.restype = wintypes.BOOL
advapi32.OpenProcessToken.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.HANDLE),
)
advapi32.OpenProcessToken.restype = wintypes.BOOL
advapi32.GetTokenInformation.argtypes = (
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
)
advapi32.GetTokenInformation.restype = wintypes.BOOL


def _send(inputs: list[INPUT]) -> None:
    if not inputs:
        return
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        raise OSError(ctypes.get_last_error(), "SendInput falhou")


def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    item = INPUT()
    item.type = INPUT_MOUSE
    item.mi = MOUSEINPUT(dx, dy, wintypes.DWORD(data & 0xFFFFFFFF), flags, 0, 0)
    return item


def _key(vk: int, up: bool, scan_only: bool = False) -> INPUT:
    item = INPUT()
    item.type = INPUT_KEYBOARD
    flags = 0
    if up:
        flags |= KEY_UP
    if vk in _EXTENDED_VKS:
        flags |= KEY_EXTENDED
    scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
    if scan_only:
        flags |= KEY_SCANCODE
        item.ki = KEYBDINPUT(0, scan, flags, 0, 0)
    else:
        # wVk + wScan juntos: funciona em apps normais e tambem na tecla Win
        # (o Windows ignora Win quando enviamos apenas o scancode).
        item.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return item


def _unicode_char(ch: str, up: bool) -> INPUT:
    item = INPUT()
    item.type = INPUT_KEYBOARD
    flags = KEY_UNICODE | (KEY_UP if up else 0)
    item.ki = KEYBDINPUT(0, ord(ch), flags, 0, 0)
    return item


# ---------------------------------------------------------------- utilitarios

def init_dpi() -> None:
    """Deixa o processo DPI-aware para que coordenadas reais == pixels capturados."""
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == -4
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def virtual_bounds() -> tuple[int, int, int, int]:
    """Retorna (x, y, largura, altura) da area total de todos os monitores."""
    gsm = user32.GetSystemMetrics
    return gsm(76), gsm(77), gsm(78), gsm(79)


def cursor_pos() -> tuple[int, int]:
    point = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


# ---------------------------------------------------------------- mouse

class Mouse:
    """Estado do mouse remoto. bbox = regiao da tela exibida no celular."""

    def __init__(self) -> None:
        self.bbox = (0, 0, 1920, 1080)
        self._virtual = virtual_bounds()
        self._buttons = set()
        # Resto fracionario do movimento relativo: o touchpad manda deltas
        # pequenos (ex.: 0,4 px a cada ~8 ms); sem guardar o resto o servidor
        # arredondava tudo para zero e o cursor ficava travado em movimento
        # lento.
        self._rel_x = 0.0
        self._rel_y = 0.0

    def set_bbox(self, bbox: tuple[int, int, int, int]) -> None:
        self.bbox = bbox
        self._virtual = virtual_bounds()

    def _move_to_px(self, x: float, y: float) -> None:
        # O SendInput absoluto usa 0..65535 sobre o desktop virtual e o
        # Windows converte de volta com piso (ax * largura / 65536). O
        # arredondamento comum errava 1 px para menos em quase todo ponto;
        # no movimento relativo isso virava deriva (o cursor andava menos
        # que o dedo). O teto garante o pixel exato pedido.
        vx, vy, vw, vh = self._virtual
        vw = max(1, vw)
        vh = max(1, vh)
        rx = min(max(0.0, x - vx), vw - 1.0)
        ry = min(max(0.0, y - vy), vh - 1.0)
        ax = min(65535, int((rx * 65536 + vw - 1) // vw))
        ay = min(65535, int((ry * 65536 + vh - 1) // vh))
        _send([_mouse(MOUSE_MOVE | MOUSE_ABSOLUTE | MOUSE_VIRTUAL_DESK, ax, ay)])

    def move_abs(self, nx: float, ny: float) -> None:
        """Move para posicao normalizada (0..1) dentro da tela capturada."""
        bx, by, bw, bh = self.bbox
        x = bx + max(0.0, min(1.0, nx)) * bw
        y = by + max(0.0, min(1.0, ny)) * bh
        self._move_to_px(x, y)

    def move_rel(self, dx: float, dy: float) -> None:
        """Movimento relativo (touchpad) em pixels exatos da tela.

        Soma os deltas fracionarios e posiciona o cursor de forma absoluta
        (GetCursorPos + MOUSE_ABSOLUTE). O SendInput relativo puro ficava preso
        na "velocidade do ponteiro" do Windows (no PC de teste, 100 px viraram
        74 px com velocidade 8/20) e na aceleracao, enquanto o modo Toque e'
        absoluto e sempre foi rapido.
        """
        self._rel_x += dx
        self._rel_y += dy
        ix = int(self._rel_x)
        iy = int(self._rel_y)
        if ix == 0 and iy == 0:
            return
        self._rel_x -= ix
        self._rel_y -= iy
        vx, vy, vw, vh = self._virtual
        cx, cy = cursor_pos()
        tx = min(max(cx + ix, vx), vx + max(1, vw) - 1)
        ty = min(max(cy + iy, vy), vy + max(1, vh) - 1)
        self._move_to_px(tx, ty)

    def button(self, btn: str, down: bool) -> None:
        flags = {
            ("left", True): MOUSE_LEFT_DOWN,
            ("left", False): MOUSE_LEFT_UP,
            ("right", True): MOUSE_RIGHT_DOWN,
            ("right", False): MOUSE_RIGHT_UP,
            ("middle", True): MOUSE_MIDDLE_DOWN,
            ("middle", False): MOUSE_MIDDLE_UP,
        }.get((btn, down))
        if flags is None:
            return
        if down:
            self._buttons.add(btn)
        else:
            self._buttons.discard(btn)
        _send([_mouse(flags)])

    def release_all(self) -> None:
        """Solta qualquer botao que este objeto tenha deixado pressionado."""
        for btn in list(self._buttons):
            try:
                self.button(btn, False)
            except OSError:
                pass

    def click(self, btn: str = "left") -> None:
        self.button(btn, True)
        self.button(btn, False)

    def double_click(self, btn: str = "left") -> None:
        self.click(btn)
        # intervalo curto para o Windows reconhecer como duplo clique
        ctypes.windll.kernel32.Sleep(30)
        self.click(btn)

    def scroll(self, dy: float, dx: float = 0.0) -> None:
        events = []
        if dy:
            events.append(_mouse(MOUSE_WHEEL, data=int(round(dy))))
        if dx:
            events.append(_mouse(MOUSE_HWHEEL, data=int(round(dx))))
        _send(events)


# ---------------------------------------------------------------- teclado

class Keyboard:
    def __init__(self) -> None:
        self._held: set[str] = set()

    def _vk(self, key: str) -> int | None:
        key = key.lower()
        if key in VK:
            return VK[key]
        if len(key) == 1:
            ch = key.upper()
            if "A" <= ch <= "Z" or "0" <= ch <= "9":
                return ord(ch)
        return None

    def key_down(self, key: str) -> bool:
        """Pressiona e mantem a tecla (para analogico/acoes de segurar)."""
        name = key_name(key)
        vk = self._vk(name) if name is not None else None
        if name is None or vk is None:
            return False
        self._held.add(name)
        _send([_key(vk, False)])
        return True

    def key_up(self, key: str) -> bool:
        """Solta uma tecla pressionada por `key_down` (ou por engano)."""
        name = key_name(key)
        vk = self._vk(name) if name is not None else None
        if name is None or vk is None:
            return False
        self._held.discard(name)
        _send([_key(vk, True)])
        return True

    def release_all(self) -> None:
        """Solta todas as teclas que este objeto mantem pressionadas."""
        for name in list(self._held):
            try:
                self.key_up(name)
            except OSError:
                pass

    def tap(self, key: str, mods: list[str] | None = None) -> None:
        vk = self._vk(key)
        if vk is None:
            return
        mods = [m for m in (mods or []) if self._vk(m) is not None]
        events: list[INPUT] = []
        for mod in mods:
            events.append(_key(self._vk(mod), False))
        events.append(_key(vk, False))
        events.append(_key(vk, True))
        for mod in reversed(mods):
            events.append(_key(self._vk(mod), True))
        _send(events)

    def type_text(self, text: str) -> None:
        events: list[INPUT] = []
        for ch in text:
            if ch == "\n" or ch == "\r":
                events.append(_key(VK["enter"], False))
                events.append(_key(VK["enter"], True))
                continue
            if ch == "\t":
                events.append(_key(VK["tab"], False))
                events.append(_key(VK["tab"], True))
                continue
            # surrogate pairs (emoji) precisam de duas unidades UTF-16
            encoded = ch.encode("utf-16-le")
            for i in range(0, len(encoded), 2):
                unit = int.from_bytes(encoded[i:i + 2], "little")
                events.append(_unicode_unit(unit, False))
                events.append(_unicode_unit(unit, True))
        _send(events)


def _unicode_unit(unit: int, up: bool) -> INPUT:
    item = INPUT()
    item.type = INPUT_KEYBOARD
    item.ki = KEYBDINPUT(0, unit, KEY_UNICODE | (KEY_UP if up else 0), 0, 0)
    return item


# ---------------------------------------------------------------- tela protegida

def input_desktop_state() -> bool | None:
    """Diz se a entrada esta em uma area segura do Windows.

    Retorna True quando a area de trabalho de entrada nao e' a "Default"
    (UAC, tela de bloqueio, login ou Ctrl+Alt+Del), False quando e' a Default e
    None quando nao foi possivel verificar. Falha de acesso tambem conta como
    protegida: e' justamente o que acontece na area segura.
    """
    hdesk = user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
    if not hdesk:
        if ctypes.get_last_error() == ERROR_ACCESS_DENIED:
            return True
        return None
    try:
        buf = ctypes.create_unicode_buffer(256)
        needed = wintypes.DWORD()
        ok = user32.GetUserObjectInformationW(
            hdesk, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed)
        )
        if not ok:
            return None
        return buf.value.lower() != "default"
    finally:
        user32.CloseDesktop(hdesk)


def process_elevated(pid: int) -> bool | None:
    """Token do processo esta elevado? None = nao deu para consultar.

    Acesso negado ao processo/token e' tratado como "provavel administrador":
    e' o caso tipico de um processo protegido por UIPI.
    """
    if pid <= 0:
        return None
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return True if ctypes.get_last_error() == ERROR_ACCESS_DENIED else None
    try:
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(handle, TOKEN_QUERY, ctypes.byref(token)):
            return True if ctypes.get_last_error() == ERROR_ACCESS_DENIED else None
        try:
            elevation = wintypes.DWORD()
            size = wintypes.DWORD()
            ok = advapi32.GetTokenInformation(
                token,
                TOKEN_ELEVATION,
                ctypes.byref(elevation),
                ctypes.sizeof(elevation),
                ctypes.byref(size),
            )
            if not ok:
                return None
            return bool(elevation.value)
        finally:
            kernel32.CloseHandle(token)
    finally:
        kernel32.CloseHandle(handle)


def self_elevated() -> bool:
    """O proprio servidor esta rodando como administrador?"""
    return process_elevated(os.getpid()) is True


def foreground_is_elevated() -> bool:
    """A janela em primeiro plano pertence a um processo elevado?

    Quando o servidor ja esta elevado nao ha bloqueio de UIPI, entao a
    verificacao e' dispensada.
    """
    if self_elevated():
        return False
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value or pid.value == os.getpid():
        return False
    return process_elevated(pid.value) is True


# ---------------------------------------------------------------- mira (Fase 2)

def foreground_client_rect() -> tuple[int, int, int, int] | None:
    """Area cliente da janela em primeiro plano em pixels de tela.

    Devolve (esquerda, topo, largura, altura) sem borda/titulo; `None` quando
    nao ha janela normal (minimizada, sem area etc.). O personagem fica no
    centro da area do jogo, entao e' dela que a mira do gamepad parte.
    """
    hwnd = user32.GetForegroundWindow()
    if not hwnd or user32.IsIconic(hwnd):
        return None
    rect = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return None
    largura = int(rect.right - rect.left)
    altura = int(rect.bottom - rect.top)
    if largura <= 0 or altura <= 0:
        return None
    ponto = wintypes.POINT(0, 0)
    if not user32.ClientToScreen(hwnd, ctypes.byref(ponto)):
        return None
    return int(ponto.x), int(ponto.y), largura, altura


def fg_rect_norm(
    bbox: tuple[int, int, int, int],
    rect: tuple[int, int, int, int] | None,
) -> tuple[float, float, float, float]:
    """Janela em primeiro plano normalizada para a captura (0..1).

    (x, y, largura, altura) relativo ao retangulo capturado. Sem janela
    confiavel devolve a captura inteira (centro = centro da tela), que e' o
    caso do jogo em tela cheia. Pop-ups minusculos (dicas, notificacoes)
    tambem caem no fallback para nao deslocar a mira.
    """
    bx, by, bw, bh = (int(v) for v in bbox)
    if rect is None or bw <= 0 or bh <= 0:
        return (0.0, 0.0, 1.0, 1.0)
    x, y, w, h = (int(v) for v in rect)
    esquerda = max(float(bx), float(x))
    topo = max(float(by), float(y))
    direita = min(float(bx + bw), float(x + w))
    baixo = min(float(by + bh), float(y + h))
    if direita - esquerda < bw * 0.10 or baixo - topo < bh * 0.10:
        return (0.0, 0.0, 1.0, 1.0)
    return (
        (esquerda - bx) / bw,
        (topo - by) / bh,
        (direita - esquerda) / bw,
        (baixo - topo) / bh,
    )
