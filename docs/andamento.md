# Andamento do desenvolvimento

Registro de trabalho para retomar o contexto depois. Não contém PIN, chaves
privadas, senhas nem credenciais; ao atualizar, mantenha essa regra.

## Estado atual — 2026-12-17/18

- Branch de trabalho atual: `main`, sincronizada com `origin/main`.
- Versão do projeto: **2.7.0** (`versionCode` 28 no Android; nada de tag ou
  release publicado nesta rodada). O último release no GitHub continua sendo o
  **v2.5.5**; nenhum release novo foi criado.
- PR #64 **mesclado** em `main` (2026-12-18T01:10:28Z), merge commit
  `dae6d5968bab23b6802b205f90ab66b88976aa10` (`dae6d59`), a partir do commit
  final da branch `fase-7-confianca` `1148957` (CI verde). Sem tag/release.
- Branch `fase-7-confianca` permanece no remoto em `1148957` (já contida em
  `main`); pode ser removida depois se o usuário quiser.
- PC de desenvolvimento:
  - executável instalado em `C:\Program Files\Poltergeist\Poltergeist.exe`
    (SHA-256 `6aa71b88276779ede7559abacb82f198425b78c03c9dcfe8c80820b1491e26b2`,
    build da política de codecs: H.264 padrão e HEVC opcional);
  - `manifest.json` com o hash do app e do `PoltergeistService.exe` conferido;
  - serviço `Poltergeist` (`PoltergeistService.exe --service`) **Running**;
  - app desktop rodando e escutando na porta TCP `8765` (UDP `8766`);
  - pasta de dados `%LOCALAPPDATA%\Poltergeist` com `cert.pem`/`key.pem`
    (autoassinado ECDSA P-256) e `trusted.pem`/`trusted.key` (Let's Encrypt).

## O que foi feito nesta rodada

1. **Cliente web e paridade com o app Android** (`server/web/`, `webclient.py`):
   - página na mesma porta TLS do app via ALPN `http/1.1`, WebSocket `/ws` e
     HTTP mínimo sem dependências novas;
   - identidade visual azul-noite/fantasma/Pixelify Sans, touchpad com gestos,
     teclado/teclas especiais, macros, ajustes (presets, latência mínima,
     monitor), área de transferência e som Opus via WebCodecs;
   - WOL, envio de arquivos e UAC continuam fora do cliente web.
2. **HTTPS confiável do Tailscale** (`server/tailscale_cert.py`,
   `server/security.py`, `server/server.py`, `server/desktop/`):
   - `tailscale cert` emite o par Let's Encrypt do nome MagicDNS; validação de
     SAN/chave/validade, escrita atômica, renovação automática perto de 14 dias
     e mensagens de erro amigáveis;
   - apresentação do certificado somente por SNI do nome `.ts.net`; conexões por
     IP e o app Android continuam no autoassinado com pinning SPKI;
   - botão **Ativar HTTPS confiável** / **Gerenciar** no cartão SERVIDOR, modal
     com status/dias/remoção e URL **NO NAVEGADOR** trocando para o nome
     `.ts.net`;
   - app Android aceita certificado de CA pública válido para o nome DNS
     conectado (sem afrouxar o pin para IP ou remover o alerta de MITM).
3. **Conta Tailscale**: o usuário habilitou **HTTPS Certificates** no painel
   (`https://login.tailscale.com/admin/dns`), clicou em **Ativar HTTPS
   confiável** e validou o acesso pelo iPhone. O par real é da cadeia Let's
   Encrypt, emitido em 2026-12-18 (UTC), válido por ~90 dias, com SAN do nome
   MagicDNS do PC.
4. **Testes e verificações**:
   - `server/test_tls_cert.py` novo, 72 verificações, incluindo handshake TLS
     real por SNI (nome `.ts.net` recebe o confiável; IP/outro SNI recebe o
     autoassinado);
   - suíte do servidor: 19 arquivos de teste passando (todos os `test_*.py`,
     exceto o `test_client.py` que exige servidor rodando);
   - `ruff check .` limpo, `python -m compileall -q server` ok,
     `node --check server/web/app.js` ok;
   - Android: `gradlew :app:compileDebugKotlin` OK;
   - validação real: Edge headless carregando `https://<nome>.ts.net:8765/` com
     certificado válido, `fetch` do Node em `/health` → 200 `ok`, log do PC
     mostrando cliente web conectado pela URL confiável;
   - PC atualizado e app reiniciado com o executável novo; serviço intacto.
5. **Documentação**: `README.md`, `README.en.md`, `docs/fase-7.md`,
   `CHANGELOG.md`, `docs/andamento.md` (este arquivo) e CI
   (`.github/workflows/ci.yml` com o passo `test_tls_cert.py`).
6. **Fechamento**: PR #64 mesclado em `main` (`dae6d59`) sem tag/release; APK de
   release assinado localmente e instalado no celular `ZF525KRVQQ` com
   `adb install -r` (sem desinstalar); `docs/andamento.md` mantido em `main`
   como registro para retomar o trabalho. CI do `main` verde em `ab8de73`
   (Servidor + APK de debug) e GitHub Pages publicado.

## Pendências e próximos passos

- **Não foi criada tag nem release** (GitHub Release/APK/EXEs de publicação),
  conforme pedido. Quando for lançar, seguir `RELEASING.md`.
- **APK Android**: `:app:assembleRelease` assinado com a chave oficial
  (`POLTERGEIST_KEYSTORE_PROPERTIES` apontando para o `keystore.properties` fora
  do repositório) gerado em
  `android\app\build\outputs\apk\release\app-release.apk`
  (SHA-256 `2007209c610c58f990f61a6aba2fc3077f2a6a445893979fac5cc1d23f5a33fe`, build da
  política de codecs) e instalado por cima (`adb -s ZF525KRVQQ install -r`)
  no celular; o pacote continua `2.7.0` (`versionCode` 28), com
  `lastUpdateTime` 2026-12-17 23:53:34. Nada foi publicado como release no
  GitHub.
- O `PoltergeistService.exe` instalado não mudou nesta rodada (só o
  `Poltergeist.exe`); se o serviço for reconstruído depois, atualizar o
  `manifest.json` e reinstalar conforme `docs/servico-windows.md`.
- O certificado `trusted.pem` é renovado automaticamente pelo servidor quando
  faltarem menos de 14 dias (com o Tailscale e o CLI disponíveis); para forçar,
  usar **Gerenciar → Renovar certificado** na janela ou apagar/refazer o par.
- O nome MagicDNS, IPs e dados de pareamento do PC ficam fora do repositório;
  consultar com `tailscale status --json` e a pasta de dados local.

## Comandos úteis

```powershell
# na pasta server/
.venv\Scripts\python.exe test_tls_cert.py
.venv\Scripts\python.exe test_web.py
.venv\Scripts\python.exe -m ruff check .

# Android
cd ..\android
.\gradlew.bat :app:compileDebugKotlin --console=plain

# executável do PC (depois atualizar manifest.json e instalar em Program Files)
cd ..\server
cmd /c build-exe.bat
```

## Rodada — H.264 padrão e HEVC como "Economia de dados" (2026-12-17/18)

- Prioridade de compatibilidade: o H.264 passou a ser o codec padrão (com
  encoder por hardware quando disponível: `h264_qsv`, `h264_nvenc`,
  `h264_amf`, e `libx264` como fallback de CPU). O HEVC virou a opção explícita
  **Economia de dados**, habilitada só quando o PC tem encoder HEVC por
  hardware (`hevc_qsv`, `hevc_nvenc` ou `hevc_amf`) e o aparelho consegue
  decodificar HEVC. `libx265` saiu da detecção do servidor e ficou só no
  encoder de baixo nível/testes; `--encoder libx265` não habilita HEVC.
- Servidor: `server/h264.py` com `HEVC_ENCODER_CANDIDATES` só de hardware;
  `server/server.py` com `Session.hevc_decode`/`data_saver`,
  `_choose_video(pref, offers, data_saver=..., hevc_decode=...)` (H.264 padrão
  em `auto`; HEVC só a pedido com as duas pontas compatíveis), `_data_saver_ok`
  no `SCREEN` (`data_saver_ok`/`data_saver`), `r video hevc` ligando a opção
  (sem suporte cai para H.264, não JPEG) e `r video h264` desligando-a; falha
  de HEVC em tempo de execução limpa `data_saver`. App antigo (sem
  `data_saver`/`hevc_decode`) continua em H.264/JPEG.
- App Android: linha **Economia de dados: desligada/ligada/indisponível** no
  menu Mais (`dataSaverBtn`, preferência persistida `data_saver`, alpha 0.45 e
  toast explicativo quando indisponível, sem vermelho); `RemoteClient` envia
  `hevc_decode`, `data_saver` e só inclui `hevc` em `video` com a opção ligada,
  com novos `requestHevc()`/`requestH264()`. `MainActivity` só habilita com
  `data_saver_ok` (ou servidor antigo já entregando HEVC), desliga a
  preferência se o PC cair para H.264/JPEG e mostra o estado no diagnóstico.
- Testes: `server/test_encoder.py` com 97 verificações (18 novas: H.264 padrão,
  `data_saver`/`hevc_decode` estritos, compatibilidade com app/servidor antigo,
  candidatos HEVC só hardware, `SCREEN.data_saver_ok`, pedidos `r video` e
  fallback desligando `data_saver`); `server/test_magicdns.py` com o stub
  `_data_saver_ok`. 18 suítes standalone passaram (**565** verificações sem
  celular + **157** do serviço), `ruff check .` limpo, `python -m compileall -q .`
  ok e `:app:compileDebugKotlin` OK.
- Documentação: `README.md`, `README.en.md` (flags, protocolo `HELLO`/`SCREEN`,
  seção H.264/HEVC, contagens), `CHANGELOG.md` (entrada em `[Não lançado]`),
  `docs/fase-6.md` (nota na 6.3 e seção pós-2.7.0) e este arquivo.
- Build e instalação: `Poltergeist.exe` reconstruído em `server\dist`
  (SHA-256 `6aa71b88276779ede7559abacb82f198425b78c03c9dcfe8c80820b1491e26b2`),
  instalado em `C:\Program Files\Poltergeist` com `manifest.json` atualizado
  (hash do `PoltergeistService.exe` preservado) e app desktop reiniciado;
  serviço `Poltergeist` segue intacto e rodando. APK de release assinado
  reconstruído (SHA-256 `2007209c610c58f990f61a6aba2fc3077f2a6a445893979fac5cc1d23f5a33fe`)
  e instalado por cima em `ZF525KRVQQ` (`lastUpdateTime` 2026-12-17 23:53:34),
  sem desinstalar.
- Validação real: `/health` em HTTPS pelo nome MagicDNS respondeu 200 `ok`;
  app do celular conectou ao PC em H.264 por padrão (`app conectado: moto g86
  5G | 1600px q72 30fps | video h264`, `video H.264 ativo (h264_qsv)`); no menu
  Mais apareceu `Economia de dados: desligada`, ao tocar passou para `ligada`,
  `video HEVC: hevc_qsv` e o status do app mostrou `HEVC`; ao tocar de novo
  voltou a `desligada`, `video H.264: h264_qsv` e status `H.264`. Codec
  permaneceu H.264 (padrão) ao final.
- Commit e push em `main` (sem tag/release).

## Rodada — qualidade manual (2026-12-18)

- A pedido do usuário, todo o ajuste automático de qualidade de vídeo foi
  removido: `server/quality.py` (`QualityGovernor`), `server/test_quality.py`,
  passo do CI, adaptação por RTT/vazão/custo/escada em `server.py`, campo
  opcional `auto` do `SCREEN` e pop-ups de troca automática no app Android.
- O servidor aplica exatamente resolução, qualidade JPEG, fps e bitrate
  escolhidos pelo usuário (preset do app ou ajuste do cliente web); o RTT do
  ping continua só para diagnóstico (`STATS`/HUD). O teste do cliente web
  confere que `SCREEN` não traz `auto` e que os valores pedidos são mantidos.
- Testes: 18 suítes standalone passaram (`test_audio`, `clip`, `cursor`,
  `encoder`, `files`, `macro`, `magicdns`, `pair`, `pipeline`, `power`,
  `reconnect`, `service`, `stats`, `tls_cert`, `trust`, `version`, `web`,
  `wol`), `ruff check .` limpo, `python -m compileall -q .` ok e
  `:app:compileDebugKotlin` OK. Totais atualizados nos READMEs: 539 verificações
  sem celular (`README.md`) e 360 (`README.en.md`).
- Documentação: novo bloco `[Não lançado]` no `CHANGELOG.md`; `docs/fase-6.md`
  ganhou nota de que a 6.8 foi removida (texto original mantido como histórico);
  `RELEASING.md` sem "qualidade" na lista de suítes.
- Build e instalação: `Poltergeist.exe` reconstruído em `server\dist`
  (SHA-256 `68c683242308aa176a67af6fab0f1c4dddc79ad53285b67e513f913ef4da0702`),
  instalado em `C:\Program Files\Poltergeist`, `manifest.json` atualizado e app
  desktop reiniciado. APK de release assinado reconstruído (SHA-256
  `c669f21bf3f82e087f04b8e4a9c4cf85d6d97af9cb505e05e8aef92d940514f7`) e instalado
  por cima em `ZF525KRVQQ` (`lastUpdateTime` 2026-12-17 22:26:35), sem
  desinstalar.
- Validação real: `https://desktop-hnujhqv.tailca9164.ts.net:8765/health` →
  200 `ok`; app do celular conectou ao PC (`app conectado: moto g86 5G |
  1600px q72 30fps | video hevc`) e permaneceu em 1600px/30fps durante mais de
  20 s, sem linhas de `nivel`/`qualidade ajustada` no log (só telemetria de
  fps/custo e o `rtt` para diagnóstico).
- Commit e push em `main` (sem tag/release).

## Rodada — correção de FPS (2026-12-17)

- Diagnóstico a pedido do usuário (modo 60 fps abaixo de 40 e 30 fps sem
  chegar a 29/30): o HEVC não era a causa principal; a regressão vinha do
  busy-wait no último milissegundo de `Server._sleep_until` (cursor a 60 Hz e
  loop de vídeo) e `Grabber._feeder_wait` (pacing da thread de captura). O
  spin segurava o GIL e roubava CPU do encode/captura, e o encode HEVC (mais
  caro que H.264) deixava o efeito mais visível.
- `server/server.py`: os dois waits agora usam `asyncio.sleep`/`Event.wait`
  normais, contando com `timeBeginPeriod(1)` já ativo no app desktop e no
  servidor. O fallback DXGI também deixou de desligar a GPU para sempre após
  erro de criação/`grab` ou mismatch de output: tenta novamente em 2 s (sem
  output criado) ou 5 s (outputs sem correspondência), limpa `_dxgi_outputs`
  e loga o mismatch uma única vez.
- `server/test_pipeline.py`: novo caso 8 com 8 verificações cobrindo mismatch,
  erro de criação e recuperação do DXGI; total do pipeline passou de 19 para
  27 verificações.
- Medições válidas (benchmarks `bench_*`, 1280x720, QSV, animação Tk real, i5-8265U,
  timer de 1 ms): sem spin, feeder ~59,8/s a 60 fps; HEVC 30 fps ~29–30,
  HEVC 60 fps ~41–56, H.264 60 fps ~52–56. Com spin, HEVC 60 fps ~20–30 e
  30 fps ~18–20. O HEVC segue mais pesado que o H.264; codec/perfil padrão
  não foram alterados.
- Testes: 18 suítes standalone passaram (547 verificações sem celular + 157 do
  serviço; atualizado nos READMEs), `ruff check .` limpo,
  `python -m compileall -q .` ok e `:app:compileDebugKotlin` OK. Nenhuma
  mudança no app Android; APK de release já instalado no `ZF525KRVQQ` continua
  o mesmo (SHA-256 `c669f21bf3f82e087f04b8e4a9c4cf85d6d97af9cb505e05e8aef92d940514f7`,
  2.7.0/versionCode 28).
- Build e instalação: `Poltergeist.exe` reconstruído em `server\dist`
  (SHA-256 `0dade27c8ffdda8e9ebd91098f2444e44f8402863f8ecff5bc82876223dfc4ce`),
  instalado em `C:\Program Files\Poltergeist` e `manifest.json` atualizado;
  serviço `Poltergeist` segue intacto e rodando.
- Validação real com o app no celular e animação na tela capturada (DXGI,
  1280x720): HEVC 30 fps ficou em 29–30 fps (`work_ms` ~8–16 ms) e HEVC 60 fps
  em ~40–56 fps (`work_ms` ~7–15 ms); ao apagar/acender o monitor pelo app o
  log mostrou a queda para GDI e a volta ao DXGI (`captura DXGI recuperada`),
  sem desligar a GPU em definitivo. `/health` em HTTPS respondeu 200 `ok`.
- Observação: dois processos de animação de teste rodando ao mesmo tempo
  saturavam a CPU e derrubavam o 60 fps para ~36; com uma animação só, os
  números acima se repetem. Commit e push em `main` (sem tag/release).
