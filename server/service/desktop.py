# SPDX-License-Identifier: AGPL-3.0-or-later
"""Desktop seguro: gate do `consent.exe`, captura GDI e entrada.

Este modulo roda **somente no agente** (sessao ativa, token SYSTEM). O broker e
o servidor de rede nunca o importam. A captura e' GDI puro para nao puxar
codecs de imagem para o processo privilegiado: o agente manda BGRA cru e o
servidor (sem privilegio) codifica em JPEG.

Regra de ouro: se o desktop de entrada nao for o `Default`, so' seguimos quando
o primeiro plano e' o `consent.exe` do UAC. `LogonUI.exe` (bloqueio/login) ou
qualquer outra coisa desliga a captura e a entrada na hora.
"""

from __future__ import annotations

import ctypes
import hashlib
import time
from ctypes import wintypes
from pathlib import Path

import wininput

from . import protocol, uia

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

# ---------------------------------------------------------------- constantes

DESKTOP_READOBJECTS = 0x0001
DESKTOP_WRITEOBJECTS = 0x0080
DESKTOP_SWITCHDESKTOP = 0x0100
DESKTOP_ALL_ACCESS = 0x000F01FF
GENERIC_READ = 0x80000000
UOI_NAME = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION = 20
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_HANDLE = 6
ERROR_BUSY = 170

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SM_CXSCREEN = 0
SM_CYSCREEN = 1
SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
BI_RGB = 0

CONSENT = "consent.exe"
LOGONUI = "logonui.exe"

# Aprovacao semantica: quanto tempo o pedido fica decidivel no app e quantas
# tentativas (cliques em Sim/Nao) valem por prompt. O proprio UAC expira em
# ~2 min; 60 s deixa margem para o app abrir e o usuario decidir.
UAC_DECISION_TTL = 60.0
UAC_DECISIONS_PER_PROMPT = 3
UAC_DECISION_MIN_INTERVAL = 1.0


class DesktopError(RuntimeError):
    """Falha de acesso/captura/entrada no desktop."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------- estruturas

class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


user32.OpenInputDesktop.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
user32.OpenInputDesktop.restype = wintypes.HANDLE
user32.OpenDesktopW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
user32.OpenDesktopW.restype = wintypes.HANDLE
user32.CloseDesktop.argtypes = (wintypes.HANDLE,)
user32.CloseDesktop.restype = wintypes.BOOL
user32.SetThreadDesktop.argtypes = (wintypes.HANDLE,)
user32.SetThreadDesktop.restype = wintypes.BOOL
user32.GetUserObjectInformationW.argtypes = (
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
)
user32.GetUserObjectInformationW.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = ()
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
user32.GetSystemMetrics.restype = ctypes.c_int
user32.GetDC.argtypes = (wintypes.HWND,)
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
user32.ReleaseDC.restype = ctypes.c_int

gdi32.CreateCompatibleDC.argtypes = (wintypes.HDC,)
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int)
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = (wintypes.HDC, wintypes.HGDIOBJ)
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = (wintypes.HDC,)
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.BitBlt.argtypes = (
    wintypes.HDC,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HDC,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.DWORD,
)
gdi32.BitBlt.restype = wintypes.BOOL
gdi32.StretchBlt.argtypes = (
    wintypes.HDC,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HDC,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.DWORD,
)
gdi32.StretchBlt.restype = wintypes.BOOL
gdi32.SetStretchBltMode.argtypes = (wintypes.HDC, ctypes.c_int)
gdi32.SetStretchBltMode.restype = ctypes.c_int
gdi32.GetDIBits.argtypes = (
    wintypes.HDC,
    wintypes.HBITMAP,
    wintypes.UINT,
    wintypes.UINT,
    ctypes.c_void_p,
    ctypes.POINTER(BITMAPINFO),
    wintypes.UINT,
)
gdi32.GetDIBits.restype = ctypes.c_int

kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
)
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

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


# ---------------------------------------------------------------- pure helpers

def classify(desktop_name: str, foreground_image: str, elevated: bool) -> dict[str, bool]:
    """Classifica o estado do desktop sem tocar no Windows (testavel)."""
    name = (desktop_name or "").strip()
    secure = name.casefold() != "default"
    imagem = Path(foreground_image or "").name.casefold()
    uac = bool(secure and imagem == CONSENT)
    return {
        "secure": secure,
        "uac": uac,
        "elevated": bool(elevated and not secure),
    }


def _desktop_name(handle: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    needed = wintypes.DWORD()
    if not user32.GetUserObjectInformationW(
        handle, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed)
    ):
        raise OSError(ctypes.get_last_error(), "GetUserObjectInformationW falhou")
    return buf.value or "Default"


def _process_image(pid: int) -> str:
    if pid <= 0:
        return ""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(32768)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value[: size.value]
    finally:
        kernel32.CloseHandle(handle)


def process_elevated(pid: int) -> bool:
    """Token do processo esta' elevado? Processo inacessivel conta como elevado."""
    if pid <= 0:
        return False
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED
    try:
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(handle, TOKEN_QUERY, ctypes.byref(token)):
            return ctypes.get_last_error() == ERROR_ACCESS_DENIED
        try:
            elevacao = wintypes.DWORD(0)
            size = wintypes.DWORD(ctypes.sizeof(elevacao))
            if not advapi32.GetTokenInformation(
                token,
                TOKEN_ELEVATION,
                ctypes.byref(elevacao),
                size,
                ctypes.byref(size),
            ):
                return False
            return bool(elevacao.value)
        finally:
            kernel32.CloseHandle(token)
    finally:
        kernel32.CloseHandle(handle)


def foreground_process() -> tuple[int, str]:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return 0, ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value), _process_image(int(pid.value))


# ---------------------------------------------------------------- desktop

class AgentDesktop:
    """Abre o desktop de entrada, informa o estado e captura/injeta nele."""

    def __init__(self) -> None:
        self._handle = None
        self._name = ""
        # Aprovacao semantica: primeiro aviso de cada prompt e tentativas.
        self._uac_seen: dict[str, float] = {}
        self._uac_decisions: dict[str, int] = {}
        self._uac_last_decision = 0.0
        # Cache curto do token do prompt atual para o tag por quadro
        # (pid, hwnd, token, instante). TTL curto: se o prompt mudar, no pior
        # caso o quadro sai com tag velho (sub-autoriza), nunca o contrario.
        self._uac_tag_cache: tuple[int, int, str, float] | None = None

    # ---------------------------------------------------------- ciclo

    def _attach(self) -> str:
        """Abre (ou reusa) o desktop de entrada e prende a thread nele."""
        handle = user32.OpenInputDesktop(0, False, DESKTOP_ALL_ACCESS)
        if not handle:
            erro = ctypes.get_last_error()
            if erro == ERROR_ACCESS_DENIED:
                raise DesktopError("desktop_denied", "sem acesso ao desktop de entrada")
            raise DesktopError("desktop_unavailable", f"OpenInputDesktop falhou ({erro})")
        try:
            nome = _desktop_name(handle)
        except OSError as exc:
            user32.CloseDesktop(handle)
            raise DesktopError(
                "desktop_unavailable", f"nome do desktop falhou: {exc}"
            ) from exc
        if self._handle is not None and nome.casefold() == self._name.casefold():
            user32.CloseDesktop(handle)
            return self._name
        if not user32.SetThreadDesktop(handle):
            erro = ctypes.get_last_error()
            user32.CloseDesktop(handle)
            if erro == ERROR_BUSY:
                # Outro thread/objeto prendeu esta thread. Trocar de desktop
                # exige uma thread limpa; o agente usa uma thread dedicada.
                raise DesktopError("desktop_busy", "thread ocupada; nao troquei de desktop")
            raise DesktopError("desktop_set_failed", f"SetThreadDesktop falhou ({erro})")
        antigo, self._handle = self._handle, handle
        self._name = nome
        if antigo:
            user32.CloseDesktop(antigo)
        return nome

    def close(self) -> None:
        if self._handle:
            user32.CloseDesktop(self._handle)
            self._handle = None
            self._name = ""

    def state(self) -> dict[str, object]:
        nome = self._attach()
        pid, imagem = foreground_process()
        elevado = process_elevated(pid) if pid else False
        dados = classify(nome, imagem, elevado)
        if dados["secure"] and not dados["uac"]:
            # Gate: nao guarda handle de bloqueio/login.
            self.close()
        return {
            "name": nome,
            "secure": dados["secure"],
            "uac": dados["uac"],
            "elevated": dados["elevated"],
            "pid": pid,
            "image": Path(imagem).name if imagem else "",
        }

    # ---------------------------------------------------------- captura

    def capture_tag(self) -> int:
        """Tag do pedido de UAC atual, calculado ANTES de capturar o quadro.

        O app so' libera "Aprovar" quando recebe um quadro com o mesmo tag do
        pedido atual. Calcular antes da captura garante que uma troca de
        prompt no meio do caminho so' sub-autoriza (tag velho na imagem nova),
        nunca autoriza um pedido novo com a imagem do antigo.
        """
        dados = self.state()
        if not dados.get("uac"):
            return 0
        pid = int(dados.get("pid") or 0)
        hwnd = self._uac_hwnd()
        if not hwnd:
            return 0
        agora = time.monotonic()
        cache = self._uac_tag_cache
        if (
            cache is not None
            and cache[0] == pid
            and cache[1] == hwnd
            and agora - cache[3] < 0.25
        ):
            token = cache[2]
        else:
            try:
                janela = uia.read_window(hwnd)
                resumo = uia.summarize(janela.title, janela.lines, janela.buttons)
                token = uia.token_for(pid, hwnd, janela.title, resumo)
            except uia.UiaError:
                token = hashlib.sha256(f"{pid}|{hwnd}|fallback".encode()).hexdigest()[:16]
            self._uac_tag_cache = (pid, hwnd, token, agora)
        return protocol.uac_frame_tag(token)

    def capture(self, max_width: int = 1280) -> tuple[bytes, int, int]:
        dados = self.state()
        if not dados["uac"]:
            raise DesktopError("not_uac", "o primeiro plano nao e' o UAC")
        x = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        y = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        largura = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
        altura = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
        if largura <= 0 or altura <= 0:
            x = y = 0
            largura = user32.GetSystemMetrics(SM_CXSCREEN)
            altura = user32.GetSystemMetrics(SM_CYSCREEN)
        if largura <= 0 or altura <= 0:
            raise DesktopError("capture_failed", "tamanho de tela invalido")
        alvo_w = min(int(max_width), largura)
        alvo_w -= alvo_w % 2
        alvo_h = int(round(altura * alvo_w / largura))
        alvo_h -= alvo_h % 2
        # Teto do protocolo: w*h*4 precisa caber em um frame.
        limite_pixels = (8 * 1024 * 1024 - 64) // 4
        while alvo_w > 16 and alvo_h > 16 and alvo_w * alvo_h > limite_pixels:
            alvo_w -= 16
            alvo_h = int(round(altura * alvo_w / largura))
            alvo_h -= alvo_h % 2
        if alvo_w < 16 or alvo_h < 16:
            raise DesktopError("capture_failed", "resolucao de captura invalida")

        tela = user32.GetDC(None)
        if not tela:
            raise DesktopError("capture_failed", "GetDC falhou")
        mem = gdi32.CreateCompatibleDC(tela)
        if not mem:
            user32.ReleaseDC(None, tela)
            raise DesktopError("capture_failed", "CreateCompatibleDC falhou")
        bmp = gdi32.CreateCompatibleBitmap(tela, alvo_w, alvo_h)
        if not bmp:
            gdi32.DeleteDC(mem)
            user32.ReleaseDC(None, tela)
            raise DesktopError("capture_failed", "CreateCompatibleBitmap falhou")
        antigo = gdi32.SelectObject(mem, bmp)
        try:
            gdi32.SetStretchBltMode(mem, 4)  # HALFTONE
            if alvo_w == largura and alvo_h == altura:
                ok = gdi32.BitBlt(mem, 0, 0, alvo_w, alvo_h, tela, x, y, SRCCOPY)
            else:
                ok = gdi32.StretchBlt(
                    mem, 0, 0, alvo_w, alvo_h, tela, x, y, largura, altura, SRCCOPY
                )
            if not ok:
                raise DesktopError("capture_failed", "BitBlt/StretchBlt falhou")
            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = alvo_w
            bmi.bmiHeader.biHeight = -alvo_h  # top-down
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = BI_RGB
            buf = ctypes.create_string_buffer(alvo_w * alvo_h * 4)
            linhas = gdi32.GetDIBits(
                mem, bmp, 0, alvo_h, buf, ctypes.byref(bmi), DIB_RGB_COLORS
            )
            if linhas != alvo_h:
                raise DesktopError("capture_failed", "GetDIBits incompleto")
            return buf.raw, alvo_w, alvo_h
        finally:
            if antigo:
                gdi32.SelectObject(mem, antigo)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mem)
            user32.ReleaseDC(None, tela)

    # ---------------------------------------------------------- entrada

    # ---------------------------------------------------------- UAC semantico

    def _uac_hwnd(self) -> int:
        return int(user32.GetForegroundWindow() or 0)

    def uac_info(self) -> dict[str, object]:
        """Le o dialogo do UAC por UI Automation (programa, editor, botoes).

        Devolve um dicionario pronto para o protocolo. Se a leitura falhar, o
        app recebe `can_decide=False` e continua no espelho atual; nunca
        inventamos um programa nem escolhemos um botao sem confirmar os dois.
        """
        dados = self.state()
        if not dados.get("uac"):
            raise DesktopError("not_uac", "o primeiro plano nao e' o UAC")
        pid = int(dados.get("pid") or 0)
        hwnd = self._uac_hwnd()
        if not hwnd:
            raise DesktopError("uac_window", "janela do UAC nao encontrada")
        agora = time.monotonic()
        # Limpa prompts antigos para o dicionario nao crescer sem limite.
        for chave, visto in list(self._uac_seen.items()):
            if agora - visto > 300.0:
                self._uac_seen.pop(chave, None)
                self._uac_decisions.pop(chave, None)
        try:
            janela = uia.read_window(hwnd)
            resumo = uia.summarize(janela.title, janela.lines, janela.buttons)
        except uia.UiaError as exc:
            token = hashlib.sha256(f"{pid}|{hwnd}|fallback".encode()).hexdigest()[:16]
            self._uac_seen.setdefault(token, agora)
            return {
                "token": token,
                "pid": pid,
                "title": "",
                "program": "",
                "publisher": "",
                "path": "",
                "texts": [],
                "buttons": [],
                "can_decide": False,
                "approve": "",
                "deny": "",
                "expires_in": 0,
                "reason": exc.message[:200],
            }
        token = uia.token_for(pid, hwnd, janela.title, resumo)
        primeiro = self._uac_seen.setdefault(token, agora)
        restante = max(0.0, UAC_DECISION_TTL - (agora - primeiro))
        pode = bool(resumo["can_decide"] and restante > 0.0)
        if not pode and resumo["can_decide"]:
            resumo["can_decide"] = False
        return {
            "token": token,
            "pid": pid,
            "title": resumo["title"],
            "program": resumo["program"],
            "publisher": resumo["publisher"],
            "path": resumo["path"],
            "texts": resumo["texts"],
            "buttons": resumo["buttons"],
            "can_decide": pode,
            "approve": resumo["approve_name"],
            "deny": resumo["deny_name"],
            "expires_in": int(restante),
            "reason": "" if pode else "botoes do UAC nao reconhecidos ou pedido expirado",
        }

    def uac_decide(self, token: str, approve: bool) -> dict[str, object]:
        """Invoca o botao Sim/Nao do prompt atual, conferindo o token."""
        dados = self.state()
        if not dados.get("uac"):
            raise DesktopError("not_uac", "o UAC nao esta' em primeiro plano")
        atual = self.uac_info()
        if not atual.get("can_decide"):
            raise DesktopError("uac_unavailable", str(atual.get("reason") or "UAC sem decisao"))
        if str(atual.get("token")) != str(token):
            raise DesktopError("uac_changed", "outro pedido de UAC esta' aberto")
        agora = time.monotonic()
        if agora - self._uac_last_decision < UAC_DECISION_MIN_INTERVAL:
            raise DesktopError("rate_limited", "aguarde um instante antes de decidir de novo")
        usados = self._uac_decisions.get(token, 0)
        if usados >= UAC_DECISIONS_PER_PROMPT:
            raise DesktopError("rate_limited", "limite de decisoes deste UAC atingido")
        nome = str(atual.get("approve") if approve else atual.get("deny"))
        ident = ""
        for botao in atual.get("buttons") or []:
            if isinstance(botao, dict) and botao.get("name") == nome:
                ident = str(botao.get("id") or "")
                break
        hwnd = self._uac_hwnd()
        if not hwnd:
            raise DesktopError("uac_window", "janela do UAC nao encontrada")
        try:
            uia.invoke_button(hwnd, nome, ident)
        except uia.UiaError as exc:
            raise DesktopError("uac_invoke_failed", exc.message) from exc
        self._uac_last_decision = agora
        self._uac_decisions[token] = usados + 1
        return {
            "ok": True,
            "approve": bool(approve),
            "button": nome,
            "program": atual.get("program", ""),
            "publisher": atual.get("publisher", ""),
            "pid": atual.get("pid", 0),
        }

    def inject(self, evento: dict) -> None:
        dados = self.state()
        if not (dados["elevated"] or dados["uac"]):
            raise DesktopError("not_allowed", "desktop sem permissao de entrada")
        bbox = evento.get("bbox") or (0, 0, 0, 0)
        if len(bbox) == 4 and bbox[2] > 0 and bbox[3] > 0:
            caixa = tuple(int(v) for v in bbox)
        else:
            caixa = (
                user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
                user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
                max(1, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)),
                max(1, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)),
            )
        tipo = evento.get("t")
        if tipo in ("m", "mr", "b", "c", "s"):
            # Reusa o mesmo Mouse para o resto fracionario do movimento
            # relativo sobreviver entre eventos (o agente chama inject() a cada
            # mensagem).
            mouse = getattr(self, "_mouse", None)
            if mouse is None:
                mouse = wininput.Mouse()
                self._mouse = mouse
            mouse.set_bbox(caixa)  # type: ignore[arg-type]
            if tipo == "m":
                mouse.move_abs(float(evento["x"]), float(evento["y"]))
            elif tipo == "mr":
                mouse.move_rel(float(evento["dx"]), float(evento["dy"]))
            elif tipo == "b":
                mouse.button(str(evento["btn"]), bool(evento["down"]))
            elif tipo == "c":
                if int(evento.get("count", 1)) >= 2:
                    mouse.double_click(str(evento.get("btn", "left")))
                else:
                    mouse.click(str(evento.get("btn", "left")))
            elif tipo == "s":
                mouse.scroll(float(evento.get("dy", 0)), float(evento.get("dx", 0)))
        elif tipo == "k":
            wininput.Keyboard().tap(str(evento["key"]), list(evento.get("mods") or []))
        elif tipo == "kh":
            teclado = wininput.Keyboard()
            if evento.get("down"):
                teclado.key_down(str(evento["key"]))
            else:
                teclado.key_up(str(evento["key"]))
        elif tipo == "kt":
            wininput.Keyboard().type_text(str(evento["text"]))
        else:
            raise DesktopError("bad_input", "evento de entrada desconhecido")


def sign_on_desktop_name() -> str:
    """Nome do desktop de entrada atual, so' para diagnostico."""
    handle = user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
    if not handle:
        return ""
    try:
        return _desktop_name(handle)
    finally:
        user32.CloseDesktop(handle)
