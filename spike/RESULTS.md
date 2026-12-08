# Spike: vídeo H.264 a 60 fps

Branch: `spike/h264-60fps` — nada em `server/` ou `android/` foi alterado.

## Objetivo

Medir, nesta máquina, se o caminho H.264 + MediaCodec (item do Roadmap)
sustenta **60 fps estáveis** e comparar com o JPEG atual, antes de mexer no
servidor e no app.

Metas combinadas:

- manter **30 fps como padrão** (bateria/calor);
- **60 fps como opção**;
- **720p60 garantido**; **1080p60 quando der**.

## Resumo executivo

| Cenário | Veredito | Trabalho médio | p95 | Frames acima de 16,7 ms | Banda | CPU |
|---|---|---|---|---|---|---|
| **720p60, QSV** | **viável e estável** | 5,8–8,7 ms | 16–22 ms | 5–19% | 3–6 Mbps | 100–145% |
| 720p60, x264 | funciona, mas aperta | 8,8–9,3 ms | 19–20 ms | 20% | 4–6 Mbps | 220–275% |
| **1080p60, QSV** | **não é sólido aqui** | 9–17 ms | 22–31 ms | 10–50% | 5–12 Mbps | 100–180% |
| 1080p60, x264 | pior | 15–24 ms | 33–38 ms | 15–48% | 7–12 Mbps | 225–305% |
| **1080p30, QSV** | **sólido** | 12–19 ms | 17–24 ms | 0,6–1,9% | 3–6 Mbps | 58–84% |
| JPEG atual q70 | inviável a 60 | — | — | — | **36–67 Mbps** | — |

Conclusão curta: **720p60 é o alvo garantido nesta classe de máquina**.
1080p60 funciona em rajadas, mas com jitter alto; **1080p30 é o ponto suave**.
O H.264 reduz a banda em **10–20×** contra o JPEG.

## Ambiente medido

| Item | Valor |
|---|---|
| Máquina | Dell Inspiron 3583 |
| CPU | Intel Core i5-8265U (4 núcleos / 8 threads, 1,6 GHz base) |
| GPU | Intel UHD Graphics 620 |
| RAM | 16 GB |
| SO | Windows 10 19045 |
| Python | 3.12.10 |
| PyAV | 19.0.2 |
| OpenCV | 5.0.0 |
| Captura | dxcam 0.3.0 (nesta sessão entregou tela preta; ver metodologia) |

## Metodologia

- Frames **pré-gerados** em 720p/1080p a partir de um desktop sintético com
  texto, imagem e terminal; a captura fica fora da medição de trabalho.
- Conteúdo **typical**: desktop comum com um bloco pequeno em movimento.
  Conteúdo **stress**: rolagem vertical + bloco de ruído (vídeo/jogo).
- 180 frames por condição, 20 de aquecimento; 3 repetições nos casos-chave.
- Ritmo por **deadline absoluto** (`start + i * intervalo`), com
  `time.sleep` + `timeBeginPeriod(1)`, **sem busy-wait**.
- Processo em prioridade alta e GC desligado **apenas para medir o teto**.
  O servidor real não fará isso, então os números são otimistas.
- "Trabalho" = conversão BGR→NV12/I420 + `ctx.encode`, sem overlay artificial.
- "Atrasados" = frames cujo trabalho passou de 16,7 ms. **Não significa frame
  perdido**: o pacing continua no deadline absoluto e a taxa média se mantém.
- Bitrate alvo: 6 Mbps em 720p, 8 em 768p, 10 em 900p, 12 em 1080p.

> A captura real via dxcam veio preta nesta sessão (desktop sem conteúdo
> capturável). Por isso os números usam um desktop sintético. Isso evita o
> número otimista de tela vazia, mas não substitui um teste com o uso real.

## Resultados

### 720p60 — o alvo garantido

QSV com `async_depth=2`, conversão direta `cv2.cvtColor` + `nv12`:

| Codec | Conteúdo | fps entregue | Trabalho médio | p95 | Máx | Atrasados | Banda | KB/frame | CPU |
|---|---|---|---|---|---|---|---|---|---|
| **h264_qsv** | typical | 60,2–60,3 | **5,8–8,7 ms** | **16,3–21,7 ms** | 16,7–34,1 | **5,0–18,8%** | 3,0 Mbps | 6 | 135–141% |
| **h264_qsv** | stress | 60,2–60,3 | **6,5–7,4 ms** | **16,4–19,4 ms** | 16,7–25,2 | **6,2–8,8%** | 5,9 Mbps | 12 | 98–138% |
| libx264 | typical | 60,0–60,2 | 8,8–9,3 ms | 19,4–20,4 ms | 24,8–36,5 | 20,6% | 3,9–5,9 Mbps | 8–12 | 222–274% |
| libx264 | stress | 60,2 | 9,3 ms | 20,4 ms | 24,8 | 20,6% | 5,9 Mbps | 12 | 274% |
| h264_qsv | typical, **30 fps** | 30,2 | 4,9 ms | 9,3 ms | 12,5 | **0,6%** | 1,5 Mbps | 6 | 31% |

Leitura: com QSV, o pipeline cabe com folga em 16,7 ms na maior parte do tempo.
As 3 repetições de 720p60 ficaram entre **5% e 19% de frames acima do
intervalo**, com p95 de **16–22 ms**. É fluido, mas não "zero jitter" — o
`async_depth=2` compra suavidade ao custo de até ~2 frames de fila (~33 ms de
latência adicional no pior caso).

O x264 é o fallback para máquinas sem QSV. Entrega 60 fps, mas consome
2–3× mais CPU e tem p95 pior; em notebook ULV isso aparece como engasgo.

### 1080p60 — funciona, mas não é sólido nesta máquina

| Codec | Conteúdo | fps entregue | Trabalho médio | p95 | Atrasados | Banda | CPU |
|---|---|---|---|---|---|---|---|
| h264_qsv | typical | 54,7–60,2 | 8,6–17,3 ms | 22,2–30,7 ms | **10,6–50,0%** | 5,3 Mbps | 103–237% |
| h264_qsv | stress | 55,6–60,0 | 13,1–16,9 ms | 23,8–31,4 ms | **45,0–50,0%** | 8,8–11,6 Mbps | 136–202% |
| libx264 | typical | 60,3 | 15,2 ms | 33,4 ms | 48,1% | 6,6 Mbps | 304% |
| libx264 | stress | 60,2 | 11,3 ms | 37,7 ms | 15,6–48,1% | 11,7 Mbps | 225% |

Leitura: a média chega perto de 60, mas **metade dos frames estoura o
intervalo** em várias execuções. Na prática aparece como micro-travamento
periódico. `async_depth` 2/3/4 não resolveu; 4 piorou. **1080p60 não deve ser
vendido como estável nesta máquina.**

### 1080p30 — o ponto suave

| Codec | Conteúdo | fps entregue | Trabalho médio | p95 | Atrasados | Banda | CPU |
|---|---|---|---|---|---|---|---|
| **h264_qsv** | typical | 30,1 | 12,1–13,4 ms | **17,0–24,1 ms** | **0,6–1,9%** | 2,7 Mbps | 58–83% |
| **h264_qsv** | stress | 30,1 | 13,2–19,2 ms | 17,0–23,2 ms | **0,6–1,2%** | 4,7–5,8 Mbps | 72–84% |
| libx264 | typical | 30,1 | 13,2 ms | 35,2 ms | 6,2% | 3,3 Mbps | 116% |

Leitura: 1080p30 é estável e barato. É a melhor opção para quem prioriza
resolução máxima sem engasgo.

### Resoluções intermediárias a 60 fps (QSV)

| Resolução | Conteúdo | fps | Trabalho médio | p95 | Atrasados | Banda |
|---|---|---|---|---|---|---|
| 1366×768 | typical | 60,3 | 9,7 ms | 21,3 ms | 22,5% | 3,2 Mbps |
| 1366×768 | stress | 60,1 | 10,1 ms | 21,8 ms | 21,2% | 7,6 Mbps |
| 1600×900 | typical | 60,0 | 11,3 ms | 24,9 ms | 12,5% | 4,0 Mbps |
| 1600×900 | stress | 60,2 | 10,5 ms | 24,8 ms | 20,6% | 9,5 Mbps |

1366×768 é quase tão confortável quanto 720p. 1600×900 já começa a encostar
no limite: serve como "60 fps quando o hardware ajudar", não como garantia.

### JPEG atual (baseline)

| Resolução | Qualidade | Encode | KB/frame | Banda a 60 fps |
|---|---|---|---|---|
| 1280×720 | q55 | 4,3 ms | 61 KB | 30,1 Mbps |
| 1280×720 | q70 | 4,7 ms | 73 KB | **36,1 Mbps** |
| 1280×720 | q80 | 4,3 ms | 88 KB | 43,3 Mbps |
| 1920×1080 | q55 | 11,6 ms | 114 KB | 56,2 Mbps |
| 1920×1080 | q70 | 10,5 ms | 137 KB | **67,2 Mbps** |
| 1920×1080 | q80 | 10,9 ms | 162 KB | 79,7 Mbps |

O encode JPEG em si não é o gargalo no PC; a **banda** é. A 60 fps, o JPEG
pede 36–67 Mbps — muito acima do que Wi-Fi 2,4 GHz e muitos links de 5 GHz
entregam de forma estável. O H.264 entrega a mesma faixa visual com 3–12 Mbps.

## Validação do bitstream

- 240/240 frames decodificados pelo decoder H.264 do próprio PyAV, em 720p e
  1080p, para QSV e x264.
- Resolução correta na saída (1280×720 e 1920×1080).
- Primeiro pacote em **Annex-B** com NALs `[7, 8, 6, 5, …]` = SPS, PPS, SEI,
  IDR; SPS/PPS no início do stream.
- **Um pacote por frame**, sem B-frames, `pts` começando em 0. Isso é o que o
  MediaCodec precisa para montar a fila de access units sem reordenar.
- QSV e x264 geraram keyframe inicial e P-frames subsequentes normalmente.

## O que fez diferença (e o que foi descartado)

1. **Conversão direta, sem swscale**: `av.reformat` BGR→NV12 custa
   9,6 ms em 720p e 19,2 ms em 1080p; `cv2.cvtColor` + `VideoFrame.from_ndarray`
   caiu para **4,1 ms** e **9,3 ms** na resolução nativa. Foi o maior ganho.
2. **QSV `async_depth=2`**: derrubou o trabalho médio de ~14,6 ms para
   ~6–9 ms e os atrasados de ~31% para 5–19% em 720p. Custo: até ~2 frames de
   fila. `async_depth` 4/8 não melhorou e aumentou a variância.
3. **Codificar na resolução nativa** e deixar o celular escalar no Surface:
   elimina o `cv2.resize` do servidor (8–9 ms por frame).
4. **`low_delay_brc=1` no QSV**: rejeitado. Zerou o atraso, mas derrubou o
   bitrate para ~1 KB/frame (qualidade inaceitável).
5. **`h264_mf` (Media Foundation)**: rejeitado. ~8 frames de atraso
   (≈133 ms a 60 fps), incompatível com tempo real.
6. **`h264_nvenc` / `h264_amf`**: indisponíveis nesta máquina (sem GPU NVIDIA
   ou AMD). O código deve detectar e cair para QSV ou x264.
7. **`libx264` ultrafast + zerolatency**: funciona como fallback, sem atraso,
   mas com 220–305% de CPU a 60 fps.

## Limitações e riscos

- Notebook ULV com throttling térmico: a variância entre execuções é grande
  (o mesmo 1080p60 oscilou de 10% a 50% de frames atrasados).
- Conteúdo sintético: vídeo/games aumentam o bitrate e o custo; os números de
  "stress" são o teto realista, não o caso médio.
- **Não houve teste no Android**: o custo de decode no MediaCodec→Surface não
  foi medido (deve ser muito menor que o Bitmap atual, mas precisa de aparelho).
- **Rede não foi medida**: 720p60 a 3–6 Mbps cabe em USB e 5 GHz; 2,4 GHz e
  links ruins vão exigir queda automática para 30 fps/720p.
- Pacing com prioridade alta e `timeBeginPeriod(1)` mede o teto; o servidor
  real deve reservar margem.
- `async_depth=2` adiciona latência de fila; para jogos muito sensíveis, o
  modo 30 fps com `async_depth=1` pode ser preferível.
- "Atrasados" mede jitter de trabalho, não frames descartados.

## Recomendação

### Presets

Manter **30 fps como padrão** e oferecer **60 fps como opção**:

| Preset | Resolução | fps | Codec | Bitrate alvo |
|---|---|---|---|---|
| Baixa | 960×540 | 30 | H.264 (fallback JPEG) | 2,5 Mbps |
| Média (padrão) | 1280×720 | 30 | H.264 | 4 Mbps |
| Alta | 1600×900 | 30 | H.264 | 6 Mbps |
| Máxima | 1920×1080 | 30 | H.264 | 8 Mbps |
| **Fluida 60** | **1280×720** | **60** | **H.264 QSV/x264** | **6 Mbps** |
| 60 experimental | 1600×900 | 60 | H.264 | 10 Mbps |
| 1080p60 | 1920×1080 | 60 | H.264 | 12 Mbps (só com queda automática) |

O preset **1080p60** só deve aparecer em aparelhos/hardware que passarem no
teste de estabilidade; nesta máquina ele não passa. A meta de aceitação:
720p60 com 55–60 fps, p95 < 25 ms e sem congelar por 10 minutos.

### Arquitetura para a próxima fase

- **Servidor**: módulo `h264.py` com PyAV in-process; detecção
  `h264_qsv` → `h264_nvenc` → `h264_amf` → `libx264`; QSV `async_depth=2`;
  x264 `ultrafast`/`zerolatency`/sem B-frames; conversão `cv2.cvtColor` direta.
- **Protocolo v4**: HELLO anuncia `video:["h264","jpeg"]`; `VIDEO_CONFIG`
  (0x18) com SPS/PPS; `VIDEO_H264` (0x17) com cursor + flags + access unit;
  pedido de IDR (`{"t":"key"}`); app antigo e servidor antigo continuam em JPEG.
- **Fluxo**: nunca descartar pacote H.264 (quebraria a referência); com backlog
  alto, reduzir captura/bitrate e pedir IDR; `TCP_NODELAY`; pacing por deadline.
- **Android**: `MediaCodec` (`video/avc`) com saída direta para `Surface`,
  `KEY_LOW_LATENCY` quando API 30+, fila de 1–2 access units, `SurfaceView`
  como vídeo e `RemoteView` como overlay de cursor/gestos; fallback JPEG.
- **Empacotamento**: adicionar `av` ao `requirements.txt` e ao
  `Poltergeist.spec` (já existe `hook-av.py` no PyInstaller hooks contrib).

## O que não foi feito

- Nenhuma alteração em `server/` ou `android/`.
- Nenhum build de APK ou `.exe`.
- Nenhum teste em aparelho Android real.
- Nenhum teste de rede (Wi-Fi/USB) ou de latência ponta a ponta.

## Próximos passos (aguardando autorização)

1. Implementar protocolo v4 + `server/h264.py` + fallback + logs + CLI + spec.
2. Implementar `H264Decoder`/Surface + presets 60 + estatísticas no app.
3. Validar build do APK e do `.exe`, testar USB e Wi-Fi, atualizar README/Roadmap.

## Reprodução

```powershell
server\.venv\Scripts\python.exe spike\h264_bench.py --sizes 1280x720,1920x1080 --modes capacity,paced,jpeg

server\.venv\Scripts\python.exe spike\paced_encode.py `
  --frames 180 --warmup 20 --pre 24 --fps 60,30 `
  --modes typical,stress --codecs libx264,h264_qsv `
  --conv auto --qsv-async 2
```

Os `.h264` e JSONs gerados são temporários e ficam fora do Git.
