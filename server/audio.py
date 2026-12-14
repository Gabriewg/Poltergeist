# SPDX-License-Identifier: AGPL-3.0-or-later
"""Audio do PC para o celular: loopback WASAPI + Opus.

O servidor roda na sessao do usuario, entao `IAudioClient` em modo loopback
captura o que esta' tocando no dispositivo de saida padrao sem instalar driver
de audio nem pedir administrador. O audio e' convertido para PCM 16-bit e
codificado em Opus de 48 kHz/estéreo (20 ms por pacote) com o proprio PyAV, que
ja' e' dependencia do H.264. Nada e' gravado em disco: os pacotes vao direto
para a conexao TLS.

A API publica e':

    available() -> bool
    LoopbackAudio(on_packet, on_error=...).start() / .close()

O COM so' e' inicializado na thread de captura; importar este modulo nao toca
no Windows. Sem dispositivo de saida (ou se ele sumir no meio), `start()`
levanta `AudioError` e a sessao continua apenas com video.
"""

from __future__ import annotations

import ctypes
import sys
import threading
import uuid
from ctypes import wintypes
from dataclasses import dataclass

import numpy as np

HRESULT = ctypes.c_long

COINIT_MULTITHREADED = 0x0
CLSCTX_ALL = 0x17
AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_STREAMFLAGS_EVENTCALLBACK = 0x00040000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2
ERENDER = 0
ECONSOLE = 0

CLSID_MMDEVICE_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
IID_IMMDEVICE_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
IID_IAUDIOCLIENT = "{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}"
IID_IAUDIOCAPTURECLIENT = "{C8ADBD64-E71E-48A0-A4DE-185C395CD317}"
KSDATAFORMAT_SUBTYPE_IEEE_FLOAT = "{00000003-0000-0010-8000-00AA00389B71}"

OUT_RATE = 48_000
OUT_CHANNELS = 2
OUT_FRAME_MS = 20
OUT_FRAME_SAMPLES = OUT_RATE * OUT_FRAME_MS // 1000
OUT_FRAME_BYTES = OUT_FRAME_SAMPLES * OUT_CHANNELS * 2

# Tempo total do buffer do motor de audio (100 ns por unidade).
BUFFER_DURATION = 200_000

_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 258


class AudioError(RuntimeError):
    """Captura/codificacao de audio indisponivel."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def parse(cls, value: str) -> "GUID":
        u = uuid.UUID(value)
        g = cls()
        g.Data1 = u.time_low
        g.Data2 = u.time_mid
        g.Data3 = u.time_hi_version
        for i, b in enumerate(u.bytes[8:]):
            g.Data4[i] = b
        return g


class WAVEFORMATEX(ctypes.Structure):
    # mmreg.h define as estruturas de audio como "packed": sem isso o ctypes
    # insere padding depois de cbSize e o SubFormat de WAVEFORMATEXTENSIBLE e'
    # lido no offset errado (float de 32 bits virava inteiro de 32 bits).
    _pack_ = 1
    _fields_ = [
        ("wFormatTag", ctypes.c_ushort),
        ("nChannels", ctypes.c_ushort),
        ("nSamplesPerSec", ctypes.c_uint32),
        ("nAvgBytesPerSec", ctypes.c_uint32),
        ("nBlockAlign", ctypes.c_ushort),
        ("wBitsPerSample", ctypes.c_ushort),
        ("cbSize", ctypes.c_ushort),
    ]


class WAVEFORMATEXTENSIBLE(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("Format", WAVEFORMATEX),
        ("wValidBitsPerSample", ctypes.c_ushort),
        ("dwChannelMask", ctypes.c_uint32),
        ("SubFormat", GUID),
    ]


ole32 = ctypes.WinDLL("ole32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, wintypes.DWORD)
ole32.CoInitializeEx.restype = HRESULT
ole32.CoUninitialize.argtypes = ()
ole32.CoUninitialize.restype = None
ole32.CoCreateInstance.argtypes = (
    ctypes.POINTER(GUID),
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(GUID),
    ctypes.POINTER(ctypes.c_void_p),
)
ole32.CoCreateInstance.restype = HRESULT
ole32.CoTaskMemFree.argtypes = (ctypes.c_void_p,)
ole32.CoTaskMemFree.restype = None

kernel32.CreateEventW.argtypes = (
    ctypes.c_void_p,
    wintypes.BOOL,
    wintypes.BOOL,
    wintypes.LPCWSTR,
)
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
kernel32.WaitForSingleObject.restype = wintypes.DWORD


def _method(ptr: int, index: int, restype, *argtypes):
    """Chama um metodo de vtable COM (indice ja' contando IUnknown)."""
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
    address = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[index]
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(address)


def _release(ptr: int | None) -> None:
    if ptr:
        try:
            _method(ptr, 2, HRESULT)(ptr)
        except Exception:  # noqa: BLE001 - liberar nunca deve derrubar a thread
            pass


def available() -> bool:
    """O servidor consegue capturar audio neste sistema?"""
    return sys.platform == "win32"


@dataclass
class AudioFormat:
    rate: int
    channels: int
    block_align: int
    bytes_per_sample: int
    is_float: bool


def _guid_equal(a: GUID, b: GUID) -> bool:
    return bytes(a) == bytes(b)


def parse_wave_format(ptr: int) -> AudioFormat:
    """Le um WAVEFORMATEX/WAVEFORMATEXTENSIBLE do WASAPI."""
    base = ctypes.cast(ptr, ctypes.POINTER(WAVEFORMATEX)).contents
    channels = int(base.nChannels)
    rate = int(base.nSamplesPerSec)
    block_align = int(base.nBlockAlign)
    if channels <= 0 or rate <= 0 or block_align <= 0:
        raise AudioError("audio_format", "formato de audio invalido")
    is_float = int(base.wFormatTag) == 3
    if int(base.wFormatTag) == 0xFFFE and int(base.cbSize) >= 22:
        ext = ctypes.cast(ptr, ctypes.POINTER(WAVEFORMATEXTENSIBLE)).contents
        is_float = _guid_equal(ext.SubFormat, GUID.parse(KSDATAFORMAT_SUBTYPE_IEEE_FLOAT))
    return AudioFormat(
        rate=rate,
        channels=channels,
        block_align=block_align,
        bytes_per_sample=block_align // channels,
        is_float=is_float,
    )


def convert_pcm(data: bytes, fmt: AudioFormat) -> np.ndarray:
    """Converte o buffer cru do WASAPI em PCM s16le entrelacado.

    Dispositivos com mais de dois canais sao reduzidos aos dois primeiros; o
    caso comum (estéreo 48 kHz float) nao perde nada.
    """
    if not data:
        return np.empty(0, dtype="<i2")
    if fmt.is_float and fmt.bytes_per_sample == 4:
        floats = np.frombuffer(data, dtype="<f4").astype(np.float32)
        floats = np.clip(floats, -1.0, 1.0)
        pcm = (floats * 32767.0).astype("<i2")
    elif not fmt.is_float and fmt.bytes_per_sample == 2:
        pcm = np.frombuffer(data, dtype="<i2")
    elif not fmt.is_float and fmt.bytes_per_sample == 4:
        inteiros = np.frombuffer(data, dtype="<i4").astype(np.float64)
        pcm = (np.clip(inteiros / 2147483648.0, -1.0, 1.0) * 32767.0).astype("<i2")
    else:
        bits = fmt.bytes_per_sample * 8
        raise AudioError("audio_format", f"formato WASAPI de {bits} bits nao suportado")
    if fmt.channels > OUT_CHANNELS:
        pcm = pcm.reshape(-1, fmt.channels)[:, :OUT_CHANNELS].reshape(-1)
    return np.ascontiguousarray(pcm)


class _Device:
    """Dispositivo loopback aberto; `read()` devolve PCM cru por pacote."""

    def __init__(
        self,
        enumerator: int,
        device: int,
        client: int,
        capture: int,
        event: int,
        fmt: AudioFormat,
    ) -> None:
        self._enumerator = enumerator
        self._device = device
        self._client = client
        self._capture = capture
        self._event = event
        self.fmt = fmt

    def read(self) -> bytes | None:
        rc = kernel32.WaitForSingleObject(self._event, 250)
        if rc == _WAIT_TIMEOUT:
            return None
        if rc != _WAIT_OBJECT_0:
            raise AudioError("audio_wait", f"WaitForSingleObject falhou ({rc})")
        pedacos: list[bytes] = []
        while True:
            tamanho = ctypes.c_uint32()
            hr = _method(self._capture, 5, HRESULT, ctypes.POINTER(ctypes.c_uint32))(
                self._capture, ctypes.byref(tamanho)
            )
            if hr < 0:
                raise AudioError("audio_buffer", f"GetNextPacketSize falhou ({hr & 0xFFFFFFFF:#x})")
            if tamanho.value == 0:
                break
            ptr = ctypes.c_void_p()
            lidos = ctypes.c_uint32()
            flags = ctypes.c_uint32()
            pos = ctypes.c_uint64()
            qpc = ctypes.c_uint64()
            hr = _method(
                self._capture,
                3,
                HRESULT,
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_uint32),
                ctypes.POINTER(ctypes.c_uint32),
                ctypes.POINTER(ctypes.c_uint64),
                ctypes.POINTER(ctypes.c_uint64),
            )(
                self._capture,
                ctypes.byref(ptr),
                ctypes.byref(lidos),
                ctypes.byref(flags),
                ctypes.byref(pos),
                ctypes.byref(qpc),
            )
            if hr < 0:
                raise AudioError("audio_buffer", f"GetBuffer falhou ({hr & 0xFFFFFFFF:#x})")
            try:
                tamanho_bytes = int(lidos.value) * self.fmt.block_align
                if flags.value & AUDCLNT_BUFFERFLAGS_SILENT:
                    pedacos.append(b"\x00" * tamanho_bytes)
                elif ptr.value and tamanho_bytes:
                    pedacos.append(ctypes.string_at(ptr.value, tamanho_bytes))
            finally:
                _method(self._capture, 4, HRESULT, ctypes.c_uint32)(
                    self._capture, lidos.value
                )
        return b"".join(pedacos) if pedacos else None

    def close(self) -> None:
        try:
            _method(self._client, 11, HRESULT)(self._client)  # Stop
        except Exception:  # noqa: BLE001
            pass
        _release(self._capture)
        _release(self._client)
        _release(self._device)
        _release(self._enumerator)
        if self._event:
            kernel32.CloseHandle(self._event)


def _open_device() -> _Device:
    enumerator = ctypes.c_void_p()
    device = ctypes.c_void_p()
    client = ctypes.c_void_p()
    capture = ctypes.c_void_p()
    fmt_ptr = ctypes.c_void_p()
    event = None
    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(GUID.parse(CLSID_MMDEVICE_ENUMERATOR)),
            None,
            CLSCTX_ALL,
            ctypes.byref(GUID.parse(IID_IMMDEVICE_ENUMERATOR)),
            ctypes.byref(enumerator),
        )
        if hr < 0 or not enumerator.value:
            raise AudioError("audio_device", "IMMDeviceEnumerator indisponivel")
        hr = _method(
            int(enumerator.value),
            4,
            HRESULT,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
        )(int(enumerator.value), ERENDER, ECONSOLE, ctypes.byref(device))
        if hr < 0 or not device.value:
            raise AudioError("audio_device", "nenhum dispositivo de saida padrao")
        hr = _method(
            int(device.value),
            3,
            HRESULT,
            ctypes.POINTER(GUID),
            wintypes.DWORD,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )(
            int(device.value),
            ctypes.byref(GUID.parse(IID_IAUDIOCLIENT)),
            CLSCTX_ALL,
            None,
            ctypes.byref(client),
        )
        if hr < 0 or not client.value:
            raise AudioError("audio_device", f"Activate(IAudioClient) falhou ({hr & 0xFFFFFFFF:#x})")
        hr = _method(
            int(client.value), 8, HRESULT, ctypes.POINTER(ctypes.c_void_p)
        )(int(client.value), ctypes.byref(fmt_ptr))
        if hr < 0 or not fmt_ptr.value:
            raise AudioError("audio_format", f"GetMixFormat falhou ({hr & 0xFFFFFFFF:#x})")
        fmt = parse_wave_format(int(fmt_ptr.value))
        event = kernel32.CreateEventW(None, False, False, None)
        if not event:
            raise AudioError("audio_event", "CreateEventW falhou")
        hr = _method(
            int(client.value),
            3,
            HRESULT,
            ctypes.c_int,
            wintypes.DWORD,
            ctypes.c_longlong,
            ctypes.c_longlong,
            ctypes.c_void_p,
            ctypes.c_void_p,
        )(
            int(client.value),
            AUDCLNT_SHAREMODE_SHARED,
            AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
            BUFFER_DURATION,
            0,
            int(fmt_ptr.value),
            None,
        )
        if hr < 0:
            raise AudioError("audio_init", f"Initialize falhou ({hr & 0xFFFFFFFF:#x})")
        hr = _method(int(client.value), 13, HRESULT, wintypes.HANDLE)(
            int(client.value), event
        )
        if hr < 0:
            raise AudioError("audio_init", f"SetEventHandle falhou ({hr & 0xFFFFFFFF:#x})")
        hr = _method(
            int(client.value),
            14,
            HRESULT,
            ctypes.POINTER(GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )(
            int(client.value),
            ctypes.byref(GUID.parse(IID_IAUDIOCAPTURECLIENT)),
            ctypes.byref(capture),
        )
        if hr < 0 or not capture.value:
            raise AudioError("audio_init", f"GetService(IAudioCaptureClient) falhou ({hr & 0xFFFFFFFF:#x})")
        hr = _method(int(client.value), 10, HRESULT)(int(client.value))  # Start
        if hr < 0:
            raise AudioError("audio_init", f"Start falhou ({hr & 0xFFFFFFFF:#x})")
        return _Device(
            int(enumerator.value),
            int(device.value),
            int(client.value),
            int(capture.value),
            int(event),
            fmt,
        )
    except Exception:
        _release(int(capture.value) if capture.value else None)
        _release(int(client.value) if client.value else None)
        _release(int(device.value) if device.value else None)
        _release(int(enumerator.value) if enumerator.value else None)
        if event:
            kernel32.CloseHandle(event)
        raise
    finally:
        if fmt_ptr.value:
            ole32.CoTaskMemFree(fmt_ptr)


class LoopbackAudio:
    """Thread de captura que entrega pacotes Opus prontos para envio."""

    def __init__(self, on_packet, on_error=None) -> None:
        self._on_packet = on_packet
        self._on_error = on_error
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._finished = threading.Event()
        self._error: AudioError | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.packets = 0
        self.bytes = 0

    @property
    def finished(self) -> bool:
        return self._finished.is_set()

    @property
    def error(self) -> AudioError | None:
        return self._error

    def start(self, timeout: float = 5.0) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="pg-audio", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            self.close()
            raise AudioError("audio_timeout", "a captura de audio nao iniciou")
        if self._error is not None:
            raise self._error

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self._thread = None

    def _notify_error(self, exc: AudioError) -> None:
        self._error = exc
        callback = self._on_error
        if callback is None:
            return
        try:
            callback(exc)
        except Exception:  # noqa: BLE001 - callback do servidor nao pode matar o audio
            pass

    def _deliver(self, pacote: bytes) -> None:
        if not pacote:
            return
        with self._lock:
            self.packets += 1
            self.bytes += len(pacote)
        try:
            self._on_packet(pacote)
        except Exception:  # noqa: BLE001
            pass

    def _run(self) -> None:
        hr = ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
        inicializado = hr in (0, 1)
        if not inicializado and (hr & 0xFFFFFFFF) != 0x80010106:
            self._notify_error(AudioError("audio_com", f"CoInitializeEx falhou ({hr & 0xFFFFFFFF:#x})"))
            self._ready.set()
            self._finished.set()
            return
        try:
            while not self._stop.is_set():
                try:
                    device = _open_device()
                except AudioError as exc:
                    self._notify_error(exc)
                    self._ready.set()
                    return
                except Exception as exc:  # noqa: BLE001
                    self._notify_error(AudioError("audio_device", f"falha ao abrir o audio: {exc}"))
                    self._ready.set()
                    return
                self._ready.set()
                try:
                    self._pump(device)
                except AudioError as exc:
                    self._notify_error(exc)
                    if exc.code == "audio_format":
                        self._stop.set()
                except Exception as exc:  # noqa: BLE001
                    self._notify_error(AudioError("audio_capture", f"captura falhou: {exc}"))
                finally:
                    device.close()
                if not self._stop.is_set():
                    self._stop.wait(1.0)
        finally:
            self._finished.set()
            if inicializado:
                ole32.CoUninitialize()

    def _pump(self, device: _Device) -> None:
        import av  # import local: mantem o import do servidor leve

        encoder = av.CodecContext.create("libopus", "w")
        encoder.sample_rate = OUT_RATE
        encoder.format = "s16"
        encoder.layout = "stereo"
        encoder.bit_rate = 64_000
        encoder.options = {"application": "audio"}
        encoder.open()

        layout = "mono" if device.fmt.channels == 1 else "stereo"
        resampler = None
        if device.fmt.rate != OUT_RATE or layout != "stereo":
            resampler = av.AudioResampler(format="s16", layout="stereo", rate=OUT_RATE)

        buffer = bytearray()
        pts = 0
        enc_pts = 0
        while not self._stop.is_set():
            cru = device.read()
            if cru is None:
                continue
            pcm = convert_pcm(cru, device.fmt)
            if pcm.size == 0:
                continue
            frame = av.AudioFrame.from_ndarray(
                pcm.reshape(1, -1), format="s16", layout=layout
            )
            frame.sample_rate = device.fmt.rate
            frame.pts = pts
            pts += int(pcm.size) // max(1, device.fmt.channels)
            prontos = resampler.resample(frame) if resampler is not None else [frame]
            for pronto in prontos:
                buffer.extend(pronto.to_ndarray().tobytes())
            while len(buffer) >= OUT_FRAME_BYTES:
                bloco = bytes(buffer[:OUT_FRAME_BYTES])
                del buffer[:OUT_FRAME_BYTES]
                quadro = av.AudioFrame.from_ndarray(
                    np.frombuffer(bloco, dtype="<i2").reshape(1, -1),
                    format="s16",
                    layout="stereo",
                )
                quadro.sample_rate = OUT_RATE
                quadro.pts = enc_pts
                enc_pts += OUT_FRAME_SAMPLES
                for pacote in encoder.encode(quadro):
                    self._deliver(bytes(pacote))
