#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes do audio do PC (conversao WASAPI e Opus), sem dispositivo real.

A captura loopback precisa de uma placa de som; aqui testamos as funcoes puras
(formato/conversao) e o encoder Opus usado na sessao.

Uso:  .venv\\Scripts\\python.exe test_audio.py
"""

from __future__ import annotations

import ctypes

import numpy as np

import audio

falhas = 0


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


def teste_formato() -> None:
    print("1) formato do WASAPI")
    base = audio.WAVEFORMATEX(
        wFormatTag=3,
        nChannels=2,
        nSamplesPerSec=48000,
        nAvgBytesPerSec=384000,
        nBlockAlign=8,
        wBitsPerSample=32,
        cbSize=0,
    )
    fmt = audio.parse_wave_format(ctypes.addressof(base))
    check("float 48k estereo", fmt.is_float and fmt.rate == 48000 and fmt.channels == 2)
    check("4 bytes por amostra", fmt.bytes_per_sample == 4)
    check("block align", fmt.block_align == 8)

    ext = audio.WAVEFORMATEXTENSIBLE()
    ext.Format = audio.WAVEFORMATEX(
        wFormatTag=0xFFFE,
        nChannels=2,
        nSamplesPerSec=44100,
        nAvgBytesPerSec=352800,
        nBlockAlign=4,
        wBitsPerSample=16,
        cbSize=22,
    )
    ext.SubFormat = audio.GUID.parse("{00000001-0000-0010-8000-00AA00389B71}")
    fmt = audio.parse_wave_format(ctypes.addressof(ext))
    check("extensivel PCM 44100", not fmt.is_float and fmt.rate == 44100)
    ext.SubFormat = audio.GUID.parse(audio.KSDATAFORMAT_SUBTYPE_IEEE_FLOAT)
    fmt = audio.parse_wave_format(ctypes.addressof(ext))
    check("extensivel float", fmt.is_float)

    # Regressao: o Windows entrega WAVEFORMATEXTENSIBLE "packed" (40 bytes,
    # SubFormat no offset 24). Sem _pack_ no ctypes, o SubFormat era lido 4
    # bytes depois e float de 32 bits virava inteiro -- audio estourado.
    check("extensivel tem 40 bytes", ctypes.sizeof(audio.WAVEFORMATEXTENSIBLE) == 40)
    check(
        "SubFormat no offset 24",
        audio.WAVEFORMATEXTENSIBLE.SubFormat.offset == 24,
    )
    cru = bytes.fromhex(
        "feff020080bb000000dc0500080020001600200003000000"
        "0300000000001000800000aa00389b71"
    )
    check("imagem crua tem 40 bytes", len(cru) == 40)
    buf = ctypes.create_string_buffer(cru, len(cru))
    fmt = audio.parse_wave_format(ctypes.addressof(buf))
    check(
        "float 48k estereo da placa real",
        fmt.is_float and fmt.rate == 48000 and fmt.channels == 2
        and fmt.block_align == 8 and fmt.bytes_per_sample == 4,
    )


def teste_conversao() -> None:
    print("2) conversao para PCM s16")
    fmt = audio.AudioFormat(48000, 2, 8, 4, True)
    floats = np.array([0.0, 0.5, -0.5, 1.5], dtype="<f4")
    pcm = audio.convert_pcm(floats.tobytes(), fmt)
    check(
        "float com clipping",
        pcm.dtype == np.int16 and pcm.tolist() == [0, 16383, -16383, 32767],
    )

    fmt16 = audio.AudioFormat(48000, 2, 4, 2, False)
    inteiros = np.array([1, -1, 32000, -32000], dtype="<i2")
    pcm = audio.convert_pcm(inteiros.tobytes(), fmt16)
    check("s16 passa igual", pcm.tolist() == [1, -1, 32000, -32000])

    fmt6 = audio.AudioFormat(48000, 6, 24, 4, True)
    seis = np.array([0.1] * 6 + [0.2] * 6, dtype="<f4")
    pcm = audio.convert_pcm(seis.tobytes(), fmt6)
    esperado = [int(0.1 * 32767), int(0.1 * 32767), int(0.2 * 32767), int(0.2 * 32767)]
    check("6 canais viram os 2 primeiros", pcm.tolist() == esperado)

    check("vazio", audio.convert_pcm(b"", fmt).size == 0)


def teste_opus() -> None:
    print("3) encoder Opus de 20 ms")
    import av

    encoder = av.CodecContext.create("libopus", "w")
    encoder.sample_rate = audio.OUT_RATE
    encoder.format = "s16"
    encoder.layout = "stereo"
    encoder.bit_rate = 64000
    encoder.options = {"application": "audio"}
    encoder.open()
    pacotes = 0
    for i in range(10):
        frame = av.AudioFrame.from_ndarray(
            np.zeros((1, audio.OUT_FRAME_SAMPLES * 2), dtype="<i2"),
            format="s16",
            layout="stereo",
        )
        frame.sample_rate = audio.OUT_RATE
        frame.pts = i * audio.OUT_FRAME_SAMPLES
        pacotes += len(list(encoder.encode(frame)))
    check("10 quadros = 10 pacotes", pacotes == 10)


def main() -> int:
    if not audio.available():
        print("audio do Windows indisponivel: teste pulado")
        return 0
    teste_formato()
    teste_conversao()
    teste_opus()
    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes de audio passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
