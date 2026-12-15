#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Confere que a versao e' a mesma nos cinco lugares que o release usa.

O `release.yml` compara a tag com `VERSION` (server.py), `FileVersion`/
`ProductVersion` (version_info.txt e service_version_info.txt) e `versionName`
(build.gradle.kts), e monta as notas a partir da secao `## [versao]` do
CHANGELOG. Um deles esquecido so' aparece na hora de taguear, quando o build
ja' falhou; este teste pega antes.

Uso:  .venv\\Scripts\\python.exe test_version.py
"""

from __future__ import annotations

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
FALHAS = 0


def check(nome: str, ok: bool, detalhe: str = "") -> None:
    global FALHAS
    print(f"  [{'OK' if ok else 'FALHOU'}] {nome}" + (f" ({detalhe})" if detalhe else ""))
    FALHAS += 0 if ok else 1


def ler(caminho: Path) -> str:
    return caminho.read_text(encoding="utf-8")


def versao_do_servidor() -> str:
    achado = re.search(r'^VERSION = "([^"]+)"', ler(RAIZ / "server" / "server.py"), re.M)
    return achado.group(1) if achado else ""


def versoes_do_exe() -> tuple[list[str], str]:
    """Recurso de versao do Poltergeist.exe: StringStructs e tupla ffi."""
    texto = ler(RAIZ / "server" / "version_info.txt")
    strings = re.findall(
        r"StringStruct\('(?:FileVersion|ProductVersion)', '([^']+)'\)", texto
    )
    tupla = re.search(r"filevers=\(([^)]+)\)", texto)
    ffi = ".".join(p.strip() for p in tupla.group(1).split(",")[:3]) if tupla else ""
    return strings, ffi


def versao_do_servico() -> tuple[list[str], str]:
    """Recurso de versao do PoltergeistService.exe: StringStructs e tupla ffi."""
    texto = ler(RAIZ / "server" / "service_version_info.txt")
    strings = re.findall(
        r"StringStruct\('(?:FileVersion|ProductVersion)', '([^']+)'\)", texto
    )
    tupla = re.search(r"filevers=\(([^)]+)\)", texto)
    ffi = ".".join(p.strip() for p in tupla.group(1).split(",")[:3]) if tupla else ""
    return strings, ffi


def versao_do_app() -> tuple[str, int]:
    texto = ler(RAIZ / "android" / "app" / "build.gradle.kts")
    nome = re.search(r'versionName = "([^"]+)"', texto)
    codigo = re.search(r"versionCode = (\d+)", texto)
    return (nome.group(1) if nome else "", int(codigo.group(1)) if codigo else 0)


def secao_do_changelog() -> str:
    """Primeira secao `## [...]` do CHANGELOG (a mais recente)."""
    for linha in ler(RAIZ / "CHANGELOG.md").splitlines():
        achado = re.match(r"^## \[([^\]]+)\]", linha)
        if achado:
            return achado.group(1)
    return ""


def main() -> int:
    print("1) versao do servidor")
    versao = versao_do_servidor()
    check("VERSION no server.py", bool(versao), versao or "ausente")
    check("formato x.y.z", bool(re.fullmatch(r"\d+\.\d+\.\d+", versao)), versao)

    print("2) versao do .exe")
    exe, exe_ffi = versoes_do_exe()
    check("FileVersion e ProductVersion", len(exe) == 2, ", ".join(exe) or "ausente")
    check("iguais ao VERSION", exe == [versao, versao], ", ".join(exe))
    check(
        "filevers igual ao VERSION",
        exe_ffi == versao,
        f"{exe_ffi or 'ausente'}",
    )

    print("3) versao do app")
    nome, codigo = versao_do_app()
    check("versionName igual ao VERSION", nome == versao, nome or "ausente")
    check("versionCode inteiro", codigo >= 1, str(codigo))

    print("4) versao do servico (PoltergeistService.exe)")
    svc_strings, svc_ffi = versao_do_servico()
    check(
        "FileVersion e ProductVersion",
        len(svc_strings) == 2,
        ", ".join(svc_strings) or "ausente",
    )
    check(
        "iguais ao VERSION",
        svc_strings == [versao, versao] and svc_ffi == versao,
        f"{', '.join(svc_strings)} / filevers {svc_ffi or 'ausente'}",
    )

    print("5) changelog")
    secao = secao_do_changelog()
    # Durante o desenvolvimento a secao de cima pode ser "Nao lancado": o bump
    # de versao acontece junto com a tag, nao a cada merge.
    sem_lancamento = secao.lower().startswith(("não", "nao"))
    check(
        "secao mais recente e' a versao ou 'Nao lancado'",
        sem_lancamento or secao == versao,
        secao or "ausente",
    )

    print()
    if FALHAS:
        print(f"{FALHAS} verificacao(oes) de versao falharam")
        return 1
    print(f"versao {versao} coerente nos cinco lugares")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
