# SPDX-License-Identifier: AGPL-3.0-or-later
"""Transferencia de arquivos do Poltergeist (canal separado do video).

O video e a entrada continuam na conexao principal. Arquivos usam uma SEGUNDA
conexao TLS na mesma porta, autenticada pelo mesmo CHALLENGE/HELLO, com
`"purpose":"files"` no HELLO. Assim o backlog, o controle de fluxo e o
`drain()` do video nunca sao afetados por uma transferencia.

Protocolo (o mesmo framing do resto do app: [4 bytes tamanho][1 byte tipo]):

  0x19 FILE_READY   JSON {"ok","max","chunk","rate","dir","resume"} (servidor)
  0x20 FILE_OFFER   JSON {"id","name","size","mtime","batch","index","total"}
  0x21 FILE_ACCEPT  JSON {"id","offset"}  offset < 0 = recusado
  0x22 FILE_DATA    binario [id 4B][seq 4B][dados]  (chunks de 64 KiB)
  0x23 FILE_ACK     JSON {"id","received"}  ack cumulativo (janela)
  0x24 FILE_END     JSON {"id","sha256"}
  0x25 FILE_RESULT  JSON {"id","ok","saved","error"}
  0x26 FILE_CANCEL  JSON {"id","reason"}
  0x28 FILES_AVAILABLE JSON {"count","from"}  (conexao de controle, aviso)

Reservados para a navegacao de pastas (v2, opt-in por aparelho em
devices.json -> "allow_browse"):

  0x30 FILE_LIST    JSON {"path"}
  0x31 FILE_LIST_OK JSON {"path","entries":[...]}
  0x32 FILE_GET     JSON {"path"}
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
import shutil
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Callable

logger = logging.getLogger("poltergeist")


def log(*args: object) -> None:
    logger.info(" ".join(str(a) for a in args))

# ------------------------------------------------------------------ constantes

MSG_FILE_READY = 0x19
MSG_FILE_OFFER = 0x20
MSG_FILE_ACCEPT = 0x21
MSG_FILE_DATA = 0x22
MSG_FILE_ACK = 0x23
MSG_FILE_END = 0x24
MSG_FILE_RESULT = 0x25
MSG_FILE_CANCEL = 0x26
MSG_FILES_AVAILABLE = 0x28

MSG_FILE_LIST = 0x30       # reservado (v2)
MSG_FILE_LIST_OK = 0x31    # reservado (v2)
MSG_FILE_GET = 0x32        # reservado (v2)

# Teto por arquivo. O valor vai no READY para o app recusar antes de comecar.
MAX_FILE_SIZE = 4 * 1024**3
# Espaco livre que precisa sobrar no disco de destino alem do proprio arquivo.
MIN_FREE_BYTES = 512 * 1024**2
# 64 KiB equilibra syscalls e latencia; a janela limita o quanto vai em voo.
CHUNK = 64 * 1024
WINDOW = 2 * 1024**2
ACK_EVERY = 512 * 1024
DRAIN_EVERY = 256 * 1024
# Oferta pendente expira se ninguem responder (o app mostra 2 min no dialogo).
OFFER_TTL = 120.0
# Idle: sem mensagem nenhuma. Com transferencia ativa o prazo e' maior.
# 6 min cobre a copia final do .part para o MediaStore no celular (RESULT_TIMEOUT).
IDLE_TIMEOUT = 360.0
TRANSFER_TIMEOUT = 45.0
# Espera pelo RESULT depois do FILE_END: copiar para o destino final (MediaStore)
# pode demorar em arquivos grandes.
RESULT_TIMEOUT = 300.0
# Limites de banda (bytes/s). 0 = sem limite.
RATE_WITH_VIDEO = 4 * 1024**2
RATE_IDLE = 32 * 1024**2
# Partes antigas (.part) sao removidas depois disso.
PART_TTL = 7 * 24 * 3600.0

DEST_DIR_NAME = "Poltergeist"

_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_INVALID_CHARS = set('<>:"/\\|?*')


def pack_msg(mtype: int, payload: bytes = b"") -> bytes:
    return struct.pack(">I", len(payload) + 1) + bytes((mtype,)) + payload


async def read_msg(
    reader: asyncio.StreamReader, max_size: int = CHUNK + 64
) -> tuple[int, bytes]:
    header = await reader.readexactly(4)
    (size,) = struct.unpack(">I", header)
    if size < 1 or size > max_size:
        raise ValueError(f"tamanho de mensagem invalido: {size}")
    body = await reader.readexactly(size)
    return body[0], body[1:]


# ------------------------------------------------------------------ sanitizacao


def safe_filename(raw: object, limit: int = 120) -> str | None:
    """Nome de arquivo seguro: so' o basename, sem escapes nem nomes do Windows.

    Devolve None quando nao sobra nada aproveitavel (o chamador recusa).
    """
    if not isinstance(raw, str):
        return None
    base = raw.replace("\\", "/").split("/")[-1]
    base = "".join(ch for ch in base if ord(ch) >= 32 and ch not in _INVALID_CHARS)
    base = base.strip().rstrip(" .")
    if not base or base in (".", ".."):
        return None
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    if stem.upper() in _WINDOWS_RESERVED:
        stem = stem + "_"
    if len(ext) > 16:
        # Extensao gigante e' sinal de nome malicioso; corta.
        ext = ext[:16]
    max_stem = max(1, limit - (len(ext) + (1 if ext else 0)))
    if len(stem) > max_stem:
        stem = stem[:max_stem]
    name = f"{stem}.{ext}" if ext else stem
    return name or None


def downloads_dir() -> Path:
    """Pasta Downloads real do usuario (respeita redirecionamento do Windows)."""
    if os.name == "nt":
        try:
            import winreg

            chave = (
                r"Software\Microsoft\Windows\CurrentVersion\Explorer"
                r"\User Shell Folders"
            )
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, chave) as reg:
                valor, _tipo = winreg.QueryValueEx(
                    reg, "{374DE290-123F-4565-9164-39C4925E467B}"
                )
            caminho = Path(os.path.expandvars(str(valor)))
            if caminho.is_dir():
                return caminho
        except (OSError, ValueError):
            pass
    return Path.home() / "Downloads"


def destination_dir() -> Path:
    pasta = downloads_dir() / DEST_DIR_NAME
    try:
        pasta.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return pasta


def free_bytes(path: Path) -> int:
    try:
        return int(shutil.disk_usage(str(path)).free)
    except OSError:
        return 0


def _unique_dest(dest_dir: Path, name: str) -> Path:
    """Evita sobrescrever: 'arquivo (1).ext', 'arquivo (2).ext'..."""
    destino = dest_dir / name
    if not destino.exists():
        return destino
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    for i in range(1, 1000):
        candidato = dest_dir / (f"{stem} ({i}).{ext}" if ext else f"{stem} ({i})")
        if not candidato.exists():
            return candidato
    return dest_dir / (f"{stem}-{secrets.token_hex(4)}.{ext}" if ext else f"{stem}-{secrets.token_hex(4)}")


def part_path(dest_dir: Path, name: str, size: int, mtime: int) -> Path:
    """Nome deterministico do .part: identifica nome+tamanho+mtime para retomar."""
    chave = hashlib.sha256(name.encode("utf-8", "replace")).hexdigest()[:16]
    return dest_dir / f".poltergeist-{chave}-{int(size)}-{int(mtime)}.part"


def cleanup_parts(dest_dir: Path, max_age: float = PART_TTL) -> int:
    """Apaga .part orfaos (transferencia abandonada ha muito tempo)."""
    agora = time.time()
    removidos = 0
    try:
        for item in dest_dir.glob(".poltergeist-*.part"):
            try:
                if agora - item.stat().st_mtime > max_age:
                    item.unlink()
                    removidos += 1
            except OSError:
                pass
    except OSError:
        pass
    return removidos


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            bloco = fh.read(1024 * 1024)
            if not bloco:
                break
            h.update(bloco)
    return h.hexdigest()


# ------------------------------------------------------------------ banda


class TokenBucket:
    """Limite de banda simples; `rate() == 0` significa sem limite."""

    def __init__(self, rate: Callable[[], float]) -> None:
        self._rate = rate
        self._tokens = 0.0
        self._last = time.monotonic()

    async def take(self, size: int) -> None:
        while True:
            taxa = float(self._rate())
            if taxa <= 0:
                return
            agora = time.monotonic()
            # Rajada maxima de 1 segundo; evita media baixa com picos grandes.
            self._tokens = min(taxa, self._tokens + (agora - self._last) * taxa)
            self._last = agora
            if self._tokens >= size:
                self._tokens -= size
                return
            falta = (size - self._tokens) / taxa
            await asyncio.sleep(min(0.25, max(0.005, falta)))


# ------------------------------------------------------------------ preferencias


@dataclass
class FileSettings:
    """Limite de banda escolhido na janela do PC (0 = sem limite)."""

    path: Path
    rate_mbps: float = 4.0

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            valor = float(data.get("rate_mbps", self.rate_mbps))
            self.rate_mbps = max(0.0, min(256.0, valor))
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(
                json.dumps({"v": 1, "rate_mbps": self.rate_mbps}),
                encoding="utf-8",
            )
            os.replace(tmp, self.path)
        except OSError:
            pass


# ------------------------------------------------------------------ ofertas


@dataclass
class Offer:
    id: int
    name: str
    size: int
    mtime: int
    batch: int
    index: int
    total: int
    path: Path | None = None
    created: float = field(default_factory=time.time)

    def json(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "size": self.size,
            "mtime": self.mtime,
            "batch": self.batch,
            "index": self.index,
            "total": self.total,
        }


@dataclass
class Incoming:
    """Recebimento em andamento (grava em .part e so' renomeia no fim)."""

    offer: Offer
    part: Path
    fh: BinaryIO
    hash: "hashlib._Hash"
    received: int
    last_ack: int
    started: float = field(default_factory=time.monotonic)


class FileService:
    """Dono das ofertas pendentes e do limite de banda.

    `video_active()` diz se ha sessao de video agora (o limite padrao sobe
    quando nao ha ninguem controlando o PC). `notify(evento)` entrega eventos a
    janela (fila da interface) e `ask(dados)` pergunta ao usuario do PC.
    """

    def __init__(
        self,
        data_dir: Path,
        *,
        video_active: Callable[[], bool],
        notify: Callable[[dict], None] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.settings = FileSettings(self.data_dir / "files.json")
        self.settings.load()
        self._video_active = video_active
        self.notify = notify
        # So' para testes sem interface: aceita tudo sem perguntar.
        self.auto_accept = False
        self._pending: dict[str, list[Offer]] = {}
        self._answers: dict[int, asyncio.Future] = {}

    # -- configuracao

    @property
    def rate_mbps(self) -> float:
        return self.settings.rate_mbps

    def set_rate_mbps(self, value: float) -> None:
        self.settings.rate_mbps = max(0.0, min(256.0, float(value)))
        self.settings.save()
        self._event({"kind": "rate", "mbps": self.settings.rate_mbps})

    def current_rate(self) -> float:
        """Bytes/s permitidos agora (0 = sem limite)."""
        if self.settings.rate_mbps <= 0:
            return 0.0
        base = self.settings.rate_mbps * 1024 * 1024
        if self._video_active():
            return base
        return max(base, RATE_IDLE)

    def dest_dir(self) -> Path:
        pasta = destination_dir()
        cleanup_parts(pasta)
        return pasta

    # -- eventos para a janela

    def _event(self, evento: dict) -> None:
        if self.notify is None:
            return
        try:
            self.notify(evento)
        except Exception:  # noqa: BLE001
            pass

    # -- ofertas do PC para o celular

    def queue(self, ip: str, paths: list[Path]) -> list[Offer]:
        """Enfileira arquivos para o aparelho `ip`. Devolve as ofertas criadas."""
        lote = secrets.randbits(32)
        ofertas: list[Offer] = []
        total = len(paths)
        for index, caminho in enumerate(paths):
            try:
                caminho = Path(caminho)
                st = caminho.stat()
                if not caminho.is_file() or st.st_size <= 0:
                    continue
                if st.st_size > MAX_FILE_SIZE:
                    self._event(
                        {
                            "kind": "error",
                            "error": f"{caminho.name}: maior que o limite de 4 GB",
                        }
                    )
                    continue
                nome = safe_filename(caminho.name)
                if nome is None:
                    continue
            except OSError as exc:
                self._event({"kind": "error", "error": f"{caminho.name}: {exc}"})
                continue
            ofertas.append(
                Offer(
                    id=self._new_id(),
                    name=nome,
                    size=int(st.st_size),
                    mtime=int(st.st_mtime),
                    batch=lote,
                    index=index,
                    total=total,
                    path=caminho,
                )
            )
        if ofertas:
            self._prune()
            self._pending.setdefault(ip, []).extend(ofertas)
        return ofertas

    def pending_count(self, ip: str) -> int:
        self._prune()
        return len(self._pending.get(ip, ()))

    def take_pending(self, ip: str) -> list[Offer]:
        self._prune()
        return self._pending.pop(ip, [])

    def _new_id(self) -> int:
        usados = {o.id for lista in self._pending.values() for o in lista}
        while True:
            novo = secrets.randbits(31)
            if novo and novo not in usados and novo not in self._answers:
                return novo

    def _prune(self) -> None:
        agora = time.time()
        for ip in list(self._pending):
            restantes = [
                o for o in self._pending[ip] if agora - o.created < OFFER_TTL
            ]
            if len(restantes) != len(self._pending[ip]):
                log(
                    f"ofertas de arquivo expiradas para {ip}: "
                    f"{len(self._pending[ip]) - len(restantes)}"
                )
            if restantes:
                self._pending[ip] = restantes
            else:
                del self._pending[ip]

    # -- pergunta ao usuario do PC (recebimento)

    def question(self, dados: dict) -> "asyncio.Future[bool]":
        loop = asyncio.get_running_loop()
        futuro: asyncio.Future = loop.create_future()
        if self.auto_accept:
            futuro.set_result(True)
            return futuro
        req = secrets.randbits(31)
        dados = dict(dados)
        dados["req"] = req
        self._answers[req] = futuro
        self._event({"kind": "offer", **dados})
        return futuro

    def answer(self, req: int, accepted: bool) -> None:
        futuro = self._answers.pop(int(req), None)
        if futuro is not None and not futuro.done():
            futuro.set_result(bool(accepted))

    def forget(self, futuro: "asyncio.Future") -> None:
        """Esquece uma pergunta que expirou/cancelou (evita futuro orfao)."""
        for req, fut in list(self._answers.items()):
            if fut is futuro:
                self._answers.pop(req, None)
                return

    # -- sessao de arquivos

    async def serve(self, conn, ip: str, device: str) -> None:
        sessao = _Session(self, conn, ip, device)
        await sessao.run()


# ------------------------------------------------------------------ sessao


class _Session:
    def __init__(self, svc: FileService, conn, ip: str, device: str) -> None:
        self.svc = svc
        self.conn = conn
        self.ip = ip
        self.device = device or "celular"

        self.bucket = TokenBucket(svc.current_rate)
        self.incoming: dict[int, Incoming] = {}
        self.batches: dict[int, list[Offer]] = {}
        self.expect: dict[int, Offer] = {}
        self.accepts: dict[int, int] = {}
        self.results: dict[int, asyncio.Future] = {}
        self.cancelled: set[int] = set()

        self.sent = 0
        self.acked = 0
        self.window_ev = asyncio.Event()
        self.answered = asyncio.Event()
        self.out_task: asyncio.Task | None = None
        self.bytes_out = 0
        self.bytes_in = 0
        self.last_report = 0.0
        self.active = False
        # Esperando o RESULT final do app (que pode copiar o arquivo para o
        # MediaStore antes de responder): o canal fica sem mensagens nesse meio.
        self.result_pending = False

    # -- loop principal

    async def run(self) -> None:
        dest = self.svc.dest_dir()
        await self.conn.send_json(
            MSG_FILE_READY,
            {
                "ok": True,
                "v": 1,
                "max": MAX_FILE_SIZE,
                "chunk": CHUNK,
                "rate": int(self.svc.current_rate()),
                "dir": f"{dest.parent.name}\\{dest.name}",
                "resume": True,
            },
        )
        log(f"canal de arquivos aberto: {self.device} ({self.ip})")

        pendentes = self.svc.take_pending(self.ip)
        if pendentes:
            if self.out_task is None or self.out_task.done():
                self.out_task = asyncio.create_task(self._send_batch(pendentes))
        try:
            while True:
                if self.result_pending:
                    limite = RESULT_TIMEOUT + 10
                elif self.active:
                    limite = TRANSFER_TIMEOUT
                else:
                    limite = IDLE_TIMEOUT
                try:
                    mtype, payload = await asyncio.wait_for(
                        read_msg(self.conn.reader, CHUNK + 64), timeout=limite
                    )
                except asyncio.TimeoutError:
                    log(f"canal de arquivos ocioso encerrado ({self.device})")
                    break
                await self._dispatch(mtype, payload)
        except asyncio.IncompleteReadError:
            pass
        except (ConnectionError, OSError):
            pass
        except ValueError as exc:
            log(f"canal de arquivos encerrado: {exc}")
        finally:
            await self._cleanup()

    async def _cleanup(self) -> None:
        if self.out_task is not None:
            self.out_task.cancel()
            try:
                await self.out_task
            except BaseException:
                pass
        for inc in list(self.incoming.values()):
            try:
                await asyncio.to_thread(inc.fh.close)
            except Exception:  # noqa: BLE001
                pass
        self.incoming.clear()
        log(
            f"canal de arquivos fechado ({self.device}): "
            f"{self.bytes_in / (1024 * 1024):.1f} MB recebidos, "
            f"{self.bytes_out / (1024 * 1024):.1f} MB enviados"
        )

    async def _dispatch(self, mtype: int, payload: bytes) -> None:
        if mtype == MSG_FILE_OFFER:
            await self._on_offer(payload)
        elif mtype == MSG_FILE_DATA:
            await self._on_data(payload)
        elif mtype == MSG_FILE_ACK:
            self._on_ack(payload)
        elif mtype == MSG_FILE_ACCEPT:
            self._on_accept(payload)
        elif mtype == MSG_FILE_END:
            await self._on_end(payload)
        elif mtype == MSG_FILE_RESULT:
            self._on_result(payload)
        elif mtype == MSG_FILE_CANCEL:
            await self._on_cancel(payload)
        else:
            log(f"arquivo: mensagem ignorada 0x{mtype:02x}")

    # -- recebendo (celular -> PC)

    async def _on_offer(self, payload: bytes) -> None:
        try:
            msg = json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        if not isinstance(msg, dict):
            return
        try:
            oid = int(msg["id"])
            size = int(msg["size"])
            lote = int(msg.get("batch", oid))
            index = int(msg.get("index", 0))
            total = max(1, int(msg.get("total", 1)))
            mtime = int(msg.get("mtime", 0))
        except (KeyError, TypeError, ValueError):
            return
        nome = safe_filename(msg.get("name"))
        if nome is None or size < 0 or oid in self.incoming:
            await self._reject(oid, "nome ou tamanho invalido")
            return
        if size > MAX_FILE_SIZE:
            await self._reject(oid, "maior que o limite de 4 GB")
            return

        oferta = Offer(
            id=oid, name=nome, size=size, mtime=mtime,
            batch=lote, index=index, total=total,
        )
        lista = self.batches.setdefault(lote, [])
        if all(o.id != oid for o in lista):
            lista.append(oferta)
        if len(lista) < total:
            return
        self.batches.pop(lote, None)
        await self._ask_batch(lista)

    async def _ask_batch(self, ofertas: list[Offer]) -> None:
        ofertas.sort(key=lambda o: o.index)
        log(
            f"celular {self.device} quer enviar {len(ofertas)} arquivo(s) "
            f"({sum(o.size for o in ofertas) / (1024 * 1024):.1f} MB)"
        )
        destino = self.svc.dest_dir()
        dados = {
            "device": self.device,
            "ip": self.ip,
            "files": [
                {"name": o.name, "size": o.size} for o in ofertas
            ],
            "total_size": sum(o.size for o in ofertas),
        }
        aceito = False
        motivo = "recusado pelo PC"
        futuro = self.svc.question(dados)
        try:
            aceito = bool(await asyncio.wait_for(futuro, OFFER_TTL))
        except asyncio.TimeoutError:
            aceito = False
            motivo = "a oferta expirou no PC"
            log(f"oferta de {self.device} expirou sem resposta")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log(f"pergunta sobre arquivos falhou: {exc!r}")
            aceito = False
            motivo = "o PC nao conseguiu perguntar"
        finally:
            self.svc.forget(futuro)

        livre = free_bytes(destino)
        for oferta in ofertas:
            if not aceito:
                await self._reject(oferta.id, motivo)
                continue
            parte = part_path(
                destino, oferta.name, oferta.size, oferta.mtime
            )
            try:
                offset = parte.stat().st_size if parte.exists() else 0
            except OSError:
                offset = 0
            if offset > oferta.size:
                offset = 0
            faltam = oferta.size - offset
            if livre < faltam + MIN_FREE_BYTES:
                await self._reject(oferta.id, "espaco livre insuficiente no PC")
                continue
            try:
                modo = "r+b" if offset else "w+b"
                fh = await asyncio.to_thread(open, parte, modo)
                if offset:
                    await asyncio.to_thread(fh.seek, offset)
                    dig = await asyncio.to_thread(_hash_prefix, parte, offset)
                else:
                    dig = hashlib.sha256()
            except OSError as exc:
                await self._reject(oferta.id, f"nao consegui gravar: {exc}")
                continue
            self.incoming[oferta.id] = Incoming(
                offer=oferta, part=parte, fh=fh, hash=dig,
                received=offset, last_ack=offset,
            )
            self.active = True
            await self.conn.send_json(
                MSG_FILE_ACCEPT,
                {
                    "id": oferta.id,
                    "offset": offset,
                    "name": oferta.name,
                    "dir": str(destino),
                },
            )
            if offset:
                log(
                    f"retomando {oferta.name} de {self.device} "
                    f"em {offset / (1024 * 1024):.1f} MB"
                )

    async def _reject(self, oid: int, motivo: str) -> None:
        try:
            await self.conn.send_json(
                MSG_FILE_ACCEPT, {"id": oid, "offset": -1, "error": motivo}
            )
        except (ConnectionError, OSError):
            pass

    async def _on_data(self, payload: bytes) -> None:
        if len(payload) < 8:
            return
        oid, _seq = struct.unpack(">II", payload[:8])
        inc = self.incoming.get(oid)
        if inc is None:
            return
        dados = payload[8:]
        if not dados or inc.received + len(dados) > inc.offer.size:
            return
        # O limite de banda aqui atrasa o ACK e, por consequencia, o emissor.
        await self.bucket.take(len(dados))
        try:
            await asyncio.to_thread(inc.fh.write, dados)
        except OSError as exc:
            await self._fail_incoming(oid, f"erro de escrita: {exc}")
            return
        inc.hash.update(dados)
        inc.received += len(dados)
        self.bytes_in = self.bytes_in + len(dados)
        if (
            inc.received - inc.last_ack >= ACK_EVERY
            or inc.received >= inc.offer.size
        ):
            inc.last_ack = inc.received
            await self.conn.send_json(
                MSG_FILE_ACK, {"id": oid, "received": inc.received}
            )
        self._report(inc.offer, inc.received, "recebendo")

    async def _on_end(self, payload: bytes) -> None:
        try:
            msg = json.loads(payload)
            oid = int(msg["id"])
            esperado = str(msg.get("sha256", ""))
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            return
        inc = self.incoming.get(oid)
        if inc is None:
            return
        self.incoming.pop(oid, None)
        self.active = bool(self.incoming)
        try:
            await asyncio.to_thread(inc.fh.flush)
            await asyncio.to_thread(inc.fh.close)
        except OSError:
            pass

        erro = ""
        if inc.received != inc.offer.size:
            erro = (
                f"tamanho diferente ({inc.received} de {inc.offer.size} bytes)"
            )
        elif esperado and inc.hash.hexdigest() != esperado:
            erro = "SHA-256 nao confere (arquivo corrompido)"

        salvo = ""
        if not erro:
            destino = self.svc.dest_dir()
            try:
                final = _unique_dest(destino, inc.offer.name)
                await asyncio.to_thread(os.replace, inc.part, final)
                salvo = final.name
            except OSError as exc:
                erro = f"nao consegui salvar: {exc}"
        if erro:
            try:
                await asyncio.to_thread(inc.part.unlink)
            except OSError:
                pass

        await self.conn.send_json(
            MSG_FILE_RESULT,
            {"id": oid, "ok": not erro, "saved": salvo, "error": erro},
        )
        if erro:
            log(f"arquivo de {self.device} falhou: {inc.offer.name}: {erro}")
            self._event(
                {"kind": "failed", "name": inc.offer.name, "error": erro}
            )
        else:
            log(
                f"arquivo recebido de {self.device}: {salvo} "
                f"({inc.offer.size / (1024 * 1024):.1f} MB) em "
                f"{self.svc.dest_dir()}"
            )
            self._event(
                {
                    "kind": "saved", "name": salvo, "size": inc.offer.size,
                    "dir": str(self.svc.dest_dir()), "from": self.device,
                }
            )

    async def _fail_incoming(self, oid: int, motivo: str) -> None:
        inc = self.incoming.pop(oid, None)
        if inc is None:
            return
        self.active = bool(self.incoming)
        try:
            await asyncio.to_thread(inc.fh.close)
        except OSError:
            pass
        try:
            await asyncio.to_thread(inc.part.unlink)
        except OSError:
            pass
        self._event({"kind": "failed", "name": inc.offer.name, "error": motivo})
        try:
            await self.conn.send_json(
                MSG_FILE_RESULT,
                {"id": oid, "ok": False, "saved": "", "error": motivo},
            )
        except (ConnectionError, OSError):
            pass

    # -- enviando (PC -> celular)

    async def _send_batch(self, ofertas: list[Offer]) -> None:
        total = len(ofertas)
        # Ofertas podem ter vindo de mais de um `queue()` (lotes distintos); o
        # app agrupa pelo batch, entao unifica tudo num lote so'.
        lote = secrets.randbits(32)
        self.expect = {}
        for i, oferta in enumerate(ofertas):
            oferta.batch = lote
            oferta.index = i
            oferta.total = total
            self.expect[oferta.id] = oferta
            await self.conn.send_json(MSG_FILE_OFFER, oferta.json())
        log(f"oferecendo {total} arquivo(s) para {self.device}")
        try:
            await asyncio.wait_for(self.answered.wait(), OFFER_TTL)
        except asyncio.TimeoutError:
            log(f"oferta para {self.device} expirou sem resposta")
        pendentes = [o for o in ofertas if o.id not in self.accepts]
        for oferta in pendentes:
            self.expect.pop(oferta.id, None)
            # Avisa o app para ele nao ficar esperando dados de uma oferta que
            # ja' expirou (o dialogo pode continuar aberto no celular).
            try:
                await self.conn.send_json(
                    MSG_FILE_CANCEL,
                    {"id": oferta.id, "reason": "oferta expirou"},
                )
            except (ConnectionError, OSError):
                pass

        for oferta in ofertas:
            if oferta.id not in self.expect:
                continue
            offset = self.accepts.pop(oferta.id, -1)
            self.expect.pop(oferta.id, None)
            if offset < 0:
                continue
            try:
                await self._send_one(oferta, offset)
            except asyncio.CancelledError:
                raise
            except (ConnectionError, OSError):
                log(f"envio de {oferta.name} interrompido")
                return
            except Exception as exc:  # noqa: BLE001
                log(f"envio de {oferta.name} falhou: {exc!r}")
                self._event(
                    {"kind": "failed", "name": oferta.name, "error": str(exc)}
                )
        self._event({"kind": "batch_done", "count": total})

    def _on_accept(self, payload: bytes) -> None:
        try:
            msg = json.loads(payload)
            oid = int(msg["id"])
            offset = int(msg.get("offset", -1))
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            return
        if oid not in self.expect:
            return
        erro = str(msg.get("error", ""))
        if offset < 0:
            self.accepts[oid] = -1
            if erro:
                log(f"{self.device} recusou um arquivo: {erro}")
        else:
            oferta = self.expect[oid]
            self.accepts[oid] = max(0, min(offset, oferta.size))
        if len(self.accepts) >= len(self.expect):
            self.answered.set()

    async def _send_one(self, oferta: Offer, offset: int) -> None:
        caminho = oferta.path
        if caminho is None:
            return
        self.sent = offset
        self.acked = offset
        self._report(oferta, offset, "enviando")
        log(
            f"enviando {oferta.name} para {self.device}"
            + (f" (retomando em {offset / (1024 * 1024):.1f} MB)" if offset else "")
        )
        hash_task = asyncio.create_task(asyncio.to_thread(_sha256_file, caminho))
        try:
            with open(caminho, "rb") as fh:
                if offset:
                    fh.seek(offset)
                seq = 0
                ultimo_drain = self.sent
                while True:
                    if oferta.id in self.cancelled:
                        raise ConnectionError("cancelado")
                    await self._wait_window()
                    bloco = await asyncio.to_thread(fh.read, CHUNK)
                    if not bloco:
                        break
                    await self.bucket.take(len(bloco))
                    await self.conn.send(
                        MSG_FILE_DATA,
                        struct.pack(">II", oferta.id, seq) + bloco,
                        drain=False,
                    )
                    seq = (seq + 1) & 0xFFFFFFFF
                    self.sent += len(bloco)
                    self.bytes_out += len(bloco)
                    if self.sent - ultimo_drain >= DRAIN_EVERY:
                        await self.conn.writer.drain()
                        ultimo_drain = self.sent
                    self._report(oferta, self.sent, "enviando")
            sha = await hash_task
            hash_task = None
            await self.conn.writer.drain()
            futuro = self._new_result(oferta.id)
            await self.conn.send_json(
                MSG_FILE_END, {"id": oferta.id, "sha256": sha}
            )
            self.result_pending = True
            try:
                resultado = await self._await_result(oferta.id, futuro)
            finally:
                self.result_pending = False
            if resultado.get("ok"):
                salvo = str(resultado.get("saved", ""))
                log(f"{self.device} salvou {salvo} ({oferta.size} bytes)")
                self._event(
                    {
                        "kind": "sent", "name": oferta.name, "saved": salvo,
                        "size": oferta.size, "to": self.device,
                    }
                )
            else:
                erro = str(resultado.get("error", "falhou"))
                log(f"{self.device} nao salvou {oferta.name}: {erro}")
                self._event(
                    {"kind": "failed", "name": oferta.name, "error": erro}
                )
        finally:
            if hash_task is not None:
                hash_task.cancel()
            self.active = bool(self.incoming)
            self.sent = self.acked = 0

    async def _wait_window(self) -> None:
        while self.sent - self.acked > WINDOW:
            self.window_ev.clear()
            try:
                await asyncio.wait_for(self.window_ev.wait(), 30)
            except asyncio.TimeoutError as exc:
                raise ConnectionError("o aparelho parou de confirmar") from exc

    def _on_ack(self, payload: bytes) -> None:
        try:
            msg = json.loads(payload)
            recebido = int(msg["received"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            return
        if recebido > self.acked:
            self.acked = recebido
            self.window_ev.set()

    def _new_result(self, oid: int) -> asyncio.Future:
        """Registra o futuro ANTES do FILE_END (o RESULT pode chegar antes)."""
        loop = asyncio.get_running_loop()
        futuro: asyncio.Future = loop.create_future()
        self.results[oid] = futuro
        return futuro

    async def _await_result(self, oid: int, futuro: asyncio.Future) -> dict:
        # O app pode levar mais que TRANSFER_TIMEOUT para copiar o arquivo
        # recebido do .part para o MediaStore (arquivos grandes em armazenamento
        # lento). O limite aqui e' so' para nao prender o canal para sempre.
        try:
            return await asyncio.wait_for(futuro, RESULT_TIMEOUT)
        except asyncio.TimeoutError:
            return {"ok": False, "error": "o aparelho nao confirmou o termino"}
        finally:
            self.results.pop(oid, None)

    def _on_result(self, payload: bytes) -> None:
        try:
            msg = json.loads(payload)
            oid = int(msg["id"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            return
        futuro = self.results.get(oid)
        if futuro is not None and not futuro.done():
            futuro.set_result(msg)

    async def _on_cancel(self, payload: bytes) -> None:
        try:
            msg = json.loads(payload)
            oid = int(msg["id"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            return
        self.cancelled.add(oid)
        inc = self.incoming.pop(oid, None)
        if inc is not None:
            self.active = bool(self.incoming)
            try:
                await asyncio.to_thread(inc.fh.close)
            except OSError:
                pass
            try:
                await asyncio.to_thread(inc.part.unlink)
            except OSError:
                pass
        futuro = self.results.get(oid)
        if futuro is not None and not futuro.done():
            futuro.set_result({"ok": False, "error": "cancelado"})
        log(f"transferencia cancelada por {self.device}")

    # -- progresso

    def _report(self, oferta: Offer, enviado: int, fase: str) -> None:
        agora = time.monotonic()
        if agora - self.last_report < 0.25 and enviado < oferta.size:
            return
        self.last_report = agora
        self._event(
            {
                "kind": "progress",
                "phase": fase,
                "name": oferta.name,
                "done": enviado,
                "total": oferta.size,
                "device": self.device,
            }
        )

    def _event(self, evento: dict) -> None:
        self.svc._event(evento)  # noqa: SLF001 - mesmo modulo


def _hash_prefix(path: Path, size: int) -> "hashlib._Hash":
    """Hash dos primeiros `size` bytes do .part (para retomar com conferencia)."""
    h = hashlib.sha256()
    restante = size
    with open(path, "rb") as fh:
        while restante > 0:
            bloco = fh.read(min(1024 * 1024, restante))
            if not bloco:
                break
            h.update(bloco)
            restante -= len(bloco)
    return h
