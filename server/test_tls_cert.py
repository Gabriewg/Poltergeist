#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Testes do certificado HTTPS confiavel do Tailscale (Let's Encrypt).

Nao chamam o Tailscale de verdade: o CLI e' simulado. Cobrem a validacao do
nome, leitura/validade do par, emissao com arquivos temporarios, erros da
conta, renovacao no boot e a troca de certificado por SNI no TLS (navegador
recebe o certificado confiavel; app/IP continua no autoassinado).

Uso:  .venv\\Scripts\\python.exe test_tls_cert.py
"""

from __future__ import annotations

import asyncio
import datetime
import ssl
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

import magicdns
import security
import tailscale_cert

falhas = 0
NOME = "pc.tail1234.ts.net"


def check(nome: str, ok: bool) -> None:
    global falhas
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}")
    falhas += 0 if ok else 1


def make_cert(
    cert_path: Path,
    key_path: Path,
    names: list[str] | tuple[str, ...] = (NOME,),
    *,
    days: float = 90,
) -> None:
    """Gera um certificado ECDSA P-256 autoassinado com SAN nos nomes dados."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    agora = datetime.datetime.now(datetime.timezone.utc)
    fim = agora + datetime.timedelta(days=days)
    inicio = min(agora - datetime.timedelta(hours=1), fim - datetime.timedelta(hours=1))
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(inicio)
        .not_valid_after(fim)
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(n) for n in names]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.parent.mkdir(parents=True, exist_ok=True)
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )


class FakeResult:
    def __init__(self, returncode: int = 0, stdout: bytes = b"", stderr: bytes = b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def fake_runner(names=(NOME,), *, days: float = 90, record=None, fail=None):
    """Simula `tailscale cert`: grava o par nos caminhos passados no argv."""

    def run(argv: list[str], timeout: float):
        if record is not None:
            record.append(list(argv))
        if fail == "timeout":
            raise subprocess.TimeoutExpired(argv, timeout)
        if fail == "oserror":
            raise OSError("sem permissao")
        if isinstance(fail, FakeResult):
            return fail
        cert = Path(argv[argv.index("--cert-file") + 1])
        key = Path(argv[argv.index("--key-file") + 1])
        make_cert(cert, key, list(names), days=days)
        return FakeResult(0)

    return run


def testa_nome() -> None:
    print("1) nome MagicDNS valido")
    check("aceita o nome .ts.net", tailscale_cert.valid_name(NOME))
    check(
        "normaliza maiusculas e ponto final",
        tailscale_cert.normalize_name(" PC.TAIL1234.TS.NET. ") == NOME,
    )
    check("recusa nome sem .ts.net", not tailscale_cert.valid_name("pc.local"))
    check("recusa IP", not tailscale_cert.valid_name("100.79.54.62"))
    check("recusa vazio", not tailscale_cert.valid_name(""))
    check("recusa espaco", not tailscale_cert.valid_name("pc .tail1234.ts.net"))
    check("recusa rotulo gigante", not tailscale_cert.valid_name("a" * 64 + ".ts.net"))
    check("recusa nome longo demais", not tailscale_cert.valid_name("a." * 130 + "ts.net"))
    check("recusa None", not tailscale_cert.valid_name(None))


def testa_erros() -> None:
    print("2) traducao dos erros do Tailscale")
    conta = tailscale_cert.explain_error(
        "500 Internal Server Error: your Tailscale account does not support "
        "getting TLS certs"
    )
    check("conta sem HTTPS explica onde ativar", "HTTPS Certificates" in conta)
    check("conta sem HTTPS aponta o painel", tailscale_cert.ADMIN_DNS_URL in conta)
    serve = tailscale_cert.explain_error("Serve is not enabled on your tailnet.")
    check("Serve desligado explica onde ativar", tailscale_cert.ADMIN_DNS_URL in serve)
    vazio = tailscale_cert.explain_error("")
    check("saida vazia vira mensagem util", "tailscale" in vazio.lower())
    outro = tailscale_cert.explain_error("  algum erro\nqualquer  ")
    check("outro erro e' preservado", outro == "algum erro qualquer")
    check("erro gigante e' limitado", len(tailscale_cert.explain_error("x" * 900)) <= 300)


def testa_par() -> None:
    print("3) validacao do par (SAN, chave e validade)")
    tmp = Path(tempfile.mkdtemp(prefix="tscert-"))
    cert, key = tmp / "trusted.pem", tmp / "trusted.key"

    check("sem arquivos nao e' utilizavel", not tailscale_cert.is_usable(cert, key, NOME))
    check("sem arquivos nao pede renovacao", not tailscale_cert.needs_refresh(cert, key, NOME))

    make_cert(cert, key, days=90)
    check("par valido e' utilizavel", tailscale_cert.is_usable(cert, key, NOME))
    check("par valido nao pede renovacao", not tailscale_cert.needs_refresh(cert, key, NOME))
    check("dias restantes ~90", 88 <= tailscale_cert.days_left(cert) <= 90)
    check("nome maiusculo tambem vale", tailscale_cert.is_usable(cert, key, NOME.upper()))
    check("outro nome nao vale", not tailscale_cert.is_usable(cert, key, "outro.tail1234.ts.net"))

    # Vencendo (5 dias): ainda serve agora, mas pede renovacao.
    make_cert(cert, key, days=5)
    check("par vencendo ainda e' utilizavel", tailscale_cert.is_usable(cert, key, NOME))
    check("par vencendo pede renovacao", tailscale_cert.needs_refresh(cert, key, NOME))
    check("dias restantes ~5", 4 <= tailscale_cert.days_left(cert) <= 5)

    # Vencido.
    make_cert(cert, key, days=-1)
    check("par vencido nao e' utilizavel", not tailscale_cert.is_usable(cert, key, NOME))
    check("par vencido pede renovacao", tailscale_cert.needs_refresh(cert, key, NOME))
    check("dias restantes zerados", tailscale_cert.days_left(cert) == 0)

    # Chave que nao corresponde ao certificado.
    outra_cert, outra_key = tmp / "outra.pem", tmp / "outra.key"
    make_cert(outra_cert, outra_key, days=90)
    make_cert(cert, key, days=90)
    key.write_bytes(outra_key.read_bytes())
    check("chave trocada nao e' aceita", not tailscale_cert.is_usable(cert, key, NOME))
    check("chave trocada pede renovacao", tailscale_cert.needs_refresh(cert, key, NOME))

    # Arquivo corrompido.
    cert.write_text("nao e' certificado", encoding="utf-8")
    check("arquivo corrompido nao e' aceito", not tailscale_cert.is_usable(cert, key, NOME))
    check("corrompido nao derruba o boot", tailscale_cert.needs_refresh(cert, key, NOME))
    check("dias restantes de lixo = 0", tailscale_cert.days_left(cert) == 0)

    tailscale_cert.remove(cert, key)
    check("remove apaga o par", not cert.exists() and not key.exists())
    tailscale_cert.remove(cert, key)  # nao explode sem arquivos


def testa_fetch() -> None:
    print("4) emissao via `tailscale cert`")
    tmp = Path(tempfile.mkdtemp(prefix="tscert-fetch-"))
    cert, key = tmp / "trusted.pem", tmp / "trusted.key"

    chamadas: list[list[str]] = []
    ok, msg = tailscale_cert.fetch(
        NOME, cert, key, runner=fake_runner(record=chamadas), exe="tailscale-fake"
    )
    check("fetch com sucesso", ok and msg == "")
    check("arquivo gravado e utilizavel", tailscale_cert.is_usable(cert, key, NOME))
    check(
        "CLI chamado com `cert` e o nome",
        bool(chamadas) and chamadas[0][1] == "cert" and chamadas[0][-1] == NOME,
    )
    check("sem arquivos temporarios sobrando", not list(tmp.glob("*.novo")))

    chamadas.clear()
    ok, msg = tailscale_cert.fetch(
        NOME, cert, key, runner=fake_runner(record=chamadas), exe="tailscale-fake"
    )
    check("fetch renova por cima", ok and tailscale_cert.is_usable(cert, key, NOME))

    chamadas.clear()
    ok, msg = tailscale_cert.fetch(
        "pc.local", cert, key, runner=fake_runner(record=chamadas), exe="tailscale-fake"
    )
    check("nome invalido e' recusado sem chamar o CLI", not ok and not chamadas)

    ok, msg = tailscale_cert.fetch(
        NOME, cert, key, runner=fake_runner(), exe=""
    )
    check("sem CLI o erro e' claro", not ok and "Tailscale" in msg)

    antes = cert.read_bytes()
    ok, msg = tailscale_cert.fetch(
        NOME, cert, key,
        runner=fake_runner(names=("outro.tail1234.ts.net",)), exe="tailscale-fake",
    )
    check("certificado de outro nome e' recusado", not ok and "nao cobre" in msg)
    check("certificado antigo permanece intacto", cert.read_bytes() == antes)
    check("temporarios limpos no erro", not list(tmp.glob("*.novo")))

    ok, msg = tailscale_cert.fetch(
        NOME, cert, key,
        runner=fake_runner(fail=FakeResult(
            1, stderr=b"500 Internal Server Error: your Tailscale account does not "
                      b"support getting TLS certs",
        )),
        exe="tailscale-fake",
    )
    check("erro da conta vira dica do painel", not ok and "HTTPS Certificates" in msg)

    ok, msg = tailscale_cert.fetch(
        NOME, cert, key, runner=fake_runner(fail="timeout"), exe="tailscale-fake"
    )
    check("timeout vira mensagem amigavel", not ok and "demorou" in msg)

    ok, msg = tailscale_cert.fetch(
        NOME, cert, key, runner=fake_runner(fail="oserror"), exe="tailscale-fake"
    )
    check("erro ao chamar o CLI e' tratado", not ok and "chamar o Tailscale" in msg)

    # Chave que nao combina com o certificado recebido.
    def chave_trocada(argv: list[str], timeout: float):
        cert_tmp = Path(argv[argv.index("--cert-file") + 1])
        key_tmp = Path(argv[argv.index("--key-file") + 1])
        make_cert(cert_tmp, key_tmp, days=90)
        make_cert(tmp / "x.pem", tmp / "x.key", days=90)
        key_tmp.write_bytes((tmp / "x.key").read_bytes())
        return FakeResult(0)

    ok, msg = tailscale_cert.fetch(
        NOME, cert, key, runner=chave_trocada, exe="tailscale-fake"
    )
    check("par inconsistente e' recusado", not ok and "nao corresponde" in msg)


def testa_prepare() -> None:
    print("5) preparo no boot e renovacao")
    tmp = Path(tempfile.mkdtemp(prefix="tscert-prep-"))
    cert, key = tailscale_cert.cert_paths(tmp)

    with mock.patch.object(tailscale_cert, "fetch", side_effect=AssertionError("nao devia chamar")):
        check(
            "sem certificado nao chama o CLI",
            tailscale_cert.prepare(tmp, name=NOME) == "",
        )

    make_cert(cert, key, days=90)
    with mock.patch.object(tailscale_cert, "fetch", side_effect=AssertionError("nao devia chamar")):
        check(
            "certificado valido e' usado sem renovar",
            tailscale_cert.prepare(tmp, name=NOME) == NOME,
        )

    # Vencendo: tenta renovar; sucesso troca o par.
    make_cert(cert, key, days=5)
    chamadas: list[list[str]] = []
    nome = tailscale_cert.prepare(
        tmp, name=NOME, runner=fake_runner(days=90, record=chamadas), exe="tailscale-fake"
    )
    check("vencendo renova no boot", nome == NOME and len(chamadas) == 1)
    check("novo par tem ~90 dias", tailscale_cert.days_left(cert) >= 88)

    # Conta sem suporte: falha na renovacao, mas o par de 5 dias continua valendo.
    make_cert(cert, key, days=5)
    nome = tailscale_cert.prepare(
        tmp, name=NOME,
        runner=fake_runner(fail=FakeResult(1, stderr=b"account does not support getting TLS certs")),
        exe="tailscale-fake",
    )
    check("falha na renovacao mantem certificado ainda valido", nome == NOME)

    # Vencido e falha: cai para o autoassinado ("").
    make_cert(cert, key, days=-1)
    nome = tailscale_cert.prepare(
        tmp, name=NOME, runner=fake_runner(fail=FakeResult(1, stderr=b"erro")), exe="tailscale-fake"
    )
    check("vencido sem renovacao cai para o autoassinado", nome == "")

    check("nome invalido devolve vazio", tailscale_cert.prepare(tmp, name="pc.local") == "")
    with mock.patch.object(tailscale_cert.magicdns, "detect", return_value=""):
        check(
            "sem Tailscale (detect vazio) devolve vazio",
            tailscale_cert.prepare(tmp, name=None) == "",
        )


def testa_host() -> None:
    print("6) estado e endereco do host desktop")
    from desktop.host import ServerHost

    tmp = Path(tempfile.mkdtemp(prefix="tscert-host-"))
    host = ServerHost(tmp, port=9999)
    url_sem = host.web_url()
    check("sem HTTPS confiavel usa o IP da LAN", url_sem == f"https://{host.guess_host()}:9999/")
    check("status inicial inativo", not host.https_status()["active"])

    cert, key = tailscale_cert.cert_paths(tmp)
    make_cert(cert, key, days=90)
    host.dns_name = NOME
    host.trusted_https = True
    check(
        "com HTTPS confiavel usa o nome .ts.net",
        host.web_url() == f"https://{NOME}:9999/",
    )
    status = host.https_status()
    check(
        "status ativo com dias e URL",
        status["active"] and status["days"] >= 88 and status["url"] == f"https://{NOME}:9999/",
    )

    # Ativacao/remocao sem o servidor ligado (o CLI e' simulado).
    remoto = ServerHost(tmp, port=9999)
    with mock.patch.object(magicdns, "detect", return_value=NOME), mock.patch.object(
        tailscale_cert, "fetch",
        side_effect=lambda nome, c, k: (make_cert(c, k, days=90) or True, ""),
    ):
        ok, msg = remoto.enable_trusted_https()
    check("enable_trusted_https grava e ativa", ok and remoto.trusted_https and remoto.https_status()["active"])
    check("aviso de ativacao cita o endereco .ts.net", NOME in msg)
    ok, msg = remoto.disable_trusted_https()
    check(
        "disable_trusted_https remove e volta ao IP",
        ok and not remoto.trusted_https and remoto.web_url() == f"https://{remoto.guess_host()}:9999/",
    )
    check("arquivos confiaveis apagados", not cert.exists() and not key.exists())

    # Sem certificado, mas com Tailscale: a janela ainda oferece ativar.
    remoto.dns_name = NOME
    status = remoto.https_status()
    check("sem certificado mostra o nome e inativo", status["name"] == NOME and not status["active"])
    remoto.dns_name = ""
    with mock.patch.object(magicdns, "detect", return_value=""):
        ok, msg = remoto.enable_trusted_https()
    check("sem Tailscale explica o motivo", not ok and "Tailscale" in msg)


async def _sni_probe(port: int, server_name: str | None, alpn: bool = True):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    if alpn:
        ctx.set_alpn_protocols(["http/1.1"])
    reader, writer = await asyncio.open_connection(
        "127.0.0.1", port, ssl=ctx, server_hostname=server_name
    )
    try:
        sslobj = writer.get_extra_info("ssl_object")
        cert = sslobj.getpeercert(binary_form=True)
        versao = sslobj.version()
        protocolo = sslobj.selected_alpn_protocol()
    finally:
        writer.close()
        await writer.wait_closed()
    from cryptography import x509
    from cryptography.x509.oid import NameOID

    parsed = x509.load_der_x509_certificate(cert)
    cn = parsed.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value
    return cn, versao, protocolo


async def _testa_sni_async() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="tscert-sni-"))
    auto_cert, auto_key = tmp / "cert.pem", tmp / "key.pem"
    make_cert(auto_cert, auto_key, ["Poltergeist"], days=365)
    trust_cert, trust_key = tmp / "trusted.pem", tmp / "trusted.key"
    make_cert(trust_cert, trust_key, [NOME], days=90)

    ctx = security.build_ssl_context(
        auto_cert, auto_key,
        trusted_cert=trust_cert, trusted_key=trust_key, trusted_names=(NOME,),
    )

    async def handle(_reader, writer):
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass

    srv = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=ctx)
    port = srv.sockets[0].getsockname()[1]
    try:
        cn, versao, proto = await _sni_probe(port, NOME)
        check("SNI do nome .ts.net recebe o certificado confiavel", cn == NOME)
        check("handshake confiavel negocia TLS 1.3", versao == "TLSv1.3")
        check("handshake confiavel mantem ALPN http/1.1", proto == "http/1.1")

        cn, _, _ = await _sni_probe(port, "outro.tail1234.ts.net")
        check("outro SNI recebe o certificado autoassinado", cn == "Poltergeist")

        cn, _, _ = await _sni_probe(port, None, alpn=True)
        check("conexao por IP (app) recebe o autoassinado", cn == "Poltergeist")

        cn, _, proto = await _sni_probe(port, NOME, alpn=False)
        check("cliente sem ALPN no nome .ts.net recebe o confiavel", cn == NOME and proto is None)
    finally:
        srv.close()
        await srv.wait_closed()


def testa_sni() -> None:
    print("7) SNI: navegador x app/IP na mesma porta")
    asyncio.run(_testa_sni_async())


def main() -> int:
    print("Testes do certificado HTTPS do Tailscale (Let's Encrypt)")
    testa_nome()
    testa_erros()
    testa_par()
    testa_fetch()
    testa_prepare()
    testa_host()
    testa_sni()
    print()
    if falhas:
        print(f"{falhas} verificacao(oes) falharam")
        return 1
    print("todas as verificacoes passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
