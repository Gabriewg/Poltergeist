# Lançando uma versão

O `main` recebe código o tempo todo; **release é um lote validado**. Mergear um
PR não publica nada — a tag `v*` é o único gatilho do
[`.github/workflows/release.yml`](.github/workflows/release.yml), que monta o
`.exe` (PyInstaller) e o APK assinado, calcula os SHA-256 e publica a release
com as notas tiradas do `CHANGELOG.md`.

## Quando lançar

| Mudança | Versão | Exemplo |
|---|---|---|
| Só correções compatíveis | **patch** | `2.5.1` |
| Recursos novos, protocolo retrocompatível | **minor** | `2.5.0` |
| Quebra de protocolo, de formato de dados ou de segurança | **major** | `3.0.0` |

Regras práticas:

- não crie tag só porque um PR foi mergeado — junte um lote que faça sentido
  para quem baixa;
- correção urgente de um defeito da última release pode sair como patch antes do
  próximo lote;
- app e servidor antigos precisam continuar funcionando: toda chave nova no
  protocolo é opcional e o campo ausente significa "recurso desligado".

## Checklist antes da tag

1. **`main` verde**: `gh run list --branch main --limit 1` (CI: servidor com
   `ruff` + todas as suítes, APK de debug).
2. **Versão nos quatro lugares** (o `release.yml` compara com a tag e falha se
   divergir; o `test_version.py` roda isso no CI a cada push):
   - `server/server.py` → `VERSION = "x.y.z"`
   - `server/version_info.txt` → `FileVersion` e `ProductVersion`
   - `android/app/build.gradle.kts` → `versionName` e `versionCode` (sempre +1)
   - `CHANGELOG.md` → `## [x.y.z] - AAAA-MM-DD` no topo
3. **Changelog**: as notas da release são a seção `## [x.y.z]` do CHANGELOG, do
   cabeçalho até a próxima seção `## [`. Confira que ela existe e está legível.
4. **Documentação sincronizada**:
   - `README.md` (fonte canônica) e `README.en.md` (mesmos recursos);
   - `docs/index.html` (site do GitHub Pages) quando houver recurso novo;
   - `docs/servico-windows*.md` quando o serviço mudar.
5. **Validação manual** (ver "Portões de validação" abaixo).
6. **Ensaio sem publicar**:
   ```powershell
   gh workflow run release.yml --ref main
   gh run watch
   gh run download <id> -n Poltergeist-windows -n Poltergeist-android
   ```
   Baixe os artefatos, confira o SHA-256 dos `.exe` (`Poltergeist.exe` e
   `PoltergeistService.exe`), a assinatura do APK
   (`apksigner verify --print-certs`) e instale os dois para um teste rápido.
   O ensaio não cria release porque não há tag.
7. **Tag e publicação**:
   ```powershell
   git checkout main
   git pull --ff-only
   git tag -a v2.5.0 -m "Poltergeist 2.5.0"
   git push origin v2.5.0
   ```
8. **Depois de publicar**:
   - instale o `.exe` novo no PC e confira o hash com o publicado;
   - confirme que o site mostra a versão nova (o `data-versao` vem da API do
     GitHub);
   - atualize o servidor instalado se ele estiver em uma versão anterior.

## Portões de validação

| Portão | Como validar | Situação em 2.5.2 |
|---|---|---|
| Pareamento, arquivos, área de transferência, áudio, pipeline, qualidade, macros, MagicDNS, serviço | `python test_*.py` (roda no CI) | automatizado |
| UAC semântico (Fase 4) | roteiro de `docs/servico-windows-validacao.md` num PC real: cartão com programa/editor/caminho, **Negar** e **Aprovar**, pedido novo invalidando o anterior | **validado** em 4.1–4.3, 4.5, 4.6, 4.8, 4.10 e 4.11 (2026-12-15, binários 2.5.1); 4.4 e 4.7 cobertos por `test_service.py`; 4.9 (`Win+L`) fica pendente por exigir bloquear/desbloquear a sessão. Em 2.5.2, 4 ciclos seguidos de UAC (Negar/Aprovar/Negar/Aprovar) com o vídeo voltando em ~1 s (§9.2) |
| Fases 2 e 3 do serviço | itens 2.x e 3.x do mesmo documento | registrado em 2026-12-12 |
| Som do PC | ouvir um mix no PC pelo celular e conferir `underruns`/`pcm` limpos | validado no Moto G86 em 2026-12-14 |
| Remoção do TalkBack | abrir o app e conferir que nenhum controle expõe `contentDescription`/`liveRegion` | validado no Moto G86 em 2026-12-15 (2.5.1, `uiautomator` sem `content-desc`) |
| Authenticode | decisão registrada em `docs/servico-windows.md`, §13 item 4 | **só SHA-256** — binários sem assinatura; confira o hash publicado antes de executar |

Os portões pendentes não impedem o ensaio, mas devem estar resolvidos ou
registrados nas notas da release antes de anunciá-la.

## Rollback

- **Não reaproveite a tag**: uma tag publicada não pode ser reutilizada para o
  mesmo número. Corrija e suba um patch (`x.y.z+1`).
- APK com defeito: edite a release e marque como *pre-release* ou exclua o
  arquivo; a instalação anterior continua no celular.
- Servidor com defeito: o `.exe` anterior pode voltar a ser copiado para
  `C:\Program Files\Poltergeist`; o pareamento e os dados ficam em
  `%LOCALAPPDATA%\Poltergeist` e não mudam entre versões.
