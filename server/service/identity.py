# SPDX-License-Identifier: AGPL-3.0-or-later
"""Identidade do cliente/servidor do pipe.

O broker (SYSTEM) so aceita um cliente que:

- pertenca a sessao interativa;
- tenha o SID esperado;
- seja o executavel instalado em `%ProgramFiles%\\Poltergeist`, com hash igual
  ao manifesto.

As funcoes puras (`normalize_path`, `is_under`, `validate_identity`) sao
testadas sem admin; as consultas ao Windows ficam nas funcoes `process_*`.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
from dataclasses import dataclass
from ctypes import wintypes
from pathlib import Path

from . import acl

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
MAX_PATH_LONG = 32768

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.ProcessIdToSessionId.argtypes = (wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
kernel32.ProcessIdToSessionId.restype = wintypes.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
)
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.GetNamedPipeClientProcessId.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG))
kernel32.GetNamedPipeClientProcessId.restype = wintypes.BOOL
kernel32.GetNamedPipeServerProcessId.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG))
kernel32.GetNamedPipeServerProcessId.restype = wintypes.BOOL


class IdentityError(ValueError):
    """Cliente/servidor recusado por sessao, SID, caminho ou hash."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Identity:
    pid: int
    session: int
    sid: str
    image: str
    sha256: str | None = None


def normalize_path(path: str) -> str:
    """Caminho absoluto, sem `..`, com barras normalizadas e caixa dobrada."""
    if not isinstance(path, str) or not path.strip():
        raise IdentityError("bad_path", "caminho vazio")
    expanded = os.path.expandvars(os.path.expanduser(path.strip()))
    if not os.path.isabs(expanded):
        raise IdentityError("bad_path", "caminho precisa ser absoluto")
    return os.path.normcase(os.path.realpath(expanded))


def is_under(path: str, root: str) -> bool:
    """`path` esta dentro de `root`? Compara componentes, nao prefixo de texto."""
    p = Path(normalize_path(path))
    r = Path(normalize_path(root))
    try:
        p.relative_to(r)
    except ValueError:
        return False
    return True


def file_sha256(path: str, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fp:
        while True:
            bloco = fp.read(chunk)
            if not bloco:
                break
            digest.update(bloco)
    return digest.hexdigest()


def validate_identity(
    identity: Identity,
    *,
    expected_sid: str,
    expected_session: int | None,
    allowed_dir: str,
    allowed_name: str = "Poltergeist.exe",
    expected_sha256: str | None = None,
) -> Identity:
    """Aplica todas as regras de identidade ou levanta `IdentityError`."""
    if expected_session is not None and identity.session != expected_session:
        raise IdentityError("bad_session", "cliente de outra sessao")
    if acl.validate_sid(identity.sid) != acl.validate_sid(expected_sid):
        raise IdentityError("bad_sid", "SID do cliente nao confere")
    if not is_under(identity.image, allowed_dir):
        raise IdentityError("bad_image", "executavel fora da pasta instalada")
    if os.path.basename(identity.image).casefold() != allowed_name.casefold():
        raise IdentityError("bad_image", "nome do executavel nao confere")
    if expected_sha256:
        atual = identity.sha256 or file_sha256(identity.image)
        if atual.casefold() != expected_sha256.casefold():
            raise IdentityError("bad_hash", "hash do executavel nao confere")
    return identity


def process_session(pid: int) -> int:
    session = wintypes.DWORD()
    if not kernel32.ProcessIdToSessionId(pid, ctypes.byref(session)):
        raise OSError(ctypes.get_last_error(), f"ProcessIdToSessionId({pid}) falhou")
    return int(session.value)


def process_image(pid: int) -> str:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        raise OSError(ctypes.get_last_error(), f"OpenProcess({pid}) falhou")
    try:
        size = wintypes.DWORD(MAX_PATH_LONG)
        buf = ctypes.create_unicode_buffer(MAX_PATH_LONG)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            raise OSError(ctypes.get_last_error(), "QueryFullProcessImageNameW falhou")
        return buf.value[: size.value]
    finally:
        kernel32.CloseHandle(handle)


def pipe_client_pid(handle: int) -> int:
    pid = wintypes.ULONG()
    if not kernel32.GetNamedPipeClientProcessId(handle, ctypes.byref(pid)):
        raise OSError(ctypes.get_last_error(), "GetNamedPipeClientProcessId falhou")
    return int(pid.value)


def pipe_server_pid(handle: int) -> int:
    pid = wintypes.ULONG()
    if not kernel32.GetNamedPipeServerProcessId(handle, ctypes.byref(pid)):
        raise OSError(ctypes.get_last_error(), "GetNamedPipeServerProcessId falhou")
    return int(pid.value)


def describe_pipe_client(handle: int) -> Identity:
    pid = pipe_client_pid(handle)
    return describe_process(pid)


def describe_pipe_server(handle: int) -> Identity:
    """Identidade do servidor do pipe sem abrir o token do processo.

    O dono do named pipe é `SYSTEM` por construção (`build_sddl`), então ele
    substitui a leitura do token — que um cliente sem elevação não tem. O
    caminho/hash do binário continua sendo conferido via OpenProcess limitado.
    """
    pid = pipe_server_pid(handle)
    image = process_image(pid)
    try:
        digest: str | None = file_sha256(image)
    except OSError:
        digest = None
    return Identity(
        pid=pid,
        session=process_session(pid),
        sid=acl.pipe_owner_sid(handle),
        image=image,
        sha256=digest,
    )


def describe_process(pid: int) -> Identity:
    image = process_image(pid)
    try:
        digest: str | None = file_sha256(image)
    except OSError:
        digest = None
    return Identity(
        pid=pid,
        session=process_session(pid),
        sid=acl.process_sid(pid),
        image=image,
        sha256=digest,
    )
