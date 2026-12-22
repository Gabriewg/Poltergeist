# Andamento do desenvolvimento

Registro de trabalho para retomar o contexto depois. Não contém PIN, chaves
privadas, senhas nem credenciais; ao atualizar, mantenha essa regra.

## Estado atual — 2026-12-22 (versão 2.8.0 local, sem release)

- **2.8.0 publicada em 2026-12-22** (tag `v2.8.0` no commit `50a1bef`,
  release https://github.com/Gabriewg/Poltergeist/releases/tag/v2.8.0), depois
  de o usuário testar tudo (inclusive UAC real no PiP) e autorizar
  explicitamente a publicação. Assets: `Poltergeist.exe`
  (`f74ba4943b7fe6d240350062bf51be19dd2b295a5500628dfc5cbdbed581b0a7`),
  `PoltergeistService.exe`
  (`19608d66504349b1624f142e513e8b7bbb48c1549b768b5e15ba3bf1d216b068`),
  `Poltergeist-2.8.0.apk`
  (`0f094128bf2ee7337e778fbd3ac01cbc54faa094ceaa3b47058e7db47db427a0`) e os
  `.sha256`. Workflows de release (`51067985052`), CI (`51067961108`) e Pages
  (`51067959325`) passaram; `CHANGELOG.md` em `## [2.8.0] - 2026-12-22` e site
  `docs/index.html` na 2.8.0.
- Histórico de commits da 2.8.0: `e0657f7` (manifest `resizeableActivity` para
  o PiP), `09e3323` (PiP e barra fixa de favoritas), `b53e8e5` (hashes),
  `8a0ab3e` (correção do cursor no só touchpad) e `50a1bef` (CHANGELOG 2.8.0).
- Validação final: `ruff check` limpo, os 20 scripts de teste do servidor
  passaram (incluindo `test_gamepad.py`, `test_touchpad_only.py`,
  `test_service.py`, `test_stats.py`, `test_cursor.py`), `test_version.py` ok,
  `testDebugUnitTest` (14 testes JVM, com `MoveQueueTest`) e `assembleDebug`
  ok.
- Fase 2 implementada e validada no SM-A225M via USB: PiP só para acompanhar
  (vídeo + áudio do PC) pelo botão do topo e pelo Home/Apps recentes em H.264 e
  JPEG, reconexão e esgotamento de tentativas dentro do PiP, barra fixa de
  favoritas (fundo transparente, ordem da lista, rolagem horizontal, um toque
  executa, estrela no diálogo e checkbox no editor, teclado/gamepad/UAC
  escondendo a barra sem sobreposição), tela dividida/rotação e UAC simulado no
  PiP. A pedido do usuário, as medições longas de 10 min da Fase 2 **não**
  foram feitas; só houve uma verificação curta de codec no PiP (H.264 e JPEG).
- PC instalado: build local da correção do cursor com `Poltergeist.exe`
  SHA-256 `7bb12c7e10bf4217a8cbcf5454556580ae3b6fd198f7fefee8504bad10738871` e
  `PoltergeistService.exe` SHA-256
  `b5408bf23da12fa5a6064474d111be350e675a8dbdb994159b50d0732d65fdf2`;
  `manifest.json` atualizado, serviço `Poltergeist` **Running** e GUI
  reinstalada escutando na 8765. A release publicada traz os binários gerados
  pelo CI (`f74ba494…`, `19608d66…`), com o mesmo código-fonte.
- Celular: SM-A225M com APK debug 2.8.0 (`versionCode` 29) reinstalado em
  2026-12-22 10:02 (build com `MoveQueue`); modo só touchpad validado pelo
  usuário. A release publicada traz o `Poltergeist-2.8.0.apk` assinado com a
  chave de release.
- Celular: preferências originais restauradas (host `127.0.0.1`, sem macros de
  teste, gamepad desligado), `adb reverse tcp:8765 tcp:8765` ativo, app aberto e
  conectado em H.264 normal com o `Poltergeist.exe` instalado; botão **PiP**
  visível e barra de favoritas oculta (sem favoritas). Arquivos temporários do
  celular removidos.
- **Fase 3 cancelada pelo usuário em 2026-12-22** (microfone do celular para o
  PC): não implementar canais de áudio reversos, `server/mic.py` nem a permissão
  `RECORD_AUDIO`. O uso é só ditar texto, e o ditado por voz do teclado do
  Android já atende. Nada da Fase 3 foi escrito; o código segue no commit
  `788bd87`.

## Rodada — cursor lento no modo só touchpad (2026-12-22)

- **Causa**: no app, `RemoteClient.pendingMove` guardava só o último evento
  relativo e descartava o deslocamento dos eventos que chegavam entre os
  flushes de ~8 ms da thread `lc-move`; no servidor, `Mouse.move_rel`
  arredondava `dx/dy` para inteiro (perdendo passos pequenos) e usava
  `SendInput` relativo, que o Windows ainda escalava pela velocidade do
  ponteiro (8/20 no PC de teste, ~0,74×), diferente do modo Toque absoluto.
- **Correção**: `MoveQueue` (app) soma deltas relativos e mantém o último ponto
  absoluto; `RemoteClient` usa a fila sob `inputLock`. No servidor,
  `wininput.Mouse.move_rel` acumula o resto fracionário e move por posição
  absoluta no desktop virtual com a conversão exata de pixel
  (`(p * 65536 + v - 1) // v`, sem o erro de 1 px do arredondamento antigo);
  `server.py` atualiza o bbox também no caminho `mr` e `desktop.py` reusa um
  único `Mouse` no agente para preservar o resto fracionário.
  `RemoteView.setCursor` só invalida quando há conteúdo na tela.
- **Validação**: `test_gamepad.py` (movimento relativo fracionário/negativo e
  pixel exato), `test_touchpad_only.py`, `test_service.py`, `test_stats.py`,
  `test_cursor.py`, `ruff check` nos arquivos alterados e
  `testDebugUnitTest` + `assembleDebug` (`MoveQueueTest`, 3 testes) passaram.
  Binários e APK reinstalados no PC e no SM-A225M; aguardando teste do usuário
  no aparelho.
- O log `captura via GPU` logo após `modo so' touchpad: video desligado` é a
  última volta da thread de captura antes de encerrar; não há mais
  estatísticas de vídeo durante o modo (não é captura contínua).

## Rodada — Fase 2: PiP e barra fixa de macros favoritas (2026-12-22)

- **Escopo aprovado**: PiP automático ao apertar Home/Apps recentes **e** pelo
  botão no topo; PiP só para acompanhar (sem controle, toque ou macros) e sem
  PiP no modo só touchpad; áudio do PC continua tocando no PiP; barra fixa
  visível mesmo com a barra inferior oculta e escondida sem favoritas, com
  gamepad ligado, teclado aberto, no PiP, no modo só touchpad e durante UAC;
  estrela em cada macro e checkbox no editor, ordem da lista, sem limite,
  rolagem horizontal e um toque executa direto. O `resizeableActivity` foi
  habilitado e validado em tela dividida (retrato e paisagem), rotação,
  zoom/pan e modo normal antes de continuar (`e0657f7`).
- **App Android** (commit `09e3323`):
  - `AndroidManifest.xml`: `supportsPictureInPicture="true"` e
    `smallestScreenSize` nas `configChanges`.
  - `PipRules.kt`/`PipRulesTest.kt`: proporção reduzida e limitada a
    0,418–2,39 (16:9 padrão), quando o PiP pode abrir (sessão ativa, vídeo
    normal, aparelho com suporte, fora do PiP), fallback `onUserLeaveHint` só
    antes do Android 12 e prioridade do aviso de UAC sobre "Reconectando".
  - `MainActivity.kt`: botão **PiP** no topo; `setAutoEnterEnabled` no Android
    12+ e `onUserLeaveHint` no Android 10/11; no PiP somem barras, teclado,
    gamepad, painéis, cartão/banner de UAC e barra de favoritas, ficando só o
    vídeo e o `pipOverlay` compacto ("Reconectando… (n/10)" ou "Pedido de
    administrador no PC — toque para abrir"); ao expandir, a UI volta com o
    cartão de UAC e o banner restaurados; abrir seletor de arquivos, QR,
    atualização ou Downloads suprime o auto-PiP por 4 s; falha, desconexão ou
    chave errada fecham o PiP; modo só touchpad desabilita o PiP e o
    auto-enter; `applyPipUi` mantém o layout coerente em tela dividida.
  - Barra de favoritas: `MacroFavorites.kt`/`MacroFavoritesTest.kt` (favoritas
    na ordem da lista sem limite, proteção de 300 ms contra toque duplo,
    matriz de visibilidade e chips apagados sem conexão/bloqueados pelo UAC);
    flag `f` no JSON `macros`; estrela na lista do diálogo **⋯ → Macros** e
    checkbox "Favorita na barra fixa" no editor; `macroBar`/`macroRow` com
    fundo transparente (só os botões, sem faixa preta), rolagem horizontal e
    `bg_macro_chip.xml`; `updateMacroBarOffsets` reposiciona barra, teclas,
    menus, cartão de UAC e botão mostrar para não sobrepor; acompanhamento das
    insets do IME (`setupImeTracking`) para a barra voltar quando o teclado
    fecha pelo Voltar do sistema.
  - Sem mudança no servidor nem no protocolo: o PiP usa o mesmo vídeo/áudio da
    sessão e os avisos já existentes (`INFO`, `0x1B` UAC, `STATS`).
- **Testes JVM**: `PipRulesTest` (4 testes), `MacroFavoritesTest` (4) e
  `UacFrameGateTest` (3) = **11 testes** passando; `:app:assembleDebug` OK.
- **Validação real no SM-A225M (Android 13, USB, `adb reverse`)**:
  - PiP pelo botão do topo e pelo Home (auto-enter) em H.264 e JPEG; ao
    expandir, a UI e a sessão continuam; no PiP o vídeo aparece na janelinha
    sobre o launcher e o foco fica no launcher; som do PC no PiP: log do
    servidor `audio do PC ligado (Opus 48 kHz estéreo)` e `audio: 250 pacotes
    (55–68 kbps)` e `dumpsys audio` com o app em `USAGE_MEDIA /
    CONTENT_TYPE_MOVIE` reproduzindo enquanto o PiP está aberto; desligar o som
    para a captura.
  - Reconexão no PiP: servidor parado → overlay "Reconectando… (3/10)" na
    janelinha; servidor reiniciado → reconectou dentro do PiP, expandiu em
    H.264 sem "Reconectando"; com o servidor parado até o fim das 10
    tentativas, o app foi encerrado pelo sistema, o PiP fechou e o launcher
    ficou; reabrir o app e religar o servidor reconectou normalmente.
  - Barra de favoritas: chips só das favoritas, na ordem da lista, fundo
    transparente; rolagem horizontal mostra Macro 09–12 e volta; um toque em
    Macro 01 gerou exatamente 1 `resposta a entrada: 67 ms (dxgi)` no log do
    servidor; favoritar "Comum 03" pelo diálogo insere o chip entre Macro 03 e
    Macro 04 e desfavoritar remove; barra acima da barra inferior, vai para o
    rodapé com a barra inferior oculta ("▾"/"▴"), some com teclado aberto e
    volta ao fechar pelo Voltar do sistema, some com gamepad ligado (controles
    do gamepad visíveis sem sobrepor a barra inferior/status) e volta ao
    desligar; sem sobreposição com teclas, arquivos, menu `⋯`, cartão de UAC
    ou botão mostrar; persiste após force-stop + reabrir + Conectar; no modo só
    touchpad somem barra e botão PiP e o Home não abre PiP.
  - Tela dividida/rotação (commit `e0657f7`): retrato (Configurações em cima,
    Poltergeist embaixo) e paisagem lado a lado com vídeo, botões PiP/Sair,
    barra de favoritas e status visíveis; pinça/pan/voltar ao ajuste
    funcionaram; toque e chip de macro geraram `resposta a entrada` em H.264;
    reconexão dentro da tela dividida funcionou; sair da tela dividida e voltar
    à rotação retrato restaurou a tela cheia.
  - **UAC no PiP (simulado)**: o serviço `Poltergeist` estava **Stopped** e o
    broker recusava o servidor Python (`bad_image`), então não houve
    `consent.exe` real durante o PiP; o teste usou um wrapper local de teste
    (`phase2_uac_server.py`, fora do repositório) que troca o `SecureManager`
    por um falso e liga `_warning="secure_desktop"` com
    `{"name":"Winlogon","uac":true,"elevated":true}`, `uac_info()` com
    "Teste UAC (simulado)" e `input_allowed()=false`. No PiP apareceu o
    overlay "Pedido de administrador no PC — toque para abrir" e a notificação
    de UAC (`channel=uac`, id 7); a barra de favoritas não apareceu; ao
    expandir, voltaram o banner "UAC: confira o programa abaixo. Aprovar:
    segure.", o cartão "PEDIDO DE ADMINISTRADOR" com programa/editor/caminho e
    "Negar"/"Segure p/ aprovar", com a barra de favoritas escondida; ao
    desligar o aviso simulado, banner e cartão sumiram e a barra voltou.
    Limitação registrada: o caminho real de UAC semântico no PiP ainda precisa
    de uma aprovação física de UAC no PC para subir o serviço/agente
    instalado.
  - **Verificação curta de codec no PiP** (sem as rodadas de 10 min): com o
    launcher em primeiro plano e o PiP aberto, o log do servidor recebeu
    `video H.264: ... fps | 1280x720 | dxgi ...` e `video: ... fps | dxgi ...`
    (JPEG), sem nenhuma desconexão, e o diagnóstico confirmou
    `Codec no PC (stats): h264` e `jpeg` antes e depois de expandir; em PiP
    ficaram ~12–22 s por codec (o script completo levou ~2,5–3 min por causa
    dos dumps de UI e da troca de codec). Capturas: `p2_quick_h264_pip.jpg`,
    `p2_quick_jpeg_pip.jpg`, `p2_pip_uac_sim.jpg`, `p2_pip_reconn.jpg`,
    `p2_gp_on.jpg`.
- **Medições longas**: puladas a pedido do usuário ("não faça as medições
  longas de bateria, dados e CPU da Fase 2"); não há tabela comparativa da
  Fase 2 neste documento.
- **Limpeza**: servidor de teste e janela de animação parados; preferências
  originais restauradas (as 12 macros de teste e as duas "Comum" removidas);
  `/data/local/tmp/round_*.log`, prefs temporárias e `touchinject.dex`
  removidos; `screen_off_timeout` de volta a 300000 ms; `Poltergeist.exe`
  instalado restaurado na 8765 e app reconectado nele em H.264 normal.

## Estado atual — 2026-12-21 (Fase 1 só touchpad, local)

- Branch `main` com commits locais ainda não enviados: `7ca401d` (supervisor
  da captura H.264), `17716f2` (servidor: modo só touchpad e tag do UAC),
  `9652d9b` (app Android) e o commit de documentação/CI. Nada publicado (sem
  tag/release); versão segue 2.7.0 (`versionCode` 28).
- Fase 1 implementada e validada no SM-A225M: modo só touchpad (vídeo
  desligado sem reconectar), gamepad bloqueado, som do PC, reconexão mantendo o
  modo, UAC com "Ver tela"/"Voltar ao pedido" e Aprovar só após quadro do
  pedido atual, e aviso de servidor antigo. Medições de 10 min em H.264/JPEG
  normal e só touchpad na rodada abaixo.
- PC instalado: `Poltergeist.exe` SHA-256
  `ce656fc7be748afd882551d41856b664f2070d98956a71cbc1325445f0e648d4` e
  `PoltergeistService.exe` SHA-256
  `1c203deec701bde1c67673cf5a8ae7d0f820cc08206d4fe3c01c0e25ed6a1582`;
  `manifest.json` sem BOM, serviço `Poltergeist` Running e GUI restaurada em
  H.264 normal.
- Celular: preferências originais restauradas (host `127.0.0.1`, modo Toque,
  sem persistir só touchpad), Wi-Fi de casa reconectado (a
  rede de teste foi esquecida) e arquivos temporários do logger removidos. Com o
  cabo USB reconectado, `adb reverse tcp:8765 tcp:8765` refeito e app aberto
  pelo cartão "Conectar": sessão em H.264 normal (`h264_qsv`) pelo
  `Poltergeist.exe` instalado, menu com "Só touchpad: desligado" e diagnóstico
  `Codec no PC (stats): h264`.
- Próximo passo: aguardar confirmação explícita do usuário antes da Fase 2
  (PiP + barra fixa de atalhos) ou da Fase 3 (microfone do celular no PC).

## Rodada — Fase 1: modo só touchpad (2026-12-21)

- **Servidor**: `{"t":"r","video":"off"}` guarda o codec preferido em
  `Session.video_pref` e entra em `_stream_off` (loop de 50 ms sem captura,
  encoder nem quadros; mantém aviso, UAC, cursor, entrada, áudio e ping). O
  `SCREEN` confirma `codec:"off"` e `video_off_ok:true`; `STATS` zera
  fps/bitrate/custos e informa `codec:"off"`; `HELLO` aceita `video_off:true`
  para reconectar no modo. Voltar ao codec anterior (`h264`/`hevc`/`jpeg`)
  reusa a mesma conexão e invalida o encoder. O ciclo da captura H.264 foi
  centralizado em um supervisor (commit `7ca401d`): o último pedido vence,
  timeout não cria segundo feeder e os objetos de captura/JPEG só são liberados
  quando nenhuma sessão usa vídeo. `test_pipeline.py` passou a 38 verificações
  e `test_touchpad_only.py` cobre 69 (modo off, trocas rápidas liga/desliga,
  liberação de objetos, H.264, UAC com tag, app antigo e `rel`/watchdog).
- **UAC**: `protocol.uac_frame_tag(token)` deriva um tag de 64 bits do token do
  pedido atual, levado no campo `ts` do `FRAME` e em `MSG_VIDEO_SECURE` (tipo
  `0x29`, cursor + tag + JPEG). `view_secure` só vale com o vídeo desligado e
  manda apenas quadros seguros, nunca o desktop normal; o aviso inclui
  `uac_req`. App antigo (sem `secure_frame_tag`) continua recebendo
  `MSG_VIDEO` durante o UAC. No app, `UacFrameGate` rejeita tag 0, token vazio
  ou pedido antigo; "Aprovar" só habilita depois de um quadro do pedido atual
  ter sido visto. "Ver tela" mostra a tela segura em tela cheia e "Voltar ao
  pedido" restaura o cartão; segundo plano/`onPause` limpa o quadro e volta a
  bloquear até pedir de novo. Testes JVM em `UacFrameGateTest` (3 testes).
- **App Android** (commit `9652d9b`): linha única **Só touchpad:
  desligado/ligado** no menu `⋯`, fundo escuro estático com o fantasma azul e
  estrelas (desenhado no app, sem asset novo), `RemoteView` relativo sem vídeo,
  gamepad desligado/liberado com "precisa do vídeo", botão de som do PC no
  modo, aviso "Atualize o Poltergeist no PC para usar o modo só touchpad" em
  servidor antigo, diagnóstico com "Só touchpad (vídeo desligado)" e "Codec no
  PC (stats)", e estado "Só touchpad" com latência no lugar de fps. O modo não
  persiste ao reabrir o app, mas sobrevive a queda de conexão enquanto o app
  está aberto.
- **Validação real no SM-A225M**: toque/rolagem/clique direito/arrastar
  relativos movendo o cursor do PC (672,443 → 1325,624 no teste de swipe);
  gamepad com linha "Gamepad: precisa do vídeo" e aviso ao tocar; botão de som
  do PC ligando/desligando o áudio no servidor; botão Touchpad com aviso "No
  modo só touchpad, a tela já é um touchpad"; saída do modo restaurando H.264
  sem reconectar; queda/retomada do servidor reconectando com `video_off` e
  mantendo o fundo; force-stop + reabertura voltando ao modo normal; UAC com
  agente novo (cartão com Aprovar bloqueado → "Ver tela" → quadro seguro em
  tela cheia → "Voltar ao pedido" → Aprovar habilitado → Negar ok; Aprovar já
  validado antes), agente antigo (quadros `ts=0` ignorados e aviso de timeout
  após 6 s) e `onPause` limpando o portão; servidor antigo (extraído de
  `7ca401d`) recebendo o app em H.264 normal, exibindo a bolha "Atualize o
  Poltergeist no PC para usar o modo só touchpad" e mantendo o modo desligado.
- **Testes automatizados**: `test_touchpad_only.py` (69 verificações),
  `test_pipeline.py` (38), `ruff check .` limpo, `:app:testDebugUnitTest`
  (`UacFrameGateTest`, 3 testes) e `:app:assembleDebug` OK. CI atualizado para
  rodar `test_touchpad_only.py` e `testDebugUnitTest`; README/README.en com
  **646** verificações sem celular.

### Medições (celular sem cabo, Wi-Fi de teste, 10 min 20 s por rodada)

Metodologia: mesmo servidor fonte Python (`phase1_server.py --video
jpeg|h264`), janela animada em tela cheia (1366x768, saída 1280x720) e
estímulo de toque/rolagem a cada ~20 s; celular SM-A225M com tela ligada e
brilho manual 87, `USB powered:false` e `status:3` em todas as rodadas. CPU do
celular pelo `/proc/<pid>/stat` do app (HZ=100, % de um núcleo); CPU do PC pelo
`GetProcessTimes` do processo filho do servidor (8 CPUs lógicas, % de um
núcleo); dados pelo `/proc/net/dev` da `wlan0`; bateria pelo `dumpsys battery`
a cada ~20 s (31 amostras) e pelo contador de carga. Codec confirmado no
diagnóstico do app ("Codec no PC (stats)") no início e no fim de cada rodada.

| Rodada (620 s) | Codec stats início/fim | Celular CPU (% 1 núcleo) | PC servidor CPU (% 1 núcleo) | wlan0 total (MB) | wlan0 rx (Mbps) | Bateria `current now` média (mA) | Contador de carga | Nível | Temp máx |
|---|---|---|---|---|---|---|---|---|---|
| R1 H.264 normal | h264 / h264 | 95,6 | 115,2 (14,4% dos 8) | 276,84 | 3,51 | −211,2 (min −423, max −136) | 0 (preso em 100%) | 100→100 | 32,8 °C |
| R2 H.264 só touchpad | off / off | 4,0 | 0,05 | 0,55 | 0,004 | −120,1 (min −311, max −84) | 0 (preso em 100%) | 100→100 | 32,8 °C |
| R3 JPEG normal | jpeg / jpeg | 99,7 | 119,5 (14,9% dos 8) | 634,33 | 8,07 | −189,2 (min −257, max −114) | 35,0 mAh (203,9 mA) | 100→99 | 33,0 °C |
| R4 JPEG só touchpad | off / off | 4,8 | 0,06 | 0,78 | 0,005 | −128,6 (min −265, max −86) | 15,0 mAh (87,5 mA) | 99→98 | 33,0 °C |

- Log do servidor: R1 **25,0 fps** e 16,3 KB/bloco; R3 **26,2 fps** e
  36,2 KB/frame; R2/R4 sem nenhuma linha de vídeo. O "FPS no app" dos
  diagnósticos (4–10) foi capturado com a animação pausada para o
  `uiautomator`; a taxa média acima é a do log durante a rodada.
- Reduções H.264 normal → só touchpad: CPU do celular −95,8%, CPU do PC
  −99,96%, dados −99,8%, corrente média −43,1%. Em JPEG: −95,2%, −99,95%,
  −99,9% e −32,0%.
- O contador de carga do Samsung não se move enquanto o nível está em 100%
  (R1/R2); em R3/R4 ele dá 203,9 e 87,5 mA, na mesma ordem do `current now`
  (−189 e −129 mA). A corrente residual no modo só touchpad (~120–130 mA) é
  dominada pela tela ligada, que continua acesa de propósito no modo.
- O PC no modo só touchpad não captura nem codifica: 0,05–0,06% de um núcleo
  no processo servidor, contra 115–120% no modo normal.

## Estado atual — 2026-12-18

- Branch `main` sincronizada com `origin/main` em `c4bfe32` (site e CHANGELOG
  da 2.7.0). Versão do projeto: **2.7.0** (`versionCode` 28 no Android).
- Tag anotada `v2.7.0` (objeto `e59b8d3`) publicada; release **v2.7.0** no ar
  desde 2026-12-18T03:29:08Z em
  `https://github.com/Gabriewg/Poltergeist/releases/tag/v2.7.0` (não é draft
  nem pre-release), com `Poltergeist.exe`, `PoltergeistService.exe`,
  `Poltergeist-2.7.0.apk` e os `.sha256`.
- PC de desenvolvimento (`C:\Program Files\Poltergeist`):
  - `Poltergeist.exe` SHA-256
    `5de19cf92671db441e4f880c1094502ed84d74f8fa3159eba0aa5c1c663445fa`;
  - `PoltergeistService.exe` SHA-256
    `87922ffdc5df8dc1fc363a8f7fa153528e9063c19f933b03ac009e2e75daf765`;
  - `manifest.json` com os dois hashes atuais; serviço `Poltergeist`
    **Running**; app desktop rodando e escutando na porta TCP `8765` (HTTPS
    com ALPN `http/1.1`, `/health` 200 `ok`).
- Celular `ZF525KRVQQ`: pacote `io.github.gabriewg.poltergeist` 2.7.0
  (`versionCode` 28), APK do release (SHA-256
  `73e42a94cce8ae004c4bc02b323425d206e772c187e7fb81fd034574df70fd08`)
  instalado por cima com `adb install -r` (`lastUpdateTime` 2026-12-18
  00:31:15); nenhum app foi desinstalado.
- GitHub Pages publicado em `https://gabriewg.github.io/Poltergeist/` com a
  página nova (iPhone/iPad pelo Safari, Tailscale, novidades 2.7.0 e FAQ
  corrigida); botões e versão exibida apontam para a release `v2.7.0`.
- A pasta de dados `%LOCALAPPDATA%\Poltergeist` mantém `cert.pem`/`key.pem`
  (autoassinado ECDSA P-256) e `trusted.pem`/`trusted.key` (Let's Encrypt).

## Rodada — release 2.7.0 e site (2026-12-18)

- **Site (`docs/index.html`, `docs/assets/css/estilo.css`,
  `docs/assets/js/pagina.js`)**: página reescrita com a jornada Android x
  iPhone/iPad pelo navegador, passo a passo do Safari, seção do Tailscale
  (certificado confiável sem aviso, IP `100.x.y.z` alternativo, app Android
  fora de casa), cards das novidades 2.7.0 (H.264 padrão + Economia de dados,
  qualidade manual, FPS, controles de confiança, Modo viagem, Wake-on-LAN,
  reconexão/diagnóstico), download e FAQ atualizada; CSS novo no padrão
  azul-noite/fantasma/Pixelify Sans; JS com cache `poltergeist:release:v2`.
  Conferido em Edge headless em 1440px e 390px (sem overflow; HTML sem erros,
  âncoras e assets 200) e publicado pelo Pages.
- **CHANGELOG**: seção `## [2.7.0] - 2026-12-18` reorganizada para refletir o
  estado final (H.264 padrão, HEVC como Economia de dados opcional, qualidade
  manual, correções de FPS/DXGI, Fase 7 e Fase 6), sem as entradas
  intermediárias contraditórias de qualidade adaptativa/HEVC automático.
- **Commit e CI**: `c4bfe32` em `main`; CI `50216612611` verde (servidor +
  APK de debug) e Pages `50216611502` verde.
- **Tag e release**: tag anotada `v2.7.0` (`e59b8d3`, apontando para
  `c4bfe32`) criada e enviada; workflow `Poltergeist: exe + APK`
  `50216862573`. A 1ª tentativa falhou só no job `apk` por HTTP 429 do Maven
  Central ao baixar dependências; `gh run rerun 50216862573 --failed` passou
  na 2ª tentativa (exe, apk e release). Hashes publicados:
  - `Poltergeist.exe` `5de19cf92671db441e4f880c1094502ed84d74f8fa3159eba0aa5c1c663445fa`;
  - `PoltergeistService.exe` `87922ffdc5df8dc1fc363a8f7fa153528e9063c19f933b03ac009e2e75daf765`;
  - `Poltergeist-2.7.0.apk` `73e42a94cce8ae004c4bc02b323425d206e772c187e7fb81fd034574df70fd08`.
- **Instalação e validação local**:
  - assets baixados com `gh release download v2.7.0` e conferidos contra os
    `.sha256`; `Poltergeist.exe` e `PoltergeistService.exe` instalados em
    `C:\Program Files\Poltergeist` por script elevado, `manifest.json`
    atualizado, serviço reiniciado e app desktop aberto de novo;
  - APK do release instalado por cima em `ZF525KRVQQ` (`adb install -r`),
    pacote `2.7.0`/`versionCode 28`;
  - `/health` local em HTTPS com ALPN `http/1.1` respondeu 200 `ok`; cliente
    web em `https://<nome>.ts.net:8765/` com validação de certificado
    respondeu 200 com o HTML do cliente (PIN/touchpad);
  - app Android conectou ao PC (`app conectado: moto g86 5G | 1280px q65
    60fps | video h264`, `video H.264 ativo (h264_qsv)`) e desconectou pelo
    botão **Sair**;
  - `test_version.py` coerente nos cinco lugares; `test_encoder.py`,
    `test_web.py`, `test_tls_cert.py`, `test_trust.py` e `test_wol.py`
    passaram; `ruff check .` limpo e `python -m compileall -q .` ok.
- **Pages online**: HTML novo servido com `?v=2.7.0`; no Edge headless a
  página carregou a release `v2.7.0`, os botões apontando para
  `Poltergeist.exe`, `Poltergeist-2.7.0.apk` e seus `.sha256`, e o texto
  `Versão mais recente: v2.7.0`; API `/releases/latest` retorna `v2.7.0`.

## Rodada — Fase 7, cliente web, confiança e Tailscale (pré-release)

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

- Nada pendente desta release. A tag `v2.7.0` já foi publicada e não deve ser
  reutilizada; correções depois do lançamento saem como patch (`2.7.1`)
  seguindo `RELEASING.md` (incluindo a nova tag e o workflow de release).
- O certificado `trusted.pem` é renovado automaticamente pelo servidor quando
  faltarem menos de 14 dias (com o Tailscale e o CLI disponíveis); para forçar,
  usar **Gerenciar → Renovar certificado** na janela ou apagar/refazer o par.
- O nome MagicDNS, IPs e dados de pareamento do PC ficam fora do repositório;
  consultar com `tailscale status --json` e a pasta de dados local.
- Em builds futuros, se o Maven Central voltar a responder HTTP 429 no job
  `apk`, repetir os jobs falhos com `gh run rerun <id> --failed` (foi o que
  resolveu na 2ª tentativa da `v2.7.0`).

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
