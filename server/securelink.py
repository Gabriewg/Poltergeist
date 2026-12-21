# SPDX-License-Identifier: AGPL-3.0-or-later
"""Ponte do servidor (sem privilegio) para o broker/agente do servico.

So' e' usada quando o desktop de entrada muda para o UAC ou quando a janela em
primeiro plano e' elevada. Fora desses casos o caminho antigo (captura local +
SendInput) continua exatamente igual.

O servidor nao confia no pipe: o cliente do servico confere que o outro lado e'
`SYSTEM`, mora em `%ProgramFiles%\\Poltergeist` e, se houver manifesto, tem o
hash esperado. Tudo roda em uma thread/`asyncio.to_thread`, para nao bloquear o
loop de video.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

import numpy as np

try:
    import cv2
except ImportError:  # pragma: no cover - fallback
    cv2 = None

from PIL import Image

from service import client as service_client
from service import framing, identity, protocol

PIPE_NAME = "poltergeist-broker-v1"
INSTALL_DIR_ENV = "POLTERGEIST_INSTALL_DIR"
DEFAULT_INSTALL_DIR = r"C:\Program Files\Poltergeist"
SERVICE_EXE = "PoltergeistService.exe"
# Tempo maximo esperando o lock do link. O fechamento do link (fim do UAC)
# pode demorar; sem esse limite o laco de video ficava preso nele.
SECURE_IO_TIMEOUT = 3.0


class SecureError(RuntimeError):
    """Falha ao falar com o broker/agente ou quadro invalido."""


def install_dir() -> str:
    return os.environ.get(INSTALL_DIR_ENV) or DEFAULT_INSTALL_DIR


def _manifest_hash(install: str) -> str | None:
    from service import broker

    return broker.read_manifest_hash(install, SERVICE_EXE)


def service_installed() -> bool:
    from service import winsvc

    try:
        return winsvc.service_status() == "running"
    except OSError:
        return False


def encode_jpeg(raw: bytes, width: int, height: int, quality: int) -> bytes:
    """Codifica BGRA cru em JPEG (o agente nao carrega codec de imagem)."""
    esperado = width * height * 4
    if len(raw) != esperado:
        raise SecureError(f"quadro com tamanho inesperado: {len(raw)} != {esperado}")
    if cv2 is not None:
        arr = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 4)
        bgr = cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR)
        ok, buf = cv2.imencode(
            ".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), int(max(20, min(95, quality)))]
        )
        if not ok:
            raise SecureError("falha ao codificar JPEG")
        return buf.tobytes()
    imagem = Image.frombytes("RGB", (width, height), raw, "BGRX")
    from io import BytesIO

    out = BytesIO()
    imagem.save(out, format="JPEG", quality=int(max(20, min(95, quality))))
    return out.getvalue()


class SecureLink:
    """Uma conexao handshake com o broker (que repassa ao agente)."""

    def __init__(self, conn: service_client.BrokerClient, caps: dict[str, Any]) -> None:
        self.conn = conn
        self.caps = caps
        self._lock = threading.Lock()

    @classmethod
    def connect(cls, *, timeout_ms: int = 5000) -> "SecureLink":
        pasta = install_dir()
        cliente = service_client.BrokerClient.connect(
            pipe_name=PIPE_NAME,
            allowed_dir=pasta,
            allowed_name=SERVICE_EXE,
            expected_sha256=_manifest_hash(pasta),
            timeout_ms=timeout_ms,
        )
        try:
            sessao = identity.process_session(os.getpid())
            dados = cliente.hello(os.getpid(), sessao, os.urandom(16).hex())
            return cls(cliente, dict(dados.get("caps") or {}))
        except BaseException:
            cliente.close()
            raise

    def desktop(self) -> dict[str, Any]:
        with self._lock:
            self.conn.conn.send_message(framing.DESKTOP, b"{}")
            # O primeiro pedido pode esperar o servico criar o agente.
            mtype, payload = self.conn.conn.recv_message(timeout_ms=20000)
        if mtype == framing.ERROR:
            raise SecureError(protocol.parse_error(payload)["msg"])
        if mtype != framing.DESKTOP_INFO:
            raise SecureError(f"resposta inesperada do DESKTOP: {mtype:#x}")
        return protocol.parse_desktop_info(payload)

    def capture(self, max_w: int, quality: int, fps: int = 8) -> tuple[bytes, int]:
        """Pede um quadro e devolve (JPEG, tag do pedido de UAC).

        `tag` vem do campo `ts` do FRAME (0 = agente antigo/sem tag). O
        servidor repassa o tag ao app; so' um quadro com o tag do pedido
        atual habilita "Aprovar".
        """
        with self._lock:
            self.conn.conn.send_message(
                framing.CAPTURE, protocol.capture(max_w, quality, fps)
            )
            mtype, payload = self.conn.conn.recv_message(
                max_bytes=framing.MAX_FRAME, timeout_ms=10000
            )
        if mtype == framing.ERROR:
            raise SecureError(protocol.parse_error(payload)["msg"])
        if mtype != framing.FRAME:
            raise SecureError(f"resposta inesperada do CAPTURE: {mtype:#x}")
        quadro = protocol.parse_frame(payload)
        jpeg = encode_jpeg(quadro["data"], quadro["w"], quadro["h"], quality)
        return jpeg, int(quadro["ts"])

    def input(self, evento: dict[str, Any]) -> None:
        with self._lock:
            self.conn.conn.send_message(
                framing.INPUT,
                protocol.input_event(evento),
            )
            mtype, payload = self.conn.conn.recv_message(timeout_ms=5000)
        if mtype == framing.ERROR:
            raise SecureError(protocol.parse_error(payload)["msg"])
        if mtype != framing.INPUT_ACK:
            raise SecureError(f"resposta inesperada do INPUT: {mtype:#x}")
        if not protocol.parse_input_ack(payload)["ok"]:
            raise SecureError("entrada recusada pelo agente")

    def uac_info(self) -> dict[str, Any]:
        """Le programa/editor/botoes do `consent.exe` pelo agente."""
        with self._lock:
            self.conn.conn.send_message(framing.UAC_INFO, b"{}")
            mtype, payload = self.conn.conn.recv_message(timeout_ms=8000)
        if mtype == framing.ERROR:
            raise SecureError(protocol.parse_error(payload)["msg"])
        if mtype != framing.UAC_INFO:
            raise SecureError(f"resposta inesperada do UAC_INFO: {mtype:#x}")
        return protocol.parse_uac_info(payload)

    def uac_decide(self, token: str, approve: bool) -> dict[str, Any]:
        """Pede ao agente para invocar Sim/Nao no prompt atual."""
        with self._lock:
            self.conn.conn.send_message(
                framing.UAC_DECIDE, protocol.uac_decide(approve, token)
            )
            mtype, payload = self.conn.conn.recv_message(timeout_ms=8000)
        if mtype == framing.ERROR:
            raise SecureError(protocol.parse_error(payload)["msg"])
        if mtype != framing.UAC_RESULT:
            raise SecureError(f"resposta inesperada do UAC_DECIDE: {mtype:#x}")
        return protocol.parse_uac_result(payload)

    def close(self) -> None:
        try:
            with self._lock:
                self.conn.conn.send_message(framing.STOP, b"{}")
        except Exception:
            pass
        self.conn.close()


class SecureManager:
    """Estado do caminho privilegiado, dirigido pelo aviso de tela protegida."""

    def __init__(
        self,
        log: logging.Logger | None = None,
        *,
        on_update=None,
    ) -> None:
        self.log = log or logging.getLogger("poltergeist")
        self._lock = threading.RLock()
        self._io = threading.Lock()
        self._link: SecureLink | None = None
        self._info: dict[str, Any] | None = None
        self._caps: dict[str, Any] = {}
        self._wanted: str | None = None
        self._worker: threading.Thread | None = None
        self._on_update = on_update
        self._installed_at = 0.0
        self._installed = False
        self._installed_busy = False
        # Capacidades do servico (interruptores) fora de uma tela protegida.
        # O CAPS nao cria agente; e' so' uma consulta ao broker.
        self._caps_live: dict[str, Any] = {}
        self._caps_at = 0.0
        self._caps_ttl = 10.0
        # Detalhes do UAC (UI Automation): cache curto para o aviso INFO e os
        # pedidos de atualizacao do app nao lerem a arvore a cada quadro.
        self._uac: dict[str, Any] = {}
        self._uac_at = 0.0
        self._uac_ttl = 0.75

    # ---------------------------------------------------------- estado

    def installed(self) -> bool:
        """O servico esta' rodando? Nunca consulta o SCM dentro do loop.

        A consulta ao SCM pode demorar e era feita segurando o lock lido pelo
        laco de video. Aqui ela roda em uma thread e o valor anterior continua
        valendo ate' a resposta chegar.
        """
        agora = time.monotonic()
        if agora - self._installed_at >= 5.0 and not self._installed_busy:
            self._installed_busy = True
            threading.Thread(
                target=self._refresh_installed, name="secure-installed", daemon=True
            ).start()
        return self._installed

    def _refresh_installed(self) -> None:
        try:
            valor = service_installed()
        except Exception:  # noqa: BLE001 - SCM indisponivel = desligado
            valor = False
        with self._lock:
            self._installed = valor
            self._installed_at = time.monotonic()
            self._installed_busy = False

    def update(self, kind: str | None) -> None:
        """Chamado quando o aviso global muda (thread do monitor)."""
        link = None
        iniciar: threading.Thread | None = None
        with self._lock:
            self._wanted = kind
            if kind is None:
                link = self._take_link_locked()
            elif self._worker is None or not self._worker.is_alive():
                iniciar = threading.Thread(
                    target=self._run, name="secure-link", daemon=True
                )
                self._worker = iniciar
        self._drop_link(link)
        if iniciar is not None:
            iniciar.start()

    def _run(self) -> None:
        try:
            for tentativa in range(4):
                with self._lock:
                    kind = self._wanted
                if kind is None:
                    return
                try:
                    link = self._ensure_link()
                    info = link.desktop()
                    with self._lock:
                        if self._wanted != kind:
                            continue
                        self._info = info
                    self._notify()
                    self.log.info(
                        "desktop seguro: name=%s uac=%s elevated=%s",
                        info.get("name"),
                        info.get("uac"),
                        info.get("elevated"),
                    )
                    return
                except Exception as exc:  # noqa: BLE001
                    self.log.info("servico de tela segura indisponivel: %s", exc)
                    with self._lock:
                        link = self._take_link_locked()
                    self._drop_link(link)
                    self._notify()
                    time.sleep(0.4 * (tentativa + 1))
        finally:
            with self._lock:
                if self._worker is threading.current_thread():
                    self._worker = None

    def _ensure_link(self) -> SecureLink:
        with self._lock:
            if self._link is not None:
                return self._link
        link = SecureLink.connect()
        with self._lock:
            if self._wanted is None:
                link.close()
                raise SecureError("aviso cancelado")
            self._link = link
            self._caps = dict(link.caps)
            self._caps_live = dict(link.caps)
            self._caps_at = time.monotonic()
        return link

    def _take_link_locked(self) -> SecureLink | None:
        link, self._link = self._link, None
        self._info = None
        self._caps = {}
        self._uac = {}
        self._uac_at = 0.0
        return link

    def _drop_link(self, link: SecureLink | None) -> None:
        """Fecha o link fora do lock (o STOP pode esperar um CAPTURE em voo)."""
        if link is None:
            return
        if self._io.acquire(timeout=SECURE_IO_TIMEOUT):
            try:
                link.close()
            finally:
                self._io.release()
        else:
            # Um CAPTURE preso segura o lock: nao trava quem pediu o descarte
            # (o aviso de tela normalizada, por exemplo). O link sera' fechado
            # quando o recv estourar o proprio timeout.
            self.log.info("link da tela segura ocupado; descartando sem STOP")
        self._notify()

    def _notify(self) -> None:
        cb = self._on_update
        if cb is None:
            return
        try:
            cb()
        except Exception:  # noqa: BLE001
            pass

    def invalidate(self) -> None:
        """Descarta o link atual (falha de I/O) e tenta reconectar."""
        link = None
        iniciar: threading.Thread | None = None
        with self._lock:
            link = self._take_link_locked()
            if self._wanted is not None and (
                self._worker is None or not self._worker.is_alive()
            ):
                iniciar = threading.Thread(
                    target=self._run, name="secure-link", daemon=True
                )
                self._worker = iniciar
        self._drop_link(link)
        if iniciar is not None:
            iniciar.start()

    def snapshot(self) -> dict[str, Any] | None:
        # Leitura sem lock: o loop de video chama isto a cada quadro e um
        # worker segurando `_lock` (consulta ao SCM, por exemplo) nao pode
        # congelar o servidor inteiro.
        info = self._info
        return dict(info) if info else None

    def caps(self) -> dict[str, Any]:
        return dict(self._caps)

    def caps_cached(self) -> dict[str, Any]:
        """Capacidades conhecidas, sem falar com o broker (para o loop)."""
        return dict(self._caps or self._caps_live)

    def refresh_caps(
        self, *, timeout_ms: int = 200, force: bool = False
    ) -> dict[str, Any]:
        """Le os interruptores do broker sem criar agente.

        Com um link ativo, o pipe do broker esta' ocupado: usa as capacidades
        do proprio HELLO. Fora dele, consulta o CAPS (cache de 10 s) para o app
        saber, na tela inicial, se a aprovacao de UAC esta' ligada.
        """
        with self._lock:
            if self._link is not None and self._caps:
                return dict(self._caps)
            if not force and time.monotonic() - self._caps_at < self._caps_ttl:
                return dict(self._caps_live)
        caps: dict[str, Any] = {}
        pasta = install_dir()
        try:
            sessao = identity.process_session(os.getpid())
            cliente = service_client.BrokerClient.connect(
                pipe_name=PIPE_NAME,
                allowed_dir=pasta,
                allowed_name=SERVICE_EXE,
                expected_sha256=_manifest_hash(pasta),
                timeout_ms=max(1, timeout_ms),
            )
            try:
                cliente.hello(os.getpid(), sessao, os.urandom(16).hex())
                cliente.conn.send_message(framing.CAPS, b"{}")
                mtype, payload = cliente.conn.recv_message(timeout_ms=1500)
                if mtype == framing.CAPS:
                    caps = protocol.parse_caps(payload)
            finally:
                cliente.close()
        except Exception as exc:  # noqa: BLE001 - modo desligado e' o normal
            self.log.debug("capacidades do servico indisponiveis: %s", exc)
        with self._lock:
            self._caps_live = caps
            self._caps_at = time.monotonic()
        return dict(caps)

    # ---------------------------------------------------------- uso

    def video_active(self) -> bool:
        link = self._link
        info = self._info
        return bool(link is not None and info and info.get("uac"))

    def input_allowed(self) -> bool:
        link = self._link
        info = self._info
        if link is None or not info:
            return False
        caps = self._caps
        if info.get("uac"):
            return bool(caps.get("uac"))
        if info.get("elevated"):
            return bool(caps.get("elevated"))
        return False

    def uac_info(self, *, force: bool = False) -> dict[str, Any]:
        """Detalhes do UAC (programa/editor/botoes) ou `{}` fora do UAC.

        Chamado pela thread do video/aviso; usa o mesmo lock de I/O do link para
        nao intercalar com um CAPTURE em voo. O cache curto evita reler a arvore
        do Windows quando o app pede atualizacao logo depois do aviso.
        """
        with self._lock:
            link = self._link
            if link is None:
                return {}
            agora = time.monotonic()
            if not force and self._uac and agora - self._uac_at < self._uac_ttl:
                return dict(self._uac)
        # Sem gate no `_info`: o agente confirma o `consent.exe` sozinho e
        # responde `not_uac` fora dele. O snapshot do desktop pode estar
        # atrasado bem na troca para a tela segura, e era isso que deixava o
        # app sem o cartao (aviso com `uac` falso e sem `uac_req`).
        if not self._io.acquire(timeout=SECURE_IO_TIMEOUT):
            return {}
        try:
            dados = link.uac_info()
        finally:
            self._io.release()
        with self._lock:
            if dados:
                self._uac = dict(dados)
                self._uac_at = time.monotonic()
        return dados

    def uac_decide(self, token: str, approve: bool) -> dict[str, Any]:
        """Envia a decisao do app ao agente; devolve o resultado para o app."""
        with self._lock:
            link = self._link
            permitido = self.input_allowed()
            info = dict(self._info or {})
        if link is None or not permitido or not info.get("uac"):
            return {
                "ok": False,
                "code": "denied",
                "msg": "aprovacao remota indisponivel neste UAC",
            }
        try:
            if not self._io.acquire(timeout=SECURE_IO_TIMEOUT):
                return {
                    "ok": False,
                    "code": "busy",
                    "msg": "link da tela segura ocupado; tente de novo",
                }
            try:
                resultado = link.uac_decide(token, bool(approve))
            finally:
                self._io.release()
        except Exception as exc:  # noqa: BLE001 - erro do link vira resposta
            self.invalidate()
            return {"ok": False, "code": "link", "msg": str(exc)[:200]}
        with self._lock:
            self._uac = {}
            self._uac_at = 0.0
        return dict(resultado)

    def capture(
        self, max_w: int, quality: int, fps: int = 8
    ) -> tuple[bytes, int] | None:
        with self._lock:
            link = self._link
            info = self._info
        if link is None or not info or not info.get("uac"):
            return None
        # O link pode estar sendo fechado por outra thread (fim do UAC). Sem
        # limite, o laco de video ficava preso para sempre esperando este lock
        # e a tela congelava ate' reiniciar o servidor.
        if not self._io.acquire(timeout=SECURE_IO_TIMEOUT):
            return None
        try:
            return link.capture(max_w, quality, fps)
        finally:
            self._io.release()

    def input(self, evento: dict[str, Any], bbox: tuple[int, int, int, int]) -> None:
        with self._lock:
            link = self._link
            permitido = self.input_allowed()
        if link is None or not permitido:
            raise SecureError("entrada nao permitida")
        evento = dict(evento)
        evento["bbox"] = list(bbox)
        if not self._io.acquire(timeout=SECURE_IO_TIMEOUT):
            raise SecureError("link da tela segura ocupado")
        try:
            link.input(evento)
        finally:
            self._io.release()

    def close(self) -> None:
        link = None
        with self._lock:
            self._wanted = None
            link = self._take_link_locked()
        self._drop_link(link)
