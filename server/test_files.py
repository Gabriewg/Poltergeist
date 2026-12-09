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
import os
import random
import shutil
import struct
import tempfile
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

    servidor.close()
    await servidor.wait_closed()
    await asyncio.sleep(0.1)
    shutil.rmtree(raiz, ignore_errors=True)

    print()
    print("TUDO OK" if falhas == 0 else f"{falhas} FALHA(S)")
    return 0 if falhas == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
