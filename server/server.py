#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Servidor de controle remoto local (estilo AnyDesk) para Windows.

- Captura a tela e envia JPEG via TCP (funciona em Wi-Fi ou por USB com adb reverse)
- Recebe toques/teclas do celular e injeta no Windows com SendInput
- Responde a descoberta por UDP para o app achar o PC sozinho na rede

Dois motores de captura:
  * DXGI Desktop Duplication (dxcam) - rapido, usa a GPU; so envia quando a tela muda
  * GDI/BitBlt (mss)                 - fallback universal

Protocolo (os dois sentidos): [4 bytes tamanho][1 byte tipo][payload]
  0x01 VIDEO    : 2 bytes cursorX + 2 bytes cursorY (0..65535) + JPEG
  0x02 SCREEN   : JSON com resolucao/tela/monitores
  0x03 CURSOR   : 2 bytes X + 2 bytes Y (atualizacao barata do cursor)
  0x10 HELLO    : JSON do app: nome/tela + "mac" (HMAC-SHA256 do nonce)
  0x11 INPUT    : JSON com evento de mouse/teclado
  0x12 INFO     : JSON {"warn":"secure_desktop"|"admin_window","on":bool}
                  (aviso nao fatal; {"error":...} continua sendo fatal)
  0x13 PING     : JSON {"ts": ...}   (cliente -> servidor)
  0x14 PONG     : JSON {"ts": ...}   (servidor -> cliente)
  0x15 CHALLENGE: JSON {"nonce","salt","iter","kdf"} enviado antes do HELLO
  0x16 PAIR_OK  : JSON {"id","key","name"} apos pareamento por QR (so uma vez)
  0x17 VIDEO_H264: 2 bytes cursorX + 2 bytes cursorY + 1 byte flags + Annex-B
                  (o mesmo tipo carrega H.264 ou HEVC; o codec vem do SCREEN
                  e do marcador opcional no VIDEO_CFG)
  0x18 VIDEO_CFG : 2 bytes largura + 2 bytes altura + CSD (Annex-B);
                  H.264: SPS+PPS (formato historico, sem marcador);
                  HEVC : byte 0x01 + VPS+SPS+PPS (so' para apps que anunciam
                  "hevc" no HELLO; apps antigos nunca recebem)
  0x19 FILE_READY: JSON do canal de arquivos (limite, chunk, pasta de destino)
  0x1A CLIP     : JSON {"text":...} nos dois sentidos; {"pull":true} pede ao PC;
                  {"auto":bool} liga/desliga a sincronizacao automatica
  0x1B UAC      : JSON do PC com os dados do consent.exe (programa, editor e
                  botoes) e do app com {"t":"decide","approve":bool,"token":...}
  0x1C AUDIO    : pacote Opus mono/estéreo (48 kHz, 20 ms) do som do PC
  0x1D AUDIO_CFG: JSON {"ok":bool,"rate":48000,"ch":2,"codec":"opus"} e erros
  0x1E STATS    : JSON periodico (1 s) com fps, kbps, encode/captura, fila, RTT
  0x1F INPUT_ACK: JSON {"ts":...} eco do timestamp de um evento discreto
  0x20..0x28    : arquivos (OFFER/ACCEPT/DATA/ACK/END/RESULT/CANCEL/AVAILABLE)
  0x30..0x32    : reservados para navegar pastas do PC (v2, opt-in)

Arquivos usam uma SEGUNDA conexao TLS na mesma porta: o HELLO leva
"purpose":"files" e o servidor atende o canal sem criar sessao de video. Assim
o backlog e o controle de fluxo do video nunca sao afetados. App antigo e
servidor antigo continuam exatamente como antes.

Quando o app anuncia "h264" no HELLO e ha encoder disponivel, o video sai em
H.264 (0x17/0x18) em vez de JPEG (0x01) -- o padrao, com encoder por hardware
quando houver. HEVC e' opcional ("economia de dados"): so' e' escolhido quando
o app pede no HELLO (`data_saver`) ou em `{"t":"r","video":"hevc"}`, o aparelho
anuncia "hevc" e a maquina tem encoder HEVC por hardware. Falha do HEVC cai
automaticamente para H.264 e depois JPEG; `--video hevc` forca a preferencia
no servidor. App antigo, servidor sem PyAV ou encoder indisponivel continuam
em JPEG, sem mudanca de comportamento.

O PIN nunca trafega: o servidor manda um nonce novo a cada conexao e o app
responde com HMAC-SHA256(chave_derivada_do_PIN, nonce). O pin.txt guarda apenas
o resultado da KDF (PBKDF2-HMAC-SHA256 com salt).

O pareamento por QR usa um token de uso unico (2 a 5 minutos). O app prova que
tem o token com HMAC-SHA256(token, nonce) e recebe do servidor uma chave
exclusiva do aparelho; nas conexoes seguintes ele autentica com essa chave, sem
precisar do PIN.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import io
import ipaddress
import json
import logging
import math
import os
import socket
import struct
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

import mss
import numpy as np

try:
    import cv2
except ImportError:  # pragma: no cover - fallback
    cv2 = None

try:
    import dxcam
except Exception:  # pragma: no cover - opcional
    dxcam = None

from PIL import Image

import security
import stallwatch
import wininput
import clipboard
import magicdns
import power
import tailscale_cert
import trust
import webclient
import wol
from files import FileService, MSG_FILES_AVAILABLE

try:
    import audio
except Exception:  # pragma: no cover - fora do Windows o servidor nem sobe
    audio = None  # type: ignore[assignment]

# Caminho privilegiado (Fase 2): usado so' quando o UAC ou uma janela elevada
# aparecem. Sem o servico instalado, o modulo carrega mas nunca conecta.
try:
    import securelink
except Exception as _secure_exc:  # pragma: no cover - fora do Windows
    securelink = None  # type: ignore[assignment]
    _SECURE_IMPORT_ERROR = _secure_exc
else:
    _SECURE_IMPORT_ERROR = None

try:
    import h264
except Exception:  # pragma: no cover - sem PyAV o video segue em JPEG
    h264 = None  # type: ignore[assignment]

# ------------------------------------------------------------------ constantes

MSG_VIDEO = 0x01
MSG_SCREEN = 0x02
MSG_CURSOR = 0x03
MSG_HELLO = 0x10
MSG_INPUT = 0x11
MSG_INFO = 0x12
MSG_PING = 0x13
MSG_PONG = 0x14
MSG_CHALLENGE = 0x15
MSG_PAIR_OK = 0x16
MSG_VIDEO_H264 = 0x17
MSG_VIDEO_CONFIG = 0x18
MSG_CLIP = 0x1A
MSG_UAC = 0x1B
MSG_AUDIO = 0x1C
MSG_AUDIO_CFG = 0x1D
MSG_STATS = 0x1E
MSG_INPUT_ACK = 0x1F
# Quadro JPEG da tela segura (UAC) com o tag do pedido atual:
# `>HHQ` (cursor x, y, tag de 64 bits) + JPEG. So' vai para apps que anunciam
# `secure_frame_tag` no HELLO; app antigo continua recebendo MSG_VIDEO.
MSG_VIDEO_SECURE = 0x29

DISCOVERY_PORT = 8766
DISCOVERY_MAGIC = b"POLTERGEIST_DISCOVER"
# O app antigo (Local Control) procura o PC com o magic antigo. Aceitar os dois
# custa nada e evita que um APK ja instalado deixe de achar o servidor.
DISCOVERY_MAGIC_LEGACY = b"LOCALCONTROL_DISCOVER"
# Teto das mensagens que o app manda. O servidor e quem envia os JPEGs; aceitar
# qualquer tamanho do cliente permitiria derrubar o PC com um cabecalho falso.
MAX_APP_MESSAGE = 64 * 1024
# Area de transferencia: o texto vai dentro de JSON, que pode quase dobrar de
# tamanho com escapes. 16 KiB de UTF-8 cabe com folga no limite acima.
MAX_CLIP_BYTES = 16 * 1024
# De quanto em quanto tempo o PC confere se o clipboard mudou.
CLIP_POLL = 0.5
# Tempo para o app responder ao desafio e mandar o HELLO.
HELLO_TIMEOUT = 5.0
# Tempo que uma conexao espera o usuario clicar Aprovar/Negar no PC quando
# "exigir aprovacao no PC" esta ligado.
APPROVAL_TIMEOUT = 30.0
KEEPALIVE = 1.0  # reenvia o ultimo quadro parado a cada 1s (seguranca)

# Tela parada: o Desktop Duplication pode ficar "preso" e nao avisar quando o
# PC muda (o app continua mostrando a tela antiga ate' algo mexer no cursor).
# Enquanto o DXGI nao entrega quadro, o GDI confere a tela de tempos em tempos:
# se mudou, o quadro vem por ele; se nao mudou, o stream segue parado.
IDLE_PROBE_INTERVAL = 0.18  # s entre conferidas do GDI com a tela parada
IDLE_HEARTBEAT = 0.5  # s: reenvia um quadro parado so' para o app nao zerar o fps
DXGI_STALE_RECREATE = 3.0  # s: recria o duplicador parado (uma vez por episodio)
# Troca para o desktop seguro: a captura normal pode ficar presa. O timeout
# devolve o controle ao loop para avisar o app e entrar no caminho do UAC.
CAPTURE_TIMEOUT = 2.0
# Tela segura (UAC) sem nenhum quadro por este tempo: o link do agente morreu
# no meio de um CAPTURE. Sem soltar o link, o video congelava ate' reiniciar.
SECURE_VIDEO_IDLE = 8.0
# Thread de captura sem dar sinal de vida por este tempo: o vigia despeja as
# pilhas e recomeca a captura em uma geracao nova.
CAPTURE_STALL = 4.0
# Reconexao instantanea: depois que a ultima conexao H.264 cai, a thread de
# captura e o encoder ficam vivos por este tempo. Se o app voltar dentro da
# janela, o primeiro quadro sai na hora (IDR em cache) em vez de reabrir tudo.
FEEDER_GRACE = 10.0
# Validade do ultimo IDR guardado para o primeiro quadro da reconexao.
KEY_CACHE_AGE = 10.0

# Controle de fluxo. Se o cliente nao acompanha (4G, Wi-Fi ruim), o buffer de
# escrita do socket cresce e cada frame novo entra atras de varios antigos: a
# imagem chega cada vez mais atrasada. Acima de FLOW_HIGH_BYTES pulamos frames
# (o proximo ja tera o estado atual da tela); abaixo de FLOW_LOW_BYTES vale a
# pena esperar o drain de verdade.
FLOW_HIGH_BYTES = 96 * 1024
FLOW_LOW_BYTES = 32 * 1024

# Macros (atalhos personalizados): a sequencia chega inteira em uma mensagem e
# roda no PC sem jitter de rede. Os limites evitam que um app malicioso
# segure a entrada por muito tempo.
MACRO_MAX_STEPS = 24
MACRO_MAX_MS = 2_000
MACRO_MAX_TEXT = 200
MACRO_GAP = 0.03  # s entre teclas de uma macro

# Watchdog de teclas/botoes presos: se a sessao tem algo pressionado e o app
# fica em silencio (Wi-Fi caiu sem FIN/RST) por esse tempo, solta tudo. O app
# manda PING a cada poucos segundos, entao 5 s e' folgado e ainda assim rapido.
INPUT_HOLD_TIMEOUT = 5.0

# Buffer de envio do kernel por conexao. Sem esse teto o Windows enfileira
# centenas de KB antes de o nosso backlog comecar a crescer e o controle de
# fluxo so reagiria tarde demais (latencia alta mesmo "pulando frames").
SEND_BUFFER_BYTES = 128 * 1024

VERSION = "2.8.0"

# Arquivos locais ficam ao lado do server.py (nao dependem do diretorio atual).
# Nenhum deles vai para o Git: veja .gitignore.
BASE_DIR = Path(__file__).resolve().parent
LOG_PATH = str(BASE_DIR / "server.log")
PIN_PATH = BASE_DIR / "pin.txt"
CERT_PATH = BASE_DIR / "cert.pem"
KEY_PATH = BASE_DIR / "key.pem"
STATE_PATH = BASE_DIR / "auth_state.json"
DEVICES_PATH = BASE_DIR / "devices.json"
TRUST_PATH = BASE_DIR / "trust.json"
PAIR_IMAGE_PATH = BASE_DIR / "pair.png"
LOG_MAX_BYTES = 1_000_000
LOG_BACKUPS = 3


def set_data_dir(path: Path) -> None:
    """Redireciona PIN, certificado, aparelhos e logs para outra pasta.

    O .exe chama isto para usar %LOCALAPPDATA%\\Poltergeist: dentro do
    PyInstaller o diretorio do server.py e' temporario e some a cada execucao.
    """
    global BASE_DIR, LOG_PATH, PIN_PATH, CERT_PATH, KEY_PATH, STATE_PATH
    global DEVICES_PATH, TRUST_PATH, PAIR_IMAGE_PATH
    pasta = Path(path).expanduser().resolve()
    pasta.mkdir(parents=True, exist_ok=True)
    BASE_DIR = pasta
    LOG_PATH = str(pasta / "server.log")
    PIN_PATH = pasta / "pin.txt"
    CERT_PATH = pasta / "cert.pem"
    KEY_PATH = pasta / "key.pem"
    STATE_PATH = pasta / "auth_state.json"
    DEVICES_PATH = pasta / "devices.json"
    TRUST_PATH = pasta / "trust.json"
    PAIR_IMAGE_PATH = pasta / "pair.png"


logger = logging.getLogger("poltergeist")


def setup_logging() -> None:
    """Log com data/hora no console e em server.log (rotativo)."""
    root = logging.getLogger()
    if root.handlers:
        return
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("[%(asctime)s] %(message)s", "%Y-%m-%d %H:%M:%S")

    try:
        file_handler = RotatingFileHandler(
            LOG_PATH, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
        )
    except OSError as exc:
        print(f"aviso: nao foi possivel abrir {LOG_PATH}: {exc}")
    else:
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)

    stream_handler = logging.StreamHandler(sys.stdout) if sys.stdout is not None else None
    if stream_handler is not None:
        stream_handler.setFormatter(fmt)
        root.addHandler(stream_handler)


def _silence_comtypes_shutdown() -> None:
    """Esconde o ruido do comtypes/dxcam no encerramento.

    O dxcam guarda ponteiros COM em estruturas globais; no fim do processo o
    __del__ deles roda depois do CoUninitialize e o comtypes registra um
    "access violation" como excecao ignorada. Nao afeta nada (o processo ja esta
    saindo), mas poluia o server.err.log.
    """
    previous = sys.unraisablehook

    def hook(unraisable: "sys.UnraisableHookArgs") -> None:
        obj = unraisable.object
        module = getattr(type(obj), "__module__", "") if obj is not None else ""
        if not module.startswith("comtypes") and obj is not None:
            module = getattr(obj, "__module__", "")
        if module.startswith("comtypes"):
            return
        previous(unraisable)

    sys.unraisablehook = hook


def log(*args: object) -> None:
    logger.info(" ".join(str(a) for a in args))


def pack_msg(mtype: int, payload: bytes = b"") -> bytes:
    return struct.pack(">I", len(payload) + 1) + bytes((mtype,)) + payload


async def read_msg(
    reader: asyncio.StreamReader, max_size: int = MAX_APP_MESSAGE
) -> tuple[int, bytes]:
    header = await reader.readexactly(4)
    (size,) = struct.unpack(">I", header)
    # O tamanho e conferido ANTES de alocar/ler o corpo.
    if size < 1 or size > max_size:
        raise ValueError(f"tamanho de mensagem invalido: {size}")
    body = await reader.readexactly(size)
    return body[0], body[1:]


# ------------------------------------------------------------------ captura

def _new_mss() -> "mss.mss":
    factory = getattr(mss, "MSS", None) or mss.mss
    return factory()


def _input_desktop_secure() -> bool:
    """A area de entrada e' segura agora (UAC/bloqueio/login)?

    Chamado a cada volta do laco de captura H.264. E' uma consulta barata e
    evita entrar em dxcam/GDI justamente na troca para o desktop seguro, quando
    a chamada nativa pode ficar presa e congelar o video.
    """
    try:
        return wininput.input_desktop_state() is True
    except Exception:  # noqa: BLE001 - duvida nao pode parar o video
        return False


@dataclass
class VideoChunk:
    """Resultado de um quadro H.264 pronto para o protocolo."""

    packets: list[bytes]
    csd: bytes | None
    keyframe: bool
    width: int
    height: int
    work_ms: float


@dataclass
class RawFrame:
    """Quadro cru entregue pela thread de captura ao encoder."""

    arr: "np.ndarray | None"
    is_bgr: bool
    changed: bool
    at: float


class VideoUnavailable(RuntimeError):
    """O encoder de video (H.264/HEVC) falhou; a sessao deve cair de codec."""


class Grabber:
    """Captura + codifica a tela. Tudo roda em uma unica thread (mss/dxcam
    nao sao thread-safe) para nao misturar contextos de GPU."""

    def __init__(self, use_gpu: bool = True) -> None:
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="captura")
        # O encode H.264 roda em um executor proprio: se o driver (QSV) travar
        # depois de uma troca de desktop, o JPEG/captura continuam vivos.
        self._enc_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="encoder")
        # H.264: thread propria de captura, sobreposta ao encode. O encode
        # continua no `_enc_pool`; a camera/mss pertence a' thread que os criou,
        # entao trocar de caminho fecha os objetos na thread antiga.
        self._feeder: threading.Thread | None = None
        self._feeder_stop = threading.Event()
        # Supervisor unico da captura: quem chama so' muda o estado desejado
        # (rodar/parar) ou pede reinicio e acorda o supervisor. Ele e' o unico
        # que sobe ou encerra a thread de captura, uma acao por vez.
        self._feeder_lock = threading.Condition(threading.RLock())
        self._cap_desired = False
        self._cap_restart = False
        self._cap_closed = False
        self._supervisor: threading.Thread | None = None
        self._feeder_latest: RawFrame | None = None
        self._feeder_seq = 0
        self._feeder_fps = 60
        self._feeder_notify = None
        # Quantos streams H.264 usam a captura agora; quando zera, a parada e'
        # adiada por FEEDER_GRACE para a reconexao ser instantanea.
        self._feeder_refs = 0
        self._feeder_grace_task: asyncio.Task | None = None
        # Ultimo IDR (com o CSD da epoca) para o primeiro quadro ao reconectar.
        self._key_cache: dict | None = None
        # Geracao da thread de captura: uma thread presa em uma chamada nativa
        # (dxcam/GDI na tela segura) pode ficar viva para sempre. Ao reiniciar,
        # a geracao sobe e a antiga para de publicar quadros.
        self._feeder_gen = 0
        # Instante da ultima volta do laco de captura (vigia de travamento).
        self._feeder_hb = time.monotonic()
        # Tela segura ativa: nao tocar em dxcam/mss (a captura nativa pode
        # ficar presa durante a troca de desktop).
        self._secure_now = False
        # Sonda propria da thread de captura: ela mesma percebe a area segura
        # e volta sozinha se o monitor de protecao nao tiver avisado.
        self._probe_secure = False
        # Pedido de "solte a camera na proxima volta" (feito fora da thread
        # que e' dona dos objetos).
        self._resume_pending = False
        # Quem e' dono de `_cam`/`_mss` agora: "feeder" (H.264) ou None (pool).
        self._cap_owner: str | None = None
        self._mss: "mss.mss | None" = None
        self._cam = None
        self._cam_output: int | None = None
        self._gpu_disabled = (not use_gpu) or (dxcam is None)
        self.monitor_index = 1
        self.bbox = (0, 0, 1920, 1080)
        self.last_grab_ms = 0.0
        self.last_capture_ms = 0.0
        self.backend = "gdi" if self._gpu_disabled else "dxgi"
        self._cache: bytes | None = None
        self._cache_kw: tuple[int, int] = (0, 0)
        # H.264/HEVC: um encoder por Grabber, sempre usado na thread do pool.
        # `h264_name`/`hevc_name` sao definidos pelo servidor (None = sem o
        # codec). O stream ativo escolhe o codec via `codec=` no encode.
        self.h264_name: str | None = None
        self.hevc_name: str | None = None
        self._video = None
        self._video_codec: str | None = None
        self._last_arr = None
        self._last_is_bgr = True
        # Depois de um erro do DXGI (ACCESS_LOST quando o Windows troca para a
        # area segura) tentamos recriar o duplicador em vez de desligar a GPU
        # para sempre. Enquanto isso o GDI mantem o video vivo.
        self._gpu_retry_at = 0.0
        self._gpu_error_logged = False
        self._dxgi_mismatch_logged = False
        self._gdi_error_logged = False
        self._dxgi_create_logged = False
        self._black_since = 0.0
        self._last_capture_at = 0.0
        # Tela parada: ver IDLE_PROBE_INTERVAL. `_dxgi_stale` = o duplicador
        # deixou de entregar quadros mesmo com a tela mudando; o GDI assume.
        self._idle_probe_at = 0.0
        self._last_frame_at = 0.0
        self._dxgi_stale = False
        self._stale_since = 0.0
        self._stale_mismatches = 0
        self._stale_recreated = False
        # Referencia do ultimo quadro que o GDI viu: a comparacao e' GDI x GDI.
        # Comparar GDI com DXGI nao serve (cor/espaco de cor diferem neste PC).
        self._gdi_ref: np.ndarray | None = None
        # Janela curta depois de um toque/tecla: o GDI confere todo quadro
        # (o duplicador pode demorar a entregar a mudanca que o clique causou).
        self._boost_until = 0.0
        # monitor mss (1..N) -> output DXGI (0..N-1). O dxcam numera os outputs
        # pela ordem do DXGI, que NAO bate com a do mss (que segue
        # EnumDisplayMonitors). Sem esse mapa o video vinha de um monitor e os
        # cliques iam para outro.
        self._dxgi_outputs: dict[int, int] = {}
        # Cache curto da lista de monitores: `mss.monitors` enumera os displays
        # a cada acesso e isso custava ~1 ms por quadro a 60 fps. Monitores
        # mudam raramente; 2 s de validade e' suficiente.
        self._mons: list[dict] | None = None
        self._mons_at = 0.0
        # Ultimo refresh forcado por divergencia DXGI x bbox (limite de 1 s).
        self._mons_force_at = 0.0

    # -- gerenciamento de backend (sempre na thread do pool)

    def _open_mss(self) -> "mss.mss":
        if self._mss is None:
            self._mss = _new_mss()
        return self._mss

    def _drop_camera(self) -> None:
        if self._cam is not None:
            try:
                self._cam.release()
            except Exception:
                pass
        self._cam = None
        self._cam_output = None

    def close(self) -> None:
        """Solta camera e mss antes do processo sair.

        Fazer isso com o COM ainda inicializado evita que os destrutores do
        comtypes/dxcam rodem no shutdown e cuspam "access violation".
        """
        try:
            self._stop_feeder_blocking()
            self._stop_supervisor()
            self._enc_pool.submit(self._release_encoder).result(3)
        except Exception:  # noqa: BLE001
            pass
        try:
            self._pool.submit(self._release).result(5)
        except Exception:  # noqa: BLE001
            pass
        self._pool.shutdown(wait=False)
        self._enc_pool.shutdown(wait=False)

    def _release_encoder(self) -> None:
        if self._video is not None:
            try:
                self._video.close()
            except Exception:  # noqa: BLE001
                pass
            self._video = None
        self._video_codec = None

    def _release(self) -> None:
        self._drop_camera()
        if self._mss is not None:
            try:
                self._mss.close()
            except Exception:
                pass
            self._mss = None

    def _output_rect(self, cam) -> tuple[int, int, int, int] | None:
        """Retangulo (left, top, w, h) do output DXGI da camera, se exposto."""
        output = getattr(cam, "_output", None) or getattr(cam, "output", None)
        desc = getattr(output, "desc", None)
        rect = getattr(desc, "DesktopCoordinates", None)
        if rect is None:
            return None
        return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)

    def _camera(self, index: int):
        if self._gpu_disabled:
            return None
        if self._cam is not None and self._cam_output == index:
            return self._cam
        self._drop_camera()

        monitors = self._monitors_cached()
        mon = monitors[index]
        target = (mon["left"], mon["top"], mon["width"], mon["height"])
        total = max(1, len(monitors) - 1)  # mss[0] = tela virtual inteira

        # Tenta primeiro o output que ja funcionou para este monitor; depois os
        # demais, conferindo o retangulo de cada um ate achar o mesmo do mss.
        first = self._dxgi_outputs.get(index, max(0, index - 1))
        candidates = [first] + [i for i in range(total) if i != first]

        criados = 0
        for out_idx in candidates:
            try:
                cam = dxcam.create(output_idx=out_idx, output_color="BGR")
            except Exception as exc:  # noqa: BLE001
                if not self._dxgi_create_logged:
                    log(f"output DXGI {out_idx} indisponivel ({exc!r})")
                    self._dxgi_create_logged = True
                continue
            criados += 1
            self._dxgi_create_logged = False
            rect = self._output_rect(cam)
            if rect is not None and rect != target:
                try:
                    cam.release()
                except Exception:
                    pass
                continue
            self._cam = cam
            self._cam_output = index
            self._dxgi_outputs[index] = out_idx
            self.backend = "dxgi"
            self._dxgi_mismatch_logged = False
            extra = "" if rect is None else f" {rect[0]},{rect[1]} {rect[2]}x{rect[3]}"
            log(f"captura via GPU (Desktop Duplication, monitor {index} -> DXGI {out_idx}{extra})")
            return cam

        if criados == 0:
            # Provavelmente a area segura esta ativa e o DXGI nao pode ser
            # aberto agora. Nao desliga a GPU para sempre: tenta de novo.
            self._gpu_retry_at = time.monotonic() + 2.0
            self.backend = "gdi"
            return None

        if not self._dxgi_mismatch_logged:
            log("nenhum output DXGI corresponde ao monitor pedido; usando GDI")
            self._dxgi_mismatch_logged = True
        # Nao desliga a GPU para sempre: ao apagar/acender o monitor o Windows
        # pode enumerar o duplicador de outro jeito por alguns segundos.
        self._dxgi_outputs.clear()
        self._gpu_retry_at = time.monotonic() + 5.0
        self._cam = None
        self._cam_output = None
        self.backend = "gdi"
        return None

    # -- api publica

    def _ordered_monitors(self) -> list[dict]:
        """Monitores do mss com o principal primeiro (mss[0] = tela virtual).

        O mss segue a ordem do EnumDisplayMonitors, que nao coloca o principal
        necessariamente em primeiro lugar; isso deixava "MON 1" imprevisivel.

        O mss cacheia `monitors` por instancia: usa uma instancia descartavel
        so' para enumerar (fechada logo em seguida), para enxergar troca de
        resolucao/monitor. `self._mss` continua exclusivo do `grab()`.
        """
        with _new_mss() as sct:
            mons = sct.monitors
        if len(mons) <= 2:
            return mons
        outros = mons[1:]
        primarios = [m for m in outros if m.get("is_primary")]
        resto = [m for m in outros if not m.get("is_primary")]
        return [mons[0], *(primarios + resto)]

    def _monitor_list(self) -> list[dict]:
        return self._ordered_monitors()

    def _monitors_cached(self) -> list[dict]:
        agora = time.monotonic()
        if self._mons is None or self._mons_at <= 0.0 or agora - self._mons_at > 2.0:
            try:
                mons = self._ordered_monitors()
            except Exception as exc:  # noqa: BLE001
                if self._mons is None:
                    raise
                # Mantem a ultima lista boa e so' tenta de novo depois do
                # intervalo normal; enumerar a cada quadro so' piora.
                log(f"monitores: falha ao reenumerar ({exc!r}); usando a ultima lista")
                self._mons_at = agora
            else:
                self._mons = mons
                self._mons_at = agora
        return self._mons

    def monitors(self) -> list[dict]:
        """Lista de monitores, sem derrubar a conexao na troca de desktop.

        A enumeracao roda no mesmo worker unico das capturas. Na tela segura
        (UAC/bloqueio) uma captura em voo pode ficar presa, e o `result(5)`
        estoura TimeoutError no meio da conexao do app. A ultima lista boa
        continua valendo: o video do UAC vem pelo agente, nao pelo grabber.
        """
        if self._cap_owner == "feeder" and self._mons:
            # Os objetos mss pertencem a' thread de captura; a lista que ela
            # atualiza a cada 2 s serve sem tocar no pool.
            return self._mons
        try:
            mons = self._pool.submit(self._monitor_list).result(5)
        except TimeoutError:
            if self._mons:
                log("monitores: enumeracao demorou (tela segura?); usando a ultima lista")
                return self._mons
            raise
        self._mons = mons
        self._mons_at = time.monotonic()
        return mons

    def monitors_cached(self) -> list[dict]:
        """Ultima lista boa de monitores, sem falar com o pool.

        Usada quando a enumeracao demora (tela segura/captura presa): o video
        do UAC vem do agente e nao depende desta lista.
        """
        mons = self._mons
        if mons:
            return mons
        left, top, width, height = self.bbox
        atual = {"left": left, "top": top, "width": width, "height": height}
        return [atual, atual]

    def reset_cache(self) -> None:
        self._cache = None
        self._cache_kw = (0, 0)

    def reset_monitors(self) -> None:
        """Forca a proxima captura a reenumerar monitores.

        Chamado so' na conexao nova e na troca de monitor; mudanca de
        qualidade/codec usa `reset_cache` e nao mexe no cache de monitores.
        """
        self._mons_at = 0.0

    async def capture(self, width: int, quality: int) -> tuple[bytes | None, bool]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._pool, self._capture, width, quality)

    async def prepare_h264_capture(self) -> None:
        """Garante a thread de captura viva, dona exclusiva de camera e mss.

        So' atualiza o estado desejado e espera o supervisor subir a thread.
        Se a thread atual estiver viva mas travada, pede o reinicio pelo
        supervisor, que so' sobe outra depois que a antiga sair (nunca duas
        threads de captura ao mesmo tempo). O chamador limita a espera: no
        timeout o stream cai para JPEG/off em vez de duplicar a captura.
        """
        with self._feeder_lock:
            self._cap_desired = True
            thread = self._feeder
            if (
                thread is not None
                and thread.is_alive()
                and not self.h264_capture_alive()
            ):
                self._cap_restart = True
            self._ensure_supervisor_locked()
            self._feeder_lock.notify_all()
        while True:
            with self._feeder_lock:
                thread = self._feeder
                if (
                    thread is not None
                    and thread.is_alive()
                    and not self._feeder_stop.is_set()
                    and not self._cap_restart
                    and self._cap_desired
                ):
                    return
                if self._cap_closed:
                    raise VideoUnavailable("captura encerrada")
            await asyncio.sleep(0.01)

    # -- supervisor da captura (thread unica)

    def _ensure_supervisor_locked(self) -> None:
        """Sobe a thread supervisora se ainda nao existir (com lock)."""
        if self._cap_closed:
            return
        if self._supervisor is None or not self._supervisor.is_alive():
            self._supervisor = threading.Thread(
                target=self._supervise_capture,
                name="pg-captura-supervisor",
                daemon=True,
            )
            self._supervisor.start()

    def _start_feeder_locked(self) -> None:
        """Sobe a thread de captura em uma geracao nova (com lock)."""
        self._feeder_gen += 1
        gen = self._feeder_gen
        stop = threading.Event()
        self._feeder_stop = stop
        self._feeder_hb = time.monotonic()
        self._cap_owner = "feeder"
        thread = threading.Thread(
            target=self._feed_loop,
            args=(gen, stop),
            name=f"pg-captura-h264-{gen}",
            daemon=True,
        )
        self._feeder = thread
        thread.start()

    def _supervise_capture(self) -> None:
        """Aplica o estado desejado: uma acao por vez, sempre o pedido atual.

        Nunca sobe uma segunda thread de captura: se a antiga nao sair no
        prazo, ela continua sendo a dona unica dos objetos (camera/mss) e o
        supervisor espera ela terminar antes de decidir de novo.
        """
        while True:
            parar: threading.Thread | None = None
            devolver_ao_pool = False
            with self._feeder_lock:
                if self._cap_closed:
                    return
                thread = self._feeder
                if thread is not None and not thread.is_alive():
                    # A thread saiu sozinha; o finally dela ja' soltou os
                    # objetos se ainda era a dona deles.
                    self._feeder = None
                    self._feeder_lock.notify_all()
                    thread = None
                if not self._cap_desired:
                    self._cap_restart = False
                    if thread is None and self._cap_owner == "feeder":
                        self._cap_owner = None
                if self._cap_desired and thread is None:
                    # Reivindica a captura antes de subir a thread: o pool
                    # (JPEG) para de usar os objetos a partir daqui.
                    self._cap_owner = "feeder"
                    if self._cam is not None or self._mss is not None:
                        # Objetos criados pelo pool precisam ser soltos na
                        # thread dele antes de a thread de captura criar os
                        # seus (dxcam/mss ficam presos a' thread que os criou).
                        devolver_ao_pool = True
                    else:
                        self._cap_restart = False
                        self._start_feeder_locked()
                        thread = self._feeder
                if thread is not None and (
                    not self._cap_desired or self._cap_restart
                ):
                    # Precisa encerrar a thread atual antes de qualquer outra
                    # coisa (parada pedida ou reinicio do vigia).
                    self._feeder_stop.set()
                    parar = thread
                elif self._cap_desired and thread is not None:
                    # Rodando: acorda de tempos em tempos para notar se a
                    # thread morreu sozinha (sem callback de fim).
                    self._feeder_lock.wait(0.5)
                    continue
                elif not devolver_ao_pool:
                    self._feeder_lock.wait()
                    continue
            if devolver_ao_pool:
                liberou = False
                try:
                    self._pool.submit(self._release_capture_objects).result(
                        timeout=CAPTURE_TIMEOUT
                    )
                    liberou = True
                except Exception as exc:  # noqa: BLE001
                    log(
                        "captura: nao deu para soltar os objetos do pool "
                        f"({exc!r})"
                    )
                with self._feeder_lock:
                    if liberou:
                        self._cam = None
                        self._cam_output = None
                        self._mss = None
                    else:
                        # Nao sobe outra captura enquanto o pool pode estar
                        # preso nos objetos dele.
                        if self._feeder is None and self._cap_owner == "feeder":
                            self._cap_owner = None
                        self._feeder_lock.wait(0.2)
                continue
            if parar is None:
                continue
            parar.join(timeout=CAPTURE_TIMEOUT + 1.0)
            with self._feeder_lock:
                if self._feeder is parar and not parar.is_alive():
                    self._feeder = None
                    self._feeder_lock.notify_all()
                    continue
                if parar.is_alive():
                    log("thread de captura H.264 nao encerrou a tempo; aguardando")
            # Presa em chamada nativa: nao cria outra. Espera ela sair para
            # reavaliar o pedido atual (o ultimo pedido sempre vence).
            while parar.is_alive() and not self._cap_closed:
                parar.join(timeout=0.2)
            with self._feeder_lock:
                if self._feeder is parar and not parar.is_alive():
                    self._feeder = None
                    self._feeder_lock.notify_all()

    async def stop_h264_feeder(self) -> None:
        """Encerra a thread de captura e espera ela soltar camera/mss."""
        await asyncio.to_thread(self._stop_feeder_blocking)

    async def acquire_h264_feeder(self) -> None:
        """Registra um stream H.264 e cancela a parada adiada, se houver."""
        with self._feeder_lock:
            self._feeder_refs += 1
            self._cap_desired = True
            self._ensure_supervisor_locked()
            self._feeder_lock.notify_all()
        task = self._feeder_grace_task
        self._feeder_grace_task = None
        if task is not None and not task.done():
            task.cancel()

    async def release_h264_feeder(self, grace: float = FEEDER_GRACE) -> None:
        """Solta um uso da captura H.264.

        Com `grace > 0` a thread/encoder continuam vivos por algum tempo (se o
        app reconectar logo, o video volta no primeiro quadro). `grace <= 0`
        encerra na hora (troca para JPEG/UAC ou falha do encoder).
        """
        with self._feeder_lock:
            self._feeder_refs = max(0, self._feeder_refs - 1)
            refs = self._feeder_refs
            if refs == 0 and grace <= 0:
                self._cap_desired = False
                self._cap_restart = False
                if self._supervisor is not None:
                    self._feeder_lock.notify_all()
        task = self._feeder_grace_task
        self._feeder_grace_task = None
        if task is not None and not task.done():
            task.cancel()
        if refs > 0:
            return
        if grace <= 0:
            self.set_feeder_notify(None)
            await self.stop_h264_feeder()
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _stop_later() -> None:
            try:
                await asyncio.sleep(grace)
            except asyncio.CancelledError:
                return
            with self._feeder_lock:
                if self._feeder_refs > 0:
                    return
                self._cap_desired = False
                self._cap_restart = False
                if self._supervisor is not None:
                    self._feeder_lock.notify_all()
            self.set_feeder_notify(None)

        self._feeder_grace_task = loop.create_task(_stop_later())

    async def stop_feeder_now(self) -> None:
        """Encerra a captura H.264 sem periodo de graca (troca de codec)."""
        with self._feeder_lock:
            self._feeder_refs = 0
            self._cap_desired = False
            self._cap_restart = False
            if self._supervisor is not None:
                self._feeder_lock.notify_all()
        task = self._feeder_grace_task
        self._feeder_grace_task = None
        if task is not None and not task.done():
            task.cancel()
        self.set_feeder_notify(None)
        await self.stop_h264_feeder()

    async def release_capture_objects(self) -> None:
        """Fecha camera/mss do pool quando ninguem mais usa video.

        Roda no `_pool` (mesma thread que criou os objetos). Se a thread do
        H.264 ainda for a dona deles, nao toca em nada: o `finally` dela solta.
        """
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(self._pool, self._release_pool_objects)

    def _release_pool_objects(self) -> None:
        with self._feeder_lock:
            thread = self._feeder
            if (
                self._cap_owner == "feeder"
                and thread is not None
                and thread.is_alive()
            ):
                return
            if self._cap_owner == "feeder":
                self._cap_owner = None
        self._release_capture_objects()

    def _release_capture_objects(self, gen: int | None = None) -> None:
        """Fecha camera e mss na thread atual (deve ser a dona deles).

        `gen` protege a troca de geracao: uma thread antiga que volte depois de
        um reinicio nao pode fechar os objetos da thread nova.
        """
        if gen is not None and gen != self._feeder_gen:
            return
        self._drop_camera()
        if self._mss is not None:
            try:
                self._mss.close()
            except Exception:  # noqa: BLE001 - fechar nunca derruba o video
                pass
            self._mss = None

    def _stop_feeder_blocking(self) -> None:
        """Pede a parada ao supervisor e espera a thread soltar tudo."""
        with self._feeder_lock:
            self._cap_desired = False
            self._cap_restart = False
            if self._feeder is not None or self._supervisor is not None:
                self._ensure_supervisor_locked()
                self._feeder_lock.notify_all()
            if self._supervisor is None:
                return
            prazo = time.monotonic() + CAPTURE_TIMEOUT + 1.5
            while self._feeder is not None:
                restante = prazo - time.monotonic()
                if restante <= 0:
                    log("thread de captura H.264 nao encerrou a tempo")
                    break
                self._feeder_lock.wait(min(restante, 0.1))

    def _stop_supervisor(self) -> None:
        """Encerra a thread supervisora (chamado no close do Grabber)."""
        with self._feeder_lock:
            self._cap_closed = True
            self._cap_desired = False
            self._cap_restart = False
            self._feeder_lock.notify_all()
            supervisor = self._supervisor
        if (
            supervisor is not None
            and supervisor.is_alive()
            and supervisor is not threading.current_thread()
        ):
            supervisor.join(timeout=CAPTURE_TIMEOUT + 1.0)

    def feeder_heartbeat(self) -> float:
        """Instante da ultima volta da thread de captura (para o vigia)."""
        return self._feeder_hb

    def h264_capture_owner(self) -> bool:
        """A captura H.264 (thread propria) e' a dona da camera/mss agora?"""
        return self._cap_owner == "feeder"

    def set_feeder_fps(self, fps: int) -> None:
        self._feeder_fps = max(5, min(120, int(fps)))

    def set_feeder_notify(self, callback) -> None:
        """Avisa a conexao quando a thread de captura tem um quadro novo.

        Chamado da thread de captura; o servidor agenda o `Event.set()` no loop
        com `call_soon_threadsafe`. Sem isso o laco esperaria o intervalo
        inteiro e poderia consumir so' metade dos quadros a 60 fps.
        """
        self._feeder_notify = callback

    def clear_feeder_notify(self, callback) -> None:
        """Desregistra o aviso so' se ele ainda for o desta conexao."""
        if self._feeder_notify == callback:
            self._feeder_notify = None

    def cached_keyframe(
        self,
        width: int,
        height: int,
        max_age: float = KEY_CACHE_AGE,
        codec: str = "h264",
    ) -> tuple[list[bytes], bytes] | None:
        """Ultimo IDR/IRAP + CSD, se ainda for recente, da resolucao e codec."""
        cache = self._key_cache
        if not cache:
            return None
        if time.monotonic() - cache["at"] > max_age:
            return None
        if abs(cache["width"] - width) > 2 or abs(cache["height"] - height) > 2:
            return None
        if cache.get("codec", "h264") != codec:
            return None
        csd = cache.get("csd")
        packets = cache.get("packets")
        if not csd or not packets:
            return None
        return list(packets), csd

    def latest_h264_frame(self) -> tuple[RawFrame | None, int]:
        with self._feeder_lock:
            return self._feeder_latest, self._feeder_seq

    def h264_capture_alive(self) -> bool:
        """A thread de captura H.264 esta' viva e andando?"""
        thread = self._feeder
        if thread is None or not thread.is_alive():
            return False
        return time.monotonic() - self._feeder_hb < CAPTURE_STALL

    def feeder_stalled(self) -> bool:
        """A thread de captura esta' viva mas sem dar sinal de vida?"""
        thread = self._feeder
        return (
            thread is not None
            and thread.is_alive()
            and time.monotonic() - self._feeder_hb > CAPTURE_STALL
        )

    def restart_capture(self) -> None:
        """Recuperacao do vigia: pede ao supervisor uma geracao nova.

        So' muda o estado desejado e acorda o supervisor; se a thread antiga
        nao sair, nenhuma outra sobe por cima dela.
        """
        with self._feeder_lock:
            if not self._cap_desired:
                return
            if self._feeder is None and self._cap_owner is None:
                return
            log("captura travada; reiniciando a thread de captura")
            self._cap_restart = True
            self._ensure_supervisor_locked()
            self._feeder_lock.notify_all()

    def pause_capture(self, paused: bool) -> None:
        """Tela segura: nao tocar em dxcam/mss ate' o desktop normalizar."""
        if paused:
            self._secure_now = True
        elif self._secure_now:
            self._secure_now = False
            # Quem solta a camera e' a thread de captura (dona dos objetos);
            # na volta ela ve' o pedido e reabre o duplicador da area normal.
            self._resume_pending = True

    async def encode_h264_frame(
        self,
        raw: RawFrame,
        width: int,
        fps: int,
        bitrate: int,
        force_key: bool,
        low_latency: bool = False,
        codec: str = "h264",
    ) -> VideoChunk:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            self._enc_pool,
            self._encode_h264,
            raw,
            width,
            fps,
            bitrate,
            force_key,
            low_latency,
            codec,
        )

    def _feed_loop(self, gen: int, stop: threading.Event) -> None:
        """Captura continua: guarda so' o quadro mais novo para o encoder.

        A captura de um quadro acontece enquanto o encoder processa o anterior.
        Se o encoder atrasar, os quadros velhos sao substituidos (nunca
        enfileirados), entao o video nao acumula latencia.
        """
        next_at = time.perf_counter()
        erro_at = 0.0
        proxima_checagem = 0.0
        try:
            while not stop.is_set() and gen == self._feeder_gen:
                self._feeder_hb = time.monotonic()
                agora = time.perf_counter()
                intervalo = 1.0 / max(1, self._feeder_fps)
                if agora - next_at > intervalo * 4:
                    next_at = agora
                if agora >= proxima_checagem:
                    # Sonda barata (0.25 s) da area de entrada: pega a troca
                    # para o UAC/bloqueio antes de entrar em dxcam/GDI, onde a
                    # chamada nativa pode ficar presa. A propria thread volta
                    # sozinha quando o desktop normaliza, mesmo que o monitor
                    # de protecao nao tenha avisado.
                    proxima_checagem = agora + 0.25
                    seguro = _input_desktop_secure()
                    if seguro and not self._probe_secure:
                        self._probe_secure = True
                    elif not seguro and self._probe_secure:
                        self._probe_secure = False
                        self._resume_pending = True
                if self._secure_now or self._probe_secure:
                    # Tela segura: dxcam e GDI podem ficar presos dentro da
                    # chamada nativa; o video do UAC vem do agente.
                    stop.wait(0.05)
                    continue
                if self._resume_pending:
                    # Voltou do UAC: o duplicador da area segura nao serve mais.
                    self._resume_pending = False
                    self._drop_camera()
                    self._gpu_retry_at = 0.0
                    self.reset_cache()
                try:
                    t_captura = time.perf_counter()
                    arr, is_bgr, mudou = self._acquire(heartbeat=True, feeder=True)
                    self.last_capture_ms = (time.perf_counter() - t_captura) * 1000.0
                except Exception as exc:  # noqa: BLE001 - captura nao derruba a sessao
                    agora = time.perf_counter()
                    if agora - erro_at >= 5.0:
                        erro_at = agora
                        log(f"captura H.264 falhou: {exc!r}")
                    next_at = time.perf_counter() + 0.05
                    stop.wait(0.05)
                    continue
                self._feeder_hb = time.monotonic()
                if gen != self._feeder_gen or stop.is_set():
                    break
                quadro = RawFrame(arr, is_bgr, mudou, time.perf_counter())
                with self._feeder_lock:
                    self._feeder_latest = quadro
                    self._feeder_seq += 1
                if self._feeder_notify is not None:
                    try:
                        self._feeder_notify()
                    except Exception:  # noqa: BLE001 - aviso nunca para a captura
                        pass
                next_at += intervalo
                self._feeder_wait(stop, next_at)
        finally:
            # Camera/mss so' podem ser soltos na thread que os criou. Uma thread
            # de uma geracao antiga nao pode fechar os objetos da atual.
            self._release_capture_objects(gen)
            with self._feeder_lock:
                if gen == self._feeder_gen:
                    self._cap_owner = None
                self._feeder_lock.notify_all()

    def _feeder_wait(self, stop: threading.Event, next_at: float) -> None:
        # Espera normal: o app fixa o timer em 1 ms; busy-wait aqui roubava o
        # GIL do encode e derrubava o fps real (30 -> ~20).
        delay = next_at - time.perf_counter()
        if delay > 0:
            stop.wait(delay)

    def invalidate_video(self) -> None:
        """Forca a proxima captura H.264 a reabrir o encoder (troca de codec)."""

        def _drop() -> None:
            self._key_cache = None
            if self._video is not None:
                self._video.close()
                self._video = None
            self._video_codec = None

        try:
            self._enc_pool.submit(_drop).result(5)
        except Exception:  # noqa: BLE001
            pass

    # -- trabalho pesado

    def _acquire(
        self, heartbeat: bool = False, feeder: bool = False
    ) -> tuple[np.ndarray | None, bool, bool]:
        """Captura um quadro.

        Devolve (arr, is_bgr, mudou). `arr=None, mudou=False` significa que a
        tela esta parada no DXGI (nenhum quadro novo) e o ultimo conteudo deve
        ser reaproveitado. `heartbeat` (so' H.264) reenvia a tela parada de
        tempos em tempos para o app nao exibir "0 fps".
        """
        if self._secure_now or self._probe_secure:
            # Tela segura: dxcam/GDI podem ficar presos na troca de desktop.
            return None, True, False
        if not feeder and self._cap_owner == "feeder":
            with self._feeder_lock:
                thread = self._feeder
                viva = thread is not None and thread.is_alive()
                saudavel = self.h264_capture_alive()
                if saudavel:
                    # Quem captura e' a thread do H.264; o pool nao pode usar
                    # os mesmos objetos (dxcam/mss nao sao thread-safe).
                    return None, True, False
                if not viva:
                    # A thread ja' terminou: o finally dela solta os objetos e
                    # o supervisor limpa o dono; o pool espera o proximo ciclo.
                    return None, True, False
                # A thread do H.264 esta' viva mas parada de andar: assume a
                # captura com objetos novos, sem fechar os que ela ainda pode
                # estar segurando. A geracao sobe para ela nao fechar os
                # objetos novos quando voltar, e o pedido de parada a encerra.
                self._feeder_gen += 1
                self._feeder_stop.set()
                self._cam = None
                self._cam_output = None
                self._mss = None
                self._cap_owner = None
                self._feeder_lock.notify_all()
        self._last_capture_at = time.monotonic()
        monitors = self._monitors_cached()
        index = self.monitor_index if 0 < self.monitor_index < len(monitors) else 1
        mon = monitors[index]
        self.bbox = (mon["left"], mon["top"], mon["width"], mon["height"])

        arr = None
        is_bgr = False
        usou_dxgi = False
        now = time.monotonic()

        # Duplicador preso: uma tentativa de recriar por episodio. Se nao
        # adiantar, o GDI segura o video (30 fps) sem ficar recriando a toa.
        if (
            self._dxgi_stale
            and not self._stale_recreated
            and now - self._stale_since >= DXGI_STALE_RECREATE
        ):
            self._stale_recreated = True
            self._drop_camera()
            self._gpu_retry_at = 0.0
            log("duplicador DXGI recriado para tentar voltar a GPU")

        if not self._gpu_disabled and now >= self._gpu_retry_at:
            cam = self._camera(index)
            if cam is not None:
                try:
                    arr = cam.grab()
                except Exception as exc:  # noqa: BLE001
                    # ACCESS_LOST/E_ACCESSDENIED acontecem quando o Windows
                    # troca para a area segura. Nao desliga a GPU para sempre:
                    # usa GDI agora e tenta recriar o duplicador em 2 s.
                    self._drop_camera()
                    self._gpu_retry_at = time.monotonic() + 2.0
                    self.backend = "gdi"
                    if not self._gpu_error_logged:
                        log(
                            "captura DXGI interrompida "
                            f"({exc!r}); usando GDI e tentando de novo"
                        )
                        self._gpu_error_logged = True
                    arr = None
                else:
                    if self._gpu_error_logged:
                        log("captura DXGI recuperada")
                        self._gpu_error_logged = False
                    is_bgr = True
                    usou_dxgi = True
                    if arr is not None and self._dxgi_stale:
                        # O duplicador voltou a entregar quadros: o GDI pode
                        # sair de cena e o video volta ao ritmo normal.
                        self._dxgi_stale = False
                        self._stale_recreated = False
                        log("captura DXGI recuperada")
                    if arr is not None:
                        # O DXGI esta' entregando: nao ha' episodio de travamento.
                        self._stale_mismatches = 0
                        if arr.shape[:2] != (self.bbox[3], self.bbox[2]):
                            # O duplicador ja' entrega a resolucao nova, mas a
                            # lista de monitores ainda pode ser a antiga: forca
                            # a reenumeracao na proxima captura (bbox/cursor/
                            # toque/mira acompanham sem esperar os 2 s), no
                            # maximo uma vez por segundo para nao enumerar a
                            # cada quadro se o DXGI divergir de forma persistente.
                            if (
                                self._mons_force_at <= 0.0
                                or now - self._mons_force_at >= 1.0
                            ):
                                self._mons_force_at = now
                                self._mons_at = 0.0

        # DXGI sem quadro novo = tela parada. So cai para GDI na primeira
        # captura, para garantir uma imagem inicial.
        if usou_dxgi and arr is None and self._last_arr is not None:
            if self._dxgi_stale:
                # Duplicador preso: quem segura o video e' o GDI.
                arr, is_bgr = self._gdi_frame(mon)
                if arr is None:
                    return None, True, False
                usou_dxgi = False
            else:
                arr, is_bgr = self._idle_frame(mon, now, heartbeat)
                if arr is None:
                    return None, True, False
                usou_dxgi = False

        if arr is None:
            try:
                arr = np.asarray(self._open_mss().grab(mon))
            except Exception as exc:  # noqa: BLE001
                # Durante UAC/bloqueio o GDI tambem pode falhar. Nao derruba a
                # conexao: o monitor avisa o app e o video volta sozinho.
                if not self._gdi_error_logged:
                    log(f"captura GDI falhou ({exc!r}); mantendo a conexao")
                    self._gdi_error_logged = True
                return None, False, False
            if self._gdi_error_logged:
                log("captura GDI recuperada")
                self._gdi_error_logged = False
            is_bgr = False

        if self._is_black(arr):
            if self._black_since <= 0.0:
                self._black_since = time.monotonic()
        else:
            self._black_since = 0.0

        # Guarda a ultima imagem: em H.264 ela e' reenviada quando o app pede
        # um keyframe com a tela parada (senao o IDR ficaria preso na fila).
        self._last_arr = arr
        self._last_is_bgr = is_bgr
        self._last_frame_at = time.monotonic()
        return arr, is_bgr, True

    @staticmethod
    def _same_frame(ref: np.ndarray, arr: np.ndarray) -> bool:
        """Igualdade exata (BGR) entre dois quadros do GDI."""
        if ref.shape != arr.shape:
            return False
        return np.array_equal(ref, arr)

    def _gdi_frame(self, mon: dict) -> tuple[np.ndarray | None, bool]:
        """Captura pelo GDI (mss), registrando falha/recuperacao uma vez."""
        try:
            arr = np.asarray(self._open_mss().grab(mon))
        except Exception as exc:  # noqa: BLE001
            if not self._gdi_error_logged:
                log(f"captura GDI falhou ({exc!r}); mantendo a conexao")
                self._gdi_error_logged = True
            return None, False
        if self._gdi_error_logged:
            log("captura GDI recuperada")
            self._gdi_error_logged = False
        return arr, False

    def bump(self, seconds: float = 0.6) -> None:
        """Marca entrada recente: o GDI confere a tela em todo quadro por um tempo.

        Um clique/toque no app muda a tela do PC. O Desktop Duplication nem
        sempre entrega esse quadro na hora, entao nessa janela o GDI assume a
        conferencia e o app ve a mudanca no quadro seguinte.
        """
        self._boost_until = time.monotonic() + seconds
        self._idle_probe_at = 0.0

    def _idle_frame(
        self, mon: dict, now: float, heartbeat: bool
    ) -> tuple[np.ndarray | None, bool]:
        """Tela parada no DXGI: confere pelo GDI se a tela mudou de verdade.

        O Desktop Duplication pode parar de entregar quadros sem erro nenhum;
        nesse caso o app continuaria vendo a tela antiga ate' o cursor mexer.
        Uma olhada no GDI a cada IDLE_PROBE_INTERVAL resolve isso, e depois de
        um toque/clique a conferencia acontece em todo quadro. Se a tela mudou
        e o DXGI continua calado, o GDI entrega o quadro na hora; na segunda
        vez seguida o duplicador e' considerado preso e o GDI assume o video.

        A comparacao e' GDI x GDI: neste PC a cor do GDI difere da do DXGI, mas
        duas capturas do GDI da mesma tela parada sao identicas.
        """
        boosted = now < self._boost_until
        if not boosted and now < self._idle_probe_at:
            return None, False
        self._idle_probe_at = now + IDLE_PROBE_INTERVAL

        arr, is_bgr = self._gdi_frame(mon)
        if arr is None:
            return None, False
        candidato = arr[:, :, :3]

        ref = self._gdi_ref
        if ref is None or self._same_frame(ref, candidato):
            if ref is None:
                # Primeira conferida: so' guarda a referencia (a tela ja' esta'
                # no app pelo ultimo quadro do DXGI; nao vale a pena reenviar
                # com a cor do GDI, que difere da do DXGI).
                self._gdi_ref = candidato.copy()
            self._stale_mismatches = 0
            if heartbeat and now - self._last_frame_at >= IDLE_HEARTBEAT:
                # Tela parada: reenvia o ultimo quadro (o mesmo que ja' esta' na
                # tela) so' para manter o decoder ativo e o app nao mostrar
                # "0 fps"; assim a cor nao muda entre GDI e DXGI.
                if self._last_arr is not None:
                    return self._last_arr, self._last_is_bgr
                return arr, is_bgr
            return None, False

        # A tela mudou e o DXGI nao entregou: guarda a referencia e manda o
        # quadro agora (latencia de um quadro, nao de uma eternidade).
        self._gdi_ref = candidato.copy()
        self._stale_mismatches += 1
        if self._stale_mismatches >= 2 and not self._dxgi_stale:
            self._dxgi_stale = True
            self._stale_since = now
            self._stale_recreated = False
            log(
                "captura DXGI parou de entregar quadros com a tela mudando; "
                "usando GDI ate' recuperar"
            )
        return arr, is_bgr

    def _capture(self, width: int, quality: int) -> tuple[bytes | None, bool]:
        t0 = time.perf_counter()
        arr, is_bgr, mudou = self._acquire()
        if not mudou:
            # tela parada: reaproveita o JPEG se a configuracao e' a mesma
            if self._cache is not None and self._cache_kw == (width, quality):
                return self._cache, False
            if self._last_arr is None:
                return None, False
            arr, is_bgr = self._last_arr, self._last_is_bgr
        if arr is None:
            return None, False

        jpeg = self._encode(arr, is_bgr, width, quality)
        self._cache = jpeg
        self._cache_kw = (width, quality)
        self.last_grab_ms = (time.perf_counter() - t0) * 1000.0
        return jpeg, True

    def current_csd(self) -> bytes | None:
        """SPS/PPS atuais (sem consumir), se o encoder ja' foi configurado."""
        v = self._video
        if v is None:
            return None
        try:
            return v.current_csd()
        except Exception:  # noqa: BLE001
            return None

    def _encode_h264(
        self,
        raw: RawFrame,
        width: int,
        fps: int,
        bitrate: int,
        force_key: bool,
        low_latency: bool = False,
        codec: str = "h264",
    ) -> VideoChunk:
        t0 = time.perf_counter()
        codec = codec if codec in ("h264", "hevc") else "h264"
        rotulo = "HEVC" if codec == "hevc" else "H.264"
        arr, is_bgr, mudou = raw.arr, raw.is_bgr, raw.changed
        if not mudou:
            if force_key and self._last_arr is not None:
                # mesmos pixels, mas precisamos empurrar o IDR para fora da
                # fila assincrona do QSV.
                arr, is_bgr = self._last_arr, self._last_is_bgr
            else:
                return VideoChunk([], None, False, 0, 0, (time.perf_counter() - t0) * 1000.0)

        if arr is None:
            return VideoChunk([], None, False, 0, 0, (time.perf_counter() - t0) * 1000.0)
        nome_encoder = self.hevc_name if codec == "hevc" else self.h264_name
        if nome_encoder is None or h264 is None:
            raise VideoUnavailable(f"encoder {rotulo} indisponivel")

        if (
            self._video is not None
            and self._video_codec is not None
            and self._video_codec != codec
        ):
            # Sessao mudou de codec (HEVC <-> H.264): o stream antigo nao serve.
            self._release_encoder()
            self._key_cache = None
        if self._video is None:
            self._video = h264.H264Stream(nome_encoder, codec=codec)
            self._video_codec = codec
        elif self._video_codec is None:
            self._video_codec = codec

        src_h, src_w = arr.shape[:2]
        out_w = width if 0 < width < src_w else src_w
        out_w -= out_w % 2
        out_h = int(round(src_h * out_w / max(1, src_w)))
        out_h -= out_h % 2
        if out_w < 16 or out_h < 16:
            raise VideoUnavailable(f"resolucao de video invalida ({out_w}x{out_h})")

        try:
            reconfigurou = self._video.configure(
                out_w, out_h, fps, bitrate, low_latency=low_latency
            )
            if reconfigurou:
                self.reset_cache()
            packets = self._video.encode(arr, is_bgr, force_key=force_key)
            if force_key:
                # QSV com async_depth=2 devolve o keyframe alguns quadros
                # depois: repete o mesmo quadro ate' ele sair (no maximo 3).
                for _ in range(3):
                    if any(h264.is_keyframe(p, codec) for p in packets):
                        break
                    packets += self._video.encode(arr, is_bgr, force_key=True)
        except Exception as exc:  # noqa: BLE001
            raise VideoUnavailable(f"falha ao codificar {rotulo}: {exc!r}") from exc

        csd = self._video.take_csd()
        key = any(h264.is_keyframe(p, codec) for p in packets)
        if key:
            # Guarda do IDR/IRAP em diante: o primeiro pacote pode ser um
            # P-frame atrasado da fila assincrona do QSV, que nao serve de
            # referencia.
            idx = next(i for i, p in enumerate(packets) if h264.is_keyframe(p, codec))
            csd_now = csd or self._video.current_csd()
            if csd_now:
                self._key_cache = {
                    "packets": list(packets[idx:]),
                    "csd": csd_now,
                    "width": out_w,
                    "height": out_h,
                    "codec": codec,
                    "at": time.monotonic(),
                }
        elif reconfigurou:
            self._key_cache = None
        self.last_grab_ms = (time.perf_counter() - t0) * 1000.0
        return VideoChunk(
            packets, csd, key, out_w, out_h, self.last_grab_ms
        )

    @staticmethod
    def _is_black(arr: np.ndarray) -> bool:
        """Quadro 100% preto? (ignora o canal alfa do mss, que vem em 255)"""
        try:
            # Amostra 1/16 dos pixels: basta para detectar a area segura preta
            # e evita varrer 3 MB por quadro a 60 fps.
            pixels = arr[::4, ::4, :3] if arr.ndim == 3 else arr[::4, ::4]
            return bool(pixels.size) and int(pixels.max()) <= 2
        except Exception:  # noqa: BLE001
            return False

    def black_for(self) -> float:
        """Ha quantos segundos a captura esta 100% preta (0 = nao esta)."""
        if self._black_since <= 0.0:
            return 0.0
        # Sem capturas recentes o dado e' velho: nao acusa tela preta a toa.
        if time.monotonic() - self._last_capture_at > 2.0:
            return 0.0
        return time.monotonic() - self._black_since

    def _encode(self, arr: np.ndarray, is_bgr: bool, width: int, quality: int) -> bytes:
        h, w = arr.shape[:2]
        out_w = width if 0 < width < w else w
        out_h = int(round(h * out_w / w))
        out_w -= out_w % 2
        out_h -= out_h % 2

        if cv2 is not None:
            frame = cv2.resize(arr, (out_w, out_h), interpolation=cv2.INTER_AREA)
            if not is_bgr:
                frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
            ok, buf = cv2.imencode(
                ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)]
            )
            if not ok:
                raise RuntimeError("falha ao codificar JPEG")
            return buf.tobytes()

        # fallback puro Pillow
        mode = "raw", "BGR" if is_bgr else "BGRX"
        img = Image.frombytes("RGB", (w, h), arr.tobytes(), mode[1])
        if out_w != w:
            img = img.resize((out_w, out_h), Image.BILINEAR)
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=int(quality))
        return out.getvalue()


class ProtectionMonitor:
    """Detecta tela protegida (UAC/bloqueio/login) e janela elevada.

    Roda em uma thread propria a cada 0.5 s para nao competir com a captura.
    O callback recebe "secure_desktop", "admin_window" ou None e so e' chamado
    quando o estado muda, depois de 3 verificacoes iguais (histerese).
    """

    def __init__(self, grabber: Grabber, on_change, interval: float = 0.5) -> None:
        self._grabber = grabber
        self._on_change = on_change
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._candidate: str | None = None
        self._hits = 0
        self._state: str | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="lc-guard", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _sample(self) -> str | None:
        try:
            estado = wininput.input_desktop_state()
        except Exception:  # noqa: BLE001
            estado = None
        if estado is True:
            return "secure_desktop"
        # Reserva: quadros 100% pretos por mais de 1 s. A area segura do Windows
        # costuma devolver preto tanto no DXGI quanto no GDI.
        if self._grabber.black_for() >= 1.0:
            return "secure_desktop"
        try:
            if wininput.foreground_is_elevated():
                return "admin_window"
        except Exception:  # noqa: BLE001
            pass
        return None

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            kind = self._sample()
            if kind == self._candidate:
                self._hits += 1
            else:
                self._candidate = kind
                self._hits = 1
            # 3 verificacoes iguais (~1,5 s) evitam piscar o aviso.
            if self._hits >= 3 and kind != self._state:
                self._state = kind
                try:
                    self._on_change(kind)
                except Exception:  # noqa: BLE001
                    pass


# ------------------------------------------------------------------ conexao

class Conn:
    """Escrita serializada: video, cursor e pong vem de tasks diferentes."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader = reader
        self.writer = writer
        self._lock = asyncio.Lock()
        # Preenchido quando a autenticacao e' por chave/pareamento do aparelho;
        # permite derrubar a conexao na hora ao revogar.
        self.device_id: str | None = None
        # IP de origem (preenchido em handle_client) e usado no bloqueio pelo
        # PC e nos controles de confianca.
        self.ip: str = ""

    async def send(self, mtype: int, payload: bytes = b"", *, drain: bool = True) -> None:
        async with self._lock:
            self.writer.write(pack_msg(mtype, payload))
            if drain:
                await self.writer.drain()

    def backlog(self) -> int:
        """Bytes ja escritos que o sistema ainda nao conseguiu enviar."""
        transport = getattr(self.writer, "transport", None)
        if transport is None:
            return 0
        try:
            return transport.get_write_buffer_size()
        except (AttributeError, RuntimeError):
            return 0

    async def send_json(self, mtype: int, obj: dict, *, drain: bool = True) -> None:
        await self.send(mtype, json.dumps(obj, separators=(",", ":")).encode(), drain=drain)

    def close(self) -> None:
        try:
            self.writer.close()
        except Exception:
            pass


@dataclass
class Session:
    name: str = "celular"
    ip: str = ""
    device_id: str = ""          # credencial de aparelho (vazio = conexao por PIN)
    started_at: float = 0.0      # epoch do inicio (limite de duracao)
    width: int = 1600
    quality: int = 70
    fps: int = 30
    monitor: int = 1
    video: str = "jpeg"          # "h264", "hevc", "jpeg" ou "off" (so' touchpad)
    video_pref: str = "jpeg"     # ultimo codec com video (volta ao sair do off)
    secure_view: bool = False    # app pediu "Ver tela" do UAC no modo off
    secure_tag: bool = False     # app entende MSG_VIDEO_SECURE (tag do UAC)
    video_registered: bool = False  # conta em Server._video_users agora?
    video_offers: tuple[str, ...] = ()  # codecs anunciados pelo app no HELLO
    hevc_decode: bool = False    # aparelho decodifica HEVC (capacidade opcional)
    data_saver: bool = False     # app pediu HEVC ("economia de dados") no HELLO
    low_latency: bool = False    # perfil "Latencia minima" (encoder sem fila)
    bitrate: int = 4_000_000
    rtt_ms: float = 0.0          # ultima latencia medida pelo app (diagnostico)
    rtt_at: float = 0.0          # quando essa medida chegou
    monitors: list[dict] = field(default_factory=list)
    key_request: bool = False    # app pediu IDR (perda/reconexao do decoder)
    clip: bool = False           # app anunciou suporte a area de transferencia
    clip_auto: bool = True       # envia mudancas do PC automaticamente
    clip_hash: str = ""          # ultimo texto enviado/aplicado (anti-eco)
    audio: bool = False          # app pediu o som do PC nesta sessao
    audio_task: asyncio.Task | None = None
    macro_running: bool = False  # uma macro de cada vez por conexao
    # Teclas/botoes que ESTA sessao deixou pressionados (gamepad/teclado).
    # Soltos no `rel`, no fim da conexao e pelo watchdog se o app sumir.
    held_keys: set[str] = field(default_factory=set)
    held_buttons: set[str] = field(default_factory=set)
    input_seen_at: float = 0.0   # ultimo sinal do app (watchdog de presas)
    # Telemetria da janela de 1 s do MSG_STATS (zerada a cada envio).
    stat_frames: int = 0
    stat_bytes: int = 0
    stat_encode_ms: float = 0.0


def _clamp_int(value: object, default: int, low: int, high: int) -> int:
    """Converte um campo do HELLO sem deixar um JSON malicioso derrubar a conexao."""
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _float_field(
    value: object,
    default: float = 0.0,
    low: float | None = None,
    high: float | None = None,
) -> float:
    """Converte campo numerico do app sem aceitar NaN/inf nem derrubar a conexao."""
    if isinstance(value, bool):
        return default
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(number):
        return default
    if low is not None:
        number = max(low, number)
    if high is not None:
        number = min(high, number)
    return number


def _mod_list(value: object) -> list[str]:
    """Lista de modificadores validos (no maximo 4), ignorando o resto."""
    if not isinstance(value, list):
        return []
    limpos: list[str] = []
    for item in value[:16]:
        if len(limpos) >= 4:
            break
        if isinstance(item, str):
            chave = item.strip().lower()
            if chave in MOD_KEYS:
                limpos.append(chave)
    return limpos


def _video_offers(hello: dict) -> tuple[str, ...]:
    """Codecs de video anunciados pelo app no HELLO, sem duplicatas."""
    offered = hello.get("video")
    if not isinstance(offered, list):
        return ()
    codecs: list[str] = []
    for item in offered:
        if isinstance(item, str):
            codec = item.strip().lower()
            if codec in ("h264", "hevc", "jpeg") and codec not in codecs:
                codecs.append(codec)
    return tuple(codecs)


def _offers_codec(hello: dict, codec: str) -> bool:
    """O app anunciou suporte a este codec? (apps antigos nao mandam `video`)."""
    return codec in _video_offers(hello)


def _offers_h264(hello: dict) -> bool:
    """O app anunciou suporte a H.264? (mantido para compatibilidade)."""
    return _offers_codec(hello, "h264")


def _wants_data_saver(hello: dict) -> bool:
    """O app pediu HEVC como "economia de dados"? Campo opcional e estrito."""
    return hello.get("data_saver") is True


def _hevc_decodes(hello: dict) -> bool:
    """O aparelho decodifica HEVC? Campo opcional e estrito.

    Apps anteriores anunciam HEVC so' pela lista `video` (coberto por
    `_offers_codec`). O campo separado permite ao app novo manter `video`
    sem `hevc` quando a preferencia esta' desligada (H.264 tambem em servidor
    antigo) e ainda assim informar que consegue decodificar HEVC, para o
    servidor liberar "Economia de dados".
    """
    return hello.get("hevc_decode") is True


def _selected_encoder(server: object, codec: str) -> str | None:
    """Nome do encoder escolhido para o codec (ou None se indisponivel)."""
    if codec == "hevc":
        return getattr(server, "encoder_hevc", None)
    if codec == "h264":
        return getattr(server, "encoder", None)
    return None


def _codec_label(codec: str) -> str:
    return "HEVC" if codec == "hevc" else "H.264"


MOD_KEYS = ("ctrl", "alt", "shift", "win")


def _macro_step(step: object) -> dict | None:
    """Valida um passo de macro vindo do app.

    Aceita `{"k":"esc","mods":["ctrl"]}`, `{"kt":"texto"}` e
    `{"delay":120}`. Qualquer outra coisa devolve None (o passo e' ignorado)
    em vez de derrubar a conexao: app novo conversa com servidor antigo e
    vice-versa sem negociacao.
    """
    if not isinstance(step, dict):
        return None
    if "kt" in step:
        texto = str(step.get("kt") or "")
        # `\n`/`\t` viram Enter/Tab no `type_text`; o limite e' de tamanho.
        if not texto:
            return None
        return {"kt": texto[:MACRO_MAX_TEXT]}
    if "delay" in step:
        try:
            ms = int(step.get("delay"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        return {"delay": max(10, min(1000, ms))}
    tecla = str(step.get("k") or "").strip().lower()
    if not tecla or len(tecla) > 12:
        return None
    mods = step.get("mods")
    lista = mods if isinstance(mods, list) else []
    limpos = [str(m).strip().lower() for m in lista[:4]]
    return {"k": tecla, "mods": [m for m in limpos if m in MOD_KEYS]}


def parse_macro(steps: object) -> list[dict]:
    """Normaliza a sequencia inteira: no maximo `MACRO_MAX_STEPS` passos."""
    if not isinstance(steps, list):
        return []
    limpos: list[dict] = []
    for item in steps[:MACRO_MAX_STEPS]:
        passo = _macro_step(item)
        if passo is not None:
            limpos.append(passo)
    return limpos


def default_bitrate(width: int, fps: int) -> int:
    """Bitrate inicial quando o app nao manda um (tabela do spike)."""
    if fps >= 60:
        if width <= 1280:
            return 6_000_000
        if width <= 1600:
            return 10_000_000
        return 12_000_000
    if width <= 1024:
        return 2_500_000
    if width <= 1280:
        return 4_000_000
    if width <= 1600:
        return 6_000_000
    return 8_000_000


class Server:
    def __init__(
        self,
        args: argparse.Namespace,
        pin_record: security.PinRecord,
        limiter: security.RateLimiter,
        tls_enabled: bool,
        *,
        tokens: security.PairingTokens | None = None,
        devices: security.DeviceStore | None = None,
        fingerprint: str = "",
        activity_cb=None,
        ready_cb=None,
        file_cb=None,
        approval_cb=None,
        trust_store: trust.TrustStore | None = None,
        network_cb=None,
        trusted_https: bool = False,
    ) -> None:
        self.args = args
        self.pin_record = pin_record
        self.limiter = limiter
        self.tls_enabled = tls_enabled
        # True quando o contexto TLS tambem tem o certificado confiavel
        # (Let's Encrypt via Tailscale) para o SNI do nome MagicDNS.
        self.trusted_https = bool(trusted_https)
        self.grabber = Grabber(use_gpu=not args.no_gpu)
        self.grabber.monitor_index = args.monitor
        # Encoders de video: detectados uma vez, usados por todas as sessoes.
        # Sem PyAV/encoder (ou com --video jpeg) o video continua em JPEG.
        # `encoder` e' o H.264 (nome historico); `encoder_hevc` e' o opcional.
        self.encoder: str | None = None
        self.encoder_hevc: str | None = None
        pref_video = str(getattr(args, "video", "auto") or "auto").strip().lower()
        pref_encoder = str(getattr(args, "encoder", "auto") or "auto")
        if h264 is not None and pref_video != "jpeg":
            h264_pref = (
                pref_encoder if pref_encoder in h264.ENCODER_CANDIDATES else "auto"
            )
            hevc_pref = (
                pref_encoder
                if pref_encoder in h264.HEVC_ENCODER_CANDIDATES
                else "auto"
            )
            if pref_video in ("auto", "h264", "hevc"):
                try:
                    self.encoder = h264.detect(h264_pref, codec="h264")
                except Exception as exc:  # noqa: BLE001
                    log(f"aviso: deteccao do H.264 falhou ({exc!r})")
                    self.encoder = None
            if pref_video in ("auto", "hevc"):
                try:
                    self.encoder_hevc = h264.detect(hevc_pref, codec="hevc")
                except Exception as exc:  # noqa: BLE001
                    log(f"aviso: deteccao do HEVC falhou ({exc!r})")
                    self.encoder_hevc = None
        self.grabber.h264_name = self.encoder
        self.grabber.hevc_name = self.encoder_hevc
        self.mouse = wininput.Mouse()
        self.keyboard = wininput.Keyboard()
        # Instante da ultima entrada: usado so' para medir a latencia da
        # resposta do video (diagnostico, ver `_stream_h264`).
        self._input_at = 0.0
        # Nome MagicDNS do Tailscale, se houver: preenchido uma vez no `run()`
        # e anunciado no `SCREEN` para o app oferecer um endereco estavel.
        self.dns_name = ""
        # MACs das placas fisicas para Wake-on-LAN (opcional, nunca derruba o
        # boot). Anunciados no SCREEN e na descoberta; quem manda o pacote
        # magico e' o app na mesma rede.
        self.wol_macs = wol.local_macs()

        self.tokens = tokens or security.PairingTokens(
            getattr(args, "pair_ttl", security.PAIR_TTL)
        )
        self.devices = devices or security.DeviceStore(DEVICES_PATH)
        self.fingerprint = fingerprint
        self.activity_cb = activity_cb
        self.ready_cb = ready_cb
        self._file_cb = file_cb
        self.approval_cb = approval_cb
        self.network_cb = network_cb
        self.trust = trust_store or trust.TrustStore(TRUST_PATH)
        self._approvals: dict[int, dict] = {}
        self._approval_seq = 0
        self._pending_sessions = 0
        self._bg_tasks: set[asyncio.Task] = set()
        self._controls: dict[str, Conn] = {}
        # Canal de arquivos: socket proprio, com o proprio limite de banda.
        self.files = FileService(
            DEVICES_PATH.parent,
            video_active=lambda: self._video_users > 0,
            notify=self._file_event,
        )

        self.loop: asyncio.AbstractEventLoop | None = None
        self.tray = None
        self.last_pairing_uri = ""
        self.last_pairing_expires = 0.0
        self._stop_event: asyncio.Event | None = None
        self._discovery_transport = None
        # Vigia de travamento: o loop de asyncio marca `_beat`; a thread do
        # vigia despeja as pilhas e tenta recuperar quando algo para de andar.
        self._beat = time.monotonic()
        self._beat_task: asyncio.Task | None = None
        self._vigia: stallwatch.StallWatchdog | None = None
        self._sessions: dict[int, Session] = {}
        self._session_seq = 0
        # Sessoes com video ativo (modo so' touchpad nao conta). Quando o
        # contador zera, camera/mss do JPEG e o encoder sao liberados; uma
        # sessao nova espera essa limpeza terminar antes de capturar.
        self._video_users = 0
        self._video_release_task: asyncio.Task | None = None
        # Conexoes autenticadas vivas (controle + canal de arquivos). Usado para
        # revogar um aparelho e encerrar a sessao aberta sem esperar o app sair.
        self._live: set[Conn] = set()
        # Aviso de tela protegida/janela elevada: enviado uma vez quando muda.
        self._warning: str | None = None
        self._warning_seq = 0
        self._warning_lock = threading.Lock()
        self._secure_fail_at = 0.0
        self._guard: ProtectionMonitor | None = None
        # Fase 2: broker do servico (captura do UAC e entrada elevada).
        self.secure = (
            securelink.SecureManager(logger, on_update=self._secure_updated)
            if securelink is not None
            else None
        )

    # -------------------------------------------------------------- aviso no PC

    def _activity_changed(self) -> None:
        """Atualiza o icone/notificacao do PC quando alguem conecta ou sai."""
        count = len(self._sessions)
        nomes = ", ".join(sorted({s.name for s in self._sessions.values()}))
        if self.activity_cb is not None:
            try:
                self.activity_cb(count, nomes)
            except Exception:  # noqa: BLE001
                pass
        elif self.tray is not None:
            try:
                self.tray.update(count, nomes)
            except Exception:  # noqa: BLE001
                pass
        else:
            _set_console_title(count, nomes)

    def _session_started(self, session: Session) -> int:
        self._session_seq += 1
        key = self._session_seq
        session.started_at = time.time()
        self._sessions[key] = session
        log(
            f">>> CONEXAO ATIVA: {session.name} ({session.ip}) | "
            f"{len(self._sessions)} ativa(s)"
        )
        self._activity_changed()
        return key

    def _session_ended(self, key: int) -> None:
        self._sessions.pop(key, None)
        self._activity_changed()

    # -------------------------------------------------------------- video off

    async def _video_acquire(self) -> None:
        """Registra um usuario de video e espera a limpeza pendente acabar."""
        self._video_users += 1
        task = self._video_release_task
        if task is not None and not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                # Cancelado esperando a limpeza: desfaz a contagem. Se era o
                # unico usuario, a limpeza em andamento continua e termina.
                self._video_users = max(0, self._video_users - 1)
                raise
            except Exception:  # noqa: BLE001 - limpeza nunca derruba a sessao
                pass

    async def _session_video_on(self, session: Session) -> None:
        if session.video_registered:
            return
        await self._video_acquire()
        session.video_registered = True

    async def _session_video_off(self, session: Session) -> None:
        if not session.video_registered:
            return
        session.video_registered = False
        self._video_users = max(0, self._video_users - 1)
        if self._video_users == 0:
            task = asyncio.create_task(self._release_video_resources())
            self._video_release_task = task
            task.add_done_callback(self._video_release_done)

    def _video_release_done(self, task: asyncio.Task) -> None:
        if self._video_release_task is task:
            self._video_release_task = None
        try:
            task.result()
        except BaseException:  # noqa: BLE001 - cancelado/erro na limpeza
            pass

    async def _release_video_resources(self) -> None:
        """Ultima sessao com video saiu: solta feeder, encoder e camera/mss."""
        try:
            await self.grabber.stop_feeder_now()
        except Exception:  # noqa: BLE001
            pass
        try:
            await asyncio.wait_for(
                asyncio.to_thread(self.grabber.invalidate_video), timeout=6.0
            )
        except Exception:  # noqa: BLE001
            pass
        try:
            await self.grabber.release_capture_objects()
        except Exception:  # noqa: BLE001
            pass

    # -------------------------------------------------------------- confianca

    def _new_network_alert(self, name: str, device_id: str, ip: str) -> None:
        """Avisa o dono do PC que um aparelho pareado veio de outra rede."""
        info = {"name": name, "ip": ip, "device": device_id}
        if self.network_cb is not None:
            try:
                self.network_cb(info)
                return
            except Exception as exc:  # noqa: BLE001 - aviso nunca derruba sessao
                log(f"aviso: alerta de nova rede falhou ({exc!r})")
        if self.tray is not None:
            try:
                self.tray.notify("Nova rede", f"{name} conectou de {ip}")
            except Exception:  # noqa: BLE001
                pass

    async def _ask_approval(self, name: str, ip: str, device_id: str) -> str:
        """Pede ao usuario do PC para aprovar a conexao (opt-in).

        Devolve "approved", "denied", "timeout" ou "blocked". Sem interface
        para perguntar (console/servidor sem janela, ou callback que falhou),
        libera a conexao e registra no log: exigir aprovacao nao pode virar
        um bloqueio silencioso quando a janela nao esta disponivel (fail-open).
        """
        cb = self.approval_cb
        if cb is None:
            log(
                f"aprovacao indisponivel para {name} ({ip}); "
                "conexao liberada (fail-open)"
            )
            return "approved"
        loop = asyncio.get_running_loop()
        self._approval_seq += 1
        req_id = self._approval_seq
        fut: asyncio.Future[bool] = loop.create_future()
        info = {
            "id": req_id,
            "name": name,
            "ip": ip,
            "device": device_id or "",
            "timeout": int(APPROVAL_TIMEOUT),
        }
        self._approvals[req_id] = {
            "future": fut,
            "name": name,
            "ip": ip,
            "device_id": device_id or "",
        }
        try:
            cb(info)
        except Exception as exc:  # noqa: BLE001
            self._approvals.pop(req_id, None)
            log(
                f"falha ao pedir aprovacao no PC ({exc!r}); "
                "conexao liberada (fail-open)"
            )
            return "approved"
        try:
            aprovado = bool(await asyncio.wait_for(fut, timeout=APPROVAL_TIMEOUT))
        except asyncio.TimeoutError:
            log(f"aprovacao no PC expirou para {name} ({ip})")
            return "timeout"
        finally:
            self._approvals.pop(req_id, None)
        if aprovado:
            return "approved"
        if self.trust.is_blocked(device_id, ip):
            return "blocked"
        return "denied"

    def answer_approval(
        self,
        req_id: int,
        approved: bool,
        *,
        trust_it: bool = True,
        block: bool = False,
    ) -> bool:
        """Resposta da janela do PC a um pedido de aprovacao pendente."""
        try:
            key = int(req_id)
        except (TypeError, ValueError):
            return False
        entry = self._approvals.get(key)
        if entry is None:
            return False
        device_id = entry["device_id"]
        ip = entry["ip"]
        if block:
            self.trust.block(device_id, ip)
            self.trust.revoke_trust(device_id, ip)
            approved = False
        elif approved and trust_it:
            self.trust.grant_trust(device_id, ip)
        fut = entry["future"]
        if not fut.done():
            fut.set_result(bool(approved))
        if block:
            self._disconnect_matching(device_id, ip)
        return True

    def _disconnect_matching(self, device_id: str, ip: str) -> int:
        alvo = [
            conn
            for conn in self._live
            if (device_id and conn.device_id == device_id)
            or (ip and conn.ip == ip)
        ]
        for conn in alvo:
            self._reject_and_close(conn, "acesso bloqueado no PC")
        return len(alvo)

    def _reject_and_close(self, conn: Conn, reason: str) -> None:
        async def _close() -> None:
            try:
                await asyncio.wait_for(
                    conn.send_json(MSG_INFO, {"error": reason}), timeout=2.0
                )
            except Exception:  # noqa: BLE001
                pass
            conn.close()

        try:
            task = asyncio.create_task(_close())
        except RuntimeError:
            conn.close()
            return
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def block_connection(
        self, device_id: str, ip: str, *, minutes: int | None = None
    ) -> float:
        """Bloqueia o aparelho/IP no PC e derruba conexoes e aprovacoes ativas."""
        expiry = self.trust.block(device_id, ip, minutes=minutes)
        self.trust.revoke_trust(device_id, ip)
        # Pedidos de aprovacao pendentes do mesmo aparelho/IP sao negados.
        for entry in list(self._approvals.values()):
            if (device_id and entry["device_id"] == device_id) or (
                ip and entry["ip"] == ip
            ):
                fut = entry["future"]
                if not fut.done():
                    fut.set_result(False)
        fechadas = self._disconnect_matching(device_id, ip)
        minutos = max(1, int(round((expiry - time.time()) / 60.0)))
        alvo = device_id or ip
        log(
            f"bloqueado no PC: {alvo} por {minutos} min "
            f"({fechadas} conexao(oes) encerrada(s))"
        )
        return expiry

    async def _session_limit_watch(
        self, key: int, conn: Conn, session: Session
    ) -> None:
        """Encerra a sessao quando passa do limite de duracao configurado."""
        try:
            minutos = float(self.trust.session_minutes or 0)
        except (TypeError, ValueError):
            minutos = 0.0
        if minutos <= 0:
            return
        restante = session.started_at + minutos * 60.0 - time.time()
        if restante > 0:
            try:
                await asyncio.sleep(restante)
            except asyncio.CancelledError:
                return
        log(
            f"limite de duracao atingido: {session.name} ({session.ip}) "
            f"apos {minutos:g} min"
        )
        try:
            await asyncio.wait_for(
                conn.send_json(
                    MSG_INFO,
                    {"error": "limite de duracao da sessao atingido no PC"},
                ),
                timeout=2.0,
            )
        except Exception:  # noqa: BLE001
            pass
        conn.close()

    def _set_warning(self, kind: str | None) -> None:
        """Muda o aviso global; cada stream envia o novo estado uma vez."""
        if kind == self._warning:
            return
        self._warning = kind
        # A captura nativa nao pode correr durante a tela segura: dxcam/GDI
        # podem ficar presos na troca de desktop (era o congelamento em 0 fps).
        self.grabber.pause_capture(kind == "secure_desktop")
        with self._warning_lock:
            self._warning_seq += 1
        if kind == "secure_desktop":
            log("tela protegida pelo Windows (UAC/bloqueio/login); avisando o app")
        elif kind == "admin_window":
            log("janela de administrador em primeiro plano; entrada pode ser ignorada")
        else:
            log("tela normalizada; video e controle remoto de volta")
        # Fase 2: conecta (ou solta) o caminho privilegiado. O agente confirma
        # se o primeiro plano e' mesmo o consent.exe antes de capturar.
        if self.secure is not None:
            try:
                self.secure.update(kind)
            except Exception as exc:  # noqa: BLE001
                log(f"servico de tela segura indisponivel: {exc}")

    def _secure_updated(self) -> None:
        """O estado do agente mudou (uac/elevated): manda o aviso de novo."""
        with self._warning_lock:
            self._warning_seq += 1

    # -------------------------------------------------------------- arquivos

    def _file_event(self, evento: dict) -> None:
        """Evento do canal de arquivos para a janela (no console, so' o log)."""
        if self._file_cb is not None:
            try:
                self._file_cb(evento)
                return
            except Exception:  # noqa: BLE001
                pass
        tipo = evento.get("kind")
        if tipo == "offer" and self._file_cb is None:
            # Sem janela nao ha como perguntar: recusa na hora (sem prender o
            # celular por 2 minutos) e registra no log.
            self.files.answer(int(evento.get("req", 0)), False)
            log(
                "arquivo oferecido recusado: abra a janela do Poltergeist "
                "para aceitar transferencias"
            )
            return
        if tipo == "saved":
            log(f"arquivo salvo: {evento.get('name')} (de {evento.get('from')})")
        elif tipo == "failed":
            log(f"arquivo falhou: {evento.get('name')}: {evento.get('error')}")

    def send_files(self, ip: str, paths: list[Path]) -> int:
        """Enfileira arquivos do PC para o aparelho `ip` (chamar dentro do loop)."""
        ofertas = self.files.queue(ip, [Path(p) for p in paths])
        if not ofertas:
            return 0
        conn = self._controls.get(ip)
        if conn is not None:
            asyncio.create_task(self._announce_files(conn, ofertas))
        log(
            f"{len(ofertas)} arquivo(s) na fila para {ip} "
            f"({sum(o.size for o in ofertas) / (1024 * 1024):.1f} MB)"
        )
        return len(ofertas)

    async def _announce_files(self, conn: Conn, ofertas: list) -> None:
        try:
            await conn.send_json(
                MSG_FILES_AVAILABLE,
                {
                    "count": len(ofertas),
                    "from": socket.gethostname(),
                    "first": ofertas[0].name,
                },
                drain=False,
            )
        except (ConnectionError, OSError):
            pass

    def answer_file_offer(self, req: int, accepted: bool) -> None:
        """Resposta da janela do PC a uma oferta do celular (no loop)."""
        self.files.answer(req, accepted)

    def file_rate(self) -> float:
        return self.files.rate_mbps

    def set_file_rate(self, mbps: float) -> None:
        self.files.set_rate_mbps(mbps)
        log(f"limite de arquivos: {'sem limite' if mbps <= 0 else f'{mbps:g} MB/s'}")

    # -------------------------------------------------------------- pareamento

    def pairing_host(self) -> str:
        bind = str(getattr(self.args, "bind", "0.0.0.0"))
        if bind not in ("0.0.0.0", "::", ""):
            return bind
        ips = local_ips()
        # Modo viagem: o celular esta' fora de casa, entao o QR precisa
        # apontar para o IP do Tailscale (o unico aceito pela politica).
        if self.trust.travel_mode:
            for ip in ips:
                if trust.is_tailscale_ip(ip):
                    return ip
        # Prefere um IP de LAN privado; Tailscale (100.64/10) fica por ultimo
        # porque o QR normalmente e lido com o celular na mesma rede Wi-Fi.
        for ip in ips:
            if _is_lan_ip(ip):
                return ip
        return ips[0]

    def create_pairing(self) -> tuple[str, float]:
        """Gera um token novo e devolve (uri, expira_em) sem imprimir nada.

        A janela usa este caminho; o console usa `show_pairing`, que desenha o
        QR no terminal e salva pair.png.
        """
        if not self.fingerprint:
            return "", 0.0
        # Um novo QR invalida os anteriores: se um deles vazou, deixa de valer.
        self.tokens.clear()
        item = self.tokens.create()
        host = self.pairing_host()
        uri = security.pairing_uri(
            host, self.args.port, self.fingerprint, item.token, socket.gethostname()
        )
        self.last_pairing_uri = uri
        self.last_pairing_expires = item.expires
        return uri, item.expires

    def show_pairing(self, open_image: bool = False) -> str:
        """Gera um token novo e mostra o QR (console + pair.png)."""
        uri, _expires = self.create_pairing()
        if not uri:
            print(
                "pareamento por QR indisponivel: o TLS esta desligado (--no-tls).\n"
                "Ligue o TLS para o app conseguir fixar a chave do PC."
            )
            return ""

        host = self.pairing_host()
        print()
        print("=" * 62)
        print(" PAREAMENTO POR QR")
        print(f" Aparelho: {socket.gethostname()}  ({host}:{self.args.port})")
        print(f" Valido por {int(self.tokens.ttl)}s e somente UMA vez.")
        print("=" * 62)
        print(uri)
        print()
        _print_qr(uri)
        if _save_pair_image(uri, PAIR_IMAGE_PATH):
            print(f"QR salvo em {PAIR_IMAGE_PATH}")
        if open_image:
            try:
                os.startfile(PAIR_IMAGE_PATH)  # type: ignore[attr-defined]
            except OSError as exc:
                log(f"nao consegui abrir {PAIR_IMAGE_PATH}: {exc}")
        return uri

    def session_list(self) -> list[dict]:
        """Sessoes ativas (para a janela do PC)."""
        agora = time.time()
        return [
            {
                "name": s.name,
                "ip": s.ip,
                "seconds": int(max(0, agora - s.started_at)),
                "device_id": s.device_id,
            }
            for s in self._sessions.values()
        ]

    def print_devices(self) -> None:
        recs = self.devices.all()
        if not recs:
            print("nenhum aparelho pareado.")
            return
        print(f"{len(recs)} aparelho(s) pareado(s):")
        for rec in recs:
            quando = datetime.fromtimestamp(rec.created).strftime("%d/%m/%Y %H:%M")
            visto = (
                datetime.fromtimestamp(rec.last_seen).strftime("%d/%m/%Y %H:%M")
                if rec.last_seen
                else "nunca"
            )
            print(f"  {rec.id}  {rec.name:<16}  pareado em {quando}  ultimo uso {visto}")

    def disconnect_device(self, device_id: str) -> int:
        """Encerra na hora as conexoes (controle e arquivos) do aparelho."""
        alvo = [conn for conn in self._live if conn.device_id == device_id]
        for conn in alvo:
            conn.close()
        if alvo:
            log(f"aparelho {device_id} revogado: {len(alvo)} conexao(oes) encerrada(s)")
        return len(alvo)

    def disconnect_all(self) -> int:
        """Encerra todas as conexoes autenticadas (ao esquecer aparelhos)."""
        conns = list(self._live)
        for conn in conns:
            conn.close()
        return len(conns)

    def forget_devices(self) -> None:
        quantidade = len(self.devices.all())
        self.devices.clear()
        self.tokens.clear()
        self.trust.clear_networks()
        fechadas = self.disconnect_all()
        log(
            f"{quantidade} aparelho(s) pareado(s) esquecido(s); "
            f"{fechadas} conexao(oes) encerrada(s); QR antigos invalidados"
        )
        print(f"{quantidade} aparelho(s) esquecido(s).")

    def request_pairing(self, open_image: bool = True) -> None:
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.show_pairing, open_image)

    def request_devices(self) -> None:
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.print_devices)

    def request_forget(self) -> None:
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.forget_devices)

    def request_stop(self) -> None:
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.stop)

    def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()

    def start_console(self) -> None:
        """Comandos no console: q = novo QR, d = aparelhos, x = sair."""
        if getattr(self.args, "no_console", False):
            return
        if sys.stdin is None or not sys.stdin.isatty():
            return
        print("Comandos: q = novo QR de pareamento | d = aparelhos | x = sair")

        def reader() -> None:
            try:
                for line in sys.stdin:
                    cmd = line.strip().lower()
                    if self.loop is None:
                        break
                    if cmd in ("q", "qr", "p", "pair", "parear"):
                        self.loop.call_soon_threadsafe(self.show_pairing, False)
                    elif cmd in ("d", "devices", "aparelhos"):
                        self.loop.call_soon_threadsafe(self.print_devices)
                    elif cmd in ("x", "sair", "quit", "exit"):
                        self.loop.call_soon_threadsafe(self.stop)
                        break
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=reader, name="lc-console", daemon=True).start()

    def start_tray(self) -> None:
        if getattr(self.args, "no_tray", False):
            return
        try:
            import tray as tray_module

            self.tray = tray_module.start(self)
        except Exception as exc:  # noqa: BLE001
            log(f"aviso: icone de bandeja indisponivel ({exc})")
            self.tray = None

    # -------------------------------------------------------------- video

    @staticmethod
    def _even(value: int) -> int:
        return value - (value % 2)

    @classmethod
    def _target_size(cls, session: Session, mon: dict) -> tuple[int, int]:
        """Resolucao codificada: largura pedida, altura pela proporcao da tela."""
        src_w = max(1, int(mon["width"]))
        src_h = max(1, int(mon["height"]))
        out_w = session.width if 0 < session.width < src_w else src_w
        out_w = max(16, cls._even(out_w))
        out_h = max(16, cls._even(int(round(src_h * out_w / src_w))))
        return out_w, out_h

    def _choose_video(
        self,
        pref: str,
        offers: tuple[str, ...],
        *,
        data_saver: bool = False,
        hevc_decode: bool = False,
    ) -> str:
        """Codec inicial: H.264 e' o padrao; HEVC so' a pedido do app/CLI.

        HEVC ("economia de dados") exige encoder por hardware na maquina
        (detectado em `encoder_hevc`), o aparelho conseguir decodificar HEVC
        (anunciado na lista `video` ou em `hevc_decode`) e o pedido explicito
        (`data_saver` no HELLO ou `--video hevc`). App antigo nunca manda
        `data_saver` e continua recebendo H.264/JPEG.
        """
        pref = str(pref or "auto").strip().lower()
        if pref == "jpeg":
            return "jpeg"
        tem_h264 = _selected_encoder(self, "h264") is not None
        tem_hevc = _selected_encoder(self, "hevc") is not None
        pode_h264 = tem_h264 and "h264" in offers
        pode_hevc = tem_hevc and ("hevc" in offers or hevc_decode)
        if pref == "h264":
            return "h264" if pode_h264 else "jpeg"
        if pref == "hevc":
            # Preferencia explicita do servidor: HEVC se der, senao H.264.
            if pode_hevc:
                return "hevc"
            return "h264" if pode_h264 else "jpeg"
        # auto: H.264 e' o padrao. HEVC somente quando o app pede
        # "economia de dados" e as duas pontas tem suporte.
        if data_saver and pode_hevc:
            return "hevc"
        return "h264" if pode_h264 else "jpeg"

    def _data_saver_ok(self, session: Session) -> bool:
        """Dá para oferecer HEVC ("economia de dados") nesta sessao?

        Exige encoder HEVC por hardware no PC (o servidor so' detecta
        QSV/NVENC/AMF) e o aparelho conseguir decodificar HEVC.
        """
        return (
            _selected_encoder(self, "hevc") is not None
            and ("hevc" in session.video_offers or session.hevc_decode)
        )

    def _screen_payload(
        self, session: Session, monitors: list[dict]
    ) -> dict:
        index = session.monitor if 0 < session.monitor < len(monitors) else 1
        index = max(0, min(index, len(monitors) - 1))
        mon = monitors[index]
        view_w, view_h = self._target_size(session, mon)
        try:
            secure_ok = bool(self.secure is not None and self.secure.installed())
        except Exception:  # noqa: BLE001 - SCM indisponivel nao derruba o video
            secure_ok = False
        secure_caps: dict = {}
        if secure_ok and self.secure is not None:
            # Sem I/O no loop: `_screen_payload` roda dentro do laco de video.
            # A atualizacao das capacidades e' feita em thread na conexao.
            try:
                secure_caps = self.secure.caps_cached()
            except Exception:  # noqa: BLE001 - consulta e' opcional
                secure_caps = {}
        # Mira do gamepad (Fase 2): janela em primeiro plano normalizada para a
        # captura; o app aponta o cursor a partir do centro dela. App antigo
        # ignora a chave; servidor antigo nao manda (o app usa o centro da tela).
        try:
            fg = wininput.fg_rect_norm(
                (mon["left"], mon["top"], mon["width"], mon["height"]),
                wininput.foreground_client_rect(),
            )
        except Exception:  # noqa: BLE001 - mira e' opcional
            fg = (0.0, 0.0, 1.0, 1.0)
        payload = {
            "name": socket.gethostname(),
            "version": VERSION,
            "w": mon["width"],
            "h": mon["height"],
            "fg": [round(v, 4) for v in fg],
            "monitor": index,
            "monitors": max(0, len(monitors) - 1),
            "tls": self.tls_enabled,
            "codec": session.video,
            "encoder": _selected_encoder(self, session.video) or "",
            # Modo so' touchpad (Fase 1): o servidor entende `video:"off"`.
            # App novo usa para detectar servidor antigo (ausencia = nao).
            "video_off_ok": True,
            # App novo so' habilita "Economia de dados" (HEVC) se o PC tiver
            # encoder HEVC por hardware e o aparelho decodificar HEVC. App
            # antigo ignora as chaves; servidor antigo nao as manda.
            "data_saver_ok": self._data_saver_ok(session),
            "data_saver": session.data_saver,
            "fps": session.fps,
            "bitrate": session.bitrate,
            "vw": view_w,
            "vh": view_h,
            # Canal de arquivos disponivel (app novo mostra o botao). App
            # antigo ignora as chaves; servidor antigo nao manda nenhuma delas.
            "files_ok": True,
            "files": self.files.pending_count(session.ip),
            # Area de transferencia (texto). O app novo mostra o botao; app
            # antigo ignora a chave.
            "clip_ok": clipboard.available(),
            # Audio do PC (Opus). O app novo mostra o botao de som; app antigo
            # ignora a chave e o servidor nao captura nada ate' ser pedido.
            "audio_ok": bool(audio is not None and audio.available()),
            # Fase 2: o servico de tela segura esta' rodando? `secure_uac_ok`
            # diz que o app pode pedir o video do UAC; `secure_uac_input_ok`
            # (Fase 3) diz que o celular pode APROVAR o UAC. Servidor antigo
            # nao manda as chaves novas; o app trata ausencia como desligado.
            "secure_ok": secure_ok,
            "secure_uac_ok": secure_ok,
            "secure_uac_input_ok": bool(secure_caps.get("uac")),
            "secure_elevated_input_ok": bool(secure_caps.get("elevated")),
            # Hardening: o modo desliga sozinho depois deste tempo sem uso.
            "secure_idle_minutes": int(secure_caps.get("idle_minutes") or 0),
        }
        if self.dns_name:
            # Nome estavel no Tailscale (`<maquina>.<tailnet>.ts.net`). App novo
            # guarda e oferece para conectar; app antigo ignora a chave.
            payload["dns"] = self.dns_name
        macs_wol = getattr(self, "wol_macs", None) or []
        if macs_wol:
            # MACs para Wake-on-LAN. Chave opcional: app/servidor antigo ignora.
            payload["wol_macs"] = list(macs_wol)
        return payload

    def _detect_dns(self) -> str:
        """Nome MagicDNS do PC, ou "" (nunca derruba o boot)."""
        try:
            nome = magicdns.detect()
        except Exception as exc:  # noqa: BLE001 - consulta e' opcional
            log(f"aviso: MagicDNS indisponivel ({exc!r})")
            return ""
        if nome:
            log(f"MagicDNS: {nome}")
        return nome

    @staticmethod
    def _cursor_norm(bbox: tuple[int, int, int, int]) -> tuple[int, int]:
        bx, by, bw, bh = bbox
        cx, cy = wininput.cursor_pos()
        nx = int(max(0, min(65535, (cx - bx) / max(1, bw) * 65535)))
        ny = int(max(0, min(65535, (cy - by) / max(1, bh) * 65535)))
        return nx, ny

    async def _send_warning(
        self, conn: Conn, seq: int, sent: bool
    ) -> tuple[int, bool]:
        """Aviso de tela protegida/janela elevada, so quando o estado muda.

        Na Fase 2 o aviso tambem informa o que o servico permite fazer:
        `control` = none/view/input e, no UAC, `uac` = true quando o agente
        confirmou o `consent.exe`. Sem essa confirmacao, `uac` fica false.
        """
        with self._warning_lock:
            if self._warning_seq == seq:
                return seq, sent
            seq = self._warning_seq
            warn = self._warning
        if warn is None and not sent:
            return seq, False
        payload: dict[str, object] = {"warn": warn or "", "on": warn is not None}
        if warn is not None:
            info = self.secure.snapshot() if self.secure is not None else None
            uac = bool(info and info.get("uac"))
            control = "none"
            if self.secure is not None and info is not None:
                if uac or info.get("elevated"):
                    control = "input" if self.secure.input_allowed() else (
                        "view" if uac else "none"
                    )
            payload["control"] = control
            if warn == "secure_desktop":
                payload["uac"] = uac
                # Fase 4: o agente e' a autoridade sobre o `consent.exe`; o
                # snapshot do link pode chegar atrasado (ou faltar) na troca
                # para o desktop seguro. Perguntar sempre que houver link
                # evita o aviso sair sem `uac_req` e o app ficar preso no
                # banner sem o cartao. O agente responde `not_uac` fora do
                # UAC e o aviso continua como estava.
                if self.secure is not None:
                    try:
                        # A leitura do `consent.exe` (UI Automation no desktop
                        # seguro) pode demorar e travar o aviso junto com o
                        # video. Limite curto: o cartao chega em segundo plano.
                        pedido = await asyncio.wait_for(
                            asyncio.to_thread(self.secure.uac_info), timeout=2.0
                        )
                    except asyncio.TimeoutError:
                        log("leitura do UAC demorou; detalhes seguem em segundo plano")
                        self._push_uac_later(conn)
                    except Exception as exc:  # noqa: BLE001
                        if "nao ha UAC" not in str(exc):
                            log(f"detalhes do UAC indisponiveis: {exc}")
                    else:
                        if pedido:
                            payload["uac_req"] = pedido
                            if pedido.get("token") and pedido.get("can_decide"):
                                payload["uac"] = True
                                payload["control"] = (
                                    "input"
                                    if self.secure.input_allowed()
                                    else "view"
                                )
        drain = conn.backlog() < FLOW_LOW_BYTES
        await conn.send_json(MSG_INFO, payload, drain=drain)
        return seq, warn is not None

    def _push_uac_later(self, conn: Conn) -> None:
        """Envia o cartao do UAC assim que a leitura do `consent.exe` terminar.

        A leitura pode passar do limite do aviso. Nesse caso o app ja' sabe que
        ha um UAC (INFO com `uac`), mas so' mostra o cartao quando chegam os
        detalhes. Empurrar aqui evita depender de o app pedir `refresh`.
        """
        if self.secure is None:
            return

        async def _late() -> None:
            try:
                info = await asyncio.to_thread(self.secure.uac_info)
            except Exception:  # noqa: BLE001
                return
            if not info:
                return
            token = info.get("token")
            decide = bool(info.get("can_decide")) and bool(token)
            if decide:
                try:
                    control = (
                        "input" if self.secure.input_allowed() else "view"
                    )
                    await conn.send_json(
                        MSG_INFO,
                        {
                            "warn": "secure_desktop",
                            "on": True,
                            "uac": True,
                            "control": control,
                            "uac_req": info,
                        },
                        drain=False,
                    )
                except Exception:  # noqa: BLE001
                    return
            try:
                await conn.send_json(
                    MSG_UAC, {"t": "info", "info": info}, drain=False
                )
            except Exception:  # noqa: BLE001
                pass

        try:
            asyncio.get_running_loop().create_task(_late())
        except RuntimeError:
            pass

    async def stream(self, conn: Conn, session: Session) -> None:
        """Escolhe H.264/HEVC ou JPEG e mantem o video ate' a conexao cair.

        Se o encoder falhar no meio da sessao (driver/GPU), a sessao cai
        automaticamente: HEVC tenta H.264 (se o app suportar) e depois JPEG;
        H.264 vai para JPEG. O app e' avisado por SCREEN.
        """
        while True:
            # UAC: o quadro vem do agente em JPEG, mesmo que o app tenha
            # escolhido H.264/HEVC. Ao voltar ao desktop normal, o codec
            # preferido e' retomado (o encoder recebe um keyframe novo).
            secure_active = self.secure is not None and self.secure.video_active()
            if session.video == "off":
                # So' touchpad: nenhuma captura/encode/envio de video normal.
                # O UAC so' aparece se o app pedir "Ver tela" (secure_view).
                if secure_active and session.secure_view:
                    await self._stream_jpeg(conn, session, force_secure=True)
                    continue
                await self._stream_off(conn, session)
                continue
            if secure_active:
                await self._stream_jpeg(conn, session, force_secure=True)
                continue
            codec = session.video
            if codec in ("h264", "hevc") and _selected_encoder(self, codec) is not None:
                try:
                    await self._stream_h264(conn, session)
                except VideoUnavailable as exc:
                    rotulo = _codec_label(codec)
                    # HEVC e' opcional: se falhou, tenta H.264 antes do JPEG.
                    proximo = "jpeg"
                    if (
                        codec == "hevc"
                        and "h264" in session.video_offers
                        and _selected_encoder(self, "h264") is not None
                    ):
                        proximo = "h264"
                    if proximo == "h264":
                        log(f"video {rotulo} falhou ({exc}); tentando H.264")
                    else:
                        log(f"video {rotulo} falhou ({exc}); continuando em JPEG")
                    session.video = proximo
                    if proximo != "hevc":
                        session.data_saver = False
                    try:
                        await self.grabber.stop_feeder_now()
                    except Exception:  # noqa: BLE001 - segue no fallback de qualquer jeito
                        pass
                    try:
                        await asyncio.wait_for(
                            asyncio.to_thread(self.grabber.invalidate_video), timeout=6.0
                        )
                    except Exception:  # noqa: BLE001 - segue de qualquer jeito
                        pass
                    try:
                        await conn.send_json(
                            MSG_SCREEN,
                            self._screen_payload(session, session.monitors),
                            drain=False,
                        )
                    except (ConnectionError, OSError):
                        return
                    continue
                # Saiu do loop de video: o app pediu outro codec/JPEG.
                continue
            await self._stream_jpeg(conn, session)

    async def _drop_secure_link(self) -> None:
        """Solta o link da tela segura sem prender o loop de video.

        `invalidate()` fecha o pipe e pode demorar; roda em thread com limite
        para que o dispatcher volte ao codec normal mesmo se o broker travar.
        """
        if self.secure is None:
            return
        try:
            await asyncio.wait_for(
                asyncio.to_thread(self.secure.invalidate), timeout=2.0
            )
        except Exception:  # noqa: BLE001 - o video nao pode parar por isso
            pass

    async def _stream_off(self, conn: Conn, session: Session) -> None:
        """Modo so' touchpad: mantem avisos/entrada sem capturar nem enviar video.

        Nao toca no grabber. Fica de olho no pedido de "Ver tela" do UAC
        (`secure_view`) para o dispatcher chamar o caminho da tela segura, e
        limpa o pedido quando o aviso de tela protegida some.
        """
        warning_seq = -1
        # Primeiro laco sempre manda o estado do aviso (reconexao/entrada no
        # modo): o app precisa saber se ha UAC pendente.
        warning_sent = True
        while session.video == "off":
            if (
                session.secure_view
                and self.secure is not None
                and self.secure.video_active()
            ):
                return
            if session.secure_view and self._warning != "secure_desktop":
                # UAC terminou: volta ao off e esquece o "Ver tela".
                session.secure_view = False
            warning_seq, warning_sent = await self._send_warning(
                conn, warning_seq, warning_sent
            )
            await asyncio.sleep(0.05)

    async def _stream_jpeg(
        self, conn: Conn, session: Session, *, force_secure: bool = False
    ) -> None:
        # UAC vem do agente a no maximo 15 fps: o quadro cru (BGRA) e' grande e
        # o pipe local nao precisa acompanhar o fps do video normal.
        interval = 1.0 / max(1, min(session.fps, 15) if force_secure else session.fps)
        last_sent = 0.0
        last_cursor: tuple[int, int] | None = None
        frames = 0
        mark = time.perf_counter()
        congested = False
        warning_seq = -1
        # `True` forca o envio do estado atual no primeiro quadro (mesmo que
        # seja "sem aviso"): numa reconexao/volta do UAC o app precisa saber
        # que a tela normalizou para fechar banner e confirmacao pendentes.
        warning_sent = True
        # Quadro anterior do UAC (JPEG + tag do pedido, para nao reenviar
        # imagem parada) e controle de log de falha do caminho privilegiado.
        last_secure: tuple[bytes, int] | None = None
        secure_fail_at = 0.0
        secure_frame_at = time.perf_counter()
        secure_tag = 0

        while True:
            if force_secure and not (
                self.secure is not None and self.secure.video_active()
            ):
                # O UAC terminou: o dispatcher retoma o codec preferido.
                return
            if not force_secure and session.video == "off":
                return
            if (
                force_secure
                and session.video == "off"
                and not session.secure_view
            ):
                # O app desligou o "Ver tela": volta para o modo off.
                return
            if not force_secure and session.video in ("h264", "hevc") and (
                _selected_encoder(self, session.video) is not None
            ):
                # O app pediu H.264/HEVC: volta para o dispatcher de codec.
                return
            t0 = time.perf_counter()
            # O preset pode mudar em tempo real (`{"t":"r","fps":...}`): reler
            # aqui evita continuar no ritmo antigo ate' a conexao cair.
            interval = 1.0 / max(1, session.fps)

            # Aviso antes do controle de fluxo: nao pode ficar preso no video.
            warning_seq, warning_sent = await self._send_warning(
                conn, warning_seq, warning_sent
            )

            # Cliente lento: pular o frame e' melhor que enfileira-lo. Capturar e
            # codificar adiantaria um quadro que so chegaria ainda mais atrasado.
            if conn.backlog() > FLOW_HIGH_BYTES:
                if not congested:
                    congested = True
                    log(f"rede lenta ({conn.backlog() // 1024} KB na fila); pulando frames")
                await asyncio.sleep(interval)
                continue
            if congested:
                congested = False
                log("rede recuperada")

            secure = bool(self.secure is not None and self.secure.video_active())
            if force_secure and not secure:
                # UAC terminou entre a checagem e a captura: nunca cai na
                # captura normal do desktop (principalmente no modo off).
                return
            if secure:
                # UAC: o agente (SYSTEM) captura o desktop seguro e manda BGRA
                # cru; aqui so' codificamos em JPEG, fora do processo privilegiado.
                try:
                    res = await asyncio.wait_for(
                        asyncio.to_thread(
                            self.secure.capture,
                            session.width,
                            session.quality,
                            session.fps,
                        ),
                        timeout=CAPTURE_TIMEOUT,
                    )
                except TimeoutError:
                    # O agente pode cair no meio de um CAPTURE e o link fica
                    # esperando para sempre: solta e volta ao video normal.
                    if time.perf_counter() - secure_fail_at >= 5.0:
                        secure_fail_at = time.perf_counter()
                        log("captura do UAC travou; soltando o link da tela segura")
                    await self._drop_secure_link()
                    res = None
                except Exception as exc:  # noqa: BLE001
                    if time.perf_counter() - secure_fail_at >= 5.0:
                        secure_fail_at = time.perf_counter()
                        log(f"captura do UAC falhou: {exc}")
                    self.secure.invalidate()
                    res = None
                if res is not None:
                    jpeg, secure_tag = res
                    # O tag faz parte da comparacao: um prompt novo com a
                    # mesma imagem ainda precisa ser reenviado para o app.
                    changed = (jpeg, secure_tag) != last_secure
                    last_secure = (jpeg, secure_tag)
                    secure_frame_at = time.perf_counter()
                else:
                    jpeg = None
                    secure_tag = 0
                    changed = False
                    # Nenhum quadro da tela segura durante todo esse tempo:
                    # o desktop ja' voltou mas o link ficou preso.
                    if (
                        force_secure
                        and time.perf_counter() - secure_frame_at > SECURE_VIDEO_IDLE
                    ):
                        log("tela segura sem quadros; voltando ao video normal")
                        await self._drop_secure_link()
                        return
                bbox = wininput.virtual_bounds()
            else:
                # A troca para o desktop seguro pode prender o Desktop
                # Duplication; sem timeout o loop nao volta para avisar o app
                # nem para usar o caminho do agente.
                try:
                    jpeg, changed = await asyncio.wait_for(
                        self.grabber.capture(session.width, session.quality),
                        timeout=CAPTURE_TIMEOUT,
                    )
                except TimeoutError:
                    jpeg, changed = None, False
                last_secure = None
                secure_tag = 0
                bbox = self.grabber.bbox
            now = time.perf_counter()
            nx, ny = self._cursor_norm(bbox)

            # Buffer baixo: esperar o drain (detecta quedas de conexao e limita a
            # memoria). Buffer alto: so escrever, sem segurar o loop.
            drain = conn.backlog() < FLOW_LOW_BYTES

            # cursor anda mesmo com a tela parada: mensagem minuscula so pra ele
            if last_cursor != (nx, ny):
                await conn.send(MSG_CURSOR, struct.pack(">HH", nx, ny), drain=drain)
                last_cursor = (nx, ny)

            if jpeg is not None and (changed or now - last_sent >= KEEPALIVE):
                if secure and session.secure_tag:
                    await conn.send(
                        MSG_VIDEO_SECURE,
                        struct.pack(">HHQ", nx, ny, secure_tag) + jpeg,
                        drain=drain,
                    )
                else:
                    await conn.send(
                        MSG_VIDEO, struct.pack(">HH", nx, ny) + jpeg, drain=drain
                    )
                if session.video != "off":
                    # Modo so' touchpad reporta fps/kbps zerados no MSG_STATS;
                    # quadros do UAC vistos em "Ver tela" nao contam como video.
                    session.stat_frames += 1
                    session.stat_bytes += len(jpeg)
                last_sent = now
                frames += 1

                if frames % 60 == 0:
                    elapsed = time.perf_counter() - mark
                    backend = "UAC (agente)" if secure else self.grabber.backend
                    grab_ms = 0.0 if secure else self.grabber.last_grab_ms
                    log(
                        f"video: {frames / max(elapsed, 0.001):4.1f} fps "
                        f"| {backend} "
                        f"| {grab_ms:4.1f} ms "
                        f"| {len(jpeg) / 1024:5.0f} KB/frame"
                    )
                    frames = 0
                    mark = time.perf_counter()

            wait = interval - (time.perf_counter() - t0)
            await asyncio.sleep(wait if wait > 0 else 0.01)

    async def _stream_h264(self, conn: Conn, session: Session) -> None:
        """Video H.264/HEVC: captura sobreposta ao encode, sempre no quadro mais novo."""
        codec = session.video if session.video in ("h264", "hevc") else "h264"
        rotulo = _codec_label(codec)
        encoder_name = _selected_encoder(self, codec) or "auto"
        interval = 1.0 / max(1, session.fps)
        frames = 0
        mark = time.perf_counter()
        congested = False
        warning_seq = -1
        # Ver `_stream_jpeg`: o primeiro quadro sempre leva o estado do aviso,
        # para o app limpar banner/confirmacao de uma sessao anterior.
        warning_sent = True
        force_key = True
        erros_encode = 0
        # O app pode conectar/reconectar com o encoder ja' configurado: o CSD
        # antigo ja' foi consumido, entao precisa ser reenviado ou o decoder
        # nunca sai do lugar (tela congelada no ultimo quadro).
        resend_csd = True

        ultimo_pacote = time.perf_counter()

        log(
            f"video {rotulo}: {encoder_name} | {session.width}px "
            f"{session.fps}fps {session.bitrate // 1000} kbps"
        )
        # Consome o quadro mais novo deixado pela thread de captura. Se ela ja'
        # tiver capturado outro durante o encode, o antigo e' descartado: o
        # atraso nunca acumula e captura/encode ficam sobrepostos.
        last_seq = -1
        loop = asyncio.get_running_loop()
        frame_event = asyncio.Event()

        def _novo_quadro() -> None:
            try:
                loop.call_soon_threadsafe(frame_event.set)
            except RuntimeError:
                # Loop fechado: a conexao ja' caiu.
                pass

        # Reconexao instantanea: a captura H.264 fica viva por um tempo de
        # graca depois que a conexao cai (release no finally).
        await self.grabber.acquire_h264_feeder()
        try:
            # O pool de captura pode estar preso num encode que nao voltou
            # (troca para o desktop seguro). O limite evita congelar a tela.
            try:
                await asyncio.wait_for(
                    self.grabber.prepare_h264_capture(), timeout=5.0
                )
            except TimeoutError as exc:
                raise VideoUnavailable(
                    "thread de captura nao subiu a tempo"
                ) from exc
            except Exception as exc:  # noqa: BLE001 - sem a thread, cai para JPEG
                raise VideoUnavailable(f"captura em thread falhou: {exc!r}") from exc

            self.grabber.set_feeder_notify(_novo_quadro)

            # Primeiro quadro instantaneo: se o encoder rodou ha' pouco, manda
            # o ultimo IDR + SPS/PPS guardados antes de pedir um IDR novo. O
            # app mostra a imagem na hora e o decoder se alinha no keyframe
            # fresco que vem em seguida (os P-frames velhos sao descartados).
            if session.monitors:
                cached = None
                try:
                    mon = session.monitors[session.monitor]
                    vw, vh = self._target_size(session, mon)
                    cached = self.grabber.cached_keyframe(vw, vh, codec=codec)
                except Exception:  # noqa: BLE001 - cache e' opcional
                    cached = None
                if cached is not None and h264 is not None:
                    packets, csd = cached
                    nx, ny = self._cursor_norm(self.grabber.bbox)
                    await conn.send(
                        MSG_VIDEO_CONFIG,
                        h264.csd_for(vw, vh, csd, codec=codec),
                        drain=False,
                    )
                    header = struct.pack(">HHB", nx, ny, 1)
                    for pacote in packets:
                        await conn.send(MSG_VIDEO_H264, header + pacote, drain=False)
                    resend_csd = False
                    ultimo_pacote = time.perf_counter()

            while True:
                if session.video != codec:
                    # O app pediu outro codec/JPEG: sai para o dispatcher trocar.
                    return
                if self.secure is not None and self.secure.video_active():
                    # UAC: o dispatcher passa a usar os quadros do agente.
                    return
                # Relê o preset a cada quadro: trocar de 60 para 30 fps nao pode
                # continuar enviando no ritmo antigo.
                interval = 1.0 / max(1, session.fps)
                self.grabber.set_feeder_fps(session.fps)

                warning_seq, warning_sent = await self._send_warning(
                    conn, warning_seq, warning_sent
                )

                if session.key_request:
                    session.key_request = False
                    force_key = True
                    resend_csd = True

                if conn.backlog() > FLOW_HIGH_BYTES:
                    if not congested:
                        congested = True
                        log(
                            f"rede lenta ({conn.backlog() // 1024} KB na fila); "
                            "pulando captura H.264"
                        )
                    # A thread de captura continua rodando: ao recuperar, o
                    # proximo quadro consumido ja' e' o mais novo da tela.
                    force_key = True
                    last_seq = -1
                    await self._sleep_until(time.perf_counter() + interval)
                    continue
                if congested:
                    congested = False
                    log("rede recuperada")

                raw, seq = self.grabber.latest_h264_frame()
                if raw is None or seq == last_seq:
                    # Nao ha' quadro novo ainda: espera o aviso da thread de
                    # captura em vez de dormir um intervalo inteiro (a 60 fps
                    # isso consumiria so' metade dos quadros). O cursor tem
                    # task propria (`cursor_loop`), entao nao depende disto.
                    frame_event.clear()
                    raw, seq = self.grabber.latest_h264_frame()
                    if raw is None or seq == last_seq:
                        try:
                            await asyncio.wait_for(
                                frame_event.wait(), timeout=interval * 2
                            )
                        except TimeoutError:
                            pass
                        raw, seq = self.grabber.latest_h264_frame()
                    if raw is None or seq == last_seq:
                        # Captura travada/indisponivel: religa a thread se ela
                        # morreu (outra conexao pode ter encerrado) e nao gira
                        # em falso.
                        if not self.grabber.h264_capture_alive():
                            try:
                                await asyncio.wait_for(
                                    self.grabber.prepare_h264_capture(), timeout=5.0
                                )
                                self.grabber.set_feeder_notify(_novo_quadro)
                                self.grabber.set_feeder_fps(session.fps)
                            except TimeoutError as exc:
                                raise VideoUnavailable(
                                    "thread de captura nao subiu a tempo"
                                ) from exc
                            except Exception as exc:  # noqa: BLE001
                                raise VideoUnavailable(
                                    f"captura em thread falhou: {exc!r}"
                                ) from exc
                        await self._sleep_until(
                            time.perf_counter() + min(interval, 0.05)
                        )
                        continue
                last_seq = seq

                nx, ny = self._cursor_norm(self.grabber.bbox)

                if not raw.changed and not force_key:
                    # Tela parada e sem keyframe pendente: nao ha' o que codificar.
                    continue

                pediu_key = force_key
                try:
                    chunk = await asyncio.wait_for(
                        self.grabber.encode_h264_frame(
                            raw,
                            session.width,
                            session.fps,
                            session.bitrate,
                            force_key,
                            low_latency=session.low_latency,
                            codec=codec,
                        ),
                        timeout=CAPTURE_TIMEOUT,
                    )
                except TimeoutError:
                    # Troca para o desktop seguro: deixa o dispatcher ver o UAC
                    # no proximo laco (o aviso ja' sai antes da captura).
                    erros_encode += 1
                    if erros_encode >= 3:
                        raise VideoUnavailable(
                            f"encoder {rotulo} parou de responder"
                        ) from None
                    force_key = True
                    continue
                erros_encode = 0
                if pediu_key:
                    # A fila assincrona do encoder (QSV) pode devolver P-frames
                    # da sequencia antiga antes do IDR novo. Quem acabou de
                    # (re)conectar nao tem essas referencias: descarta ate' o
                    # keyframe chegar (continua pedindo).
                    key_idx = None
                    if h264 is not None:
                        for i, pacote in enumerate(chunk.packets):
                            if h264.is_keyframe(pacote, codec):
                                key_idx = i
                                break
                    if key_idx is None:
                        force_key = True
                        continue
                    if key_idx > 0 or not chunk.keyframe:
                        chunk = VideoChunk(
                            chunk.packets[key_idx:],
                            chunk.csd,
                            True,
                            chunk.width,
                            chunk.height,
                            chunk.work_ms,
                        )
                force_key = False

                csd = chunk.csd
                if csd is None and resend_csd:
                    csd = self.grabber.current_csd()
                if csd is not None and h264 is not None and chunk.width >= 16:
                    await conn.send(
                        MSG_VIDEO_CONFIG,
                        h264.csd_for(chunk.width, chunk.height, csd, codec=codec),
                        drain=False,
                    )
                    resend_csd = False

                if chunk.packets:
                    agora_pacote = time.perf_counter()
                    silencio = agora_pacote - ultimo_pacote
                    if silencio >= 0.5:
                        # Diagnostico barato: mostra quando o video acorda depois de
                        # um periodo parado (util para "tela travada" no uso real).
                        log(
                            f"video retomou apos {silencio:.1f}s parado "
                            f"({len(chunk.packets)} pacotes, {self.grabber.backend})"
                        )
                    if self._input_at and agora_pacote - self._input_at < 2.0:
                        atraso = (agora_pacote - self._input_at) * 1000
                        log(f"resposta a entrada: {atraso:.0f} ms ({self.grabber.backend})")
                        self._input_at = 0.0
                    ultimo_pacote = agora_pacote
                    bytes_bloco = sum(len(p) for p in chunk.packets)
                    header = struct.pack(">HHB", nx, ny, 1 if chunk.keyframe else 0)
                    for pacote in chunk.packets:
                        await conn.send(MSG_VIDEO_H264, header + pacote, drain=False)
                    frames += len(chunk.packets)
                    session.stat_frames += 1
                    session.stat_bytes += bytes_bloco
                    if session.stat_encode_ms <= 0:
                        session.stat_encode_ms = chunk.work_ms
                    else:
                        session.stat_encode_ms = (
                            session.stat_encode_ms * 0.8 + chunk.work_ms * 0.2
                        )

                    if frames >= 120:
                        elapsed = time.perf_counter() - mark
                        kb = bytes_bloco / 1024
                        log(
                            f"video {rotulo}: {frames / max(elapsed, 0.001):4.1f} fps "
                            f"| {chunk.width}x{chunk.height} "
                            f"| {self.grabber.backend} "
                            f"| {chunk.work_ms:4.1f} ms | {kb:5.1f} KB/bloco"
                        )
                        frames = 0
                        mark = time.perf_counter()
        finally:
            self.grabber.clear_feeder_notify(_novo_quadro)
            # Troca para JPEG/UAC encerra na hora (o pool/GDI precisa da
            # camera); queda de conexao mantem a captura viva pela graca para
            # a reconexao sair no primeiro quadro.
            keep_alive = session.video == codec and not (
                self.secure is not None and self.secure.video_active()
            )
            await self.grabber.release_h264_feeder(
                FEEDER_GRACE if keep_alive else 0.0
            )

    def _send_screen(self, conn: Conn, session: Session) -> None:
        """Agenda o SCREEN (a conexao ja existe); nao segura o loop de video."""
        if not session.monitors:
            return
        try:
            payload = self._screen_payload(session, session.monitors)
        except Exception:  # noqa: BLE001
            return
        asyncio.create_task(conn.send_json(MSG_SCREEN, payload, drain=False))

    @staticmethod
    async def _sleep_until(deadline: float) -> None:
        delay = deadline - time.perf_counter()
        if delay <= 0:
            return
        # O app fixa a resolucao do timer em 1 ms (`timeBeginPeriod`), entao
        # dormir normal acorda a tempo. Girar o ultimo ms segurava o GIL a
        # 60 Hz e travava encode/captura (fps real caia de 30 para ~15).
        await asyncio.sleep(delay)

    # -------------------------------------------------------------- entrada

    async def cursor_loop(self, conn: Conn, session: Session) -> None:
        """Envia a posicao do cursor independente dos quadros de video.

        O cabecalho de VIDEO/VIDEO_H264 ja leva o cursor no instante do quadro,
        mas a 30 fps (ou com a tela parada) isso prende o ponteiro ao ritmo do
        video. Esta task a ~60 Hz faz o cursor responder ao dedo na hora, sem
        esperar o proximo quadro. So envia quando a posicao muda.
        """
        last: tuple[int, int] | None = None
        # Mira (Fase 2): a janela do jogo pode mover/redimensionar ou trocar de
        # primeiro plano; avisa o app a cada ~0.5 s quando o retangulo mudar.
        last_fg: tuple[float, float, float, float] | None = None
        fg_at = 0.0
        while True:
            try:
                if self.secure is not None and self.secure.video_active():
                    bbox = wininput.virtual_bounds()
                else:
                    bbox = self.grabber.bbox
                pos: tuple[int, int] | None = self._cursor_norm(bbox)
            except Exception:  # noqa: BLE001 - cursor nunca derruba a sessao
                pos = None
                bbox = None
            if pos is not None and pos != last:
                try:
                    await conn.send(
                        MSG_CURSOR, struct.pack(">HH", pos[0], pos[1]), drain=False
                    )
                except (ConnectionError, OSError):
                    return
                except Exception:  # noqa: BLE001
                    return
                last = pos
            now = time.perf_counter()
            if bbox is not None and now - fg_at >= 0.5:
                fg_at = now
                try:
                    fg = wininput.fg_rect_norm(bbox, wininput.foreground_client_rect())
                except Exception:  # noqa: BLE001 - mira e' opcional
                    fg = (0.0, 0.0, 1.0, 1.0)
                if last_fg is None or any(
                    abs(a - b) > 0.002 for a, b in zip(fg, last_fg, strict=True)
                ):
                    last_fg = fg
                    try:
                        await conn.send_json(
                            MSG_INFO,
                            {"t": "fg", "rect": [round(v, 4) for v in fg]},
                            drain=False,
                        )
                    except (ConnectionError, OSError):
                        return
                    except Exception:  # noqa: BLE001
                        return
            await self._sleep_until(time.perf_counter() + 1.0 / 60)

    def _stats_payload(self, conn: Conn, session: Session, dt: float) -> dict:
        """Monta o MSG_STATS e zera os contadores da janela."""
        now = time.perf_counter()
        frames = session.stat_frames
        nbytes = session.stat_bytes
        session.stat_frames = 0
        session.stat_bytes = 0
        rtt = -1.0
        if session.rtt_at and now - session.rtt_at <= 6.0:
            rtt = float(session.rtt_ms)
        try:
            cap_ms = float(self.grabber.last_capture_ms)
            grab_ms = float(self.grabber.last_grab_ms)
        except Exception:  # noqa: BLE001
            cap_ms = 0.0
            grab_ms = 0.0
        try:
            monitors = self.grabber.monitors_cached()
            index = session.monitor
            mon = monitors[index] if 0 <= index < len(monitors) else None
            vw, vh = self._target_size(session, mon) if mon else (0, 0)
        except Exception:  # noqa: BLE001
            vw, vh = 0, 0
        if session.video == "off":
            # So' touchpad: nenhum video saindo (mesmo com "Ver tela" do UAC).
            frames = 0
            nbytes = 0
            session.stat_encode_ms = 0.0
            cap_ms = 0.0
            grab_ms = 0.0
        return {
            "fps": round(frames / dt, 1),
            "target": session.fps,
            "kbps": round(nbytes * 8 / dt / 1000.0, 1),
            "bitrate": session.bitrate,
            "enc_ms": round(session.stat_encode_ms, 2),
            "cap_ms": round(cap_ms, 2),
            "grab_ms": round(grab_ms, 2),
            "queue": conn.backlog(),
            "rtt": round(rtt, 1),
            "codec": session.video,
            "enc": _selected_encoder(self, session.video) or "",
            "w": vw,
            "h": vh,
        }

    async def stats_loop(self, conn: Conn, session: Session) -> None:
        """Envia MSG_STATS a cada segundo para o HUD de diagnostico do app."""
        last_at = time.perf_counter()
        while True:
            await asyncio.sleep(1.0)
            now = time.perf_counter()
            dt = max(0.001, now - last_at)
            last_at = now
            payload = self._stats_payload(conn, session, dt)
            try:
                await conn.send_json(MSG_STATS, payload, drain=False)
            except (ConnectionError, OSError):
                return

    async def input_loop(self, conn: Conn, session: Session) -> None:
        while True:
            mtype, payload = await read_msg(conn.reader)
            # Qualquer mensagem do app (inclusive PING/PONG) renova o sinal de
            # vida usado pelo watchdog de teclas/botoes presos.
            session.input_seen_at = time.monotonic()
            if mtype == MSG_PING:
                await conn.send(MSG_PONG, payload, drain=conn.backlog() < FLOW_LOW_BYTES)
                continue
            if mtype == MSG_CLIP:
                await self.handle_clip(conn, session, payload)
                continue
            if mtype == MSG_UAC:
                await self.handle_uac(conn, session, payload)
                continue
            if mtype != MSG_INPUT:
                continue
            try:
                msg = json.loads(payload)
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if not isinstance(msg, dict):
                continue
            await self.handle_input(conn, session, msg)

    async def handle_uac(self, conn: Conn, session: Session, payload: bytes) -> None:
        """Pedido do app sobre o UAC: atualizar detalhes ou decidir Sim/Nao."""
        try:
            msg = json.loads(payload)
        except json.JSONDecodeError:
            return
        if not isinstance(msg, dict):
            return
        if self.secure is None:
            await conn.send_json(
                MSG_UAC,
                {"t": "result", "ok": False, "code": "unavailable",
                 "msg": "servico de tela segura indisponivel"},
                drain=False,
            )
            return
        tipo = str(msg.get("t") or "")
        if tipo == "refresh":
            try:
                info = await asyncio.to_thread(self.secure.uac_info, force=True)
            except Exception as exc:  # noqa: BLE001
                info = {}
                log(f"atualizacao do UAC falhou: {exc}")
            await conn.send_json(MSG_UAC, {"t": "info", "info": info or {}}, drain=False)
            return
        if tipo != "decide":
            return
        token = str(msg.get("token") or "")
        aprovar = bool(msg.get("approve"))
        if not token or len(token) > 64:
            return
        if not self.secure.input_allowed():
            await conn.send_json(
                MSG_UAC,
                {"t": "result", "ok": False, "code": "denied",
                 "msg": "aprovacao remota desligada ou UAC sem decisao"},
                drain=False,
            )
            return
        resultado = await asyncio.to_thread(
            self.secure.uac_decide, token, aprovar
        )
        log(
            "UAC: app pediu %s (ok=%s code=%s)"
            % ("APROVAR" if aprovar else "NEGAR", resultado.get("ok"), resultado.get("code"))
        )
        await conn.send_json(
            MSG_UAC, {"t": "result", **resultado}, drain=False
        )
        # O prompt deve sumir; o monitor confirma e manda o aviso novo.
        self._secure_updated()

    async def _input_ack(self, conn: Conn, kind: object, msg: dict) -> None:
        """Eco do relogio do app para medir o RTT de entrada (discretos e kh)."""
        if kind not in ("b", "c", "s", "k", "kt", "kh"):
            return
        ts = msg.get("ts")
        if isinstance(ts, (int, float)) and not isinstance(ts, bool):
            await conn.send_json(MSG_INPUT_ACK, {"ts": ts}, drain=False)

    async def release_session_inputs(self, session: Session) -> None:
        """Solta tudo o que a sessao prendeu (evento `rel`, queda ou watchdog).

        Tenta o caminho local e tambem o privilegiado quando permitido: o foco
        pode ter mudado entre uma janela normal e uma elevada com a tecla ainda
        pressionada. Nunca levanta excecao (roda tambem no encerramento).
        """
        keys = list(session.held_keys)
        buttons = list(session.held_buttons)
        session.held_keys.clear()
        session.held_buttons.clear()
        if not keys and not buttons:
            return
        for key in keys:
            try:
                self.keyboard.key_up(key)
            except Exception as exc:  # noqa: BLE001 - soltura sempre tenta
                log(f"aviso: falha ao soltar tecla {key!r} local: {exc!r}")
        for btn in buttons:
            try:
                self.mouse.button(btn, False)
            except Exception as exc:  # noqa: BLE001 - soltura sempre tenta
                log(f"aviso: falha ao soltar botao {btn!r} local: {exc!r}")
        if self.secure is None:
            return
        info = self.secure.snapshot()
        if info is None or not (info.get("uac") or info.get("elevated")):
            return
        if not self.secure.input_allowed():
            return
        uac = bool(info.get("uac"))
        bbox = wininput.virtual_bounds() if uac else self.grabber.bbox
        eventos: list[dict] = [
            {"t": "kh", "key": key, "down": False} for key in keys
        ] + [{"t": "b", "btn": btn, "down": False} for btn in buttons]
        for evento in eventos:
            try:
                await asyncio.to_thread(self.secure.input, evento, bbox)
            except Exception as exc:  # noqa: BLE001 - o agente tambem solta
                log(f"entrada privilegiada: falha ao soltar {evento}: {exc}")
                if time.perf_counter() - self._secure_fail_at >= 2.0:
                    self._secure_fail_at = time.perf_counter()
                    self.secure.invalidate()

    async def input_watchdog(self, session: Session) -> None:
        """Rede de seguranca para Wi-Fi que caiu sem FIN/RST.

        O app manda PING a cada poucos segundos. Se houver tecla/botao preso e
        nenhum sinal do app por `INPUT_HOLD_TIMEOUT`, solta tudo.
        """
        while True:
            await asyncio.sleep(0.5)
            if not (session.held_keys or session.held_buttons):
                continue
            parado = time.monotonic() - session.input_seen_at
            if parado < INPUT_HOLD_TIMEOUT:
                continue
            log(
                f"entrada: {session.name} sem sinal ha {parado:.1f}s; "
                "soltando teclas/botoes presos"
            )
            await self.release_session_inputs(session)

    async def handle_input(self, conn: Conn, session: Session, msg: dict) -> None:
        if not isinstance(msg, dict):
            return
        kind = msg.get("t")
        if kind == "rel":  # soltar tudo o que esta sessao prendeu
            await self.release_session_inputs(session)
            return
        if kind == "kh":  # tecla mantida pressionada (gamepad/analogico)
            chave = wininput.key_name(msg.get("key"))
            if chave is None:
                return
            msg = {**msg, "key": chave, "down": bool(msg.get("down"))}

        # Fase 2: UAC e janelas elevadas. O agente confirma o desktop antes de
        # qualquer coisa; sem confirmacao, o caminho normal continua igual.
        if kind in ("m", "mr", "b", "c", "s", "k", "kt", "kh") and self.secure is not None:
            info = self.secure.snapshot()
            if info is not None:
                uac = bool(info.get("uac"))
                elevado = bool(info.get("elevated"))
                if uac or elevado:
                    if not self.secure.input_allowed():
                        # UAC sem o interruptor (Fase 2) ou link ainda subindo.
                        return
                    bbox = wininput.virtual_bounds() if uac else self.grabber.bbox
                    try:
                        await asyncio.to_thread(self.secure.input, msg, bbox)
                    except Exception as exc:  # noqa: BLE001
                        log(f"entrada privilegiada recusada: {exc}")
                        if time.perf_counter() - self._secure_fail_at >= 2.0:
                            self._secure_fail_at = time.perf_counter()
                            self.secure.invalidate()
                    else:
                        if kind == "kh":
                            if msg["down"]:
                                session.held_keys.add(str(msg["key"]))
                            else:
                                session.held_keys.discard(str(msg["key"]))
                        elif kind == "b":
                            btn = str(msg.get("btn", "left"))
                            if msg.get("down"):
                                session.held_buttons.add(btn)
                            else:
                                session.held_buttons.discard(btn)
                        if kind in ("b", "c", "k", "kt", "kh"):
                            self._input_at = time.perf_counter()
                        await self._input_ack(conn, kind, msg)
                    return
                if info.get("secure"):
                    # LogonUI/bloqueio: nunca injeta entrada no desktop normal.
                    return

        if kind == "m":  # movimento absoluto (toque na tela)
            self.mouse.set_bbox(self.grabber.bbox)
            self.mouse.move_abs(
                _float_field(msg.get("x"), low=0.0, high=1.0),
                _float_field(msg.get("y"), low=0.0, high=1.0),
            )
        elif kind == "mr":  # movimento relativo (touchpad)
            # Atualiza o retangulo virtual (troca de monitor/DPI) antes de
            # converter o delta em pixel exato.
            self.mouse.set_bbox(self.grabber.bbox)
            self.mouse.move_rel(
                _float_field(msg.get("dx"), low=-100_000.0, high=100_000.0),
                _float_field(msg.get("dy"), low=-100_000.0, high=100_000.0),
            )
        elif kind == "b":  # botao pressionado/solto
            btn = str(msg.get("btn", "left"))
            down = bool(msg.get("down"))
            self.mouse.button(btn, down)
            if btn in ("left", "right", "middle"):
                if down:
                    session.held_buttons.add(btn)
                else:
                    session.held_buttons.discard(btn)
        elif kind == "c":  # clique
            btn = str(msg.get("btn", "left"))
            count = _clamp_int(msg.get("count"), 1, 1, 2)
            if count >= 2:
                self.mouse.double_click(btn)
            else:
                self.mouse.click(btn)
        elif kind == "s":  # rolagem
            self.mouse.scroll(
                _float_field(msg.get("dy"), low=-100_000.0, high=100_000.0),
                _float_field(msg.get("dx"), low=-100_000.0, high=100_000.0),
            )
        elif kind == "k":  # tecla (com modificadores)
            self.keyboard.tap(str(msg.get("key", "")), _mod_list(msg.get("mods")))
        elif kind == "kh":  # tecla mantida pressionada/solta
            key = str(msg["key"])
            down = bool(msg.get("down"))
            ok = self.keyboard.key_down(key) if down else self.keyboard.key_up(key)
            if ok:
                if down:
                    session.held_keys.add(key)
                else:
                    session.held_keys.discard(key)
        elif kind == "kt":  # texto digitado
            self.keyboard.type_text(str(msg.get("text", "")))
        elif kind == "ping":  # latencia (o app manda junto dos eventos)
            # O app novo mede o RTT dele e manda o valor; app antigo so' manda
            # o `ts`. Guardar serve so' para o diagnostico (nunca muda a
            # qualidade: quem escolhe resolucao/fps/bitrate e' o usuario).
            rtt = msg.get("rtt")
            if isinstance(rtt, (int, float)) and 0 < rtt <= 10_000:
                session.rtt_ms = float(rtt)
                session.rtt_at = time.perf_counter()
            await conn.send(MSG_PONG, json.dumps({"ts": msg.get("ts", 0)}).encode())
        elif kind == "macro":  # atalho personalizado: sequencia de teclas/texto
            await self.run_macro(session, msg.get("s"))
        elif kind == "audio":  # som do PC: liga/desliga a captura nesta sessao
            ligado = bool(msg.get("on"))
            if ligado and not session.audio:
                session.audio = True
                session.audio_task = asyncio.create_task(
                    self.audio_loop(conn, session)
                )
                log(f"audio pedido por {session.ip}")
            elif not ligado and session.audio:
                session.audio = False
                tarefa = session.audio_task
                session.audio_task = None
                if tarefa is not None:
                    tarefa.cancel()
        elif kind == "r":  # reconfigurar qualidade/tamanho/fps/bitrate/codec
            # Os valores pedidos pelo usuario sao aplicados como estao: nao ha
            # ajuste automatico de resolucao, fps nem bitrate.
            if "width" in msg:
                session.width = _clamp_int(msg["width"], session.width, 320, 2560)
            if "quality" in msg:
                session.quality = _clamp_int(msg["quality"], session.quality, 20, 95)
            if "fps" in msg:
                session.fps = _clamp_int(msg["fps"], session.fps, 5, 60)
            if "bitrate" in msg:
                session.bitrate = _clamp_int(
                    msg["bitrate"], session.bitrate, 500_000, 20_000_000
                )
            novo_video = None
            if "video" in msg:
                escolha = str(msg["video"]).strip().lower()
                if escolha not in ("h264", "hevc", "jpeg", "off"):
                    escolha = ""
                if escolha == "h264" and _selected_encoder(self, "h264") is None:
                    escolha = "jpeg"
                if escolha == "hevc" and (
                    _selected_encoder(self, "hevc") is None
                    or (
                        "hevc" not in session.video_offers
                        and not session.hevc_decode
                    )
                ):
                    # HEVC so' com encoder por hardware e app que decodifica;
                    # sem isso, mantem o padrao H.264 em vez de cair para JPEG.
                    escolha = (
                        "h264"
                        if _selected_encoder(self, "h264") is not None
                        and "h264" in session.video_offers
                        else "jpeg"
                    )
                if escolha:
                    if escolha == "off":
                        # Modo so' touchpad: guarda o codec atual para voltar
                        # nele sem reconectar e para de contar como video ativo.
                        if session.video != "off":
                            session.video_pref = session.video
                            session.video = "off"
                            session.secure_view = False
                            novo_video = "off"
                            await self._session_video_off(session)
                    else:
                        if escolha == "hevc":
                            session.data_saver = True
                        else:
                            session.data_saver = False
                        if escolha != session.video:
                            if session.video == "off":
                                # Espera a limpeza dos objetos de captura
                                # terminar antes de religar o video.
                                await self._session_video_on(session)
                            session.video = escolha
                            session.video_pref = escolha
                            session.secure_view = False
                            novo_video = escolha
            if "view_secure" in msg:
                # "Ver tela" do UAC no modo so' touchpad. No modo normal o
                # UAC ja' aparece sozinho; desligar sempre limpa o pedido.
                quer = bool(msg["view_secure"])
                if not quer:
                    session.secure_view = False
                elif session.video == "off":
                    session.secure_view = True
                    log(f"UAC: {session.name} pediu para ver a tela segura")
            if "low_latency" in msg:
                session.low_latency = bool(msg["low_latency"])
            elif "latency" in msg:
                perfil = str(msg["latency"]).strip().lower()
                if perfil in ("min", "minimum", "low"):
                    session.low_latency = True
                elif perfil in ("normal", "off", "default"):
                    session.low_latency = False
            # Pede um keyframe ja' na proxima captura. O encoder le a nova
            # resolucao/codec dentro de `capture_h264`; sem isso, com a tela
            # parada ele nao reconfigura e o app continua exibindo o ultimo
            # quadro na resolucao antiga (o video parecia "com zoom").
            session.key_request = True
            log(
                f"qualidade ajustada: {session.width}px q{session.quality} "
                f"{session.fps}fps {session.bitrate // 1000} kbps "
                f"({session.video}"
                f"{', latencia minima' if session.low_latency else ''})"
            )
            if novo_video is not None:
                if novo_video != "off":
                    # Recria o encoder na proxima captura (troca de
                    # resolucao/codec). Ao desligar, a limpeza dos objetos de
                    # captura roda em `_release_video_resources` quando o
                    # ultimo usuario de video sai.
                    try:
                        await asyncio.wait_for(
                            asyncio.to_thread(self.grabber.invalidate_video), timeout=6.0
                        )
                    except Exception:  # noqa: BLE001 - o video cai para JPEG sozinho
                        pass
                    log(f"codec alterado para {novo_video}")
                else:
                    log(f"modo so' touchpad: video desligado ({session.name})")
            self._send_screen(conn, session)
        elif kind == "key":  # pede um keyframe (IDR/IRAP) ao encoder de video
            session.key_request = True
        elif kind == "display":  # apaga/acende o monitor fisico do PC
            off = bool(msg.get("off", True))
            ok = power.monitor_off() if off else power.monitor_on()
            log(f"monitor do PC {'apagado' if off else 'aceso'} por {session.ip}")
            await conn.send_json(
                MSG_INFO, {"t": "display", "off": off, "ok": ok}, drain=False
            )
        elif kind == "mon":  # trocar de monitor
            index = _clamp_int(msg.get("i"), 1, 1, 16)
            try:
                monitors = await asyncio.wait_for(
                    asyncio.to_thread(self.grabber.monitors), timeout=8.0
                )
            except TimeoutError:
                monitors = self.grabber.monitors_cached()
            if 0 < index < len(monitors):
                self.grabber.monitor_index = index
                self.grabber.reset_cache()
                self.grabber.reset_monitors()
                session.monitor = index
                session.monitors = monitors
                mon = monitors[index]
                self.mouse.set_bbox((mon["left"], mon["top"], mon["width"], mon["height"]))
                await conn.send_json(
                    MSG_SCREEN, self._screen_payload(session, monitors)
                )
                log(f"monitor alterado para {index}")

        if kind in ("m", "mr", "b", "c", "s", "k", "kt", "kh"):
            # Uma entrada pode mudar a tela do PC. Nessa janela o GDI confere
            # a tela em todo quadro: se o DXGI ficar calado, a mudanca (menu,
            # botao, texto) aparece no celular na hora, sem esperar o cursor.
            self.grabber.bump()
            if kind in ("b", "c", "k", "kt", "kh"):
                self._input_at = time.perf_counter()
            # RTT de entrada: o app manda o proprio relogio no evento discreto
            # e recebe o eco depois de a injecao acontecer. Movimento e `rel`
            # ficam de fora para nao virar um ack por evento coalescido.
            await self._input_ack(conn, kind, msg)

    async def run_macro(self, session: Session, steps: object) -> None:
        """Executa um atalho personalizado (sequencia de teclas/texto).

        A sequencia chega inteira em uma mensagem e roda aqui, sem o jitter da
        rede entre os passos. O limite de `MACRO_MAX_MS` protege a entrada: uma
        macro nao segura o loop por mais de dois segundos. No desktop seguro
        (UAC) a macro e' recusada, como qualquer entrada normal.
        """
        passos = parse_macro(steps)
        if not passos:
            return
        if session.macro_running:
            log("macro ignorada: outra macro ainda em execucao")
            return
        if self.secure is not None and self.secure.video_active():
            log("macro recusada: tela segura (UAC)")
            return
        session.macro_running = True
        gasto = 0.0
        try:
            for passo in passos:
                if gasto >= MACRO_MAX_MS / 1000.0:
                    log(f"macro interrompida no limite de {MACRO_MAX_MS} ms")
                    break
                if "delay" in passo:
                    espera = passo["delay"] / 1000.0
                    await asyncio.sleep(espera)
                    gasto += espera
                    continue
                if "kt" in passo:
                    await asyncio.to_thread(self.keyboard.type_text, passo["kt"])
                    gasto += 0.01
                    continue
                await asyncio.to_thread(self.keyboard.tap, passo["k"], passo["mods"])
                # Folga entre teclas: alguns apps (menus, atalhos do Windows)
                # perdem a segunda combinacao se ela chega no mesmo tick.
                await asyncio.sleep(MACRO_GAP)
                gasto += MACRO_GAP
            self.grabber.bump()
            self._input_at = time.perf_counter()
        finally:
            session.macro_running = False

    # -------------------------------------------------- area de transferencia

    async def handle_clip(self, conn: Conn, session: Session, payload: bytes) -> None:
        """Texto entre PC e celular (0x1A). App antigo nunca manda este tipo."""
        if not session.clip:
            return
        try:
            msg = json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        if not isinstance(msg, dict):
            return
        # Preferencia do app: sincronizacao automatica ligada?
        if "auto" in msg and "text" not in msg and not msg.get("pull"):
            session.clip_auto = bool(msg.get("auto"))
            return
        # "Pegar do PC": resposta com o texto atual (ou vazio).
        if msg.get("pull"):
            texto = await asyncio.to_thread(clipboard.read_text)
            if texto is None:
                await conn.send_json(MSG_CLIP, {"empty": True})
            elif len(texto.encode("utf-8")) > MAX_CLIP_BYTES:
                # Mesmo limite do caminho automatico: o app nao deve receber
                # um texto que ele proprio nao conseguiria devolver.
                await conn.send_json(MSG_CLIP, {"error": "texto grande"})
            else:
                session.clip_hash = clipboard.hash_text(texto)
                await conn.send_json(MSG_CLIP, {"text": texto})
            return
        # Celular -> PC: grava no clipboard. O hash evita devolver o mesmo
        # texto ao app no proximo ciclo do `clip_loop`.
        texto = msg.get("text")
        if not isinstance(texto, str) or not texto:
            return
        if len(texto.encode("utf-8")) > MAX_CLIP_BYTES:
            await conn.send_json(MSG_CLIP, {"error": "texto grande"})
            return
        if await asyncio.to_thread(clipboard.write_text, texto):
            session.clip_hash = clipboard.hash_text(texto)
            await conn.send_json(MSG_CLIP, {"ok": True})
        else:
            await conn.send_json(MSG_CLIP, {"error": "clipboard ocupado"})

    async def clip_loop(self, conn: Conn, session: Session) -> None:
        """Empurra mudancas do clipboard do PC para o app que pediu (0x1A)."""
        if not session.clip or not clipboard.available():
            return
        try:
            last_seq = await asyncio.to_thread(clipboard.sequence)
        except Exception:  # noqa: BLE001
            return
        while True:
            await asyncio.sleep(CLIP_POLL)
            if not session.clip_auto:
                # Descarta mudancas enquanto o automatico esta desligado; ao
                # religar, nao despeja um texto antigo no celular.
                last_seq = await asyncio.to_thread(clipboard.sequence)
                continue
            seq = await asyncio.to_thread(clipboard.sequence)
            if seq == last_seq:
                continue
            last_seq = seq
            texto = await asyncio.to_thread(clipboard.read_text)
            if not texto:
                continue
            resumo = clipboard.hash_text(texto)
            if resumo == session.clip_hash:
                continue
            if len(texto.encode("utf-8")) > MAX_CLIP_BYTES:
                continue
            session.clip_hash = resumo
            try:
                await conn.send_json(
                    MSG_CLIP,
                    {"text": texto},
                    drain=conn.backlog() < FLOW_LOW_BYTES,
                )
            except (ConnectionError, OSError):
                return

    async def audio_loop(self, conn: Conn, session: Session) -> None:
        """Captura o som do PC e envia em Opus ate' o app desligar/cair.

        A captura roda numa thread propria (WASAPI); aqui so' escoamos os
        pacotes. Áudio atrasado nao tem valor, entao com a rede congestionada
        os pacotes sao descartados em vez de enfileirados.
        """
        if audio is None:
            session.audio = False
            await conn.send_json(
                MSG_AUDIO_CFG, {"ok": False, "error": "audio indisponivel"}, drain=False
            )
            return
        loop = asyncio.get_running_loop()
        fila: asyncio.Queue[bytes] = asyncio.Queue(maxsize=40)

        def _put(pacote: bytes) -> None:
            if fila.full():
                try:
                    fila.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                fila.put_nowait(pacote)
            except asyncio.QueueFull:
                pass

        def push(pacote: bytes) -> None:
            try:
                loop.call_soon_threadsafe(_put, pacote)
            except RuntimeError:
                # Loop fechado: a conexao ja' caiu.
                pass

        def erro(exc: Exception) -> None:
            log(f"audio: {exc}")

        captura = audio.LoopbackAudio(push, on_error=erro)
        try:
            await asyncio.to_thread(captura.start)
        except Exception as exc:  # noqa: BLE001 - sem audio a sessao continua
            log(f"audio indisponivel: {exc}")
            session.audio = False
            await conn.send_json(
                MSG_AUDIO_CFG, {"ok": False, "error": str(exc)}, drain=False
            )
            return
        await conn.send_json(
            MSG_AUDIO_CFG,
            {
                "ok": True,
                "codec": "opus",
                "rate": audio.OUT_RATE,
                "ch": audio.OUT_CHANNELS,
                "frame_ms": audio.OUT_FRAME_MS,
            },
            drain=False,
        )
        log("audio do PC ligado (Opus 48 kHz estéreo)")
        enviados = 0
        perdidos = 0
        mark = time.perf_counter()
        try:
            while session.audio:
                try:
                    pacote = await asyncio.wait_for(fila.get(), timeout=1.0)
                except TimeoutError:
                    if captura.finished:
                        break
                    continue
                if conn.backlog() > FLOW_HIGH_BYTES:
                    perdidos += 1
                    continue
                try:
                    await conn.send(MSG_AUDIO, pacote, drain=False)
                except (ConnectionError, OSError):
                    break
                enviados += 1
                agora = time.perf_counter()
                if agora - mark >= 5.0:
                    kbps = captura.bytes * 8 / max(0.001, agora - mark) / 1000
                    log(
                        f"audio: {enviados} pacotes ({kbps:.0f} kbps), "
                        f"{perdidos} descartados por congestionamento"
                    )
                    enviados = 0
                    perdidos = 0
                    captura.bytes = 0
                    mark = agora
        except asyncio.CancelledError:
            raise
        finally:
            session.audio = False
            await asyncio.to_thread(captura.close)
            log("audio do PC desligado")

    # -------------------------------------------------------------- conexao

    @staticmethod
    def _stream_done(task: "asyncio.Task") -> None:
        """Loga uma excecao que mataria o video sem derrubar a conexao."""
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            log(f"stream de video encerrou com erro: {exc!r}")

    async def _reject_auth(self, conn: Conn, ip: str, reason: str) -> None:
        info = self.limiter.failure(ip)
        extra = (
            f", bloqueado por {info.blocked_for:.0f}s" if info.blocked_for > 0 else ""
        )
        log(
            f"autenticacao falhou de {ip} ({reason}; "
            f"tentativa {info.attempts}, atraso {info.delay:.0f}s{extra})"
        )
        try:
            await conn.send_json(
                MSG_INFO, {"error": reason, "delay": info.delay}
            )
        except (ConnectionError, OSError):
            pass
        # atraso progressivo (1s, 2s, 4s...): encarece a forca bruta
        await asyncio.sleep(info.delay)

    async def authenticate(
        self, conn: Conn, ip: str, nonce: bytes, hello: dict, *, allow_pairing: bool = True
    ) -> bool:
        """Valida PIN, chave de aparelho ou token de pareamento."""
        mac = hello.get("mac")
        pid = hello.get("pid")
        device_id = hello.get("device")

        # 1) Pareamento por QR: HMAC(token, nonce), token de uso unico.
        if isinstance(pid, str) and pid:
            if not allow_pairing:
                # O PAIR_OK so' e' lido no canal principal; aceitar aqui
                # queimaria o token sem o app receber a chave.
                await self._reject_auth(
                    conn, ip, "pareamento so' no canal principal"
                )
                return False
            if not isinstance(mac, str) or not self.tokens.verify_and_consume(
                pid, nonce, mac
            ):
                await self._reject_auth(conn, ip, "pareamento invalido ou expirado")
                return False
            nome = security.clean_device_name(hello.get("name", "celular"))
            rec = self.devices.add(nome)
            conn.device_id = rec.id
            await conn.send_json(
                MSG_PAIR_OK,
                {
                    "v": 1,
                    "id": rec.id,
                    "key": security.b64e(rec.key),
                    "name": rec.name,
                },
            )
            log(f"pareamento concluido: {rec.name} ({ip}) id {rec.id}")
            self.limiter.success(ip)
            return True

        # 2) Aparelho ja pareado: HMAC(chave_do_aparelho, nonce).
        if isinstance(device_id, str) and device_id:
            if not isinstance(mac, str) or not self.devices.verify(
                device_id, nonce, mac
            ):
                await self._reject_auth(conn, ip, "aparelho nao reconhecido")
                return False
            rec = self.devices.get(device_id)
            conn.device_id = device_id
            rotulo = rec.name if rec else security.clean_device_name(device_id)
            log(f"aparelho pareado autenticado: {rotulo} ({ip})")
            self.limiter.success(ip)
            return True

        # 3) PIN (compatibilidade e conexao manual).
        if not isinstance(mac, str) or not security.verify_mac(
            self.pin_record, nonce, mac
        ):
            await self._reject_auth(conn, ip, "autenticacao falhou")
            return False
        self.limiter.success(ip)
        return True

    async def handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer = writer.get_extra_info("peername") or ("?", 0)
        ip = str(peer[0])

        # Navegador (ALPN http/1.1) na mesma porta TLS do app: HTTP/WSS com o
        # cliente web, que depois entra no fluxo normal via transporte virtual.
        ssl_obj = writer.get_extra_info("ssl_object")
        if ssl_obj is not None:
            try:
                alpn = ssl_obj.selected_alpn_protocol()
            except Exception:  # noqa: BLE001
                alpn = None
            if alpn == "http/1.1":
                porta = int(peer[1]) if isinstance(peer, tuple) and len(peer) > 1 else 0
                await webclient.handle_http(reader, writer, self, ip, porta)
                return

        conn = Conn(reader, writer)
        conn.ip = ip

        # Teto no buffer do kernel: mantem a fila de envio curta para o controle
        # de fluxo (que olha o buffer do asyncio) enxergar a congestao cedo.
        raw_socket = writer.get_extra_info("socket")
        if raw_socket is not None:
            try:
                raw_socket.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SEND_BUFFER_BYTES)
            except OSError:
                pass
            try:
                # H.264: cada access unit e' pequena; sem Nagle o cursor e os
                # primeiros quadros saem na hora.
                raw_socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

        log(f"conexao de {ip}")

        # Modo viagem: so' Tailscale (100.64/10 ou fd7a:...) e USB (loopback).
        # A rede local fica de fora mesmo que o aparelho esteja pareado.
        if self.trust.travel_mode and not trust.is_local_or_tailscale(ip):
            await conn.send_json(
                MSG_INFO,
                {"error": "modo viagem ativo no PC; conecte pelo Tailscale ou USB"},
            )
            log(f"conexao de {ip} recusada: modo viagem (fora do Tailscale/USB)")
            return

        stream_task: asyncio.Task | None = None
        cursor_task: asyncio.Task | None = None
        stats_task: asyncio.Task | None = None
        input_watch_task: asyncio.Task | None = None
        # Energia: a sessao segura a suspensao/monitor acordado. A flag garante
        # que o `allow_sleep` case com o `keep_awake` mesmo se a abertura falhar
        # no meio.
        awake = False
        clip_task: asyncio.Task | None = None
        limit_task: asyncio.Task | None = None
        session: Session | None = None
        session_key: int | None = None
        session_reserved = False
        try:
            bloqueio = self.limiter.blocked_for(ip)
            if bloqueio > 0:
                await conn.send_json(
                    MSG_INFO,
                    {
                        "error": "muitas tentativas de PIN; "
                        f"tente de novo em {int(bloqueio) + 1}s"
                    },
                )
                log(f"conexao de {ip} recusada: bloqueado por mais {bloqueio:.0f}s")
                return

            bloqueio_pc = self.trust.blocked_for("", ip)
            if bloqueio_pc > 0:
                minutos = max(1, int(math.ceil(bloqueio_pc / 60.0)))
                await conn.send_json(
                    MSG_INFO,
                    {
                        "error": "acesso bloqueado no PC; "
                        f"tente de novo em {minutos} min"
                    },
                )
                log(
                    f"conexao de {ip} recusada: bloqueada no PC "
                    f"por mais {bloqueio_pc:.0f}s"
                )
                return

            # 1) Desafio: nonce novo a cada conexao. Sem ele, um MAC capturado
            #    nao pode ser reaproveitado (replay).
            nonce = security.new_nonce()
            await conn.send_json(
                MSG_CHALLENGE, security.challenge_json(self.pin_record, nonce)
            )

            # 2) HELLO com HMAC (PIN, chave do aparelho ou token de pareamento).
            try:
                mtype, payload = await asyncio.wait_for(
                    read_msg(reader), timeout=HELLO_TIMEOUT
                )
            except asyncio.TimeoutError:
                log(f"timeout esperando o HELLO de {ip} ({HELLO_TIMEOUT:.0f}s)")
                return
            if mtype != MSG_HELLO:
                await conn.send_json(MSG_INFO, {"error": "esperado HELLO"})
                log(f"conexao de {ip} recusada: primeira mensagem nao foi HELLO")
                return

            try:
                hello = json.loads(payload)
            except json.JSONDecodeError:
                hello = None
            if not isinstance(hello, dict):
                await conn.send_json(MSG_INFO, {"error": "HELLO invalido"})
                log(f"HELLO invalido de {ip}")
                return

            # Canal de arquivos: conexao propria, sem sessao de video. App
            # antigo nunca manda "purpose" e continua caindo no fluxo normal.
            is_files = (
                str(hello.get("purpose", "")).strip().lower() == "files"
            )
            # Token de pareamento so' vale no canal principal (o app nao le
            # PAIR_OK no canal de arquivos; aceitar aqui o queimaria).
            if not await self.authenticate(
                conn, ip, nonce, hello, allow_pairing=not is_files
            ):
                return
            self._live.add(conn)
            device_id = conn.device_id or ""

            # Bloqueio pelo aparelho pareado (pode ter vindo de outro IP) ou
            # pelo IP, definido no botao "Bloquear" da janela do PC.
            resta = self.trust.blocked_for(device_id, ip)
            if resta > 0:
                minutos = max(1, int(math.ceil(resta / 60.0)))
                await conn.send_json(
                    MSG_INFO,
                    {
                        "error": "acesso bloqueado no PC; "
                        f"tente de novo em {minutos} min"
                    },
                )
                log(
                    f"conexao de {ip} recusada: bloqueada no PC "
                    f"por mais {resta:.0f}s"
                )
                return

            if is_files:
                await self.files.serve(
                    conn, ip, security.clean_device_name(hello.get("name", "celular"))
                )
                return

            # Nova rede: o primeiro IP do aparelho e' guardado em silencio;
            # quando um aparelho pareado aparece de outro IP (outro Wi-Fi, 4G,
            # Tailscale), o PC avisa (bandeja/janela + log). Nunca bloqueia.
            if device_id:
                rec_aparelho = self.devices.get(device_id)
                nome_aviso = (
                    rec_aparelho.name
                    if rec_aparelho is not None
                    else security.clean_device_name(hello.get("name", "celular"))
                )
                if self.trust.note_network(device_id, ip):
                    log(
                        f"alerta: {nome_aviso} conectou de uma rede nova: {ip}"
                    )
                    self._new_network_alert(nome_aviso, device_id, ip)

            # Limite de sessoes simultaneas (opt-in; 0 = sem limite). Conta
            # tambem conexoes aguardando aprovacao para nao estourar o limite.
            limite = int(self.trust.max_sessions or 0)
            if limite > 0 and (
                len(self._sessions) + self._pending_sessions >= limite
            ):
                await conn.send_json(
                    MSG_INFO,
                    {
                        "error": "limite de sessoes simultaneas do PC atingido "
                        f"({limite})"
                    },
                )
                log(
                    f"conexao de {ip} recusada: limite de {limite} "
                    "sessao(oes) simultanea(s)"
                )
                return
            self._pending_sessions += 1
            session_reserved = True

            nome_sessao = security.clean_device_name(hello.get("name", "celular"))
            # "Exigir aprovacao no PC" (opt-in). Aparelho/IP com confianca
            # temporaria ativa nao pergunta de novo ate expirar.
            if self.trust.require_approval and not self.trust.is_trusted(
                device_id, ip
            ):
                await conn.send_json(
                    MSG_INFO,
                    {
                        "t": "approval",
                        "state": "pending",
                        "timeout": int(APPROVAL_TIMEOUT),
                    },
                )
                log(f"pedindo aprovacao no PC para {nome_sessao} ({ip})")
                resultado = await self._ask_approval(nome_sessao, ip, device_id)
                if resultado != "approved":
                    motivo = {
                        "blocked": "acesso bloqueado no PC",
                        "timeout": "aprovacao no PC expirou",
                    }.get(resultado, "conexao negada no PC")
                    await conn.send_json(MSG_INFO, {"error": motivo})
                    log(f"conexao de {nome_sessao} ({ip}) recusada: {motivo}")
                    return
                await conn.send_json(
                    MSG_INFO, {"t": "approval", "state": "approved"}
                )

            session = Session(
                name=nome_sessao,
                ip=ip,
                device_id=device_id,
                width=_clamp_int(hello.get("width"), self.args.width, 320, 2560),
                quality=_clamp_int(hello.get("quality"), self.args.quality, 20, 95),
                fps=_clamp_int(hello.get("fps"), self.args.fps, 5, 60),
                monitor=_clamp_int(hello.get("monitor"), self.args.monitor, 1, 16),
            )
            session.bitrate = _clamp_int(
                hello.get("bitrate"),
                default_bitrate(session.width, session.fps),
                500_000,
                20_000_000,
            )
            # Qualidade e' a escolhida pelo usuario (preset do app): fica
            # exatamente assim, sem ajuste automatico de resolucao/fps/bitrate.
            # Area de transferencia: so' quando o app anuncia (0x1A). App
            # antigo continua sem receber nada deste canal.
            session.clip = bool(hello.get("clip")) and clipboard.available()
            session.clip_auto = bool(hello.get("clip_auto", True))
            # Perfil "Latencia minima" (opcional): apps antigos nao mandam e
            # ficam no perfil padrao, que ja' e' de baixa latencia.
            session.low_latency = (
                str(hello.get("latency", "")).strip().lower()
                in ("min", "minimum", "low")
                or hello.get("low_latency") is True
            )
            # H.264 e' o padrao; HEVC ("economia de dados") so' quando o app
            # pede, consegue decodificar HEVC e existe encoder HEVC por
            # hardware. Qualquer outro caso (app antigo, PyAV ausente,
            # --video jpeg) fica em JPEG. Apps antigos nunca mandam
            # data_saver e nunca recebem HEVC.
            session.video_offers = _video_offers(hello)
            session.hevc_decode = _hevc_decodes(hello)
            session.data_saver = _wants_data_saver(hello)
            # Fase 1 (so' touchpad): app novo pode reconectar com o video ja'
            # desligado (`video_off`). O codec preferido continua guardado para
            # quando o usuario sair do modo.
            session.secure_tag = hello.get("secure_frame_tag") is True
            escolhido = self._choose_video(
                getattr(self.args, "video", "auto"),
                session.video_offers,
                data_saver=session.data_saver,
                hevc_decode=session.hevc_decode,
            )
            session.video = escolhido
            session.video_pref = escolhido
            if session.data_saver and session.video != "hevc":
                # Pedido nao pode ser atendido (sem encoder por hardware,
                # decoder ou --video incompativel): o app desliga a opcao.
                session.data_saver = False
            if hello.get("video_off") is True:
                session.video = "off"

            session_key = self._session_started(session)
            if session.video != "off":
                await self._session_video_on(session)
            self._pending_sessions = max(0, self._pending_sessions - 1)
            session_reserved = False
            limit_task = asyncio.create_task(
                self._session_limit_watch(session_key, conn, session)
            )
            # Enquanto houver sessao, o PC nao suspende nem apaga o monitor por
            # inatividade local. Sem isso, o caso classico "cheguei fora de casa
            # e o PC dormiu" acontece justamente quando nao ha ninguem para
            # acordar a maquina.
            power.keep_awake()
            awake = True
            self._controls[ip] = conn
            # Fora do loop: enumerar monitores usa o worker de captura e pode
            # esperar a tela segura. Atualiza tambem as capacidades do servico
            # (pipe) para o SCREEN sair com os interruptores certos.
            if self.secure is not None:
                try:
                    await asyncio.wait_for(
                        asyncio.to_thread(self.secure.refresh_caps), timeout=3.0
                    )
                except Exception:  # noqa: BLE001 - capacidades sao opcionais
                    pass
            try:
                monitors = await asyncio.wait_for(
                    asyncio.to_thread(self.grabber.monitors), timeout=8.0
                )
            except TimeoutError:
                monitors = self.grabber.monitors_cached()
            session.monitors = monitors
            ultimo = len(monitors) - 1
            if ultimo >= 1:
                session.monitor = min(max(1, session.monitor), ultimo)
            else:
                session.monitor = 0
            self.grabber.monitor_index = session.monitor
            self.grabber.reset_cache()
            self.grabber.reset_monitors()

            mon = monitors[session.monitor]
            self.mouse.set_bbox((mon["left"], mon["top"], mon["width"], mon["height"]))

            await conn.send_json(
                MSG_SCREEN, self._screen_payload(session, monitors)
            )
            log(
                f"app conectado: {session.name} ({ip}) | {session.width}px "
                f"q{session.quality} {session.fps}fps | video {session.video}"
            )
            if session.video == "off":
                log("modo so' touchpad: video desligado nesta conexao")
            if session.video in ("h264", "hevc"):
                log(
                    f"video {_codec_label(session.video)} ativo "
                    f"({_selected_encoder(self, session.video)}) a "
                    f"{session.bitrate // 1000} kbps"
                )

            stream_task = asyncio.create_task(self.stream(conn, session))
            stream_task.add_done_callback(self._stream_done)
            clip_task = asyncio.create_task(self.clip_loop(conn, session))
            cursor_task = asyncio.create_task(self.cursor_loop(conn, session))
            stats_task = asyncio.create_task(self.stats_loop(conn, session))
            session.input_seen_at = time.monotonic()
            input_watch_task = asyncio.create_task(self.input_watchdog(session))
            await self.input_loop(conn, session)

        except asyncio.IncompleteReadError:
            pass
        except asyncio.TimeoutError:
            # Nao e' o HELLO (esse tem tratamento proprio acima): algum passo
            # da abertura da sessao demorou demais (tela segura).
            log(f"conexao de {ip} abortada: tempo esgotado abrindo a sessao")
        except ValueError as exc:
            # cabecalho de tamanho invalido (tentativa de alocar memoria demais)
            log(f"conexao de {ip} encerrada: {exc}")
        except (ConnectionError, OSError):
            pass
        except Exception as exc:  # noqa: BLE001
            log(f"erro na conexao de {ip}: {exc!r}")
        finally:
            if session_reserved:
                self._pending_sessions = max(0, self._pending_sessions - 1)
            if limit_task is not None:
                limit_task.cancel()
                try:
                    await limit_task
                except BaseException:
                    pass
            if stream_task is not None:
                stream_task.cancel()
                try:
                    await stream_task
                except BaseException:
                    pass
            if clip_task is not None:
                clip_task.cancel()
                try:
                    await clip_task
                except BaseException:
                    pass
            if cursor_task is not None:
                cursor_task.cancel()
                try:
                    await cursor_task
                except BaseException:
                    pass
            if stats_task is not None:
                stats_task.cancel()
                try:
                    await stats_task
                except BaseException:
                    pass
            if input_watch_task is not None:
                input_watch_task.cancel()
                try:
                    await input_watch_task
                except BaseException:
                    pass
            if session is not None:
                # Queda de conexao (FIM/RST/erro): nada que esta sessao prendeu
                # pode continuar pressionado no PC.
                await self.release_session_inputs(session)
                session.audio = False
                if session.audio_task is not None:
                    session.audio_task.cancel()
                    try:
                        await session.audio_task
                    except BaseException:
                        pass
                    session.audio_task = None
                # Ultima sessao com video saiu: solta camera/mss e encoder.
                try:
                    await self._session_video_off(session)
                except Exception:  # noqa: BLE001
                    pass
            if awake:
                power.allow_sleep()
            if session_key is not None:
                self._session_ended(session_key)
            if self._controls.get(ip) is conn:
                self._controls.pop(ip, None)
            self._live.discard(conn)
            conn.close()
            log(f"desconectado {ip}")

    # -------------------------------------------------------------- descoberta

    async def discovery(self) -> None:
        loop = asyncio.get_running_loop()
        port = self.args.port
        dport = self.args.discovery_port
        trust_store = self.trust
        tls_enabled = self.tls_enabled
        hostname = socket.gethostname()
        macs = list(self.wol_macs)

        class Protocol(asyncio.DatagramProtocol):
            def connection_made(self, transport) -> None:  # type: ignore[override]
                self.transport = transport

            def datagram_received(self, data: bytes, addr: tuple) -> None:  # type: ignore[override]
                if data.strip() not in (DISCOVERY_MAGIC, DISCOVERY_MAGIC_LEGACY):
                    return
                # Modo viagem: a descoberta na rede local fica muda; o app
                # conecta pelo IP do Tailscale guardado no perfil Fora.
                if trust_store.travel_mode:
                    return
                info = {
                    "app": "poltergeist",
                    "name": hostname,
                    "port": port,
                    "version": VERSION,
                    "tls": tls_enabled,
                }
                if macs:
                    # Usado pelo app para guardar o MAC antes mesmo de conectar.
                    info["wol_macs"] = macs
                self.transport.sendto(json.dumps(info).encode(), addr)

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("0.0.0.0", dport))
        sock.setblocking(False)
        transport, _ = await loop.create_datagram_endpoint(Protocol, sock=sock)
        self._discovery_transport = transport
        log(f"descoberta UDP ativa na porta {dport}")

    # -------------------------------------------------------------- run

    async def _heartbeat(self) -> None:
        while True:
            self._beat = time.monotonic()
            await asyncio.sleep(0.5)

    def _capture_beat(self) -> float:
        """Ultimo sinal de vida da captura (so' vale com o H.264 ativo)."""
        if self.grabber.h264_capture_owner():
            return self.grabber.feeder_heartbeat()
        return time.monotonic()

    def _recover_stall(self) -> None:
        """Chamado pelo vigia: recomeca a captura se a thread travou."""
        if self.grabber.feeder_stalled():
            self.grabber.restart_capture()

    async def run(self, ssl_ctx=None) -> None:
        self.loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()
        # Sinal de vida para o vigia: se o loop travar em uma chamada sincrona,
        # ele despeja as pilhas de todas as threads no log.
        self._beat = time.monotonic()
        self._beat_task = asyncio.create_task(self._heartbeat())
        self._vigia = stallwatch.StallWatchdog(
            beat=lambda: self._beat,
            log=log,
            capture_beat=self._capture_beat,
            on_stall=self._recover_stall,
        )
        self._vigia.start()

        # Nome MagicDNS do Tailscale (opcional): consultado uma vez, fora do
        # loop, para o app poder oferecer um endereco que nao muda. Sem
        # Tailscale, a consulta devolve "" e nada muda.
        self.dns_name = await asyncio.to_thread(self._detect_dns)
        if self.trust.travel_mode:
            log(
                "modo viagem ativo: so' conexoes pelo Tailscale "
                "(100.64.0.0/10) ou USB; descoberta UDP silenciosa"
            )

        # Detecta UAC/bloqueio/login e janelas elevadas desde o inicio, para que
        # um app que conecte no meio do aviso ja receba o estado atual.
        self._guard = ProtectionMonitor(self.grabber, self._set_warning)
        self._guard.start()

        extra = {}
        if ssl_ctx is not None:
            extra = {"ssl": ssl_ctx, "ssl_handshake_timeout": HELLO_TIMEOUT}
        server = await asyncio.start_server(
            self.handle_client, host=self.args.bind, port=self.args.port, **extra
        )
        try:
            await self.discovery()
        except OSError as exc:
            log(f"aviso: descoberta UDP indisponivel ({exc}); conecte pelo IP")

        for ip in local_ips():
            log(f"ouvindo em {ip}:{self.args.port}")
        log("pronto. Abra o app no celular e conecte.")
        log(
            "USB: rode  adb reverse tcp:%d tcp:%d  e use 127.0.0.1"
            % (self.args.port, self.args.port)
        )
        if ssl_ctx is not None:
            if self.trusted_https and self.dns_name:
                log(
                    "cliente web: https://%s:%d/ (HTTPS confiavel via Tailscale, "
                    "sem aviso no navegador)" % (self.dns_name, self.args.port)
                )
                log(
                    "cliente web (LAN): https://%s:%d/ (certificado local)"
                    % (self.pairing_host(), self.args.port)
                )
            else:
                log(
                    "cliente web: https://%s:%d/ (aceite o certificado local "
                    "no navegador)" % (self.pairing_host(), self.args.port)
                )

        self.start_tray()
        self.start_console()
        if self.ready_cb is not None:
            try:
                self.ready_cb()
            except Exception:  # noqa: BLE001
                pass
        if not getattr(self.args, "no_qr", False):
            self.show_pairing(open_image=getattr(self.args, "qr_open", False))

        try:
            await self._stop_event.wait()
        finally:
            server.close()
            try:
                await server.wait_closed()
            except Exception:  # noqa: BLE001
                pass
            if self._discovery_transport is not None:
                try:
                    self._discovery_transport.close()
                except Exception:  # noqa: BLE001
                    pass
            if self.tray is not None:
                try:
                    self.tray.stop()
                except Exception:  # noqa: BLE001
                    pass
            if self._guard is not None:
                self._guard.stop()
                self._guard = None
            if self._vigia is not None:
                self._vigia.stop()
                self._vigia = None
            if self._beat_task is not None:
                self._beat_task.cancel()
                self._beat_task = None
            if self.secure is not None:
                self.secure.close()
            _set_console_title(0, "")


def _is_lan_ip(ip: str) -> bool:
    """IP privado de LAN (exclui Tailscale/CGNAT 100.64/10)."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if addr.version != 4:
        return False
    if ip.startswith("100."):
        return False
    return addr.is_private and not addr.is_loopback and not addr.is_link_local


def _set_console_title(count: int, names: str = "") -> None:
    """Fallback quando nao ha icone de bandeja: avisa no titulo do console."""
    if os.name != "nt":
        return
    try:
        import ctypes

        if count <= 0:
            text = "Poltergeist - nenhuma conexao ativa"
        elif count == 1:
            text = f"Poltergeist - CONECTADO: {names}"
        else:
            text = f"Poltergeist - {count} conexoes ativas: {names}"
        ctypes.windll.kernel32.SetConsoleTitleW(text)
    except Exception:  # noqa: BLE001
        pass


def _print_qr(uri: str) -> None:
    """Desenha o QR no terminal (blocos Unicode)."""
    try:
        import qrcode
    except ImportError:
        print("(instale 'qrcode' para ver o QR no terminal: pip install qrcode)")
        return
    try:
        qr = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
        qr.add_data(uri)
        qr.make(fit=True)
        qr.print_ascii(invert=True)
    except Exception as exc:  # noqa: BLE001
        print(f"(nao foi possivel desenhar o QR: {exc})")


def _save_pair_image(uri: str, path: Path) -> bool:
    try:
        import qrcode

        img = qrcode.make(uri)
        img.save(path)
        security.restrict_permissions(path)
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"aviso: nao consegui salvar {path}: {exc}")
        return False


def local_ips() -> list[str]:
    ips: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    if not ips:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ips.append(s.getsockname()[0])
            s.close()
        except OSError:
            pass
    return ips or ["127.0.0.1"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Servidor de controle remoto local",
        epilog="O PIN e configurado uma vez com --set-pin e fica salvo em pin.txt.",
    )
    parser.add_argument("--port", type=int, default=8765, help="porta TCP (padrao 8765)")
    parser.add_argument(
        "--discovery-port",
        type=int,
        default=DISCOVERY_PORT,
        help=f"porta UDP de descoberta (padrao {DISCOVERY_PORT})",
    )
    parser.add_argument("--bind", default="0.0.0.0", help="interface de escuta")
    parser.add_argument("--monitor", type=int, default=1, help="monitor inicial (1 = principal)")
    parser.add_argument("--width", type=int, default=1600, help="largura inicial do video")
    parser.add_argument("--quality", type=int, default=70, help="qualidade JPEG inicial")
    parser.add_argument("--fps", type=int, default=30, help="fps inicial")
    parser.add_argument(
        "--video",
        choices=("auto", "h264", "hevc", "jpeg"),
        default="auto",
        help=(
            "video: auto (H.264 por padrao, com encoder de hardware quando "
            "disponivel; HEVC so' como 'economia de dados' a pedido do app), "
            "hevc preferido (exige encoder HEVC por hardware), h264 forcado, "
            "jpeg forcado"
        ),
    )
    parser.add_argument(
        "--encoder",
        default="auto",
        help=(
            "encoder de video: auto, h264_qsv, h264_nvenc, h264_amf, libx264, "
            "hevc_qsv, hevc_nvenc ou hevc_amf (HEVC so' por hardware)"
        ),
    )
    parser.add_argument("--no-gpu", action="store_true", help="forcar captura GDI (mss)")
    parser.add_argument(
        "--set-pin",
        action="store_true",
        help="define/troca o PIN (pede no terminal) e sai",
    )
    parser.add_argument(
        "--pin",
        default="",
        help="PIN para usar junto de --set-pin (evite: fica no historico)",
    )
    parser.add_argument(
        "--no-tls",
        action="store_true",
        help="desliga o TLS (APENAS diagnostico; exige PIN de 8+ caracteres)",
    )
    parser.add_argument(
        "--pair-ttl",
        type=int,
        default=int(security.PAIR_TTL),
        help="validade do QR de pareamento em segundos (30 a 600; padrao 180)",
    )
    parser.add_argument(
        "--no-qr",
        action="store_true",
        help="nao mostra o QR de pareamento ao iniciar (use q no console)",
    )
    parser.add_argument(
        "--qr-open",
        action="store_true",
        help="abre a imagem do QR (pair.png) ao iniciar",
    )
    parser.add_argument(
        "--no-tray",
        action="store_true",
        help="nao usa o icone de bandeja (aviso de conexao so no console)",
    )
    parser.add_argument(
        "--forget-devices",
        action="store_true",
        help="esquece todos os aparelhos pareados e sai",
    )
    parser.add_argument("--cert", default=str(CERT_PATH), help="certificado PEM")
    parser.add_argument("--key", default=str(KEY_PATH), help="chave privada PEM")
    return parser.parse_args()


def configure_pin(tls_enabled: bool, provided: str) -> int:
    """Cria/troca o PIN e devolve o codigo de saida do processo."""
    if provided:
        pin = provided
    else:
        try:
            pin = getpass.getpass("Novo PIN: ")
            repetido = getpass.getpass("Repita o PIN: ")
        except (KeyboardInterrupt, EOFError):
            print("\ncancelado.")
            return 1
        if pin != repetido:
            print("os PINs nao conferem.")
            return 1

    try:
        record = security.save_pin(PIN_PATH, pin, tls_enabled=tls_enabled)
    except (ValueError, security.PinFileError) as exc:
        print(f"erro: {exc}")
        return 1

    modo = "com TLS" if tls_enabled else "SEM TLS (--no-tls)"
    minimo = security.MIN_PIN_TLS if tls_enabled else security.MIN_PIN_PLAIN
    print(f"PIN salvo em {PIN_PATH} ({modo}).")
    print(
        "O PIN nao e gravado: pin.txt guarda apenas a chave derivada "
        f"(PBKDF2-HMAC-SHA256, {record.iterations} iteracoes)."
    )
    print(f"Minimo neste modo: {minimo} caracteres.")
    if record.requires_tls:
        print("PIN curto: so sera aceito com TLS ativo.")
    print("Reinicie o servidor para o novo PIN valer.")
    return 0


def _set_timer_resolution(high: bool) -> None:
    """Ativa/desativa o timer de 1 ms do Windows.

    Sem isso, `asyncio.sleep` arredonda sleeps curtos para ~15 ms e o loop de
    video nao sustenta 60 fps, mesmo com trabalho abaixo de 16,7 ms.
    """
    try:
        import ctypes

        fn = ctypes.windll.winmm.timeBeginPeriod
        if not high:
            fn = ctypes.windll.winmm.timeEndPeriod
        fn(1)
    except Exception:  # noqa: BLE001
        pass


def main() -> None:
    if sys.platform != "win32":
        print("Este servidor usa APIs do Windows (SendInput). Rode no Windows.")
        raise SystemExit(1)

    _set_timer_resolution(True)
    setup_logging()
    _silence_comtypes_shutdown()

    args = parse_args()
    tls_enabled = not args.no_tls
    cert_path = Path(args.cert)
    key_path = Path(args.key)

    if args.pin and not args.set_pin:
        print("erro: --pin na linha de comando ficaria visivel no historico.")
        print("       use  server.py --set-pin  (o PIN fica salvo em pin.txt).")
        raise SystemExit(2)

    if args.set_pin:
        raise SystemExit(configure_pin(tls_enabled, args.pin))

    devices = security.DeviceStore(DEVICES_PATH)
    if args.forget_devices:
        quantidade = len(devices.all())
        devices.clear()
        trust.TrustStore(TRUST_PATH).clear_networks()
        print(f"{quantidade} aparelho(s) pareado(s) esquecido(s).")
        print("Os aparelhos precisarao parear de novo (QR ou PIN).")
        return

    try:
        pin_record = security.load_pin(PIN_PATH)
    except security.PinFileError as exc:
        print(f"erro: {exc}")
        raise SystemExit(1) from None

    if pin_record is None:
        print(f"nenhum PIN configurado ({PIN_PATH}).")
        print("rode:  server.py --set-pin")
        raise SystemExit(1)

    if pin_record.requires_tls and not tls_enabled:
        print("erro: o PIN salvo e curto (4 a 7 caracteres) e exige TLS.")
        print("       rode com TLS, ou defina um PIN de 8+ caracteres:")
        print("       server.py --no-tls --set-pin")
        raise SystemExit(1)

    ssl_ctx = None
    fingerprint = ""
    trusted_name = ""
    if tls_enabled:
        try:
            novo = security.ensure_certificate(cert_path, key_path)
            # Certificado Let's Encrypt do nome MagicDNS (opcional): quando
            # existe, o navegador abre o cliente web sem aviso. O app continua
            # recebendo o autoassinado (pinning SPKI).
            trusted_name = tailscale_cert.prepare(cert_path.parent)
            tcert, tkey = tailscale_cert.cert_paths(cert_path.parent)
            ssl_ctx = security.build_ssl_context(
                cert_path,
                key_path,
                trusted_cert=tcert if trusted_name else None,
                trusted_key=tkey if trusted_name else None,
                trusted_names=(trusted_name,) if trusted_name else (),
            )
            fingerprint = security.spki_fingerprint(cert_path)
        except Exception as exc:  # noqa: BLE001
            print(f"erro ao preparar o TLS: {exc}")
            print("para diagnostico sem TLS: server.py --no-tls (exige PIN de 8+)")
            raise SystemExit(1) from None

    wininput.init_dpi()

    banner = r"""
 ____            _        _   ____            _
|  _ \ ___   ___| | _____| |_|  _ \  ___  ___| | __
| |_) / _ \ / __| |/ / _ \ __| | | |/ _ \/ __| |/ /
|  __/ (_) | (__|   <  __/ |_| |_| |  __/\__ \   <
|_|   \___/ \___|_|\_\___|\__|____/ \___||___/_|\_\
        controle remoto do seu PC pelo celular
"""
    print(banner)
    log(f"versao {VERSION}")

    if tls_enabled:
        log("TLS 1.3 ativo (certificado ECDSA P-256).")
        if novo:
            log(f"certificado novo em {cert_path}")
        if trusted_name:
            log(
                "HTTPS confiavel ativo para %s (certificado Tailscale/Let's "
                "Encrypt)" % trusted_name
            )
        log("impressao digital da chave publica (confira no app):")
        log("  " + security.format_fingerprint(fingerprint))
    else:
        log("AVISO: TLS DESATIVADO (--no-tls): o trafego vai em texto claro.")
        log("       use apenas para diagnostico em rede confiavel.")

    limiter = security.RateLimiter(STATE_PATH)
    tokens = security.PairingTokens(args.pair_ttl)

    server: Server | None = None
    try:
        server = Server(
            args,
            pin_record,
            limiter,
            tls_enabled,
            tokens=tokens,
            devices=devices,
            fingerprint=fingerprint,
            trusted_https=bool(trusted_name),
        )
        if server.encoder is not None:
            log(f"video H.264 disponivel ({server.encoder}); padrao do app: 30 fps")
        if server.encoder_hevc is not None:
            log(
                f"video HEVC por hardware disponivel ({server.encoder_hevc}); "
                "opcao 'economia de dados' no app"
            )
        if server.encoder is None and server.encoder_hevc is None:
            log("video: JPEG (encoder H.264/HEVC indisponivel ou desativado)")
        asyncio.run(server.run(ssl_ctx))
    except KeyboardInterrupt:
        print()
        log("encerrado.")
    except Exception:  # noqa: BLE001
        logger.exception("erro fatal")
        raise SystemExit(1) from None
    finally:
        # libera dxcam/mss antes do interpretador desmontar os objetos COM
        if server is not None:
            server.grabber.close()
        _set_timer_resolution(False)
        logging.shutdown()


if __name__ == "__main__":
    main()
