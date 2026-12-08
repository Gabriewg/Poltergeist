# SPDX-License-Identifier: AGPL-3.0-or-later
"""Spike isolado: H.264 60 fps vs JPEG no pipeline do Poltergeist.

Nao altera o servidor nem o app. Mede, nesta maquina:

  * captura real da tela (dxcam com fallback para mss);
  * conversao/escala para NV12 e encode H.264 via PyAV (QSV/NVENC/AMF/x264);
  * atraso do encoder (frames ate sair o primeiro pacote);
  * capacidade (ms/frame) e um teste ritmado a 60 fps;
  * banda gerada e CPU do processo;
  * baseline JPEG (cv2.imencode) no mesmo conteudo;
  * validacao do bitstream com decoder H.264 do proprio PyAV.

Uso:
    server\\.venv\\Scripts\\python.exe spike\\h264_bench.py
    server\\.venv\\Scripts\\python.exe spike\\h264_bench.py --frames 240 --json spike\\results.json
"""

from __future__ import annotations

import argparse
import ctypes
import gc
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np


# ------------------------------------------------------------------ captura

class ScreenCapture:
    """Captura BGR/BGRA usando dxcam (preferido) ou mss."""

    def __init__(self) -> None:
        self.backend = "mss"
        self._cam = None
        self._last = None
        self._sct = None
        self._mon = None

        try:
            import dxcam

            self._cam = dxcam.create(output_idx=0, output_color="BGR")
            # o primeiro grab inicializa o duplicador e pode demorar
            self._last = self._cam.grab()
            self.backend = "dxcam"
        except Exception as exc:  # noqa: BLE001
            print(f"dxcam indisponivel ({exc}); usando mss", file=sys.stderr)
            import mss

            factory = getattr(mss, "MSS", None) or mss.mss
            self._sct = factory()
            self._mon = self._sct.monitors[1]

    def grab(self) -> np.ndarray:
        """Retorna um frame novo ou reaproveita o ultimo (tela parada)."""
        if self._cam is not None:
            try:
                frame = self._cam.grab()
            except Exception:  # noqa: BLE001
                frame = None
            if frame is not None:
                self._last = frame
            return self._last

        shot = self._sct.grab(self._mon)
        arr = np.asarray(shot)  # BGRA
        self._last = cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR)
        return self._last

    @property
    def source_size(self) -> tuple[int, int]:
        arr = self._last
        return int(arr.shape[1]), int(arr.shape[0])

    def close(self) -> None:
        try:
            if self._cam is not None:
                self._cam.release()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self._sct is not None:
                self._sct.close()
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------ encoder

@dataclass
class EncoderSpec:
    name: str
    options: dict[str, str] = field(default_factory=dict)


SPECS = {
    "qsv": EncoderSpec(
        "h264_qsv",
        {
            # async_depth=1 + low_delay_brc=1 foi o unico combo testado que
            # entregou 1 pacote por frame sem atraso no UHD 620.
            # async_depth=1 entrega 1 pacote por frame sem atraso. O
            # low_delay_brc derrubava o bitrate/qualidade demais (1 KB/frame).
            "preset": "veryfast",
            "async_depth": "1",
        },
    ),
    "nvenc": EncoderSpec(
        "h264_nvenc",
        {
            "preset": "p1",
            "tune": "ull",
            "delay": "0",
            "rc": "cbr",
            "bf": "0",
        },
    ),
    "amf": EncoderSpec(
        "h264_amf",
        {
            "usage": "ultralowlatency",
            "quality": "speed",
            "rc": "cbr",
            "bf": "0",
        },
    ),
    "mf": EncoderSpec("h264_mf", {}),
    "x264": EncoderSpec(
        "libx264",
        {
            "preset": "ultrafast",
            "tune": "zerolatency",
            "x264-params": (
                "repeat-headers=1:keyint=60:min-keyint=60:"
                "scenecut=0:sliced-threads=1"
            ),
        },
    ),
}


def open_encoder(
    spec: EncoderSpec, width: int, height: int, fps: int, bitrate: int
) -> av.CodecContext:
    ctx = av.CodecContext.create(spec.name, "w")
    ctx.width = width
    ctx.height = height
    ctx.pix_fmt = "nv12"
    ctx.time_base = Fraction(1, fps)
    ctx.framerate = Fraction(fps, 1)
    ctx.bit_rate = bitrate
    ctx.bit_rate_tolerance = max(bitrate // 2, 1)
    ctx.gop_size = fps
    ctx.max_b_frames = 0
    ctx.options = dict(spec.options)
    return ctx


def to_nv12(arr_bgr: np.ndarray, width: int, height: int) -> av.VideoFrame:
    frame = av.VideoFrame.from_ndarray(arr_bgr, format="bgr24")
    return frame.reformat(width=width, height=height, format="nv12")


def drain(ctx: av.CodecContext) -> list[av.Packet]:
    return list(ctx.encode(None))


# ------------------------------------------------------------------ conteudo

class Motion:
    """Adiciona movimento/detalhe ao frame real para exercitar o encoder."""

    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        tile_w = max(160, width // 6)
        tile_h = max(90, height // 6)
        tile = np.zeros((tile_h, tile_w, 3), np.uint8)
        tile[:] = (24, 24, 28)
        for i in range(5):
            y = int(tile_h * (i + 1) / 6)
            cv2.line(tile, (0, y), (tile_w, y), (40 + i * 40, 200 - i * 30, 90), 2)
        cv2.putText(
            tile,
            "POLTERGEIST 60 FPS",
            (8, tile_h // 2),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (230, 230, 230),
            1,
            cv2.LINE_AA,
        )
        # um bloco de detalhe que muda de posicao a cada frame
        cv2.rectangle(tile, (4, 4), (tile_w - 8, tile_h - 8), (200, 60, 40), 2)
        self.tile = tile
        self.i = 0

    def apply(self, frame: np.ndarray) -> None:
        h, w = frame.shape[:2]
        self.i += 1
        span_x = max(1, w - self.tile.shape[1])
        span_y = max(1, h - self.tile.shape[0])
        # movimento diagonal + "scroll" vertical de uma faixa clara
        x = int((self.i * 7) % span_x)
        y = int((self.i * 4) % span_y)
        frame[y:y + self.tile.shape[0], x:x + self.tile.shape[1]] = self.tile
        bar_x = int((self.i * 11) % max(1, w - 6))
        cv2.rectangle(frame, (bar_x, 0), (bar_x + 6, h - 1), (250, 250, 250), -1)
        # faixa horizontal com listras: bordas verticais em movimento
        band_y = int((self.i * 5) % max(1, h - 30))
        for k in range(0, w, 24):
            color = (20, 20, 20) if (k // 24 + self.i) % 2 else (235, 235, 235)
            frame[band_y:band_y + 24, k:k + 12] = color


# ------------------------------------------------------------------ medição

@dataclass
class Timing:
    capture_ms: list[float] = field(default_factory=list)
    prep_ms: list[float] = field(default_factory=list)
    scale_ms: list[float] = field(default_factory=list)
    encode_ms: list[float] = field(default_factory=list)
    total_ms: list[float] = field(default_factory=list)

    def summary(self) -> dict:
        def stats(values: list[float]) -> dict:
            if not values:
                return {"avg": 0.0, "p95": 0.0, "max": 0.0}
            ordered = sorted(values)
            return {
                "avg": round(statistics.fmean(values), 2),
                "p95": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))], 2),
                "max": round(ordered[-1], 2),
            }

        # pipeline = o que o servidor realmente faz (capturar, converter, codificar).
        # "prep" e' o overlay artificial do spike e "total" inclui ele.
        pipeline = [
            c + s + e
            for c, s, e in zip(self.capture_ms, self.scale_ms, self.encode_ms)
        ]
        return {
            "capture": stats(self.capture_ms),
            "prep": stats(self.prep_ms),
            "scale": stats(self.scale_ms),
            "encode": stats(self.encode_ms),
            "pipeline": stats(pipeline),
            "total": stats(self.total_ms),
        }


@dataclass
class Result:
    codec_key: str
    codec: str
    width: int
    height: int
    fps: int
    bitrate: int
    mode: str
    frames: int
    packets: int
    first_packet_frame: int | None
    delay_frames: int | None
    kb_per_frame: float
    mbps: float
    timing: dict
    capacity_fps: float
    pipeline_ms_avg: float
    paced_fps: float | None
    late_frames_pct: float | None
    cpu_pct: float
    decoded_frames: int | None
    decode_ms_avg: float | None
    first_keyframe_nals: list[int]
    notes: str = ""


def scan_nals(data: bytes) -> list[int]:
    """Tipos NAL (Annex-B) do primeiro pacote, so para diagnostico."""
    nals: list[int] = []
    i = 0
    while True:
        j = data.find(b"\x00\x00\x01", i)
        if j < 0:
            break
        if j + 3 < len(data):
            nals.append(data[j + 3] & 0x1F)
        i = j + 3
    return nals


def decode_file(path: Path, expect: int) -> tuple[int, float]:
    """Decodifica o .h264 gerado (software) e mede ms/frame."""
    count = 0
    total = 0.0
    with av.open(str(path), format="h264") as container:
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        for frame in container.decode(stream):
            count += 1
            total += 1.0
    # av.open decodifica no iterador; medir o tempo total do bloco exigiria
    # instrumentar antes/depois. Refaz com cronometro para o numero de ms.
    t0 = time.perf_counter()
    count2 = 0
    with av.open(str(path), format="h264") as container:
        for _ in container.decode(video=0):
            count2 += 1
    elapsed = time.perf_counter() - t0
    if count2:
        return count2, elapsed * 1000.0 / count2
    return count, 0.0


def measure_capacity(
    spec: EncoderSpec,
    source: ScreenCapture,
    width: int,
    height: int,
    fps: int,
    bitrate: int,
    frames: int,
    warmup: int,
    temp_dir: Path,
) -> Result:
    ctx = open_encoder(spec, width, height, fps, bitrate)
    motion = Motion(width, height)
    timing = Timing()
    total_bytes = 0
    packets = 0
    first_packet_frame: int | None = None
    first_keyframe_nals: list[int] = []
    raw = bytearray()
    cpu0 = time.process_time()
    wall0 = time.perf_counter()
    errors: list[str] = []

    for i in range(frames):
        try:
            t0 = time.perf_counter()
            frame = source.grab()
            t_cap = time.perf_counter()
            # copia: quando o dxcam devolve None reutilizamos o ultimo frame, e
            # sem a copia o overlay de movimento se acumularia nele. O preparo
            # e' artificial (o servidor nao desenha nada); ele fica separado.
            frame = frame.copy()
            motion.apply(frame)
            t_prep = time.perf_counter()
            vf = to_nv12(frame, width, height)
            vf.pts = i
            t_scale = time.perf_counter()
            out = list(ctx.encode(vf))
            t_enc = time.perf_counter()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {exc}")
            break

        for pkt in out:
            packets += 1
            if first_packet_frame is None:
                first_packet_frame = i if pkt.pts is None else int(pkt.pts)
                first_keyframe_nals = scan_nals(bytes(pkt))
            total_bytes += pkt.size
            raw.extend(bytes(pkt))

        if i >= warmup:
            timing.capture_ms.append((t_cap - t0) * 1000.0)
            timing.prep_ms.append((t_prep - t_cap) * 1000.0)
            timing.scale_ms.append((t_scale - t_prep) * 1000.0)
            timing.encode_ms.append((t_enc - t_scale) * 1000.0)
            timing.total_ms.append((t_enc - t0) * 1000.0)

    flush0 = time.perf_counter()
    for pkt in drain(ctx):
        packets += 1
        total_bytes += pkt.size
        raw.extend(bytes(pkt))
        if first_packet_frame is None:
            first_packet_frame = 0
    flush_ms = (time.perf_counter() - flush0) * 1000.0
    wall = time.perf_counter() - wall0
    cpu = time.process_time() - cpu0

    summary = timing.summary()
    avg_pipeline = summary["pipeline"]["avg"] or 0.0
    capacity = 1000.0 / avg_pipeline if avg_pipeline else 0.0
    duration = wall if wall > 0 else 1e-9
    mbps = total_bytes * 8.0 / duration / 1e6
    kb_frame = total_bytes / max(1, packets) / 1024.0
    delay = None
    if first_packet_frame is not None:
        delay = max(0, first_packet_frame)

    h264_path = temp_dir / f"{spec.name}-{width}x{height}-{fps}-{bitrate}.h264"
    h264_path.write_bytes(bytes(raw))
    decoded, decode_ms = decode_file(h264_path, frames)

    notes = ""
    if errors:
        notes = " | ".join(errors)
    if flush_ms > 0:
        notes = (notes + " | " if notes else "") + f"flush {flush_ms:.1f} ms"

    return Result(
        codec_key=spec.name,
        codec=spec.name,
        width=width,
        height=height,
        fps=fps,
        bitrate=bitrate,
        mode="capacity",
        frames=frames,
        packets=packets,
        first_packet_frame=first_packet_frame,
        delay_frames=delay,
        kb_per_frame=round(kb_frame, 1),
        mbps=round(mbps, 2),
        timing=summary,
        capacity_fps=round(capacity, 1),
        pipeline_ms_avg=round(avg_pipeline, 2),
        paced_fps=None,
        late_frames_pct=None,
        cpu_pct=round(cpu / max(wall, 1e-9) * 100.0, 1),
        decoded_frames=decoded,
        decode_ms_avg=round(decode_ms, 2),
        first_keyframe_nals=first_keyframe_nals,
        notes=notes,
    )


def sleep_until(deadline: float) -> None:
    remaining = deadline - time.perf_counter()
    if remaining > 0.003:
        time.sleep(remaining - 0.002)
    while time.perf_counter() < deadline:
        pass


def measure_paced(
    spec: EncoderSpec,
    source: ScreenCapture,
    width: int,
    height: int,
    fps: int,
    bitrate: int,
    frames: int,
    warmup: int,
    temp_dir: Path,
) -> Result:
    """Roda no ritmo alvo e mede quantos frames realmente saem."""
    ctx = open_encoder(spec, width, height, fps, bitrate)
    motion = Motion(width, height)
    timing = Timing()
    total_bytes = 0
    packets = 0
    first_packet_frame: int | None = None
    first_keyframe_nals: list[int] = []
    raw = bytearray()
    work_ms: list[float] = []
    late = 0
    cpu0 = time.process_time()
    interval = 1.0 / fps

    start = time.perf_counter()
    done = 0
    for i in range(frames):
        deadline = start + i * interval
        sleep_until(deadline)
        t0 = time.perf_counter()
        frame = source.grab()
        t_cap = time.perf_counter()
        frame = frame.copy()
        motion.apply(frame)
        t_prep = time.perf_counter()
        vf = to_nv12(frame, width, height)
        vf.pts = i
        t_scale = time.perf_counter()
        out = list(ctx.encode(vf))
        t_enc = time.perf_counter()
        work = (t_enc - t0) * 1000.0
        work_ms.append(work)
        if work > interval * 1000.0:
            late += 1
        for pkt in out:
            packets += 1
            total_bytes += pkt.size
            raw.extend(bytes(pkt))
            if first_packet_frame is None:
                first_packet_frame = i if pkt.pts is None else int(pkt.pts)
                first_keyframe_nals = scan_nals(bytes(pkt))
        if i >= warmup:
            timing.capture_ms.append((t_cap - t0) * 1000.0)
            timing.prep_ms.append((t_prep - t_cap) * 1000.0)
            timing.scale_ms.append((t_scale - t_prep) * 1000.0)
            timing.encode_ms.append((t_enc - t_scale) * 1000.0)
            timing.total_ms.append(work)
            done += 1
    end = time.perf_counter()
    for pkt in drain(ctx):
        packets += 1
        total_bytes += pkt.size
        raw.extend(bytes(pkt))
        if first_packet_frame is None:
            first_packet_frame = 0
    cpu = time.process_time() - cpu0
    wall = end - start
    achieved = done / max(wall - warmup * interval, 1e-9)
    late_pct = 100.0 * late / max(1, len(work_ms))
    summary = timing.summary()

    h264_path = temp_dir / f"paced-{spec.name}-{width}x{height}-{fps}-{bitrate}.h264"
    h264_path.write_bytes(bytes(raw))
    decoded, decode_ms = decode_file(h264_path, frames)
    delay = None
    if first_packet_frame is not None:
        delay = max(0, first_packet_frame)

    return Result(
        codec_key=spec.name,
        codec=spec.name,
        width=width,
        height=height,
        fps=fps,
        bitrate=bitrate,
        mode="paced",
        frames=frames,
        packets=packets,
        first_packet_frame=first_packet_frame,
        delay_frames=delay,
        kb_per_frame=round(total_bytes / max(1, packets) / 1024.0, 1),
        mbps=round(total_bytes * 8.0 / max(wall, 1e-9) / 1e6, 2),
        timing=summary,
        capacity_fps=None,  # type: ignore[arg-type]
        pipeline_ms_avg=round(summary["pipeline"]["avg"], 2),
        paced_fps=round(achieved, 1),
        late_frames_pct=round(late_pct, 1),
        cpu_pct=round(cpu / max(wall, 1e-9) * 100.0, 1),
        decoded_frames=decoded,
        decode_ms_avg=round(decode_ms, 2),
        first_keyframe_nals=first_keyframe_nals,
        notes=f"intervalo alvo {interval * 1000:.2f} ms",
    )


# ------------------------------------------------------------------ JPEG

def measure_jpeg(
    source: ScreenCapture, width: int, height: int, quality: int, frames: int
) -> dict:
    motion = Motion(width, height)
    times: list[float] = []
    sizes: list[int] = []
    for _ in range(frames):
        frame = source.grab().copy()
        motion.apply(frame)
        if frame.shape[1] != width or frame.shape[0] != height:
            frame = cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA)
        t0 = time.perf_counter()
        ok, buf = cv2.imencode(
            ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality]
        )
        times.append((time.perf_counter() - t0) * 1000.0)
        if not ok:
            raise RuntimeError("falha no JPEG")
        sizes.append(len(buf))
    ordered = sorted(times)
    avg = statistics.fmean(times)
    return {
        "width": width,
        "height": height,
        "quality": quality,
        "encode_ms_avg": round(avg, 2),
        "encode_ms_p95": round(ordered[int(len(ordered) * 0.95)], 2),
        "kb_per_frame": round(statistics.fmean(sizes) / 1024.0, 1),
        "mbps_30": round(statistics.fmean(sizes) * 8 * 30 / 1e6, 2),
        "mbps_60": round(statistics.fmean(sizes) * 8 * 60 / 1e6, 2),
        "capacity_fps": round(1000.0 / avg, 1) if avg else 0.0,
    }


# ------------------------------------------------------------------ main

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--frames", type=int, default=180)
    parser.add_argument("--pace-frames", type=int, default=240)
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--fps", type=int, default=60)
    parser.add_argument("--json", type=Path, default=Path("spike/results.json"))
    parser.add_argument(
        "--codecs",
        default="x264,qsv",
        help="lista separada por virgula: qsv,nvenc,amf,mf,x264",
    )
    parser.add_argument(
        "--sizes",
        default="1280x720,1920x1080",
        help="pares larguraxaltura separados por virgula",
    )
    parser.add_argument(
        "--modes",
        default="capacity,paced",
        help="capacity,paced,jpeg",
    )
    args = parser.parse_args()

    try:
        ctypes.windll.winmm.timeBeginPeriod(1)
    except Exception:  # noqa: BLE001
        pass

    sizes = []
    for item in args.sizes.split(","):
        w, h = item.lower().split("x")
        sizes.append((int(w), int(h)))
    bitrate_por_altura = {720: 6_000_000, 900: 8_000_000, 1080: 12_000_000}

    source = ScreenCapture()
    src_w, src_h = source.source_size
    print(f"captura: {source.backend} {src_w}x{src_h}")
    print(f"PyAV {av.__version__} | Python {platform.python_version()} | {platform.platform()}")
    print(f"processador: {platform.processor() or platform.machine()} | {os.cpu_count()} CPUs logicas")
    print()
    gc.disable()  # tira pausas do GC do meio das medicoes

    temp_dir = Path(tempfile.mkdtemp(prefix="poltergeist-h264-"))
    results: list[Result] = []
    jpeg_results: list[dict] = []

    codecs = [c.strip() for c in args.codecs.split(",") if c.strip()]
    modes = {m.strip() for m in args.modes.split(",")}

    for width, height in sizes:
        bitrate = bitrate_por_altura.get(height, 10_000_000)
        print(f"== {width}x{height} @ {args.fps} fps, {bitrate / 1e6:.0f} Mbps ==")
        for key in codecs:
            spec = SPECS[key]
            if spec.name not in av.codecs_available:
                print(f"  {key}: codec ausente")
                continue
            if "capacity" in modes:
                r = measure_capacity(
                    spec, source, width, height, args.fps, bitrate,
                    args.frames, args.warmup, temp_dir,
                )
                results.append(r)
                print(
                    f"  {key:5} capacity: {r.capacity_fps:5.1f} fps | "
                    f"pipeline {r.pipeline_ms_avg:5.1f} ms "
                    f"(p95 {r.timing['pipeline']['p95']:5.1f}) | "
                    f"total {r.timing['total']['avg']:5.1f} ms | "
                    f"{r.mbps:5.1f} Mbps | atraso {r.delay_frames} | "
                    f"CPU {r.cpu_pct:5.1f}% | decode {r.decode_ms_avg} ms"
                    + (f" | {r.notes}" if r.notes else "")
                )
            if "paced" in modes:
                r = measure_paced(
                    spec, source, width, height, args.fps, bitrate,
                    args.pace_frames, args.warmup, temp_dir,
                )
                results.append(r)
                print(
                    f"  {key:5} paced:    {r.paced_fps:5.1f} fps | "
                    f"pipeline {r.pipeline_ms_avg:5.1f} ms "
                    f"(p95 {r.timing['pipeline']['p95']:5.1f}) | "
                    f"work {r.timing['total']['avg']:5.1f} ms "
                    f"(p95 {r.timing['total']['p95']:5.1f}) | "
                    f"atrasados {r.late_frames_pct:5.1f}% | "
                    f"{r.mbps:5.1f} Mbps | atraso {r.delay_frames} | "
                    f"CPU {r.cpu_pct:5.1f}%"
                )
        if "jpeg" in modes:
            for quality in (55, 70, 80):
                j = measure_jpeg(source, width, height, quality, 40)
                jpeg_results.append(j)
                print(
                    f"  jpeg q{quality}: {j['encode_ms_avg']:5.1f} ms "
                    f"(p95 {j['encode_ms_p95']:5.1f}) | "
                    f"{j['kb_per_frame']:5.0f} KB/frame | "
                    f"{j['mbps_60']:5.1f} Mbps a 60 fps | "
                    f"capacidade {j['capacity_fps']:5.1f} fps"
                )
        print()

    payload = {
        "machine": {
            "platform": platform.platform(),
            "processor": platform.processor() or platform.machine(),
            "python": platform.python_version(),
            "pyav": av.__version__,
            "capture": source.backend,
            "source_size": [src_w, src_h],
            "opencv": cv2.__version__,
        },
        "encoders": {k: asdict(v) for k, v in SPECS.items()},
        "results": [asdict(r) for r in results],
        "jpeg": jpeg_results,
        "temp_dir": str(temp_dir),
    }
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"JSON: {args.json}")
    print(f"bitstreams: {temp_dir}")

    # O dxcam/comtypes pode estourar access violation ao liberar o duplicador
    # no shutdown (o servidor contorna isso com um hook proprio). No spike,
    # encerramos o processo antes dos destrutores rodarem.
    try:
        ctypes.windll.winmm.timeEndPeriod(1)
    except Exception:  # noqa: BLE001
        pass
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
