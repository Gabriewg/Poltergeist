# SPDX-License-Identifier: AGPL-3.0-or-later
"""Encoders de video in-process (PyAV), usados pelo servidor do Poltergeist.

Objetivo: trocar o JPEG por um stream H.264/HEVC de baixa latencia que o
Android decodifica direto no `Surface` (MediaCodec). O JPEG continua existindo
como fallback quando o PyAV/encoder nao esta disponivel ou quando o app e'
antigo. O H.264 e' o padrao, com encoder por hardware quando disponivel; o
HEVC e' opcional ("economia de dados") e so' e' detectado/usado com encoder
por hardware (QSV/NVENC/AMF), nunca com libx265.

Decisoes vindas do spike (`spike/RESULTS.md`):

* conversao BGR/BGRA -> NV12/I420 com `cv2.cvtColor` (sem swscale);
* QSV com `async_depth=2` e `forced_idr=1` (keyframe de verdade);
* libx264 como fallback de CPU (e `libx265` apenas no encoder de baixo nivel
  para testes; o servidor nao o detecta para a opcao de economia de dados);
* um pacote por quadro, sem B-frames, para o MediaCodec montar a fila;
* nunca descartar pacote ja codificado (quebraria as referencias).

O modulo nao conhece sockets nem asyncio: expoe `H264Stream` (nome historico,
aceita `codec="h264"` ou `"hevc"`), que recebe um quadro BGR/BGRA e devolve
pacotes Annex-B prontos para o protocolo.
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
# HEVC so' por hardware: a opcao "economia de dados" nao usa libx265 (CPU)
# porque o ganho de banda nao compensa o custo de encode e a compatibilidade.
HEVC_ENCODER_CANDIDATES = ("hevc_qsv", "hevc_nvenc", "hevc_amf")
CODECS = ("h264", "hevc")

# Chave de configuracao: (largura, altura, fps, bitrate, perfil_latencia_minima)
Config = tuple[int, int, int, int, bool]

# Um resultado por codec: False = ainda nao detectado, None = indisponivel.
_detected: dict[str, str | None | bool] = {c: False for c in CODECS}


class H264Unavailable(RuntimeError):
    """Nenhum encoder utilizavel (ou a configuracao falhou)."""


def available() -> bool:
    """Ha PyAV e OpenCV? (nao garante que exista encoder de hardware)"""
    return av is not None and cv2 is not None


def encoder_candidates(codec: str = "h264") -> tuple[str, ...]:
    """Nomes de encoder aceitos para o codec (h264 ou hevc)."""
    return HEVC_ENCODER_CANDIDATES if codec == "hevc" else ENCODER_CANDIDATES


def _encoder_order(preferred: str = "auto", codec: str = "h264") -> list[str]:
    nomes = [
        n
        for n in encoder_candidates(codec)
        if av is not None and n in av.codecs_available
    ]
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
    if name == "libx265":
        # Mesmo espirito do x264: sem B-frames, headers repetidos e renovacao
        # gradual (intra-refresh) para nao gerar IDR gigante a cada segundo.
        return "yuv420p", {
            "preset": "ultrafast",
            "tune": "zerolatency",
            "x265-params": (
                "log-level=error:repeat-headers=1:scenecut=0:intra-refresh=1"
            ),
        }
    if name == "hevc_qsv":
        # `hevc_qsv` nao aceita `low_power` nesta versao do FFmpeg e ignora
        # intra_refresh; o perfil minimo so' tira a fila extra do async_depth.
        return "nv12", {
            "preset": "veryfast",
            "async_depth": str(max(1, 1 if low_latency else async_depth)),
            "forced_idr": "1",
        }
    if name == "hevc_nvenc":
        return "nv12", {"zerolatency": "1"}
    if name == "hevc_amf":
        return "nv12", {}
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


def detect(
    preferred: str = "auto", *, refresh: bool = False, codec: str = "h264"
) -> str | None:
    """Escolhe o melhor encoder realmente utilizavel nesta maquina.

    Nao basta olhar `codecs_available`: `h264_nvenc`/`h264_amf` aparecem na
    lista mesmo sem GPU compativel. Por isso abrimos e codificamos um quadro
    de teste. O resultado fica em cache, separado por codec. Para HEVC so'
    candidatos de hardware (QSV/NVENC/AMF), sem fallback `libx265`.
    """
    if codec not in CODECS:
        codec = "h264"
    atual = _detected.get(codec, False)
    if atual is not False and not refresh:
        return atual if isinstance(atual, str) else None
    if not available():
        _detected[codec] = None
        return None

    rotulo = "HEVC" if codec == "hevc" else "H.264"
    for name in _encoder_order(preferred, codec):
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
        log.info("encoder %s selecionado: %s", rotulo, name)
        _detected[codec] = name
        return name

    log.info("nenhum encoder %s utilizavel; video seguira em JPEG", rotulo)
    _detected[codec] = None
    return None


# ------------------------------------------------------------------ bitstream


def _nal_type(nal: bytes, codec: str = "h264") -> int:
    """Tipo do NAL: 1 byte de header no H.264; 2 bytes no HEVC."""
    if not nal:
        return -1
    if codec == "hevc":
        if len(nal) < 2:
            return -1
        return (nal[0] >> 1) & 0x3F
    return nal[0] & 0x1F


def nal_types(data: bytes, codec: str = "h264") -> list[int]:
    """Tipos dos NALs de um access unit Annex-B (sem decodificar)."""
    return [_nal_type(nal, codec) for nal in _annexb_nals(data)]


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


def _length_prefixed_nals(data: bytes, width: int) -> list[bytes]:
    """NALs em formato AVCC (tamanho em big-endian antes de cada NAL)."""
    nals: list[bytes] = []
    i, n = 0, len(data)
    while i + width <= n:
        size = int.from_bytes(data[i : i + width], "big")
        i += width
        if size <= 0 or i + size > n:
            return []
        nals.append(data[i : i + size])
        i += size
    return nals if i == n else []


def _hvcc_nals(data: bytes) -> list[bytes]:
    """NALs de um extradata HEVCDecoderConfigurationRecord (hvcC)."""
    try:
        if len(data) < 23 or data[0] != 1:
            return []
        nals: list[bytes] = []
        i = 23
        for _ in range(data[22]):
            if i + 3 > len(data):
                return []
            quantidade = int.from_bytes(data[i + 1 : i + 3], "big")
            i += 3
            for _ in range(quantidade):
                if i + 2 > len(data):
                    return []
                size = int.from_bytes(data[i : i + 2], "big")
                i += 2
                if size <= 0 or i + size > len(data):
                    return []
                nals.append(data[i : i + size])
                i += size
        return nals if i == len(data) else []
    except Exception:  # noqa: BLE001 - extradata malformado nao derruba
        return []


def _split_nals(data: bytes, codec: str = "h264") -> list[bytes]:
    """Extrai NALs de Annex-B, hvcC ou AVCC (4 ou 2 bytes de tamanho)."""
    nals = _annexb_nals(data)
    if nals:
        return nals
    if codec == "hevc":
        nals = _hvcc_nals(data)
        if nals:
            return nals
    for width in (4, 2):
        nals = _length_prefixed_nals(data, width)
        if nals:
            return nals
    return []


def extract_csd(data: bytes, codec: str = "h264") -> bytes | None:
    """Monta o CSD Annex-B a partir de um bloco Annex-B ou extradata.

    H.264: SPS (7) + PPS (8). HEVC: VPS (32) + SPS (33) + PPS (34), na ordem
    exigida pelo MediaCodec.
    """
    nals = _split_nals(data, codec)
    if codec == "hevc":
        vps = [n for n in nals if _nal_type(n, codec) == 32]
        sps = [n for n in nals if _nal_type(n, codec) == 33]
        pps = [n for n in nals if _nal_type(n, codec) == 34]
        if not vps or not sps or not pps:
            return None
        return b"".join(
            b"\x00\x00\x00\x01" + n for n in (vps[0], sps[0], pps[0])
        )
    sps = [n for n in nals if _nal_type(n, codec) == 7]
    pps = [n for n in nals if _nal_type(n, codec) == 8]
    if not sps or not pps:
        return None
    return b"".join(b"\x00\x00\x00\x01" + n for n in (sps[0], pps[0]))


def _nv12_from_i420(yuv: np.ndarray, width: int, height: int) -> np.ndarray:
    """I420 planar (cv2) -> NV12 intercalado (QSV/NVENC/AMF).

    O OpenCV nao tem BGR->NV12 direto nesta versao: ele entrega I420 (planos
    Y, U, V). O resultado NV12 e' montado direto no buffer final (Y copiado
    uma vez; U/V intercalados por `cv2.merge` direto na view do plano UV),
    sem copia extra de um buffer intercalado temporario.
    """
    flat = yuv.reshape(-1)
    pixels = width * height
    out = np.empty((height * 3 // 2, width), np.uint8)
    out[:height, :] = flat[:pixels].reshape(height, width)
    croma = flat[pixels:]
    meio = croma.size // 2
    u = croma[:meio].reshape(height // 2, width // 2)
    v = croma[meio:].reshape(height // 2, width // 2)
    destino = out[height:, :].reshape(height // 2, width // 2, 2)
    cv2.merge((u, v), dst=destino)
    return out


def _resize_into_scratch(
    arr: np.ndarray,
    width: int,
    height: int,
    interp: int,
    scratch: dict,
) -> np.ndarray:
    """Redimensiona reutilizando o buffer de resize guardado no `scratch`.

    Evita alocar um array de ate' varios MB a cada quadro (30/60 vezes por
    segundo). O buffer e' so' intermediario: a conversao de cor sempre gera
    um array novo, porque o `VideoFrame` do PyAV referencia a memoria ate' o
    encoder consumir o quadro.
    """
    chave = (width, height, arr.ndim, arr.shape[2] if arr.ndim == 3 else 0)
    buf = scratch.get("resize")
    if (
        not isinstance(buf, np.ndarray)
        or buf.shape != (height, width) + arr.shape[2:]
        or buf.dtype != arr.dtype
        or scratch.get("resize_key") != (chave, arr.dtype.str)
    ):
        buf = np.empty((height, width) + arr.shape[2:], dtype=arr.dtype)
        scratch["resize"] = buf
        scratch["resize_key"] = (chave, arr.dtype.str)
    cv2.resize(arr, (width, height), dst=buf, interpolation=interp)
    return buf


def to_frame(
    arr: np.ndarray,
    is_bgr: bool,
    width: int,
    height: int,
    pix_fmt: str,
    *,
    fast: bool,
    scratch: dict | None = None,
):
    """Converte a captura (BGR do dxcam, BGRA do mss) no formato do encoder.

    `fast` troca INTER_AREA por INTER_LINEAR. Em 30 fps (padrao) e em 60 fps o
    gargalo e' o mesmo: 1366x768 -> 1280x720 cai de ~5,7 ms para ~1,7 ms, o que
    mantem o quadro inteiro dentro dos 33 ms. Sem `fast` sobra pouco para o
    encoder + rede, e o loop oscila abaixo de 30.

    `scratch` (dict por stream, nunca compartilhado entre threads) reaproveita
    o buffer intermediario do resize.
    """
    src_h, src_w = arr.shape[:2]
    if (width, height) != (src_w, src_h):
        interp = cv2.INTER_LINEAR if fast else cv2.INTER_AREA
        if scratch is not None:
            img = _resize_into_scratch(arr, width, height, interp, scratch)
        else:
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
    """Um encoder aberto (H.264 ou HEVC). Nao e' thread-safe: use na thread da captura."""

    def __init__(self, name: str, codec: str = "h264") -> None:
        self.name = name
        self.codec = codec if codec in CODECS else "h264"
        self._ctx = None
        self.config: Config | None = None
        self._pix_fmt = "nv12"
        self._pts = 0
        self._csd: bytes | None = None
        self._pending_csd: bytes | None = None
        self._pending_key = True
        # Buffer intermediario do resize; fica no stream (uma thread so').
        self._scratch: dict = {}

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
        # QSV expoe VPS/SPS/PPS no extradata logo apos abrir; x264/x265 manda
        # junto do primeiro keyframe. Em ambos os casos o CSD e' enviado antes
        # do video.
        self._csd = (
            extract_csd(bytes(self._ctx.extradata), self.codec)
            if self._ctx.extradata
            else None
        )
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
        self._scratch.clear()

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
            raise H264Unavailable(f"encoder {self.codec} nao configurado")
        width, height, fps, _, _ = self.config
        # INTER_LINEAR tambem em 30 fps: o resize passa a custar ~1,7 ms em vez
        # de ~5,7 ms, folga necessaria para o encoder + envio caberem no quadro.
        fast = fps >= 30
        plane = to_frame(
            arr,
            is_bgr,
            width,
            height,
            self._pix_fmt,
            fast=fast,
            scratch=self._scratch,
        )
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
            tipos = nal_types(data, self.codec)
            if self.codec == "hevc":
                tem_csd = 32 in tipos and 33 in tipos and 34 in tipos
            else:
                tem_csd = 7 in tipos and 8 in tipos
            if self._csd is None and tem_csd:
                csd = extract_csd(data, self.codec)
                if csd is not None:
                    self._csd = csd
                    self._pending_csd = csd
        return pacotes


def is_keyframe(packet: bytes, codec: str = "h264") -> bool:
    """IDR/IRAP presente? Nao confie em `packet.is_keyframe` (QSV nao marca)."""
    tipos = nal_types(packet, codec)
    if codec == "hevc":
        # IRAP (BLA/IDR/CRA): tipos 16..23 no HEVC.
        return any(16 <= t <= 23 for t in tipos)
    return 5 in tipos


def csd_for(
    width: int, height: int, csd: bytes, codec: str = "h264"
) -> bytes:
    """Payload do VIDEO_CONFIG: 2 bytes largura + 2 bytes altura + CSD.

    H.264 mantem o formato historico (compativel com apps antigos). No HEVC
    (que so' chega a apps novos) um byte marcador 0x01 vem antes do CSD para
    o app nao depender da ordem do SCREEN.
    """
    base = int(width).to_bytes(2, "big") + int(height).to_bytes(2, "big")
    if codec == "hevc":
        return base + b"\x01" + csd
    return base + csd
