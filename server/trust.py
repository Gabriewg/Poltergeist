# SPDX-License-Identifier: AGPL-3.0-or-later
"""Controles de confianca para conexoes remotas.

Este modulo guarda a politica que o usuario do PC escolhe na janela:

* `require_approval` (padrao desligado): quando ligado, uma conexao de um
  aparelho/IP que ainda nao esta na confianca temporaria espera o usuario
  clicar **Aprovar** ou **Negar** no PC;
* `trust_minutes` (padrao 60): por quanto tempo um aparelho aprovado fica
  confiado sem perguntar de novo;
* `block_minutes` (padrao 15): por quanto tempo o botao **Bloquear** barra
  novas conexoes daquele aparelho/IP;
* `max_sessions` e `session_minutes`: limites opcionais de sessoes simultaneas
  e de duracao (0 = sem limite);
* `travel_mode` (padrao desligado): modo viagem, aceita so' conexoes pelo
  Tailscale (`100.64.0.0/10`/`fd7a:115c:a1e0::/48`) ou USB (`127.0.0.1`),
  ignora a descoberta UDP na rede local e prefere o IP do Tailscale no QR;
* `networks` (mapa por aparelho pareado): IPs ja' vistos de cada aparelho,
  usados para avisar o dono do PC quando um aparelho conecta de uma rede nova.

Nada aqui conhece asyncio, sockets ou a interface: e' so' estado persistido
em `trust.json`, com permissao restrita ao usuario, e as regras de tempo.
"""

from __future__ import annotations

import ipaddress
import json
import os
import threading
import time
from pathlib import Path

from security import restrict_permissions

TRUST_VERSION = 1
DEFAULT_TRUST_MINUTES = 60
DEFAULT_BLOCK_MINUTES = 15
MAX_TRUST_MINUTES = 24 * 60
MAX_BLOCK_MINUTES = 24 * 60
MAX_SESSIONS_CAP = 16
MAX_SESSION_MINUTES = 24 * 60
TAILSCALE_V4 = ipaddress.ip_network("100.64.0.0/10")
TAILSCALE_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")
MAX_KNOWN_NETWORKS = 20

# Chave de confianca/bloqueio: aparelho pareado quando existe; senao, o IP
# (conexoes por PIN, que nao tem credencial de aparelho).
def trust_key(device_id: str, ip: str) -> str:
    device_id = str(device_id or "").strip()
    if device_id:
        return f"device:{device_id}"
    return f"ip:{str(ip or '').strip()}"


def _parse_ip(ip: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        addr = ipaddress.ip_address(str(ip or "").strip().split("%", 1)[0])
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def is_tailscale_ip(ip: str) -> bool:
    """Endereco da rede do Tailscale (IPv4 100.64/10 ou IPv6 fd7a:...)."""
    addr = _parse_ip(ip)
    if addr is None:
        return False
    return addr in (TAILSCALE_V4 if addr.version == 4 else TAILSCALE_V6)


def is_local_or_tailscale(ip: str) -> bool:
    """Permitido no modo viagem: loopback (USB) ou Tailscale."""
    addr = _parse_ip(ip)
    if addr is None:
        return False
    return addr.is_loopback or is_tailscale_ip(str(addr))


def _clamp(value: object, default: int, low: int, high: int) -> int:
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


class TrustStore:
    """Politica persistida de aprovacao, confianca temporaria e bloqueio."""

    def __init__(self, path: Path, *, clock=time.time) -> None:
        self.path = Path(path)
        self._clock = clock
        self._lock = threading.RLock()
        self.require_approval = False
        self.trust_minutes = DEFAULT_TRUST_MINUTES
        self.block_minutes = DEFAULT_BLOCK_MINUTES
        self.max_sessions = 0
        self.session_minutes = 0
        self.travel_mode = False
        self._trusted: dict[str, float] = {}
        self._blocked: dict[str, float] = {}
        self._networks: dict[str, list[str]] = {}
        self._load()

    # ------------------------------------------------------------ arquivo

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict) or data.get("v") != TRUST_VERSION:
            return
        self.require_approval = bool(data.get("require_approval", False))
        self.trust_minutes = _clamp(
            data.get("trust_minutes"), DEFAULT_TRUST_MINUTES, 1, MAX_TRUST_MINUTES
        )
        self.block_minutes = _clamp(
            data.get("block_minutes"), DEFAULT_BLOCK_MINUTES, 1, MAX_BLOCK_MINUTES
        )
        self.max_sessions = _clamp(data.get("max_sessions"), 0, 0, MAX_SESSIONS_CAP)
        self.session_minutes = _clamp(
            data.get("session_minutes"), 0, 0, MAX_SESSION_MINUTES
        )
        self.travel_mode = bool(data.get("travel_mode", False))
        agora = self._clock()
        trusted = data.get("trusted")
        if isinstance(trusted, dict):
            for key, until in trusted.items():
                try:
                    expiry = float(until)
                except (TypeError, ValueError):
                    continue
                if expiry > agora:
                    self._trusted[str(key)] = expiry
        blocked = data.get("blocked")
        if isinstance(blocked, dict):
            for key, until in blocked.items():
                try:
                    expiry = float(until)
                except (TypeError, ValueError):
                    continue
                if expiry > agora:
                    self._blocked[str(key)] = expiry
        networks = data.get("networks")
        if isinstance(networks, dict):
            for device_id, ips in networks.items():
                if not isinstance(ips, list):
                    continue
                vistas: list[str] = []
                for ip in ips:
                    if isinstance(ip, str) and ip and ip not in vistas:
                        vistas.append(ip)
                if vistas:
                    self._networks[str(device_id)] = vistas[-MAX_KNOWN_NETWORKS:]

    def _save(self) -> None:
        data = {
            "v": TRUST_VERSION,
            "require_approval": self.require_approval,
            "trust_minutes": self.trust_minutes,
            "block_minutes": self.block_minutes,
            "max_sessions": self.max_sessions,
            "session_minutes": self.session_minutes,
            "travel_mode": self.travel_mode,
            "trusted": dict(self._trusted),
            "blocked": dict(self._blocked),
            "networks": {key: list(ips) for key, ips in self._networks.items()},
        }
        tmp = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
            restrict_permissions(self.path)
        except OSError:
            pass

    def _now(self, now: float | None) -> float:
        return self._clock() if now is None else float(now)

    # ------------------------------------------------------------ politica

    def set_require_approval(self, value: bool) -> None:
        with self._lock:
            self.require_approval = bool(value)
            self._save()

    def set_block_minutes(self, minutes: object) -> None:
        with self._lock:
            self.block_minutes = _clamp(
                minutes, DEFAULT_BLOCK_MINUTES, 1, MAX_BLOCK_MINUTES
            )
            self._save()

    def set_trust_minutes(self, minutes: object) -> None:
        with self._lock:
            self.trust_minutes = _clamp(
                minutes, DEFAULT_TRUST_MINUTES, 1, MAX_TRUST_MINUTES
            )
            self._save()

    def set_max_sessions(self, value: object) -> None:
        with self._lock:
            self.max_sessions = _clamp(value, 0, 0, MAX_SESSIONS_CAP)
            self._save()

    def set_session_minutes(self, minutes: object) -> None:
        with self._lock:
            self.session_minutes = _clamp(minutes, 0, 0, MAX_SESSION_MINUTES)
            self._save()

    def set_travel_mode(self, value: bool) -> None:
        with self._lock:
            self.travel_mode = bool(value)
            self._save()

    # ------------------------------------------------------------ confianca

    def is_trusted(
        self, device_id: str, ip: str, now: float | None = None
    ) -> bool:
        return self.trusted_until(device_id, ip, now) > 0

    def trusted_until(
        self, device_id: str, ip: str, now: float | None = None
    ) -> float:
        """Epoch em que a confianca termina (0 se nao ha confianca ativa)."""
        with self._lock:
            agora = self._now(now)
            key = trust_key(device_id, ip)
            expiry = self._trusted.get(key, 0.0)
            if expiry <= agora:
                if key in self._trusted:
                    del self._trusted[key]
                return 0.0
            return expiry

    def grant_trust(
        self,
        device_id: str,
        ip: str,
        *,
        minutes: int | None = None,
        now: float | None = None,
    ) -> float:
        """Confia temporariamente no aparelho (ou IP) e devolve o vencimento."""
        with self._lock:
            agora = self._now(now)
            duracao = (
                self.trust_minutes
                if minutes is None
                else _clamp(minutes, self.trust_minutes, 1, MAX_TRUST_MINUTES)
            )
            expiry = agora + duracao * 60.0
            self._trusted[trust_key(device_id, ip)] = expiry
            self._save()
            return expiry

    def revoke_trust(self, device_id: str, ip: str) -> bool:
        with self._lock:
            key = trust_key(device_id, ip)
            removed = self._trusted.pop(key, None) is not None
            if removed:
                self._save()
            return removed

    def clear_trust(self) -> int:
        with self._lock:
            quantidade = len(self._trusted)
            if quantidade:
                self._trusted.clear()
                self._save()
            return quantidade

    def trusted_keys(self, now: float | None = None) -> dict[str, float]:
        with self._lock:
            agora = self._now(now)
            self._trusted = {
                key: until for key, until in self._trusted.items() if until > agora
            }
            return dict(self._trusted)

    # ------------------------------------------------------------ bloqueio

    def block(
        self,
        device_id: str,
        ip: str,
        *,
        minutes: int | None = None,
        now: float | None = None,
    ) -> float:
        """Bloqueia o aparelho e o IP por um tempo e devolve o vencimento."""
        with self._lock:
            agora = self._now(now)
            duracao = (
                self.block_minutes
                if minutes is None
                else _clamp(minutes, self.block_minutes, 1, MAX_BLOCK_MINUTES)
            )
            expiry = agora + duracao * 60.0
            keys = {trust_key(device_id, ip)}
            if str(device_id or "").strip():
                keys.add(f"ip:{str(ip or '').strip()}")
            for key in keys:
                self._blocked[key] = expiry
            self._save()
            return expiry

    def blocked_for(
        self, device_id: str, ip: str, now: float | None = None
    ) -> float:
        """Segundos restantes de bloqueio (0 se liberado)."""
        with self._lock:
            agora = self._now(now)
            key = trust_key(device_id, ip)
            expiry = self._blocked.get(key, 0.0)
            if expiry <= agora:
                if key in self._blocked:
                    del self._blocked[key]
                expiry = 0.0
            # Um bloqueio de IP tambem vale para aparelhos pareados no mesmo IP.
            if expiry <= 0 and str(device_id or "").strip():
                ip_key = f"ip:{str(ip or '').strip()}"
                ip_expiry = self._blocked.get(ip_key, 0.0)
                expiry = ip_expiry if ip_expiry > agora else 0.0
            return max(0.0, expiry - agora)

    def unblock_all(self) -> int:
        with self._lock:
            quantidade = len(self._blocked)
            if quantidade:
                self._blocked.clear()
                self._save()
            return quantidade

    def is_blocked(self, device_id: str, ip: str, now: float | None = None) -> bool:
        return self.blocked_for(device_id, ip, now) > 0

    # ------------------------------------------------------------ redes vistas

    def note_network(self, device_id: str, ip: str) -> bool:
        """Registra uma rede (IP) do aparelho.

        Devolve True quando o aparelho ja' tinha alguma rede registrada e esta
        e' nova (o primeiro IP e' guardado em silencio, sem alerta).
        """
        device_id = str(device_id or "").strip()
        ip = str(ip or "").strip()
        if not device_id or not ip or ip == "?":
            return False
        with self._lock:
            conhecidas = self._networks.get(device_id)
            if conhecidas is None:
                self._networks[device_id] = [ip]
                self._save()
                return False
            if ip in conhecidas:
                return False
            conhecidas.append(ip)
            if len(conhecidas) > MAX_KNOWN_NETWORKS:
                del conhecidas[:-MAX_KNOWN_NETWORKS]
            self._save()
            return True

    def known_networks(self, device_id: str) -> list[str]:
        with self._lock:
            return list(self._networks.get(str(device_id or "").strip(), []))

    def forget_network(self, device_id: str) -> bool:
        with self._lock:
            device_id = str(device_id or "").strip()
            removido = self._networks.pop(device_id, None) is not None
            if removido:
                self._save()
            return removido

    def clear_networks(self) -> int:
        with self._lock:
            quantidade = len(self._networks)
            if quantidade:
                self._networks.clear()
                self._save()
            return quantidade

    # ------------------------------------------------------------ leitura

    def snapshot(self) -> dict:
        with self._lock:
            agora = self._clock()
            self._trusted = {
                key: until for key, until in self._trusted.items() if until > agora
            }
            self._blocked = {
                key: until for key, until in self._blocked.items() if until > agora
            }
            return {
                "require_approval": self.require_approval,
                "trust_minutes": self.trust_minutes,
                "block_minutes": self.block_minutes,
                "max_sessions": self.max_sessions,
                "session_minutes": self.session_minutes,
                "travel_mode": self.travel_mode,
                "trusted": dict(self._trusted),
                "blocked": dict(self._blocked),
                "networks": {
                    key: list(ips) for key, ips in self._networks.items()
                },
            }
