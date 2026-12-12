# SPDX-License-Identifier: AGPL-3.0-or-later
"""Broker do servico: handshake, estado e recusa do que ainda nao existe.

A Fase 1 nao captura tela nem injeta entrada. O broker:

- cria o pipe somente quando o modo esta' ligado na configuracao;
- valida sessao, SID, caminho e (se houver manifesto) hash do cliente;
- responde `HELLO_OK` com todas as capacidades em `false`;
- responde `PING` e recusa `CAPTURE`/`INPUT`/`DESKTOP` com `ERROR`;
- registra cada conexao no log de auditoria.
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path

from . import acl, config as service_config, framing, identity, protocol
from .pipe import PipeClosed, PipeError, PipeServer, PipeTimeout

PIPE_NAME = "poltergeist-broker-v1"
INSTALL_DIR_ENV = "POLTERGEIST_INSTALL_DIR"
DEFAULT_INSTALL_DIR = r"C:\Program Files\Poltergeist"
DEFAULT_CLIENT = "Poltergeist.exe"
HANDSHAKE_TIMEOUT_MS = 5000
IDLE_TIMEOUT_MS = 30000


class BrokerSession:
    """Maquina de estados pura de uma conexao (testavel sem pipe)."""

    def __init__(self, cfg: service_config.ServiceConfig, session: int, desktop: str = "Default"):
        self.cfg = cfg
        self.session = session
        self.desktop = desktop
        self.hello = False
        self.closed = False
        self.pid = 0

    def handle(self, mtype: int, payload: bytes) -> tuple[int, bytes] | None:
        if self.closed:
            return framing.ERROR, protocol.error("closed", "sessao encerrada")
        if not self.hello:
            if mtype != framing.HELLO:
                self.closed = True
                return framing.ERROR, protocol.error("hello_required", "HELLO primeiro")
            try:
                dados = protocol.parse_hello(payload, expected_session=self.session)
            except protocol.ProtocolError as exc:
                self.closed = True
                return framing.ERROR, protocol.error(exc.code, exc.message)
            self.hello = True
            self.pid = dados["pid"]
            return framing.HELLO_OK, protocol.hello_ok(
                self.session, self.desktop, self.cfg.capabilities()
            )
        if mtype == framing.PING:
            try:
                ts = protocol.parse_ping(payload)["ts"]
            except protocol.ProtocolError as exc:
                return framing.ERROR, protocol.error(exc.code, exc.message)
            return framing.PONG, protocol.pong(ts)
        if mtype == framing.STOP:
            self.closed = True
            return None
        if mtype in (framing.CAPTURE, framing.INPUT, framing.DESKTOP):
            return framing.ERROR, protocol.error(
                "disabled", "captura/entrada ainda nao implementadas (fase 1)"
            )
        return framing.ERROR, protocol.error("bad_type", "tipo nao permitido neste canal")


@dataclass
class BrokerPolicy:
    expected_sid: str
    expected_session: int
    allowed_dir: str
    allowed_name: str = DEFAULT_CLIENT
    expected_sha256: str | None = None


def install_dir() -> str:
    return os.environ.get(INSTALL_DIR_ENV) or DEFAULT_INSTALL_DIR


def read_manifest_hash(install: str | None = None, name: str = DEFAULT_CLIENT) -> str | None:
    """Le o hash do cliente do manifesto, se existir. Ausencia = sem checagem."""
    pasta = Path(install or install_dir())
    manifest = pasta / "manifest.json"
    try:
        import json

        raw = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    hashes = raw.get("sha256") if isinstance(raw, dict) else None
    if not isinstance(hashes, dict):
        return None
    valor = hashes.get(name)
    if isinstance(valor, str) and len(valor) == 64:
        return valor
    return None


def resolve_policy(session: int | None = None, log: logging.Logger | None = None) -> BrokerPolicy | None:
    """Descobre SID/sessao do console. Sem sessao ativa nao ha o que servir."""
    sess = acl.active_console_session() if session is None else session
    if sess is None:
        if log:
            log.warning("nenhuma sessao ativa no console; broker ocioso")
        return None
    try:
        sid = acl.interactive_sid(sess)
    except OSError as exc:
        if log:
            log.warning("nao foi possivel obter o SID da sessao %s: %s", sess, exc)
        return None
    install = install_dir()
    return BrokerPolicy(
        expected_sid=sid,
        expected_session=sess,
        allowed_dir=install,
        expected_sha256=read_manifest_hash(install),
    )


class Broker:
    def __init__(
        self,
        cfg: service_config.ServiceConfig,
        policy: BrokerPolicy | None,
        *,
        log: logging.Logger | None = None,
    ) -> None:
        self.cfg = cfg
        self.policy = policy
        self.log = log or logging.getLogger("poltergeist.service")
        self._server: PipeServer | None = None

    def serve(self, stop: threading.Event) -> None:
        if not self.cfg.enabled:
            self.log.info("modo privilegiado desligado: pipe nao criado")
            stop.wait()
            return
        if self.policy is None:
            self.log.warning("modo ligado, mas sem sessao ativa: broker fica ocioso")
            stop.wait()
            return
        sddl = acl.build_sddl(self.policy.expected_sid)
        try:
            self._server = PipeServer(PIPE_NAME, sddl=sddl, stop=stop)
        except OSError as exc:
            self.log.error("nao foi possivel criar o pipe: %s", exc)
            stop.wait()
            return
        self.log.info(
            "pipe escutando em %s (sessao=%s sid=%s)",
            self._server.path,
            self.policy.expected_session,
            self.policy.expected_sid,
        )
        try:
            while not stop.is_set():
                try:
                    conn = self._server.accept()
                except PipeClosed:
                    break
                except OSError as exc:
                    self.log.error("aceitar conexao falhou: %s", exc)
                    if stop.wait(1.0):
                        break
                    continue
                if conn is None:
                    continue
                try:
                    self._serve_client(conn)
                except (PipeClosed, PipeTimeout, PipeError, framing.FrameError) as exc:
                    self.log.info("conexao encerrada: %s", exc)
                except Exception:  # nunca derrubar o servico por um cliente
                    self.log.exception("erro inesperado no cliente do pipe")
                finally:
                    conn.close()
        finally:
            self._server.close()
            self._server = None
            self.log.info("pipe encerrado")

    def _serve_client(self, conn) -> None:
        try:
            who = conn.client_identity()
        except OSError as exc:
            self.log.warning("cliente recusado: identidade indisponivel (%s)", exc)
            return
        if not self._authorize(who):
            return
        self.log.info(
            "cliente aceito pid=%s sessao=%s sid=%s imagem=%s hash=%s",
            who.pid,
            who.session,
            who.sid,
            who.image,
            (who.sha256 or "-")[:16],
        )
        sessao = BrokerSession(self.cfg, self.policy.expected_session)
        mtype, payload = conn.recv_message(timeout_ms=HANDSHAKE_TIMEOUT_MS)
        resposta = sessao.handle(mtype, payload)
        if resposta is None:
            return
        conn.send_message(*resposta)
        while not sessao.closed:
            try:
                mtype, payload = conn.recv_message(timeout_ms=IDLE_TIMEOUT_MS)
            except PipeTimeout:
                self.log.info("cliente ocioso: encerrando sessao do pipe")
                return
            resposta = sessao.handle(mtype, payload)
            if resposta is None:
                return
            conn.send_message(*resposta)
            if resposta[0] == framing.ERROR:
                self.log.info(
                    "protocolo recusou tipo=%s: %s",
                    mtype,
                    protocol.parse_error(resposta[1])["code"],
                )

    def _authorize(self, who: identity.Identity) -> bool:
        assert self.policy is not None
        try:
            identity.validate_identity(
                who,
                expected_sid=self.policy.expected_sid,
                expected_session=self.policy.expected_session,
                allowed_dir=self.policy.allowed_dir,
                allowed_name=self.policy.allowed_name,
                expected_sha256=self.policy.expected_sha256,
            )
        except identity.IdentityError as exc:
            self.log.warning(
                "cliente recusado (%s): pid=%s sessao=%s sid=%s imagem=%s",
                exc.code,
                who.pid,
                who.session,
                who.sid,
                who.image,
            )
            return False
        return True
