# SPDX-License-Identifier: AGPL-3.0-or-later
"""Configuracao local do servico.

Fica em `%ProgramData%\\Poltergeist\\service.json`, com ACL somente
SYSTEM/Administradores (aplicada na instalacao). O padrao e' **desligado**:
qualquer arquivo ausente, ilegivel ou invalido volta para `enabled=False` e
`uac=False` (fail closed).
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

SCHEMA = 1
CONFIG_NAME = "service.json"
LOG_NAME = "service.log"
SERVICE_DIR_NAME = "Poltergeist"
# Teto do desligamento automatico por ociosidade (24 h).
IDLE_MAX_MINUTES = 24 * 60

_DIR_SDDL = "O:SYG:SYD:P(A;OICI;GA;;;SY)(A;OICI;GA;;;BA)"


@dataclass
class ServiceConfig:
    enabled: bool = False       # modo privilegiado ligado no PC
    elevated: bool = False      # controlar janelas elevadas
    uac: bool = False           # permitir clicar no UAC
    idle_minutes: int = 0       # 0 = nunca desliga sozinho
    schema: int = SCHEMA

    def capabilities(self) -> dict[str, bool | int]:
        """O que o broker/agente anunciam.

        A Fase 3 habilita o clique no UAC, mas so' com os tres interruptores:
        `enabled` (modo privilegiado), `elevated` (entrada elevada) e `uac`
        (aprovar UAC). Sem qualquer um deles, `uac` fica falso e o app continua
        em modo somente leitura.
        """
        elevado = bool(self.enabled and self.elevated)
        uac = bool(elevado and self.uac)
        return {
            "capture": bool(self.enabled),
            "input": bool(self.enabled and (self.elevated or uac)),
            "elevated": elevado,
            "uac": uac,
            "idle_minutes": max(0, int(self.idle_minutes)),
            "phase": 3,
        }


def program_data_dir() -> Path:
    base = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
    return Path(base) / SERVICE_DIR_NAME


def default_config_path() -> Path:
    override = os.environ.get("POLTERGEIST_SERVICE_CONFIG")
    if override:
        return Path(override)
    return program_data_dir() / CONFIG_NAME


def default_log_path() -> Path:
    override = os.environ.get("POLTERGEIST_SERVICE_LOG")
    if override:
        return Path(override)
    return program_data_dir() / LOG_NAME


def load(path: str | Path | None = None) -> ServiceConfig:
    """Le a configuracao; qualquer problema resulta no padrao desligado."""
    destino = Path(path) if path is not None else default_config_path()
    try:
        raw = json.loads(destino.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ServiceConfig()
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
        return ServiceConfig()
    idle = raw.get("idle_minutes")
    if isinstance(idle, bool) or not isinstance(idle, int):
        idle = 0
    return ServiceConfig(
        enabled=raw.get("enabled") is True,
        elevated=raw.get("elevated") is True,
        uac=raw.get("uac") is True,
        idle_minutes=max(0, min(IDLE_MAX_MINUTES, idle)),
        schema=SCHEMA,
    )


def save(config: ServiceConfig, path: str | Path | None = None) -> Path:
    """Grava de forma atomica (temp no mesmo diretorio + replace)."""
    destino = Path(path) if path is not None else default_config_path()
    destino.parent.mkdir(parents=True, exist_ok=True)
    dados = json.dumps(asdict(config), indent=2, sort_keys=True) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".service-", suffix=".tmp", dir=destino.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
            fp.write(dados)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp, destino)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return destino


def ensure_secure_dir(path: str | Path | None = None) -> Path:
    """Cria/ajusta `%ProgramData%\\Poltergeist` com ACL admin-only.

    Executa somente elevado: se a pasta ja' existe com dono estranho, recusa;
    se foi criada por um usuario comum (sem elevacao), recusa. Sem isso, um
    usuario poderia pre-criar a pasta e depois reescrever a DACL para ligar o
    modo privilegiado sozinho.
    """
    from . import acl

    destino = Path(path) if path is not None else program_data_dir()
    if destino.exists():
        dono = acl.path_owner_sid(str(destino))
        if dono not in ("S-1-5-18", "S-1-5-32-544"):
            if dono != acl.current_sid() or not acl.self_elevated():
                raise PermissionError(
                    f"{destino} tem dono inesperado ({dono}); remova como administrador"
                )
    if not acl.self_elevated():
        raise PermissionError("criar/ajustar a pasta do servico exige administrador")
    destino.mkdir(parents=True, exist_ok=True)
    acl.apply_sddl_to_path(str(destino), _DIR_SDDL, require_user=False)
    return destino
