# Fase 6 — Latência e fluidez

Branch: `fase-6-latencia`  
Base: `2.5.5`  
Lançamento: `2.6.0` (2026-12-17)  
Objetivo: mais FPS estáveis, menos latência percebida e uso confortável fora de casa.

Cada item concluído é registrado aqui com o que mudou, como foi testado e o que
ficou pendente. O roadmap oficial só é atualizado no `README.md` ao final da fase.

## Andamento

### 6.9 Manter o PC acordado + apagar monitor — concluído

- **Servidor**
  - Novo módulo `server/power.py`:
    - `keep_awake()` / `allow_sleep()` com contador de sessões e thread própria
      (`SetThreadExecutionState` com `ES_CONTINUOUS | ES_SYSTEM_REQUIRED |
      ES_DISPLAY_REQUIRED`, renovado a cada 30 s). Enquanto houver ao menos uma
      sessão autenticada, o Windows não suspende nem apaga o monitor por
      inatividade local.
    - `monitor_off()` / `monitor_on()` usando `WM_SYSCOMMAND` +
      `SC_MONITORPOWER` (`2` / `-1`) em `HWND_BROADCAST`.
  - `server.py`:
    - `handle_client` chama `power.keep_awake()` ao iniciar a sessão e
      `power.allow_sleep()` no `finally` (com flag para casar mesmo em erro no
      meio da abertura).
    - Novo comando de entrada `{"t":"display","off":true|false}` (autenticado,
      mesma conexão TLS/HELLO) que apaga/acende o monitor e responde por
      `MSG_INFO` não fatal (`{"t":"display","off":...,"ok":...}`).
- **App Android**
  - `RemoteClient.setDisplay(off)` envia o comando.
  - Menu "mais" ganhou a opção **Apagar tela do PC** / **Acender tela do PC**
    (`displayBtn`), com estado local resetado ao desconectar.
- **Testes**
  - `server/test_power.py` cobre contador de sessões, soltura da suspensão,
    release extra e mapeamento apagar/acender sem tocar no monitor real.
  - `:app:compileDebugKotlin` passou.
- **Observação**
  - `keep_awake` vale para toda sessão autenticada; não há interruptor para
    desligar. Se virar incômodo (ex.: PC de sala), transformar em opção do app
    ou argumento do servidor.

### 6.6 Cursor independente do vídeo — concluído

- **Servidor**
  - Nova task `Server.cursor_loop(conn, session)`, criada por sessão em
    `handle_client` e cancelada no `finally`.
  - Roda a ~60 Hz (`_sleep_until`), lê o cursor do desktop normal ou do desktop
    seguro (UAC, usando `wininput.virtual_bounds()`), e envia `MSG_CURSOR`
    (`0x03`) somente quando a posição muda, com `drain=False`.
  - Removidos os envios avulsos de cursor dentro de `_stream_h264` (o
    cabeçalho de `MSG_VIDEO_H264` continua levando as coordenadas por
    compatibilidade, e o `_stream_jpeg` continua igual).
  - Resultado: no H.264 o ponteiro responde ao dedo sem esperar o próximo
    quadro; com a tela parada e no UAC ele também continua se movendo.
- **Testes**
  - `server/test_cursor.py`: posição inicial, mudança de posição, dedupe (não
    reenvia a cada tick) e payload de 4 bytes.

### 6.5 Entrada coalescida — concluído

- **App Android (`RemoteClient.kt`)**
  - `moveAbs`/`moveRel` não escrevem mais direto no socket: guardam apenas o
    JSON mais novo em `pendingMove`.
  - Nova thread `lc-move` drena o movimento pendente a cada ~8 ms (até ~125
    eventos/s). Eventos de clique, botão, roleta, tecla, texto, ping e macro
    fazem `flush` do movimento pendente antes de sair, preservando a ordem
    mover → clicar.
  - `writeLoop` passou a drenar toda a fila disponível e fazer **um flush por
    lote**, reduzindo syscalls em rajadas.
- **Testes**
  - `:app:compileDebugKotlin` passou.

### 6.10 Reconexão instantânea — concluído

- **Servidor**
  - Período de graça (`FEEDER_GRACE = 10 s`): a captura H.264 e o encoder
    não são mais derrubados assim que a conexão cai. `Grabber` ganhou
    contador de usuários (`acquire_h264_feeder`/`release_h264_feeder`), que
    adia a parada da thread de captura; se o app reconectar dentro da janela,
    a thread já está rodando e o encoder continua configurado.
  - Troca para JPEG/UAC ou falha do encoder (`stop_feeder_now` /
    `release_h264_feeder(0)`) encerra na hora, para o caminho JPEG não
    disputar câmera/mss com a thread H.264.
  - Cache do último IDR (`Grabber._key_cache`): guarda os pacotes do IDR em
    diante (descarta P-frames atrasados da fila assíncrona) + CSD + resolução
    + instante. Na reconexão, se o cache tem menos de 10 s e a mesma
    resolução, o servidor manda `VIDEO_CONFIG` + IDR em cache antes do loop,
    para o app exibir o primeiro quadro na hora, e em seguida pede um IDR novo.
  - Quando um keyframe é solicitado, pacotes anteriores ao IDR que vierem da
    fila assíncrona são descartados (o app novo não tem essas referências).
- **Testes**
  - `server/test_reconnect.py`: graça com contador (dois usuários, volta
    dentro da janela cancelando a parada), parada após a graça, troca de codec
    imediata, cache (só IDR em diante, CSD, resolução, validade) e primeiro
    quadro saindo do cache seguido do IDR novo.

### 6.7 HUD de diagnóstico — concluído

- **Servidor**
  - Novas mensagens: `MSG_STATS = 0x1E` (JSON a cada 1 s) e
    `MSG_INPUT_ACK = 0x1F`.
  - `Server.stats_loop` + `_stats_payload` enviam: fps real da janela, fps
    alvo, kbps real, bitrate alvo, encode médio (EMA do custo do bloco),
    captura (DXGI/GDI), grab, fila de envio (backlog), RTT recente do ping,
    codec, nome do encoder e resolução codificada.
  - Contadores `stat_frames`/`stat_bytes` são alimentados pelos loops JPEG e
    H.264 e zerados a cada relatório.
  - Eventos discretos (`b`, `c`, `s`, `k`, `kt`) que trazem `"ts"` recebem o
    eco em `MSG_INPUT_ACK` depois da injeção; movimento (`m`/`mr`) fica fora
    para não gerar um ack por evento coalescido.
- **App Android**
  - `RemoteClient`: trata `TYPE_STATS` (`onDiagnostics`) e `TYPE_INPUT_ACK`
    (`onInputLatency`); `button`, `click`, `key` e `text` passam a mandar `ts`.
  - Menu "mais" ganhou **Diagnóstico** (e tocar no texto de status também
    abre): mostra codec/encoder/resolução, fps real/alvo, bitrate real/alvo,
    encode/captura/grab, fila de envio, RTT do ping, RTT do último evento de
    entrada e fps medido no app.
  - Campos de sessão (`encoder`, `vw/vh`, `bitrate`) são guardados do
    `onScreenInfo` e atualizados pelo `onDiagnostics`.
- **Testes**
  - `server/test_stats.py`: payload (fps/kbps/encode/captura/fila/rtt),
    RTT velho virando `-1`, contadores zerados, ack de clique/tecla, ausência
    de ack para movimento/sem ts/ts malformado.
  - `:app:compileDebugKotlin` passou.

### 6.1 Perfil "Latência mínima" — concluído

- **Servidor**
  - `Session.low_latency` (padrão desligado) negociado de forma opcional:
    HELLO aceita `"latency": "min"` (ou `"low_latency": true`) e o comando
    `{"t":"r","latency":"min"|"normal"}` / `"low_latency": true|false` alterna
    em tempo real. Apps antigos não mandam o campo e ficam no comportamento
    anterior.
  - `h264.py`: com o perfil ligado, o QSV usa `async_depth=1` (sem fila
    extra de quadros entre captura e encode); libx264/NVENC já operam em modo
    zero-latency e não mudam. Trocar de perfil reabre o encoder e pede um IDR.
  - `Grabber._encode_h264` / `encode_h264_frame` repassam `low_latency` até
    `H264Stream.configure`, que inclui o perfil na chave de configuração.
- **App Android**
  - Menu "mais" ganhou **Latência mínima: ligada/desligada** (`latencyBtn`),
    persistido em preferências e enviado no HELLO (`latency`) ao conectar.
  - `RemoteClient.applyLowLatency(on)` manda o `"r"` correspondente sem
    reconfigurar resolução/fps.
- **Testes**
  - `server/test_encoder.py`: sessão nasce no perfil padrão, comandos
    `latency`/`low_latency` (incluindo valor inválido), repasse até o encoder
    e troca de perfil reabrindo o encoder.
  - `:app:compileDebugKotlin` passou.

### 6.2 CBR/VBV + intra-refresh — concluído

- **Servidor (`server/h264.py`)**
  - VBV/CBR aproximado em todos os encoders gerenciados pelo PyAV:
    `max_bit_rate = bitrate` e `rc_buffer_size = bitrate/2` (0,5 s), para
    limitar picos — principalmente o IDR periódico do QSV — e evitar que o
    stream estoure o alvo e enfileire no Wi-Fi/4G.
  - `libx264` passou a usar `intra-refresh=1` (com `scenecut=0`,
    `repeat-headers=1`, `sliced-threads=1` e `tune=zerolatency`): sem IDR
    gigante periódico, as fatias são renovadas ao longo do GOP. Um keyframe
    explícito (`pict_type=I`) continua saindo como IDR de verdade, usado por
    reconexão/recuperação.
  - QSV mantém `forced_idr=1` (keyframe pedido vira IDR) e ganhou o mesmo teto
    de taxa/buffer.
- **Testes**
  - `server/test_encoder.py`: opções (x264 com intra-refresh, QSV
    `async_depth`), atributos de VBV no encoder real, ausência de IDR
    periódico no x264 (só o primeiro quadro), keyframe explícito virando IDR,
    e reabertura ao trocar de perfil.
  - `server/test_pipeline.py` e `server/test_reconnect.py` ajustados à nova
    assinatura de `configure`/`encode`; ruff limpo.

### 6.3 HEVC opcional — concluído

> **Alterado depois (pós-2.7.0)**: o H.264 passou a ser o padrão (preferindo
> encoder de hardware) e o HEVC virou a opção explícita **Economia de dados**,
> só habilitada com encoder HEVC por hardware no PC (`hevc_qsv`, `hevc_nvenc`
> ou `hevc_amf`, sem `libx265`) e decoder HEVC no aparelho. O `libx265` ficou
> só no encoder de baixo nível/testes, e `--video auto` não escolhe mais HEVC
> só porque o app anunciou `hevc`. Veja a seção no fim deste documento; o
> texto abaixo fica como registro histórico da Fase 6.

- **Servidor (`server/h264.py`)**
  - `H264Stream` (nome histórico) passou a ser ciente de codec:
    `H264Stream(nome, codec="h264"|"hevc")`, mantendo o default H.264. A
    configuração continua a mesma 5-tupla, sem quebrar sessões existentes.
  - Candidatos HEVC: `hevc_qsv`, `hevc_nvenc`, `hevc_amf` e `libx265`, com
    detecção e cache separados por codec (`_detected["h264"]` /
    `_detected["hevc"]`). `libx265` usa `ultrafast`, `zerolatency`,
    `repeat-headers=1`, `scenecut=0` e `intra-refresh=1`; `hevc_qsv` usa
    `veryfast`, `forced_idr=1` e `async_depth` 2 (1 no perfil de latência
    mínima). VBV/CBR e `max_b_frames=0` valem para os dois codecs.
  - Parser Annex-B agora entende NAL de 1 byte (H.264) e de 2 bytes (HEVC);
    CSD HEVC = VPS (32) + SPS (33) + PPS (34), com suporte a extradata
    Annex-B, AVCC e hvcC; keyframe HEVC = IRAP (tipos 16..23).
  - `VIDEO_CONFIG` mantém o formato histórico no H.264
    (`2 bytes w + 2 bytes h + SPS/PPS`); no HEVC vai
    `2 bytes w + 2 bytes h + 0x01 + VPS/SPS/PPS`. Como apps antigos nunca
    anunciam `hevc`, o marcador nunca chega a eles.
  - Correção de robustez em `_nv12_from_i420` para alturas/formatos I420
    devolvidos pelo OpenCV.
- **Servidor (`server/server.py`)**
  - `--video` aceita `auto|h264|hevc|jpeg` e `--encoder` aceita também os
    quatro encoders HEVC. Em `auto`, HEVC é preferido quando o app oferece
    `hevc` e há encoder HEVC; senão H.264; senão JPEG (comportamento de app
    antigo inalterado).
  - HELLO: `video` pode conter `"hevc"`; `Session.video_offers` guarda os
    codecs anunciados. Pedido `{"t":"r","video":"hevc"}` só é aceito se o app
    tiver anunciado suporte e existir encoder HEVC; apps antigos nunca recebem
    HEVC.
  - `Grabber`/`Session`/streams usam o codec ativo em todo o caminho
    (`_encode_h264(..., codec=...)`), incluindo cache de keyframe (chave
    separada por codec), reconfiguração ao trocar de codec e reconexão.
  - Falha de HEVC em tempo de execução cai automaticamente para H.264 (se o
    app suportar e houver encoder) e depois para JPEG, avisando o app por
    `SCREEN`; `SCREEN`/`STATS` informam `codec` e o `encoder` do codec ativo
    (em JPEG, `encoder` vazio).
  - Logs e mensagens de stream mostram o codec real (`H.264`/`HEVC`).
- **App Android**
  - `H264Decoder.kt` foi substituído por `VideoDecoder.kt`, com MIME
    `video/avc`/`video/hevc`; no HEVC o CSD é montado como VPS+SPS+PPS (cada
    um com start code `00 00 00 01`) em `csd-0`, conforme o MediaCodec; H.264
    mantém SPS/PPS em `csd-0`/`csd-1`.
  - `RemoteClient` anuncia `hevc` no HELLO apenas se suportado, lê o marcador
    `0x01` do `VIDEO_CONFIG` e guarda/repassa o codec junto da configuração
    pendente. Novo `requestH264()` permite queda de HEVC para H.264.
  - `MainActivity` detecta suporte a H.264 e HEVC, entra em modo de vídeo para
    `codec == "hevc"`, troca o decoder para o codec do `SCREEN`/`VIDEO_CONFIG`,
    e em falha de HEVC pede H.264 antes de cair para JPEG. Diagnóstico/status
    mostram `HEVC`/`H.264`/`JPEG`.
- **Testes**
  - `server/test_encoder.py` ganhou opções HEVC (x265/`hevc_qsv`), parser NAL
    de 2 bytes, CSD VPS+SPS+PPS (Annex-B/AVCC/hvcC), keyframe IRAP,
    compatibilidade do `VIDEO_CONFIG` H.264/HEVC, cache por codec, negociação
    novo/antigo, troca via `{"t":"r","video":"hevc"}`, queda HEVC → H.264 no
    dispatcher e encode HEVC real com `libx265` (keyframe só no início e no
    pedido).
  - `server/test_stats.py` cobre `codec`/`enc` de HEVC e `enc` vazio em JPEG.
  - `server/test_pipeline.py` e `server/test_reconnect.py` ajustados à nova
    assinatura com `codec=`; ruff limpo; suíte do servidor passou;
    `:app:compileDebugKotlin` passou.
- **Observação**
  - A disponibilidade de HEVC depende do aparelho Android (MediaCodec
    `video/hevc`) e do encoder da máquina; quando falta algum dos dois, o
    fluxo volta para H.264/JPEG sem intervenção. NVENC/AMF HEVC usam apenas o
    mínimo de opções (não testáveis nesta máquina).

### 6.4 Conversão de cor mais rápida — concluído (otimização em CPU)

- **Servidor (`server/h264.py`)**
  - O gargalo estava em duas alocações/cópias por quadro:
    - `cv2.resize` alocava um frame inteiro novo a cada quadro. Agora
      `to_frame(..., scratch=...)` reaproveita um buffer de resize por
      `H264Stream` (`self._scratch`), recriado só quando muda resolução, canais
      (BGR do dxcam / BGRA do mss) ou tipo. O buffer é apenas intermediário: a
      conversão de cor continua gerando um array novo por quadro, porque o
      `VideoFrame` do PyAV referencia essa memória até o encoder consumir.
  - `_nv12_from_i420` (caminho QSV/NVENC/AMF) passou a montar o NV12 direto no
    buffer final: Y copiado uma vez e U/V intercalados por `cv2.merge` na view
    do plano UV, sem o buffer `uv` temporário nem a atribuição com passo
    (`[:, 0::2]` / `[:, 1::2]`) que eram mais lentas.
  - Mantido o recorte `INTER_LINEAR` já usado em `fast` (30/60 fps) e a
    conversão direta `cv2.cvtColor` para I420, sem swscale (que custa ~2×
    mais, ver `spike/RESULTS.md`).
- **Ganho medido (só conversão, sem encode; mediana de 35 iterações,
  `1920×1080` BGRA/BGR → `1280×720`, OpenCV 5.1 nesta máquina)**
  - NV12 (QSV/HEVC QSV), BGRA: **3,02 → 2,07 ms** (−31%); BGR: **3,49 → 2,34 ms**
    (−33%).
  - I420/`yuv420p` (libx264/libx265), BGRA: **2,02 → 1,48 ms** (−27%).
  - `1366×768` BGRA → `1280×720` NV12: **3,36 → 2,21 ms** (−34%);
    `1280×720` → `960×540` NV12: **2,10 → 1,43 ms** (−32%).
  - Em 30/60 fps isso devolve ~0,6–1,2 ms por quadro para encode/rede; o
    custo agora fica em ~1,4–2,3 ms no pior caso típico.
- **Limitações / o que não foi feito**
  - Não foi adicionada conversão em GPU (D3D11 VideoProcessor/DXVA): o
    caminho atual do `dxcam` já entrega o quadro em memória de CPU para o
    `cv2`, e fazer resize+cor na GPU exigiria COM/D3D11 nativo (sem
    dependência nova), criação de texturas/staging e leitura de volta para o
    PyAV, com risco alto de fragilidade por driver para ganho pequeno frente
    ao encode. OpenCL/UMat também não foi adotado por depender de drivers e
    exigir upload/download no mesmo caminho. Se o encode algum dia virar
    gargalo maior que ~2 ms, a opção é reavaliar o D3D11 ou um encoder que
    aceite BGRA direto.
  - Em GPU integrada/ULV, a variância entre execuções continua alta (mesma
    observação do spike); o ganho relativo da conversão deve se manter.
- **Testes**
  - `server/test_encoder.py` ganhou a seção de conversão: igualdade do
    resultado com/sem scratch para BGR/BGRA e I420/NV12, reutilização do
    buffer, saída nova por quadro (sem corromper a anterior), recriação do
    scratch ao trocar canais/resolução, ordem U/V do NV12 e dimensões pequenas
    (2×2, 32×18, 640×360).
  - Suíte do servidor e ruff passaram.

### 6.8 Vazão medida + escada de resolução — concluído

> **Removido depois (pós-2.7.0)**: o ajuste automático de qualidade foi retirado
> a pedido do usuário. `quality.py` e `test_quality.py` não existem mais; o
> servidor aplica exatamente a resolução, o fps e o bitrate escolhidos pelo
> usuário, sem escada de resolução nem AIMD. O texto abaixo fica como registro
> histórico da Fase 6.

- **Servidor (`server/quality.py`)**
  - `LatencyGovernor` virou `QualityGovernor` (alias antigo mantido) e
    concentra RTT, congestionamento local, custo de captura/encode e vazão
    medida numa única decisão por janela de 2 s.
  - **Escada de resolução**: larguras do preset e, abaixo dele, `1280 → 960 →
    640` (sem repetir/subir; presets menores ficam só com os degraus
    inferiores). O bitrate base de cada degrau escala pela área
    (`(largura/preset)²`) com piso de 1,5 Mbps.
  - **AIMD**: sinal ruim (RTT > 220 ms, backlog ou custo alto) por 2 janelas
    multiplica o bitrate por 0,7 até o multiplicador 0,5; ao chegar nele desce
    um degrau de resolução, reorganizando o multiplicador para não haver
    aumento de banda. Só depois do último degrau (640px) o fps cai para 30
    (presets de 30 fps não mudam). Custo alto de captura/encode pula a etapa
    de bitrate e desce a resolução direto, porque cortar bitrate não resolve
    CPU.
  - **Recuperação** (RTT < 90 ms, sem congestão e sem custo alto por 6
    janelas): devolve o fps primeiro, depois sobe o bitrate aditivamente
    (+0,2) e só por último a resolução (com multiplicador 0,7 para não dar
    salto de banda). Zona morta entre 90 e 220 ms zera os contadores, como
    antes; app antigo sem `rtt` reage a backlog/custo mas nunca sobe sozinho.
  - **Vazão medida**: `_stream_h264` soma os bytes de vídeo realmente enviados
    na janela e calcula kbps. A medida só entra quando houve vídeo de verdade
    (pelo menos 30% dos quadros esperados, para tela parada não ser confundida
    com rede ruim) e só limita o corte quando houve backlog local
    (`congestionado`): nesse caso o novo alvo é o menor entre `bitrate × 0,7` e
    `vazão × 0,9`, agarrado ao piso do multiplicador.
  - `Session` ganhou `preset_width` (topo da escada) e `auto_level` foi
    substituído pelo estado do governador. `"r"` com preset novo (width/fps/
    bitrate/codec) zera a escada e aplica o plano; `"r"` só de perfil de
    latência não derruba resolução/degradação já conquistada.
- **Testes (`server/test_quality.py`)**
  - Escada de larguras/bitrate por área, AIMD para baixo e para cima com
    histerese, zona morta, app antigo sem RTT, ordem 1920→1280→960→640 (60
    fps) e só então 30 fps, recuperação na ordem inversa (fps → bitrate →
    resolução), custo alto descendo resolução direto, vazão medida limitando o
    corte sob backlog (e ignorada sem backlog), reset e `"r"` preservando a
    escada em ajuste só de latência. Ruff limpo.

## Resultado da fase (2.6.0)

Todos os dez itens foram concluídos e lançados na **2.6.0**, com commits
individuais na branch `fase-6-latencia`:

| Item | Entrega | Commit |
|---|---|---|
| 6.9 | PC acordado durante sessões + apagar/acender monitor | `360278c` |
| 6.6 | Cursor a ~60 Hz independente do vídeo | `77d5ac3` |
| 6.5 | Entrada coalescida no app (movimentos + flush antes de eventos) | `0240c21` |
| 6.7 | HUD de diagnóstico (`0x1E STATS` e `0x1F INPUT_ACK`) | `8f48d29` |
| 6.10 | Reconexão instantânea (graça de 10 s + cache de IDR/IRAP) | `0634453` |
| 6.1/6.2 | Perfil de latência mínima, VBV/CBR e intra-refresh | `ecd265d` |
| 6.8 | Vazão medida + escada de resolução (`QualityGovernor`) | `a771fe6` |
| 6.3 | HEVC opcional com queda para H.264/JPEG | `fcd7b30` |
| 6.4 | Conversão de cor mais rápida (~27–34% em CPU) | `865facf` |

- **Versão**: `2.6.0` (`server.py`, `version_info.txt`,
  `service_version_info.txt`, `android/app/build.gradle.kts` com
  `versionCode = 27`, `SECURITY.md`, `CHANGELOG.md`, `docs/index.html`).
- **Compatibilidade**: todas as extensões são opcionais. O app antigo continua
  recebendo H.264/JPEG sem `STATS`/`INPUT_ACK`/`CURSOR` novo; o servidor novo
  aceita `PING` legado (0x13) e `HELLO` v4; o `VIDEO_CONFIG` do H.264
  permanece sem marcador e o HEVC só é negociado quando o app anuncia `hevc`.
- **Testes**: todos os conjuntos do servidor passaram — 357 verificações sem
  celular (pair 28, files 22, clip 5, audio 14, pipeline 19, encoder 79,
  quality 69, macro 21, magicdns 38, power 12, cursor 4, stats 22, reconnect
  24) + 10 de versão + 157 do serviço. `ruff check .` limpo e
  `:app:compileDebugKotlin` passou.
- **Documentação**: `README.md`, `README.en.md`, `CHANGELOG.md` e `SECURITY.md`
  atualizados com os recursos, protocolo, qualidade adaptativa e contagem de
  testes da fase.

## Correção pós-2.7.0 — pacing sem busy-wait e retry do DXGI

- **Causa da queda de FPS**: `Server._sleep_until` (usado pelo cursor a 60 Hz
  e pelo loop de vídeo) e `Grabber._feeder_wait` (pacing da captura) giravam
  no último milissegundo. O busy-wait segurava o GIL e roubava CPU do
  encode/captura; o HEVC, por ser mais pesado, ficava ainda mais afetado.
- **Correção**: os dois agora usam `asyncio.sleep`/`Event.wait` normais,
  contando com o timer de 1 ms (`timeBeginPeriod(1)`) já ativado no app e no
  servidor. O fallback DXGI também não desliga mais a GPU para sempre após
  erro/mismatch (tenta recriar em 2 s ou 5 s, conforme o caso).
- **Medições** (1280x720, QSV, animação real, i5-8265U): com o spin, HEVC
  60 fps ~20–30 e 30 fps ~18–20; sem o spin, HEVC 30 fps ~29–30, HEVC 60 fps
  ~41–56 e H.264 60 fps ~52–56. O HEVC continua mais pesado que o H.264; a
  escolha de codec/perfil não mudou nesta correção.
- **Validação**: `test_pipeline.py` ganhou o caso de retry do DXGI; 18 suítes
  standalone passaram (547 verificações sem celular + 157 do serviço), ruff,
  compileall e `:app:compileDebugKotlin` OK. No PC instalado, HEVC 30 fps
  ficou em 29–30 fps, HEVC 60 fps em ~40–56 fps e o log confirmou a queda
  para GDI e a volta ao DXGI ao apagar/acender o monitor.

## Política de codecs pós-2.7.0 — H.264 padrão e HEVC como "Economia de dados"

- **Motivo**: priorizar compatibilidade. O H.264 é decodificado por
  praticamente todo celular/navegador/WebView, enquanto o HEVC depende de
  encoder por hardware no PC (QSV/NVENC/AMF) e decoder no aparelho. O HEVC
  passa a ser uma escolha explícita de quem quer gastar menos dados.
- **Servidor (`server/h264.py`)**:
  - `ENCODER_CANDIDATES` mantém hardware antes de CPU
    (`h264_qsv`, `h264_nvenc`, `h264_amf`, `libx264`).
  - `HEVC_ENCODER_CANDIDATES` passou a `("hevc_qsv", "hevc_nvenc", "hevc_amf")`;
    `libx265` não é detectado para a opção (fica só no encoder de baixo
    nível/testes) e `--encoder libx265` não habilita HEVC.
- **Servidor (`server/server.py`)**:
  - `Session` ganhou `hevc_decode` (capacidade) e `data_saver` (pedido); no
    `HELLO` são lidos `hevc_decode: true` e `data_saver: true` de forma
    estrita (`is True`).
  - `_choose_video`: em `auto` o padrão é H.264; HEVC somente com
    `data_saver`, capacidade HEVC (`hevc_decode` ou `"hevc"` em `video`) e
    encoder HEVC por hardware. `--video hevc` continua forçando a preferência;
    `--video h264`/`jpeg` seguem como antes.
  - `_data_saver_ok`: verdadeiro só com encoder HEVC por hardware e aparelho
    com capacidade HEVC. O `SCREEN` anuncia `data_saver_ok` e `data_saver`.
  - `{"t":"r","video":"hevc"}` liga `data_saver` se possível; sem encoder ou
    decoder, mantém H.264 (em vez de cair para JPEG). `{"t":"r","video":"h264"}`
    desliga `data_saver`; `jpeg` também. Queda automática de HEVC em tempo de
    execução limpa `data_saver`.
  - Compatibilidade: apps antigos nunca mandam `data_saver` e continuam em
    H.264/JPEG (mesmo que anunciem `hevc` em `video`); o app novo só inclui
    `hevc` em `video` com a opção ligada, então um servidor antigo não escolhe
    HEVC sozinho, e o app só habilita a opção com `data_saver_ok` (ou se um
    servidor antigo já estiver entregando HEVC).
- **App Android**:
  - `RemoteClient`: `offerHevc` continua a capacidade do decoder; novo
    `dataSaver`; `HELLO` envia `hevc_decode`, `data_saver` e só inclui `hevc`
    em `video` com a opção ligada. Novo `requestHevc()`; `requestH264()` segue
    para voltar ao padrão.
  - `MainActivity` + layout/strings: linha **Economia de dados** no menu Mais
    (alpha 0.45 e toast explicativo quando indisponível, sem vermelho),
    preferência `data_saver`, estados desligada/ligada/indisponível, troca via
    `r video`, reset ao desconectar e estado no diagnóstico.
- **Testes**: `server/test_encoder.py` cobre H.264 padrão, `data_saver` e
  `hevc_decode` estritos, app antigo, candidatos HEVC só hardware,
  `SCREEN.data_saver_ok`, pedidos `r video` e fallback desligando `data_saver`
  — 97 verificações no encoder, **565** sem celular (+ **157** do serviço);
  `test_magicdns.py` ganhou o stub `_data_saver_ok`. 18 suítes standalone
  passaram, `ruff check .`, `python -m compileall -q .` e
  `:app:compileDebugKotlin` OK. Sem tag/release novo.
