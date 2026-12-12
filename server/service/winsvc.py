# SPDX-License-Identifier: AGPL-3.0-or-later
"""Host do servico do Windows (SCM) em ctypes.

A Fase 1 entrega instalar/desinstalar/iniciar/parar e o ciclo de vida do
servico. O trabalho privilegiado de captura/entrada **nao** existe aqui: quem
roda e' o `Broker`, que na Fase 1 so faz HELLO/PING e recusa o resto.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import shutil
import threading
import time
from ctypes import wintypes
from pathlib import Path

from . import acl, agentmgr, broker, config as service_config, identity

SERVICE_NAME = "Poltergeist"
SERVICE_DISPLAY = "Poltergeist (tela segura)"
SERVICE_DESCRIPTION = (
    "Broker local do Poltergeist para UAC e janelas elevadas. "
    "Nao abre portas de rede e nao le PIN nem chaves."
)

# O app e o servico precisam ser lidos/executados pelo usuario comum; escrita,
# troca de dono e DACL continuam exclusivas de SYSTEM/Administradores. O
# manifesto precisa ser legivel pelo app para conferir o hash do servico.
INSTALL_DIR_SDDL = (
    "O:SYG:SYD:P(A;OICI;GA;;;SY)(A;OICI;GA;;;BA)(A;OICI;GRGX;;;BU)"
)
INSTALL_FILE_SDDL = "O:SYG:SYD:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGX;;;BU)"
MANIFEST_SDDL = "O:SYG:SYD:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GR;;;BU)"

SC_MANAGER_CONNECT = 0x0001
SC_MANAGER_CREATE_SERVICE = 0x0002
SC_MANAGER_ALL_ACCESS = 0xF003F
SERVICE_ALL_ACCESS = 0xF01FF
SERVICE_QUERY_STATUS = 0x0004
SERVICE_START = 0x0010
SERVICE_STOP = 0x0020
SERVICE_DELETE = 0x10000
SERVICE_WIN32_OWN_PROCESS = 0x00000010
SERVICE_AUTO_START = 0x00000002
SERVICE_DEMAND_START = 0x00000003
SERVICE_ERROR_NORMAL = 0x00000001
SERVICE_CONTROL_STOP = 0x00000001
SERVICE_CONTROL_INTERROGATE = 0x00000004
SERVICE_CONTROL_SHUTDOWN = 0x00000005
SERVICE_CONTROL_PRESHUTDOWN = 0x0000000F
SERVICE_ACCEPT_STOP = 0x00000001
SERVICE_ACCEPT_SHUTDOWN = 0x00000004
SERVICE_ACCEPT_PRESHUTDOWN = 0x00000100
SERVICE_RUNNING = 0x00000004
SERVICE_START_PENDING = 0x00000002
SERVICE_STOP_PENDING = 0x00000003
SERVICE_STOPPED = 0x00000001
SERVICE_CONFIG_DESCRIPTION = 1
SERVICE_CONFIG_DELAYED_AUTO_START_INFO = 3
ERROR_SERVICE_ALREADY_RUNNING = 1056
ERROR_SERVICE_NOT_ACTIVE = 1062
ERROR_SERVICE_DOES_NOT_EXIST = 1060
ERROR_FAILED_SERVICE_CONTROLLER_CONNECT = 1063
# O worker pode encerrar antes de o SCM confirmar o STOP; a chamada volta 109
# mesmo tendo parado. Nao e' falha: esperamos o estado do SCM logo abaixo.
ERROR_BROKEN_PIPE = 109

advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.MoveFileExW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD)
kernel32.MoveFileExW.restype = wintypes.BOOL


class SERVICE_STATUS(ctypes.Structure):
    _fields_ = [
        ("dwServiceType", wintypes.DWORD),
        ("dwCurrentState", wintypes.DWORD),
        ("dwControlsAccepted", wintypes.DWORD),
        ("dwWin32ExitCode", wintypes.DWORD),
        ("dwServiceSpecificExitCode", wintypes.DWORD),
        ("dwCheckPoint", wintypes.DWORD),
        ("dwWaitHint", wintypes.DWORD),
    ]


class SERVICE_DESCRIPTIONW(ctypes.Structure):
    _fields_ = [("lpDescription", wintypes.LPWSTR)]


class SERVICE_DELAYED_AUTO_START_INFO(ctypes.Structure):
    _fields_ = [("fDelayedAutostart", wintypes.BOOL)]


HANDLER_EX = ctypes.WINFUNCTYPE(
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p
)
SERVICE_MAIN_FUNCTION = ctypes.WINFUNCTYPE(None, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR))


class SERVICE_TABLE_ENTRYW(ctypes.Structure):
    _fields_ = [
        ("lpServiceName", wintypes.LPWSTR),
        ("lpServiceProc", SERVICE_MAIN_FUNCTION),
    ]


advapi32.OpenSCManagerW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD)
advapi32.OpenSCManagerW.restype = wintypes.HANDLE
advapi32.CloseServiceHandle.argtypes = (wintypes.HANDLE,)
advapi32.CloseServiceHandle.restype = wintypes.BOOL
advapi32.CreateServiceW.argtypes = (
    wintypes.HANDLE,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
)
advapi32.CreateServiceW.restype = wintypes.HANDLE
advapi32.OpenServiceW.argtypes = (wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD)
advapi32.OpenServiceW.restype = wintypes.HANDLE
advapi32.DeleteService.argtypes = (wintypes.HANDLE,)
advapi32.DeleteService.restype = wintypes.BOOL
advapi32.StartServiceW.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.LPCWSTR),
)
advapi32.StartServiceW.restype = wintypes.BOOL
advapi32.ControlService.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.POINTER(SERVICE_STATUS),
)
advapi32.ControlService.restype = wintypes.BOOL
advapi32.QueryServiceStatus.argtypes = (wintypes.HANDLE, ctypes.POINTER(SERVICE_STATUS))
advapi32.QueryServiceStatus.restype = wintypes.BOOL
advapi32.ChangeServiceConfig2W.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.c_void_p,
)
advapi32.ChangeServiceConfig2W.restype = wintypes.BOOL
advapi32.RegisterServiceCtrlHandlerExW.argtypes = (
    wintypes.LPCWSTR,
    HANDLER_EX,
    ctypes.c_void_p,
)
advapi32.RegisterServiceCtrlHandlerExW.restype = wintypes.HANDLE
advapi32.SetServiceStatus.argtypes = (wintypes.HANDLE, ctypes.POINTER(SERVICE_STATUS))
advapi32.SetServiceStatus.restype = wintypes.BOOL
advapi32.StartServiceCtrlDispatcherW.argtypes = (ctypes.POINTER(SERVICE_TABLE_ENTRYW),)
advapi32.StartServiceCtrlDispatcherW.restype = wintypes.BOOL


def _last_error() -> int:
    return ctypes.get_last_error()


def _raise(prefixo: str) -> None:
    raise OSError(_last_error(), prefixo)


def _open_scm(acesso: int = SC_MANAGER_CONNECT):
    handle = advapi32.OpenSCManagerW(None, None, acesso)
    if not handle:
        _raise("OpenSCManagerW falhou (precisa de administrador?)")
    return handle


def _open_service(scm, acesso: int, name: str = SERVICE_NAME):
    handle = advapi32.OpenServiceW(scm, name, acesso)
    if not handle:
        _raise(f"OpenServiceW({name}) falhou")
    return handle


def _close(handle) -> None:
    if handle:
        advapi32.CloseServiceHandle(handle)


def service_status(name: str = SERVICE_NAME) -> str:
    scm = _open_scm()
    try:
        svc = _open_service(scm, SERVICE_QUERY_STATUS, name)
        try:
            status = SERVICE_STATUS()
            if not advapi32.QueryServiceStatus(svc, ctypes.byref(status)):
                _raise("QueryServiceStatus falhou")
            return {
                SERVICE_STOPPED: "stopped",
                SERVICE_RUNNING: "running",
                SERVICE_START_PENDING: "start_pending",
                SERVICE_STOP_PENDING: "stop_pending",
            }.get(status.dwCurrentState, f"state_{status.dwCurrentState}")
        finally:
            _close(svc)
    finally:
        _close(scm)


def _write_manifest(pasta: Path, arquivos: dict[str, Path]) -> None:
    """Grava/atualiza `manifest.json` com o hash dos binarios instalados."""
    manifest = pasta / "manifest.json"
    dados: dict = {"schema": 1, "sha256": {}}
    try:
        atual = json.loads(manifest.read_text(encoding="utf-8"))
        if isinstance(atual, dict):
            dados.update(atual)
    except (OSError, ValueError):
        pass
    hashes = dados.get("sha256")
    if not isinstance(hashes, dict):
        hashes = {}
    for nome, caminho in arquivos.items():
        if caminho.is_file():
            hashes[nome] = identity.file_sha256(str(caminho))
    app = pasta / "Poltergeist.exe"
    if app.is_file():
        hashes.setdefault("Poltergeist.exe", identity.file_sha256(str(app)))
    dados["schema"] = 1
    dados["sha256"] = hashes
    manifest.write_text(
        json.dumps(dados, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    acl.apply_sddl_to_path(str(manifest), MANIFEST_SDDL, require_user=False)


def install(
    exe_path: str | os.PathLike[str],
    name: str = SERVICE_NAME,
    install_dir: str | os.PathLike[str] | None = None,
) -> str:
    """Copia o executavel para `%ProgramFiles%\\Poltergeist` e registra o SCM."""
    origem = Path(exe_path).resolve()
    if not origem.is_file():
        raise FileNotFoundError(str(origem))
    destino_dir = Path(install_dir).resolve() if install_dir else Path(broker.install_dir())
    destino_dir.mkdir(parents=True, exist_ok=True)
    acl.apply_sddl_to_path(str(destino_dir), INSTALL_DIR_SDDL, require_user=False)
    destino = destino_dir / "PoltergeistService.exe"
    if origem != destino:
        shutil.copy2(origem, destino)
    app_origem = origem.parent / "Poltergeist.exe"
    app_destino = destino_dir / "Poltergeist.exe"
    if app_origem.is_file() and app_origem.resolve() != app_destino:
        shutil.copy2(app_origem, app_destino)
    acl.apply_sddl_to_path(str(destino), INSTALL_FILE_SDDL, require_user=False)
    if app_destino.is_file():
        acl.apply_sddl_to_path(
            str(app_destino), INSTALL_FILE_SDDL, require_user=False
        )
    _write_manifest(
        destino_dir,
        {"PoltergeistService.exe": destino, "Poltergeist.exe": app_destino},
    )

    service_config.ensure_secure_dir()
    cfg_path = service_config.default_config_path()
    if not cfg_path.exists():
        service_config.save(service_config.ServiceConfig(), cfg_path)
        acl.apply_sddl_to_path(
            str(cfg_path), "O:SYG:SYD:P(A;;GA;;;SY)(A;;GA;;;BA)", require_user=False
        )

    scm = _open_scm(SC_MANAGER_CREATE_SERVICE)
    try:
        binpath = f'"{destino}" --service'
        svc = advapi32.CreateServiceW(
            scm,
            name,
            SERVICE_DISPLAY,
            SERVICE_ALL_ACCESS,
            SERVICE_WIN32_OWN_PROCESS,
            SERVICE_AUTO_START,
            SERVICE_ERROR_NORMAL,
            binpath,
            None,
            None,
            None,
            None,
            None,
        )
        if not svc:
            erro = _last_error()
            if erro == 1073:  # ERROR_SERVICE_EXISTS
                raise OSError(erro, f"servico {name} ja existe; desinstale antes")
            _raise(f"CreateServiceW({name}) falhou")
        try:
            desc = SERVICE_DESCRIPTIONW(SERVICE_DESCRIPTION)
            advapi32.ChangeServiceConfig2W(
                svc, SERVICE_CONFIG_DESCRIPTION, ctypes.byref(desc)
            )
            atraso = SERVICE_DELAYED_AUTO_START_INFO(True)
            advapi32.ChangeServiceConfig2W(
                svc, SERVICE_CONFIG_DELAYED_AUTO_START_INFO, ctypes.byref(atraso)
            )
        finally:
            _close(svc)
    finally:
        _close(scm)
    return str(destino)


def uninstall(name: str = SERVICE_NAME) -> None:
    scm = _open_scm(SC_MANAGER_CONNECT)
    try:
        svc = advapi32.OpenServiceW(scm, name, SERVICE_STOP | SERVICE_QUERY_STATUS | SERVICE_DELETE)
        if not svc:
            erro = _last_error()
            if erro == ERROR_SERVICE_DOES_NOT_EXIST:
                return
            _raise(f"OpenServiceW({name}) falhou")
        try:
            status = SERVICE_STATUS()
            if advapi32.ControlService(svc, SERVICE_CONTROL_STOP, ctypes.byref(status)):
                for _ in range(50):
                    if not advapi32.QueryServiceStatus(svc, ctypes.byref(status)):
                        break
                    if status.dwCurrentState == SERVICE_STOPPED:
                        break
                    time.sleep(0.1)
            elif _last_error() not in (ERROR_SERVICE_NOT_ACTIVE, ERROR_BROKEN_PIPE):
                _raise("ControlService(STOP) falhou")
            if not advapi32.DeleteService(svc):
                _raise("DeleteService falhou")
        finally:
            _close(svc)
    finally:
        _close(scm)
    # O .exe pode estar em execucao; o Windows apaga no proximo boot.
    for nome in ("PoltergeistService.exe", "manifest.json"):
        arquivo = Path(broker.install_dir()) / nome
        if arquivo.exists():
            kernel32.MoveFileExW(str(arquivo), None, 4)


def start(name: str = SERVICE_NAME) -> None:
    scm = _open_scm()
    try:
        svc = _open_service(scm, SERVICE_START | SERVICE_QUERY_STATUS, name)
        try:
            if not advapi32.StartServiceW(svc, 0, None):
                erro = _last_error()
                if erro != ERROR_SERVICE_ALREADY_RUNNING:
                    _raise("StartServiceW falhou")
        finally:
            _close(svc)
    finally:
        _close(scm)


def stop(name: str = SERVICE_NAME) -> None:
    scm = _open_scm()
    try:
        svc = _open_service(scm, SERVICE_STOP | SERVICE_QUERY_STATUS, name)
        try:
            status = SERVICE_STATUS()
            if not advapi32.ControlService(svc, SERVICE_CONTROL_STOP, ctypes.byref(status)):
                erro = _last_error()
                if erro not in (ERROR_SERVICE_NOT_ACTIVE, ERROR_BROKEN_PIPE):
                    _raise("ControlService(STOP) falhou")
            # Confirma no SCM; o worker pode sumir antes do STATUS_STOPPED.
            for _ in range(100):
                if not advapi32.QueryServiceStatus(svc, ctypes.byref(status)):
                    break
                if status.dwCurrentState == SERVICE_STOPPED:
                    break
                time.sleep(0.1)
        finally:
            _close(svc)
    finally:
        _close(scm)


# ------------------------------------------------------------- tempo de execucao


class ServiceRuntime:
    def __init__(self, cfg: service_config.ServiceConfig, logger: logging.Logger) -> None:
        self.cfg = cfg
        self.logger = logger
        self.stop = threading.Event()
        self.status = SERVICE_STATUS()
        self.status.dwServiceType = SERVICE_WIN32_OWN_PROCESS
        self._handle = None
        self._thread: threading.Thread | None = None
        self._supervisor = agentmgr.AgentSupervisor(logger)
        self._supervisor_thread: threading.Thread | None = None

    def _set(self, estado: int, aceitos: int = 0, espera: int = 0) -> None:
        self.status.dwCurrentState = estado
        self.status.dwControlsAccepted = aceitos
        self.status.dwWaitHint = espera
        if self._handle:
            advapi32.SetServiceStatus(self._handle, ctypes.byref(self.status))

    def handler(self, controle: int, evento: int, dados: object, contexto: object) -> int:
        if controle in (SERVICE_CONTROL_STOP, SERVICE_CONTROL_SHUTDOWN, SERVICE_CONTROL_PRESHUTDOWN):
            self.logger.info("parada solicitada (controle=%s)", controle)
            self.stop.set()
            return 0
        if controle == SERVICE_CONTROL_INTERROGATE:
            return 0
        return 0

    def main(self, argc: int, argv: object) -> None:
        self._handle = advapi32.RegisterServiceCtrlHandlerExW(
            SERVICE_NAME, HANDLER_EX(self.handler), None
        )
        if not self._handle:
            return
        self._set(SERVICE_START_PENDING, espera=5000)
        try:
            policy = broker.resolve_policy(log=self.logger)
            self._set(
                SERVICE_RUNNING,
                SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN | SERVICE_ACCEPT_PRESHUTDOWN,
            )
            b = broker.Broker(self.cfg, policy, log=self.logger, dynamic=True)
            self._thread = threading.Thread(target=b.serve, args=(self.stop,), name="broker")
            self._thread.start()
            self._supervisor_thread = threading.Thread(
                target=self._supervisor.serve, args=(self.stop,), name="agent-supervisor"
            )
            self._supervisor_thread.start()
            while not self.stop.wait(1.0):
                pass
            self._set(SERVICE_STOP_PENDING, espera=5000)
            self._thread.join(timeout=10)
            self._supervisor_thread.join(timeout=10)
            self._supervisor.close()
        finally:
            self._set(SERVICE_STOPPED)


def run_service() -> int:
    """Chamado pelo SCM. Devolve codigo de erro se nao estiver no SCM."""
    runtime = ServiceRuntime(
        service_config.load(), _service_logger()
    )

    def _main(argc: int, argv: object) -> None:
        runtime.main(argc, argv)

    callbacks = [SERVICE_MAIN_FUNCTION(_main)]
    tabela = (SERVICE_TABLE_ENTRYW * 2)()
    tabela[0].lpServiceName = SERVICE_NAME
    tabela[0].lpServiceProc = callbacks[0]
    tabela[1].lpServiceName = None
    tabela[1].lpServiceProc = SERVICE_MAIN_FUNCTION()
    if not advapi32.StartServiceCtrlDispatcherW(tabela):
        erro = _last_error()
        if erro == ERROR_FAILED_SERVICE_CONTROLLER_CONNECT:
            print("nao esta rodando pelo SCM; use --console para testar")
            return 2
        raise OSError(erro, "StartServiceCtrlDispatcherW falhou")
    return 0


def _service_logger() -> logging.Logger:
    logger = logging.getLogger("poltergeist.service")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    destino = service_config.default_log_path()
    try:
        destino.parent.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = logging.FileHandler(destino, encoding="utf-8")
    except OSError:
        handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    logger.propagate = False
    return logger
