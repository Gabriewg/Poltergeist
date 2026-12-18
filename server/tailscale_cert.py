# SPDX-License-Identifier: AGPL-3.0-or-later
"""Certificado HTTPS confiavel do Tailscale para o cliente web.

O navegador so' abre `https://...` sem aviso quando o certificado vem de uma
CA publica. O comando `tailscale cert <nome>.ts.net` emite (e renova) um
certificado Let's Encrypt para o nome MagicDNS do proprio PC.

Tudo aqui e' opcional e best-effort:

* localiza o CLI pelos mesmos caminhos do `magicdns`;
* grava o par em `trusted.pem`/`trusted.key` na pasta de dados (chave com
  permissao restrita);
* confere SAN do nome, correspondencia da chave e validade antes de usar, para
  um arquivo velho ou corrompido nunca derrubar o servidor;
* traduz os erros mais comuns (HTTPS Certificates desligado na conta, timeout).

O servidor so' apresenta esse certificado quando o navegador pede o nome
`.ts.net` via SNI (veja `security.build_ssl_context`). O app Android e os
clientes antigos continuam no certificado autoassinado com pinning SPKI, sem
mudar nada para aparelhos ja' pareados.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import magicdns
import security

CERT_FILE = "trusted.pem"
KEY_FILE = "trusted.key"
FETCH_TIMEOUT = 30.0
RENEW_DAYS = 14
ADMIN_DNS_URL = "https://login.tailscale.com/admin/dns"

_NAME_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)


def cert_paths(data_dir: Path) -> tuple[Path, Path]:
    """Caminhos do par confiavel dentro da pasta de dados."""
    base = Path(data_dir)
    return base / CERT_FILE, base / KEY_FILE


def normalize_name(name: object) -> str:
    return str(name or "").strip().lower().rstrip(".")


def valid_name(name: object) -> bool:
    """Aceita somente nomes DNS terminados em `.ts.net` (MagicDNS/Tailscale)."""
    nome = normalize_name(name)
    return len(nome) <= 253 and nome.endswith(".ts.net") and bool(_NAME_RE.match(nome))


def _exe() -> str | None:
    for comando in magicdns.CANDIDATOS:
        if comando.endswith(".exe"):
            if Path(comando).exists():
                return comando
            continue
        caminho = shutil.which(comando)
        if caminho:
            return caminho
    return None


def _run(argv: list[str], timeout: float):
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        argv, capture_output=True, timeout=timeout, check=False, **kwargs
    )


def _output(result) -> str:
    partes: list[str] = []
    for attr in ("stdout", "stderr"):
        valor = getattr(result, attr, b"") or b""
        if isinstance(valor, bytes):
            valor = valor.decode("utf-8", "replace")
        texto = str(valor).strip()
        if texto:
            partes.append(texto)
    return "\n".join(partes).strip()


def explain_error(output: object) -> str:
    """Traduz a saida do `tailscale cert` para uma mensagem util."""
    texto = " ".join(str(output or "").split())
    baixo = texto.lower()
    if "serve is not enabled" in baixo:
        return (
            "O Tailscale Serve nao esta habilitado na sua tailnet. Abra "
            f"{ADMIN_DNS_URL}, ative 'HTTPS Certificates' e tente de novo."
        )
    if "does not support getting tls certs" in baixo or (
        "https" in baixo and ("not enabled" in baixo or "disabled" in baixo)
    ):
        return (
            "Sua conta do Tailscale ainda nao tem certificados HTTPS "
            f"habilitados. Abra {ADMIN_DNS_URL}, ative 'HTTPS Certificates' na "
            "sua tailnet e tente de novo."
        )
    if not texto:
        return (
            "o tailscale nao respondeu; verifique se o Tailscale esta ligado e "
            "logado neste PC."
        )
    return texto[:300]


# ------------------------------------------------------------------ leitura


def _load_cert(cert_path: Path):
    from cryptography import x509

    return x509.load_pem_x509_certificate(Path(cert_path).read_bytes())


def _cert_times(cert) -> tuple[float, float]:
    import datetime as _dt

    antes = getattr(cert, "not_valid_before_utc", None)
    depois = getattr(cert, "not_valid_after_utc", None)
    if antes is None or depois is None:  # cryptography antiga (antes da 42)
        antes = cert.not_valid_before.replace(tzinfo=_dt.timezone.utc)
        depois = cert.not_valid_after.replace(tzinfo=_dt.timezone.utc)
    return antes.timestamp(), depois.timestamp()


def _san_names(cert) -> set[str]:
    from cryptography import x509

    try:
        ext = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
    except x509.ExtensionNotFound:
        return set()
    return {
        normalize_name(nome)
        for nome in ext.value.get_values_for_type(x509.DNSName)
    }


def _key_matches(cert, key_path: Path) -> bool:
    from cryptography.hazmat.primitives import serialization

    chave = serialization.load_pem_private_key(Path(key_path).read_bytes(), password=None)
    publica_cert = cert.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    publica_chave = chave.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return publica_cert == publica_chave


def _usable_cert(
    cert_path: Path,
    key_path: Path,
    name: object,
    *,
    now: float | None = None,
    margin_days: float = 0.0,
):
    """Devolve o certificado se o par for valido para `name`; senao None."""
    nome = normalize_name(name)
    if not valid_name(nome):
        return None
    cert_path = Path(cert_path)
    key_path = Path(key_path)
    if not cert_path.exists() or not key_path.exists():
        return None
    try:
        cert = _load_cert(cert_path)
        if nome not in _san_names(cert):
            return None
        if not _key_matches(cert, key_path):
            return None
        antes, depois = _cert_times(cert)
        agora = time.time() if now is None else float(now)
        if antes > agora + 300:  # tolera pequeno desvio de relogio
            return None
        if depois <= agora + float(margin_days) * 86400:
            return None
        return cert
    except Exception:  # noqa: BLE001 - arquivo ausente/corrompido e' so' "sem cert"
        return None


def is_usable(
    cert_path: Path,
    key_path: Path,
    name: object,
    *,
    now: float | None = None,
) -> bool:
    """True se existe um par valido (SAN do nome, chave correspondente, na validade)."""
    return _usable_cert(cert_path, key_path, name, now=now) is not None


def needs_refresh(
    cert_path: Path,
    key_path: Path,
    name: object,
    *,
    now: float | None = None,
    days: float = RENEW_DAYS,
) -> bool:
    """True quando ja' existe um par na pasta e ele precisa ser renovado.

    Sem arquivos devolve False: o boot nao chama o Tailscale para quem nunca
    ativou o HTTPS confiavel (a ativacao e' manual na janela).
    """
    if not Path(cert_path).exists() or not Path(key_path).exists():
        return False
    return (
        _usable_cert(cert_path, key_path, name, now=now, margin_days=days) is None
    )


def days_left(cert_path: Path, *, now: float | None = None) -> int:
    """Dias restantes do certificado (0 se ausente/invalido)."""
    try:
        cert = _load_cert(Path(cert_path))
        _, depois = _cert_times(cert)
        agora = time.time() if now is None else float(now)
        return max(0, int((depois - agora) // 86400))
    except Exception:  # noqa: BLE001
        return 0


def remove(cert_path: Path, key_path: Path) -> None:
    """Apaga o par confiavel (volta ao certificado autoassinado)."""
    for caminho in (Path(cert_path), Path(key_path)):
        try:
            caminho.unlink()
        except OSError:
            pass


# ------------------------------------------------------------------ emissao


def fetch(
    name: object,
    cert_path: Path,
    key_path: Path,
    *,
    timeout: float = FETCH_TIMEOUT,
    runner=None,
    exe: str | None = None,
) -> tuple[bool, str]:
    """Emite/renova o certificado Let's Encrypt do nome MagicDNS via Tailscale.

    Grava em arquivos temporarios, confere o conteudo e so' entao substitui o
    par real. Devolve `(ok, mensagem_de_erro)`.
    """
    nome = normalize_name(name)
    if not valid_name(nome):
        return False, "nome MagicDNS invalido (esperado algo como pc.tailxxxx.ts.net)"

    binario = exe if exe is not None else _exe()
    if not binario:
        return False, "o CLI do Tailscale nao foi encontrado neste PC"

    cert_path = Path(cert_path)
    key_path = Path(key_path)
    try:
        cert_path.parent.mkdir(parents=True, exist_ok=True)
        key_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"nao consegui preparar a pasta de dados: {exc}"

    tmp_cert = cert_path.with_name(cert_path.name + ".novo")
    tmp_key = key_path.with_name(key_path.name + ".novo")
    remove(tmp_cert, tmp_key)

    comando = [
        binario,
        "cert",
        "--cert-file",
        str(tmp_cert),
        "--key-file",
        str(tmp_key),
        nome,
    ]
    executor = runner or _run
    try:
        resultado = executor(comando, timeout)
    except subprocess.TimeoutExpired:
        remove(tmp_cert, tmp_key)
        return False, "o Tailscale demorou demais para emitir o certificado"
    except OSError as exc:
        remove(tmp_cert, tmp_key)
        return False, f"nao consegui chamar o Tailscale: {exc}"
    except Exception as exc:  # noqa: BLE001
        remove(tmp_cert, tmp_key)
        return False, f"falha ao chamar o Tailscale: {exc}"

    if getattr(resultado, "returncode", 1) != 0:
        remove(tmp_cert, tmp_key)
        return False, explain_error(_output(resultado))

    try:
        cert = _load_cert(tmp_cert)
        if nome not in _san_names(cert):
            raise ValueError(f"o certificado nao cobre {nome}")
        if not _key_matches(cert, tmp_key):
            raise ValueError("a chave privada nao corresponde ao certificado")
        _, depois = _cert_times(cert)
        if depois <= time.time():
            raise ValueError("o certificado recebido ja' esta vencido")
        security.restrict_permissions(tmp_key)
        os.replace(tmp_cert, cert_path)
        os.replace(tmp_key, key_path)
    except Exception as exc:  # noqa: BLE001
        remove(tmp_cert, tmp_key)
        return False, f"o certificado recebido e' invalido: {exc}"
    return True, ""


def prepare(
    data_dir: Path,
    *,
    name: str | None = None,
    timeout: float = 15.0,
    runner=None,
    exe: str | None = None,
) -> str:
    """Nome MagicDNS com certificado confiavel utilizavel, ou "".

    Renova so' quando ja' existe um par na pasta e ele esta vencendo/vencido.
    Se a renovacao falhar, um certificado ainda valido continua valendo.
    """
    if name is None:
        name = magicdns.detect()
    nome = normalize_name(name)
    if not valid_name(nome):
        return ""
    cert_path, key_path = cert_paths(data_dir)
    if needs_refresh(cert_path, key_path, nome):
        fetch(nome, cert_path, key_path, timeout=timeout, runner=runner, exe=exe)
    return nome if is_usable(cert_path, key_path, nome) else ""
