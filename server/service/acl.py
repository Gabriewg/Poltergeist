# SPDX-License-Identifier: AGPL-3.0-or-later
"""ACL do named pipe do servico.

A DACL e' montada a partir do SID do usuario interativo: somente SYSTEM,
Administradores e esse usuario recebem acesso. Nada de `Everyone`,
`Authenticated Users`, `Anonymous` ou `Guests`.
"""

from __future__ import annotations

import ctypes
import re
from ctypes import wintypes

SID_RE = re.compile(r"^S-1-\d+(-\d+){1,14}$")
ACE_RE = re.compile(r"\(A;([^;]*);([^;]*);([^;]*);([^;]*);([^)]*)\)", re.IGNORECASE)

# SIDs que nunca devem aparecer numa ACE de acesso.
FORBIDDEN_SIDS = {
    "WD": "Everyone",
    "AU": "Authenticated Users",
    "AN": "Anonymous",
    "BG": "Guests",
    "AC": "All App Packages",
    "S-1-1-0": "Everyone",
    "S-1-5-11": "Authenticated Users",
}

advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)

TOKEN_QUERY = 0x0008
TOKEN_USER = 1
TOKEN_ELEVATION = 20
MAXIMUM_ALLOWED = 0x02000000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
OWNER_SECURITY_INFORMATION = 0x00000001
SE_KERNEL_OBJECT = 6
GRANT_ACCESS = 1
NO_INHERITANCE = 0
TRUSTEE_IS_SID = 0
TRUSTEE_IS_USER = 1
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]

advapi32.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
advapi32.OpenProcessToken.restype = wintypes.BOOL
advapi32.GetTokenInformation.argtypes = (
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
)
advapi32.GetTokenInformation.restype = wintypes.BOOL
advapi32.ConvertSidToStringSidW.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p))
advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
wtsapi32.WTSQueryUserToken.argtypes = (wintypes.ULONG, ctypes.POINTER(wintypes.HANDLE))
wtsapi32.WTSQueryUserToken.restype = wintypes.BOOL
kernel32.WTSGetActiveConsoleSessionId.argtypes = ()
kernel32.WTSGetActiveConsoleSessionId.restype = wintypes.DWORD
kernel32.GetCurrentProcess.argtypes = ()
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
kernel32.LocalFree.restype = ctypes.c_void_p


def validate_sid(sid: str) -> str:
    """Confere o formato do SID e recusa os SIDs amplos conhecidos."""
    if not isinstance(sid, str) or not SID_RE.match(sid):
        raise ValueError(f"SID invalido: {sid!r}")
    sid = sid.upper()
    if sid in FORBIDDEN_SIDS:
        raise ValueError(f"SID amplo demais para o pipe: {sid}")
    return sid


def build_system_sddl() -> str:
    """SDDL do pipe do agente: somente SYSTEM e Administradores."""
    return "O:SYG:SYD:P(A;;GA;;;SY)(A;;GA;;;BA)"


def build_sddl(user_sid: str, *, owner: str = "SY") -> str:
    """SDDL do pipe: dono SYSTEM, DACL protegida, GA para SYSTEM/BA/usuario."""
    sid = validate_sid(user_sid)
    if owner != "SY":
        owner = validate_sid(owner)
    return (
        f"O:{owner}G:{owner}D:P"
        "(A;;GA;;;SY)"
        "(A;;GA;;;BA)"
        f"(A;;GA;;;{sid})"
    )


def validate_sddl(sddl: str, *, require_user: bool = True) -> str:
    """Recusa uma SDDL que conceda acesso a grupos amplos."""
    if not isinstance(sddl, str) or not sddl:
        raise ValueError("SDDL vazia")
    upper = sddl.upper()
    if not (upper.startswith("O:SYG:SYD:") or upper.startswith("O:S-1-")):
        raise ValueError("SDDL precisa ter dono SYSTEM e DACL propria")
    aces = ACE_RE.findall(upper)
    if not aces:
        raise ValueError("SDDL sem ACEs")
    trustees = {ace[4] for ace in aces}
    for sid, nome in FORBIDDEN_SIDS.items():
        if sid in trustees:
            raise ValueError(f"SDDL concede acesso a {nome}")
    if "SY" not in trustees:
        raise ValueError("SDDL sem acesso para SYSTEM")
    if "BA" not in trustees:
        raise ValueError("SDDL sem acesso para Administradores")
    if require_user and not any(t.startswith("S-1-") for t in trustees):
        raise ValueError("SDDL sem o SID do usuario interativo")
    return sddl


def _token_user_sid(token: wintypes.HANDLE) -> str:
    size = wintypes.DWORD(0)
    advapi32.GetTokenInformation(token, TOKEN_USER, None, 0, ctypes.byref(size))
    if size.value == 0:
        raise OSError(ctypes.get_last_error(), "GetTokenInformation(TokenUser) falhou")
    buf = ctypes.create_string_buffer(size.value)
    if not advapi32.GetTokenInformation(token, TOKEN_USER, buf, size, ctypes.byref(size)):
        raise OSError(ctypes.get_last_error(), "GetTokenInformation(TokenUser) falhou")
    # TOKEN_USER comeca com SID_AND_ATTRIBUTES { PSID Sid; DWORD Attributes; }
    sid_ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
    texto = ctypes.c_wchar_p()
    if not advapi32.ConvertSidToStringSidW(sid_ptr, ctypes.byref(texto)):
        raise OSError(ctypes.get_last_error(), "ConvertSidToStringSidW falhou")
    try:
        return validate_sid(texto.value)
    finally:
        kernel32.LocalFree(texto)


def process_sid(pid: int) -> str:
    """SID do usuario dono do processo (precisa de PROCESS_QUERY_LIMITED_INFORMATION)."""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        raise OSError(ctypes.get_last_error(), f"OpenProcess({pid}) falhou")
    try:
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(handle, TOKEN_QUERY, ctypes.byref(token)):
            raise OSError(ctypes.get_last_error(), "OpenProcessToken falhou")
        try:
            return _token_user_sid(token)
        finally:
            kernel32.CloseHandle(token)
    finally:
        kernel32.CloseHandle(handle)


def current_sid() -> str:
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)
    ):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken(current) falhou")
    try:
        return _token_user_sid(token)
    finally:
        kernel32.CloseHandle(token)


def self_elevated() -> bool:
    """Token atual esta' elevado? (nao confunde com ser membro do grupo.)"""
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)
    ):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken(current) falhou")
    try:
        elevacao = wintypes.DWORD(0)
        tamanho = wintypes.DWORD(ctypes.sizeof(elevacao))
        if not advapi32.GetTokenInformation(
            token,
            TOKEN_ELEVATION,
            ctypes.byref(elevacao),
            tamanho,
            ctypes.byref(tamanho),
        ):
            raise OSError(ctypes.get_last_error(), "GetTokenInformation(TokenElevation) falhou")
        return bool(elevacao.value)
    finally:
        kernel32.CloseHandle(token)


def path_owner_sid(path: str) -> str:
    dono = ctypes.c_void_p()
    sd = ctypes.c_void_p()
    rc = advapi32.GetNamedSecurityInfoW(
        str(path),
        SE_FILE_OBJECT,
        OWNER_SECURITY_INFORMATION,
        ctypes.byref(dono),
        None,
        None,
        None,
        ctypes.byref(sd),
    )
    if rc != 0:
        raise OSError(rc, f"GetNamedSecurityInfoW({path}) falhou")
    try:
        texto = ctypes.c_wchar_p()
        if not advapi32.ConvertSidToStringSidW(dono, ctypes.byref(texto)):
            raise OSError(ctypes.get_last_error(), "ConvertSidToStringSidW falhou")
        try:
            return validate_sid(texto.value)
        finally:
            kernel32.LocalFree(texto)
    finally:
        if sd:
            kernel32.LocalFree(sd)


def active_console_session() -> int | None:
    session = kernel32.WTSGetActiveConsoleSessionId()
    if session == 0xFFFFFFFF:
        return None
    return int(session)


def interactive_sid(session: int | None = None) -> str:
    """SID do usuario logado na sessao ativa do console."""
    if session is None:
        session = active_console_session()
    if session is None:
        raise OSError(0, "nenhuma sessao ativa no console")
    token = wintypes.HANDLE()
    if not wtsapi32.WTSQueryUserToken(session, ctypes.byref(token)):
        raise OSError(ctypes.get_last_error(), f"WTSQueryUserToken({session}) falhou")
    try:
        return _token_user_sid(token)
    finally:
        kernel32.CloseHandle(token)


# ------------------------------------------------------ SDDL -> Windows

SDDL_REVISION_1 = 1
SE_FILE_OBJECT = 1
DACL_SECURITY_INFORMATION = 0x00000004
PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000


class SECURITY_DESCRIPTOR(ctypes.Structure):
    """Layout absoluto (documentacao); o SD retornado pelo Windows e' relativo."""
    _fields_ = [
        ("Revision", ctypes.c_ubyte),
        ("Sbz1", ctypes.c_ubyte),
        ("Control", wintypes.WORD),
        ("Owner", ctypes.c_void_p),
        ("Group", ctypes.c_void_p),
        ("Sacl", ctypes.c_void_p),
        ("Dacl", ctypes.c_void_p),
    ]


class TRUSTEE_W(ctypes.Structure):
    _fields_ = [
        ("pMultipleTrustee", ctypes.c_void_p),
        ("MultipleTrusteeOperation", wintypes.DWORD),
        ("TrusteeForm", wintypes.DWORD),
        ("TrusteeType", wintypes.DWORD),
        ("ptstrName", ctypes.c_void_p),
    ]


class EXPLICIT_ACCESS_W(ctypes.Structure):
    _fields_ = [
        ("grfAccessPermissions", wintypes.DWORD),
        ("grfAccessMode", wintypes.DWORD),
        ("grfInheritance", wintypes.DWORD),
        ("Trustee", TRUSTEE_W),
    ]


advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(wintypes.ULONG),
)
advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
advapi32.SetNamedSecurityInfoW.argtypes = (
    wintypes.LPWSTR,
    ctypes.c_int,
    wintypes.DWORD,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
)
advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD
advapi32.GetSecurityDescriptorDacl.argtypes = (
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.BOOL),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(wintypes.BOOL),
)
advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
advapi32.GetNamedSecurityInfoW.argtypes = (
    wintypes.LPWSTR,
    ctypes.c_int,
    wintypes.DWORD,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
)
advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
advapi32.ConvertStringSidToSidW.argtypes = (
    wintypes.LPCWSTR,
    ctypes.POINTER(ctypes.c_void_p),
)
advapi32.ConvertStringSidToSidW.restype = wintypes.BOOL
advapi32.GetSecurityInfo.argtypes = (
    wintypes.HANDLE,
    ctypes.c_int,
    wintypes.DWORD,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
)
advapi32.GetSecurityInfo.restype = wintypes.DWORD
advapi32.SetEntriesInAclW.argtypes = (
    wintypes.ULONG,
    ctypes.POINTER(EXPLICIT_ACCESS_W),
    ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_void_p),
)
advapi32.SetEntriesInAclW.restype = wintypes.DWORD
advapi32.SetSecurityInfo.argtypes = (
    wintypes.HANDLE,
    ctypes.c_int,
    wintypes.DWORD,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
)
advapi32.SetSecurityInfo.restype = wintypes.DWORD


def make_security_attributes(sddl: str, *, require_user: bool = True):
    """Devolve (SECURITY_ATTRIBUTES, ponteiro do SD) para CreateNamedPipeW.

    Quem chama precisa manter o ponteiro do SD vivo enquanto o objeto existir e
    liberar com `free_security_descriptor`.
    """
    validate_sddl(sddl, require_user=require_user)
    return _security_attributes(sddl)


def _security_attributes(sddl: str):
    sd = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, SDDL_REVISION_1, ctypes.byref(sd), None
    ):
        raise OSError(ctypes.get_last_error(), "SDDL invalida para o Windows")
    sa = SECURITY_ATTRIBUTES()
    sa.nLength = ctypes.sizeof(sa)
    sa.lpSecurityDescriptor = sd
    sa.bInheritHandle = False
    return sa, sd


def free_security_descriptor(sd: ctypes.c_void_p) -> None:
    if sd:
        kernel32.LocalFree(sd)


def apply_sddl_to_path(path: str, sddl: str, *, require_user: bool = False) -> None:
    """Aplica DACL protegida a um arquivo/pasta (uso no instalador)."""
    validate_sddl(sddl, require_user=require_user)
    sd = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, SDDL_REVISION_1, ctypes.byref(sd), None
    ):
        raise OSError(ctypes.get_last_error(), "SDDL invalida para o Windows")
    try:
        presente = wintypes.BOOL()
        dacl = ctypes.c_void_p()
        padrao = wintypes.BOOL()
        if not advapi32.GetSecurityDescriptorDacl(
            sd, ctypes.byref(presente), ctypes.byref(dacl), ctypes.byref(padrao)
        ):
            raise OSError(ctypes.get_last_error(), "GetSecurityDescriptorDacl falhou")
        if not presente.value:
            raise OSError(0, "SD sem DACL")
        flags = DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION
        rc = advapi32.SetNamedSecurityInfoW(
            str(path), SE_FILE_OBJECT, flags, None, None, dacl, None
        )
        if rc != 0:
            raise OSError(rc, f"SetNamedSecurityInfoW({path}) falhou")
    finally:
        free_security_descriptor(sd)


def pipe_owner_sid(handle: int) -> str:
    """SID dono do named pipe (o broker cria com `O:SY...`).

    Não abre o processo nem o token: o cliente sem elevação consegue conferir
    que o dono do pipe é `SYSTEM` mesmo quando não pode ler o token do serviço.
    """
    dono = ctypes.c_void_p()
    sd = ctypes.c_void_p()
    rc = advapi32.GetSecurityInfo(
        wintypes.HANDLE(handle),
        SE_KERNEL_OBJECT,
        OWNER_SECURITY_INFORMATION,
        ctypes.byref(dono),
        None,
        None,
        None,
        ctypes.byref(sd),
    )
    if rc != 0:
        raise OSError(rc, "GetSecurityInfo(pipe) falhou")
    try:
        texto = ctypes.c_wchar_p()
        if not advapi32.ConvertSidToStringSidW(dono, ctypes.byref(texto)):
            raise OSError(ctypes.get_last_error(), "ConvertSidToStringSidW falhou")
        try:
            return validate_sid(texto.value)
        finally:
            kernel32.LocalFree(texto)
    finally:
        if sd:
            kernel32.LocalFree(sd)


def allow_process_query(sid: str) -> None:
    """Permite ao SID consultar este processo sem elevação.

    O serviço roda como `SYSTEM` e o SCM aplica uma DACL restritiva no processo.
    O app sem privilégio precisa de `PROCESS_QUERY_LIMITED_INFORMATION` para ler
    o caminho e o hash do binário do broker (`identity.describe_process`) antes
    de confiar no pipe. O ACE é **adicionado** à DACL existente; nada do que o
    SCM concedeu é removido. Só concede consulta: terminar/escrever o processo
    continua restrito a `SYSTEM`/Administradores.
    """
    sid = validate_sid(sid)
    processo = kernel32.GetCurrentProcess()
    dono = ctypes.c_void_p()
    grupo = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    sacl = ctypes.c_void_p()
    sd = ctypes.c_void_p()
    rc = advapi32.GetSecurityInfo(
        processo,
        SE_KERNEL_OBJECT,
        DACL_SECURITY_INFORMATION,
        ctypes.byref(dono),
        ctypes.byref(grupo),
        ctypes.byref(dacl),
        ctypes.byref(sacl),
        ctypes.byref(sd),
    )
    if rc != 0:
        raise OSError(rc, "GetSecurityInfo(processo) falhou")
    sid_ptr = ctypes.c_void_p()
    nova = ctypes.c_void_p()
    try:
        if not dacl:
            # DACL nula = acesso total para todos; não há o que restringir.
            return
        if not advapi32.ConvertStringSidToSidW(sid, ctypes.byref(sid_ptr)):
            raise OSError(
                ctypes.get_last_error(), f"ConvertStringSidToSidW({sid}) falhou"
            )
        acesso = EXPLICIT_ACCESS_W()
        acesso.grfAccessPermissions = PROCESS_QUERY_LIMITED_INFORMATION
        acesso.grfAccessMode = GRANT_ACCESS
        acesso.grfInheritance = NO_INHERITANCE
        acesso.Trustee.pMultipleTrustee = None
        acesso.Trustee.MultipleTrusteeOperation = 0
        acesso.Trustee.TrusteeForm = TRUSTEE_IS_SID
        acesso.Trustee.TrusteeType = TRUSTEE_IS_USER
        acesso.Trustee.ptstrName = sid_ptr
        rc = advapi32.SetEntriesInAclW(
            1, ctypes.byref(acesso), dacl, ctypes.byref(nova)
        )
        if rc != 0:
            raise OSError(rc, "SetEntriesInAclW(processo) falhou")
        rc = advapi32.SetSecurityInfo(
            processo,
            SE_KERNEL_OBJECT,
            DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION,
            None,
            None,
            nova,
            None,
        )
        if rc != 0:
            raise OSError(rc, "SetSecurityInfo(processo) falhou")
    finally:
        if nova:
            kernel32.LocalFree(nova)
        if sid_ptr:
            kernel32.LocalFree(sid_ptr)
        if sd:
            kernel32.LocalFree(sd)

