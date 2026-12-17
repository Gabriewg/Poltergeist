# SPDX-License-Identifier: AGPL-3.0-or-later
"""Encoder H.264 in-process (PyAV), usado pelo servidor do Poltergeist.

Objetivo: trocar o JPEG por um stream H.264 de baixa latencia que o Android
decodifica direto no `Surface` (MediaCodec). O JPEG continua existindo como
fallback quando o PyAV/encoder nao esta disponivel ou quando o app e' antigo.

Decisoes vindas do spike (`spike/RESULTS.md`):

* conversao BGR/BGRA -> NV12/I420 com `cv2.cvtColor` (sem swscale);
* QSV com `async_depth=2` e `forced_idr=1` (keyframe de verdade);
* libx264 como fallback (`ultrafast`, `zerolatency`, sem B-frames);
* um pacote por quadro, sem B-frames, para o MediaCodec montar a fila;
* nunca descartar pacote ja codificado (quebraria as referencias).

O modulo nao conhece sockets nem asyncio: expõe `H264Stream`, que recebe um
quadro BGR/BGRA e devolve pacotes Annex-B prontos para o protocolo.
"""

from __future__ import annotations

import logging
from fractions import Fraction

import numpy as np

try:
    import av
except Exception:  # pragma: no cover - opcional em ambientes sem PyAV
    av = None

try:
    import cv2
except Exception:  # pragma: no cover - o servidor exige OpenCV
    cv2 = None

log = logging.getLogger("poltergeist")

# Ordem de preferencia: GPU primeiro, CPU por ultimo.
ENCODER_CANDIDATES = ("h264_qsv", "h264_nvenc", "h264_amf", "libx264")

# Chave de configuracao: (largura, altura, fps, bitrate, perfil_latencia_minima)
Config = tuple[int, int, int, int, bool]

_detected: str | None | bool = False  # False = ainda nao detectado


class H264Unavailable(RuntimeError):
    """Nenhum encoder H.264 utilizavel (ou a configuracao falhou)."""


def available() -> bool:
    """Ha PyAV e OpenCV? (nao garante que exista encoder de hardware)"""
    return av is not None and cv2 is not None


def _encoder_order(preferred: str = "auto") -> list[str]:
    nomes = [n for n in ENCODER_CANDIDATES if av is not None and n in av.codecs_available]
    if preferred in nomes:
        return [preferred] + [n for n in nomes if n != preferred]
    return nomes


def _options(
    name: str,
    async_depth: int,
    low_latency: bool = False,
) -> tuple[str, dict]:
    """Formato de pixel e opcoes de abertura do encoder.

    So usamos opcoes que existem nas versoes estaveis do FFmpeg. Opcao
    desconhecida faz o `open()` falhar e o encoder e' descartado, por isso
    NVENC/AMF ficam com o minimo necessario (nao da para testar aqui).

    `low_latency` (perfil "Latencia minima"): tira o estagio extra de fila do
    QSV (`async_depth=1`). O x264 sempre usa intra-refresh (ver abaixo).
    """
    if name == "libx264":
        # intra-refresh: em vez de um IDR gigante a cada segundo (pico de
        # bitrate/latencia), as fatias vao sendo renovadas ao longo do GOP.
        # Um keyframe explicito (pict_type=I) ainda sai como IDR de verdade,
        # que e' o que a reconexao/recuperacao do app usa.
        return "yuv420p", {
            "preset": "ultrafast",
            "tune": "zerolatency",
            "x264-params": (
                "repeat-headers=1:scenecut=0:sliced-threads=1:intra-refresh=1"
            ),
        }
    if name == "h264_qsv":
        return "nv12", {
            "preset": "veryfast",
            "async_depth": str(max(1, 1 if low_latency else async_depth)),
            # Faz o keyframe pedido por `pict_type = I` virar IDR de verdade.
            "forced_idr": "1",
        }
    if name == "h264_nvenc":
        return "nv12", {"zerolatency": "1"}
    return "nv12", {}


def _open_codec(
    name: str,
    width: int,
    height: int,
    fps: int,
    bitrate: int,
    async_depth: int = 2,
    low_latency: bool = False,
):
    pix_fmt, options = _options(name, async_depth, low_latency)
    ctx = av.CodecContext.create(name, "w")
    ctx.width = width
    ctx.height = height
    ctx.pix_fmt = pix_fmt
    ctx.time_base = Fraction(1, max(1, fps))
    ctx.framerate = Fraction(max(1, fps), 1)
    ctx.bit_rate = int(bitrate)
    # VBV/CBR aproximado: teto de taxa + buffer de 0,5 s limitam os picos
    # (principalmente o IDR periodico que ainda sobra no QSV). Sem isso o
    # encoder estoura o proprio alvo e enfileira pacotes no Wi-Fi/4G.
    ctx.max_bit_rate = int(bitrate)
    ctx.rc_buffer_size = max(1, int(bitrate) // 2)
    # 1 keyframe por segundo: recuperacao rapida sem gastar banda demais.
    ctx.gop_size = max(1, fps)
    ctx.max_b_frames = 0
    ctx.options = dict(options)
    ctx.open()
    return ctx


def _dummy_frame(name: str, width: int, height: int):
    pix_fmt, _ = _options(name, 2)
    if pix_fmt == "nv12":
        buf = np.full((height * 3 // 2, width), 16, np.uint8)
        return av.VideoFrame.from_ndarray(buf, format="nv12")
    buf = np.full((height * 3 // 2, width), 16, np.uint8)
    return av.VideoFrame.from_ndarray(buf, format="yuv420p")


def detect(preferred: str = "auto", *, refresh: bool = False) -> str | None:
    """Escolhe o melhor encoder realmente utilizavel nesta maquina.

    Nao basta olhar `codecs_available`: `h264_nvenc`/`h264_amf` aparecem na
    lista mesmo sem GPU compativel. Por isso abrimos e codificamos um quadro
    de teste. O resultado fica em cache.
    """
    global _detected
    if _detected is not False and not refresh:
        return _detected if isinstance(_detected, str) else None
    if not available():
        _detected = None
        return None

    for name in _encoder_order(preferred):
        try:
            ctx = _open_codec(name, 640, 360, 30, 1_000_000)
            try:
                list(ctx.encode(_dummy_frame(name, 640, 360)))
            finally:
                try:
                    ctx.encode(None)
                except Exception:  # noqa: BLE001
                    pass
                del ctx
        except Exception as exc:  # noqa: BLE001
            log.info("encoder %s indisponivel (%s)", name, exc)
            continue
        log.info("encoder H.264 selecionado: %s", name)
        _detected = name
        return name

    log.info("nenhum encoder H.264 utilizavel; video seguira em JPEG")
    _detected = None
    return None


# ------------------------------------------------------------------ bitstream


def nal_types(data: bytes) -> list[int]:
    """Tipos dos NALs de um access unit Annex-B (sem decodificar)."""
    tipos: list[int] = []
    i, n = 0, len(data)
    while i + 3 < n:
        if data[i] == 0 and data[i + 1] == 0 and data[i + 2] == 1:
            inicio = i + 3
            if inicio < n:
                tipos.append(data[inicio] & 0x1F)
            i = inicio
            while i + 3 < n and not (
                data[i] == 0
                and data[i + 1] == 0
                and (data[i + 2] == 1 or (data[i + 2] == 0 and data[i + 3] == 1))
            ):
                i += 1
        else:
            i += 1
    return tipos


def _annexb_nals(data: bytes) -> list[bytes]:
    """Divide um buffer Annex-B em NALs (com o byte de header)."""
    out: list[bytes] = []
    i, n = 0, len(data)
    inicio: int | None = None
    while i + 3 < n:
        if data[i] == 0 and data[i + 1] == 0:
            if data[i + 2] == 1:
                if inicio is not None:
                    out.append(data[inicio:i])
                i += 3
                inicio = i
                continue
            if data[i + 2] == 0 and i + 3 < n and data[i + 3] == 1:
                if inicio is not None:
                    out.append(data[inicio:i])
                i += 4
                inicio = i
                continue
        i += 1
    if inicio is not None and inicio < n:
        out.append(data[inicio:n])
    return [nal for nal in out if nal]


def extract_csd(data: bytes) -> bytes | None:
    """Monta SPS+PPS (Annex-B) a partir de um bloco Annex-B ou extradata."""
    nals = _annexb_nals(data)
    if not nals:
        # extradata AVCC: [2 bytes tamanho][NAL]...
        nals = []
        i = 0
        while i + 2 <= len(data):
            (size,) = int.from_bytes(data[i : i + 2], "big")
            i += 2
            if size <= 0 or i + size > len(data):
                break
            nals.append(data[i : i + size])
            i += size
    sps = [n for n in nals if (n[0] & 0x1F) == 7]
    pps = [n for n in nals if (n[0] & 0x1F) == 8]
    if not sps or not pps:
        return None
    return b"".join(b"\x00\x00\x00\x01" + n for n in (sps[0], pps[0]))


def _nv12_from_i420(yuv: np.ndarray, width: int, height: int) -> np.ndarray:
    """I420 planar (cv2) -> NV12 intercalado (QSV/NVENC/AMF)."""
    y = yuv[:height, :]
    u = yuv[height : height + height // 4, :].reshape(height // 2, width // 2)
    v = yuv[height + height // 4 :, :].reshape(height // 2, width // 2)
    uv = np.empty((height // 2, width), np.uint8)
    uv[:, 0::2] = u
    uv[:, 1::2] = v
    out = np.empty((height * 3 // 2, width), np.uint8)
    out[:height, :] = y
    out[height:, :] = uv
    return out


def to_frame(
    arr: np.ndarray,
    is_bgr: bool,
    width: int,
    height: int,
    pix_fmt: str,
    *,
    fast: bool,
):
    """Converte a captura (BGR do dxcam, BGRA do mss) no formato do encoder.

    `fast` troca INTER_AREA por INTER_LINEAR. Em 30 fps (padrao) e em 60 fps o
    gargalo e' o mesmo: 1366x768 -> 1280x720 cai de ~5,7 ms para ~1,7 ms, o que
    mantem o quadro inteiro dentro dos 33 ms. Sem `fast` sobra pouco para o
    encoder + rede, e o loop oscila abaixo de 30.
    """
    src_h, src_w = arr.shape[:2]
    if (width, height) != (src_w, src_h):
        interp = cv2.INTER_LINEAR if fast else cv2.INTER_AREA
        img = cv2.resize(arr, (width, height), interpolation=interp)
    else:
        img = arr

    if img.ndim == 3 and img.shape[2] == 4:
        code = cv2.COLOR_BGRA2YUV_I420
    else:
        code = cv2.COLOR_BGR2YUV_I420
    yuv = cv2.cvtColor(img, code)

    if pix_fmt == "nv12":
        return _nv12_from_i420(yuv, width, height)
    return yuv


# ------------------------------------------------------------------ stream


class H264Stream:
    """Um encoder aberto. Nao e' thread-safe: use na thread da captura."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._ctx = None
        self.config: Config | None = None
        self._pix_fmt = "nv12"
        self._pts = 0
        self._csd: bytes | None = None
        self._pending_csd: bytes | None = None
        self._pending_key = True

    # -- ciclo de vida

    def configure(
        self,
        width: int,
        height: int,
        fps: int,
        bitrate: int,
        low_latency: bool = False,
    ) -> bool:
        """(Re)abre o encoder. Devolve True quando a configuracao mudou."""
        width = max(2, width - (width % 2))
        height = max(2, height - (height % 2))
        cfg = (width, height, max(1, fps), int(bitrate), bool(low_latency))
        if self._ctx is not None and self.config == cfg:
            return False
        self._release()
        depth = 1 if low_latency else 2
        self._pix_fmt, _ = _options(self.name, depth, low_latency)
        self._ctx = _open_codec(
            self.name, width, height, fps, bitrate, depth, low_latency
        )
        self.config = cfg
        self._pts = 0
        # QSV expoe SPS/PPS no extradata logo apos abrir; o x264 manda junto do
        # primeiro keyframe. Em ambos os casos o CSD e' enviado antes do video.
        self._csd = extract_csd(bytes(self._ctx.extradata)) if self._ctx.extradata else None
        self._pending_csd = self._csd
        self._pending_key = True
        return True

    def _release(self) -> None:
        if self._ctx is not None:
            try:
                self._ctx.encode(None)  # descarta a fila do encoder
            except Exception:  # noqa: BLE001
                pass
        self._ctx = None

    def close(self) -> None:
        self._release()
        self.config = None

    # -- codificacao

    def take_csd(self) -> bytes | None:
        """SPS/PPS que precisam ser reenviados ao app (uma vez)."""
        csd = self._pending_csd
        self._pending_csd = None
        return csd

    def current_csd(self) -> bytes | None:
        """SPS/PPS atuais, sem consumir.

        Usado quando o app reconecta ou recria o decoder: ele precisa receber
        a configuracao de novo, senao fica exibindo o ultimo quadro.
        """
        return self._csd or self._pending_csd

    def encode(
        self, arr: np.ndarray, is_bgr: bool, *, force_key: bool = False
    ) -> list[bytes]:
        """Converte e codifica um quadro. Devolve pacotes Annex-B (0..N)."""
        if self._ctx is None or self.config is None:
            raise H264Unavailable("encoder H.264 nao configurado")
        width, height, fps, _, _ = self.config
        # INTER_LINEAR tambem em 30 fps: o resize passa a custar ~1,7 ms em vez
        # de ~5,7 ms, folga necessaria para o encoder + envio caberem no quadro.
        fast = fps >= 30
        plane = to_frame(arr, is_bgr, width, height, self._pix_fmt, fast=fast)
        frame = av.VideoFrame.from_ndarray(plane, format=self._pix_fmt)

        frame.pts = self._pts
        self._pts += 1
        if force_key or self._pending_key:
            self._pending_key = False
            frame.pict_type = av.video.frame.PictureType.I

        pacotes: list[bytes] = []
        for packet in self._ctx.encode(frame):
            data = bytes(packet)
            pacotes.append(data)
            tipos = nal_types(data)
            if self._csd is None and 7 in tipos and 8 in tipos:
                csd = extract_csd(data)
                if csd is not None:
                    self._csd = csd
                    self._pending_csd = csd
        return pacotes


def is_keyframe(packet: bytes) -> bool:
    """IDR presente? Nao confie em `packet.is_keyframe` (QSV nao marca)."""
    return 5 in nal_types(packet)


def csd_for(width: int, height: int, csd: bytes) -> bytes:
    """Payload do VIDEO_CONFIG: 2 bytes largura + 2 bytes altura + SPS/PPS."""
    return int(width).to_bytes(2, "big") + int(height).to_bytes(2, "big") + csd
