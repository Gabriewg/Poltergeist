#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes do pipeline de video H.264 (captura em thread propria).

Nao abrem a tela nem o encoder: substituem `_acquire`/`_encode_h264` para
verificar que a thread de captura continua entregando quadros enquanto o
encode esta' ocupado (sobreposicao) e que ela encerra limpando os objetos.

Uso:  .venv\\Scripts\\python.exe test_pipeline.py
"""

from __future__ import annotations

import asyncio
import threading
import time

import numpy as np

import server

falhas = 0


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


class FakeGrabber(server.Grabber):
    """Grabber sem tela: `_acquire` devolve um quadro sintetico e conta."""

    def __init__(self) -> None:
        super().__init__(use_gpu=False)
        self.capturas = 0
        self.soltou = 0

    def _acquire(self, heartbeat: bool = False, feeder: bool = False):
        self.capturas += 1
        self.last_capture_ms = 1.0
        self._last_arr = np.zeros((18, 32, 3), dtype=np.uint8)
        self._last_is_bgr = True
        return self._last_arr, True, True

    def _release_capture_objects(self, gen: int | None = None) -> None:
        self.soltou += 1


class FakeMss:
    """mss falso: `monitors` congela por instancia, como no mss real."""

    layout: list[dict] = []
    created: list["FakeMss"] = []
    fail_monitors = False

    def __init__(self) -> None:
        self._monitors: list[dict] | None = None
        self.closed = False
        self.grabs = 0
        FakeMss.created.append(self)

    @property
    def monitors(self) -> list[dict]:
        if FakeMss.fail_monitors:
            raise RuntimeError("falha ao enumerar monitores")
        if self._monitors is None:
            self._monitors = [dict(m) for m in FakeMss.layout]
        return self._monitors

    def __enter__(self) -> "FakeMss":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self.closed = True

    def grab(self, mon: dict):
        self.grabs += 1
        return np.zeros((mon["height"], mon["width"], 4), dtype=np.uint8)


async def exercita() -> None:
    g = FakeGrabber()
    try:
        print("1) thread de captura entrega quadros sozinha")
        avisos = 0

        def avisar() -> None:
            nonlocal avisos
            avisos += 1

        g.set_feeder_notify(avisar)
        await g.prepare_h264_capture()
        g.set_feeder_fps(60)
        await asyncio.sleep(0.2)
        primeiro, seq1 = g.latest_h264_frame()
        capturas1 = g.capturas
        check("quadro disponivel", primeiro is not None)
        check("capturou varias vezes", capturas1 >= 4)
        check("sequencia avancou", seq1 >= 4)
        check("avisou a conexao do quadro novo", avisos >= 4)

        print("2) aviso que falha nao derruba a captura")
        def aviso_ruim() -> None:
            raise RuntimeError("conexao caiu")

        g.set_feeder_notify(aviso_ruim)
        antes_ruim = g.capturas
        await asyncio.sleep(0.15)
        check("segue capturando", g.capturas - antes_ruim >= 3)

        print("3) captura continua durante um encode lento")
        def encode_lento(
            raw, width, fps, bitrate, force_key, low_latency=False, codec="h264"
        ):
            time.sleep(0.2)
            return server.VideoChunk([b"x"], None, True, 32, 18, 200.0)

        g._encode_h264 = encode_lento  # type: ignore[method-assign]
        raw, _ = g.latest_h264_frame()
        antes = g.capturas
        chunk = await g.encode_h264_frame(raw, 32, 30, 1_000_000, True)
        durante = g.capturas - antes
        check("encode devolveu pacote", bool(chunk.packets))
        check("capturou enquanto codificava", durante >= 4)

        print("4) encerrar espera a thread e solta camera/mss")
        await g.stop_h264_feeder()
        check("thread parou", g._feeder is None)
        check("objetos soltos na thread", g.soltou >= 1)
        parado = g.capturas
        await asyncio.sleep(0.1)
        check("nao captura depois de parar", g.capturas == parado)

        print("5) tela segura pausa a thread e ela volta sozinha")
        await g.prepare_h264_capture()
        g.set_feeder_fps(60)
        await asyncio.sleep(0.1)
        g.pause_capture(True)
        await asyncio.sleep(0.05)
        pausado = g.capturas
        await asyncio.sleep(0.2)
        check("nao captura na tela segura", g.capturas == pausado)
        check("segue viva (vigia nao reinicia)", g.h264_capture_alive())
        g.pause_capture(False)
        await asyncio.sleep(0.2)
        check("volta a capturar", g.capturas > pausado)

        print("6) vigia reinicia a captura travada")
        g._feeder_hb = time.monotonic() - server.CAPTURE_STALL - 1.0
        check("detecta travamento", g.feeder_stalled())
        gen_antes = g._feeder_gen
        g.restart_capture()
        await asyncio.sleep(0.1)
        check("nova geracao", g._feeder_gen == gen_antes + 1)
        check("capturando de novo", g.capturas > pausado)
    finally:
        await g.stop_h264_feeder()
        g.close()

    print("7) pause/resume do pool e camera exclusiva da thread H.264")
    so_pool = server.Grabber(use_gpu=False)
    try:
        so_pool.pause_capture(True)
        check("acquire devolve vazio", so_pool._acquire() == (None, True, False))
        so_pool.pause_capture(False)
        check("pede reabertura ao voltar", so_pool._resume_pending)
        # Simula a thread de captura viva: o pool (JPEG) nao pode tocar na
        # camera/mss que pertence a ela.
        so_pool._probe_secure = False
        so_pool._secure_now = False
        viva = threading.Thread(target=lambda: time.sleep(0.3), daemon=True)
        viva.start()
        so_pool._feeder = viva
        so_pool._feeder_hb = time.monotonic()
        so_pool._cap_owner = "feeder"
        check("pool fica de fora", so_pool._acquire() == (None, True, False))
    finally:
        so_pool._feeder = None
        so_pool.close()

    print("8) trocas rapidas liga/desliga: ultimo pedido vence, nunca duas capturas")
    rapido = FakeGrabber()
    lock_cap = threading.Lock()
    ativos = 0
    max_ativos = 0
    original_rapido = rapido._acquire

    def acquire_concorrente(heartbeat: bool = False, feeder: bool = False):
        nonlocal ativos, max_ativos
        if feeder:
            with lock_cap:
                ativos += 1
                max_ativos = max(max_ativos, ativos)
        try:
            time.sleep(0.01)
            return original_rapido(heartbeat=heartbeat, feeder=feeder)
        finally:
            if feeder:
                with lock_cap:
                    ativos -= 1

    rapido._acquire = acquire_concorrente  # type: ignore[method-assign]
    try:
        for _ in range(20):
            await rapido.acquire_h264_feeder()
            await rapido.prepare_h264_capture()
            await rapido.release_h264_feeder(0.0)
        await rapido.acquire_h264_feeder()
        await rapido.prepare_h264_capture()
        await asyncio.sleep(0.1)
        vivas = [
            t
            for t in threading.enumerate()
            if t.name.startswith("pg-captura-h264-") and t.is_alive()
        ]
        check("uma unica thread de captura viva", len(vivas) == 1)
        check("nunca duas capturas ao mesmo tempo", max_ativos <= 1)
        check("capturando depois das trocas", rapido.capturas > 0)
        check("dono da captura e' a thread", rapido.h264_capture_owner())
        await rapido.stop_feeder_now()
        await asyncio.sleep(0.05)
        vivas = [
            t
            for t in threading.enumerate()
            if t.name.startswith("pg-captura-h264-") and t.is_alive()
        ]
        check("parou no ultimo pedido (desligado)", rapido._feeder is None and not vivas)
        check("sem thread orfa", not vivas)
    finally:
        await rapido.stop_feeder_now()
        rapido.close()

    print("9) thread presa em chamada nativa nao gera segunda captura")
    preso = FakeGrabber()
    soltar = threading.Event()
    soltar.set()
    original_preso = preso._acquire

    def acquire_travado(heartbeat: bool = False, feeder: bool = False):
        if feeder and not soltar.is_set():
            soltar.wait(5.0)
        return original_preso(heartbeat=heartbeat, feeder=feeder)

    preso._acquire = acquire_travado  # type: ignore[method-assign]
    timeout_original = server.CAPTURE_TIMEOUT
    server.CAPTURE_TIMEOUT = 0.1
    try:
        await preso.acquire_h264_feeder()
        await preso.prepare_h264_capture()
        soltar.clear()
        await asyncio.sleep(0.05)
        await preso.release_h264_feeder(0.0)
        primeira = preso._feeder
        check(
            "thread antiga continua sendo a unica",
            primeira is not None and primeira.is_alive(),
        )
        await preso.acquire_h264_feeder()
        tarefa = asyncio.create_task(preso.prepare_h264_capture())
        await asyncio.sleep(0.15)
        vivas = [
            t
            for t in threading.enumerate()
            if t.name.startswith("pg-captura-h264-") and t.is_alive()
        ]
        check("nenhuma segunda thread enquanto a antiga esta presa", len(vivas) == 1)
        check("prepare ainda esperando a antiga sair", not tarefa.done())
        soltar.set()
        await asyncio.wait_for(tarefa, timeout=3.0)
        await asyncio.sleep(0.05)
        vivas = [
            t
            for t in threading.enumerate()
            if t.name.startswith("pg-captura-h264-") and t.is_alive()
        ]
        check(
            "depois que a antiga sai, sobe uma nova",
            len(vivas) == 1 and preso._feeder is not primeira,
        )
        check(
            "ultimo pedido (ligado) venceu",
            preso.h264_capture_owner() and preso.capturas > 0,
        )
    finally:
        soltar.set()
        server.CAPTURE_TIMEOUT = timeout_original
        await preso.stop_feeder_now()
        preso.close()

    print("10) falha de correspondencia DXGI nao desliga a GPU para sempre")
    gpu = server.Grabber(use_gpu=True)
    original_dxcam = server.dxcam

    class FakeOutput:
        def __init__(self, left: int) -> None:
            self.desc = type(
                "Desc",
                (),
                {
                    "DesktopCoordinates": type(
                        "Rect",
                        (),
                        {
                            "left": left,
                            "top": 0,
                            "right": left + 100,
                            "bottom": 100,
                        },
                    )()
                },
            )()

    class FakeCam:
        def __init__(self, left: int = 0) -> None:
            self._output = FakeOutput(left)
            self.released = False

        def release(self) -> None:
            self.released = True

    class FakeDxcam:
        fail = False
        left = 50

        @staticmethod
        def create(output_idx: int = 0, output_color: str = "BGR"):
            if FakeDxcam.fail:
                raise RuntimeError("duplicador indisponivel")
            return FakeCam(FakeDxcam.left)

    gpu._monitors_cached = lambda: [  # type: ignore[method-assign]
        {"left": 0, "top": 0, "width": 100, "height": 100},
        {"left": 0, "top": 0, "width": 100, "height": 100},
    ]
    server.dxcam = FakeDxcam
    try:
        check("cria mas descarta output errado", gpu._camera(1) is None)
        check("GPU continua habilitada", not gpu._gpu_disabled)
        check("agenda nova tentativa", gpu._gpu_retry_at > time.monotonic())
        check("backend cai para GDI", gpu.backend == "gdi")
        FakeDxcam.fail = True
        gpu._gpu_retry_at = 0.0
        gpu._dxgi_mismatch_logged = False
        check("erro ao criar tambem nao desliga", gpu._camera(1) is None)
        check("continua habilitada sem duplicador", not gpu._gpu_disabled)
        FakeDxcam.fail = False
        FakeDxcam.left = 0
        gpu._gpu_retry_at = 0.0
        cam = gpu._camera(1)
        check("recupera DXGI quando output coincide", cam is not None)
        check("backend volta a DXGI", gpu.backend == "dxgi")
    finally:
        server.dxcam = original_dxcam
        gpu._monitors_cached = server.Grabber._monitors_cached.__get__(gpu)  # type: ignore[method-assign]
        gpu.close()

    print("11) monitores: reenumeracao, descartavel, reset e troca de resolucao")
    original_new_mss = server._new_mss
    FakeMss.created = []
    FakeMss.fail_monitors = False

    def layout_1366() -> list[dict]:
        return [
            {"left": 0, "top": 0, "width": 2732, "height": 771},
            {
                "left": 1366,
                "top": 3,
                "width": 1366,
                "height": 768,
                "is_primary": False,
            },
            {"left": 0, "top": 0, "width": 1366, "height": 768, "is_primary": True},
        ]

    def layout_1280() -> list[dict]:
        return [
            {"left": 0, "top": 0, "width": 2646, "height": 771},
            {
                "left": 1280,
                "top": 3,
                "width": 1366,
                "height": 768,
                "is_primary": False,
            },
            {"left": 0, "top": 0, "width": 1280, "height": 720, "is_primary": True},
        ]

    server._new_mss = FakeMss
    FakeMss.layout = layout_1366()
    mon_g = server.Grabber(use_gpu=False)
    try:
        mon_g._acquire()
        check("bbox inicial do primario", mon_g.bbox == (0, 0, 1366, 768))
        check(
            "captura GDI usa a instancia fixa",
            mon_g._mss is not None and mon_g._mss.grabs == 1,
        )
        lista = mon_g._monitors_cached()
        check(
            "ordem: virtual, primario, secundario",
            [m["width"] for m in lista] == [2732, 1366, 1366]
            and lista[1]["is_primary"] is True,
        )

        fixa = mon_g._mss
        velha_lista = fixa.monitors
        FakeMss.layout = layout_1280()
        mon_g._mons_at = 0.0
        mon_g._acquire()
        check("bbox acompanha 1280x720", mon_g.bbox == (0, 0, 1280, 720))
        nova = mon_g._monitors_cached()
        check(
            "primario continua primeiro e secundario anda para left=1280",
            [m["width"] for m in nova] == [2646, 1280, 1366]
            and nova[1]["is_primary"] is True
            and nova[2]["left"] == 1280,
        )
        check(
            "instancia antiga continua com o cache velho (como no mss real)",
            fixa.monitors is velha_lista
            and velha_lista[2]["width"] == 1366
            and velha_lista[1]["left"] == 1366,
        )
        check(
            "self._mss da captura nao foi trocado",
            mon_g._mss is fixa and not fixa.closed,
        )
        check(
            "instancias descartaveis fechadas",
            all(x.closed for x in FakeMss.created if x is not fixa),
        )

        FakeMss.layout = layout_1366()
        marca = time.monotonic()
        mon_g._mons_at = marca
        mon_g._cache = b"x"
        mon_g._cache_kw = (1, 2)
        mon_g.reset_cache()
        check(
            "reset_cache limpa JPEG e nao mexe em _mons_at",
            mon_g._cache is None
            and mon_g._cache_kw == (0, 0)
            and mon_g._mons_at == marca,
        )
        mon_g._acquire()
        check(
            "reset_cache nao forca reenumerar monitores",
            mon_g.bbox == (0, 0, 1280, 720),
        )
        reset_monitors = getattr(mon_g, "reset_monitors", None)
        if reset_monitors is None:
            check("reset_monitors zera _mons_at", False)
        else:
            reset_monitors()
            check("reset_monitors zera _mons_at", mon_g._mons_at == 0.0)
        mon_g._acquire()
        check(
            "reset_monitors forca a volta para 1366x768",
            mon_g.bbox == (0, 0, 1366, 768),
        )

        FakeMss.layout = layout_1280()
        lista_pool = mon_g.monitors()
        check(
            "monitors() pelo pool ve a lista nova",
            [m["width"] for m in lista_pool] == [2646, 1280, 1366]
            and lista_pool[2]["left"] == 1280,
        )

        antes = len(FakeMss.created)
        FakeMss.fail_monitors = True
        falhou = False
        try:
            mon_g._ordered_monitors()
        except RuntimeError:
            falhou = True
        check(
            "falha na enumeracao propaga e fecha a descartavel",
            falhou
            and len(FakeMss.created) == antes + 1
            and FakeMss.created[-1].closed,
        )
        FakeMss.fail_monitors = False

        FakeMss.layout = layout_1366()
        resultado: list[list[dict]] = []
        erro: list[Exception] = []

        def enumerar_em_outra_thread() -> None:
            try:
                resultado.append(mon_g._ordered_monitors())
            except Exception as exc:  # noqa: BLE001
                erro.append(exc)

        t = threading.Thread(target=enumerar_em_outra_thread)
        t.start()
        t.join(5.0)
        check(
            "outra thread enumera sem fechar/trocar self._mss",
            not erro
            and bool(resultado)
            and [m["width"] for m in resultado[0]] == [2732, 1366, 1366]
            and mon_g._mss is fixa
            and not fixa.closed,
        )

        FakeMss.layout = layout_1366()
        mon_g._mons_at = 0.0
        mon_g._acquire()
        check(
            "preparo: bbox e lista em 1366x768",
            mon_g.bbox == (0, 0, 1366, 768)
            and mon_g._mons is not None
            and mon_g._mons[1]["width"] == 1366,
        )
        lista_boa = mon_g._mons
        FakeMss.layout = layout_1280()
        FakeMss.fail_monitors = True
        mon_g._mons_at = 0.0
        erro_falha: list[Exception] = []
        try:
            mon_g._acquire()
        except Exception as exc:  # noqa: BLE001
            erro_falha.append(exc)
        check(
            "falha ao reenumerar mantem captura, lista e bbox antigos",
            not erro_falha
            and mon_g._mons is lista_boa
            and mon_g.bbox == (0, 0, 1366, 768)
            and mon_g._mons_at > 0.0,
        )
        antes_falha = len(FakeMss.created)
        erro_falha2: list[Exception] = []
        try:
            mon_g._acquire()
        except Exception as exc:  # noqa: BLE001
            erro_falha2.append(exc)
        check(
            "falha recente nao reenumera a cada quadro",
            not erro_falha2
            and len(FakeMss.created) == antes_falha
            and mon_g.bbox == (0, 0, 1366, 768),
        )
        FakeMss.fail_monitors = False
    finally:
        mon_g.close()

    class FakeDxOutput:
        def __init__(self, rect: tuple[int, int, int, int]) -> None:
            left, top, width, height = rect
            self.desc = type(
                "Desc",
                (),
                {
                    "DesktopCoordinates": type(
                        "Rect",
                        (),
                        {
                            "left": left,
                            "top": top,
                            "right": left + width,
                            "bottom": top + height,
                        },
                    )()
                },
            )()

    class FakeDxCam:
        def __init__(self, rect: tuple[int, int, int, int]) -> None:
            self._output = FakeDxOutput(rect)
            self.released = False
            self._frame = np.zeros((720, 1280, 3), dtype=np.uint8)

        def release(self) -> None:
            self.released = True

        def grab(self):
            # Entrega a resolucao nova mesmo antes de a lista atualizar.
            return self._frame

    class FakeDxcam2:
        rect = (0, 0, 1366, 768)

        @staticmethod
        def create(output_idx: int = 0, output_color: str = "BGR"):
            return FakeDxCam(FakeDxcam2.rect)

    gpu2 = server.Grabber(use_gpu=True)
    FakeMss.layout = layout_1366()
    FakeDxcam2.rect = (0, 0, 1366, 768)
    server.dxcam = FakeDxcam2
    try:
        gpu2._acquire()
        check(
            "DXGI: bbox inicial 1366x768",
            gpu2.bbox == (0, 0, 1366, 768) and gpu2.backend == "dxgi",
        )
        check(
            "quadro DXGI divergente do bbox zera _mons_at",
            gpu2._mons_at == 0.0,
        )
        FakeMss.layout = layout_1280()
        gpu2._acquire()
        check(
            "proxima captura reenumera e atualiza o bbox",
            gpu2.bbox == (0, 0, 1280, 720) and gpu2._mons_at > 0.0,
        )
        check(
            "lista do primario atualizada",
            gpu2._monitors_cached()[1]["width"] == 1280,
        )

        FakeMss.layout = layout_1366()
        FakeDxcam2.rect = (0, 0, 1366, 768)
        gpu2._mons_at = 0.0
        gpu2._mons_force_at = 0.0
        gpu2._acquire()
        check(
            "divergencia persistente: primeira troca ainda forca refresh",
            gpu2.bbox == (0, 0, 1366, 768) and gpu2._mons_at == 0.0,
        )
        antes_laco = len(FakeMss.created)
        chamadas = 120
        for _ in range(chamadas):
            gpu2._acquire()
        criadas = len(FakeMss.created) - antes_laco
        check(
            "divergencia persistente: enumeracao limitada "
            f"({criadas} instancias em {chamadas} chamadas)",
            1 <= criadas <= 5,
        )
        check(
            "divergencia persistente: bbox antigo mantido",
            gpu2.bbox == (0, 0, 1366, 768),
        )
    finally:
        server.dxcam = original_dxcam
        server._new_mss = original_new_mss
        FakeMss.fail_monitors = False
        gpu2.close()


def main() -> int:
    asyncio.run(exercita())
    if falhas:
        print(f"{falhas} teste(s) falharam")
        return 1
    print("todos os testes do pipeline passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
