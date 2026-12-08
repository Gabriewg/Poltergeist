# SPDX-License-Identifier: AGPL-3.0-or-later
"""Spike: sustentacao de 60 fps no encoder H.264, sem captura/overlay.

Pre-gera quadros em 720p/1080p e mede, a 60 fps:
  * fps realmente entregue;
  * percentual de frames acima do intervalo;
  * conversao BGR->NV12 + encode (p95);
  * banda e CPU.

Conteudos:
  typical - pequeno overlay em movimento (desktop comum);
  stress  - scroll da tela + bloco de ruido (video/jogo).

Nao altera server/ nem android/.
"""

from __future__ import annotations

import argparse
import ctypes
import gc
import os
import statistics
import sys
import time
from fractions import Fraction
from pathlib import Path
import tempfile

import av
import cv2
import numpy as np


def sleep_until(deadline: float) -> None:
    # O servidor real usa asyncio.sleep; busy-wait aqui roubava CPU das
    # threads do encoder e inflava o p95. Com timeBeginPeriod(1) o overshoot
    # fica em ~1-2 ms, sem queimar um nucleo.
    remaining = deadline - time.perf_counter()
    if remaining > 0:
        time.sleep(remaining)


def to_frame(img: np.ndarray, mode: str) -> av.VideoFrame:
    """Converte BGR para o formato do encoder sem passar pelo swscale.

    mode:
      bgr  - caminho antigo (reformat do PyAV), incluido para comparacao;
      i420 - cv2.cvtColor + VideoFrame yuv420p (libx264);
      nv12 - cv2.cvtColor + interleave U/V + VideoFrame nv12 (QSV).
    """
    if mode == "bgr":
        return av.VideoFrame.from_ndarray(img, format="bgr24").reformat(format="nv12")

    h, w = img.shape[:2]
    yuv = cv2.cvtColor(img, cv2.COLOR_BGR2YUV_I420)
    if mode == "i420":
        return av.VideoFrame.from_ndarray(yuv, format="yuv420p")

    y = yuv[:h, :]
    u = yuv[h:h + h // 4, :].reshape(h // 2, w // 2)
    v = yuv[h + h // 4:, :].reshape(h // 2, w // 2)
    uv = np.empty((h // 2, w), np.uint8)
    uv[:, 0::2] = u
    uv[:, 1::2] = v
    nv12 = np.empty((h * 3 // 2, w), np.uint8)
    nv12[:h, :] = y
    nv12[h:, :] = uv
    return av.VideoFrame.from_ndarray(nv12, format="nv12")


def open_encoder(name: str, width: int, height: int, bitrate: int,
                 qsv_async: int = 2):
    c = av.CodecContext.create(name, "w")
    c.width = width
    c.height = height
    c.pix_fmt = "nv12"
    c.time_base = Fraction(1, 60)
    c.framerate = Fraction(60, 1)
    c.bit_rate = bitrate
    c.gop_size = 60
    c.max_b_frames = 0
    if name == "libx264":
        c.pix_fmt = "yuv420p"
        c.options = {
            "preset": "ultrafast",
            "tune": "zerolatency",
            "x264-params": (
                "repeat-headers=1:keyint=60:min-keyint=60:"
                "scenecut=0:sliced-threads=1"
            ),
        }
    elif name == "h264_qsv":
        c.options = {"preset": "veryfast", "async_depth": str(qsv_async)}
    return c


def make_desktop(width: int, height: int) -> np.ndarray:
    """Desktop sintetico com texto/UI, para nao medir uma tela preta."""
    img = np.full((height, width, 3), (38, 42, 50), np.uint8)
    cv2.rectangle(img, (0, 0), (width, 42), (26, 30, 36), -1)
    cv2.putText(img, "Poltergeist - desktop de teste", (18, 28),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (210, 215, 225), 1, cv2.LINE_AA)

    # janela de texto (o caso mais comum de desktop remoto)
    x0, y0 = int(width * 0.03), int(height * 0.09)
    x1, y1 = int(width * 0.63), int(height * 0.92)
    cv2.rectangle(img, (x0, y0), (x1, y1), (245, 245, 245), -1)
    cv2.rectangle(img, (x0, y0), (x1, y0 + 30), (48, 84, 150), -1)
    cv2.putText(img, "README.md", (x0 + 10, y0 + 21),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
    line_y = y0 + 52
    line_h = max(12, height // 60)
    for i in range(max(1, (y1 - line_y) // line_h)):
        w = int((x1 - x0 - 30) * (0.45 + 0.55 * ((i * 37) % 100) / 100.0))
        shade = 25 + (i * 13) % 45
        cv2.putText(
            img, f"{i:03d}  poltergeist remote desktop stream h264 media codec",
            (x0 + 12, line_y + i * line_h),
            cv2.FONT_HERSHEY_SIMPLEX, 0.33, (shade, shade, shade), 1, cv2.LINE_AA,
        )
        if i % 5 == 0:
            cv2.line(img, (x0 + 12, line_y + i * line_h + 3),
                     (x0 + 12 + w, line_y + i * line_h + 3),
                     (40, 90, 160), 1)

    # janela com imagem detalhada
    bx0, by0 = int(width * 0.66), int(height * 0.09)
    bx1, by1 = int(width * 0.97), int(height * 0.52)
    cv2.rectangle(img, (bx0, by0), (bx1, by1), (18, 20, 24), -1)
    banner_path = Path(__file__).resolve().parents[1] / "banner.jpg"
    banner = cv2.imread(str(banner_path))
    if banner is not None:
        banner = cv2.resize(banner, (bx1 - bx0 - 8, by1 - by0 - 8))
        img[by0 + 4:by1 - 4, bx0 + 4:bx1 - 4] = banner

    # terminal
    tx0, ty0 = int(width * 0.66), int(height * 0.56)
    tx1, ty1 = int(width * 0.97), int(height * 0.92)
    cv2.rectangle(img, (tx0, ty0), (tx1, ty1), (12, 14, 16), -1)
    for i in range(10):
        cv2.putText(img, f"$ ffmpeg -f rawvideo ... -c:v h264_qsv {i}",
                    (tx0 + 10, ty0 + 24 + i * 18),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.36, (90, 230, 120), 1, cv2.LINE_AA)

    cv2.rectangle(img, (0, height - 34), (width, height), (24, 27, 32), -1)
    for i in range(6):
        cv2.rectangle(img, (20 + i * 46, height - 27),
                      (46 + i * 46, height - 7), (60 + i * 20, 70, 90), -1)
    return img


def build_frames(base: np.ndarray, width: int, height: int, mode: str, count: int):
    if (width, height) != (base.shape[1], base.shape[0]):
        base = cv2.resize(
            base,
            (width, height),
            interpolation=cv2.INTER_AREA if width < base.shape[1] else cv2.INTER_LINEAR,
        )
    tile = np.zeros((max(60, height // 10), max(110, width // 10), 3), np.uint8)
    tile[:] = (28, 28, 32)
    cv2.putText(
        tile, "POLTERGEIST", (6, tile.shape[0] // 2),
        cv2.FONT_HERSHEY_SIMPLEX, 0.65, (230, 230, 230), 1, cv2.LINE_AA,
    )
    band = np.zeros((16, width, 3), np.uint8)
    for k in range(0, width, 24):
        band[:, k:k + 12] = (18, 18, 18) if (k // 24) % 2 else (235, 235, 235)

    rng = np.random.default_rng(7)
    noise = rng.integers(0, 255, (max(90, height // 6), max(160, width // 6), 3), dtype=np.uint8)

    frames = []
    for i in range(count):
        if mode == "stress":
            img = np.roll(base, shift=(i * 8) % max(1, height), axis=0)
            x = (i * 13) % max(1, width - noise.shape[1])
            y = (i * 7) % max(1, height - noise.shape[0])
            img[y:y + noise.shape[0], x:x + noise.shape[1]] = noise
        else:
            img = base.copy()
            x = (i * 9) % max(1, width - tile.shape[1])
            y = (i * 5) % max(1, height - tile.shape[0])
            img[y:y + tile.shape[0], x:x + tile.shape[1]] = tile
        by = (i * 6) % max(1, height - band.shape[0])
        img[by:by + band.shape[0], :] = band
        frames.append(img)
    return frames


def run(name: str, frames_in: list[np.ndarray], width: int, height: int,
        bitrate: int, fps: int, total: int, warmup: int, out_dir: Path,
        conv: str = "auto", qsv_async: int = 2) -> dict:
    ctx = open_encoder(name, width, height, bitrate, qsv_async=qsv_async)
    if conv == "auto":
        conv = "i420" if name == "libx264" else "nv12"
    interval = 1.0 / fps
    works: list[float] = []
    conv_ms: list[float] = []
    enc_ms: list[float] = []
    sizes: list[int] = []
    late = 0
    raw = bytearray()
    first_pts = None
    cpu0 = time.process_time()
    start = time.perf_counter()
    done = 0
    for i in range(total):
        deadline = start + i * interval
        sleep_until(deadline)
        img = frames_in[i % len(frames_in)]
        t0 = time.perf_counter()
        vf = to_frame(img, conv)
        vf.pts = i
        t1 = time.perf_counter()
        out = list(ctx.encode(vf))
        t2 = time.perf_counter()
        work = (t2 - t0) * 1000.0
        if work > interval * 1000.0:
            late += 1
        for p in out:
            sizes.append(p.size)
            raw.extend(bytes(p))
            if first_pts is None:
                first_pts = p.pts
        if i >= warmup:
            works.append(work)
            conv_ms.append((t1 - t0) * 1000.0)
            enc_ms.append((t2 - t1) * 1000.0)
            done += 1
    end = time.perf_counter()
    for p in ctx.encode(None):
        sizes.append(p.size)
        raw.extend(bytes(p))
    cpu = time.process_time() - cpu0
    elapsed = end - (start + warmup * interval)
    achieved = done / max(elapsed, 1e-9)
    ordered = sorted(works)
    path = out_dir / f"paced-{name}-{width}x{height}-{fps}-{bitrate}.h264"
    path.write_bytes(bytes(raw))

    return {
        "codec": name,
        "width": width,
        "height": height,
        "fps_target": fps,
        "bitrate_target": bitrate,
        "achieved_fps": round(achieved, 1),
        "late_pct": round(100.0 * late / max(1, len(works)), 1),
        "work_avg_ms": round(statistics.fmean(works), 2),
        "work_p95_ms": round(ordered[int(len(ordered) * 0.95)], 2),
        "work_max_ms": round(ordered[-1], 2),
        "conv": conv,
        "conv_avg_ms": round(statistics.fmean(conv_ms), 2),
        "enc_avg_ms": round(statistics.fmean(enc_ms), 2),
        "mbps": round(sum(sizes) * 8 / max(end - start, 1e-9) / 1e6, 2),
        "kb_per_frame": round(sum(sizes) / max(1, len(sizes)) / 1024.0, 1),
        "cpu_pct": round(cpu / max(end - start, 1e-9) * 100.0, 1),
        "first_pts": first_pts,
        "path": str(path),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--frames", type=int, default=300)
    parser.add_argument("--warmup", type=int, default=30)
    parser.add_argument("--pre", type=int, default=30)
    parser.add_argument("--json", type=Path, default=Path("spike/paced.json"))
    parser.add_argument("--sizes", default="1280x720,1920x1080")
    parser.add_argument("--fps", default="60,30")
    parser.add_argument("--modes", default="typical,stress")
    parser.add_argument("--codecs", default="libx264,h264_qsv")
    parser.add_argument("--conv", default="auto", choices=("auto", "bgr", "i420", "nv12"))
    parser.add_argument("--qsv-async", type=int, default=2)
    args = parser.parse_args()

    try:
        ctypes.windll.winmm.timeBeginPeriod(1)
        # Prioridade alta para o teste nao ser preemptado por tarefas de fundo.
        # O servidor real nao fara isso; e' so para medir o teto do hardware.
        ctypes.windll.kernel32.SetPriorityClass(
            ctypes.windll.kernel32.GetCurrentProcess(), 0x00000080
        )
    except Exception:  # noqa: BLE001
        pass
    gc.disable()

    base = None
    origem = "sintetico"
    try:
        import dxcam

        cam = dxcam.create(output_idx=0, output_color="BGR")
        _ = cam.grab()
        for _ in range(20):
            f = cam.grab()
            if f is not None:
                base = f
        if base is not None and int(base.max()) > 2:
            origem = "tela real"
        else:
            base = None
    except Exception:  # noqa: BLE001
        base = None
    if base is None:
        # Nesta sessao o dxcam entrega preto; um desktop sintetico com texto e
        # imagem mede melhor o caso real de uso.
        base = make_desktop(1920, 1080)
    print(
        f"base {base.shape[1]}x{base.shape[0]} ({origem}) | PyAV {av.__version__}",
        flush=True,
    )

    sizes = [tuple(map(int, s.split("x"))) for s in args.sizes.split(",")]
    fps_list = [int(x) for x in args.fps.split(",")]
    modes = [m.strip() for m in args.modes.split(",")]
    codecs = [c.strip() for c in args.codecs.split(",")]
    out_dir = Path(tempfile.mkdtemp(prefix="poltergeist-paced-"))
    bitrate_for = {720: 6_000_000, 768: 8_000_000, 1080: 12_000_000}
    results = []

    for width, height in sizes:
        for mode in modes:
            print(f"== {width}x{height} | {mode} ==", flush=True)
            generated = build_frames(base, width, height, mode, args.pre)
            for codec in codecs:
                if codec not in av.codecs_available:
                    print(f"  {codec}: ausente")
                    continue
                for fps in fps_list:
                    r = run(
                        codec, generated, width, height,
                        bitrate_for.get(height, 10_000_000), fps,
                        args.frames, args.warmup, out_dir,
                        conv=args.conv, qsv_async=args.qsv_async,
                    )
                    results.append(r)
                    print(
                        f"  {codec:9} {fps:2} fps: {r['achieved_fps']:5.1f} fps | "
                        f"work {r['work_avg_ms']:5.1f} ms p95 {r['work_p95_ms']:5.1f} "
                        f"max {r['work_max_ms']:5.1f} | atrasados {r['late_pct']:5.1f}% | "
                        f"{r['mbps']:5.1f} Mbps {r['kb_per_frame']:4.0f} KB/frame | "
                        f"conv {r['conv_avg_ms']:4.1f} enc {r['enc_avg_ms']:4.1f} | "
                        f"CPU {r['cpu_pct']:5.0f}%",
                        flush=True,
                    )
            print(flush=True)
            del generated

    import json
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps({"results": results}, indent=2), encoding="utf-8")
    print(f"JSON: {args.json}\nbitstreams: {out_dir}")
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
