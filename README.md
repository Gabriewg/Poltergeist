<p align="center">
  <img src="banner.jpg" alt="Poltergeist" width="100%">
</p>

# Poltergeist

**Português** · [English](README.en.md)

Controle remoto do seu PC Windows pelo celular — **sem nuvem, sem conta e sem
internet**. O servidor roda no PC, captura a tela e envia por TCP; o app Android
mostra a imagem e transforma toques e teclas em eventos de mouse e teclado.

Funciona por **Wi-Fi** (mesma rede) e por **USB** (mais rápido e estável, usando
`adb reverse`). Para acessar de qualquer lugar, o caminho recomendado é o
[Tailscale](https://tailscale.com/), que cria uma VPN privada entre os aparelhos.

```
 celular (APK)                       notebook (server.py)
 ┌────────────────┐   TCP 8765      ┌──────────────────────┐
 │ tela + toques  │ ──────────────▶ │ eventos → SendInput  │
 │ RemoteView     │ ◀────────────── │ JPEG → tela capturada│
 └────────────────┘                 └──────────────────────┘
        ▲                                     ▲
        └──────── UDP 8766 (descoberta) ──────┘
```

## Windows: o app (Poltergeist.exe)

O jeito recomendado de usar no PC é o **Poltergeist.exe**: uma janela única, no
estilo RustDesk/AnyDesk, com tudo em um lugar só — ligar o servidor, QR de
pareamento, PIN, aparelhos e sessões. Nada de abrir `.bat` nem console.

1. Baixe `Poltergeist.exe` na página de
   [Releases](https://github.com/Gabriewg/Poltergeist/releases).
2. Confira o SHA-256 (os arquivos `Poltergeist.exe.sha256` e
   `PoltergeistService.exe.sha256` vão junto):

   ```powershell
   Get-FileHash .\Poltergeist.exe -Algorithm SHA256
   Get-FileHash .\PoltergeistService.exe -Algorithm SHA256   # se for usar o serviço
   ```

   O hash precisa ser igual ao publicado na release.

   > **Aviso do Windows:** como o `Poltergeist.exe` não tem assinatura digital
   > paga, o SmartScreen pode mostrar *"O Windows protegeu o computador"* e
   > alguns antivírus podem alertar. Isso é esperado em um programa portátil sem
   > assinatura. Confira o SHA-256 acima; se bater, clique em **Mais
   > informações → Executar assim mesmo**.
3. Dê duplo clique. Na primeira execução a própria janela pede o PIN e cria o
   certificado TLS; o servidor já sobe ligado.

A release também traz o **`PoltergeistService.exe`** (opcional): ele é o serviço
que mostra o UAC na tela do celular e permite controlar janelas elevadas. Só
instale se quiser esse recurso; num **console elevado**, na pasta onde baixou os
dois `.exe`:

```powershell
.\PoltergeistService.exe --install
```

Ele copia os binários para `C:\Program Files\Poltergeist` e registra o serviço.
Os interruptores (e o `--install`) ficam em
[`docs/servico-windows.md`](docs/servico-windows.md).

Fechar (X) minimiza para a bandeja, como no AnyDesk. Para encerrar de verdade,
use **Sair** no menu da bandeja ou no rodapé da janela.

### Android: o app

Baixe o `Poltergeist-<versão>.apk` na mesma página de
[Releases](https://github.com/Gabriewg/Poltergeist/releases) e instale no
celular (sideload). O app exige **Android 10+ (API 29)**, a versão mínima com
TLS 1.3. Em aparelhos mais antigos o Android recusa a instalação — é
proposital, porque sem TLS não existe conexão segura.

O app avisa quando há versão nova (checagem diária da API pública do GitHub),
mas **só abre a página oficial de releases no navegador** — ele nunca baixa
nem instala nada sozinho.

O APK é assinado com a chave de release do projeto, guardada em **GitHub
Secrets** (nunca no repositório): a versão nova instala **por cima** da
anterior. A exceção é quem instalou a **2.0.0**, que usava uma chave que ficou
pública: desinstale uma vez (isso apaga o pareamento salvo no app) e instale a
2.0.1 ou mais nova.

### Onde ficam os dados

O executável **não carrega nenhum segredo**. PIN, certificado, aparelhos e log
são criados em `%LOCALAPPDATA%\Poltergeist` na primeira execução:

| Arquivo | Para que serve |
|---|---|
| `pin.txt` | chave derivada do PIN (PBKDF2; o PIN em si nunca é gravado) |
| `cert.pem` / `key.pem` | certificado ECDSA P-256 e chave privada do TLS |
| `trusted.pem` / `trusted.key` | certificado Let's Encrypt do nome MagicDNS via Tailscale e chave (opcional, HTTPS confiável no navegador) |
| `devices.json` | credencial exclusiva de cada aparelho pareado |
| `auth_state.json` | bloqueios do limite de tentativas |
| `server.log` | log rotativo |

Para usar outra pasta (modo portátil ou testes), defina
`POLTERGEIST_DATA_DIR` antes de abrir o programa.

Se você já usava o nome antigo (**PocketDesk**), nada se perde: na primeira
execução o app copia `%LOCALAPPDATA%\PocketDesk` para a pasta nova (PIN,
certificado e aparelhos incluídos) e registra isso no log. A pasta antiga é
mantida como cópia de segurança; apague-a quando tiver certeza. A variável
`POCKETDESK_DATA_DIR` também continua sendo aceita.

Se você tinha o app antigo (`com.localcontrol`), pode desinstalá-lo: ele é um
pacote separado e não compartilha dados com o novo.

Se você rodava pelo Python, os dados ficam em `server/` (PIN, certificado e
aparelhos) e são independentes da pasta do executável: ao passar a usar o
`Poltergeist.exe`, o app avisa que a chave mudou (**Possível interceptação**) e
oferece **Re-parear** — aceite só porque a troca foi sua.

Links de QR antigos (`localcontrol://...`) e o APK anterior continuam
funcionando: o app lê os dois esquemas e o servidor responde à descoberta UDP
antiga. Só o link novo, `poltergeist://`, é gerado daqui em diante.

## Recursos

- **Janela desktop (`Poltergeist.exe`)**: servidor, QR, PIN, aparelhos e sessões
  em uma tela só, com tema preto e vinho.

- Vídeo da tela em JPEG com qualidade, resolução e FPS ajustáveis em tempo real.
- Vídeo **H.264** por padrão (MediaCodec no app; QSV/NVENC/AMF/libx264 no
  PC, preferindo encoder de hardware) e **HEVC** apenas como opção explícita
  **Economia de dados** (menu **?**), habilitada só quando o PC tem encoder
  HEVC por hardware e o aparelho decodifica HEVC, com queda automática para
  H.264 e depois JPEG
  (veja [Vídeo H.264/HEVC](#vídeo-h264hevc-opcional-com-fallback)).
- Captura por **DXGI Desktop Duplication** (GPU, ~8 ms/quadro) com fallback
  automático para **GDI** (`mss`, ~33 ms).
- Mouse (absoluto e touchpad), teclado, rolagem, clique direito, arrastar e zoom.
- Suporte a **múltiplos monitores**.
- **Descoberta automática** do PC na rede local (UDP broadcast).
- **Controles de confiança**: aprovação opcional no PC (com confiança
  temporária), bloqueio por aparelho/IP, limites de sessões simultâneas e de
  duração, **Modo viagem** (só Tailscale/USB), alerta de nova rede no PC e no
  celular, biometria para conectar e contagem regressiva de aprovação no app.
- **Cliente web no navegador**: abra `https://IP-DO-PC:8765/` no celular ou no
  computador (aceite o certificado local), digite o PIN e controle o PC pelo
  navegador: toque/touchpad com gestos, teclado e teclas especiais, macros,
  ajustes (presets, latência mínima, sensibilidade, monitor), área de
  transferência e som do PC — HTTP/HTTPS e WebSocket na mesma porta TLS do app
  (ALPN `http/1.1`), vídeo JPEG e os mesmos controles de confiança, bloqueio,
  modo viagem e limites de sessão. Com o **Tailscale**, ative o **HTTPS
  confiável** na janela do PC para abrir pelo nome `.ts.net` sem o aviso de
  certificado do navegador.
- **Wake-on-LAN**: o servidor anuncia os MACs das placas físicas no `SCREEN` e
  na descoberta UDP; o app guarda por perfil e o botão **Ligar PC
  (Wake-on-LAN)** envia o pacote mágico em broadcast (portas 9 e 7) para ligar
  o PC desligado na mesma rede.
- **Último PC em um toque**: a tela inicial lembra o nome, o modo e a última
  sessão de cada perfil e reconecta com um toque; **Rede**/**USB** alternam o
  endereço sem redigitar o IP.
- **Fantasminha por perfil**: escolha entre 10 fantasminhas (Clássico, Cafezeiro,
  Caveira, Cowboy, Energético, Feliz, DJ, Estiloso, Nerd e Raivoso); **Casa** e
  **Fora** guardam o seu, que vira a capa da tela inicial e o avatar do último PC.
- **Teclas especiais** (Esc, Tab, Win, setas, PrtSc e **F1–F12**) em um painel
  que rola na horizontal.
- **Macros** (atalhos personalizados): uma sequência de teclas, texto e pausas
  que roda no PC com um toque. Fica no menu **⋯ → Macros**, salva no celular e
  é enviada inteira em uma mensagem — o PC executa os passos em ordem, sem o
  atraso da rede entre eles.
- **Barra fixa de macros favoritas**: marque macros com a estrela em **⋯ →
  Macros** ou com o checkbox **Favorita na barra fixa** no editor; as favoritas
  aparecem como botões (sem faixa de fundo) na ordem da lista, com rolagem
  horizontal e um toque executa. A barra fica acima da barra inferior (ou no
  rodapé quando ela está oculta) e some sem favoritas, no PiP, no modo só
  touchpad, com teclado aberto, com gamepad ligado ou durante UAC.
- **PiP (Picture-in-Picture)**: o botão **PiP** no topo ou Home/Apps recentes
  abrem o vídeo numa janelinha para acompanhar o PC enquanto usa outro app. No
  PiP ficam só o vídeo e o som do PC (se ligado), sem controles nem macros; a
  reconexão e o pedido de UAC aparecem num aviso compacto e a decisão do UAC
  acontece ao expandir. O PiP não existe no modo só touchpad.
- **Recentes e MagicDNS**: o app guarda os últimos 8 PCs (menu **⋯ → Recentes**)
  e reconecta com um toque; o servidor anuncia o nome do próprio PC no Tailscale
  como `dns` no `SCREEN`, e o app oferece **Conectar pelo nome do Tailscale**
  quando o IP `100.x.y.z` muda. Sem Tailscale nada muda.
- **Pareamento por QR Code** com token de uso único (2–5 min): o app lê o QR,
  fixa a chave do PC e recebe uma credencial exclusiva do aparelho — sem digitar
  PIN e sem comparar impressão digital à mão.
- **Transferência de arquivos nos dois sentidos** (PC ↔ celular), sem nuvem:
  canal TLS próprio na mesma porta, `.part` retomável, SHA-256 conferido e
  limite de banda que não atrapalha o vídeo. O celular envia pelo seletor do
  Android (SAF) e recebe em `Download/Poltergeist`; o PC recebe em
  `Downloads\Poltergeist`.
- **Área de transferência nos dois sentidos** (texto, até 16 KiB): o item
  **Área de transferência** (menu **⋯** da barra) envia o texto copiado no
  celular, pega o texto do PC e liga ou desliga a sincronização automática nos
  dois sentidos. O caminho automático
  ignora o texto que acabou de chegar (anti-eco) e não despeja no outro lado o
  que já estava copiado antes de conectar.
- **Som do PC no celular** (opt-in por sessão): o item **Som do PC** (menu
  **⋯**) captura o que está tocando no PC por **WASAPI loopback**, codifica em
  **Opus 48 kHz/estéreo** (64 kbps, quadros de 20 ms) e toca no aparelho com
  `MediaCodec`/`AudioTrack`. Vem desligado; pacotes atrasados são descartados em
  vez de acumular latência, e sem dispositivo de saída a sessão segue só com
  vídeo.
- **Credencial por aparelho** (`devices.json`): as conexões seguintes não pedem
  PIN; cada aparelho pode ser revogado no PC, encerrando na hora a sessão
  aberta (controle e arquivos).
- **TLS 1.3** com certificado ECDSA P-256 e *pinning* da chave pública no app.
- **PIN por desafio-resposta**: o PIN nunca trafega; o app assina um nonce com
  HMAC-SHA256 e o servidor guarda apenas a chave derivada (PBKDF2).
- **Aviso de conexão ativa no PC**: ícone de bandeja verde/vermelho, notificação
  e log `>>> CONEXAO ATIVA` quando alguém conecta.
- **Aviso de tela protegida**: detecta UAC, bloqueio, login e janelas elevadas e
  mostra um banner no app, sem derrubar a conexão. Durante a tela segura a
  captura é pausada e volta sozinha ao normal; se uma chamada nativa travar por
  mais de 4 s, um vigia registra as pilhas no log e reinicia a captura. Um pedido
  de administrador também **vibra no celular** e, com o app fora da tela, deixa
  uma **notificação** — o UAC expira sozinho em cerca de dois minutos. Tocar na
  notificação abre a confirmação de imediato; cada pedido exige nova
  autorização e o app nunca responde sozinho.
- **Cartão semântico de UAC** (serviço do Windows opt-in): com o interruptor
  `uac` ligado, o agente lê o `consent.exe` por UI Automation (programa, editor,
  caminho e os botões reais) e o celular mostra um cartão com **Negar** (um
  toque) e **Aprovar** (segurar 1 s). A decisão invoca o botão real do Windows e
  fica amarrada ao token do pedido que o app viu — um prompt novo invalida a
  decisão anterior. O banner do modo UAC pode ser ocultado com um toque; ele
  volta na próxima conexão ou quando o modo é religado.
- **Desligamento por ociosidade**: `PoltergeistService.exe --set-idle MIN` desliga
  o modo privilegiado após `MIN` minutos sem cliente nem mensagem no pipe; o
  celular não consegue religar (novo uso exige o PC).
- **Limite de tentativas** por IP e global, com atraso progressivo e bloqueio
  persistente entre reinícios.
- Controle de fluxo: em rede ruim o servidor **descarta quadros** em vez de
  acumular atraso.
- **Qualidade escolhida pelo usuário**: o preset do app (ou o ajuste do
  cliente web) define resolução, qualidade JPEG, fps e bitrate; o servidor
  aplica exatamente esses valores e nunca muda a qualidade sozinho. O RTT
  enviado pelo app junto do ping serve apenas para o diagnóstico.
- **Latência mínima** (menu **?**, salva no app): perfil opcional que deixa o
  encoder sem fila extra (`async_depth=1` no QSV H.264/HEVC) e pede keyframe ao
  ligar/desligar; apps antigos ficam no perfil padrão.
- **Economia de dados (HEVC opcional)** no menu **?**: preferência persistida
  que só fica ativa quando o PC tem encoder HEVC por hardware e o aparelho
  decodifica HEVC; com queda automática para H.264/JPEG, **reconexão
  instantânea** (captura e encoder sobrevivem 10 s à queda e o último IDR/IRAP
  fica em cache), **cursor a 60 Hz independente do vídeo**, **entrada
  coalescida** no app e **diagnóstico** no menu **?** (fps, kbps, custos, fila,
  RTT e resolução do PC, mais o RTT de entrada medido no celular).
- **PC acordado e monitor sob controle**: enquanto há sessão autenticada o
  Windows não suspende nem apaga o monitor por inatividade; o item **Apagar
  tela do PC** / **Acender tela do PC** (menu **?**) controla o monitor físico.
- App praticamente sem dependências externas: ZXing (com o `androidx.core`) só
  para ler o QR Code; o resto usa APIs do Android.

## Estrutura do repositório

```
.
├── server/                     # servidor Python (Windows)
│   ├── app.py                  # janela desktop (Poltergeist.exe)
│   ├── desktop/                # tema, widgets, host, bandeja e diálogos
│   ├── server.py               # TCP/TLS, captura, protocolo, descoberta e pareamento
│   ├── h264.py                 # codificação H.264/HEVC (PyAV: QSV/NVENC/AMF/x264; HEVC só por hardware)
│   ├── power.py                # mantém o PC acordado e apaga/acende o monitor
│   ├── files.py                # canal de arquivos (protocolo, .part, SHA-256, banda)
│   ├── clipboard.py            # área de transferência do Windows (ctypes, só texto)
│   ├── audio.py                # som do PC (WASAPI loopback + Opus via PyAV)
│   ├── magicdns.py             # nome do PC no Tailscale (MagicDNS)
│   ├── tailscale_cert.py       # certificado HTTPS confiável via `tailscale cert` (opcional)
│   ├── security.py             # PIN (PBKDF2), desafio HMAC, tokens, aparelhos e TLS
│   ├── securelink.py           # cliente do serviço de tela segura (pipe local)
│   ├── stallwatch.py           # vigia de travamento (pilhas + geração nova de captura)
│   ├── service/                # serviço SYSTEM: broker, agente UAC, configuração e pipe
│   ├── tray.py                 # ícone de bandeja do modo console
│   ├── wininput.py             # injeção de mouse/teclado via SendInput
│   ├── iniciar.bat             # abre a janela (--console para o modo antigo)
│   ├── definir-pin.bat         # define/troca o PIN no terminal (modo console)
│   ├── autostart.bat           # execução em segundo plano (usado pelo .vbs)
│   ├── iniciar-oculto.vbs      # sobe o servidor sem janela (legado)
│   ├── instalar-autostart.bat  # atalho na pasta Inicializar (legado)
│   ├── liberar-firewall.ps1    # libera as portas 8765/TCP e 8766/UDP
│   ├── build-exe.bat           # gera dist/Poltergeist.exe + SHA-256
│   ├── build-service.bat       # gera o PoltergeistService.exe + SHA-256
│   ├── Poltergeist.spec        # receita do PyInstaller (app)
│   ├── PoltergeistService.spec # receita do PyInstaller (serviço)
│   ├── gerar_icone_exe.py      # gera .ico e brand.png a partir do icon.jpg
│   ├── test_client.py          # cliente de teste (sem celular)
│   ├── test_files.py           # testes do canal de arquivos (sem celular)
│   ├── test_clip.py            # testes da área de transferência (sem celular)
│   ├── test_audio.py           # testes do áudio (formato WASAPI e Opus)
│   ├── test_pipeline.py        # testes do pipeline H.264 (pausa segura, vigia, câmera)
│   ├── test_encoder.py         # encoder H.264/HEVC, perfil de latência e conversão de cor
│   ├── test_macro.py           # testes das macros (atalhos personalizados)
│   ├── test_magicdns.py        # testes do nome MagicDNS do Tailscale
│   ├── test_tls_cert.py        # testes do HTTPS confiável (Tailscale/Let's Encrypt e SNI)
│   ├── test_pair.py            # testes do pareamento por QR e da credencial
│   ├── test_power.py           # testes de manter acordado e apagar/acender o monitor
│   ├── test_cursor.py          # testes do cursor independente do vídeo
│   ├── test_stats.py           # testes do diagnóstico (STATS e INPUT_ACK)
│   ├── test_reconnect.py       # testes da reconexão instantânea e do cache de IDR
│   ├── test_service.py         # testes do serviço do Windows (Fases 1 a 4)
│   ├── test_version.py         # versão coerente entre servidor, exes, app e changelog
│   ├── bench*.py               # benchmarks de captura/codificação
│   └── requirements.txt
├── android/                    # app Android (Kotlin)
│   ├── app/src/main/java/io/github/gabriewg/poltergeist/
│   │   ├── MainActivity.kt     # interface, perfis e pareamento/MITM
│   │   ├── RemoteClient.kt     # TLS, handshake e recebimento do vídeo
│   │   ├── VideoDecoder.kt     # decodificação H.264/HEVC via MediaCodec
│   │   ├── AudioPlayer.kt      # decodifica Opus (MediaCodec) e toca no AudioTrack
│   │   ├── FileClient.kt       # canal de arquivos (envio/recebimento e retomada)
│   │   ├── FileTransferService.kt # foreground service + notificação de progresso
│   │   ├── Pairing.kt          # parser do link poltergeist:// e token
│   │   ├── LocalCrypto.kt      # PBKDF2, HMAC e impressão digital SPKI
│   │   ├── PinningTrustManager.kt # confia só na chave pública pareada
│   │   ├── RemoteView.kt       # desenho do vídeo e gestos
│   │   ├── StarfieldView.kt    # fundo animado da tela inicial
│   │   └── Discovery.kt        # descoberta UDP do servidor
│   ├── gerar_icone.py          # gera os ícones a partir de icon.jpg
│   ├── build-apk.bat           # compila o APK debug
│   ├── instalar-apk.bat        # instala no celular via adb
│   └── gradlew(.bat)           # Gradle Wrapper (versão fixa do projeto)
├── docs/                       # site estático e docs do serviço do Windows
├── .github/dependabot.yml      # atualizações automáticas de pip e Gradle
├── .github/workflows/release.yml # gera o exe, o APK e os SHA-256
├── icon.jpg                    # imagem de origem do ícone do app
├── conectar-usb.bat            # configura o túnel USB (adb reverse)
├── SECURITY.md                 # modelo de ameaça e canal de reporte
├── CONTRIBUTING.md
├── CHANGELOG.md
└── LICENSE
```

## Requisitos

| Parte | Requisitos |
|---|---|
| Servidor | Windows 10/11. O `Poltergeist.exe` já traz tudo; para rodar pelo Python, 3.10+ (as dependências são instaladas pelo `iniciar.bat`) |
| App | **Android 10+** (API 29), a versão mínima com TLS 1.3; em versões anteriores o Android recusa a instalação |
| Compilar o app | JDK 17 e Android SDK (API 34); o Gradle 8.7 é baixado pelo wrapper |

## 1. Rodar o servidor no PC

O caminho recomendado é o **`Poltergeist.exe`** (veja
[Windows: o app](#windows-o-app-poltergeistexe)): a janela liga o servidor,
mostra o QR, cria o PIN no primeiro uso e avisa quando alguém conecta.

Para desenvolver ou rodar pelo Python, dê duplo clique em
**`server/iniciar.bat`** (abre a mesma janela) ou use `iniciar.bat --console`
para o modo antigo, com terminal. Manualmente:

```powershell
cd server
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\pythonw.exe app.py                # janela
.venv\Scripts\python.exe server.py --set-pin    # PIN no terminal (modo console)
.venv\Scripts\python.exe server.py              # servidor no console
```

No modo console, o `--set-pin` pede o PIN duas vezes (não fica no histórico do
shell). O servidor mostra a versão, os IPs e a impressão digital da chave
pública:

```
[2026-01-01 12:00:00] versao 2.7.0
[2026-01-01 12:00:00] TLS 1.3 ativo (certificado ECDSA P-256).
[2026-01-01 12:00:00] impressao digital da chave publica (confira no app):
[2026-01-01 12:00:00]   nkIw NS/a dvHD L5Fg ipLe G0/t /KuQ B7Lm 7bgt TohR vYc=
[2026-01-01 12:00:00] ouvindo em 192.168.0.10:8765
[2026-01-01 12:00:00] pronto. Abra o app no celular e conecte.
```

No modo console também aparece o **QR de pareamento** (veja
[Pareamento por QR](#pareamento-por-qr-recomendado)). A impressão digital é da **chave
pública (SPKI)**, não do certificado inteiro. Se você renovar o certificado
mantendo o `key.pem`, o app não precisa re-parear.

### Opções

A janela aceita `--port`, `--discovery-port` e `--no-gpu`; todo o resto (PIN,
aparelhos, QR, autostart) é feito na própria tela. O `server.py` continua com as
opções de console:

| Opção | Padrão | Descrição |
|---|---|---|
| `--port` | `8765` | Porta TCP |
| `--discovery-port` | `8766` | Porta UDP da descoberta |
| `--bind` | `0.0.0.0` | Interface de escuta |
| `--monitor` | `1` | Monitor inicial (1 = principal) |
| `--set-pin` | — | Define/troca o PIN (pede no terminal) e sai |
| `--no-tls` | — | Desliga o TLS (**só diagnóstico**; exige PIN de 8+ caracteres) |
| `--cert` / `--key` | `cert.pem` / `key.pem` | Par certificado/chave alternativo |
| `--width` | `1600` | Largura inicial do vídeo |
| `--quality` | `70` | Qualidade JPEG inicial |
| `--fps` | `30` | FPS inicial |
| `--video` | `auto` | `auto` (H.264 por padrão com encoder de hardware quando disponível; HEVC só como "economia de dados" pedida pelo app), `h264`, `hevc` (preferido, exige HEVC por hardware) ou `jpeg` |
| `--encoder` | `auto` | `auto`, `h264_qsv`, `h264_nvenc`, `h264_amf`, `libx264`, `hevc_qsv`, `hevc_nvenc` ou `hevc_amf` |
| `--no-gpu` | — | Força captura GDI (`mss`) em vez de DXGI |
| `--pair-ttl` | `180` | Validade do QR em segundos (30 a 600) |
| `--no-qr` | — | Não mostra o QR ao iniciar (use `q` no console) |
| `--qr-open` | — | Abre `pair.png` no visualizador ao iniciar |
| `--no-tray` | — | Não usa ícone de bandeja (aviso só no console) |
| `--forget-devices` | — | Revoga todos os aparelhos pareados e sai |

```powershell
python server.py --port 8765 --width 1600 --quality 70 --fps 30
python server.py --monitor 2
python server.py --no-gpu
```

### PIN e arquivos locais

O PIN é uma configuração **local** e não deve ser passado por `--pin` (ficaria
no histórico do shell). Na janela, use o botão **Trocar** ao lado do PIN. No modo
console:

```powershell
server\definir-pin.bat
# ou:
cd server
.venv\Scripts\python.exe server.py --set-pin
```

No `Poltergeist.exe`, os arquivos ficam em `%LOCALAPPDATA%\Poltergeist`; rodando
pelo Python, em `server/` (tudo ignorado pelo Git):

| Arquivo | Conteúdo |
|---|---|
| `pin.txt` | salt + chave derivada do PIN (PBKDF2-HMAC-SHA256, 210 mil iterações). **Não contém o PIN.** |
| `cert.pem` | certificado autoassinado ECDSA P-256, validade de 5 anos |
| `key.pem` | chave privada (permissões restritas à sua conta) |
| `trusted.pem` | certificado Let's Encrypt do nome MagicDNS obtido via `tailscale cert` (opcional; usado só no SNI `.ts.net`) |
| `trusted.key` | chave privada do certificado confiável (permissões restritas) |
| `auth_state.json` | tentativas/bloqueios de PIN (persistem entre reinícios) |
| `devices.json` | credenciais dos aparelhos pareados (ID + chave de 32 bytes) |
| `trust.json` | controles de confiança: aprovação, confiança temporária, bloqueios, limites, modo viagem e redes conhecidas (ignorado pelo git) |
| `pair.png` | último QR gerado no modo console (apague depois de usar) |
| `server.log` | log rotativo, com data/hora e IP de cada falha |

Política do PIN:

- **com TLS** (padrão): mínimo de 4 caracteres — um PIN de 4 dígitos só é aceito
  porque o transporte é criptografado e há rate limit;
- **sem TLS** (`--no-tls`): mínimo de **8 caracteres**. O servidor recusa subir
  com um PIN curto nesse modo.

No modo console, reinicie o servidor depois de trocar o PIN. Na janela a troca
vale na hora. Aparelhos já pareados continuam conectando pela credencial
própria; para uma conexão manual nova, use o mesmo PIN no app (o app pergunta a
digital do PC só no primeiro pareamento).

### Firewall

Na janela, use o botão **Liberar firewall** no rodapé (o Windows pede
confirmação de administrador uma vez). Se preferir o popup do Windows,
**permita o acesso em redes privadas**. Ou, no PowerShell como Administrador:

```powershell
powershell -ExecutionPolicy Bypass -File server/liberar-firewall.ps1
```

### Iniciar junto com o Windows

Na janela, ligue a chave **Iniciar com o Windows** no rodapé: ela cria (ou
remove) um atalho na pasta Inicializar do usuário, sem pedir senha.

O modo antigo continua disponível: **`server/instalar-autostart.bat`** cria um
atalho para `iniciar-oculto.vbs`, que sobe só o servidor, sem janela. O
autostart **não precisa de administrador**, mas só funciona com a sessão aberta
— a captura de tela depende da área de trabalho do usuário.

Se o servidor já estiver rodando, uma segunda instância apenas falha ao abrir a
porta e sai. Para reiniciar, feche o processo `python.exe` antes.

## 2. Compilar o app Android

Para só usar, baixe o APK da release (veja
[Android: o app](#android-o-app)). O resto desta seção é para compilar:

```powershell
cd android
.\build-apk.bat
```

O script localiza o JDK 17 e o Android SDK, cria o `local.properties` se
necessário e chama o Gradle. A saída fica em:

```
android/app/build/outputs/apk/debug/app-debug.apk
```

Para compilar manualmente, use o wrapper (na primeira vez ele baixa o Gradle
8.7, então precisa de internet):

```powershell
cd android
$env:JAVA_HOME = "C:\Program Files\Eclipse Adoptium\jdk-17.0.21.9-hotspot"
.\gradlew.bat assembleDebug
```

Também é possível abrir a pasta `android/` no Android Studio e usar
**Build → Build APK(s)**.

Instalar no celular conectado:

```powershell
adb install -r android\app\build\outputs\apk\debug\app-debug.apk
```

> O `local.properties` (que aponta o SDK) é gerado automaticamente e **não** vai
> para o Git. O mesmo vale para o APK compilado.

### Ícone do app

O ícone é gerado a partir de **`icon.jpg`** (raiz do projeto). Se trocar a imagem,
rode de novo e recompile:

```powershell
server\.venv\Scripts\python.exe android\gerar_icone.py
```

O script cria `mipmap-mdpi…xxxhdpi/ic_launcher.png` (Android antigo) e
`ic_launcher_foreground.png` (ícone adaptativo do Android 8+), além de
`android/preview_icone.png` para conferência.

## 3. Conectar

### Pareamento por QR (recomendado)

Na primeira conexão de cada aparelho, use o QR — ele resolve o problema de
"como confiar na chave do PC" sem comparar impressão digital à mão.

1. Com o servidor rodando, o QR aparece na janela (no modo console, também é
   salvo em `server/pair.png`).
2. No app, toque em **Parear com QR Code** e aponte a câmera. Se preferir, use
   **colar o link** no diálogo de ajuda. Se o link for aberto pela câmera do
   sistema (fora do app), o app mostra PC, porta e chave e pede confirmação
   antes de conectar.
3. O app confere a chave pública do PC, envia a prova do token e recebe uma
   **credencial exclusiva do aparelho**. A partir daí ele conecta sem PIN.

O QR vale por **180 segundos** (ajuste com `--pair-ttl`, de 30 a 600) e serve
**uma única vez**. O token não é o PIN: ele fica só na memória do servidor,
expira e é consumido no primeiro pareamento. O link tem o formato:

```
poltergeist://192.168.0.10:8765?v=1&fp=<SPKI base64url>&t=<token>&n=<PC>
```

No console do servidor:

| Tecla | Ação |
|---|---|
| `q` | Gera um novo QR (invalida o anterior) |
| `d` | Lista os aparelhos pareados |
| `x` | Encerra o servidor |

Para revogar aparelhos, use **Esquecer aparelhos** na bandeja ou rode o servidor
com `--forget-devices`. A revogação impede novas conexões e **encerra na hora**
a sessão aberta do aparelho (controle e transferências de arquivo).

Na bandeja, o menu tem as mesmas ações. O ícone fica **vermelho** com conexão
ativa (alerta de que alguém está controlando o PC) e **verde** sem conexão; ao
conectar, aparece uma notificação com o nome do aparelho e o IP.

> Trate o QR como uma senha temporária: não o mostre em prints, transmissões ou
> telas compartilhadas. Se ele vazar antes de você usar, gere outro com `q` e,
> por precaução, use **Esquecer aparelhos** no PC.

O pareamento por QR exige TLS (o padrão). Com `--no-tls` ele fica indisponível;
nesse caso use o PIN manualmente.

### USB (rápido e estável)

1. No celular: **Opções do desenvolvedor → Depuração USB** ligada.
2. Conecte o cabo e aceite a autorização que aparece na tela do celular.
3. No PC, rode **`conectar-usb.bat`** (executa `adb reverse tcp:8765 tcp:8765`).
4. No app, toque em **USB** (o campo passa a `127.0.0.1:8765`) e em **Conectar**.

O `adb reverse` precisa ser refeito sempre que reconectar o cabo. Ele é um
comando do PC e é o único passo manual do modo USB.

### Wi-Fi

1. Celular e PC na **mesma rede**.
2. Toque em **Procurar na rede** no app (descoberta UDP automática) ou digite o
   IP mostrado pelo servidor.

### Perfis Casa / Fora

O app guarda **dois endereços** separados (IP + porta):

- **Casa** — IP local do PC, ex.: `192.168.0.10` (no USB, use `127.0.0.1`);
- **Fora** — IP do Tailscale, ex.: `100.x.y.z` (qualquer rede ou 4G).

Toque no perfil antes de conectar. O que estiver nos campos é salvo
automaticamente naquele perfil, inclusive a porta.

### Fantasminha de cada perfil

Cada perfil (**Casa** e **Fora**) guarda o seu próprio fantasminha. Na tela
inicial, toque em **Personalizar fantasminha** e escolha entre 10 opções:
Clássico, Cafezeiro, Caveira, Cowboy, Energético, Feliz, DJ, Estiloso, Nerd e
Raivoso.

A escolha fica salva por perfil e aparece em três lugares:

- na capa da tela inicial, no lugar do fantasma grande;
- no avatar do cartão do último PC;
- na bolha que confirma a troca de fantasminha, com o nome do perfil e o ícone
  escolhido.

Ao alternar entre **Casa** e **Fora**, o fantasminha muda junto — assim dá para
reconhecer de relance em qual perfil o app está. Sem escolha salva, o perfil usa
o **Clássico**.

### Último PC em um toque

Depois da primeira conexão, a tela inicial passa a mostrar um cartão com o nome
do PC, o modo usado (**Rede** ou **USB**), o endereço e há quanto tempo foi a
última sessão. O botão **Conectar** reconecta sem digitar nada; se a credencial
foi apagada em **Esquecer este PC**, ele vira **Parear com QR Code**.

Acima do campo de endereço, os botões **Rede** e **USB** alternam o modo sem
perder o IP: **USB** preenche `127.0.0.1:8765` e lembra o `adb reverse`; **Rede**
devolve o último endereço de rede guardado para aquele perfil.

### Acessar de fora de casa (outro Wi-Fi ou 4G)

O servidor só fala direto na rede local. Para acessar de qualquer lugar sem
abrir porta no roteador e sem sofrer com CGNAT, use o **Tailscale** — uma VPN
WireGuard que dá um IP fixo `100.x.y.z` para cada aparelho.

1. Instale o Tailscale no **PC** (`winget install Tailscale.Tailscale`) e no
   **celular** (Play Store).
2. Entre nos dois com a **mesma conta** e ligue a VPN.
3. No PC, veja o IP com `tailscale ip -4`.
4. No app, use o perfil **Fora** com esse IP na porta `8765` (a descoberta UDP
   não passa pela VPN).

Dicas:

- o PC precisa estar **ligado e sem dormir** (Painel de Controle → Energia);
- o upload da sua internet limita o FPS (10 Mbps ≈ 10–15 fps no preset Médio);
- o PIN (ou o pareamento por QR) é obrigatório: o app usa a credencial do
  aparelho ou o PIN, e o PIN nunca trafega pela rede;
- o Tailscale criptografa o caminho, e o **TLS 1.3** do projeto protege a
  conexão mesmo na rede local. Ainda assim, **não abra a porta 8765 no
  roteador**: o servidor foi feito para LAN/Tailscale, não para a internet.

### Modo viagem e alertas de nova rede

Para usar o PC fora de casa com frequência, ligue **Modo viagem (só
Tailscale/USB)** no cartão **CONFIANÇA** da janela do PC. Com ele:

- o servidor só aceita conexões pelo Tailscale (`100.64.0.0/10` ou
  `fd7a:115c:a1e0::/48`) ou pelo cabo USB (`127.0.0.1`); tentativas pela rede
  local são recusadas com `modo viagem ativo no PC`;
- a descoberta UDP fica muda (o app conecta pelo perfil **Fora** com o IP
  `100.x.y.z` ou o nome MagicDNS);
- o QR de pareamento passa a usar o IP do Tailscale em vez do IP da LAN.

No celular, o app avisa **“Nova rede: …”** quando você troca de Wi-Fi para dados
móveis (ou liga/desliga o Tailscale). Se o PC não estiver num endereço do
Tailscale/MagicDNS, a dica lembra de usar o perfil **Fora**; com Tailscale a
conexão reconecta sozinha. A busca na rede local também avisa quando o celular
não está em Wi-Fi/cabo, em vez de procurar em vão.

No PC, quando um aparelho **pareado** conecta de um IP que ele ainda não tinha
usado (outro Wi-Fi, 4G ou Tailscale), o Poltergeist mostra um aviso **“Nova
rede: … conectou de …”** na janela e na bandeja, sem bloquear a conexão. O
primeiro IP de cada aparelho é guardado em silêncio no `trust.json`; revogar ou
esquecer o aparelho limpa esse histórico.

Se o celular não alcançar o PC em `100.x.y.z`: confira se o Tailscale está
ligado e online nos dois aparelhos (mesma conta), se o Android não está
economizando bateria do Tailscale e se o firewall do Windows permite o servidor
na rede do Tailscale (perfil Privado/Domínio). O nome MagicDNS anunciado no
`SCREEN` oferece um segundo caminho quando o IP muda.

### Cliente web (navegador)

Abra `https://<IP-DO-PC>:8765/` no navegador do celular ou do computador e
aceite o aviso de certificado local (o certificado é autoassinado; a conexão
continua protegida por TLS 1.3). Digite o PIN do PC, escolha qualidade/FPS e
toque em **Conectar**. O cliente web usa só JPEG, desenha a tela e o cursor em
`<canvas>`, envia mouse/toque, rolagem, clique direito, teclado e troca de
monitor, e mostra a aprovação pendente no PC com contagem regressiva. Por baixo
o navegador fala HTTP/HTTPS e WebSocket na mesma porta do app (ALPN
`http/1.1`), então PIN, bloqueio, aprovação, modo viagem, limites de sessão e
alerta de rede são os mesmos do app. Requer TLS (`--no-tls` não tem cliente
web), pois o WebCrypto do navegador só funciona em contexto seguro (HTTPS). A
janela desktop tem o link **Abrir no navegador** e a linha **NO NAVEGADOR**
para copiar o endereço.

Para abrir **sem o aviso de certificado** do navegador, use o **Tailscale**:

1. Ligue o Tailscale no PC e no celular (mesma conta) e ative **HTTPS
   Certificates** no painel do Tailscale
   (`https://login.tailscale.com/admin/dns`). Sem isso o comando
   `tailscale cert` responde que a conta não suporta certificados.
2. Na janela do PC, cartão **SERVIDOR**, clique em **Ativar HTTPS confiável**.
   O servidor pede ao Tailscale um certificado Let's Encrypt para o nome
   MagicDNS (`<pc>.<tailnet>.ts.net`), confere o nome/chave/validade e grava em
   `trusted.pem`/`trusted.key` (renovado sozinho quando faltar pouco).
3. Abra `https://<pc>.<tailnet>.ts.net:8765/` no navegador: o servidor apresenta
   esse certificado somente quando o navegador pede esse nome via SNI. Conexões
   por IP e o app Android continuam no certificado autoassinado com pinning
   SPKI, sem mudar nada para aparelhos já pareados. O mesmo modal permite
   renovar ou remover o certificado e mostra os dias restantes; sem ele, tudo
   funciona como antes (aceitando o aviso local).

A barra inferior reúne **Toque/Touchpad**, **Som**, **Teclado**, **Teclas**,
**Macros** e **Ajustes**. O modo Touchpad segue o app (toque = clique, segurar
= arrastar, dois dedos = rolar, toque duplo = clique duplo, dois dedos tocando =
clique direito) e tem sensibilidade de 0,5× a 3,0× salva no navegador. **Teclas**
tem modificadores (Ctrl/Alt/Shift/Win) e teclas especiais; **Macros** cria,
edita e executa atalhos no mesmo formato do app (até 24 passos, `wait:` e
`texto:`); **Ajustes** troca preset/FPS, liga latência mínima, apaga/acende o
monitor, e envia ou recebe texto da área de transferência. Com a sincronização
automática ligada, o texto copiado no PC aparece no campo do navegador (o
navegador não pode ler o clipboard local sem um toque, então o envio do
navegador para o PC continua manual). **Som** transmite o áudio do PC em Opus
para o WebCodecs do navegador quando o aparelho tem suporte. Ficam fora do
cliente web o Wake-on-LAN, o envio de arquivos e os cartões de UAC do app.

Se a página abrir **sem estilo** (texto solto, botões cinza), confira se você
está no endereço `https://IP-DO-PC:8765/` e não abrindo o arquivo
`server/web/index.html` direto pelo Explorer; recarregue com **Ctrl+F5**. Para
testar, abra `https://IP-DO-PC:8765/style.css`: deve aparecer o código do CSS,
não um erro 404.

### Ligar o PC desligado (Wake-on-LAN)

Com o PC ligado uma vez, o servidor anuncia os MACs das placas físicas
(Ethernet/Wi-Fi) no `SCREEN` e na descoberta UDP; o app guarda por perfil e
mostra o botão **Ligar PC (Wake-on-LAN)** na tela inicial. Toque nele com o
celular na **mesma rede Wi-Fi/cabo** do PC: o app envia o pacote mágico em
broadcast nas portas 9 e 7. Para o PC realmente acordar:

- habilite **Wake on LAN / Power on by PCI-E (PME)** na BIOS/UEFI;
- no Windows, ative **Wake on Magic Packet** nas propriedades do adaptador
  (Gerenciador de Dispositivos → Adaptador de rede → Avançado) e permita que o
  adaptador acorde o computador;
- se o PC não ligar desligado por completo, desative a **Inicialização
  Rápida** do Windows (Painel de Controle → Opções de Energia → Escolher o que
  os botões de energia fazem → Alterar configurações não disponíveis);
- apenas MACs de placas físicas são anunciados (adaptadores virtuais, VPN,
  Tailscale, Bluetooth e túneis ficam de fora).

WOL funciona só na rede local (não atravessa o Tailscale/4G) e o PC precisa
estar desligado em S5 ou suspenso com a placa ainda energizada.

## 4. Gestos

| Gesto | Ação |
|---|---|
| Toque curto | Clique esquerdo |
| Tocar e arrastar (modo **Toque**, sem zoom) | Cursor vai direto ao ponto |
| Pinça com dois dedos | Zoom de 1x a 5x na imagem |
| Um dedo arrastando (com zoom) | Move a visão (pan); toque curto continua clicando |
| Arrastar (modo **Touchpad**, sem zoom) | Move o cursor |
| Toque longo | Segura o botão (arrastar/janela) |
| Dois dedos arrastando | Rolagem (roda do mouse) |
| Toque com dois dedos | Clique direito |
| Botões **Ctrl/Alt/Shift** | Ficam ativos para a próxima tecla |
| **Teclado** | Abre o teclado do celular; o texto vai para o PC |
| **Q: Média** | Alterna qualidade/tamanho/FPS do vídeo |
| **MON n** | Alterna entre monitores (se houver mais de um) |
| **Área de transferência** | Envia/pega texto e liga a sincronização automática |
| **Som do PC** | Liga/desliga o áudio do PC no celular (vem desligado) |
| **Latência mínima** | Liga/desliga o perfil de encoder sem fila extra |
| **Diagnóstico** | Mostra fps, bitrate, custos, fila, RTT e codec do PC |
| **Apagar/Acender tela do PC** | Apaga ou acende o monitor físico do PC |
| **⋯ → Macros** | Cria, edita e executa atalhos personalizados no PC |
| **⋯ → Recentes** | PCs por onde você já passou: um toque reconecta |
| **PiP** (topo) | Abre a janelinha para acompanhar o PC; Home/Apps recentes fazem o mesmo |

O modo de controle é alternado pelo botão **Toque / Touchpad** e fica salvo.

### Macros (atalhos personalizados)

No menu **⋯ → Macros** cada macro tem um nome e uma lista de passos, um por
linha, no editor do app:

| Linha | O que faz |
|---|---|
| `ctrl+shift+esc` | Tecla com modificadores (`ctrl`, `alt`, `shift`, `win`) |
| `win+r` | Abre o Executar do Windows |
| `text: notepad` | Digita o texto (até 200 caracteres) |
| `wait: 300` | Espera 300 ms (10–1000 ms) |
| `# comentário` | Ignora a linha |

Um exemplo de macro "Abrir o Bloco de Notas":

```
win+r
wait: 300
text: notepad
enter
```

A macro é salva no celular (`SharedPreferences`) e executada com um toque. A
sequência inteira vai em **uma** mensagem `INPUT` (`{"t":"macro","s":[…]}`) e o
PC executa os passos em ordem, com 30 ms entre teclas — sem o atraso da rede
entre um passo e outro. Limites: **24 passos** e **2 s** por macro, para uma
macro nunca segurar a entrada. Durante o UAC (tela segura) a macro é recusada,
como qualquer outra entrada; app antigo nunca manda esse tipo e continua igual.

Cada macro pode ser marcada como favorita pela estrela na lista ou pelo
checkbox **Favorita na barra fixa** no editor (flag `f` no JSON salvo). As
favoritas viram botões na barra fixa, na ordem da lista e sem limite, com
rolagem horizontal; um toque executa direto e toques repetidos em até 300 ms
são ignorados. A barra não tem faixa de fundo e fica logo acima da barra
inferior; com a barra inferior oculta, os botões vão para o rodapé.

### PiP (acompanhar o PC)

O botão **PiP** no topo (ou Home/Apps recentes) abre a sessão em uma janelinha
só de visualização: o vídeo e, se ligado, o som do PC continuam; toque, botões,
teclado, gamepad e macros ficam fora dela. No Android 12+ o PiP entra sozinho
ao sair do app; no Android 10/11 o app usa `onUserLeaveHint`. A janelinha mostra
"Reconectando… (n/10)" quando a rede cai e "Pedido de administrador no PC —
toque para abrir" durante um UAC (com notificação); ao expandir, o cartão do
UAC, os avisos e os controles voltam. Abrir seletor de arquivos, leitor de QR,
link de atualização ou Downloads não abre o PiP. O modo só touchpad não tem
PiP. Se a conexão cair de vez ou o servidor recusar, o PiP fecha e o app volta
para a tela de conexão.

### Recentes e nome do Tailscale (MagicDNS)

O app guarda os últimos PCs (até 8, sem repetir endereço+porta) em **⋯ →
Recentes** e no botão **Recentes** da tela de conexão: um toque reconecta,
toque longo remove. O histórico é só local (`SharedPreferences`), com nome,
endereço e quando foi a última conexão; sessões USB (`127.0.0.1`) não entram,
porque o endereço é o mesmo para qualquer PC.

Quem usa Tailscale ganha um endereço que não muda: o servidor lê o nome do
próprio PC uma vez (`tailscale status --json`, campo `Self.DNSName`) e anuncia
no `SCREEN` como `dns` (`<máquina>.<tailnet>.ts.net`). O app guarda o nome e,
em cada PC recente, oferece **Conectar pelo nome do Tailscale** — útil quando o
IP `100.x.y.z` muda. Se a conexão falhar e o nome for conhecido, a dica na
tela já sugere esse endereço.

Nada disso vira dependência: sem Tailscale, sem CLI no `PATH` ou com timeout, o
`SCREEN` simplesmente não leva a chave `dns` e o app segue igual (servidor
antigo também não manda, e app antigo ignora).

Como o nome só resolve com o **Tailscale ligado no celular**, conectar por ele
sem a VPN dá `endereco invalido` e o app explica: “O celular não resolveu
`<nome>`. Se é o nome do Tailscale, ligue o Tailscale (MagicDNS) no celular”.

## 5. Protocolo

Toda mensagem nos dois sentidos:

```
[4 bytes: tamanho big-endian][1 byte: tipo][payload]
```

A mesma porta TLS também atende o **cliente web**: navegadores negociam ALPN
`http/1.1` e recebem HTTP/HTTPS + WebSocket em `/ws`, que por dentro usa o
mesmo protocolo binário acima (`HELLO {"v":5,...,"mac"}` com
`video:["jpeg"]`); clientes sem ALPN (app Android e clientes antigos) continuam
no protocolo binário de sempre. O cliente web não usa H.264/HEVC.

| Tipo | Direção | Payload |
|---|---|---|
| `0x01` VIDEO | servidor → app | `[2 bytes cursorX][2 bytes cursorY][JPEG]` |
| `0x02` SCREEN | servidor → app | JSON `{name, version, w, h, monitor, monitors, tls, codec, encoder, data_saver_ok?, data_saver?, fps, bitrate, vw, vh, files_ok?, files?, clip_ok?, audio_ok?, secure_ok?, secure_uac_ok?, secure_uac_input_ok?, secure_elevated_input_ok?, secure_idle_minutes?, dns?, wol_macs?}` |
| `0x03` CURSOR | servidor → app | `[2 bytes cursorX][2 bytes cursorY]` (só o cursor, ~60 Hz independente do vídeo) |
| `0x10` HELLO | app → servidor | JSON `{v:5, name, width, quality, fps, bitrate, video, hevc_decode?, data_saver?, clip?, clip_auto?, latency?, mac}` + `pid` (QR) ou `device` (aparelho); `video` lista `h264`/`jpeg` e só inclui `hevc` com "Economia de dados" ligada; `hevc_decode` informa que o aparelho decodifica HEVC |
| `0x11` INPUT | app → servidor | JSON do evento; `{"t":"audio","on":bool}` liga/desliga o som; `{"t":"macro","s":[{k,mods}|{kt}|{delay}]}` executa um atalho no PC (até 24 passos e 2 s); `{"t":"r",...,"video":"h264"\|"hevc"\|"jpeg","latency":"min"\|"normal"}` reconfigura; `{"t":"key"}` pede IDR/IRAP; `{"t":"display","off":bool}` apaga/acende o monitor; `{"t":"ping","ts","rtt"}` mede a latência; `ts` em `b`/`c`/`s`/`k`/`kt` gera `INPUT_ACK` |
| `0x12` INFO | servidor → app | JSON `{warn?, on?, control?, uac?, uac_req?, error?}` (aviso não fatal ou erro fatal) |
| `0x13/0x14` PING/PONG | ambos | JSON `{ts}`; o app novo manda `{"t":"ping","ts","rtt"}` em `INPUT` e recebe o PONG com `{ts}` |
| `0x15` CHALLENGE | servidor → app | JSON `{v, kdf, iter, salt, nonce, auth}` |
| `0x16` PAIR_OK | servidor → app | JSON `{v, id, key, name}` (credencial do aparelho, só no pareamento) |
| `0x17` VIDEO_H264 | servidor → app | `[2 bytes cursorX][2 bytes cursorY][1 byte flags][Annex-B]` (bit0 = keyframe); carrega H.264 ou HEVC, conforme o `codec` do `SCREEN` |
| `0x18` VIDEO_CONFIG | servidor → app | H.264: `[2 bytes largura][2 bytes altura][SPS/PPS Annex-B]`; HEVC: `[2 bytes largura][2 bytes altura][0x01][VPS/SPS/PPS Annex-B]` |
| `0x19` FILE_READY | servidor → app | JSON `{ok, max, chunk, rate, dir, resume}` |
| `0x1A` CLIP | ambos | JSON `{"text":...}` (texto nos dois sentidos), `{"pull":true}` (pede o texto do PC), `{"auto":bool}` (sincronização automática); respostas `{"ok":true}`, `{"text":...}`, `{"empty":true}` ou `{"error":...}` |
| `0x1B` UAC | ambos | servidor → app: `{"t":"info","info":{...}}` com os dados do `consent.exe` (`token, pid, title, program, publisher, path, texts, buttons, can_decide, approve, deny, expires_in, reason`) ou `{"t":"result", ok, code, msg}`; app → servidor: `{"t":"refresh"}` ou `{"t":"decide","approve":bool,"token":...}` |
| `0x1C` AUDIO | servidor → app | pacote **Opus** (48 kHz, 20 ms) do som do PC |
| `0x1D` AUDIO_CFG | servidor → app | JSON `{"ok":true,"codec":"opus","rate":48000,"ch":2,"frame_ms":20}` ou `{"ok":false,"error":...}` |
| `0x1E` STATS | servidor → app | JSON a cada 1 s `{fps, target, kbps, bitrate, enc_ms, cap_ms, grab_ms, queue, rtt, codec, enc, w, h}` |
| `0x1F` INPUT_ACK | servidor → app | JSON `{ts}` ecoado de um evento discreto (`b`/`c`/`s`/`k`/`kt` com `ts`) |
| `0x20` FILE_OFFER | ambos | JSON `{id, name, size, mtime, batch, index, total[, rel]}` |
| `0x21` FILE_ACCEPT | ambos | JSON `{id, offset}` (`offset < 0` = recusado) |
| `0x22` FILE_DATA | ambos | `[4 bytes id][4 bytes seq][dados]` (blocos de 64 KiB) |
| `0x23` FILE_ACK | ambos | JSON `{id, received}` (ack cumulativo) |
| `0x24` FILE_END | ambos | JSON `{id, sha256}` |
| `0x25` FILE_RESULT | ambos | JSON `{id, ok, saved, error}` |
| `0x26` FILE_CANCEL | ambos | JSON `{id, reason}` |
| `0x28` FILES_AVAILABLE | servidor → app | JSON `{count, from, first}` (só na conexão de controle) |
| `0x30`–`0x32` | reservados | navegação de pastas (v2, opt-in por aparelho) |

`0x19`–`0x26` só trafegam na **segunda conexão TLS** (mesma porta), aberta com
`HELLO {"purpose":"files"}`. A conexão de controle continua só com vídeo,
cursor, entrada e o aviso `0x28`. Servidores antigos não mandam
`files_ok` no `SCREEN` nem `0x28`; nesse caso o botão de arquivos fica
desabilitado com a dica de atualizar o servidor.

O `0x1A` também viaja na conexão de controle, mas **só depois que o app anuncia
`"clip": true` no HELLO**; o servidor confirma com `clip_ok` no `SCREEN`. Apps
antigos não mandam a capacidade e continuam recebendo só vídeo/entrada;
servidores antigos não mandam `clip_ok`, e o botão **Clip** fica desabilitado.

O `0x1C`/`0x1D` só aparecem depois que o app pede `{"t":"audio","on":true}` em
`INPUT`; o servidor responde `AUDIO_CFG` e começa a capturar. O `SCREEN` anuncia
`audio_ok` para o app mostrar o item **Som do PC**; servidores antigos não
mandam a chave, e o app não envia pedido nenhum (o áudio nunca liga sozinho).
Como a ausência da chave é diferente de “PC sem dispositivo de som”, o app
mostra **Som do PC: atualize o servidor** nesse caso e só usa “Este PC não
conseguiu capturar o som” quando o servidor responde `audio_ok:false`.

O `INFO` com `{"warn":"secure_desktop","on":true}` (UAC/bloqueio/login) ou
`{"warn":"admin_window","on":true}` (janela elevada) é **não fatal**: o app
mostra um banner, mantém os gestos e a conexão, e esconde o banner quando chega
`{"warn":"","on":false}`. O aviso só é enviado quando o estado muda; servidores
antigos não mandam esse campo e apps antigos o ignoram. O campo `error`
continua sendo fatal, como antes.

Com o serviço do Windows rodando, o `INFO` também leva `control`
(`none`/`view`/`input`) e, enquanto há um UAC aberto, `uac:true` mais `uac_req`
com os dados lidos do `consent.exe` (`token, title, program, publisher, path,
texts, buttons, can_decide, expires_in`). O app só oferece **Negar/Aprovar**
quando `secure_uac_input_ok` é verdadeiro, `uac_req.token` veio preenchido e
`can_decide` é verdadeiro; senão continua com o espelho atual (toque por
coordenada), sem adivinhar botão. Se a leitura do `consent.exe` passar de 2 s,
o `INFO` avisa primeiro que há UAC e os detalhes chegam depois pelo `0x1B` (e
por um novo `INFO` com `uac_req`).

### Vídeo H.264/HEVC (opcional, com fallback)

O padrão é **H.264**, com encoder de hardware quando houver (`h264_qsv`,
`h264_nvenc`, `h264_amf`, nessa ordem, e `libx264` como fallback de CPU). O app
anuncia em `HELLO` os codecs que aceita (`video: ["h264","jpeg"]`, conforme o
aparelho) e o bitrate alvo, além de `hevc_decode` (o aparelho decodifica HEVC?)
e `data_saver` (o usuário ligou **Economia de dados**?). O **HEVC** não é mais
automático: só é escolhido quando o app manda `data_saver: true` (ou o servidor
roda com `--video hevc`), o aparelho oferece/decodifica HEVC e o PC tem encoder
HEVC **por hardware** (`hevc_qsv`, `hevc_nvenc` ou `hevc_amf`; o `libx265` não
é detectado para essa opção). Sem isso o servidor mantém H.264; apps antigos
nunca mandam `data_saver` e continuam em H.264/JPEG. O `SCREEN` informa o
`codec` ativo (`h264`/`hevc`/`jpeg`), o `encoder`, `data_saver_ok` (PC e
aparelho podem usar HEVC?) e `data_saver` (pedido ativo), e o servidor manda
`0x18` (CSD) seguido de `0x17`. O app decodifica no `TextureView` com
**MediaCodec** e usa o `RemoteView` só como camada transparente de
cursor/gestos.

No HEVC o CSD vai como VPS+SPS+PPS e o `VIDEO_CONFIG` leva o marcador `0x01`
antes do Annex-B; no H.264 o formato histórico (SPS/PPS, sem marcador) continua
igual. Apps antigos nunca anunciam `hevc` e continuam recebendo só H.264/JPEG;
servidores antigos não conhecem o marcador. Se o decoder do aparelho falhar, o
app pede H.264 (`{"t":"r","video":"h264"}`) antes de cair para JPEG; se o
encoder HEVC falhar no PC, o servidor faz a mesma queda sem derrubar a sessão.
A troca explícita usa `{"t":"r","video":"hevc"}` (liga a economia de dados) e
`{"t":"r","video":"h264"}` (volta ao padrão); pedir JPEG
(`{"t":"r","video":"jpeg"}`) continua funcionando, e o app pode pedir um
keyframe (IDR/IRAP) com `{"t":"key"}`.

Presets com 60 fps são **opcionais** e o padrão continua 30 fps. O preset
`Fluida 60` (720p60) é o alvo em máquinas com encoder forte. O servidor usa um
**pipeline de duas threads**: uma thread captura continuamente e guarda apenas o
quadro mais novo; a outra codifica o quadro anterior. Assim captura e encode
ficam sobrepostos, e se o encoder atrasar o quadro velho é substituído (nunca
enfileirado) - o atraso não acumula e a taxa passa a ser limitada pelo mais
lento dos dois, não pela soma. O app mostra o **fps real/fps pedido** no status
(ex.: `58/60 fps`), então dá para ver na hora quando o PC não acompanha. Medido
numa Intel UHD 620 de notebook (i5-8265U, QSV, tela de 1080p): captura ~1-4 ms e
encode 720p60 em 7-14 ms, com picos de 30 ms sob carga - o suficiente para
chegar perto de 60 fps num PC livre, mas o encoder é quem manda nessa classe de
máquina. `60 exp.` (1600×900) e `1080p60` são experimentais.

O perfil **Latência mínima** (menu **?**) desliga a fila extra do QSV
(`async_depth=1`) e reabre o encoder com um keyframe ao ligar/desligar; sem ele
o comportamento anterior continua. Em todos os encoders o bitrate tem teto
VBV/CBR aproximado (`max_bit_rate` e buffer de 0,5 s), e `libx264` usa
`intra-refresh=1` com `scenecut=0` (o `libx265` fica só no encoder de baixo
nível/testes, não na opção de economia de dados): não há IDR gigante periódico,
mas um keyframe explícito continua saindo como IDR/IRAP. A conversão de cor
reaproveita o buffer de resize por stream e monta o NV12 direto (sem swscale),
~27-34% mais rápida em 1080p→720p.

A qualidade é definida pelo usuário: o preset escolhido no app/cliente web
(ou um ajuste em tempo real) manda resolução, qualidade JPEG, fps e bitrate, e
o servidor aplica exatamente esses valores. Não há ajuste automático de
resolução, fps nem bitrate. O RTT enviado pelo app junto do ping
(`{"t":"ping","ts":.,"rtt":132}`) fica guardado só para o diagnóstico/`STATS`.

Trocar o preset em tempo real reancora o encoder: o servidor força um keyframe e
reenvia o CSD, e o app reconfigura o decoder e refaz o enquadramento. Isso evita
o quadro congelado e o vídeo "com zoom"/cortado ao mudar de resolução. Ao trocar
de codec ou monitor, ou entrar/sair do UAC, a captura é pausada e retomada numa
geração nova - os objetos DXGI/mss só são tocados pela thread que os criou. Na
tela segura (UAC/bloqueio/login) a thread não chama `dxcam`/`mss`: ela fica
pausada e reabre o duplicador quando a área de trabalho normal volta. Se uma
chamada nativa travar por mais de 4 s, o vigia (`stallwatch.py`) despeja as
pilhas de todas as threads no log e reinicia a captura numa geração nova,
abandonando a thread presa sem tocar na câmera atual.

Na reconexão, a captura/encoder continuam vivos por **10 s** e o último IDR/IRAP
(com CSD e resolução) fica em cache por 10 s; se o app voltar nesse período, o
primeiro quadro sai do cache antes do próximo keyframe, sem esperar a tela mudar.

### Transferência de arquivos (PC ↔ celular)

Arquivos **não passam pela conexão de vídeo**: o app abre uma segunda conexão
TLS na mesma porta, autenticada pelo mesmo CHALLENGE/HELLO, com
`"purpose":"files"`. Assim o backlog do vídeo, o `drain()` e a captura nunca são
afetados por uma transferência.

- **PC → celular**: na sessão ativa, use o link **Enviar arquivo** na linha do
  aparelho (ou arraste os arquivos para a janela), ou **Enviar pasta** para
  mandar a árvore inteira de uma vez. O celular mostra nome, tamanho e
  quantidade do lote e pergunta antes de aceitar. Os arquivos vão para
  `Download/Poltergeist` via MediaStore (sem permissão de armazenamento),
  recriando as subpastas da pasta escolhida.
- **Celular → PC**: botões **Arquivos** e **Pasta** na barra do app → seletor do
  Android (SAF) → confirmação com o resumo do lote. O PC mostra de qual aparelho
  veio e pede confirmação uma única vez. O destino é `Downloads\Poltergeist`,
  com o botão **Abrir pasta** e notificação ao salvar.
- **Pastas**: escolher uma pasta envia (ou recebe) todos os arquivos e
  subpastas com **um único aceite**. O caminho relativo vai no campo opcional
  `rel` do `FILE_OFFER` (ex.: `Fotos/2026/a.jpg`); o destino recria a mesma
  árvore. Pastas vazias, arquivos vazios e links simbólicos são ignorados, e o
  caminho relativo é validado contra `..`, caminho absoluto e profundidade
  excessiva. Sem `rel`, o comportamento antigo (arquivo plano) continua igual.
- **Retomada**: o receptor grava um `.part` identificado por
  caminho+tamanho+mtime. Se a conexão cair, a próxima oferta retoma do ponto
  salvo (`FILE_ACCEPT {"id","offset"}`). Só depois do SHA-256 bater o arquivo é
  renomeado/copiado para o destino final. O `.part` é aberto só no primeiro
  bloco, então uma pasta com milhares de arquivos não mantém milhares de
  handles abertos.
- **Banda**: limite padrão de **4 MB/s** com sessão de vídeo ativa, ajustável
  na janela do PC (2/4/8 MB/s ou sem limite, com aviso) e salvo em
  `files.json`. Sem ninguém controlando o PC o limite sobe para ~32 MB/s. O
  limite vale nos dois sentidos; no sentido celular → PC o servidor freia
  atrasando o `FILE_ACK`, sem depender do app.
- **Limites**: até **4 GB por arquivo** (o teto vai no `FILE_READY`), tamanhos e
  offsets em 64 bits, blocos de 64 KiB, janela de 2 MiB em voo e ACK a cada
  512 KiB. O receptor exige espaço livre além do tamanho do arquivo.
- **Lotes**: até **5.000 arquivos por vez** (cada lado avisa e corta o excesso);
  os avisos de salvamento e de falha são agregados e saem **no fim do lote**,
  então uma pasta inteira vira um resumo só. Recusa e expiração da oferta fecham
  a barra do PC com o motivo, em vez de deixá-la presa em "aceite no celular".
- **Colisão de nome**: se já existir um arquivo igual no destino, o novo entra
  como `nome (1).ext`, `nome (2).ext`... — nunca sobrescreve.
- **Navegação de pastas remotas**: os tipos `0x30`–`0x32` e o campo
  `allow_browse` em `devices.json` continuam reservados para a v2 (explorador
  remoto, opt-in por aparelho). Enviar/receber pastas já funciona sem eles.
- **Console sem janela**: não há como perguntar, então ofertas do celular são
  recusadas na hora e registradas no log.

### Área de transferência (texto, PC ↔ celular)

O botão **Clip** usa a própria conexão de controle (tipo `0x1A`, JSON) e não
interfere no vídeo nem no canal de arquivos.

- **Celular → PC**: copie o texto em qualquer app. Com o envio automático
  ligado, o app percebe a mudança (e confere de novo quando volta ao foco) e
  grava no clipboard do PC; **Enviar texto do celular** faz o mesmo na hora. O
  Android 10+ só entrega mudanças de clipboard com o app em primeiro plano.
- **PC → celular**: com **Sincronizar automaticamente** ligado, o
  servidor compara o `GetClipboardSequenceNumber` a cada 0,5 s e empurra o
  texto novo; **Pegar texto do PC** força a leitura. O app aplica com
  `setPrimaryClip`, então o texto pode ser colado em qualquer campo. Com o
  switch desligado os dois sentidos automáticos param; os botões manuais
  continuam funcionando.
- **Anti-eco e baseline**: o texto recém-chegado não volta para o outro lado
  (hash SHA-256 por sessão) e o conteúdo que já estava copiado ao conectar não
  é enviado.
- **Limite**: 16 KiB de UTF-8 por texto, para caber com folga no teto de
  64 KiB das mensagens app → PC; textos vazios, não-texto e maiores que isso
  são ignorados (o pull responde `{"error":"texto grande"}`). Imagens ficam
  para uma versão futura.

### Som do PC (Opus, opt-in por sessão)

O item **Som do PC** (menu **⋯**) usa a conexão de controle e vem **desligado**;
nada é capturado até o usuário tocar no item.

- **Captura**: WASAPI em modo *loopback* no dispositivo de saída padrão, na
  sessão do usuário — sem driver de áudio nem administrador. O buffer é
  convertido para PCM 16-bit (float, 24/32-bit ou 6 canais viram os dois
  primeiros).
- **Codec**: Opus 48 kHz, estéreo, 64 kbps, quadros de 20 ms, codificado pelo
  PyAV (`libopus`) que já vem para o H.264. O app decodifica com `MediaCodec` e
  toca em `AudioTrack` em streaming.
- **Latência**: a fila é curta (50 pacotes no app, 40 no PC). Com a rede
  congestionada os pacotes de áudio são descartados, nunca enfileirados: som
  atrasado não tem valor.
- **Falhas**: sem dispositivo de saída (ou se ele sumir), o PC responde
  `AUDIO_CFG {"ok":false}` e o app avisa; o vídeo continua normal. Desligar o
  item fecha a captura na hora (`{"t":"audio","on":false}`).

### Handshake (PIN por desafio-resposta e credencial)

1. O app abre **TLS 1.3** e confere a chave pública (SPKI) do servidor com a que
   foi salva no pareamento.
2. O servidor envia `CHALLENGE` com um **nonce novo de 32 bytes**.
3. O app responde `HELLO` com um dos três modos:
   - **PIN**: `mac = HMAC-SHA256(PBKDF2(pin, salt, 210000, 32), nonce)`;
   - **QR**: `pid = SHA-256(token)[:32]` e `mac = HMAC-SHA256(token, nonce)`;
   - **aparelho**: `device = <id>` e `mac = HMAC-SHA256(device_key, nonce)`.
4. O servidor confere com `hmac.compare_digest`. O PIN **nunca sai do aparelho**
   e o MAC não pode ser reaproveitado, porque o nonce muda a cada conexão.
5. No modo QR, o servidor consome o token atomicamente, cria a credencial do
   aparelho e a envia em `PAIR_OK`. O app só a grava depois de conferir que o
   PC provou ter a chave do QR.

O `salt`, o `nonce` e o `pid` não são segredos: quem os vê não consegue derivar a
chave sem o PIN/token. Cada falha é registrada no log com data e IP, e tentativas
repetidas sofrem atraso progressivo e bloqueio por IP e global.

Eventos de entrada:

```json
{"t":"m","x":0.5,"y":0.5}           // cursor absoluto (0..1)
{"t":"mr","dx":12,"dy":-3}          // cursor relativo (pixels)
{"t":"b","btn":"left","down":true,"ts":123} // botão (ts gera INPUT_ACK)
{"t":"c","btn":"left","count":1,"ts":124}    // clique
{"t":"s","dy":-120,"dx":0,"ts":125}          // rolagem
{"t":"k","key":"c","mods":["ctrl"],"ts":126} // tecla + modificadores
{"t":"kt","text":"ola mundo","ts":127}       // texto digitado
{"t":"r","width":1600,"quality":72,"fps":30,"video":"hevc","latency":"min"}
{"t":"key"}                         // pede IDR/IRAP
{"t":"display","off":true}          // apaga o monitor do PC
{"t":"ping","ts":128,"rtt":42}      // latência medida no app
{"t":"mon","i":2}
```

O cursor é desenhado no app (o Windows não captura o cursor na imagem), por isso
a posição vai junto de cada quadro — e também no pacote `0x03` quando a tela não
mudou, para o cursor não engasgar. Ao conectar, o app força **paisagem**; ao
desconectar volta para a rotação normal.

## 6. Testar sem o celular

Testes do pareamento por QR (não tocam no servidor real):

```powershell
cd server
.venv\Scripts\python.exe test_pair.py
```

Testes do canal de arquivos (protocolo, retomada, SHA-256, nomes seguros e
pastas/árvore; roda em loopback com sockets reais, sem celular):

```powershell
.venv\Scripts\python.exe test_files.py
```

Testes da área de transferência (leitura/escrita real do clipboard do Windows
via `ctypes`, texto vazio, sequência e hash anti-eco; o texto original é
restaurado no fim e o teste é pulado fora do Windows):

```powershell
.venv\Scripts\python.exe test_clip.py
```

Testes do áudio (formato do WASAPI, conversão para PCM 16-bit e encoder Opus de
20 ms; não precisam de placa de som nem de celular):

```powershell
.venv\Scripts\python.exe test_audio.py
```

Testes do pipeline H.264 (thread de captura entregando quadros, sobreposição
com um encode lento, encerramento limpando câmera/mss, pausa/retomada na tela
segura, vigia que reinicia uma captura travada e câmera exclusiva da thread
H.264; usam um grabber falso, sem abrir a tela):

```powershell
.venv\Scripts\python.exe test_pipeline.py
```

Testes das macros (validação dos passos, ordem de execução, limite de tempo,
recusa no desktop seguro e uma macro de cada vez; usam um teclado falso e não
digitam no seu PC):

```powershell
.venv\Scripts\python.exe test_macro.py
```

Testes do MagicDNS (leitura do `tailscale status --json`, cache, CLI
ausente/erro/timeout e o nome anunciado no `SCREEN`; não chamam o Tailscale de
verdade):

```powershell
.venv\Scripts\python.exe test_magicdns.py
```

Testes dos controles de confiança (aprovação no PC, confiança temporária,
bloqueio por aparelho/IP, limites de sessões/duração, biometria de servidor,
modo viagem, alerta de nova rede e limite de redes; 114 verificações, sem
celular):

```powershell
.venv\Scripts\python.exe test_trust.py
```

Testes do cliente web (HTTP/HTTPS + WebSocket na mesma porta TLS, ALPN,
arquivos estáticos, origem bloqueada, PIN via PBKDF2/HMAC, sessão completa,
`PING`/`PONG`, PIN errado, aprovação no PC, comandos de touchpad/gestos, teclas,
macros, ajustes, clipboard e áudio Opus pelo WebSocket; 38 verificações):

```powershell
.venv\Scripts\python.exe test_web.py
```

Testes do HTTPS confiável do Tailscale (nome MagicDNS, tradução dos erros do
`tailscale cert`, validação SAN/chave/validade, `fetch` e renovação simulados,
estado/ações do host e handshake TLS real com troca de certificado por SNI:
navegador no nome `.ts.net` recebe o confiável, app/IP recebe o autoassinado;
72 verificações):

```powershell
.venv\Scripts\python.exe test_tls_cert.py
```

Testes do Wake-on-LAN (normalização de MAC, pacote mágico, filtro de
adaptadores físicos/virtuais e anúncio de `wol_macs` no `SCREEN` e na
descoberta UDP; 27 verificações):

```powershell
.venv\Scripts\python.exe test_wol.py
```

Testes do encoder H.264/HEVC (opções de x264/x265/QSV, CSD e keyframe dos
dois codecs, H.264 como padrão, HEVC só com "economia de dados"/capacidade
`hevc_decode` e encoder por hardware, negociação com app/servidor antigo e
queda HEVC → H.264 → JPEG, perfil de latência, intra-refresh e conversão de
cor I420/NV12; o encode real é pulado se o encoder não existir):

```powershell
.venv\Scripts\python.exe test_encoder.py
```

Testes de energia (contador de sessões, manter acordado e apagar/acender o
monitor sem tocar no hardware real):

```powershell
.venv\Scripts\python.exe test_power.py
```

Testes do cursor independente (posição inicial, mudança, dedupe e payload de
4 bytes, sem esperar quadro de vídeo):

```powershell
.venv\Scripts\python.exe test_cursor.py
```

Testes do diagnóstico (`STATS` com fps/kbps/custos/fila/RTT/codec, RTT velho
virando `-1`, contadores zerados e `INPUT_ACK` só para eventos com `ts`):

```powershell
.venv\Scripts\python.exe test_stats.py
```

Testes da reconexão instantânea (período de graça da captura, cache do IDR/IRAP
por codec e primeiro quadro saindo do cache):

```powershell
.venv\Scripts\python.exe test_reconnect.py
```

Testes do modo só touchpad (vídeo desligado sem capturar nem codificar, volta ao
codec anterior sem reconectar, trocas rápidas liga/desliga, liberação dos
objetos de captura só quando nenhuma sessão usa vídeo, supervisor da captura
H.264, tag do quadro seguro do UAC amarrado ao pedido atual, "Ver tela" sem
ligar o vídeo normal e app antigo sem tag; 69 verificações):

```powershell
.venv\Scripts\python.exe test_touchpad_only.py
```

Testes do serviço (Fases 1 a 4: enquadramento, protocolo, SDDL, identidade,
configuração, máquina de estados, gate do `consent.exe` com backend falso,
interruptor em tempo real, conversão do quadro, hash da imagem, decisão
amarrada ao token, limite de taxa, desligamento por ociosidade e um round-trip
real no named pipe; não instalam nada e não precisam de admin):

```powershell
.venv\Scripts\python.exe test_service.py
```

Lint (as mesmas regras que rodam no CI):

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m ruff check .
```

O CI (`.github/workflows/ci.yml`) roda o lint, a checagem de sintaxe, os
imports, o `test_version.py` e os demais conjuntos: os **646** sem celular
(28 do pareamento, 22 do canal de arquivos, 5 da área de transferência,
14 do áudio, 38 do pipeline H.264, 97 do encoder H.264/HEVC e conversão,
21 das macros, 38 do MagicDNS, 72 do HTTPS confiável, 114 dos controles de
confiança, 38 do cliente web, 27 do Wake-on-LAN, 12 de energia, 5 do cursor,
22 do diagnóstico, 24 da reconexão e 69 do modo só touchpad) e os **157**
testes do serviço (Fases 1-4), em cada PR e push na `main`. Os testes JVM do
app (`testDebugUnitTest`) também rodam no CI: `UacFrameGateTest` (3),
`PipRulesTest` (4) e `MacroFavoritesTest` (4), 11 no total.

Validação em aparelho real (Moto G86 5G, Android 16) por USB com `adb reverse`:
envio e recebimento de pastas com subpastas nos dois sentidos, SHA-256 dos
arquivos conferido, colisão renomeada para `nome (1).ext` e arquivo vazio
ignorado (sem "falhou" no fim do lote). A área de transferência também foi
validada no aparelho: texto do PC chega automaticamente ao celular (e o botão
**Clip** mostra o status), texto copiado no celular chega ao PC, o switch
desligado bloqueia os dois sentidos automáticos, o envio/pegada manual continua
funcionando, texto de 12.000 bytes passa e o de 20.000 é recusado nos dois
sentidos. No mesmo aparelho e PC, a 2.5.2 passou por quatro ciclos seguidos de
UAC (Negar/Aprovar/Negar/Aprovar): o vídeo voltou sozinho em ~1 s em todos, sem
"Reconectando…" nem 0 fps (detalhes em
[`docs/servico-windows-validacao.md`](docs/servico-windows-validacao.md)).

As dependências de runtime ficam em `requirements.in` (faixas) e o
`requirements.txt` é o lock pinado. Para atualizar o lock:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m piptools compile --output-file requirements.txt requirements.in
```

Cliente de vídeo, sem precisar do celular:

```powershell
.venv\Scripts\python.exe test_client.py 127.0.0.1 8765 40 SEU_PIN
```

Para validar o fluxo H.264 (sem o celular) e salvar/decodificar o bitstream:

```powershell
.venv\Scripts\python.exe test_client.py 127.0.0.1 8765 120 SEU_PIN --video h264 --fps 60 --width 1280 --bitrate 6000000 --save-h264 frame.h264
```

O cliente faz o mesmo handshake do app (TLS 1.3 + desafio/HMAC). Para ver a
impressão digital do servidor sem autenticar:

```powershell
.venv\Scripts\python.exe test_client.py 127.0.0.1 8765 0 "" --show-fingerprint
```

Para exigir a digital exata (pinning):

```powershell
.venv\Scripts\python.exe test_client.py 127.0.0.1 8765 40 SEU_PIN --fingerprint BASE64_DA_SPKI
```

Se o servidor estiver com `--no-tls` (só diagnóstico), use `--no-tls` também:

```powershell
.venv\Scripts\python.exe test_client.py 127.0.0.1 8765 40 "senha-de-8-ou-mais" --no-tls
```

O cliente recebe 40 quadros, salva `frame.jpg` e move o cursor do PC para o
centro — se o cursor andar, a cadeia inteira (captura → rede → injeção) está
funcionando. Com a tela parada o keepalive manda 1 quadro por segundo, então o
teste pode levar ~40 s; mexendo em uma janela ele termina bem mais rápido.

Versão coerente entre servidor, `.exe`, app e CHANGELOG (o que o
`release.yml` confere na tag):

```powershell
.venv\Scripts\python.exe test_version.py
```

## 7. Segurança

O projeto usa **TLS 1.3**, **PIN por desafio-resposta** e **pareamento por QR
com token de uso único** por padrão:

- **Transporte criptografado.** Certificado ECDSA P-256 autoassinado, gerado na
  primeira execução, com validade de 5 anos. O app confia na **chave pública
  (SPKI)**, não no certificado inteiro: renovar o certificado com o mesmo
  `key.pem` não exige re-parear.
- **PIN nunca trafega.** O servidor manda um nonce novo por conexão; o app
  responde `HMAC-SHA256(PBKDF2(pin), nonce)`. O `pin.txt` guarda apenas o
  resultado da KDF (salt + chave), nunca o PIN.
- **QR de uso único.** O token do QR vale 180 s (30–600 s), fica só na memória e
  é consumido no primeiro pareamento. O app envia `pid = SHA-256(token)[:32]` e
  `HMAC-SHA256(token, nonce)`; o token em si nunca trafega.
- **Credencial por aparelho.** Depois do pareamento, cada celular recebe um
  `device_id` e uma `device_key` de 32 bytes, guardados em `devices.json` e nas
  preferências do app. Revogue com `--forget-devices` ou no menu da bandeja; a
  revogação bloqueia novas conexões e derruba na hora a sessão aberta (controle
  e arquivos).
- **Sem MITM silencioso.** Se a chave do PC mudar, o app mostra as digitais
  antiga e nova, **bloqueia** a conexão e só permite re-parear por ação
  explícita do usuário. Não existe "continuar mesmo assim".
- **Aviso de conexão ativa.** A bandeja fica vermelha, mostra notificação e o
  log registra `>>> CONEXAO ATIVA` com nome do aparelho e IP.
- **Avisos de tela protegida são informativos.** O servidor detecta UAC,
  bloqueio, login e janelas elevadas, mas **não** contorna o isolamento do
  Windows. O banner não altera autenticação, TLS nem permissões: ele só evita
  que o usuário remoto pense que a conexão caiu.
- **Força bruta limitada.** Atraso progressivo (1 s, 2 s, 4 s…), bloqueio por IP
  e global (útil no Tailscale, onde cada aparelho tem um IP), persistente entre
  reinícios, e log de cada falha com data/IP.
- **Mensagens limitadas.** O servidor recusa qualquer mensagem do app acima de
  64 KB (o servidor é quem envia os JPEGs) e encerra conexões que não mandam o
  `HELLO` em 5 s.
- **Chaves protegidas.** `key.pem`, `pin.txt` e `devices.json` têm permissões
  restritas à sua conta e estão no `.gitignore`, junto com `pair.png`,
  `auth_state.json` e `*.log`. **Nunca comite** esses arquivos: vazar `key.pem`
  anula o TLS e vazar `devices.json` dá acesso aos aparelhos pareados.

O servidor dá **controle total** do PC a quem autenticar. Rode-o com uma conta de
usuário comum e não abra a porta 8765 no roteador — para acesso fora de casa use
**Tailscale** (ou outra VPN). O `--no-tls` existe só para diagnóstico e exige PIN
de 8+ caracteres; não use em rede não confiável.

O modelo de ameaça completo — o que o projeto protege, o que **não** protege e o
que está fora do escopo — está em [SECURITY.md](SECURITY.md). Para relatar uma
vulnerabilidade, use o
[Security Advisory privado](https://github.com/Gabriewg/Poltergeist/security/advisories/new);
não abra issue pública.

O APK das Releases é assinado com uma chave de release **privada**, guardada nos
GitHub Secrets (`ANDROID_KEYSTORE_B64` e senhas) e nunca no repositório. Para
builds locais de release, aponte `POLTERGEIST_KEYSTORE_PROPERTIES` para o seu
`keystore.properties`; sem isso, o APK sai com a chave de debug local e não
serve para publicar. A chave usada na 2.0.0 foi aposentada.

## 8. Problemas comuns

| Sintoma | Causa provável / solução |
|---|---|
| App não conecta por Wi-Fi | Firewall bloqueando (rode `liberar-firewall.ps1`); redes diferentes; IP errado |
| "Falha: conexão recusada" | O servidor não está rodando ou o firewall bloqueia. Veja `server/server.log` |
| App não conecta por USB | `adb devices` não mostra o aparelho → depuração USB/autorização; rode `conectar-usb.bat` de novo |
| Tela preta no app | Servidor sem monitor válido: teste `--monitor 1` e veja o log. Se aconteceu ao abrir UAC, bloqueio, login ou um programa elevado, veja [Limitações conhecidas](#limitações-conhecidas) |
| Cursor fora do lugar | Escala do Windows (DPI): o servidor já ativa DPI-awareness; reinicie-o |
| Muito lag | Use qualidade menor (`Q:` no app) ou USB; 30 fps a 1280 px é o ponto doce |
| Contador baixo com a tela parada | Normal com DXGI: só envia quando algo muda (keepalive de 1 s). O cursor continua fluido pelo pacote `0x03` |
| Setas não rolam a página | Setas são teclado. Para rolar use **dois dedos arrastando** |
| Teclado do app não digita | Toque em **Teclado** de novo (abre/fecha); o campo é invisível de propósito |
| Clique duplo não registra | Toque duas vezes rápido |
| Não conecta fora de casa | Use Tailscale e o IP `100.x.y.z`; o IP `192.168.x.x` só vale na mesma rede |
| "autenticacao falhou" | O PIN do app é diferente do PC. Rode `definir-pin.bat` e use o mesmo PIN |
| "muitas tentativas de PIN" | Bloqueio após falhas. Espere o tempo indicado; com o servidor parado, apague `server/auth_state.json` para zerar |
| "A chave do PC mudou" | O `cert.pem`/`key.pem` foi regenerado. Confira a digital no PC e só re-pareie se foi você |
| Navegador continua avisando que a conexão não é segura | O aviso é do certificado local. Com Tailscale, ative **HTTPS Certificates** em `https://login.tailscale.com/admin/dns`, clique em **Ativar HTTPS confiável** na janela e abra `https://<pc>.<tailnet>.ts.net:8765/` |
| `tailscale cert` diz "does not support getting TLS certs" | A conta/tailnet ainda não tem certificados HTTPS: ative **HTTPS Certificates** no painel do Tailscale (`https://login.tailscale.com/admin/dns`) e clique em **Ativar HTTPS confiável** de novo |
| "QR inválido ou incompleto" | Link truncado, QR vencido ou de outra versão. Gere outro com `q` no console e leia de novo |
| "pareamento invalido ou expirado" | O token já foi usado ou passou do `--pair-ttl`. Gere um novo QR; se persistir, veja o relógio do PC |
| "aparelho nao reconhecido" | O aparelho foi revogado (`--forget-devices` ou bandeja) ou o `devices.json` foi apagado. Pareie de novo |
| Câmera não abre | Permissão de câmera negada ou aparelho sem câmera. Use **colar o link** no diálogo de pareamento |
| Bandeja não aparece | `pystray`/`Pillow` ausentes ou `--no-tray`. O aviso de conexão continua no console e no log |
| "TLS 1.3 exige Android 10+" | Aparelho antigo: o app exige Android 10 (API 29) ou mais novo e recusa a instalação em versões anteriores |
| "o PC nao aceitou TLS 1.3" | O servidor está com `--no-tls` ou é uma versão antiga. Rode o `server.py` atualizado, sem `--no-tls` |
| Windows avisa "editor desconhecido" ao abrir o `.exe` | O executável não tem assinatura Authenticode. Confira o SHA-256 publicado na release com `Get-FileHash`; o aviso do SmartScreen é o mesmo |
| Som do PC diz "atualize o servidor" | O `.exe` no PC é anterior ao áudio. Troque pelo executável da mesma versão do app (`audio_ok` no `SCREEN`) |

## Limitações conhecidas

- **Tela de login e de bloqueio (`Win+L`).** O projeto assume o PC ligado e com
  a sessão aberta: a tela de bloqueio e a de login nunca são transmitidas nem
  controladas.
- **Ctrl+Alt+Del** não pode ser enviado por software. Use o teclado físico do PC
  ou o botão de segurança do Windows.
- **Tela toda preta por outros motivos** (proteção de conteúdo/DRM, monitor
  desligado ou driver de vídeo) pode acionar o aviso de tela protegida no app.
  É só um aviso: a sessão continua e o vídeo volta quando a tela volta ao normal.
- Para quem vai ficar fora de casa: deixe o PC ligado, desbloqueado e sem dormir
  (isso reduz a segurança física: quem estiver perto do PC tem acesso à sessão).

### UAC e janelas elevadas (serviço opcional)

O UAC e as janelas elevadas funcionam por um serviço do Windows `SYSTEM`
**opt-in** (`PoltergeistService.exe --install`; veja
[`docs/servico-windows.md`](docs/servico-windows.md) e
[`docs/servico-windows-ameacas.md`](docs/servico-windows-ameacas.md), com a
validação manual em
[`docs/servico-windows-validacao.md`](docs/servico-windows-validacao.md)). A
rede continua sem privilégio: o servidor roda como o usuário e conversa por um
pipe local com um broker mínimo; quem toca no desktop seguro é um agente na
sessão ativa. O serviço fica desligado por padrão, os interruptores (`enabled`,
`elevated`, `uac`) só são habilitáveis no PC e o `uac` avisa que o celular passa
a poder elevar programas.

Com o modo privilegiado ligado, o UAC aparece no app para leitura e `cmd`/janelas
elevadas ficam controláveis com o interruptor de janelas elevadas. O clique no
UAC é **semântico**: o agente lê o `consent.exe` por UI Automation (programa,
editor, caminho e os botões reais) e o app mostra um cartão com **Negar** (um
toque) e **Aprovar** (segurar 1 segundo). A decisão invoca o botão real do
Windows, amarrada ao token do pedido que o app viu — um prompt novo invalida a
decisão anterior. Cada pedido aceita no máximo 3 decisões, com 1 s de intervalo
e validade de 60 s; tudo fica na auditoria. Se a leitura falhar ou os botões não
forem reconhecidos, o app avisa e volta ao espelho atual (toque por coordenada),
sempre com o aviso vibrando e a notificação de alta prioridade. O agente é criado
sob demanda e não fica vivo sem cliente.

Sem o serviço instalado, o UAC mostra o aviso de tela protegida e o vídeo volta
sozinho ao normal quando o prompt fecha; a captura é pausada na tela segura e
janelas elevadas ficam só para visualização (o Windows ignora cliques e teclas
de um processo não elevado, UIPI). O desligamento por ociosidade
(`PoltergeistService.exe --set-idle MIN`) desliga o modo privilegiado depois de
`MIN` minutos sem uso; o celular não consegue religá-lo.

## 9. Roadmap

- [x] Vídeo com H.264/HEVC e MediaCodec (menos banda, mais FPS)
- [x] Tela parada sempre "ao vivo": o GDI confere a tela a cada 180 ms quando o
      DXGI fica calado e, após qualquer toque/tecla, em todo quadro por 0,6 s;
      um heartbeat H.264 mantém o fps real acima de zero. Mudanças feitas no PC
      (menus, botões, texto) aparecem no celular na hora, sem mexer o mouse.
- [x] Zoom/pan do H.264 aplicado no próprio gesto (matriz no `TextureView` com
      `invalidate()`), sem esperar o próximo `onDraw`.
- [x] Pipeline de vídeo em thread própria: a captura roda em uma thread e só
      guarda o quadro mais novo, enquanto o encode (QSV/x264) processa o
      anterior. Captura e encode ficam sobrepostos e, se o encoder atrasar, o
      quadro velho é descartado em vez de enfileirado — o atraso não acumula e
      a taxa passa a ser limitada pelo mais lento dos dois. O caminho JPEG
      continua serial como antes.
- [x] Vigia de captura: a captura nativa pausa na tela segura e volta sozinha;
      se uma chamada nativa travar, o vigia grava as pilhas de todas as threads
      no log e reinicia a captura numa geração nova sem derrubar a sessão.
- [x] Som do PC → celular (WASAPI loopback + Opus, opt-in por sessão)
- [x] Transferência de arquivos (PC ↔ celular, sem nuvem, com retomada e limite
      de banda que não atrapalha o vídeo)
- [x] Sincronização da área de transferência (copiar e colar entre PC e celular)
- [x] Barra de teclas especiais (Esc, Tab, Win, F1–F12)
- [x] Atalhos personalizados e macros (menu **⋯ → Macros**, sequência de
      teclas/texto/pausas executada no PC em uma mensagem)
- [x] Fase 1 — Modo só touchpad (vídeo desligado no PC; toque, rolagem, clique
      direito e arrastar relativos)
- [x] Fase 2 — PiP só para acompanhar (com som do PC) e barra fixa de macros
      favoritas
- [x] Reconexão automática no app quando a rede cai
- [x] Histórico de PCs recentes (até 8, um toque para conectar) e nome
      MagicDNS do Tailscale anunciado no `SCREEN` para um endereço estável
- [x] Fase 6 - Latência e fluidez: perfil de latência mínima, VBV/CBR com
      intra-refresh, HEVC opcional, conversão de cor mais rápida, entrada
      coalescida, cursor a 60 Hz independente do vídeo, HUD de diagnóstico,
      PC acordado + monitor apagado e reconexão instantânea (captura em graça
      + IDR em cache)
- [x] Fase 7 - Controles de confiança: aprovação no PC, confiança temporária,
      bloqueio por aparelho/IP, limites de sessões/duração, biometria no app,
      modo viagem, alerta de nova rede, cliente web no navegador e Wake-on-LAN
- [x] Derrubar a sessão na hora ao revogar um aparelho
- [x] TLS 1.3 com certificado local e pinning da chave pública
- [x] PIN por desafio-resposta + rate limit persistente
- [x] Pareamento por QR Code com token de uso único e credencial por aparelho
- [x] Servidor empacotado como `.exe` (PyInstaller), sem precisar de Python
- [x] Conexão sem digitar IP (último PC em um toque, alternância LAN/USB,
      descoberta UDP e QR)
- [x] Fantasminha personalizável por perfil (**Casa**/**Fora**) e avisos
      temáticos no app
- [x] Serviço do Windows (`SYSTEM`): RFC + modelo de ameaça STRIDE + checklist
      de validação ([`docs/servico-windows.md`](docs/servico-windows.md),
      [`docs/servico-windows-ameacas.md`](docs/servico-windows-ameacas.md),
      [`docs/servico-windows-validacao.md`](docs/servico-windows-validacao.md))
- [x] Serviço do Windows — Fase 1: esqueleto (instalar/desinstalar, pipe com ACL,
      flag off)
- [x] Serviço do Windows — Fase 2: UAC somente leitura e entrada em janelas
      elevadas (validado com admin no PC real)
- [x] Serviço do Windows — Fase 3: clique no UAC opt-in e hardening
- [x] Serviço do Windows — Fase 4: UAC semântico (leitura por UI Automation,
      cartão com Negar/Aprovar no app e decisão pelo botão real do Windows)
- [x] Serviço do Windows — hardening: desligamento automático do modo
      privilegiado por ociosidade (`--set-idle MIN`, desligado por padrão)

### TLS, PIN e pareamento (implementado)

**Servidor (`server/security.py` + `server/server.py` + `server/tray.py`)**

- `pin.txt` guarda `{v, kdf, iterations, salt, key, requires_tls, created}`; a
  chave é PBKDF2-HMAC-SHA256 com 210 mil iterações e salt de 16 bytes. O PIN
  puro nunca é gravado.
- Cada conexão recebe um nonce de 32 bytes (`0x15 CHALLENGE`); o `HELLO` traz
  apenas `mac = HMAC-SHA256(chave, nonce)`, conferido com
  `hmac.compare_digest`.
- `PairingTokens` mantém tokens em memória (32 bytes, TTL padrão 180 s, faixa
  30–600 s, uso único). `verify_and_consume` confere o HMAC e apaga o token na
  mesma operação.
- `DeviceStore` grava `devices.json` com `device_id` (16 hex) e `device_key`
  (32 bytes) por aparelho, em escrita atômica e com ACL restrita.
- `cert.pem`/`key.pem` são gerados na primeira execução (ECDSA P-256, 5 anos) e
  `key.pem` recebe ACL restrita no Windows. A impressão digital exibida é a
  SHA-256 da **SPKI**.
- Os certificados Let's Encrypt (`trusted.pem`/`trusted.key`) são opcionais e
  validados a cada boot (SAN do nome `.ts.net`, chave correspondente e
  validade); só entram no handshake quando o cliente pede aquele nome via SNI
  (`set_servername_callback` troca o `SSLContext`), então o pinning SPKI do app
  e o certificado autoassinado por IP continuam iguais.
- `ssl.SSLContext` com `minimum_version = TLSv1_3`, `ssl=` no
  `asyncio.start_server` e `ssl_handshake_timeout` de 5 s.
- `RateLimiter` persistente: 5 falhas/5 min por IP → 5 min de bloqueio;
  20 falhas/10 min globais → 5 min; atraso `2^(n-1)` limitado a 15 s; toda falha
  vai para o log com data e IP.
- Mensagens do app limitadas a 64 KB **antes** de ler o corpo; o `HELLO` tem
  5 s para chegar.
- QR desenhado no console com `qrcode`, salvo em `pair.png` e também acessível
  pela bandeja (`pystray` + Pillow), que mostra conexão ativa e notifica.

**App (`RemoteClient.kt`, `LocalCrypto.kt`, `PinningTrustManager.kt`, `Pairing.kt`)**

- `SSLSocket` com `TLSv1.3` e um `X509TrustManager` que compara a SPKI com a
  salva em `spki_casa`/`spki_fora`; a verificação de hostname não é desligada
  globalmente.
- `Pairing.kt` lê `poltergeist://host:porta?fp=...&t=...`, valida o token e
  converte a SPKI base64url. A câmera usa ZXing Android Embedded; sem câmera,
  o link pode ser colado.
- `HELLO v3` escolhe o modo: token de pareamento (`pid` + HMAC do token),
  credencial do aparelho (`device` + HMAC da device key) ou PIN.
- `PAIR_OK` só é gravado depois que o TLS já provou a chave do QR; o app salva
  SPKI + credencial juntos. Digital diferente → `PinningException` → diálogo de
  **possível interceptação**, conexão bloqueada e re-pareamento só por ação
  explícita.
- PBKDF2-HMAC-SHA256 implementado à mão (funciona na API 24) e conferido contra
  vetores públicos (`password`/`salt`, 1 e 4096 iterações) e contra o
  `hashlib` do Python.

Critérios de aceite verificados com `server/test_pair.py`,
`server/test_client.py` e testes de integração: PIN correto conecta; PIN errado,
replay de MAC e cabeçalho de 4 GB são recusados; `HELLO` pendurado cai em 5 s;
bloqueio por IP persiste após reiniciar; `--no-tls` recusa PIN curto e aceita PIN
de 8+; QR pareia uma vez, token expirado/reutilizado é recusado, MAC errado não
consome o token e a credencial do aparelho reconecta sem PIN.

## 10. Contribuindo

Contribuições são bem-vindas! Leia o [CONTRIBUTING.md](CONTRIBUTING.md) para
saber como abrir issues, propor mudanças e enviar pull requests.

## Licença

Distribuído sob a **GNU Affero General Public License v3.0 ou posterior**
(`AGPL-3.0-or-later`) — veja [LICENSE](LICENSE).

A AGPL exige que quem oferece o Poltergeist como serviço pela rede também
disponibilize o código-fonte correspondente. Os arquivos `.py` e `.kt` trazem o
cabeçalho `SPDX-License-Identifier: AGPL-3.0-or-later`.

O ícone do app é gerado a partir de `icon.jpg`; se você redistribuir o projeto
com outra identidade visual, troque essa imagem pelos seus próprios assets.

