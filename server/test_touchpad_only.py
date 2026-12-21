#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes da Fase 1 (modo so' touchpad) no servidor.

Cobre:
  - protocolo: tag de quadro do UAC (FRAME.ts) e round-trip;
  - agente: tag lido ANTES da captura, agente antigo manda 0 (sem tag);
  - SecureLink/SecureManager: captura devolve (JPEG, tag);
  - modo off: sem captura/encode/frames, SCREEN com codec off/video_off_ok,
    stats zerados, volta ao codec anterior sem reconectar;
  - contagem de sessoes de video: objetos de captura so' soltos no zero,
    sessao nova espera a limpeza terminar;
  - UAC no modo off: "Ver tela" (secure_view) envia so' quadros seguros com
    o tag do pedido; tag velho nao confere com o pedido novo; UAC acabou
    volta para off;
  - app antigo (sem secure_frame_tag) continua recebendo MSG_VIDEO legado.

Uso:  .venv\\Scripts\\python.exe test_touchpad_only.py
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import struct
import threading
import time
from types import SimpleNamespace

import numpy as np

import securelink
import server
from service import agent, config, desktop, framing, protocol

falhas = 0


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


class FakeConn:
    def __init__(self) -> None:
        self.enviados: list[tuple[int, bytes]] = []
        self.fila = 0

    async def send(self, mtype: int, payload: bytes = b"", *, drain: bool = True):
        self.enviados.append((mtype, payload))

    async def send_json(self, mtype: int, obj: dict, *, drain: bool = True):
        self.enviados.append((mtype, json.dumps(obj).encode()))

    def backlog(self) -> int:
        return self.fila

    def tipos(self) -> list[int]:
        return [t for t, _ in self.enviados]

    def jsons(self, mtype: int) -> list[dict]:
        return [json.loads(p) for t, p in self.enviados if t == mtype]


class FakeFiles:
    def pending_count(self, _ip: str) -> int:
        return 0


class FakeMouse:
    def __init__(self) -> None:
        self.calls: list[tuple[str, bool]] = []

    def button(self, btn: str, down: bool) -> None:
        self.calls.append((btn, down))


class FakeKeyboard:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def key_up(self, key: str) -> bool:
        self.calls.append(("up", key))
        return True


class FakeGrabber:
    def __init__(self) -> None:
        self.bbox = (0, 0, 1000, 500)
        self.captures = 0
        self.invalidated = 0
        self.feeder_stops = 0
        self.released = 0
        self.bumps = 0
        self.release_delay = 0.0
        self.release_started = 0.0

    async def capture(self, width: int, quality: int):
        self.captures += 1
        return b"\xff\xd8fake", True

    async def stop_feeder_now(self) -> None:
        self.feeder_stops += 1

    def invalidate_video(self) -> None:
        self.invalidated += 1

    async def release_capture_objects(self) -> None:
        self.release_started = time.monotonic()
        if self.release_delay:
            await asyncio.sleep(self.release_delay)
        self.released += 1

    def bump(self) -> None:
        self.bumps += 1


class FakeSecure:
    def __init__(self) -> None:
        self.active = False
        self.frames: list[tuple[bytes, int]] = []
        self.uac = {
            "token": "a" * 16,
            "can_decide": True,
            "program": "Teste",
            "pid": 1,
            "texts": [],
            "buttons": [],
            "approve": "Sim",
            "deny": "Nao",
            "expires_in": 60,
            "reason": "",
        }
        self.captures = 0
        self.invalidated = 0
        self.dropped = 0

    def video_active(self) -> bool:
        return self.active

    def snapshot(self) -> dict:
        return {"uac": self.active, "elevated": False, "secure": self.active}

    def uac_info(self, force: bool = False) -> dict:
        return dict(self.uac) if self.active else {}

    def input_allowed(self) -> bool:
        return False

    def capture(self, max_w: int, quality: int, fps: int = 8):
        self.captures += 1
        if not self.frames:
            return None
        if len(self.frames) > 1:
            return self.frames.pop(0)
        return self.frames[0]

    def invalidate(self) -> None:
        self.invalidated += 1


MON = {"left": 0, "top": 0, "width": 1600, "height": 900}


def make_server(grabber=None, secure=None) -> server.Server:
    """Server real sem __init__ (sem grabber/encoder de verdade)."""
    srv = object.__new__(server.Server)
    srv.grabber = grabber or FakeGrabber()
    srv.secure = secure
    srv.encoder = None
    srv.encoder_hevc = None
    srv.tls_enabled = False
    srv.dns_name = ""
    srv.wol_macs = []
    srv.files = FakeFiles()
    srv.mouse = FakeMouse()
    srv.keyboard = FakeKeyboard()
    srv._input_at = 0.0
    srv._secure_fail_at = 0.0
    srv._video_users = 0
    srv._video_release_task = None
    srv._warning = None
    srv._warning_seq = 0
    srv._warning_lock = threading.Lock()
    srv._cursor_norm = lambda bbox: (1, 2)  # type: ignore[method-assign]
    return srv


def make_session(**kw) -> server.Session:
    base = dict(
        name="celular",
        ip="127.0.0.1",
        fps=30,
        width=800,
        quality=70,
        monitor=0,
        monitors=[MON, MON],
    )
    base.update(kw)
    return server.Session(**base)


async def cancel(task: asyncio.Task) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, BaseException):
        await task


# ------------------------------------------------------------------ 1) tag UAC


def teste_protocolo_tag() -> None:
    print("1) protocolo: tag de quadro do UAC no campo ts do FRAME")
    t1 = protocol.uac_frame_tag("a" * 16)
    t2 = protocol.uac_frame_tag("b" * 16)
    check("tag deterministico e nao nulo", t1 != 0 and t1 == protocol.uac_frame_tag("a" * 16))
    check("tags diferentes para tokens diferentes", t1 != t2)
    check("token vazio = sem tag (0)", protocol.uac_frame_tag("") == 0)
    check("tag cabe em 64 bits", 0 < t1 < 2**64)
    cabecalho = protocol.frame_header(3, 2, 2, t1)
    quadro = protocol.parse_frame(cabecalho + bytes(range(16)))
    check("FRAME leva e devolve o tag", quadro["ts"] == t1 and quadro["seq"] == 3)


# ------------------------------------------------------------------ 2) agente


class FakeDesktopUac:
    def __init__(self, *, com_tag: bool = True) -> None:
        self.token = "a" * 16
        self.estado = {"name": "Winlogon", "secure": True, "uac": True, "elevated": False}
        self.eventos: list[str] = []
        self.com_tag = com_tag
        self.capturas = 0

    def state(self) -> dict:
        return dict(self.estado)

    def capture_tag(self) -> int:
        if not self.com_tag:
            raise AssertionError("nao deveria ser chamado")
        self.eventos.append("tag")
        return protocol.uac_frame_tag(self.token)

    def capture(self, max_width: int) -> tuple[bytes, int, int]:
        self.eventos.append("capture")
        self.capturas += 1
        return bytes(range(16)), 2, 2

    def inject(self, evento: dict) -> None:
        pass

    def uac_info(self) -> dict:
        return {"token": self.token, "can_decide": True}

    def uac_decide(self, token: str, approve: bool) -> dict:
        return {"ok": True}


def teste_agente_tag() -> None:
    print("2) agente: tag lido antes da captura; agente antigo manda 0")
    backend = FakeDesktopUac()
    sessao = agent.AgentSession(7, backend, config.ServiceConfig(enabled=True))  # type: ignore[arg-type]
    sessao.handle(framing.HELLO, protocol.hello(123, 7, "x" * 32))
    mtype, payload = sessao.handle(framing.CAPTURE, protocol.capture(640, 70, 8))
    quadro = protocol.parse_frame(payload) if mtype == framing.FRAME else None
    check(
        "CAPTURE leva o tag do pedido atual",
        quadro is not None
        and quadro["ts"] == protocol.uac_frame_tag("a" * 16)
        and quadro["data"] == bytes(range(16)),
    )
    check("tag e' lido ANTES da captura", backend.eventos == ["tag", "capture"])

    # Prompt troca entre o tag e a captura: o quadro sai com o tag velho
    # (sub-autoriza; nunca autoriza o pedido novo com a imagem do antigo).
    class TrocaNoMeio(FakeDesktopUac):
        def capture(self, max_width: int) -> tuple[bytes, int, int]:
            self.token = "b" * 16
            return super().capture(max_width)

    troca = TrocaNoMeio()
    s = agent.AgentSession(7, troca, config.ServiceConfig(enabled=True))  # type: ignore[arg-type]
    s.handle(framing.HELLO, protocol.hello(123, 7, "y" * 32))
    mtype, payload = s.handle(framing.CAPTURE, protocol.capture(640, 70, 8))
    q = protocol.parse_frame(payload) if mtype == framing.FRAME else None
    check(
        "tag velho nao confere com o token novo",
        q is not None
        and q["ts"] == protocol.uac_frame_tag("a" * 16)
        and q["ts"] != protocol.uac_frame_tag("b" * 16),
    )

    # Backend sem capture_tag (agente antigo): ts = 0 (sem tag).
    antigo = FakeDesktopUac()
    antigo.capture_tag = None  # type: ignore[assignment,method-assign]
    s2 = agent.AgentSession(7, antigo, config.ServiceConfig(enabled=True))  # type: ignore[arg-type]
    s2.handle(framing.HELLO, protocol.hello(123, 7, "z" * 32))
    mtype, payload = s2.handle(framing.CAPTURE, protocol.capture(640, 70, 8))
    q2 = protocol.parse_frame(payload) if mtype == framing.FRAME else None
    check("agente antigo/sem tag manda ts=0", q2 is not None and q2["ts"] == 0)


# ------------------------------------------- 2b) AgentDesktop.capture_tag


def teste_desktop_capture_tag() -> None:
    print("2b) AgentDesktop.capture_tag: mesmo token do uac_info e cache curto")
    agente = object.__new__(desktop.AgentDesktop)
    agente._uac_tag_cache = None
    lidas = {"n": 0}

    class Janela:
        title = "Controle de Conta de Usuario"
        lines = ["Programa: Teste"]
        buttons: list = []

    def ler(hwnd: int):
        lidas["n"] += 1
        return Janela()

    originais = (
        desktop.uia.read_window,
        desktop.uia.summarize,
        desktop.uia.token_for,
    )
    try:
        agente.state = lambda: {"uac": True, "pid": 42}  # type: ignore[method-assign]
        agente._uac_hwnd = lambda: 99  # type: ignore[method-assign]
        desktop.uia.read_window = ler  # type: ignore[assignment]
        desktop.uia.summarize = lambda *a: {  # type: ignore[assignment]
            "title": "T",
            "program": "P",
            "approve_name": "Sim",
            "deny_name": "Nao",
        }
        desktop.uia.token_for = lambda *a: "tok1234567890abcd"  # type: ignore[assignment]
        t1 = agente.capture_tag()
        t2 = agente.capture_tag()
        check(
            "tag vem do token do pedido",
            t1 == protocol.uac_frame_tag("tok1234567890abcd"),
        )
        check("cache evita reler a janela a cada quadro", t1 == t2 and lidas["n"] == 1)

        agente.state = lambda: {"uac": False, "pid": 42}  # type: ignore[method-assign]
        check("fora do UAC = sem tag", agente.capture_tag() == 0)

        agente.state = lambda: {"uac": True, "pid": 42}  # type: ignore[method-assign]
        agente._uac_tag_cache = None

        def falha(_hwnd: int):
            raise desktop.uia.UiaError("uia_falhou", "sem UIA")

        desktop.uia.read_window = falha  # type: ignore[assignment]
        esperado = hashlib.sha256(b"42|99|fallback").hexdigest()[:16]
        check(
            "falha de UIA usa o mesmo token de fallback do uac_info",
            agente.capture_tag() == protocol.uac_frame_tag(esperado),
        )
    finally:
        (
            desktop.uia.read_window,
            desktop.uia.summarize,
            desktop.uia.token_for,
        ) = originais


# ------------------------------------------------------- 3) SecureLink/Manager


def teste_securelink_tag() -> None:
    print("3) SecureLink/SecureManager devolvem (JPEG, tag)")
    tag = protocol.uac_frame_tag("a" * 16)

    class FakePipe:
        def __init__(self) -> None:
            self.enviadas: list[tuple[int, bytes]] = []
            self.resposta: tuple[int, bytes] = (0, b"")

        def send_message(self, mtype: int, payload: bytes) -> None:
            self.enviadas.append((mtype, payload))

        def recv_message(self, max_bytes: int = 0, timeout_ms: int = 0):
            return self.resposta

    pipe = FakePipe()
    bruto = bytes(range(16))
    pipe.resposta = (
        framing.FRAME,
        protocol.frame_header(1, 2, 2, tag) + bruto,
    )
    link = securelink.SecureLink(SimpleNamespace(conn=pipe), {})  # type: ignore[arg-type]
    jpeg, recebido = link.capture(640, 70, 8)
    check("captura devolve JPEG + tag", recebido == tag and jpeg[:2] == b"\xff\xd8")

    # FRAME com ts=0 (agente antigo) -> tag 0.
    pipe.resposta = (framing.FRAME, protocol.frame_header(2, 2, 2, 0) + bruto)
    _jpeg, recebido = link.capture(640, 70, 8)
    check("FRAME sem tag devolve 0", recebido == 0)

    # SecureManager repassa (JPEG, tag) e devolve None fora do UAC.
    mgr = object.__new__(securelink.SecureManager)
    mgr._lock = threading.RLock()
    mgr._io = threading.Lock()
    mgr._link = SimpleNamespace(capture=lambda *a, **k: (b"jpeg", tag))
    mgr._info = {"uac": True}
    check("SecureManager.capture devolve tupla", mgr.capture(640, 70, 8) == (b"jpeg", tag))
    mgr._info = {"uac": False}
    check("SecureManager.capture fora do UAC = None", mgr.capture(640, 70, 8) is None)


# ---------------------------------------------------- 4) modo off basico


async def teste_off_e_volta() -> None:
    print("4) modo so' touchpad: off sem capturar e volta ao codec anterior")
    grabber = FakeGrabber()
    srv = make_server(grabber)
    conn = FakeConn()
    sessao = make_session(video="jpeg", video_pref="jpeg", video_registered=True)
    srv._video_users = 1

    await srv.handle_input(conn, sessao, {"t": "r", "video": "off"})
    check(
        "video off guarda o codec anterior",
        sessao.video == "off" and sessao.video_pref == "jpeg",
    )
    check("sessao off nao conta como video ativo", srv._video_users == 0 and not sessao.video_registered)
    # Limpeza dos objetos de captura agendada quando o contador zera.
    tarefa = srv._video_release_task
    check("limpeza agendada no zero", tarefa is not None)
    if tarefa is not None:
        await tarefa
    await asyncio.sleep(0.02)
    screens = conn.jsons(server.MSG_SCREEN)
    check(
        "SCREEN confirma codec off e video_off_ok",
        bool(screens)
        and screens[-1]["codec"] == "off"
        and screens[-1]["video_off_ok"] is True
        and screens[-1]["encoder"] == "",
    )
    check(
        "feeder/encoder/captura liberados uma vez",
        grabber.feeder_stops == 1
        and grabber.invalidated == 1
        and grabber.released == 1,
    )

    stream_task = asyncio.create_task(srv.stream(conn, sessao))
    try:
        await asyncio.sleep(0.25)
        check("off nao captura nada", grabber.captures == 0)
        tipos = conn.tipos()
        check(
            "off nao manda VIDEO/VIDEO_H264/VIDEO_SECURE",
            server.MSG_VIDEO not in tipos
            and server.MSG_VIDEO_H264 not in tipos
            and server.MSG_VIDEO_SECURE not in tipos,
        )
        check("off avisa o estado do aviso (INFO)", server.MSG_INFO in tipos)
        stats = srv._stats_payload(conn, sessao, 1.0)
        check(
            "stats em off: fps/kbps zerados e codec off",
            stats["fps"] == 0.0
            and stats["kbps"] == 0.0
            and stats["codec"] == "off"
            and stats["enc"] == "",
        )

        # Volta ao codec anterior sem reconectar (mesma conexao/sessao).
        await srv.handle_input(conn, sessao, {"t": "r", "video": "jpeg"})
        check(
            "volta ao codec anterior sem reconectar",
            sessao.video == "jpeg" and sessao.video_registered and srv._video_users == 1,
        )
        check("volta invalida o encoder", grabber.invalidated == 2)
        await asyncio.sleep(0.02)
        screens = conn.jsons(server.MSG_SCREEN)
        check(
            "SCREEN volta com codec jpeg e video_off_ok",
            screens[-1]["codec"] == "jpeg" and screens[-1]["video_off_ok"] is True,
        )
        await asyncio.sleep(0.2)
        check("video volta a capturar na mesma sessao", grabber.captures > 0)
        check("voltou a mandar VIDEO", server.MSG_VIDEO in conn.tipos())
    finally:
        await cancel(stream_task)
        if srv._video_release_task is not None:
            await srv._video_release_task


async def teste_off_rapido() -> None:
    print("5) trocas rapidas liga/desliga (ultimo pedido vence)")
    grabber = FakeGrabber()
    srv = make_server(grabber)
    conn = FakeConn()
    sessao = make_session(video="jpeg", video_pref="jpeg", video_registered=True)
    srv._video_users = 1
    stream_task = asyncio.create_task(srv.stream(conn, sessao))
    try:
        for _ in range(20):
            await srv.handle_input(conn, sessao, {"t": "r", "video": "off"})
            await srv.handle_input(conn, sessao, {"t": "r", "video": "jpeg"})
        check(
            "apos 20 idas e voltas fica ligado e contado uma vez",
            sessao.video == "jpeg"
            and sessao.video_registered
            and srv._video_users == 1,
        )
        await srv.handle_input(conn, sessao, {"t": "r", "video": "off"})
        await asyncio.sleep(0.2)
        check(
            "ultimo pedido (off) vence",
            sessao.video == "off" and srv._video_users == 0,
        )
        capturas = grabber.captures
        await asyncio.sleep(0.2)
        check("depois de off nao captura mais", grabber.captures == capturas)
        check(
            "SCREEN final confirma off",
            conn.jsons(server.MSG_SCREEN)[-1]["codec"] == "off",
        )
    finally:
        await cancel(stream_task)
        if srv._video_release_task is not None:
            await srv._video_release_task


# ------------------------------------------- 6) contagem e portao de liberacao


async def teste_contagem_e_portao() -> None:
    print("6) objetos de captura so' no zero; sessao nova espera a limpeza")
    grabber = FakeGrabber()
    srv = make_server(grabber)
    conn = FakeConn()
    a = make_session(video="jpeg", video_pref="jpeg")
    b = make_session(video="jpeg", video_pref="jpeg")
    await srv._session_video_on(a)
    await srv._session_video_on(b)
    check("duas sessoes de video contam", srv._video_users == 2)

    await srv.handle_input(conn, a, {"t": "r", "video": "off"})
    check(
        "com outra sessao usando video, nada e' liberado",
        srv._video_users == 1
        and srv._video_release_task is None
        and grabber.invalidated == 0
        and grabber.released == 0,
    )
    await srv.handle_input(conn, b, {"t": "r", "video": "off"})
    check("no zero agenda a limpeza", srv._video_users == 0 and srv._video_release_task is not None)
    if srv._video_release_task is not None:
        await srv._video_release_task
    check(
        "no zero libera feeder/encoder/objetos",
        grabber.feeder_stops == 1
        and grabber.invalidated == 1
        and grabber.released == 1,
    )

    # Nova sessao espera a limpeza pendente antes de voltar a capturar.
    grabber.release_delay = 0.15
    srv._video_release_task = asyncio.create_task(srv._release_video_resources())
    c = make_session(video="off", video_pref="jpeg", video_registered=False)
    tarefa = asyncio.create_task(srv.handle_input(conn, c, {"t": "r", "video": "jpeg"}))
    await asyncio.sleep(0.05)
    check(
        "sessao nova espera a limpeza antes de ligar o video",
        not tarefa.done()
        and c.video == "off"
        and not c.video_registered
        and srv._video_users == 1,
    )
    await tarefa
    check(
        "depois da limpeza liga o video e conta",
        c.video == "jpeg" and c.video_registered and srv._video_users == 1,
    )
    check("limpeza terminou antes de religar", grabber.released == 2)
    await srv._session_video_off(c)
    if srv._video_release_task is not None:
        await srv._video_release_task


# ------------------------------------------------- 7) H.264: off encerra feeder


class FakeGrabberH264(server.Grabber):
    def __init__(self) -> None:
        super().__init__(use_gpu=False)
        self.capturas = 0

    def _acquire(self, heartbeat: bool = False, feeder: bool = False):
        self.capturas += 1
        self.last_capture_ms = 1.0
        arr = np.zeros((18, 32, 3), dtype=np.uint8)
        self._last_arr = arr
        self._last_is_bgr = True
        return arr, True, True

    def _release_capture_objects(self, gen: int | None = None) -> None:
        pass


async def teste_h264_off() -> None:
    print("7) H.264: off encerra a captura na hora e volta sem reconectar")
    g = FakeGrabberH264()
    g.h264_name = "h264_qsv"
    srv = make_server(g)
    srv.encoder = "h264_qsv"

    async def fake_encode(
        raw, width, fps, bitrate, force_key, low_latency=False, codec="h264"
    ):
        pacote = b"\x00\x00\x00\x01\x65fake" if force_key else b"\x00\x00\x00\x01\x41p"
        return server.VideoChunk([pacote], None, bool(force_key), 32, 18, 1.0)

    g.encode_h264_frame = fake_encode  # type: ignore[method-assign]
    conn = FakeConn()
    sessao = make_session(
        video="h264",
        video_pref="h264",
        video_offers=("h264",),
        width=32,
        fps=30,
        bitrate=1_000_000,
        monitors=[{"left": 0, "top": 0, "width": 32, "height": 18}],
    )
    await srv._session_video_on(sessao)
    stream_task = asyncio.create_task(srv.stream(conn, sessao))
    try:
        await asyncio.sleep(0.3)
        check("H.264 rodando manda VIDEO_H264", server.MSG_VIDEO_H264 in conn.tipos())
        await srv.handle_input(conn, sessao, {"t": "r", "video": "off"})
        await asyncio.sleep(0.3)
        check("off encerra o feeder H.264", g._feeder is None)
        check(
            "SCREEN confirma off",
            conn.jsons(server.MSG_SCREEN)[-1]["codec"] == "off",
        )
        h264_antes = conn.tipos().count(server.MSG_VIDEO_H264)
        capturas_antes = g.capturas
        await asyncio.sleep(0.25)
        check(
            "em off nao manda mais H.264 nem captura",
            conn.tipos().count(server.MSG_VIDEO_H264) == h264_antes
            and g.capturas == capturas_antes,
        )
        stats = srv._stats_payload(conn, sessao, 1.0)
        check("stats off no H.264", stats["fps"] == 0.0 and stats["kbps"] == 0.0 and stats["codec"] == "off")

        await srv.handle_input(conn, sessao, {"t": "r", "video": "h264"})
        await asyncio.sleep(0.4)
        check(
            "volta ao H.264 na mesma conexao",
            sessao.video == "h264"
            and g._feeder is not None
            and g._feeder.is_alive()
            and conn.tipos().count(server.MSG_VIDEO_H264) > h264_antes,
        )
    finally:
        await cancel(stream_task)
        await g.stop_feeder_now()
        if srv._video_release_task is not None:
            await srv._video_release_task
        g.close()


# ------------------------------------------------------- 8) UAC no modo off


async def teste_uac_view_secure() -> None:
    print("8) UAC no modo off: Ver tela envia so' quadros seguros com tag")
    grabber = FakeGrabber()
    seguro = FakeSecure()
    srv = make_server(grabber, secure=seguro)
    conn = FakeConn()
    sessao = make_session(
        video="off", video_pref="jpeg", video_registered=False, secure_tag=True
    )
    token_velho = "a" * 16
    token_novo = "b" * 16
    tag_velho = protocol.uac_frame_tag(token_velho)
    tag_novo = protocol.uac_frame_tag(token_novo)
    seguro.frames = [(b"\xff\xd8old", tag_velho), (b"\xff\xd8new", tag_novo)]
    seguro.uac["token"] = token_novo
    seguro.active = True
    srv._warning = "secure_desktop"
    srv._warning_seq = 1

    stream_task = asyncio.create_task(srv.stream(conn, sessao))
    try:
        await asyncio.sleep(0.25)
        check("off com UAC nao captura o desktop normal", grabber.captures == 0)
        check("off sem Ver tela nao pede quadro seguro", seguro.captures == 0)
        avisos = [j for j in conn.jsons(server.MSG_INFO) if "uac_req" in j]
        check(
            "aviso do UAC chega com uac_req",
            bool(avisos) and avisos[-1]["uac_req"]["token"] == token_novo,
        )
        check(
            "sem Ver tela nao manda quadro nenhum",
            server.MSG_VIDEO not in conn.tipos()
            and server.MSG_VIDEO_SECURE not in conn.tipos(),
        )

        await srv.handle_input(conn, sessao, {"t": "r", "view_secure": True})
        await asyncio.sleep(0.25)
        check("Ver tela nao liga o video normal", grabber.captures == 0)
        seguros = [p for t, p in conn.enviados if t == server.MSG_VIDEO_SECURE]
        check("quadros seguros chegam em MSG_VIDEO_SECURE", len(seguros) >= 2)
        if len(seguros) >= 2:
            nx, ny, t0 = struct.unpack(">HHQ", seguros[0][:12])
            _nx2, _ny2, t1 = struct.unpack(">HHQ", seguros[1][:12])
            check(
                "cada quadro leva o tag do seu pedido",
                t0 == tag_velho and t1 == tag_novo and seguros[0][12:] == b"\xff\xd8old",
            )
            check(
                "quadro do pedido antigo NAO confere com o token atual",
                t0 != protocol.uac_frame_tag(token_novo)
                and t1 == protocol.uac_frame_tag(token_novo),
            )
            check("cursor vai no cabecalho do quadro seguro", (nx, ny) == (1, 2))
        check(
            "nada de MSG_VIDEO normal no modo off",
            server.MSG_VIDEO not in conn.tipos(),
        )
        stats = srv._stats_payload(conn, sessao, 1.0)
        check(
            "Ver tela nao conta como video nas stats",
            stats["fps"] == 0.0 and stats["kbps"] == 0.0 and stats["codec"] == "off",
        )

        # Desligar "Ver tela" volta para off e para de pedir quadros.
        await srv.handle_input(conn, sessao, {"t": "r", "view_secure": False})
        await asyncio.sleep(0.15)
        capturas = seguro.captures
        await asyncio.sleep(0.2)
        check(
            "view_secure=false volta para off e nao captura mais",
            not sessao.secure_view and seguro.captures == capturas,
        )
        check("continua sem capturar o desktop normal", grabber.captures == 0)

        # UAC termina com "Ver tela" ligado: limpa o pedido e nao cai no
        # desktop normal.
        await srv.handle_input(conn, sessao, {"t": "r", "view_secure": True})
        await asyncio.sleep(0.15)
        seguro.active = False
        srv._warning = None
        srv._warning_seq += 1
        await asyncio.sleep(0.25)
        check("fim do UAC limpa secure_view", not sessao.secure_view)
        check("fim do UAC nao liga video normal", grabber.captures == 0)
        check("sessao continua em off", sessao.video == "off")
    finally:
        await cancel(stream_task)


async def teste_app_antigo_legado() -> None:
    print("9) app antigo (sem secure_frame_tag) recebe MSG_VIDEO legado")
    grabber = FakeGrabber()
    seguro = FakeSecure()
    srv = make_server(grabber, secure=seguro)
    conn = FakeConn()
    sessao = make_session(video="jpeg", video_pref="jpeg", secure_tag=False)
    srv._video_users = 1
    sessao.video_registered = True
    seguro.frames = [(b"\xff\xd8legado", protocol.uac_frame_tag("a" * 16))]
    seguro.active = True
    srv._warning = "secure_desktop"
    srv._warning_seq = 1
    stream_task = asyncio.create_task(srv.stream(conn, sessao))
    try:
        await asyncio.sleep(0.25)
        videos = [p for t, p in conn.enviados if t == server.MSG_VIDEO]
        check("app antigo recebe MSG_VIDEO normal no UAC", bool(videos) and videos[-1][4:] == b"\xff\xd8legado")
        check(
            "app antigo nao recebe MSG_VIDEO_SECURE",
            server.MSG_VIDEO_SECURE not in conn.tipos(),
        )
        check("app antigo nao captura desktop normal no UAC", grabber.captures == 0)
    finally:
        await cancel(stream_task)


# ---------------------------------------------- 10) rel/watchdog no modo off


async def teste_rel_no_off() -> None:
    print("10) modo off: rel/watchdog continuam soltando entradas presas")
    grabber = FakeGrabber()
    srv = make_server(grabber)
    conn = FakeConn()
    sessao = make_session(video="off", video_pref="jpeg")
    sessao.held_keys = {"w"}
    sessao.held_buttons = {"left"}
    await srv.handle_input(conn, sessao, {"t": "rel"})
    check(
        "rel solta tecla e botao no modo off",
        ("up", "w") in srv.keyboard.calls
        and ("left", False) in srv.mouse.calls
        and not sessao.held_keys
        and not sessao.held_buttons,
    )
    check("rel nao mexe no video off", sessao.video == "off" and srv._video_users == 0)


def main() -> int:
    teste_protocolo_tag()
    teste_agente_tag()
    teste_desktop_capture_tag()
    teste_securelink_tag()
    asyncio.run(teste_off_e_volta())
    asyncio.run(teste_off_rapido())
    asyncio.run(teste_contagem_e_portao())
    asyncio.run(teste_h264_off())
    asyncio.run(teste_uac_view_secure())
    asyncio.run(teste_app_antigo_legado())
    asyncio.run(teste_rel_no_off())
    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes do modo so' touchpad passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
