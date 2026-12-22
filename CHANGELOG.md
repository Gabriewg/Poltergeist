# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.0.0/).
O histórico detalhado de cada mudança fica no `git log`.

## [2.8.0] - 2026-12-22

### Adicionado

- **Modo só touchpad (Fase 1)**: o celular vira touchpad relativo (toque,
  rolagem com dois dedos, clique direito e arrastar) e o PC para de
  capturar, codificar e enviar vídeo, voltando ao codec anterior sem
  reconectar.
  - **Servidor**: `{"t":"r","video":"off"}` guarda o codec preferido e entra em
    `_stream_off` (sem captura, encoder nem quadros; ping, cursor, entrada,
    áudio e UAC continuam). O `SCREEN` confirma `codec:"off"` e
    `video_off_ok:true`; `STATS` zera fps/bitrate/custos; `HELLO` aceita
    `video_off:true` para reconexões no modo. Voltar ao codec anterior reusa a
    mesma conexão. O ciclo da captura H.264 foi centralizado em um supervisor
    (commit `7ca401d`): o último pedido vence, timeout não cria segundo feeder
    e os objetos de captura/JPEG só são liberados quando nenhuma sessão usa
    vídeo (`test_touchpad_only.py`, 69 verificações; `test_pipeline.py` foi a
    38).
  - **UAC**: cada quadro da tela segura leva um tag de 64 bits derivado do token
    do pedido atual (`protocol.uac_frame_tag` no campo `ts` do `FRAME` e em
    `MSG_VIDEO_SECURE`, tipo `0x29`). `view_secure` só vale no modo desligado e
    manda apenas quadros seguros, nunca o desktop normal; o aviso inclui
    `uac_req`. App antigo (sem `secure_frame_tag`) continua recebendo
    `MSG_VIDEO` durante o UAC. No app, "Aprovar" só habilita depois de um
    quadro do pedido atual ter sido visto; "Ver tela" mostra a tela segura em
    tela cheia e "Voltar ao pedido" restaura o cartão; sair do app/segundo
    plano limpa o quadro e volta a bloquear até pedir de novo. Testes JVM em
    `UacFrameGateTest`.
  - **App Android**: linha única **Só touchpad: desligado/ligado** no menu `⋯`
    (não persiste ao reabrir o app; sobrevive a queda de conexão enquanto o app
    está aberto), fundo escuro estático com o fantasma azul, gamepad desligado
    e liberado com aviso "precisa do vídeo", botão de som do PC visível no
    modo, aviso "Atualize o Poltergeist no PC para usar o modo só touchpad" em
    servidor antigo, diagnóstico com "Só touchpad (vídeo desligado)" e "Codec
    no PC (stats)", e estado "Só touchpad" com latência no lugar de fps.
  - **CI e documentação**: o CI roda `test_touchpad_only.py` e
    `testDebugUnitTest`; README/README.en atualizados para 646 verificações sem
    celular; medições locais no `docs/andamento.md`.

- **PiP e barra fixa de macros favoritas (Fase 2)**:
  - **PiP só para acompanhar**: botão **PiP** no topo e entrada automática ao
    apertar Home/Apps recentes (`setAutoEnterEnabled` no Android 12+,
    `onUserLeaveHint` no Android 10/11); no PiP ficam só o vídeo e o som do PC
    (se ligado), sem controles, teclado, gamepad, macros ou cartão de UAC. A
    janelinha mostra "Reconectando… (n/10)" ou "Pedido de administrador no PC
    — toque para abrir" (com notificação de UAC) e, ao expandir, o cartão de
    UAC, o banner e os controles voltam. Abrir seletor de arquivos, QR,
    atualização ou Downloads não abre o PiP; falha, desconexão ou chave errada
    fecham o PiP. O modo só touchpad não tem PiP. Manifest com
    `supportsPictureInPicture` e `smallestScreenSize` (`resizeableActivity` já
    validado em tela dividida/rotação no commit `e0657f7`).
  - **Barra fixa de macros favoritas**: estrela em cada macro no diálogo **⋯ →
    Macros** e checkbox **Favorita na barra fixa** no editor (flag `f` no JSON
    `macros`, sem migração). As favoritas aparecem como botões sem faixa de
    fundo, na ordem da lista, sem limite, com rolagem horizontal; um toque
    executa direto e toques repetidos em até 300 ms são ignorados. A barra
    fica acima da barra inferior (ou no rodapé com ela oculta) e some sem
    favoritas, no PiP, no modo só touchpad, com teclado aberto (acompanha as
    insets do IME), com gamepad ligado e durante UAC, empurrando teclas, menus,
    cartão de UAC e botão mostrar para não sobrepor.
  - **Testes e documentação**: `PipRulesTest` (4 testes) e
    `MacroFavoritesTest` (4) somam-se ao `UacFrameGateTest` (3) = 11 testes
    JVM no `testDebugUnitTest` do CI; validação real no SM-A225M (PiP em H.264
    e JPEG, áudio do PC no PiP, reconexão e esgotamento de tentativas no PiP,
    barra/favoritas/rolagem/gamepad/teclado, tela dividida/rotação e UAC
    simulado no PiP; UAC real com `consent.exe` no PiP fica pendente de uma
    aprovação física no PC). Verificação curta confirmou o codec esperado
    recebendo vídeo no PiP em H.264 e JPEG; as medições longas de 10 min da
    Fase 2 não foram feitas a pedido do usuário. Sem mudança no servidor nem
    no protocolo; README/README.en e `docs/andamento.md` atualizados.

### Corrigido

- **Cursor lento/travado no modo só touchpad**: o app agora soma os deltas
  relativos pendentes entre os flushes de ~8 ms (`MoveQueue`), em vez de guardar
  só o último evento e descartar o deslocamento intermediário; o servidor
  aplica o movimento relativo em pixels exatos sobre o desktop virtual
  (`wininput.Mouse.move_rel` com resto fracionário e posição absoluta convertida
  para o pixel certo), sem depender da velocidade do ponteiro do Windows.
  `RemoteView.setCursor` só redesenha a view quando há conteúdo (quadro ou
  vídeo), sem invalidar 60 vezes por segundo no modo só touchpad.
  `MoveQueueTest` (3 testes JVM) e casos de movimento relativo em
  `test_gamepad.py` cobrem o comportamento.

## [2.7.0] - 2026-12-18

Primeira versão publicada depois da 2.5.5. Reúne o lote da Fase 6 (2.6.0
interna), o da Fase 7 e as mudanças recentes de codecs, qualidade manual e
desempenho.

### Alterado

- **H.264 passa a ser o padrão; HEVC vira "Economia de dados" opcional**:
  - `server/h264.py`: `HEVC_ENCODER_CANDIDATES` agora só tem encoders por
    hardware (`hevc_qsv`, `hevc_nvenc`, `hevc_amf`); `libx265` continua apenas
    no encoder de baixo nível/testes e `--encoder libx265` não habilita HEVC. O
    H.264 continua preferindo hardware (`h264_qsv`, `h264_nvenc`, `h264_amf`)
    antes de `libx264`.
  - `server/server.py`: em `auto` o codec inicial é H.264; HEVC só com
    `data_saver: true` no `HELLO` (ou `--video hevc`), capacidade HEVC do
    aparelho (`hevc_decode` ou `"hevc"` em `video`) e encoder HEVC por hardware.
    `SCREEN` anuncia `data_saver_ok` e `data_saver`; `{"t":"r","video":"hevc"}`
    liga a opção (e cai para H.264 se faltar encoder/decoder) e
    `{"t":"r","video":"h264"}` volta ao padrão desligando `data_saver`. Queda
    de HEVC em tempo de execução desliga `data_saver`. Apps antigos (sem
    `data_saver`/`hevc_decode`) seguem em H.264/JPEG, e o app novo mantém
    `hevc` fora da lista `video` com a opção desligada (servidor antigo não
    escolhe HEVC sozinho).
  - App Android: nova opção **Economia de dados: desligada/ligada/indisponível**
    no menu Mais (`dataSaverBtn`, preferência `data_saver` persistida, alpha
    0.45 e aviso explicativo quando indisponível, sem tom vermelho). O `HELLO`
    envia `hevc_decode` e `data_saver`; `RemoteClient.requestHevc()` troca para
    HEVC e `requestH264()` volta ao H.264. `MainActivity` só habilita com
    `data_saver_ok` do servidor e decoder HEVC no aparelho, desliga a
    preferência se o PC cair para H.264/JPEG e mostra o estado no diagnóstico.
  - Testes: `server/test_encoder.py` cobre a nova política (H.264 padrão,
    `data_saver`/`hevc_decode` estritos, app antigo, candidatos HEVC só
    hardware, `SCREEN.data_saver_ok`, `r video` e fallback desligando
    `data_saver`), totalizando **97** verificações no encoder e **565** sem
    celular (+ **157** do serviço); `test_magicdns.py` ajustado ao
    `_screen_payload` novo.
  - Documentação (`README.md`, `README.en.md`, `docs/andamento.md`,
    `docs/fase-6.md`) atualizada com a nova política e as contagens.

### Removido

- **Ajuste automático de qualidade de vídeo**: o servidor não altera mais
  resolução, fps nem bitrate sozinho. Foram removidos `server/quality.py`
  (`QualityGovernor`), `server/test_quality.py`, o passo no CI, a escada de
  resolução/AIMD e os pop-ups de troca automática no app Android. O preset
  escolhido pelo usuário (app ou cliente web) é aplicado exatamente como
  pedido; o RTT do ping continua sendo coletado apenas para diagnóstico.
  Compatibilidade: `SCREEN` deixa de mandar a chave opcional `auto` (apps
  antigos ignoram a ausência; novos não mostram mais o aviso) e o servidor
  segue aceitando `rtt` no ping só para telemetria.

### Corrigido

- **Queda de FPS no vídeo (modo 60 fps e 30 fps)**:
  - `Server._sleep_until` (cursor a 60 Hz e esperas do loop de vídeo) e
    `Grabber._feeder_wait` (pacing da thread de captura) deixaram de fazer
    busy-wait no último milissegundo e usam `asyncio.sleep`/`Event.wait`.
    O spin segurava o GIL e roubava CPU do encode/captura; com HEVC (encode
    mais caro) o 60 fps caía para ~20–30 fps e o 30 fps para ~18–20 fps mesmo
    com o timer de 1 ms (`timeBeginPeriod(1)`) já ativo.
  - O fallback DXGI não desliga mais a GPU para sempre
    (`_gpu_disabled = True`) após erro de criação/`grab` ou mismatch ao
    apagar/acender o monitor: volta a tentar em 2 s (sem output criado) ou 5 s
    (outputs sem correspondência), limpa o mapa de outputs e loga o mismatch
    uma única vez por episódio.
  - `server/test_pipeline.py` cobre o retry do DXGI (mismatch, erro de
    criação e recuperação). Medições com animação real em 1280x720, QSV,
    i5-8265U: HEVC 30 fps ~29–30 (antes ~18–20), HEVC 60 fps ~41–56 (antes
    ~20–30) e H.264 60 fps ~52–56; HEVC continua mais pesado que H.264.

### Fase 7 — Controles de confiança, cliente web e Tailscale

#### Adicionado

- **Fase 7 — Controles de confiança** (itens 7.1 a 7.6):
  - **Aprovação no PC, confiança temporária e bloqueio** (`server/trust.py`,
    `trust.json`): aparelhos novos podem esperar aprovação do usuário do PC,
    com confiança temporária, bloqueio por aparelho/IP, limites de sessões e
    duração e cartão **CONFIANÇA** na janela desktop; opções `--require-approval`,
    `--trust-minutes`, `--max-sessions`, `--session-minutes` e
    `--forget-devices`.
  - **Biometria no app** para conectar/parear e **aprovação pendente** com
    contagem regressiva na tela.
  - **Modo viagem** (`travel_mode`): servidor só aceita Tailscale/USB, descoberta
    UDP fica muda, QR prefere o IP do Tailscale.
  - **Alerta de nova rede**: o PC avisa na janela/bandeja quando um aparelho
    pareado conecta de um IP novo; o app avisa ao trocar Wi-Fi/dados/VPN e os
    guias do README documentam Tailscale.
  - **Cliente web no navegador**: HTTP/HTTPS e WebSocket na mesma porta TLS do
    app via ALPN `http/1.1` (`https://IP-DO-PC:8765/`), com WebCrypto para o
    PIN, vídeo JPEG, mouse/teclado/rolagem e os mesmos controles de confiança,
    bloqueio, modo viagem e limites do app Android; funciona no Safari do
    iPhone/iPad e em navegadores atuais. Assets em `server/web/` e linha
    **NO NAVEGADOR** / **Abrir no navegador** na janela desktop, com a mesma
    identidade visual do site e do app (azul-noite, fantasma em pixel art,
    estrelas e Pixelify Sans local).
  - **Paridade do cliente web com o app**: modo Toque/Touchpad com gestos
    (toque clique, segurar arrasta, dois dedos rolam, toque duplo e dois dedos =
    direito), sensibilidade 0,5–3,0× persistida; painel de teclas com
    modificadores e teclas especiais; macros no mesmo formato do app (até 24
    passos, `wait:` e `texto:`); ajustes com 7 presets, latência mínima, apagar/
    acender monitor e área de transferência manual e automática (o modo
    automático preenche o campo com o texto do PC; o envio local continua
    manual); som do PC por Opus + WebCodecs `AudioDecoder`. Sem WOL, arquivos
    ou UAC no cliente web.
  - **HTTPS confiável no navegador (Tailscale/Let's Encrypt)**: com o Tailscale
    ligado, **Ativar HTTPS confiável** no cartão SERVIDOR pede ao
    `tailscale cert` um certificado Let's Encrypt para o nome MagicDNS
    (`<pc>.<tailnet>.ts.net`), valida SAN/chave/validade e grava em
    `trusted.pem`/`trusted.key` (opcional; renovado perto de vencer). O
    servidor troca o certificado por SNI só quando o navegador abre o nome
    `.ts.net`, então o aviso de conexão não segura some; o app Android e
    conexões por IP continuam no certificado autoassinado com pinning SPKI
    (o app também aceita um certificado de CA pública válido para o nome DNS
    conectado). Janela com status/ativação/remoção e aviso de como habilitar
    **HTTPS Certificates** no painel do Tailscale. Validado com certificado
    Let's Encrypt real emitido pelo Tailscale, aberto no Edge/iPhone sem aviso,
    mantendo o autoassinado por IP e no app Android (pinning SPKI).
  - **Wake-on-LAN**: o servidor anuncia `wol_macs` no `SCREEN` e na descoberta
    UDP; o app guarda os MACs por perfil e oferece o botão **Ligar PC
    (Wake-on-LAN)**, enviando o pacote mágico em broadcast (portas 9 e 7).
- Testes novos `test_trust.py` (114 verificações), `test_web.py` (38),
  `test_wol.py` (27) e `test_tls_cert.py` (72); CI atualizado.

#### Alterado

- `security.build_ssl_context` anuncia ALPN `http/1.1`; clientes sem ALPN
  (app e clientes antigos) continuam no protocolo binário de sempre.
- `server/Poltergeist.spec` empacota a pasta `web`; `.gitignore` ignora
  `server/trust.json`.
- Documentação: README/README.en com cliente web, Wake-on-LAN e Fase 7;
  `docs/fase-7.md` registra os seis itens.

### Fase 6 — Latência, vídeo HEVC opcional e reconexão

#### Adicionado

- **Perfil "Latência mínima"** (menu **?** do app, persistido e enviado no
  `HELLO`): com o perfil ligado o QSV (H.264 e HEVC) usa `async_depth=1`, sem
  fila extra de quadros entre captura e encode. Ligar/desligar em tempo real
  reabre o encoder e pede um IDR/IRAP; apps antigos não enviam o campo e
  continuam no perfil padrão.
- **Vídeo HEVC opcional**: o app anuncia `hevc` no `HELLO` quando o MediaCodec
  do aparelho suporta `video/hevc`; o HEVC só é usado quando o usuário liga
  **Economia de dados** e o PC tem encoder HEVC por hardware (`hevc_qsv`,
  `hevc_nvenc` ou `hevc_amf`), com queda automática para H.264 e depois JPEG se
  o decoder do aparelho ou o encoder falhar. O bitstream reaproveita
  `0x17 VIDEO_H264`; o `0x18 VIDEO_CONFIG` leva o marcador `0x01` antes de
  VPS/SPS/PPS. Apps antigos nunca recebem HEVC e servidores antigos continuam
  vendo só H.264/JPEG.
- **Reconexão instantânea**: a thread de captura H.264 e o encoder sobrevivem
  por 10 s depois de uma queda; se o app voltar nesse período o stream continua
  de onde estava. O último IDR/IRAP (com CSD e resolução, por codec) fica em
  cache por 10 s e é reenviado na reconexão antes de pedir um novo keyframe.
- **Cursor independente do vídeo**: o servidor envia `0x03 CURSOR` a ~60 Hz
  quando a posição muda, sem esperar o próximo quadro (inclusive com a tela
  parada e no UAC). O cabeçalho de `0x17` continua levando a posição por
  compatibilidade.
- **Entrada coalescida no app**: movimentos pendentes são drenados a cada ~8 ms
  e cliques/teclas/rolagem dão flush antes de sair, preservando a ordem; a
  escrita no socket agrupa o que estiver na fila em um único flush.
- **Diagnóstico (HUD)**: o servidor manda `0x1E STATS` a cada 1 s (fps real/alvo,
  kbps real/alvo, encode, captura, grab, fila de envio, RTT, codec, encoder e
  resolução) e `0x1F INPUT_ACK` ecoando o `ts` de eventos discretos. O menu **? →
  Diagnóstico** (ou tocar no status) mostra os números do PC, o RTT do ping, o
  RTT do último evento de entrada e o fps medido no app.
- **PC acordado e monitor apagado**: enquanto há sessão autenticada o servidor
  renova `SetThreadExecutionState` para o Windows não suspender nem apagar o
  monitor por inatividade. O item **Apagar tela do PC** / **Acender tela do PC**
  (menu **?**) envia `{"t":"display","off":true|false}` e apaga/acende o
  monitor físico via `WM_SYSCOMMAND`/`SC_MONITORPOWER`.

#### Alterado

- **Codificação H.264/HEVC**: VBV/CBR aproximado (`max_bit_rate` e
  `rc_buffer_size` de 0,5 s) em todos os encoders; `libx264` e `libx265` usam
  `intra-refresh=1` (sem IDR gigante periódico, mantendo keyframe explícito) e
  modo zero-latency.
- **Conversão de cor mais rápida**: buffer intermediário de resize reaproveitado
  por stream (recriado só quando muda resolução/canais) e montagem direta do
  NV12 com `cv2.merge` na view do plano UV; ~27-34% mais rápida em 1080p→720p.
- **Testes**: 18 suítes standalone com **565** verificações sem celular (mais
  as **157** do serviço) cobrindo encoder/HEVC/conversão, cursor, diagnóstico,
  reconexão, energia, confiança, cliente web, Wake-on-LAN e HTTPS confiável.
  `ruff check .`, `python -m compileall -q .` e `:app:compileDebugKotlin` passam.

## [2.5.5] - 2026-12-16

### Corrigido

- **Menu ⋯ na horizontal**: com 7 itens (Qualidade, Monitor, Teclas de atalho,
  Área de transferência, Som do PC, Recentes e Macros), o menu passava da
  altura da tela em paisagem e a última linha (**Macros**) ficava esmagada e
  invisível. O menu agora rola, mantendo todas as linhas clicáveis.
- **Página do site**: instrução de pareamento corrigida (**Parear com QR Code**)
  e prints da janela do PC e do celular atualizados sem dados pessoais (nomes,
  IPs, chave pública, QR e log substituídos por dados genéricos).

## [2.5.4] - 2026-12-16

### Adicionado

- **Fantasminha personalizável por perfil**: a tela inicial ganhou o botão
  **Personalizar fantasminha**, com 10 opções (Clássico, Cafezeiro, Caveira,
  Cowboy, Energético, Feliz, DJ, Estiloso, Nerd e Raivoso). A escolha é salva
  separadamente em **Casa** e **Fora** e aparece na capa do menu, no avatar do
  último PC e na bolha que confirma a troca. Sem escolha salva, o perfil usa o
  Clássico.
- **Avisos temáticos no app**: a troca de perfil e de fantasminha usa uma bolha
  escura com brilhos no lugar do *toast* branco, com o nome do perfil e o ícone
  escolhido.

## [2.5.3] - 2026-12-15

### Segurança e robustez

- **Revisão de segurança** do servidor, do app, do serviço do Windows,
  workflows e histórico do Git: sem segredos no repositório e sem mudanças de
  protocolo (app e servidor 2.5.2 continuam compatíveis).
- **Android — tráfego em texto claro desligado**: o manifesto agora fixa
  `android:usesCleartextTraffic="false"` (todo o tráfego já é TLS 1.3 e a
  consulta de atualização usa HTTPS).
- **Android — descoberta UDP**: a porta anunciada precisa estar entre 1 e
  65535 e o nome do PC é limitado a 64 caracteres (com fallback para o IP).
- **Android — consulta de atualização**: a leitura da resposta da API do GitHub
  tem teto de 64 KB, em vez de ler qualquer corpo até o fim.
- **Servidor — nomes de aparelho sanitizados**: nome vindo no `HELLO` passa por
  filtro que remove caracteres de controle e bidirecionais e limita a 32
  caracteres antes de ir para log, bandeja, título da janela e `devices.json`
  (evita forjar linhas de log).
- **Servidor — entrada malformada não derruba a sessão**: campos numéricos de
  `INPUT` rejeitam `NaN`/`inf`, booleanos e texto inválido (com limites para
  coordenadas e rolagem); lista de modificadores aceita no máximo 4 chaves
  conhecidas; `count`, dimensões, taxa, bitrate e monitor usam validação com
  limite; e uma mensagem `INPUT` que não seja objeto JSON é ignorada.
- **Testes**: novos casos em `test_pair.py` (sanitização de nome do aparelho) e
  `test_quality.py` (campos malformados, `NaN`/`inf`, modificadores e limites),
  totalizando **190** verificações automáticas sem celular (28 de pareamento e
  43 de qualidade adaptativa). `SECURITY.md` atualizado para a 2.5.3.

## [2.5.2] - 2026-12-15

### Corrigido

- **Vídeo congelava em 0 fps depois de um UAC** (`tela protegida` detectada por
  engano, agente recusando com `not_uac` e encerrando no meio de um `CAPTURE`).
  O laço de vídeo esperava o link da tela segura sem limite e ficava preso até
  reiniciar o servidor. Agora a captura da tela segura tem timeout de 2 s, o
  acesso ao link tem limite de 3 s, e um watchdog de 8 s sem quadros solta o
  link e volta ao vídeo normal (`tela segura sem quadros; voltando ao video
  normal`). A subida da thread de captura H.264 também tem limite de 5 s.
- **Captura nativa durante a tela segura**: a thread de captura H.264 e o pool
  de JPEG não chamam `dxcam`/`mss` enquanto a área de entrada é segura (aviso do
  monitor de proteção e sonda própria a cada 0,25 s). Ao normalizar, a própria
  thread solta a câmera e reabre o duplicador; uma chamada presa na troca de
  desktop não congela mais o vídeo.
- **Encoder preso não derruba o resto**: o encode H.264 roda em executor
  próprio (`_enc_pool`), separado da captura. Três timeouts de encode seguidos
  (2 s cada) caem para JPEG em vez de esperar para sempre.
- **Sem lock nem I/O no laço de vídeo**: `snapshot()`, `caps()`,
  `video_active()` e `input_allowed()` do link seguro leem sem lock;
  `installed()` consulta o SCM em thread; `refresh_caps()`, `monitors()` e
  `invalidate_video()` rodam em thread com limite; o `SCREEN` usa capacidades em
  cache.
- **Watchdog de travamento (`server/stallwatch.py`)**: se o loop do servidor ou
  a captura pararem por mais de 4 s, as pilhas de todas as threads vão para o
  log (`vigia: loop/captura parado…`) e a thread de captura é reiniciada em uma
  geração nova. Uma thread antiga presa em chamada nativa não publica quadros
  nem fecha a câmera da geração atual; se não encerrar em 3 s, os objetos são
  abandonados em vez de reaproveitados.
- Removido o caminho antigo `Grabber.capture_h264`/`_capture_h264` (captura e
  encode no mesmo worker), que não era mais usado.

## [2.5.1] - 2026-12-15

### Alterado

- Avisos do UAC remoto mais curtos ("⚠ UAC remoto ativo ✕", "Expira em 30s.",
  "Segure 1 s para aprovar.") e o cartão pergunta "Permitir esta alteração no
  PC?". Tocar no aviso do modo UAC o oculta até a próxima conexão, mesmo com o
  modo ativo.

### Removido

- Suporte a **TalkBack**: o app não traz mais descrições de acessibilidade
  (`contentDescription`), regiões "ao vivo", título de painel no cartão de UAC
  nem o diálogo de confirmação do **Aprovar** por leitor de tela/teclado.
  **Aprovar** continua exigindo segurar o botão por 1 s.

## [2.5.0] - 2026-12-14

### Adicionado

- **UAC semântico**: com o interruptor `uac` ligado no PC, o agente lê o
  `consent.exe` por UI Automation (título, textos, programa, editor, caminho e os
  botões reais) e o celular mostra um cartão com o que está pedindo elevação.
  **Negar** responde com um toque; **Aprovar** exige segurar o botão por 1 s. A
  decisão invoca o botão de verdade do Windows (`InvokePattern`, com
  `LegacyIAccessible` de reserva) e vale só para o prompt que o app viu — um
  pedido novo recusa a decisão anterior (`uac_changed`).
- **Serviço — Fase 4**: `server/service/uia.py` (COM puro via `ctypes`, sem
  dependências novas), mensagens internas `UAC_INFO`/`UAC_DECIDE`/`UAC_RESULT` e
  `0x1B UAC` no protocolo externo, com `uac_req` no `INFO` do aviso.
- Contagem regressiva no cartão (`expires_in`, 60 s), botão **Atualizar** quando
  a leitura falha e limite de 3 decisões por prompt com 1 s de intervalo.
- **Som do PC no celular**: item **Som do PC** no menu **⋯** (desligado por
  padrão) captura o áudio de saída por **WASAPI loopback** no processo do
  servidor e envia **Opus 48 kHz/estéreo** a 64 kbps em quadros de 20 ms
  (`0x1C AUDIO`/`0x1D AUDIO_CFG`). O app decodifica com **MediaCodec** e toca em
  **AudioTrack**; pacotes atrasados são descartados em vez de acumular latência.
  Sem dispositivo de saída o PC responde `ok:false` e o vídeo continua normal.
- **Pipeline de vídeo H.264**: a captura passou para uma thread própria que
  mantém só o quadro mais novo, enquanto o encode roda em outra. Captura e
  encode ficam sobrepostos e, se o encoder atrasar, o quadro velho é descartado
  em vez de enfileirado, então a taxa passa a ser limitada pelo mais lento dos
  dois. A conexão é avisada quando chega quadro novo, sem esperar o intervalo
  inteiro. O caminho JPEG/UAC continua serial. A qualidade adaptativa agora
  considera o maior custo entre captura e encode (antes só o encode) e cai de
  1080p60 para 720p60/720p30 quando não cabe no intervalo.
- **Qualidade adaptativa pela latência**: o app manda o RTT medido junto do ping
  (`{"t":"ping","ts":…,"rtt":…}`) e o servidor, a cada 2 s de vídeo, desce um
  degrau (bitrate a 70% e depois 30 fps, piso de 1,5 Mbps) quando o RTT passa de
  220 ms e sobe de volta ao preset depois de seis janelas abaixo de 90 ms. App
  antigo (sem `rtt`) continua usando o backlog local como sinal e não sobe
  sozinho. Histerese entre 90 e 220 ms evita oscilar.
- **Macros (atalhos personalizados)**: menu **⋯ → Macros** no app, com nome e
  uma sequência de passos por linha (`ctrl+shift+esc`, `text: oi`, `wait: 300`).
  A macro roda no PC a partir de uma única mensagem `INPUT`
  (`{"t":"macro","s":[…]}`), com 30 ms entre teclas; limites de 24 passos e 2 s
  por macro, e recusa durante o UAC. Fica salva no celular e app antigo continua
  igual (nunca manda esse tipo).
- **Recentes e MagicDNS**: menu **⋯ → Recentes** e botão **Recentes** na tela
  de conexão com os últimos 8 PCs (um toque reconecta, toque longo remove; salvo
  só no celular, sessão USB não entra). O servidor lê o nome do próprio PC no
  Tailscale uma vez (`tailscale status --json`, `Self.DNSName`) e anuncia como
  `dns` no `SCREEN`; o app guarda e oferece “Conectar pelo nome do Tailscale”,
  além de sugerir o nome na dica de falha e explicar quando o nome não resolve
  (Tailscale/MagicDNS desligado no celular). Sem Tailscale/CLI/timeout a chave
  não aparece e nada muda; servidor antigo não manda e app antigo ignora.

### Corrigido

- **Estalos ao ligar o som**: o `AudioTrack` começava a tocar com o buffer
  vazio e só 100 ms de folga, então o começo saía aos estalos (até 10
  *underruns* na primeira década de segundos). Agora o buffer tem ~160 ms e a
  reprodução espera 9 pacotes na fila antes de começar; medido no Moto G86, os
  *underruns* ficaram em 0 durante 30 s de reprodução contínua.

- **Som do PC "estourado"**: o WASAPI entrega o mix como **float32** dentro de
  `WAVEFORMATEXTENSIBLE`, mas as structs do `ctypes` não eram `_pack_`, então o
  `SubFormat` era lido 4 bytes depois do lugar certo e o `float` acabava tratado
  como inteiro de 32 bits — o app recebia ruído no lugar do som (picos no teto,
  descontinuidades em ~5% das amostras). Agora o formato é lido nos offsets do
  Windows (`WAVEFORMATEX` 18 bytes, `WAVEFORMATEXTENSIBLE` 40 bytes, `SubFormat`
  em 24) e a conversão float → s16 sai limpa. `test_audio.py` ganhou regressão
  com os bytes reais de uma placa 48 kHz/estéreo.

- **Som do PC mudo no Android**: o decodificador Opus do aparelho
  (`c2.android.opus.decoder`) espera três buffers de configuração antes dos
  pacotes — `csd-0` (OpusHead), `csd-1` (atraso do codec) e `csd-2` (pre-roll de
  busca). O app mandava só o `csd-0`, então o decodificador tratava os dois
  primeiros pacotes de áudio como esses valores, lia bytes de áudio como
  nanossegundos e passava a descartar tudo o que decodificava: o
  `AudioTrack` ficava em silêncio (standby, `FrmRdy 0`). Agora o `csd-1`
  (6,5 ms = pre-skip de 312 amostras) e o `csd-2` (80 ms) vão no formato e o
  som toca de verdade.

- **"Este PC não conseguiu capturar o som"**: o aviso aparecia também quando o
  servidor no PC era anterior ao áudio (não manda `audio_ok`), culpando o
  dispositivo de som do PC por um servidor desatualizado. Agora o app distingue
  os dois casos: sem a chave, o item vira **Som do PC: atualize o servidor** e o
  toque explica que é a versão do Poltergeist no PC que precisa ser atualizada;
  com a chave e `audio_ok:false`, continua a mensagem de captura indisponível.

- **Cartão de UAC intermitente**: três defeitos explicavam o cartão que sumia.
  (1) Trocar o `Poltergeist.exe` sem reinstalar o serviço deixava o
  `manifest.json` com o hash antigo, e o broker recusava o cliente
  (`bad_hash`), devolvendo `erro 233` a cada leitura do UAC. (2) O `uac_req`
  só era anexado ao aviso quando o `snapshot()` do link já marcava `uac=True`;
  como o link sobe depois da detecção do desktop seguro, o aviso saía com
  `uac=false` e o app ficava no banner sem cartão. Agora o servidor pergunta
  ao agente sempre que há link — ele é a autoridade sobre o `consent.exe`.
  (3) A leitura por UI Automation segurava o lock do `CAPTURE` e travava o
  loop do vídeo por até 8 s, então o aviso com os detalhes nunca saía e o
  espelho congelava. A leitura agora tem limite de 2 s e, se estourar, o
  cartão é enviado em segundo plano (`MSG_UAC` `info` e `INFO` com `uac_req`).

### Hardening

- **Desligamento por ociosidade**: `PoltergeistService.exe --set-idle MIN`
  (0/`off` desativa) faz o broker gravar `enabled=false` depois de `MIN` minutos
  sem nenhum cliente nem mensagem no pipe (checado a cada 15 s, entre conexões).
  O evento fica no `service.log` e o celular não consegue religar o modo — um
  novo uso exige o PC (opt-in). As capacidades anunciam `idle_minutes` e o app
  mostra no banner “desliga sozinha após N min sem uso”.

### Acessibilidade

- **Textos em recursos**: os rótulos e dicas da tela principal, da barra remota,
  dos menus e do cartão de UAC saíram do layout e foram para
  `res/values/strings.xml`. Os botões do cartão usam as mesmas strings nos
  estados “Segurando…”, “Aprovando…” e “Negando…” definidos no código.
- **TalkBack**: o campo de estrelas e o fantasma do fundo ficaram marcados como
  decorativos (`importantForAccessibility="no"`); os avisos de tela protegida,
  o banner de UAC e o status usam `accessibilityLiveRegion="polite"`, e o cartão
  de UAC tem `accessibilityPaneTitle`. Símbolos (`×`, `⋯`, `▾`, `▴`) têm
  descrição própria (“Fechar”, “Mais opções”, “Esconder/Mostrar os controles”).
- **Aprovar pelo TalkBack**: o botão de aprovar responde a `performClick`
  (TalkBack e teclado) com um diálogo de confirmação; o "segurar 1 s" continua
  valendo para o toque, que é o que impede uma aprovação acidental. A superfície
  de vídeo também chama `performClick` no toque, e o cartão de UAC fica fora do
  aviso do lint por decisão explícita (o gesto de segurar é intencional).
- **Fonte grande**: `RemoteButton`, `MenuRow` e `InputField` passaram de altura
  fixa para `wrap_content` com `minHeight` e preenchimento vertical; os botões
  principais (Conectar, Parear, Procurar, UAC, sair) também crescem com o texto
  em vez de cortá-lo.

### Mudado

- **Backup e ícone**: as regras de `dataExtractionRules`/`fullBackupContent`
  excluem tudo (perfis, credenciais, macros e arquivos não saem do aparelho) e o
  ícone adaptativo ganhou a camada monocromática usada pelos temas do Android 13.
- Com o cartão semântico na tela, a pergunta genérica de UAC (Fase 3) não
  aparece: decidir pelos botões reais é a própria confirmação. Toques no espelho
  ficam bloqueados enquanto há um cartão ativo.
- Se a leitura do `consent.exe` falhar ou os botões não forem reconhecidos, o
  app avisa e mantém o espelho atual (toque por coordenada), sem escolher botão
  no escuro.
- **Release**: o `PoltergeistService.exe` agora é compilado no mesmo workflow e
  publicado junto do `.exe` e do APK, com SHA-256 próprio e a mesma trava de
  versão (a tag confere também `service_version_info.txt`).

### Notas

- **Compatibilidade**: app e servidor antigos continuam funcionando — toda chave
  nova do protocolo é opcional e o campo ausente vale como "recurso desligado".
  O Som do PC e o cartão de UAC pedem o `.exe` desta versão no PC; sem ele o app
  avisa em vez de mostrar o recurso.
- **Assinatura**: os `.exe` não têm Authenticode, então o Windows pode avisar
  "editor desconhecido" ou SmartScreen. Confira o SHA-256 publicado na release
  com `Get-FileHash` antes de abrir.
- **Serviço do Windows (UAC)**: continua opcional, desligado por padrão e só é
  habilitado no PC. A Fase 4 (aprovar pelo celular) está implementada e passa
  nos testes automatizados; a validação manual no PC real está registrada como
  pendente no `RELEASING.md` e não afeta quem não instala o serviço.

## [2.4.2] - 2026-12-13

### Adicionado

- **Último PC em um toque**: depois da primeira conexão, a tela inicial mostra um
  cartão com o nome do PC, o modo usado (Rede/USB), o endereço e há quanto tempo
  foi a última sessão. **Conectar** reconecta na hora; sem credencial salva, o
  botão vira **Parear com QR Code**.
- **Alternância Rede/USB** sem redigitar o IP: o botão **USB** preenche
  `127.0.0.1:8765` (com o lembrete do `adb reverse`) e o botão **Rede** devolve o
  último endereço de rede do perfil.
- **F1–F12 completos** no painel de teclas especiais.

### Mudado

- Alvos de toque maiores: barra inferior e painel de teclas em 40 dp, linhas de
  menu em 48 dp, com descrições de acessibilidade nos botões principais.
- README sincronizado com as fases 2 e 3 do serviço, as limitações atuais do UAC
  e o novo fluxo de conexão.

## [2.4.1] - 2026-12-13

### Adicionado

- **Alerta de UAC no celular**: quando um pedido de administrador abre no PC, o
  celular vibra com dois pulsos (distintos de uma notificação comum) e, se o app
  estiver fora da tela, recebe uma notificação de alta prioridade — o UAC expira
  sozinho em cerca de dois minutos. Tocar na notificação volta ao app já com a
  confirmação aberta; a notificação desaparece quando o pedido termina, quando
  você volta ao app ou ao desconectar. A permissão de notificação passa a ser
  pedida na primeira conexão.
- A vibração respeita apenas o **Não Perturbe em silêncio total**: com o toque
  em silêncio (ou no modo vibrar), o aviso continua vibrando.

### Mudado

- **Barra inferior compacta**: `Toque`, `Teclado`, `Arquivos`, `⋯` e `▾`.
  `Arquivos` abre um menu que sobe com **Enviar arquivos** / **Enviar pasta**, e
  `⋯` reúne **Qualidade**, **Monitor**, **Teclas de atalho** e **Área de
  transferência**. Os menus escurecem o vídeo e fecham com um toque fora; abrir
  um fecha o outro e também o painel de teclas.
- **Diálogos no visual do app**: todos os popups usam o painel escuro
  arredondado, título na fonte do app e botões no acento. O campo do link de
  pareamento e os botões internos da área de transferência seguem o mesmo estilo.

## [2.4.0] - 2026-12-13

### Adicionado

- **Esqueleto do serviço do Windows (`SYSTEM`) para UAC e janelas elevadas**
  (Fase 1, atrás de flag desligada por padrão): host do SCM em Python/`ctypes`,
  named pipe local com `PIPE_REJECT_REMOTE_CLIENTS` e
  `FILE_FLAG_FIRST_PIPE_INSTANCE`, DACL por SID, validação de PID/sessão/SID/
  caminho/hash, HELLO/PING e auditoria. O broker **não** captura tela nem injeta
  entrada nesta fase: `CAPTURE`, `INPUT` e `DESKTOP` são recusados com `ERROR`,
  e as capacidades anunciadas são todas `false`. A rede continua fora do
  processo privilegiado e o serviço é opt-in, instalado por elevação explícita.
- **Build e testes do serviço**: `server/PoltergeistService.spec`,
  `server/build-service.bat` e `server/test_service.py` (enquadramento,
  protocolo, SDDL, identidade, configuração, máquina de estados do broker e
  round-trip real no pipe). O CI roda os testes sem admin.
- **Fase 2 do serviço: UAC somente leitura e janelas elevadas** (ainda opt-in e
  desligada por padrão): agente na sessão ativa, criado sob demanda pelo broker
  e encerrado quando não há cliente (invariante I4); captura do desktop seguro
  **somente** quando o primeiro plano é o `consent.exe` do UAC (`LogonUI.exe` e
  `Win+L` continuam bloqueados e não transmitem nada); entrada em janelas
  elevadas quando o interruptor `elevated` está ligado; `STOP`/desligamento
  derrubam o caminho privilegiado. O clique no UAC continua recusado
  (`--set-uac on` não é aceito) até a Fase 3. O broker passa a acompanhar a
  sessão do console e recria o pipe na troca de usuário, e o `SCREEN` anuncia
  `secure_ok`/`secure_uac_ok` para manter compatibilidade com app e servidor
  antigos.
- **Fase 3 do serviço: aprovação remota de UAC** (opt-in, desligada por
  padrão): `--set-uac on` só é aceito com `enabled` e `elevated` ligados e
  imprime o aviso de risco; o agente libera `INPUT` no `consent.exe` apenas com
  os três interruptores, relê a configuração a cada pedido e recusa na hora se
  o `uac` for desligado. Cada bloco de entrada no UAC é auditado no
  `service.log` (sem conteúdo de texto), e uma rajada acima de 8 eventos de
  decisão por segundo volta `rate_limited`. O broker ganhou `CAPS` (0x15) para
  informar os interruptores sem criar agente, e o `SCREEN` anuncia
  `secure_uac_input_ok`/`secure_elevated_input_ok`.
- **App: confirmação e banner da aprovação de UAC.** O celular só envia
  toque/tecla ao UAC depois de uma confirmação explícita **por prompt**
  (“Permitir” ou “Só visualizar”); enquanto a aprovação remota estiver ligada no
  PC, uma faixa vermelha permanente fica visível, e o aviso de janela elevada
  deixa de dizer que os cliques são ignorados quando o controle está ativo.
- **Testes da Fase 3** em `server/test_service.py`: capacidades com os três
  interruptores, `CAPS` sem agente, `INPUT` aceito no UAC, recusa sem
  `elevated`, limite de rajada e token bucket.
- **App: volta ao H.264 depois do UAC.** O quadro do UAC chega em JPEG mesmo com
  H.264 selecionado; ao sair do UAC, o primeiro `VIDEO_CONFIG` reativa o vídeo
  externo para o bitmap congelado não cobrir mais a imagem.
- **Testes da Fase 2** em `server/test_service.py`: protocolo de
  `CAPTURE`/`FRAME`/`DESKTOP_INFO`/`INPUT_ACK`, SDDL do agente, gate
  `consent.exe`/`LogonUI.exe` com backend falso, interruptor em tempo real e
  conversão BGRA → JPEG.
- **Decisão D5** no projeto do serviço: Python 3.12 + `ctypes`, sem `pywin32` e
  sem .NET.

### Corrigido

- **Reconexão com a tela segura ativa**: com um UAC aberto, tentar reconectar
  podia morrer em `timeout esperando o HELLO`. A lista de monitores dividia o
  worker único das capturas e estourava o tempo na troca de desktop; agora o
  servidor usa a última lista boa e registra à parte o timeout de abertura da
  sessão. Encontrado na validação manual da Fase 3.
- **Banner e confirmação de UAC presos**: quando o servidor limpava o aviso com
  `warn:""`, o app só resetava o estado se o tipo fosse `secure_desktop`, e o
  diálogo “Permitir controle deste UAC?” ficava aberto depois de o UAC virar
  somente leitura ou o serviço parar. Agora qualquer `on:false` fecha banner e
  confirmação, cada stream novo reenvia o estado atual do aviso e o app fecha o
  diálogo quando a entrada privilegiada deixa de existir.
- **ACL da instalação do serviço**: `%ProgramFiles%\Poltergeist`, os binários e
  o `manifest.json` passam a permitir leitura/execução para Usuários (escrita
  continua só para SYSTEM/Administradores). Sem isso o app não elevado não
  conseguia abrir o próprio `.exe` nem ler o manifesto para conferir o hash do
  serviço.
- **Identidade do servidor do pipe**: o cliente confere o SID dono do pipe
  (`S-1-5-18`) em vez de abrir o token do processo `SYSTEM`; o broker concede
  ao usuário interativo apenas `PROCESS_QUERY_LIMITED_INFORMATION`, suficiente
  para ler o caminho/hash e insuficiente para terminar ou alterar o serviço.
- **Quadros do agente no pipe**: `FRAME` usa o limite de 8 MiB no envio e na
  leitura; antes o quadro BGRA do UAC (~1,8 MB) era recusado pelo limite de
  controle de 64 KiB e o agente fechava a conexão.
- **Captura do UAC com vídeo ativo**: um timeout de 2 s na captura normal
  devolve o controle ao loop quando o Desktop Duplication prende na troca para
  o desktop seguro, permitindo avisar o app e usar o caminho do agente.
- **Parada do serviço**: `ControlService(STOP)` tolera o erro 109 e aguarda o
  SCM reportar `STOPPED`.

## [2.3.2] - 2026-12-12

### Adicionado

- **Sincronização da área de transferência (texto) entre PC e celular**: botão
  **Clip** na barra do app com envio do texto copiado no celular, leitura do
  texto do PC e um switch para ligar/desligar a sincronização automática nos
  dois sentidos. O caminho
  automático usa o `GetClipboardSequenceNumber` a cada 0,5 s no PC e o listener
  de clipboard no Android (mais uma conferência ao voltar ao foco); um hash
  SHA-256 por sessão evita devolver o texto recém-chegado (anti-eco) e o
  conteúdo que já estava copiado antes de conectar não é enviado. Limite de
  **16 KiB de UTF-8** por texto (respostas `{"error":"texto grande"}` acima
  disso); vazio e não-texto são ignorados. O recurso é anunciado no `HELLO`
  (`clip`, `clip_auto`) e confirmado no `SCREEN` (`clip_ok`), então app ou
  servidor antigos continuam funcionando sem mudança.
- **Testes sem celular**: `server/test_clip.py` (5 testes) lê e escreve o
  clipboard real do Windows via `ctypes`, cobre texto vazio, número de
  sequência, hash anti-eco e Unicode, restaura o conteúdo original e é pulado
  fora do Windows; entrou no CI ao lado de `test_pair.py` (20) e
  `test_files.py` (22).

## [2.3.1] - 2026-12-12

### Adicionado

- **CI de verdade no servidor**: o job do GitHub Actions agora roda `ruff`
  (regras conservadoras `E4,E7,E9,F,B`, configuradas em `ruff.toml`) e os 42
  testes sem celular — `test_pair.py` (20) e `test_files.py` (22) — a cada PR e
  push na `main`. O ruff fica em `server/requirements-dev.txt`, fora do runtime.
- **Pastas na transferência, nos dois sentidos**: escolher uma pasta (PC →
  celular pelo link **Enviar pasta**/arrastar, celular → PC pelo botão **Pasta**)
  envia ou recebe a árvore inteira com **um único aceite**, preservando as
  subpastas. O caminho relativo vai no campo opcional `rel` do `FILE_OFFER`
  (ex.: `Fotos/2026/a.jpg`); sem ele, o comportamento antigo (arquivo plano)
  continua igual. Pastas vazias, arquivos vazios e links simbólicos são
  ignorados; `..`, caminho absoluto e profundidade excessiva são recusados.
- **Lote maior**: o teto sobe de 200 para **5.000 arquivos por lote**. Para não
  estourar handles, o `.part` passou a ser aberto só no primeiro bloco do
  arquivo (no PC e no celular), então uma pasta com milhares de itens não
  mantém milhares de arquivos abertos ao mesmo tempo.
- **Colisão de nome**: se já existir o mesmo nome no destino, o novo entra como
  `nome (1).ext`, `nome (2).ext`... — nunca sobrescreve.
- Correções de lint sem mudança de comportamento: imports sem uso removidos e
  `SystemExit` explícito (`from None`) nos `except` do inicializador.
- **Dependências de runtime travadas**: `server/requirements.in` (faixas) gera
  `server/requirements.txt` pinado com `pip-tools`; CI e o `.exe` passam a usar
  sempre as mesmas versões. `pip-tools` entra em `requirements-dev.txt`.
- **Revogação derruba a sessão na hora**: ao revogar um aparelho (ou esquecer
  todos), o servidor fecha as conexões abertas dele — controle e arquivos — em
  vez de esperar o app desconectar. Um teste novo em `test_pair.py` garante o
  EOF imediato após a revogação.
- **Aviso de atualização sem download automático**: o app Android consulta a
  API pública do GitHub no máximo uma vez por dia e, se houver versão nova,
  mostra um banner que apenas abre a página oficial de releases no navegador.
  A janela do PC ganhou o link **Atualizações**. Nada é baixado nem executado
  sozinho (evita fonte não oficial).
- **Modal realmente topmost**: `topmost` e `grab` são limpos em qualquer caminho
  de fechamento (botão, Esc, exceção ou fechamento da janela principal), sem
  deixar a janela presa por cima das outras.

### Corrigido

- **Arquivo vazio ignorado de verdade**: o app ainda oferecia um arquivo de
  0 byte dentro de uma pasta; o PC aceitava, mas o `.part` (aberto só no
  primeiro bloco) nunca existia e o lote terminava com "falhou". Agora o app
  não oferece arquivo vazio — o resumo também conta certo — e o PC, por
  compatibilidade com app antigo, cria o arquivo vazio e conclui o lote.
  Coberto pelo teste 22 em `test_files.py` e validado em aparelho real.

## [2.3.0] - 2026-12-10

### Adicionado

- **Transferência de arquivos PC ↔ celular**, sem nuvem e sem serviço de
  terceiros. Arquivos usam uma **segunda conexão TLS na mesma porta**, com
  `HELLO {"purpose":"files"}`: o vídeo e os toques continuam na conexão de
  controle, então uma transferência grande não mexe em FPS ou latência.
  - No PC: link **Enviar arquivo** na linha do aparelho (sessão ativa) e
    arrastar-e-soltar na janela. O destino é `Downloads\Poltergeist`; ao salvar,
    aparece a notificação com **Abrir pasta**.
  - No celular: botão **Arquivos** → seletor do Android (SAF) → resumo do lote.
    O destino é `Download/Poltergeist` via MediaStore, sem novas permissões de
    armazenamento.
  - Nos dois sentidos o receptor pergunta antes, mostrando nome, tamanho e
    quantidade; a oferta expira em ~2 min.
- **Retomada e integridade**: `.part` identificado por nome+tamanho+mtime,
  retoma do offset salvo nos dois lados e só entrega o arquivo final depois de
  conferir o **SHA-256**.
- **Limite de banda** próprio do canal de arquivos: 4 MB/s com vídeo ativo
  (ajustável na janela do PC em 2/4/8 MB/s ou sem limite, com aviso e valor
  salvo) e ~32 MB/s sem sessão de vídeo. Vale nos dois sentidos; de celular para
  PC o servidor freia atrasando o `FILE_ACK`.
- Até **4 GB por arquivo**, offsets de 64 bits, blocos de 64 KiB, janela de
  2 MiB em voo e ACK a cada 512 KiB. O receptor exige espaço livre além do
  arquivo.
- O **foreground service** (`FileTransferService`) mantém o app vivo durante a
  transferência e publica a notificação de progresso e a de arquivo salvo.
- **Lotes grandes sem travar**: até **200 arquivos por lote**, 600 ofertas
  pendentes, 8 lotes e 4 canais de arquivos abertos ao mesmo tempo. O resumo
  sai **uma vez, no fim do lote** (no PC e no celular): 100 fotos não viram 100
  toasts, e um timer de segurança fecha o aviso se o `batch_done` não chegar.

### Corrigido

- Se o celular **recusasse** a oferta, ou se ela **expirasse**, a barra do PC
  ficava presa em "aceite no celular". Agora o PC mostra a falha e fecha o
  lote; o app recebe o `FILE_CANCEL` e, se o usuário tocar em aceitar depois,
  responde "a oferta expirou no PC" em vez de esperar dados que não vêm.

### Protocolo

- Novos tipos `0x19`–`0x26` na conexão de arquivos (`FILE_READY`, `FILE_OFFER`,
  `FILE_ACCEPT`, `FILE_DATA`, `FILE_ACK`, `FILE_END`, `FILE_RESULT`,
  `FILE_CANCEL`) e `0x28 FILES_AVAILABLE` na conexão de controle.
- `SCREEN` ganhou `files_ok` e `files` (ofertas pendentes). App novo com servidor
  antigo mostra o botão de arquivos desabilitado com a dica de atualizar o PC;
  servidor novo com app antigo continua funcionando normalmente.
- `0x30`–`0x32` e `allow_browse` em `devices.json` ficam reservados para a
  navegação de pastas na v2 (opt-in por aparelho).

### Notas

- Versão **2.3.0 (versionCode 15)**. O canal de arquivos é compatível nos dois
  sentidos: servidor novo com app antigo e app novo com servidor antigo.
- No modo console (`--no-window`) não há como perguntar ao usuário: ofertas do
  celular são recusadas na hora e registradas no log.

## [2.2.2] - 2026-12-08

### Corrigido

- **Tela parada parecia "travada" no uso real.** Com o Desktop Duplication
  calado, o servidor só reenviava o último quadro no keepalive e uma mudança
  feita pelo PC (menu, botão, texto) podia demorar a aparecer no celular.
  Agora, enquanto o DXGI não entrega quadro, o GDI confere a tela a cada
  180 ms: se mudou, o quadro sai na hora. Depois de qualquer toque/tecla no app
  a conferência é feita em **todo quadro** por 0,6 s, então o efeito de um
  clique aparece no celular no quadro seguinte.
- **Duplicador DXGI preso.** Se a tela continua mudando e o DXGI segue sem
  entregar por dois ciclos, ele é marcado como travado e o GDI assume o vídeo
  (30 fps); o duplicador é recriado uma vez por episódio e volta para a GPU
  sozinho quando entregar um quadro.
- **Contador em 0 fps com a tela parada.** No modo H.264 o servidor reenvia um
  quadro a cada 0,5 s; o app continua mostrando o fps real e o decoder não fica
  sem fluxo.
- **Zoom do H.264 não era aplicado na hora.** A matriz era passada ao
  `TextureView` apenas dentro do `onDraw`; durante a pinça/pan agora ela é
  aplicada no próprio evento do gesto e o `TextureView` é invalidado. A matriz
  também é reaplicada quando o `Surface` é recriado (antes a cache fazia o zoom
  antigo ficar "preso").
- **Erro na task de vídeo engolido.** Se a `stream_task` morresse, o `finally`
  cancelava em silêncio e o app ficava sem vídeo. Agora a exceção é registrada
  no log.

### Adicionado

- Log de diagnóstico quando o vídeo retoma depois de um período parado
  (`video retomou apos Xs parado`) e da latência da resposta a um clique
  (`resposta a entrada: N ms`).

### Mudado

- **Nova identidade visual no app e na janela do servidor**, a mesma do site:
  fundo azul-noite, acento azul e fonte pixel (Pixelify Sans) nos títulos,
  marca, tagline "Assombre seu PC" e status. O fantasminha flutua na tela de
  conexão, estrelas à deriva ficam no fundo e o status "Servidor ativo" pulsa
  de leve. Vermelho ficou reservado para ações destrutivas (Sair, Revogar,
  Cancelar); avisos como "QR expirado" passam a usar amarelo. No site, o botão
  primário e os números dos passos também deixaram o vermelho vinho e adotaram
  o azul. Nada muda no pareamento, na autenticação, no TLS ou no protocolo.

### Versões

- Servidor `2.2.2`, app `2.2.2` (versionCode 14).

## [2.2.1] - 2026-12-08

### Corrigido

- **Vídeo "com zoom"/cortado ao mudar de resolução.** O `TextureView` já estica
  o buffer para preencher a view; o app aplicava a escala do vídeo por cima,
  ampliando ~2× e cortando a tela. A matriz agora mapeia a view para o retângulo
  de destino.
- **Quadro congelado ao conectar/reconectar** (ou quando o `SurfaceTexture` é
  recriado). O servidor só enviava SPS/PPS uma vez; numa conexão nova o app
  nunca configurava o decoder e ficava no último quadro. O CSD atual é
  reenviado quando o app pede keyframe e no início de cada sessão H.264.
- **Crop do decoder** tratado como inclusivo (`crop-right`/`crop-bottom` são o
  último índice válido). Antes, um crop de 1279 virava largura 1 e esticava um
  pixel na tela toda.
- **Troca de preset de fps em tempo real.** O intervalo de pacing era calculado
  só na entrada do loop e continuava no ritmo antigo (30 fps pedia ~50). Agora é
  relido a cada quadro nos loops H.264 e JPEG.
- **Timer de 1 ms no `.exe`.** A janela (`app.py`) não chamava
  `timeBeginPeriod(1)`, então o `asyncio.sleep` do pacing arredondava para
  ~15,6 ms e o vídeo oscilava em 25–28 fps. Agora a GUI liga o timer no início e
  desliga no `finally` do `mainloop`.
- **Resize em 30 fps.** A conversão usava `INTER_AREA` fora do modo 60 fps
  (~5,7 ms para 1366x768 → 1280x720); agora usa `INTER_LINEAR` (~1,7 ms), o que
  deixa o quadro inteiro dentro dos 33 ms e firma os 30 fps nas presets Alta e
  Média.

### Adicionado

- Status do app mostra **fps real/fps pedido** (ex.: `47/60 fps`) no modo H.264.
- Troca de preset força keyframe e reenvia SPS/PPS, refazendo o enquadramento
  mesmo com a tela parada.
- Roadmap: pipeline de vídeo em thread própria para buscar 60 fps estáveis.
- `.exe` agora empacota o **dxcam/DXGI** junto com o PyAV. Sem ele a captura
  caía para GDI e o H.264 em 720p ficava em ~18 fps no servidor real.

### Versões

- Servidor `2.2.1`, app `2.2.1` (versionCode 13).

## [2.2.0] - 2026-12-08

### Adicionado

- **Vídeo H.264 opcional** no servidor, com encoder in-process via PyAV
  (`h264_qsv`, `h264_nvenc`, `h264_amf` ou `libx264`) e JPEG como fallback.
- App Android decodifica H.264 direto no `TextureView` com **MediaCodec**, em
  uma thread própria; o `RemoteView` vira uma camada transparente de cursor e
  gestos, aplicando zoom/pan no vídeo.
- Protocolo v4: `HELLO` anuncia `video: ["h264","jpeg"]` e `bitrate`;
  `VIDEO_CONFIG` (`0x18`) leva SPS/PPS e `VIDEO_H264` (`0x17`) leva um access
  unit Annex-B por mensagem. O `SCREEN` informa `codec`, `encoder`, `fps`,
  `bitrate`, `vw`/`vh` e `auto`.
- Presets de **60 fps opcionais** (`Fluida 60` 720p60 garantido, `60 exp.` e
  `1080p60` experimentais), mantendo **30 fps como padrão**. Se o encoder não
  acompanhar, o servidor reduz sozinho para 720p60 e depois 720p30 e avisa o app.
- Pedido de keyframe (`{"t":"key"}`) para o decoder recuperar a imagem, e troca
  de codec em tempo real (`{"t":"r","video":"jpeg"|"h264"}`) sem derrubar a
  sessão. App antigo ↔ servidor novo e app novo ↔ servidor antigo continuam
  funcionando (o app novo cai para JPEG com servidor antigo).

### Mudado

- `requirements.txt` passa a incluir `av>=19.0.2`; o `.exe` empacota o
  PyAV/FFmpeg pelo hook oficial do PyInstaller quando disponível.
- O `test_client.py` aceita `--video h264`, `--fps`, `--width`, `--bitrate` e
  `--save-h264` para validar o fluxo sem celular.
- Versões: servidor `2.2.0`, app `2.2.0` (versionCode 12).

## [2.1.0] - 2026-12-04

### Adicionado

- App Android: reconexão automática quando a rede cai com a sessão aberta.
  Mantém a tela remota com o aviso "Reconectando…" e tenta até 10 vezes com
  espera crescente (1s a 15s). Erros do servidor (PIN, bloqueio) e chave do PC
  diferente não reconectam sozinhos.

## [2.0.2] - 2026-11-25

### Mudado

- O app Android agora exige **Android 10+ (API 29)**, a versão mínima com TLS
  1.3. Em aparelhos com Android 7–9 o Android recusa a instalação, em vez de
  instalar um app que não conseguiria conectar.
- Build Android: Gradle `9.9.2` e plugin do Android (AGP) `9.5.3`, com o Kotlin
  embutido do AGP 9 (o plugin `org.jetbrains.kotlin.android` saiu). `compileSdk`
  e build-tools `36`; `targetSdk` continua `34`.
- Dependências do servidor: `cryptography` 50, `qrcode` 8.2, `Pillow` 13,
  `pystray` 0.19.5 e `opencv-python-headless` 5.1.
- README/README.en: aviso do SmartScreen/antivírus para o `.exe` sem assinatura
  digital, com a conferência do SHA-256.
- Roadmap: o servidor empacotado em `.exe` foi marcado como feito e entraram as
  próximas ideias (área de transferência, teclas especiais, reconexão
  automática, qualidade adaptativa e derrubar a sessão ao revogar um aparelho).
- Versões: servidor `2.0.2`, app `2.0.2` (versionCode 10).

## [2.0.1] - 2026-11-25

### Segurança

- A chave de assinatura do APK saiu do repositório. A 2.0.0 foi assinada com
  uma chave de debug que ficou pública; a partir da 2.0.1 o CI assina com uma
  chave de release privada, guardada nos GitHub Secrets. Quem instalou a 2.0.0
  precisa desinstalar uma vez (a assinatura mudou), o que apaga o pareamento
  salvo no app.
- Versões: servidor `2.0.1`, app `2.0.1` (versionCode 9).

## [2.0.0] - 2026-11-25

### Adicionado

- A release do CI agora publica o **APK Android** junto do `Poltergeist.exe`
  (cada um com o seu `.sha256`). O APK é compilado em `assembleRelease` e
  assinado com a chave fixa do projeto, para atualizar por cima da versão
  anterior.

### Mudado

- **O projeto passou a se chamar Poltergeist.** Os nomes antigos (Local Control,
  PC-CONTROL e PocketDesk) saíram do executável, do app Android, dos scripts,
  dos workflows e da documentação.
- Executável do Windows: `PocketDesk.exe` → **`Poltergeist.exe`** (título da
  janela, bandeja, tooltips, regras de firewall, atalho de inicialização e
  propriedades do arquivo).
- App Android: `app_name` "Poltergeist", `applicationId` e `namespace`
  `io.github.gabriewg.poltergeist` (pacotes movidos para
  `io/github/gabriewg/poltergeist`) e nome do projeto Gradle.
- Esquema do QR/deep link: `localcontrol://` → **`poltergeist://`**. O app
  continua lendo o esquema antigo e o servidor continua respondendo à descoberta
  UDP antiga (`LOCALCONTROL_DISCOVER`), então links e APKs já existentes seguem
  funcionando.
- Pasta de dados: `%LOCALAPPDATA%\PocketDesk` → **`%LOCALAPPDATA%\Poltergeist`**.
  Na primeira execução os dados antigos são copiados (PIN, certificado e
  aparelhos) e a pasta original é preservada. `POLTERGEIST_DATA_DIR` é a nova
  variável; `POCKETDESK_DATA_DIR` ainda é aceita.
- Certificado TLS: organização e CN agora são "Poltergeist" e o SAN inclui
  `poltergeist`. Certificados já existentes continuam válidos — o pinning é
  feito pela chave pública (SPKI), não pelo nome.
- Novo ícone (fantasma com cursor), gerado a partir de `icon.jpg` para o `.exe`,
  a janela, a bandeja e o app Android.
- Versões: servidor `2.0`, executável `2.0.0`, Android `2.0.0` (versionCode 8).

### Corrigido

- A chave pública na janela mostrava "indisponível" para sempre se o servidor
  subisse depois da janela; agora o valor aparece assim que o TLS está pronto.

### Compatibilidade

- Aparelhos pareados antes da renomeação continuam válidos: o certificado e a
  chave privada são preservados na migração.
- O app antigo (`com.localcontrol`) pode ficar instalado ao lado do novo; o
  novo é um pacote separado.

## [1.6.0]

- Janela desktop única (`PocketDesk.exe`) com servidor, QR, PIN, aparelhos e
  sessões; empacotamento via PyInstaller e release com SHA-256.
- Layout compacto para telas de 768p, rolagem discreta e cartão de sessões
  que cresce com as linhas.
