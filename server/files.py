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
import hmac
import json
import logging
import os
import secrets
import shutil
import stat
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
# Teto de arquivos por lote. 5000 cobre pastas grandes (uma pasta de fotos,
# por exemplo). Os `.part` sao abertos so' quando o arquivo comeca a chegar,
# entao o limite nao vira 5000 handles abertos ao mesmo tempo.
MAX_BATCH_FILES = 5000
# Profundidade/limite do caminho relativo vindo de uma pasta. Evita caminhos
# absurdos e ataques com muitos niveis (mesmo ja' rejeitando "..").
MAX_REL_DEPTH = 24
MAX_REL_LEN = 1024
# Lotes incompletos (cliente sumiu no meio da lista) ficam limitados e expiram.
MAX_PENDING_BATCHES = 8
# Canais de arquivos simultaneos (um por aparelho; o app usa um so').
MAX_FILE_SESSIONS = 4
# Ofertas PC -> celular esperando o proximo canal.
MAX_PENDING_OFFERS = MAX_BATCH_FILES * 3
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
# Controles invisiveis usados para disfarcar extensao (ex.: foto<RLO>gnp.exe).
_BIDI_CONTROLS = {
    "\u200e", "\u200f", "\u202a", "\u202b", "\u202c", "\u202d", "\u202e",
    "\u2066", "\u2067", "\u2068", "\u2069", "\ufeff",
}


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
    base = "".join(
        ch for ch in base
        if ord(ch) >= 32 and ch not in _INVALID_CHARS and ch not in _BIDI_CONTROLS
    )
    base = base.strip().rstrip(" .")
    if not base or base in (".", ".."):
        return None
    # Nomes internos de transferencia (.part) nunca podem vir do outro lado.
    if base.lower().startswith(".poltergeist-"):
        return None
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    # O Windows reserva CON, NUL... mesmo com extensao (CON.txt, CON.a.b).
    partes = stem.split(".")
    if partes[0].upper() in _WINDOWS_RESERVED:
        partes[0] = partes[0] + "_"
        stem = ".".join(partes)
    if len(ext) > 16:
        # Extensao gigante e' sinal de nome malicioso; corta.
        ext = ext[:16]
    max_stem = max(1, limit - (len(ext) + (1 if ext else 0)))
    if len(stem) > max_stem:
        stem = stem[:max_stem]
    name = f"{stem}.{ext}" if ext else stem
    return name or None


def safe_rel_path(raw: object, limit: int = 120) -> str | None:
    """Caminho relativo seguro (pasta/arquivo), com '/' como separador.

    Rejeita travessia (".."), caminho absoluto, unidade do Windows e segmentos
    vazios. Cada segmento passa pelo mesmo `safe_filename` usado nos arquivos.
    """
    if not isinstance(raw, str):
        return None
    texto = raw.replace("\\", "/")
    if texto.startswith("/"):
        return None
    texto = texto.strip("/")
    if not texto or len(texto) > MAX_REL_LEN:
        return None
    partes: list[str] = []
    for segmento in texto.split("/"):
        if segmento in ("", ".", "..") or ":" in segmento:
            return None
        nome = safe_filename(segmento, limit=limit)
        if nome is None:
            return None
        partes.append(nome)
    if not partes or len(partes) > MAX_REL_DEPTH:
        return None
    return "/".join(partes)


def _unique_rel(rel: str, usados: set[str]) -> str:
    """Evita dois arquivos com o mesmo caminho relativo (renomeia o ultimo)."""
    if rel not in usados:
        usados.add(rel)
        return rel
    pasta, _, nome = rel.rpartition("/")
    stem, dot, ext = nome.rpartition(".")
    if not dot:
        stem, ext = nome, ""
    for i in range(1, 1000):
        candidato_nome = f"{stem} ({i}).{ext}" if ext else f"{stem} ({i})"
        candidato = f"{pasta}/{candidato_nome}" if pasta else candidato_nome
        if candidato not in usados:
            usados.add(candidato)
            return candidato
    return rel


def _clean_label(raw: object, limit: int = 32) -> str:
    """Nome de aparelho seguro para log/mensagem (sem controle nem quebra)."""
    texto = "".join(ch for ch in str(raw or "") if 32 <= ord(ch) < 127)
    return texto.strip()[:limit]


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
    # Caminho relativo (pasta/arquivo) para preservar a arvore nos dois lados.
    # Vazio = comportamento antigo (so' o nome do arquivo).
    rel: str = ""
    path: Path | None = None
    created: float = field(default_factory=time.time)

    def json(self) -> dict:
        dados = {
            "id": self.id,
            "name": self.name,
            "size": self.size,
            "mtime": self.mtime,
            "batch": self.batch,
            "index": self.index,
            "total": self.total,
        }
        if self.rel:
            dados["rel"] = self.rel
        return dados


@dataclass
class Incoming:
    """Recebimento em andamento (grava em .part e so' renomeia no fim).

    O `.part` e' aberto no primeiro FILE_DATA: uma pasta com milhares de
    arquivos nao pode manter milhares de handles abertos de uma vez.
    """

    offer: Offer
    part: Path
    fh: BinaryIO | None
    hash: "hashlib._Hash | None"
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
        self._sessions = 0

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

    @staticmethod
    def _walk_folder(
        raiz: Path, prefixo: str, itens: list[tuple[Path, str]], limite: int
    ) -> bool:
        """Percorre a pasta sem seguir links; True se passou do limite."""
        for dirpath, dirnames, filenames in os.walk(raiz, followlinks=False):
            base = Path(dirpath)
            dirnames[:] = sorted(
                nome for nome in dirnames if not (base / nome).is_symlink()
            )
            for nome in sorted(filenames):
                caminho = base / nome
                try:
                    if caminho.is_symlink() or not caminho.is_file():
                        continue
                    relativo = caminho.relative_to(raiz).as_posix()
                except OSError:
                    continue
                itens.append((caminho, f"{prefixo}/{relativo}"))
                if len(itens) >= limite:
                    return True
        return False

    def queue(self, ip: str, paths: list[Path]) -> list[Offer]:
        """Enfileira arquivos ou pastas (recursivo) para o aparelho `ip`."""
        itens: list[tuple[Path, str]] = []
        truncado = False
        for entrada in paths:
            caminho = Path(entrada)
            try:
                if caminho.is_symlink():
                    self._event(
                        {
                            "kind": "error",
                            "error": f"{caminho.name}: link simbolico ignorado",
                        }
                    )
                    continue
                if caminho.is_dir():
                    raiz = safe_filename(caminho.name)
                    if raiz is None:
                        self._event(
                            {
                                "kind": "error",
                                "error": f"{caminho.name}: nome de pasta invalido",
                            }
                        )
                        continue
                    antes = len(itens)
                    truncado = (
                        self._walk_folder(
                            caminho, raiz, itens, MAX_BATCH_FILES + 1
                        )
                        or truncado
                    )
                    if len(itens) == antes:
                        self._event(
                            {
                                "kind": "error",
                                "error": f"{caminho.name}: pasta vazia",
                            }
                        )
                elif caminho.is_file():
                    itens.append((caminho, caminho.name))
            except OSError as exc:
                self._event({"kind": "error", "error": f"{caminho.name}: {exc}"})

        if truncado or len(itens) > MAX_BATCH_FILES:
            self._event(
                {
                    "kind": "error",
                    "error": (
                        f"no maximo {MAX_BATCH_FILES} arquivos por vez; "
                        f"o restante da pasta foi ignorado"
                    ),
                }
            )
            itens = itens[:MAX_BATCH_FILES]

        lote = secrets.randbits(32)
        # Monta a lista valida ANTES de numerar: se um arquivo for pulado
        # (vazio, >4 GB, nome invalido), o total precisa bater com o que vai
        # ser oferecido, senao o app espera para sempre o arquivo que falta.
        validos: list[tuple[Path, os.stat_result, str, str]] = []
        usados_rel: set[str] = set()
        for caminho, rel_bruto in itens:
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
                rel = safe_rel_path(rel_bruto)
                if rel is None:
                    self._event(
                        {
                            "kind": "error",
                            "error": f"{rel_bruto}: caminho invalido",
                        }
                    )
                    continue
                rel = _unique_rel(rel, usados_rel)
            except OSError as exc:
                self._event({"kind": "error", "error": f"{caminho.name}: {exc}"})
                continue
            validos.append((caminho, st, nome, rel))
        total = len(validos)
        ofertas = [
            Offer(
                id=self._new_id(),
                name=nome,
                size=int(st.st_size),
                mtime=int(st.st_mtime),
                batch=lote,
                index=index,
                total=total,
                rel=rel,
                path=caminho,
            )
            for index, (caminho, st, nome, rel) in enumerate(validos)
        ]
        if ofertas:
            self._prune()
            pendentes = self._pending.setdefault(ip, [])
            pendentes.extend(ofertas)
            if len(pendentes) > MAX_PENDING_OFFERS:
                # Nao deixa a fila crescer sem limite se o celular demorar a
                # voltar. Descarta lotes INTEIROS (do mais antigo): cortar
                # ofertas soltas deixaria um lote incompleto para sempre.
                excesso = len(pendentes) - MAX_PENDING_OFFERS
                removidas = 0
                while pendentes and removidas < excesso:
                    antigo = pendentes[0].batch
                    while pendentes and pendentes[0].batch == antigo:
                        pendentes.pop(0)
                        removidas += 1
                self._event(
                    {
                        "kind": "error",
                        "error": f"{removidas} oferta(s) antigas descartadas",
                    }
                )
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
        if self._sessions >= MAX_FILE_SESSIONS:
            # Protege contra um aparelho (ou app quebrado) abrindo canais sem
            # parar; o app normal usa um canal so'.
            log(
                f"canal de arquivos recusado para {ip}: "
                f"{self._sessions} canais ja' abertos"
            )
            return
        self._sessions += 1
        try:
            sessao = _Session(self, conn, ip, device)
            await sessao.run()
        finally:
            self._sessions -= 1


# ------------------------------------------------------------------ sessao


class _SourceChanged(Exception):
    """O arquivo de origem diminuiu/mudou no meio do envio."""


class _Session:
    def __init__(self, svc: FileService, conn, ip: str, device: str) -> None:
        self.svc = svc
        self.conn = conn
        self.ip = ip
        self.device = _clean_label(device) or "celular"

        self.bucket = TokenBucket(svc.current_rate)
        self.incoming: dict[int, Incoming] = {}
        self.batches: dict[int, list[Offer]] = {}
        self.batch_created: dict[int, float] = {}
        self.batch_totals: dict[int, int] = {}
        self.asked_batches: set[int] = set()
        self.expect: dict[int, Offer] = {}
        self.accepts: dict[int, int] = {}
        self.results: dict[int, asyncio.Future] = {}
        self.cancelled: set[int] = set()
        self.sending: int | None = None
        # Oferta em envio agora (usada para avisar a GUI se o canal cair).
        self.current_offer: Offer | None = None
        self.ask_lock = asyncio.Lock()
        self.ask_tasks: set[asyncio.Task] = set()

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
        # Guarda o que estava em andamento antes de cancelar: se o canal caiu
        # no meio, a janela do PC precisa saber (senao a barra fica presa).
        em_envio = self.current_offer
        recebendo = list(self.incoming.values())
        for task in list(self.ask_tasks):
            task.cancel()
        if self.ask_tasks:
            await asyncio.gather(*self.ask_tasks, return_exceptions=True)
            self.ask_tasks.clear()
        if self.out_task is not None:
            self.out_task.cancel()
            try:
                await self.out_task
            except BaseException:
                pass
        for inc in list(self.incoming.values()):
            if inc.fh is None:
                continue
            try:
                await asyncio.to_thread(inc.fh.close)
            except Exception:  # noqa: BLE001
                pass
        self.incoming.clear()
        if em_envio is not None:
            self._event(
                {
                    "kind": "failed", "name": em_envio.name,
                    "error": "o aparelho desconectou no meio da transferencia",
                    "total": em_envio.total,
                }
            )
        for inc in recebendo:
            self._event(
                {
                    "kind": "failed", "name": inc.offer.name,
                    "error": "o aparelho desconectou no meio da transferencia",
                    "total": inc.offer.total,
                }
            )
        # Fecha o lote na GUI (limpa a barra e mostra os resumos pendentes).
        self._event({"kind": "batch_done", "count": 0})
        log(f"canal de arquivos fechado ({self.device}): "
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
            total = int(msg.get("total", 1))
            mtime = int(msg.get("mtime", 0))
        except (KeyError, TypeError, ValueError):
            return
        if oid <= 0 or size < 0 or size > MAX_FILE_SIZE:
            if oid > 0:
                await self._reject(oid, "nome ou tamanho invalido")
            return
        if not (1 <= total <= MAX_BATCH_FILES) or not (0 <= index < total):
            await self._reject(oid, "lote invalido")
            return
        nome = safe_filename(msg.get("name"))
        if nome is None:
            await self._reject(oid, "nome invalido")
            return
        bruto_rel = msg.get("rel")
        if bruto_rel is None:
            rel = nome
        else:
            rel = safe_rel_path(bruto_rel)
            if rel is None:
                await self._reject(oid, "caminho invalido")
                return

        self._prune_batches()
        if lote in self.asked_batches:
            await self._reject(oid, "lote ja' perguntado")
            return
        if self._offer_in_use(oid):
            await self._reject(oid, "id de arquivo repetido")
            return

        lista = self.batches.get(lote)
        if lista is None:
            if len(self.batches) >= MAX_PENDING_BATCHES:
                await self._reject(oid, "muitos lotes pendentes")
                return
            lista = []
            self.batches[lote] = lista
            self.batch_created[lote] = time.time()
        else:
            total_anterior = self.batch_totals.get(lote)
            if total_anterior is not None and total_anterior != total:
                await self._reject(oid, "lote inconsistente")
                return
        self.batch_totals[lote] = total
        if len(lista) >= total:
            # Ja' temos esse lote completo; oferta extra nao aumenta a lista.
            return

        oferta = Offer(
            id=oid, name=nome, size=size, mtime=mtime,
            batch=lote, index=index, total=total, rel=rel,
        )
        lista.append(oferta)
        if len(lista) < total:
            return
        self.batches.pop(lote, None)
        self.batch_created.pop(lote, None)
        self.batch_totals.pop(lote, None)
        self.asked_batches.add(lote)
        if len(self.asked_batches) > 128:
            self.asked_batches.clear()
        # A pergunta roda em task propria: o loop continua lendo ACKs/RESULTs
        # (uma transferencia PC -> celular em andamento nao pode travar 2 min).
        tarefa = asyncio.create_task(self._run_ask(lista))
        self.ask_tasks.add(tarefa)
        tarefa.add_done_callback(self.ask_tasks.discard)

    def _prune_batches(self) -> None:
        agora = time.time()
        for lote in list(self.batches):
            if agora - self.batch_created.get(lote, agora) > OFFER_TTL:
                lista = self.batches.pop(lote, [])
                self.batch_created.pop(lote, None)
                self.batch_totals.pop(lote, None)
                log(
                    f"lote incompleto de {self.device} expirou "
                    f"({len(lista)} arquivo(s))"
                )

    def _offer_in_use(self, oid: int) -> bool:
        if oid in self.incoming:
            return True
        return any(o.id == oid for lista in self.batches.values() for o in lista)

    async def _run_ask(self, ofertas: list[Offer]) -> None:
        """Pergunta em background; erro inesperado recusa o que nao foi aceito."""
        try:
            await self._ask_batch(ofertas)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log(f"pergunta sobre arquivos falhou: {exc!r}")
            for oferta in ofertas:
                if oferta.id not in self.incoming:
                    await self._reject(
                        oferta.id, "o PC nao conseguiu perguntar"
                    )

    @staticmethod
    def _part_for(
        alvo_dir: Path, oferta: Offer, usados: set[Path]
    ) -> Path | None:
        """Parte determinstica; nomes iguais no mesmo lote ganham sufixo."""
        base = part_path(alvo_dir, oferta.name, oferta.size, oferta.mtime)
        if base not in usados:
            usados.add(base)
            return base
        for i in range(2, 1000):
            candidato = base.with_name(f"{base.stem}-{i}{base.suffix}")
            if candidato not in usados:
                usados.add(candidato)
                return candidato
        return None

    async def _ask_batch(self, ofertas: list[Offer]) -> None:
        ofertas = [o for o in ofertas if 0 <= o.size <= MAX_FILE_SIZE]
        ofertas = ofertas[:MAX_BATCH_FILES]
        if not ofertas:
            return
        ofertas.sort(key=lambda o: o.index)
        # Serializa perguntas/aceites de lotes diferentes sem parar a leitura.
        async with self.ask_lock:
            log(
                f"celular {self.device} quer enviar {len(ofertas)} arquivo(s) "
                f"({sum(o.size for o in ofertas) / (1024 * 1024):.1f} MB)"
            )
            destino = self.svc.dest_dir()
            dados = {
                "device": self.device,
                "ip": self.ip,
                "files": [
                    {"name": o.rel or o.name, "size": o.size, "rel": o.rel}
                    for o in ofertas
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
            usados: set[Path] = set()
            # Espaco ja' reservado pelo lote (bytes que ainda vao ser escritos)
            # e o maior arquivo (a copia final ocupa o dobro por um instante).
            reservado = 0
            maior = 0
            for oferta in ofertas:
                if not aceito:
                    await self._reject(oferta.id, motivo)
                    continue
                # Cada arquivo da pasta vai para a sua subpasta (rel ja' veio
                # sanitizado em _on_offer; ".." e caminho absoluto sao recusados).
                alvo_dir = destino / Path(oferta.rel or oferta.name).parent
                try:
                    await asyncio.to_thread(
                        alvo_dir.mkdir, parents=True, exist_ok=True
                    )
                except OSError as exc:
                    await self._reject(
                        oferta.id, f"nao consegui criar a pasta: {exc}"
                    )
                    continue
                parte = self._part_for(alvo_dir, oferta, usados)
                if parte is None:
                    await self._reject(
                        oferta.id, "arquivo duplicado no lote"
                    )
                    continue
                try:
                    offset = parte.stat().st_size if parte.exists() else 0
                except OSError:
                    offset = 0
                if offset > oferta.size:
                    offset = 0
                falta = oferta.size - offset
                necessidade = (
                    reservado + falta
                    + max(maior, oferta.size) + MIN_FREE_BYTES
                )
                if livre < necessidade:
                    await self._reject(
                        oferta.id, "espaco livre insuficiente no PC"
                    )
                    continue
                self.incoming[oferta.id] = Incoming(
                    offer=oferta, part=parte, fh=None, hash=None,
                    received=offset, last_ack=offset,
                )
                reservado += falta
                maior = max(maior, oferta.size)
                self.active = True
                await self.conn.send_json(
                    MSG_FILE_ACCEPT,
                    {
                        "id": oferta.id,
                        "offset": offset,
                        "name": oferta.rel or oferta.name,
                        "rel": oferta.rel,
                        "dir": str(alvo_dir),
                    },
                )
                if offset:
                    log(
                        f"retomando {oferta.rel or oferta.name} de {self.device} "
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
        if inc.fh is None or inc.hash is None:
            # Abre o .part so' agora (primeiro bloco do arquivo). Uma pasta com
            # milhares de arquivos nao pode abrir todos os handles de uma vez.
            try:
                if inc.received:
                    fh = await asyncio.to_thread(open, inc.part, "r+b")
                    await asyncio.to_thread(fh.seek, inc.received)
                    dig = await asyncio.to_thread(
                        _hash_prefix, inc.part, inc.received
                    )
                else:
                    fh = await asyncio.to_thread(open, inc.part, "w+b")
                    dig = hashlib.sha256()
            except OSError as exc:
                await self._fail_incoming(oid, f"erro de escrita: {exc}")
                return
            inc.fh = fh
            inc.hash = dig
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
            esperado = str(msg.get("sha256", "")).strip().lower()
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            return
        inc = self.incoming.get(oid)
        if inc is None:
            return
        self.incoming.pop(oid, None)
        self.active = bool(self.incoming)
        try:
            if inc.fh is not None:
                await asyncio.to_thread(inc.fh.flush)
                await asyncio.to_thread(inc.fh.close)
        except OSError:
            pass

        erro = ""
        # Hash vazio nao pode pular a conferencia: seria a porta para salvar um
        # arquivo corrompido como se estivesse tudo bem.
        digest = (
            inc.hash.hexdigest()
            if inc.hash is not None
            else hashlib.sha256().hexdigest()
        )
        if len(esperado) != 64 or any(
            ch not in "0123456789abcdef" for ch in esperado
        ):
            erro = "SHA-256 ausente ou invalido"
        elif inc.received != inc.offer.size:
            erro = (
                f"tamanho diferente ({inc.received} de {inc.offer.size} bytes)"
            )
        elif not hmac.compare_digest(digest, esperado):
            erro = "SHA-256 nao confere (arquivo corrompido)"

        salvo = ""
        destino = self.svc.dest_dir()
        alvo_dir = destino / Path(inc.offer.rel or inc.offer.name).parent
        guardar_parte = False
        if not erro:
            try:
                await asyncio.to_thread(
                    alvo_dir.mkdir, parents=True, exist_ok=True
                )
                # App antigo ainda pode oferecer arquivo vazio: o `.part` e'
                # aberto so' no primeiro FILE_DATA, entao nunca existiu. Cria
                # o arquivo vazio para concluir o lote sem "falhou".
                if inc.offer.size == 0:
                    await asyncio.to_thread(inc.part.touch)
                final = _unique_dest(alvo_dir, inc.offer.name)
                await asyncio.to_thread(os.replace, inc.part, final)
                salvo = final.relative_to(destino).as_posix()
            except OSError as exc:
                erro = f"nao consegui salvar: {exc}"
                # Os bytes chegaram intactos; so' o destino falhou. Guardar o
                # `.part` deixa a proxima tentativa concluir sem reenviar.
                guardar_parte = True
        if erro and not guardar_parte:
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
                {
                    "kind": "failed", "name": inc.offer.name, "error": erro,
                    "total": inc.offer.total,
                }
            )
        else:
            log(
                f"arquivo recebido de {self.device}: {salvo} "
                f"({inc.offer.size / (1024 * 1024):.1f} MB) em "
                f"{alvo_dir}"
            )
            self._event(
                {
                    "kind": "saved", "name": salvo, "size": inc.offer.size,
                    "dir": str(alvo_dir), "from": self.device,
                    "rel": inc.offer.rel, "total": inc.offer.total,
                }
            )

    async def _fail_incoming(self, oid: int, motivo: str) -> None:
        inc = self.incoming.pop(oid, None)
        if inc is None:
            return
        self.active = bool(self.incoming)
        if inc.fh is not None:
            try:
                await asyncio.to_thread(inc.fh.flush)
                await asyncio.to_thread(inc.fh.close)
            except OSError:
                pass
        # O `.part` fica: um erro de escrita nao deve jogar fora o que ja'
        # chegou. A proxima tentativa retoma do tamanho real do arquivo.
        self._event(
            {
                "kind": "failed", "name": inc.offer.name, "error": motivo,
                "total": inc.offer.total,
            }
        )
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
            # Sem isso a barra do PC fica presa em "aceite no celular": a
            # oferta morreu sem ninguem responder, entao avisa a janela.
            self._event(
                {
                    "kind": "failed", "name": oferta.name,
                    "error": "oferta expirou sem resposta", "total": total,
                }
            )

        interrompido = False
        for oferta in ofertas:
            if oferta.id not in self.expect:
                continue
            offset = self.accepts.pop(oferta.id, -1)
            self.expect.pop(oferta.id, None)
            if offset < 0:
                # O celular recusou: mesmo caminho da falha, para a barra sair
                # de "aceite no celular" e o resumo sair no fim do lote.
                self._event(
                    {
                        "kind": "failed", "name": oferta.name,
                        "error": "recusado pelo celular", "total": total,
                    }
                )
                continue
            if interrompido:
                # O canal parou de responder: os arquivos que faltavam nunca
                # vao receber dados, entao o app precisa saber para nao ficar
                # com um `.part` aberto esperando para sempre.
                await self._fail_send(oferta, "lote interrompido")
                continue
            try:
                await self._send_one(oferta, offset)
            except asyncio.CancelledError:
                raise
            except (ConnectionError, OSError):
                log(f"envio de {oferta.name} interrompido")
                await self._fail_send(oferta, "a conexao com o aparelho caiu")
                interrompido = True
            except Exception as exc:  # noqa: BLE001
                log(f"envio de {oferta.name} falhou: {exc!r}")
                await self._fail_send(oferta, str(exc))
        # Sempre avisa o fim do lote: e' o que tira a barra do PC e libera a
        # proxima transferencia (inclusive depois de uma falha no meio).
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
        try:
            st = await asyncio.to_thread(os.stat, caminho)
        except OSError as exc:
            await self._fail_send(oferta, f"nao consegui ler: {exc}")
            return
        if not stat.S_ISREG(st.st_mode):
            await self._fail_send(oferta, "a origem nao e' um arquivo regular")
            return
        if st.st_size < oferta.size:
            await self._fail_send(oferta, "o arquivo mudou de tamanho")
            return
        # Nunca envia alem do tamanho combinado na oferta: se o arquivo crescer
        # no meio, o app ficaria com bytes que ele nao pediu (e o hash mudaria).
        limite = oferta.size
        offset = max(0, min(offset, limite))
        self.sending = oferta.id
        self.current_offer = oferta
        self.sent = offset
        self.acked = offset
        self.window_ev.clear()
        self._report(oferta, offset, "enviando")
        log(
            f"enviando {oferta.name} para {self.device}"
            + (f" (retomando em {offset / (1024 * 1024):.1f} MB)" if offset else "")
        )
        try:
            # Hash do prefixo que o app ja' tem + dos bytes enviados agora.
            if offset:
                dig = await asyncio.to_thread(_hash_prefix, caminho, offset)
            else:
                dig = hashlib.sha256()
            with open(caminho, "rb") as fh:
                if offset:
                    fh.seek(offset)
                seq = 0
                ultimo_drain = self.sent
                restante = limite - offset
                while restante > 0:
                    if oferta.id in self.cancelled:
                        raise ConnectionError("cancelado")
                    await self._wait_window()
                    bloco = await asyncio.to_thread(
                        fh.read, min(CHUNK, restante)
                    )
                    if not bloco:
                        raise _SourceChanged("o arquivo diminuiu durante o envio")
                    restante -= len(bloco)
                    dig.update(bloco)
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
            sha = dig.hexdigest()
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
                        "total": oferta.total,
                    }
                )
            else:
                erro = str(resultado.get("error", "falhou"))
                log(f"{self.device} nao salvou {oferta.name}: {erro}")
                self._event(
                    {
                        "kind": "failed", "name": oferta.name, "error": erro,
                        "total": oferta.total,
                    }
                )
        except _SourceChanged as exc:
            await self._fail_send(oferta, str(exc))
        finally:
            self.sending = None
            self.current_offer = None
            self.active = bool(self.incoming)
            self.sent = self.acked = 0

    async def _fail_send(self, oferta: Offer, motivo: str) -> None:
        """Falha em um arquivo sem derrubar o resto do lote."""
        log(f"envio de {oferta.name} falhou: {motivo}")
        try:
            await self.conn.send_json(
                MSG_FILE_CANCEL, {"id": oferta.id, "reason": motivo}
            )
        except (ConnectionError, OSError):
            pass
        self._event(
            {
                "kind": "failed", "name": oferta.name, "error": motivo,
                "total": oferta.total,
            }
        )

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
            oid = msg.get("id")
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            return
        if self.sending is None:
            return
        if oid is not None:
            try:
                if int(oid) != self.sending:
                    return
            except (TypeError, ValueError):
                return
        # O app nao pode inflar o ACK para destravar a janela sem receber nada.
        recebido = max(0, min(recebido, self.sent))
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
        # So' aceita cancelamento de algo que existe nesta sessao; ids
        # aleatorios nao entram no conjunto (que tem teto).
        if oid != self.sending and oid not in self.incoming and oid not in self.expect:
            return
        if oid == self.sending or oid in self.expect:
            self.cancelled.add(oid)
            if len(self.cancelled) > 512:
                vivos = set(self.expect)
                if self.sending is not None:
                    vivos.add(self.sending)
                self.cancelled &= vivos
            if self.expect.pop(oid, None) is not None:
                self.accepts[oid] = -1
                if len(self.accepts) >= len(self.expect):
                    self.answered.set()
        inc = self.incoming.pop(oid, None)
        if inc is not None:
            self.active = bool(self.incoming)
            if inc.fh is not None:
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
