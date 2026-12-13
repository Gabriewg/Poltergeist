# SPDX-License-Identifier: AGPL-3.0-or-later
"""Broker do servico: ponte autenticada entre o servidor e o agente.

O broker roda na sessao 0 e nao captura tela: ele valida a identidade do
servidor (sessao/SID/imagem/hash), conversa com o agente na sessao ativa por um
pipe restrito a `SYSTEM` e repassa `DESKTOP`, `CAPTURE` e `INPUT`.

- cria o pipe somente quando o modo esta' ligado na configuracao;
- responde `HELLO_OK` com as capacidades reais (captura, UAC, elevado);
- conecta/recria o agente sob demanda, se o supervisor ainda nao o fez;
- registra cada conexao e cada bloco de entrada privilegiada.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import acl, agentmgr, config as service_config, framing, identity, protocol
from . import client as service_client
from .pipe import PIPE_PREFIX, PipeClosed, PipeConnection, PipeError, PipeServer, PipeTimeout

PIPE_NAME = "poltergeist-broker-v1"
AGENT_PIPE_NAME = "poltergeist-agent-v1"
SERVICE_CLIENT = "PoltergeistService.exe"
INSTALL_DIR_ENV = "POLTERGEIST_INSTALL_DIR"
DEFAULT_INSTALL_DIR = r"C:\Program Files\Poltergeist"
DEFAULT_CLIENT = "Poltergeist.exe"
HANDSHAKE_TIMEOUT_MS = 5000
IDLE_TIMEOUT_MS = 120000
# Com `idle_minutes` configurado, o broker relê a configuracao e desliga o modo
# privilegiado sozinho depois desse tempo sem nenhum cliente/mensagem.
IDLE_CHECK_SECONDS = 15.0


def idle_expired(
    cfg: service_config.ServiceConfig, last_activity: float, now: float
) -> bool:
    """O modo privilegiado deve desligar sozinho por ociosidade?

    Funcao pura para testar sem pipe: `idle_minutes<=0` desliga o recurso;
    qualquer movimento de cliente atualiza `last_activity`.
    """
    if not cfg.enabled or cfg.idle_minutes <= 0:
        return False
    return now - last_activity >= cfg.idle_minutes * 60.0


class AgentBridge:
    """Conexao do broker (SYSTEM, sessao 0) com o agente (SYSTEM, sessao ativa)."""

    def __init__(self, policy: "BrokerPolicy", log: logging.Logger) -> None:
        self.policy = policy
        self.log = log
        self.conn: PipeConnection | None = None

    def _connect(self) -> None:
        if self.conn is not None:
            return
        # O agente nao fica vivo sem cliente (I4): o supervisor o cria quando
        # este pedido acorda o processo. Ate' ele subir, tentamos por ~10 s.
        handle = None
        ultimo: Exception | None = None
        for _ in range(20):
            agentmgr.request_agent()
            try:
                handle = service_client._open(PIPE_PREFIX + AGENT_PIPE_NAME, 500)
                break
            except service_client.ClientError as exc:
                ultimo = exc
                time.sleep(0.5)
        if handle is None:
            raise PipeError(f"agente indisponivel: {ultimo}")
        conn = PipeConnection(handle)
        try:
            quem = identity.describe_pipe_server(handle)
            identity.validate_identity(
                quem,
                expected_sid="S-1-5-18",
                expected_session=self.policy.expected_session,
                allowed_dir=self.policy.allowed_dir,
                allowed_name=SERVICE_CLIENT,
                expected_sha256=None,
            )
            conn.send_message(
                framing.HELLO,
                protocol.hello(
                    os.getpid(), self.policy.expected_session, _nonce()
                ),
            )
            mtype, payload = conn.recv_message(timeout_ms=5000)
            if mtype == framing.ERROR:
                erro = protocol.parse_error(payload)
                raise PipeError(f"agente recusou HELLO: {erro['code']}")
            if mtype != framing.HELLO_OK:
                raise PipeError(f"resposta inesperada do agente: {mtype:#x}")
            protocol.parse_hello_ok(payload)
        except BaseException:
            conn.close()
            raise
        self.conn = conn
        self.log.info("agente conectado pid=%s imagem=%s", quem.pid, quem.image)

    def request(
        self, mtype: int, payload: bytes, *, timeout_ms: int = 5000
    ) -> tuple[int, bytes]:
        self._connect()
        assert self.conn is not None
        try:
            self.conn.send_message(mtype, payload)
            grande = mtype == framing.CAPTURE
            return self.conn.recv_message(
                max_bytes=framing.MAX_FRAME if grande else framing.MAX_CONTROL,
                timeout_ms=max(timeout_ms, 10000) if grande else timeout_ms,
            )
        except (PipeClosed, PipeTimeout):
            self.close()
            raise

    def close(self) -> None:
        if self.conn is not None:
            try:
                self.conn.send_message(framing.STOP, b"{}")
            except PipeError:
                pass
            self.conn.close()
            self.conn = None


def _nonce() -> str:
    return os.urandom(16).hex()


class BrokerSession:
    """Maquina de estados pura de uma conexao (testavel sem pipe)."""

    def __init__(
        self,
        cfg: service_config.ServiceConfig,
        session: int,
        desktop: str = "Default",
        *,
        agent: "AgentBridge | None" = None,
    ):
        self.cfg = cfg
        self.session = session
        self.desktop = desktop
        self.agent = agent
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
            if self.agent is not None:
                self.agent.close()
            return None
        if mtype == framing.CAPS:
            # Consulta barata: nao cria agente nem abre o desktop. Serve para o
            # servidor mostrar (e atualizar) o estado dos interruptores.
            return framing.CAPS, protocol.caps(self.cfg.capabilities())
        if mtype in (framing.CAPTURE, framing.INPUT, framing.DESKTOP, framing.UAC_INFO,
                     framing.UAC_DECIDE):
            if not self.cfg.enabled:
                return framing.ERROR, protocol.error("disabled", "modo privilegiado desligado")
            if mtype == framing.UAC_DECIDE and not self.cfg.capabilities().get("uac"):
                return framing.ERROR, protocol.error(
                    "denied", "aprovacao remota de UAC desligada no PC"
                )
            if self.agent is None:
                return framing.ERROR, protocol.error("unavailable", "agente indisponivel")
            try:
                return self.agent.request(mtype, payload)
            except (PipeClosed, PipeTimeout, PipeError, identity.IdentityError, OSError) as exc:
                self.log_info("falha ao falar com o agente: %s", exc)
                return framing.ERROR, protocol.error("agent_error", str(exc)[:200])
        return framing.ERROR, protocol.error("bad_type", "tipo nao permitido neste canal")

    def log_info(self, msg: str, *args) -> None:
        # A maquina de estados pura nao tem logger; o broker instala um opcional.
        logger = getattr(self, "logger", None)
        if logger is not None:
            logger.info(msg, *args)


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
        dynamic: bool = False,
    ) -> None:
        self.cfg = cfg
        self.policy = policy
        self.log = log or logging.getLogger("poltergeist.service")
        self.dynamic = dynamic
        self._server: PipeServer | None = None
        # SIDs que ja' receberam consulta no processo do broker (evita ACEs
        # duplicadas ao recriar o pipe na troca de sessao).
        self._query_sids: set[str] = set()
        # Hardening: ultimo instante com atividade para o desligamento ocioso.
        self._last_activity = time.monotonic()
        self._last_idle_check = 0.0

    def serve(self, stop: threading.Event) -> None:
        if not self.dynamic and not self.cfg.enabled:
            self.log.info("modo privilegiado desligado: pipe nao criado")
            stop.wait()
            return
        while not stop.is_set():
            # No servico, relê a configuracao: ligar/desligar o interruptor
            # vale sem reiniciar o servico (o agente tambem relê a cada pedido).
            cfg = service_config.load() if self.dynamic else self.cfg
            if not cfg.enabled:
                self._close_server()
                if not self.dynamic:
                    stop.wait()
                    break
                if stop.wait(1.0):
                    break
                continue
            policy = self.policy
            if self.dynamic or policy is None:
                # Sessao ativa pode mudar (troca de usuario). Fail closed: se
                # nao houver sessao, o pipe nao existe.
                policy = resolve_policy(log=self.log)
            if policy is None:
                self._close_server()
                self.log.warning("modo ligado, mas sem sessao ativa; aguardando")
                if stop.wait(2.0):
                    break
                continue
            self.policy = policy
            if self._server is None:
                self._grant_process_query(policy.expected_sid)
                sddl = acl.build_sddl(policy.expected_sid)
                try:
                    self._server = PipeServer(
                        PIPE_NAME, sddl=sddl, stop=stop, buffer=framing.MAX_FRAME
                    )
                except OSError as exc:
                    self.log.error("nao foi possivel criar o pipe: %s", exc)
                    if stop.wait(2.0):
                        break
                    continue
                # Pipe novo (modo acabou de ser ligado): a contagem de
                # ociosidade comeca agora, senao um horario antigo desligaria
                # o modo no primeiro segundo.
                self._last_activity = time.monotonic()
                self.log.info(
                    "pipe escutando em %s (sessao=%s sid=%s)",
                    self._server.path,
                    policy.expected_session,
                    policy.expected_sid,
                )
            try:
                while not stop.is_set():
                    if self.dynamic and not service_config.load().enabled:
                        self.log.info("modo desligado; fechando o pipe")
                        break
                    if self.dynamic and acl.active_console_session() != policy.expected_session:
                        self.log.info("sessao ativa mudou; recriando o pipe")
                        break
                    try:
                        conn = self._server.accept(timeout_ms=1000)
                    except PipeClosed:
                        break
                    except OSError as exc:
                        self.log.error("aceitar conexao falhou: %s", exc)
                        if stop.wait(1.0):
                            break
                        continue
                    if conn is None:
                        if self.dynamic and self._idle_due():
                            break
                        continue
                    atual = service_config.load() if self.dynamic else self.cfg
                    try:
                        self._serve_client(conn, policy, atual)
                    except (PipeClosed, PipeTimeout, PipeError, framing.FrameError) as exc:
                        self.log.info("conexao encerrada: %s", exc)
                    except Exception:  # nunca derrubar o servico por um cliente
                        self.log.exception("erro inesperado no cliente do pipe")
                    finally:
                        conn.close()
            finally:
                self._close_server()
            if not self.dynamic:
                break

    def _grant_process_query(self, sid: str) -> None:
        """Deixa o usuario interativo consultar este processo (caminho/hash).

        Só leitura: `PROCESS_QUERY_LIMITED_INFORMATION` não permite terminar nem
        alterar o broker. Sem isso o app sem elevação não consegue verificar a
        identidade do servidor do pipe e o caminho privilegiado nunca sobe.
        """
        if sid in self._query_sids:
            return
        try:
            acl.allow_process_query(sid)
        except OSError as exc:
            self.log.error("nao foi possivel conceder consulta do processo: %s", exc)
            return
        self._query_sids.add(sid)

    def _close_server(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
            self.log.info("pipe encerrado")

    def _serve_client(
        self, conn, policy: BrokerPolicy, cfg: service_config.ServiceConfig
    ) -> None:
        try:
            who = conn.client_identity()
        except OSError as exc:
            self.log.warning("cliente recusado: identidade indisponivel (%s)", exc)
            return
        if not self._authorize(who, policy):
            return
        self.log.info(
            "cliente aceito pid=%s sessao=%s sid=%s imagem=%s hash=%s",
            who.pid,
            who.session,
            who.sid,
            who.image,
            (who.sha256 or "-")[:16],
        )
        bridge = AgentBridge(policy, self.log)
        sessao = BrokerSession(cfg, policy.expected_session, agent=bridge)
        sessao.logger = self.log
        self._last_activity = time.monotonic()
        try:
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
                self._last_activity = time.monotonic()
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
        finally:
            bridge.close()

    def _idle_shutdown(self) -> bool:
        """Desliga o modo privilegiado sozinho depois de N minutos sem uso.

        So' roda entre conexoes (com um cliente ativo o laco esta' dentro do
        `_serve_client`). Grava a configuracao no disco: o interruptor volta a
        desligado e um novo uso exige ligar de novo no PC (opt-in).
        """
        try:
            atual = service_config.load()
        except Exception:  # noqa: BLE001 - configuracao ilegivel nao derruba o servico
            return False
        agora = time.monotonic()
        if not idle_expired(atual, self._last_activity, agora):
            return False
        minutos = max(1, int((agora - self._last_activity) // 60))
        atual.enabled = False
        atual.elevated = False
        atual.uac = False
        try:
            service_config.save(atual)
        except Exception as exc:  # noqa: BLE001
            self.log.error("nao foi possivel desligar o modo ocioso: %s", exc)
            return False
        self.log.warning(
            "modo privilegiado desligado por ociosidade (%s min sem uso, "
            "limite %s min); ligue de novo no PC para usar",
            minutos,
            atual.idle_minutes,
        )
        return True

    def _idle_due(self) -> bool:
        """Checa a ociosidade no maximo a cada `IDLE_CHECK_SECONDS`."""
        agora = time.monotonic()
        if agora - self._last_idle_check < IDLE_CHECK_SECONDS:
            return False
        self._last_idle_check = agora
        return self._idle_shutdown()

    def _authorize(self, who: identity.Identity, policy: BrokerPolicy) -> bool:
        try:
            identity.validate_identity(
                who,
                expected_sid=policy.expected_sid,
                expected_session=policy.expected_session,
                allowed_dir=policy.allowed_dir,
                allowed_name=policy.allowed_name,
                expected_sha256=policy.expected_sha256,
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
