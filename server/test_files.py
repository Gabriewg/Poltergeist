#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Teste do canal de arquivos sem celular, GUI ou captura de tela.

Sobe um servidor de arquivos de verdade (asyncio, TCP puro) e faz o papel do
app: envia, recebe, retoma uma transferencia interrompida e confere o SHA-256.

Uso:  .venv\\Scripts\\python.exe test_files.py
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import shutil
import struct
import tempfile
import time
from pathlib import Path

import files

CHUNK = files.CHUNK
WINDOW = files.WINDOW
ACK_EVERY = files.ACK_EVERY


def pack(mtype: int, payload: bytes = b"") -> bytes:
    return struct.pack(">I", len(payload) + 1) + bytes((mtype,)) + payload


class Peer:
    """Lado do app: framing, envio e recebimento."""

    def __init__(self, reader, writer) -> None:
        self.reader = reader
        self.writer = writer
        self.acked = 0
        self.window_ev = asyncio.Event()
        self.offers: dict[int, dict] = {}
        self.results: dict[int, dict] = {}
        self.last_sha = ""

    async def send_json(self, mtype: int, obj: dict) -> None:
        self.writer.write(pack(mtype, json.dumps(obj).encode()))
        await self.writer.drain()

    async def recv(self) -> tuple[int, bytes]:
        header = await self.reader.readexactly(4)
        (size,) = struct.unpack(">I", header)
        body = await self.reader.readexactly(size)
        return body[0], body[1:]

    # -- envio

    async def send_file(self, path: Path, oid: int, offset: int = 0) -> None:
        total = path.stat().st_size
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        self.acked = offset
        with open(path, "rb") as fh:
            fh.seek(offset)
            seq = 0
            sent = offset
            while True:
                while sent - self.acked > WINDOW:
                    self.window_ev.clear()
                    await asyncio.wait_for(self.window_ev.wait(), 30)
                bloco = fh.read(CHUNK)
                if not bloco:
                    break
                self.writer.write(
                    pack(files.MSG_FILE_DATA, struct.pack(">II", oid, seq) + bloco)
                )
                await self.writer.drain()
                seq += 1
                sent += len(bloco)
        await self.send_json(files.MSG_FILE_END, {"id": oid, "sha256": sha})
        assert sent == total

    # -- recebimento

    async def receive_file(self, destino: Path, oid: int) -> None:
        fh = open(destino, "wb")
        h = hashlib.sha256()
        recebido = 0
        ultimo_ack = 0
        try:
            while True:
                mtype, payload = await self.recv()
                if mtype == files.MSG_FILE_DATA:
                    iid, _seq = struct.unpack(">II", payload[:8])
                    if iid != oid:
                        continue
                    fh.write(payload[8:])
                    h.update(payload[8:])
                    recebido += len(payload) - 8
                    if recebido - ultimo_ack >= ACK_EVERY:
                        ultimo_ack = recebido
                        await self.send_json(
                            files.MSG_FILE_ACK,
                            {"id": oid, "received": recebido},
                        )
                elif mtype == files.MSG_FILE_END:
                    self.last_sha = str(json.loads(payload).get("sha256", ""))
                    await self.send_json(
                        files.MSG_FILE_ACK,
                        {"id": oid, "received": recebido},
                    )
                    await self.send_json(
                        files.MSG_FILE_RESULT,
                        {
                            "id": oid,
                            "ok": True,
                            "saved": destino.name,
                            "error": "",
                            "sha256": h.hexdigest(),
                            "size": recebido,
                        },
                    )
                    return
                elif mtype == files.MSG_FILE_OFFER:
                    info = json.loads(payload)
                    if int(info["id"]) != oid:
                        continue
                elif mtype == files.MSG_FILE_CANCEL:
                    raise RuntimeError("servidor cancelou")
        finally:
            fh.close()


class FakeConn:
    def __init__(self, reader, writer) -> None:
        self.reader = reader
        self.writer = writer

    async def send(self, mtype: int, payload: bytes = b"", *, drain: bool = True):
        self.writer.write(pack(mtype, payload))
        if drain:
            await self.writer.drain()

    async def send_json(self, mtype: int, obj: dict, *, drain: bool = True):
        await self.send(mtype, json.dumps(obj).encode(), drain=drain)


def _rand_file(path: Path, size: int) -> None:
    with open(path, "wb") as fh:
        restante = size
        while restante:
            n = min(restante, 1024 * 1024)
            fh.write(random.randbytes(n))
            restante -= n


async def main() -> int:
    raiz = Path(tempfile.mkdtemp(prefix="pg-files-"))
    destino = raiz / "downloads"
    destino.mkdir()
    origem = raiz / "origem"
    origem.mkdir()

    # O servico usa a pasta fixa de downloads; no teste, aponta para o temp.
    files.destination_dir = lambda: destino  # type: ignore[assignment]

    eventos: list[dict] = []
    svc = files.FileService(
        raiz,
        video_active=lambda: False,
        notify=eventos.append,
    )
    svc.settings.rate_mbps = 0  # sem limite: o teste roda rapido
    svc.auto_accept = True

    async def handler(reader, writer):
        try:
            await svc.serve(FakeConn(reader, writer), "127.0.0.1", "teste")
        finally:
            writer.close()

    servidor = await asyncio.start_server(handler, "127.0.0.1", 0)
    porta = servidor.sockets[0].getsockname()[1]

    async def conectar() -> tuple[Peer, asyncio.StreamWriter]:
        reader, writer = await asyncio.open_connection("127.0.0.1", porta)
        peer = Peer(reader, writer)
        mtype, payload = await peer.recv()
        assert mtype == files.MSG_FILE_READY, hex(mtype)
        ready = json.loads(payload)
        assert ready["ok"] and ready["max"] == files.MAX_FILE_SIZE
        return peer, writer

    falhas = 0

    # ---------------------------------------------------------- 1) celular -> PC
    arquivo = origem / "foto.jpg"
    _rand_file(arquivo, 3 * 1024 * 1024 + 123)
    peer, writer = await conectar()
    oid = 111
    await peer.send_json(
        files.MSG_FILE_OFFER,
        {
            "id": oid, "name": arquivo.name, "size": arquivo.stat().st_size,
            "mtime": int(arquivo.stat().st_mtime), "batch": 1, "index": 0, "total": 1,
        },
    )
    mtype, payload = await peer.recv()
    assert mtype == files.MSG_FILE_ACCEPT, hex(mtype)
    aceite = json.loads(payload)
    assert aceite["offset"] == 0, aceite

    async def ack_loop() -> None:
        while True:
            mtype, payload = await peer.recv()
            if mtype == files.MSG_FILE_ACK:
                peer.acked = int(json.loads(payload)["received"])
                peer.window_ev.set()
            elif mtype == files.MSG_FILE_RESULT:
                peer.results[int(json.loads(payload)["id"])] = json.loads(payload)
                return

    tarefa = asyncio.create_task(ack_loop())
    await peer.send_file(arquivo, oid)
    await asyncio.wait_for(tarefa, 30)
    resultado = peer.results.get(oid, {})
    salvo = destino / str(resultado.get("saved", ""))
    ok = (
        resultado.get("ok")
        and salvo.exists()
        and salvo.read_bytes() == arquivo.read_bytes()
    )
    print(f"1) celular -> PC: {'OK' if ok else 'FALHOU'} {resultado}")
    falhas += 0 if ok else 1
    writer.close()

    # ---------------------------------------------------------- 2) PC -> celular
    grande = origem / "video.mp4"
    _rand_file(grande, 5 * 1024 * 1024)
    svc.queue("127.0.0.1", [grande])
    peer, writer = await conectar()
    mtype, payload = await peer.recv()
    assert mtype == files.MSG_FILE_OFFER, hex(mtype)
    oferta = json.loads(payload)
    oid = int(oferta["id"])
    assert oferta["name"] == grande.name and oferta["total"] == 1
    await peer.send_json(files.MSG_FILE_ACCEPT, {"id": oid, "offset": 0})
    recebido = origem / "recebido.mp4"
    await asyncio.wait_for(peer.receive_file(recebido, oid), 30)
    ok = recebido.read_bytes() == grande.read_bytes()
    print(f"2) PC -> celular: {'OK' if ok else 'FALHOU'} ({recebido.stat().st_size} bytes)")
    falhas += 0 if ok else 1
    writer.close()

    # ---------------------------------------------------------- 3) retomada
    retomavel = origem / "grande.iso"
    _rand_file(retomavel, 4 * 1024 * 1024)
    peer, writer = await conectar()
    oid = 222
    oferta = {
        "id": oid, "name": retomavel.name, "size": retomavel.stat().st_size,
        "mtime": int(retomavel.stat().st_mtime), "batch": 3, "index": 0, "total": 1,
    }
    await peer.send_json(files.MSG_FILE_OFFER, oferta)
    mtype, payload = await peer.recv()
    assert mtype == files.MSG_FILE_ACCEPT
    # Envia so' 1,5 MB e derruba a conexao (simula queda de rede).
    with open(retomavel, "rb") as fh:
        parcial = fh.read(1536 * 1024)
    for seq in range(0, len(parcial) // CHUNK):
        bloco = parcial[seq * CHUNK : (seq + 1) * CHUNK]
        peer.writer.write(
            pack(files.MSG_FILE_DATA, struct.pack(">II", oid, seq) + bloco)
        )
    await peer.writer.drain()
    await peer.send_json(files.MSG_FILE_ACK, {"id": oid, "received": len(parcial)})
    writer.close()
    await asyncio.sleep(0.3)

    peer, writer = await conectar()
    await peer.send_json(files.MSG_FILE_OFFER, oferta)
    mtype, payload = await peer.recv()
    assert mtype == files.MSG_FILE_ACCEPT, hex(mtype)
    aceite = json.loads(payload)
    offset = int(aceite.get("offset", 0))
    print(f"3a) retomada a partir de {offset / (1024 * 1024):.2f} MB")

    tarefa = asyncio.create_task(ack_loop())
    peer.results.clear()
    await peer.send_file(retomavel, oid, offset)
    await asyncio.wait_for(tarefa, 60)
    resultado = peer.results.get(oid, {})
    salvo = destino / str(resultado.get("saved", ""))
    ok = (
        offset > 0
        and resultado.get("ok")
        and salvo.exists()
        and salvo.read_bytes() == retomavel.read_bytes()
    )
    print(f"3b) retomada: {'OK' if ok else 'FALHOU'} {resultado}")
    falhas += 0 if ok else 1
    writer.close()

    # ---------------------------------------------------------- 4) hash errado
    peer, writer = await conectar()
    oid = 333
    oferta = {
        "id": oid, "name": "quebrado.bin", "size": 100,
        "mtime": 0, "batch": 4, "index": 0, "total": 1,
    }
    await peer.send_json(files.MSG_FILE_OFFER, oferta)
    mtype, payload = await peer.recv()
    assert mtype == files.MSG_FILE_ACCEPT, hex(mtype)
    peer.writer.write(pack(files.MSG_FILE_DATA, struct.pack(">II", oid, 0) + b"x" * 100))
    await peer.send_json(files.MSG_FILE_END, {"id": oid, "sha256": "0" * 64})
    while True:
        mtype, payload = await peer.recv()
        if mtype == files.MSG_FILE_RESULT:
            break
    resultado = json.loads(payload)
    ok = mtype == files.MSG_FILE_RESULT and not resultado.get("ok")
    print(f"4) hash errado: {'OK' if ok else 'FALHOU'} {resultado}")
    falhas += 0 if ok else 1
    writer.close()

    # ---------------------------------------------------------- 5) nomes seguros
    casos = {
        "../../etc/passwd": "passwd",
        "C:\\Windows\\System32\\cmd.exe": "cmd.exe",
        "CON": "CON_",
        "CON.txt": "CON_.txt",
        "CON.a.b": "CON_.a.b",
        ".poltergeist-abc.part": None,
        "foto\u202egnp.exe": "fotognp.exe",
        "a\x00b.txt": "ab.txt",
        "..": None,
        "": None,
        "nome. ": "nome",
    }
    ruins = []
    for entrada, esperado in casos.items():
        saida = files.safe_filename(entrada)
        if saida != esperado:
            ruins.append((entrada, saida, esperado))
    ok = not ruins
    print(f"5) nomes seguros: {'OK' if ok else 'FALHOU'} {ruins}")
    falhas += 0 if ok else 1

    # ---------------------------------------------------------- 6) 100 fotos
    fotos: list[Path] = []
    for i in range(100):
        foto = origem / f"IMG_{i:03d}.jpg"
        _rand_file(foto, 900 + i * 37)
        fotos.append(foto)
    peer, writer = await conectar()
    ids = [6000 + i for i in range(100)]
    for i, foto in enumerate(fotos):
        await peer.send_json(
            files.MSG_FILE_OFFER,
            {
                "id": ids[i], "name": foto.name, "size": foto.stat().st_size,
                "mtime": int(foto.stat().st_mtime), "batch": 6,
                "index": i, "total": 100,
            },
        )
    aceitos: dict[int, int] = {}
    while len(aceitos) < 100:
        mtype, payload = await asyncio.wait_for(peer.recv(), 30)
        if mtype != files.MSG_FILE_ACCEPT:
            continue
        aceite = json.loads(payload)
        aceitos[int(aceite["id"])] = int(aceite.get("offset", -1))
    resultados: dict[int, dict] = {}

    async def ler_lote() -> None:
        while len(resultados) < 100:
            mtype, payload = await peer.recv()
            if mtype == files.MSG_FILE_RESULT:
                info = json.loads(payload)
                resultados[int(info["id"])] = info

    tarefa = asyncio.create_task(ler_lote())
    for i, foto in enumerate(fotos):
        dados = foto.read_bytes()
        for seq, off in enumerate(range(0, len(dados), CHUNK)):
            peer.writer.write(
                pack(
                    files.MSG_FILE_DATA,
                    struct.pack(">II", ids[i], seq) + dados[off : off + CHUNK],
                )
            )
        await peer.writer.drain()
        await peer.send_json(
            files.MSG_FILE_END,
            {"id": ids[i], "sha256": hashlib.sha256(dados).hexdigest()},
        )
    await asyncio.wait_for(tarefa, 60)
    ok = (
        len(aceitos) == 100
        and all(v == 0 for v in aceitos.values())
        and len(resultados) == 100
        and all(r.get("ok") for r in resultados.values())
        and all((destino / str(r.get("saved", ""))).exists()
                for r in resultados.values())
    )
    print(f"6) lote de 100 fotos: {'OK' if ok else 'FALHOU'} "
          f"({len(resultados)} resultados)")
    falhas += 0 if ok else 1
    writer.close()

    # ---------------------------------------------------------- 7) lote grande demais
    peer, writer = await conectar()
    await peer.send_json(
        files.MSG_FILE_OFFER,
        {
            "id": 7001, "name": "a.bin", "size": 10, "mtime": 0,
            "batch": 7, "index": 0, "total": files.MAX_BATCH_FILES + 1,
        },
    )
    mtype, payload = await asyncio.wait_for(peer.recv(), 10)
    recusa = json.loads(payload) if mtype == files.MSG_FILE_ACCEPT else {}
    ok = mtype == files.MSG_FILE_ACCEPT and int(recusa.get("offset", 0)) < 0
    print(f"7) lote grande demais: {'OK' if ok else 'FALHOU'} {recusa}")
    falhas += 0 if ok else 1
    writer.close()

    # ---------------------------------------------------------- 8) id repetido
    peer, writer = await conectar()
    for index in (0, 1):
        await peer.send_json(
            files.MSG_FILE_OFFER,
            {
                "id": 8001, "name": f"dup{index}.bin", "size": 10, "mtime": 0,
                "batch": 8, "index": index, "total": 2,
            },
        )
    mtype, payload = await asyncio.wait_for(peer.recv(), 10)
    recusa = json.loads(payload) if mtype == files.MSG_FILE_ACCEPT else {}
    ok = (
        mtype == files.MSG_FILE_ACCEPT
        and int(recusa.get("offset", 0)) < 0
        and "repetido" in str(recusa.get("error", ""))
    )
    print(f"8) id repetido: {'OK' if ok else 'FALHOU'} {recusa}")
    falhas += 0 if ok else 1
    writer.close()

    # ---------------------------------------------------------- 9) partes iguais no lote
    peer, writer = await conectar()
    conteudos = [b"primeiro", b"segundo!"]
    mtime = 1234567
    for index, oid in enumerate((9101, 9102)):
        await peer.send_json(
            files.MSG_FILE_OFFER,
            {
                "id": oid, "name": "dup.bin", "size": len(conteudos[index]),
                "mtime": mtime, "batch": 9, "index": index, "total": 2,
            },
        )
    aceites = []
    while len(aceites) < 2:
        mtype, payload = await asyncio.wait_for(peer.recv(), 10)
        if mtype == files.MSG_FILE_ACCEPT:
            aceites.append(json.loads(payload))
    resultados = {}
    for index, oid in enumerate((9101, 9102)):
        dados = conteudos[index]
        peer.writer.write(
            pack(files.MSG_FILE_DATA, struct.pack(">II", oid, 0) + dados)
        )
        await peer.writer.drain()
        await peer.send_json(
            files.MSG_FILE_END,
            {"id": oid, "sha256": hashlib.sha256(dados).hexdigest()},
        )
    while len(resultados) < 2:
        mtype, payload = await asyncio.wait_for(peer.recv(), 10)
        if mtype == files.MSG_FILE_RESULT:
            info = json.loads(payload)
            resultados[int(info["id"])] = info
    salvos = {str(r.get("saved", "")) for r in resultados.values()}
    ok = (
        all(int(a.get("offset", -1)) == 0 for a in aceites)
        and all(r.get("ok") for r in resultados.values())
        and len(salvos) == 2
        and all((destino / s).read_bytes() in conteudos for s in salvos)
    )
    print(f"9) partes iguais no lote: {'OK' if ok else 'FALHOU'} {sorted(salvos)}")
    falhas += 0 if ok else 1
    writer.close()

    # ---------------------------------------------------------- 10) hash vazio
    peer, writer = await conectar()
    oid = 10001
    await peer.send_json(
        files.MSG_FILE_OFFER,
        {
            "id": oid, "name": "semhash.bin", "size": 10, "mtime": 0,
            "batch": 10, "index": 0, "total": 1,
        },
    )
    mtype, payload = await asyncio.wait_for(peer.recv(), 10)
    assert mtype == files.MSG_FILE_ACCEPT, hex(mtype)
    peer.writer.write(
        pack(files.MSG_FILE_DATA, struct.pack(">II", oid, 0) + b"0123456789")
    )
    await peer.writer.drain()
    await peer.send_json(files.MSG_FILE_END, {"id": oid, "sha256": ""})
    while True:
        mtype, payload = await asyncio.wait_for(peer.recv(), 10)
        if mtype == files.MSG_FILE_RESULT:
            break
    resultado = json.loads(payload)
    ok = not resultado.get("ok") and "SHA" in str(resultado.get("error", ""))
    print(f"10) hash vazio: {'OK' if ok else 'FALHOU'} {resultado}")
    falhas += 0 if ok else 1
    writer.close()

    # ---------------------------------------------------------- 11) arquivo cresce
    cresce = origem / "cresce.bin"
    _rand_file(cresce, 3 * 1024 * 1024)
    tamanho_ofertado = cresce.stat().st_size
    svc.queue("127.0.0.1", [cresce])
    peer, writer = await conectar()
    mtype, payload = await asyncio.wait_for(peer.recv(), 10)
    assert mtype == files.MSG_FILE_OFFER, hex(mtype)
    oferta = json.loads(payload)
    oid = int(oferta["id"])
    with open(cresce, "ab") as fh:
        fh.write(random.randbytes(1024 * 1024))
    await peer.send_json(files.MSG_FILE_ACCEPT, {"id": oid, "offset": 0})
    recebido = origem / "cresce-recebido.bin"
    await asyncio.wait_for(peer.receive_file(recebido, oid), 30)
    dados = recebido.read_bytes()
    ok = (
        len(dados) == tamanho_ofertado
        and peer.last_sha == hashlib.sha256(dados).hexdigest()
    )
    print(f"11) arquivo cresceu: {'OK' if ok else 'FALHOU'} "
          f"({len(dados)} de {tamanho_ofertado} bytes)")
    falhas += 0 if ok else 1
    writer.close()

    # ---------------------------------------------------------- 12) oferta com invalido no meio
    validos: list[Path] = []
    for i in range(3):
        p = origem / f"loteok{i}.bin"
        _rand_file(p, 100 + i)
        validos.append(p)
    vazio = origem / "vazio.bin"
    vazio.write_bytes(b"")
    ofertas = svc.queue("10.0.0.9", [validos[0], vazio, validos[1], validos[2]])
    ok = (
        len(ofertas) == 3
        and [o.total for o in ofertas] == [3, 3, 3]
        and [o.index for o in ofertas] == [0, 1, 2]
    )
    print(f"12) invalido no meio do lote: {'OK' if ok else 'FALHOU'} "
          f"({len(ofertas)} ofertas)")
    falhas += 0 if ok else 1
    svc.take_pending("10.0.0.9")

    # ---------------------------------------------------------- 13) fila sem lote pela metade
    ip_fila = "10.0.0.10"
    for _ in range(5):
        svc.queue(ip_fila, [validos[0]] * files.MAX_BATCH_FILES)
    pendentes = svc.take_pending(ip_fila)
    por_lote: dict[int, int] = {}
    for oferta in pendentes:
        por_lote[oferta.batch] = por_lote.get(oferta.batch, 0) + 1
    ok = (
        len(pendentes) <= files.MAX_PENDING_OFFERS
        and bool(por_lote)
        and all(v == files.MAX_BATCH_FILES for v in por_lote.values())
    )
    print(f"13) fila limitada sem lote pela metade: {'OK' if ok else 'FALHOU'} "
          f"({len(pendentes)} ofertas, {len(por_lote)} lote(s))")
    falhas += 0 if ok else 1

    # ---------------------------------------------------------- 14) limite de canais
    await asyncio.sleep(0.4)
    presos = []
    for _ in range(files.MAX_FILE_SESSIONS):
        _, w = await conectar()
        presos.append(w)
    extra_reader, extra_writer = await asyncio.open_connection("127.0.0.1", porta)
    recusado = False
    try:
        await asyncio.wait_for(extra_reader.readexactly(1), 5)
    except (asyncio.IncompleteReadError, ConnectionError):
        recusado = True
    extra_writer.close()
    for w in presos:
        w.close()
    ok = recusado
    print(f"14) limite de canais: {'OK' if ok else 'FALHOU'}")
    falhas += 0 if ok else 1
    await asyncio.sleep(0.4)

    # ---------------------------------------------------------- 15) lote interrompido
    # O aparelho aceita e some no meio do envio: o PC nao pode ficar com a
    # barra presa. O lote tem que terminar (batch_done) e o arquivo falhar.
    eventos.clear()
    queda = origem / "queda.bin"
    _rand_file(queda, 8 * 1024 * 1024)
    svc.queue("127.0.0.1", [queda])
    peer, writer = await conectar()
    mtype, payload = await asyncio.wait_for(peer.recv(), 10)
    assert mtype == files.MSG_FILE_OFFER, hex(mtype)
    oid = int(json.loads(payload)["id"])
    await peer.send_json(files.MSG_FILE_ACCEPT, {"id": oid, "offset": 0})
    while True:
        mtype, _ = await asyncio.wait_for(peer.recv(), 10)
        if mtype == files.MSG_FILE_DATA:
            break
    writer.close()
    limite = time.monotonic() + 20
    while time.monotonic() < limite:
        if any(e.get("kind") == "batch_done" for e in eventos):
            break
        await asyncio.sleep(0.05)
    tipos = [e.get("kind") for e in eventos]
    ok = "batch_done" in tipos and "failed" in tipos
    print(f"15) lote interrompido termina: {'OK' if ok else 'FALHOU'} {tipos}")
    falhas += 0 if ok else 1
    await asyncio.sleep(0.2)

    # ---------------------------------------------------------- 16) recusa
    # Quando o celular recusa, o PC precisa receber um "failed": sem isso a
    # barra fica presa em "oferecidos; aceite no celular".
    eventos.clear()
    recusado_arq = origem / "recusado.bin"
    _rand_file(recusado_arq, 4096)
    svc.queue("127.0.0.1", [recusado_arq])
    peer, writer = await conectar()
    mtype, payload = await asyncio.wait_for(peer.recv(), 10)
    assert mtype == files.MSG_FILE_OFFER, hex(mtype)
    oid = int(json.loads(payload)["id"])
    await peer.send_json(
        files.MSG_FILE_ACCEPT,
        {"id": oid, "offset": -1, "error": "recusado pelo celular"},
    )
    limite = time.monotonic() + 20
    while time.monotonic() < limite:
        if any(
            e.get("kind") == "batch_done" and int(e.get("count", 0)) > 0
            for e in eventos
        ):
            break
        await asyncio.sleep(0.05)
    falhas_lote = [
        e for e in eventos
        if e.get("kind") == "failed" and e.get("name") == recusado_arq.name
    ]
    tipos = [
        e.get("kind") for e in eventos
        if int(e.get("count", -1) or 0) != 0
    ]
    ok = (
        tipos[-1:] == ["batch_done"]
        and len(falhas_lote) == 1
        and "recusado" in str(falhas_lote[0].get("error", ""))
    )
    print(f"16) recusa avisa o PC: {'OK' if ok else 'FALHOU'} {tipos}")
    falhas += 0 if ok else 1
    writer.close()

    # ---------------------------------------------------------- 17) expiracao
    # Oferta sem resposta tambem nao pode deixar a barra presa.
    eventos.clear()
    ttl_original = files.OFFER_TTL
    files.OFFER_TTL = 0.3
    expirado = origem / "expirado.bin"
    _rand_file(expirado, 4096)
    try:
        svc.queue("127.0.0.1", [expirado])
        peer, writer = await conectar()
        mtype, payload = await asyncio.wait_for(peer.recv(), 10)
        assert mtype == files.MSG_FILE_OFFER, hex(mtype)
        oid = int(json.loads(payload)["id"])
        cancelado = False
        limite = time.monotonic() + 20
        while time.monotonic() < limite:
            try:
                mtype, payload = await asyncio.wait_for(peer.recv(), 0.2)
            except asyncio.TimeoutError:
                mtype, payload = -1, b""
            if mtype == files.MSG_FILE_CANCEL:
                cancelado = int(json.loads(payload)["id"]) == oid
            # Ignora o batch_done atrasado do canal anterior (count 0).
            if any(
                e.get("kind") == "batch_done" and int(e.get("count", 0)) > 0
                for e in eventos
            ):
                break
        falhas_lote = [
            e for e in eventos
            if e.get("kind") == "failed" and e.get("name") == expirado.name
        ]
        tipos = [
            e.get("kind") for e in eventos
            if int(e.get("count", -1) or 0) != 0
        ]
        ok = (
            cancelado
            and tipos[-1:] == ["batch_done"]
            and len(falhas_lote) == 1
            and "expirou" in str(falhas_lote[0].get("error", ""))
        )
        print(f"17) expiracao avisa o PC: {'OK' if ok else 'FALHOU'} {tipos}")
        falhas += 0 if ok else 1
        writer.close()
    finally:
        files.OFFER_TTL = ttl_original
    await asyncio.sleep(0.2)

    # ---------------------------------------------------------- 18) pastas
    album = origem / "Album"
    (album / "2026" / "sub").mkdir(parents=True)
    (album / "raiz.txt").write_bytes(b"raiz")
    (album / "2026" / "foto.jpg").write_bytes(b"foto")
    (album / "2026" / "sub" / "nota.txt").write_bytes(b"nota")
    ofertas_pasta = svc.queue("10.0.0.11", [album])
    rels = sorted(o.rel for o in ofertas_pasta)
    ok = rels == [
        "Album/2026/foto.jpg",
        "Album/2026/sub/nota.txt",
        "Album/raiz.txt",
    ]
    print(f"18) pasta preserva a arvore: {'OK' if ok else 'FALHOU'} {rels}")
    falhas += 0 if ok else 1
    svc.take_pending("10.0.0.11")

    # ---------------------------------------------------------- 19) caminho relativo
    casos_rel = {
        "../fora.txt": None,
        "C:/Windows/x.txt": None,
        "Fotos/../../x.txt": None,
        "Fotos//x.txt": None,
        "/Fotos/x.txt": None,
        "Fotos\\2026\\foto.jpg": "Fotos/2026/foto.jpg",
    }
    ok = all(files.safe_rel_path(k) == v for k, v in casos_rel.items())
    print(f"19) caminho relativo seguro: {'OK' if ok else 'FALHOU'}")
    falhas += 0 if ok else 1

    # ---------------------------------------------------------- 20) recebe em subpasta
    peer, writer = await conectar()
    oid = 19001
    dados = b"nota dentro de pasta"
    rel = "Recebidas/2026/nota.txt"
    await peer.send_json(
        files.MSG_FILE_OFFER,
        {
            "id": oid, "name": "nota.txt", "rel": rel,
            "size": len(dados), "mtime": 0,
            "batch": 19, "index": 0, "total": 1,
        },
    )
    mtype, payload = await peer.recv()
    assert mtype == files.MSG_FILE_ACCEPT, hex(mtype)
    peer.writer.write(
        pack(files.MSG_FILE_DATA, struct.pack(">II", oid, 0) + dados)
    )
    await peer.send_json(
        files.MSG_FILE_END,
        {"id": oid, "sha256": hashlib.sha256(dados).hexdigest()},
    )
    while True:
        mtype, payload = await peer.recv()
        if mtype == files.MSG_FILE_RESULT:
            break
    resultado = json.loads(payload)
    alvo = destino / rel
    ok = (
        resultado.get("ok")
        and str(resultado.get("saved", "")).replace("\\", "/") == rel
        and alvo.exists()
        and alvo.read_bytes() == dados
    )
    print(f"20) recebe em subpasta: {'OK' if ok else 'FALHOU'} {resultado}")
    falhas += 0 if ok else 1
    writer.close()

    # ---------------------------------------------------------- 21) rel com travessia
    peer, writer = await conectar()
    await peer.send_json(
        files.MSG_FILE_OFFER,
        {
            "id": 21001, "name": "fora.txt", "rel": "../fora.txt",
            "size": 4, "mtime": 0, "batch": 21, "index": 0, "total": 1,
        },
    )
    mtype, payload = await asyncio.wait_for(peer.recv(), 10)
    recusa = json.loads(payload) if mtype == files.MSG_FILE_ACCEPT else {}
    ok = (
        mtype == files.MSG_FILE_ACCEPT
        and int(recusa.get("offset", 0)) < 0
        and "caminho" in str(recusa.get("error", ""))
    )
    print(f"21) rel com travessia recusado: {'OK' if ok else 'FALHOU'} {recusa}")
    falhas += 0 if ok else 1
    writer.close()

    # ---------------------------------------------------------- 22) vazio de app antigo
    # O app novo ignora arquivo vazio; um app antigo ainda pode oferecer um.
    # Antes, o `.part` (aberto so' no primeiro bloco) nunca existia e o lote
    # terminava com "falhou". Agora o PC cria o arquivo vazio e conclui.
    peer, writer = await conectar()
    oid = 22001
    rel_vazio = "Legado/vazio.txt"
    await peer.send_json(
        files.MSG_FILE_OFFER,
        {
            "id": oid, "name": "vazio.txt", "rel": rel_vazio,
            "size": 0, "mtime": 0, "batch": 22, "index": 0, "total": 1,
        },
    )
    mtype, payload = await asyncio.wait_for(peer.recv(), 10)
    aceite = json.loads(payload) if mtype == files.MSG_FILE_ACCEPT else {}
    await peer.send_json(
        files.MSG_FILE_END,
        {"id": oid, "sha256": hashlib.sha256(b"").hexdigest()},
    )
    while True:
        mtype, payload = await peer.recv()
        if mtype == files.MSG_FILE_RESULT:
            break
    resultado = json.loads(payload)
    alvo = destino / rel_vazio
    ok = (
        int(aceite.get("offset", -1)) >= 0
        and resultado.get("ok")
        and alvo.exists()
        and alvo.stat().st_size == 0
    )
    print(f"22) vazio de app antigo: {'OK' if ok else 'FALHOU'} {resultado}")
    falhas += 0 if ok else 1
    writer.close()

    servidor.close()
    await servidor.wait_closed()
    await asyncio.sleep(0.1)
    shutil.rmtree(raiz, ignore_errors=True)

    print()
    print("TUDO OK" if falhas == 0 else f"{falhas} FALHA(S)")
    return 0 if falhas == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
