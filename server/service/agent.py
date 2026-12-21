# SPDX-License-Identifier: AGPL-3.0-or-later
"""Agente da sessao ativa: captura o UAC e injeta entrada privilegiada.

O agente roda na sessao do console com token `SYSTEM`, criado pelo servico. Ele
fala **somente** com o broker por um named pipe restrito a `SYSTEM` e nao abre
nenhuma porta de rede.

A maquina de estados (`AgentSession`) e' pura e testavel com um backend falso;
o backend real (`desktop.AgentDesktop`) fica em `desktop.py`.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Protocol

import wininput

from . import acl, config as service_config, desktop, framing, identity, protocol
from .pipe import PipeClosed, PipeError, PipeServer, PipeTimeout

PIPE_NAME = "poltergeist-agent-v1"
HANDSHAKE_TIMEOUT_MS = 5000
# O broker pode ficar em silencio enquanto uma janela elevada esta' aberta
# (o video continua local). So' encerra depois de um bom tempo parado.
IDLE_TIMEOUT_MS = 120000
# Criado mas sem cliente (broker desistiu): encerra para nao ficar vivo a toa.
AGENT_START_TIMEOUT_MS = 30000
SYSTEM_SID = "S-1-5-18"
SERVICE_CLIENT = "PoltergeistService.exe"
# Eventos que podem aprovar/decidir algo no UAC. Movimento do mouse fica de
# fora (o app manda dezenas por segundo e ele nao aprova nada sozinho).
UAC_ACTION_KINDS = frozenset({"b", "c", "k", "kt", "s", "kh"})


def is_release_event(evento: dict) -> bool:
    """Soltar tecla/botao nunca pode ser barrado (evita tecla presa)."""
    tipo = str(evento.get("t", ""))
    if tipo == "kh":
        return not bool(evento.get("down"))
    if tipo == "b":
        return not bool(evento.get("down"))
    return False
UAC_ACTIONS_PER_SECOND = 8.0
UAC_ACTION_BURST = 8.0


class InputLimiter:
    """Token bucket simples para limitar cliques/teclas no UAC.

    O objetivo nao e' impedir um clique malicioso (isso o interruptor e a
    confirmacao no app cobrem), e sim evitar rajadas/loop de injecao.
    """

    def __init__(
        self,
        rate: float = UAC_ACTIONS_PER_SECOND,
        burst: float = UAC_ACTION_BURST,
        clock=time.monotonic,
    ) -> None:
        self.rate = float(rate)
        self.burst = float(burst)
        self._clock = clock
        self._tokens = float(burst)
        self._last = float(clock())

    def allow(self) -> bool:
        agora = float(self._clock())
        self._tokens = min(
            self.burst, self._tokens + max(0.0, agora - self._last) * self.rate
        )
        self._last = agora
        if self._tokens < 1.0:
            return False
        self._tokens -= 1.0
        return True



class AgentBackend(Protocol):
    def state(self) -> dict[str, object]: ...

    def capture(self, max_width: int) -> tuple[bytes, int, int]: ...

    def inject(self, evento: dict) -> None: ...

    def uac_info(self) -> dict[str, object]: ...

    def uac_decide(self, token: str, approve: bool) -> dict[str, object]: ...


class AgentSession:
    """Maquina de estados de uma conexao do broker (sem I/O)."""

    def __init__(
        self,
        session: int,
        backend: AgentBackend,
        cfg: service_config.ServiceConfig | None = None,
        *,
        cfg_provider=None,
        log: logging.Logger | None = None,
    ) -> None:
        self.session = session
        self.backend = backend
        self.cfg = cfg or service_config.ServiceConfig()
        self._cfg_provider = cfg_provider
        self.log = log
        self.hello = False
        self.closed = False
        self.pid = 0
        self.last_state: dict[str, object] | None = None
        self.seq = 0
        self._uac_limiter = InputLimiter()
        self._uac_first_input = False
        self._uac_seen_tokens: set[str] = set()
        self._uac_decide_limiter = InputLimiter(rate=2.0, burst=2.0)
        self._last_uac_token = ""
        self._held_keys: set[str] = set()
        self._held_buttons: set[str] = set()

    def release_inputs(self) -> None:
        """Solta tudo o que esta sessao deixou pressionado (fim de sessao/erro).

        Melhor esforco: se o desktop seguro ja' sumiu, a injecao e' recusada pelo
        backend, mas tentar nunca pode derrubar o encerramento do agente.
        """
        chaves = list(self._held_keys)
        botoes = list(self._held_buttons)
        self._held_keys.clear()
        self._held_buttons.clear()
        for key in chaves:
            try:
                self.backend.inject({"t": "kh", "key": key, "down": False})
            except Exception as exc:  # noqa: BLE001 - encerramento seguro
                self._audit("UAC/agente: falha ao soltar tecla %s: %s", key, exc)
        for btn in botoes:
            try:
                self.backend.inject({"t": "b", "btn": btn, "down": False})
            except Exception as exc:  # noqa: BLE001 - encerramento seguro
                self._audit("UAC/agente: falha ao soltar botao %s: %s", btn, exc)

    def _track_held(self, evento: dict) -> None:
        tipo = str(evento.get("t", ""))
        if tipo == "kh":
            chave = str(evento.get("key", ""))
            if evento.get("down"):
                self._held_keys.add(chave)
            else:
                self._held_keys.discard(chave)
        elif tipo == "b":
            btn = str(evento.get("btn", "left"))
            if evento.get("down"):
                self._held_buttons.add(btn)
            else:
                self._held_buttons.discard(btn)

    def _current_cfg(self) -> service_config.ServiceConfig:
        if self._cfg_provider is not None:
            return self._cfg_provider()
        return self.cfg

    def _state(self) -> dict[str, object]:
        try:
            estado = self.backend.state()
        except desktop.DesktopError as exc:
            raise protocol.ProtocolError(exc.code, exc.message) from exc
        self.last_state = estado
        return estado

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
                self.session, "Default", self._current_cfg().capabilities()
            )
        if mtype == framing.PING:
            try:
                ts = protocol.parse_ping(payload)["ts"]
            except protocol.ProtocolError as exc:
                return framing.ERROR, protocol.error(exc.code, exc.message)
            return framing.PONG, protocol.pong(ts)
        if mtype == framing.STOP:
            self.closed = True
            self.release_inputs()
            return None
        if mtype == framing.DESKTOP:
            try:
                estado = self._state()
            except protocol.ProtocolError as exc:
                return framing.ERROR, protocol.error(exc.code, exc.message)
            return framing.DESKTOP_INFO, protocol.desktop_info(
                str(estado.get("name", "")),
                secure=bool(estado.get("secure")),
                uac=bool(estado.get("uac")),
                elevated=bool(estado.get("elevated")),
            )
        if mtype == framing.CAPTURE:
            return self._capture(payload)
        if mtype == framing.INPUT:
            return self._input(payload)
        if mtype == framing.UAC_INFO:
            return self._uac_info(payload)
        if mtype == framing.UAC_DECIDE:
            return self._uac_decide(payload)
        return framing.ERROR, protocol.error("bad_type", "tipo nao permitido no agente")

    def _capture(self, payload: bytes) -> tuple[int, bytes]:
        try:
            pedido = protocol.parse_capture(payload)
        except protocol.ProtocolError as exc:
            return framing.ERROR, protocol.error(exc.code, exc.message)
        if not self._current_cfg().enabled:
            return framing.ERROR, protocol.error("disabled", "modo privilegiado desligado")
        try:
            estado = self._state()
        except protocol.ProtocolError as exc:
            return framing.ERROR, protocol.error(exc.code, exc.message)
        if not estado.get("uac"):
            return framing.ERROR, protocol.error("not_uac", "captura so' no UAC")
        # Tag do pedido lido ANTES da captura: se o prompt trocar no meio,
        # o quadro sai com tag velho (o app nao habilita "Aprovar"), nunca
        # com o tag do pedido novo.
        tag_fn = getattr(self.backend, "capture_tag", None)
        tag = 0
        if callable(tag_fn):
            try:
                tag = int(tag_fn())
            except desktop.DesktopError as exc:
                return framing.ERROR, protocol.error(exc.code, exc.message)
            except Exception:  # noqa: BLE001 - sem tag = sub-autoriza
                tag = 0
        try:
            bruto, largura, altura = self.backend.capture(pedido["max_w"])
        except desktop.DesktopError as exc:
            return framing.ERROR, protocol.error(exc.code, exc.message)
        self.seq = (self.seq + 1) & 0xFFFFFFFF
        try:
            header = protocol.frame_header(self.seq, largura, altura, tag)
        except protocol.ProtocolError as exc:
            return framing.ERROR, protocol.error(exc.code, exc.message)
        if len(header) + len(bruto) > framing.MAX_FRAME:
            return framing.ERROR, protocol.error("frame_large", "quadro grande demais")
        return framing.FRAME, header + bruto

    def _input(self, payload: bytes) -> tuple[int, bytes]:
        try:
            evento = protocol.parse_input(payload)
        except protocol.ProtocolError as exc:
            return framing.ERROR, protocol.error(exc.code, exc.message)
        cfg = self._current_cfg()
        if not cfg.enabled:
            return framing.ERROR, protocol.error("disabled", "modo privilegiado desligado")
        try:
            estado = self._state()
        except protocol.ProtocolError as exc:
            return framing.ERROR, protocol.error(exc.code, exc.message)
        uac = bool(estado.get("uac"))
        elevado = bool(estado.get("elevated"))
        if uac:
            # Aprovacao remota de UAC: exige o interruptor proprio e o de
            # janelas elevadas (o CLI mantem essa dependencia). O agente e' a
            # autoridade final, mesmo com config editada a mao ou capacidades
            # velhas no servidor.
            permitido = bool(cfg.enabled and cfg.elevated and cfg.uac)
        elif elevado:
            permitido = bool(cfg.elevated)
        else:
            permitido = False
        if not permitido:
            return framing.ERROR, protocol.error(
                "denied", "entrada nao permitida neste desktop/interruptor"
            )
        tipo = str(evento.get("t", ""))
        soltando = is_release_event(evento)
        if (
            uac
            and tipo in UAC_ACTION_KINDS
            and not soltando
            and not self._uac_limiter.allow()
        ):
            self._audit(
                "UAC: limite de entrada atingido (t=%s pid=%s imagem=%s)",
                tipo,
                estado.get("pid"),
                estado.get("image"),
            )
            return framing.ERROR, protocol.error(
                "rate_limited", "muitos eventos de entrada no UAC"
            )
        try:
            self.backend.inject(evento)
        except desktop.DesktopError as exc:
            return framing.ERROR, protocol.error(exc.code, exc.message)
        self._track_held(evento)
        if uac:
            self._audit_uac(evento, estado)
        return framing.INPUT_ACK, protocol.input_ack(True)

    def _uac_info(self, _payload: bytes) -> tuple[int, bytes]:
        """Le o pedido de UAC para o app mostrar programa/editor/botoes."""
        cfg = self._current_cfg()
        if not cfg.enabled:
            return framing.ERROR, protocol.error("disabled", "modo privilegiado desligado")
        try:
            estado = self._state()
        except protocol.ProtocolError as exc:
            return framing.ERROR, protocol.error(exc.code, exc.message)
        if not estado.get("uac"):
            return framing.ERROR, protocol.error("not_uac", "nao ha UAC em primeiro plano")
        try:
            dados = self.backend.uac_info()
        except desktop.DesktopError as exc:
            return framing.ERROR, protocol.error(exc.code, exc.message)
        token = str(dados.get("token", ""))
        if token and bool(dados.get("can_decide")):
            self._last_uac_token = token
        if token and token not in self._uac_seen_tokens:
            self._uac_seen_tokens.add(token)
            if len(self._uac_seen_tokens) > 32:
                self._uac_seen_tokens.clear()
                self._uac_seen_tokens.add(token)
            self._audit(
                "UAC: pedido lido pid=%s programa=%r editor=%r botoes=%s decisao=%s",
                dados.get("pid"),
                dados.get("program"),
                dados.get("publisher"),
                len(dados.get("buttons") or []),
                bool(dados.get("can_decide")),
            )
        return framing.UAC_INFO, protocol.uac_info(
            token=token,
            pid=int(dados.get("pid") or 0),
            title=str(dados.get("title") or ""),
            program=str(dados.get("program") or ""),
            publisher=str(dados.get("publisher") or ""),
            path=str(dados.get("path") or ""),
            texts=list(dados.get("texts") or []),
            buttons=list(dados.get("buttons") or []),
            can_decide=bool(dados.get("can_decide")),
            approve=str(dados.get("approve") or ""),
            deny=str(dados.get("deny") or ""),
            expires_in=int(dados.get("expires_in") or 0),
            reason=str(dados.get("reason") or ""),
        )

    def _uac_decide(self, payload: bytes) -> tuple[int, bytes]:
        """Invoca Sim/Nao no UAC depois da confirmacao no celular.

        A decisao e' semantica (o botao real do Windows), nao uma coordenada:
        um toque torto nao pode aprovar outra coisa. O token amarra a decisao
        ao prompt que o app viu, e os tres interruptores continuam valendo.
        """
        try:
            pedido = protocol.parse_uac_decide(payload)
        except protocol.ProtocolError as exc:
            return framing.ERROR, protocol.error(exc.code, exc.message)
        cfg = self._current_cfg()
        if not (cfg.enabled and cfg.elevated and cfg.uac):
            return framing.UAC_RESULT, protocol.uac_result(
                False, "denied", "aprovacao remota de UAC desligada no PC"
            )
        # Token errado e' recusado antes do limitador: uma tentativa velha nao
        # pode gastar a cota de decisoes do pedido atual.
        if self._last_uac_token and str(pedido["token"]) != self._last_uac_token:
            return framing.UAC_RESULT, protocol.uac_result(
                False, "uac_changed", "outro pedido de UAC esta' aberto"
            )
        if not self._uac_decide_limiter.allow():
            self._audit("UAC: limite de decisoes atingido")
            return framing.UAC_RESULT, protocol.uac_result(
                False, "rate_limited", "muitas decisoes em pouco tempo"
            )
        try:
            estado = self._state()
        except protocol.ProtocolError as exc:
            return framing.ERROR, protocol.error(exc.code, exc.message)
        if not estado.get("uac"):
            return framing.UAC_RESULT, protocol.uac_result(
                False, "not_uac", "o pedido de UAC nao esta' mais aberto"
            )
        try:
            resultado = self.backend.uac_decide(
                str(pedido["token"]), bool(pedido["approve"])
            )
        except desktop.DesktopError as exc:
            self._audit("UAC: decisao recusada (%s): %s", exc.code, exc.message)
            return framing.UAC_RESULT, protocol.uac_result(False, exc.code, exc.message)
        self._audit(
            "UAC: %s remoto do celular (programa=%r editor=%r pid=%s)",
            "APROVADO" if resultado.get("approve") else "NEGADO",
            resultado.get("program"),
            resultado.get("publisher"),
            resultado.get("pid"),
        )
        return framing.UAC_RESULT, protocol.uac_result(True)

    def _audit(self, msg: str, *args) -> None:
        if self.log is not None:
            self.log.info(msg, *args)

    def _audit_uac(self, evento: dict, estado: dict[str, object]) -> None:
        """Registra cada bloco de entrada no UAC (sem conteudo de texto)."""
        if self.log is None:
            return
        if not self._uac_first_input:
            self._uac_first_input = True
            self.log.warning(
                "UAC: aprovacao remota EM USO (pid=%s imagem=%s desktop=%s)",
                estado.get("pid"),
                estado.get("image"),
                estado.get("name"),
            )
        tipo = str(evento.get("t", ""))
        if tipo == "kt":
            self.log.info(
                "UAC: entrada aceita t=kt texto_len=%s", len(evento.get("text", ""))
            )
        elif tipo == "k":
            self.log.info(
                "UAC: entrada aceita t=k tecla=%s mods=%s",
                evento.get("key"),
                evento.get("mods"),
            )
        elif tipo == "kh":
            self.log.info(
                "UAC: entrada aceita t=kh tecla=%s down=%s",
                evento.get("key"),
                evento.get("down"),
            )
        elif tipo in ("b", "c"):
            self.log.info(
                "UAC: entrada aceita t=%s botao=%s",
                tipo,
                evento.get("btn", "left"),
            )
        elif tipo == "s":
            self.log.info("UAC: entrada aceita t=s")


def serve(stop: threading.Event, log: logging.Logger | None = None) -> int:
    """Cria o pipe do agente e atende o broker uma conexao por vez."""
    log = log or _agent_logger()
    session = identity.process_session(os.getpid())
    ativa = acl.active_console_session()
    if ativa is None or session != ativa:
        log.warning("agente fora da sessao ativa (agente=%s ativa=%s); saindo", session, ativa)
        return 2
    wininput.init_dpi()
    sddl = acl.build_system_sddl()
    try:
        servidor = PipeServer(
            PIPE_NAME,
            sddl=sddl,
            stop=stop,
            buffer=framing.MAX_FRAME,
            require_user=False,
        )
    except OSError as exc:
        log.info("pipe do agente nao criado (provavel segunda instancia): %s", exc)
        return 0
    log.info("agente escutando em %s (sessao=%s pid=%s)", servidor.path, session, os.getpid())
    backend = desktop.AgentDesktop()
    # O agente e' o proprio binario do servico: o broker aceito precisa morar
    # na mesma pasta. Fora do .exe, respeita o override usado em testes.
    if getattr(sys, "frozen", False):
        install = str(Path(sys.executable).resolve().parent)
    else:
        install = os.environ.get("POLTERGEIST_INSTALL_DIR") or r"C:\Program Files\Poltergeist"
    try:
        while not stop.is_set():
            try:
                conn = servidor.accept(timeout_ms=AGENT_START_TIMEOUT_MS)
            except PipeClosed:
                break
            except OSError as exc:
                log.error("agente: aceitar conexao falhou: %s", exc)
                if stop.wait(1.0):
                    break
                continue
            if conn is None:
                # Ninguem pediu o agente a tempo: nao fica vivo sem cliente.
                log.info("agente: sem cliente em %s s; encerrando", AGENT_START_TIMEOUT_MS // 1000)
                break
            servido = True
            try:
                servido = _serve_client(conn, session, backend, install, log, stop)
            except (PipeClosed, PipeTimeout, PipeError, framing.FrameError) as exc:
                log.info("agente: conexao encerrada: %s", exc)
            except Exception:
                log.exception("agente: erro inesperado no cliente")
            finally:
                conn.close()
            if servido:
                # I4: atendeu o broker; sem cliente o processo nao fica vivo.
                # O supervisor cria outro na proxima vez que for necessario.
                break
    finally:
        servidor.close()
        backend.close()
        log.info("agente encerrado")
    return 0


def _serve_client(conn, session, backend, install, log, stop) -> bool:
    """Atende um broker. Devolve False se recusou a identidade do cliente."""
    try:
        quem = conn.client_identity()
    except OSError as exc:
        log.warning("agente: identidade do broker indisponivel (%s)", exc)
        return False
    try:
        identity.validate_identity(
            quem,
            expected_sid=SYSTEM_SID,
            expected_session=None,
            allowed_dir=install,
            allowed_name=SERVICE_CLIENT,
            expected_sha256=None,
        )
    except identity.IdentityError as exc:
        log.warning("agente: broker recusado (%s): pid=%s sid=%s imagem=%s", exc.code, quem.pid, quem.sid, quem.image)
        return False
    sessao = AgentSession(
        session,
        backend,
        cfg=service_config.load(),
        cfg_provider=service_config.load,
        log=log,
    )
    try:
        mtype, payload = conn.recv_message(timeout_ms=HANDSHAKE_TIMEOUT_MS)
        resposta = sessao.handle(mtype, payload)
        if resposta is not None:
            conn.send_message(*resposta)
        while not sessao.closed and not stop.is_set():
            try:
                mtype, payload = conn.recv_message(timeout_ms=IDLE_TIMEOUT_MS)
            except PipeTimeout:
                log.info("agente: broker ocioso; encerrando")
                return True
            resposta = sessao.handle(mtype, payload)
            if resposta is None:
                return True
            try:
                conn.send_message(*resposta)
            except PipeError:
                raise
            if resposta[0] == framing.ERROR:
                log.info(
                    "agente recusou tipo=%s: %s",
                    mtype,
                    protocol.parse_error(resposta[1])["code"],
                )
        return True
    finally:
        # Qualquer saida (STOP, pipe quebrado, timeout, erro) solta o que ficou
        # pressionado pelo app, mesmo que o servidor nao consiga mandar o up.
        sessao.release_inputs()


def _agent_logger() -> logging.Logger:
    logger = logging.getLogger("poltergeist.agent")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    destino = service_config.default_log_path()
    try:
        destino.parent.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = logging.FileHandler(destino, encoding="utf-8")
    except OSError:
        handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s agente %(message)s"))
    logger.addHandler(handler)
    logger.propagate = False
    return logger
