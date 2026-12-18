# Fase 7 — Controles de confiança

Branch: `fase-7-confianca`  
Base: `2.6.0`  
Lançamento previsto: `2.7.0`  
Objetivo: dar ao dono do PC controle sobre quem conecta, de onde e por quanto
tempo, sem atrapalhar o uso normal de casa e mantendo compatibilidade com apps
e servidores antigos.

Cada item concluído é registrado aqui com o que mudou, como foi testado e o que
ficou pendente. O roadmap oficial só é atualizado no `README.md` ao final da
fase.

## Em linguagem simples

- **Quem pode entrar**: o PC agora pode pedir sua autorização quando um
  aparelho novo tenta conectar. Você escolhe liberar só desta vez, liberar por
  um tempo, bloquear o aparelho ou o endereço dele e definir quantas sessões
  podem ficar abertas ao mesmo tempo e por quanto tempo.
- **Mais segurança no celular**: o app pode pedir sua digital ou rosto antes de
  conectar e mostra uma contagem regressiva enquanto o PC espera você aprovar.
- **Modo viagem**: quando você está fora de casa, o PC pode aceitar somente
  conexões pelo Tailscale ou pelo cabo USB, e a busca automática na rede local
  fica desligada.
- **Aviso de rede nova**: se um aparelho conhecido aparecer conectando de uma
  rede diferente, o PC avisa na janela e na bandeja; o celular também avisa
  quando você troca de Wi-Fi, dados móveis ou liga/desliga o Tailscale.
- **Pelo navegador**: dá para controlar o PC sem instalar o app. Você abre o
  endereço que o servidor mostra, aceita o aviso de certificado local, digita o
  PIN e usa mouse, teclado, rolagem e monitores. As regras de segurança são as
  mesmas do app.
- **Ligar o PC desligado**: o app guarda os dados da placa de rede e oferece o
  botão **Ligar PC (Wake-on-LAN)**. Funciona na mesma rede local e depende de a
  BIOS e o driver da placa estarem configurados para acordar o computador.
- **Compatibilidade**: tudo foi feito com cuidados para que app e servidor
  antigos continuem funcionando; quem não tem os recursos novos simplesmente
  não os vê.

## Andamento

### 7.1 Controles de confiança no PC — concluído

- **Servidor**
  - Novo módulo `server/trust.py` (`TrustStore`, persistido em `trust.json` com
    permissão restrita ao usuário):
    - `require_approval` (padrão **desligado**): quando ligado, uma conexão de
      aparelho/IP sem confiança temporária espera o usuário do PC clicar
      **Aprovar** ou **Negar**.
    - `trust_minutes` (padrão 60): duração da confiança temporária concedida ao
      aprovar; também pode ser concedida só para a conexão atual ("Só desta
      vez").
    - `block_minutes` (padrão 15): duração do botão **Bloquear**, que vale para
      o aparelho pareado e para o IP de origem (conexões por PIN não têm id de
      aparelho).
    - `max_sessions` (padrão 0 = sem limite) e `session_minutes` (padrão 0 =
      sem limite): limites opcionais de sessões simultâneas e de duração.
    - Chaves `device:<id>` para aparelhos pareados e `ip:<ip>` para o restante;
      entradas expiradas são limpas na leitura e no snapshot.
  - `server.py`:
    - `Server` aceita `trust_store` e `approval_cb` opcionais (modo console sem
      callback continua funcionando).
    - Bloqueio pelo PC é checado antes do desafio (IP) e depois da
      autenticação (aparelho), recusando com `MSG_INFO {"error": ...}`; o app
      antigo já mostra esse erro.
    - Fluxo de aprovação (`_ask_approval`): envia `MSG_INFO
      {"t":"approval","state":"pending","timeout":30}`, aguarda
      `answer_approval` (aprovar com confiança, aprovar só desta vez, negar ou
      negar e bloquear) e responde `{"t":"approval","state":"approved"}` ou um
      erro fatal (`conexao negada no PC`, `aprovacao no PC expirou`, `acesso
      bloqueado no PC`). Apps antigos ignoram os `INFO` sem `warn`/`error` e
      recebem o erro normalmente quando a conexão é recusada.
    - **Fail-open**: sem callback de interface (console/servidor sem janela) ou
      se o callback falhar, a conexão é liberada e registrada no log; um
      problema na notificação nunca vira bloqueio silencioso.
    - `block_connection` grava o bloqueio, revoga confiança, nega aprovações
      pendentes e derruba conexões ativas (controle e arquivos) do aparelho/IP,
      avisando o app com `{"error":"acesso bloqueado no PC"}`.
    - Limite de sessões conta também conexões aguardando aprovação
      (`_pending_sessions`) para não estourar o limite em corrida; o canal de
      arquivos não entra na conta.
    - Limite de duração usa a task `_session_limit_watch`, que avisa o app
      (`limite de duracao da sessao atingido no PC`) e fecha a conexão; é
      cancelada no `finally` da sessão.
    - `session_list` agora inclui `device_id` para a janela bloquear o aparelho
      certo.
  - **Janela desktop** (`server/desktop/`):
    - `host.py` cria o `TrustStore` compartilhado em `trust.json`, repassa
      `approval_cb`/`trust_store` ao servidor e expõe `answer_approval` e
      `block_session`.
    - Novo cartão **CONFIANÇA** na coluna esquerda: chave "Exigir aprovação no
      PC" (padrão desligada), ciclos para confiança temporária, tempo de
      bloqueio, limite de sessões e duração máxima, resumo de confiados e
      bloqueados e link **Limpar**.
    - Novo `ApprovalModal` (topmost): mostrar/aprovar por N min, só desta vez,
      negar, negar e bloquear; sem resposta em 30 s a janela expira e a conexão
      é negada pelo servidor (fail-open só quando não há interface). Pedidos
      simultâneos ficam em fila.
    - Linha de cada sessão ativa ganhou o link **Bloquear** (encerra a conexão
      na hora e bloqueia aparelho + IP pelo tempo configurado).
    - A notificação da bandeja de conexão aguardando aprovação é apenas aviso
      (fail-open): se a bandeja não existir ou falhar, o modal e o botão
      **Bloquear** na janela continuam valendo.
- **Testes (`server/test_trust.py`, 78 verificações)**
  - Unitário com relógio falso: padrões, limites/clamps, persistência,
    confiança temporária e expiração, bloqueio por aparelho e por IP, snapshot
    sem entradas expiradas, `revoke`/`clear`/`unblock` e arquivo corrompido.
  - Integração com servidor TLS real: aprovação pendente → aprovada com
    confiança temporária → reconexão sem perguntar; negar sem ganhar
    confiança; timeout de aprovação; bloqueio antes do `CHALLENGE` e derrubada
    de sessão ativa com aviso; negar e bloquear; fail-open sem interface e com
    callback quebrado; limite de sessões simultâneas (recusa e reabertura);
    duração máxima encerra a sessão com aviso.
  - `test_pair.py` (28), `test_power.py` (12) e `test_stats.py` (22)
    continuam passando; `ruff check .` limpo.
- **Próximos itens**: app Android (biometria e estado de aprovação), modo
  viagem, alertas de nova rede + Tailscale, cliente web e Wake-on-LAN.

### 7.2 App Android: aguardando aprovação no PC e biometria — concluído

- **Aprovação no PC** (`RemoteClient.kt`, `MainActivity.kt`):
  - `RemoteClient.Listener.onApproval(state, timeoutSec)` (com implementação
    padrão vazia) e leitura de `INFO {"t":"approval", ...}` sem quebrar o app
    antigo (que ignora `INFO` sem `warn`/`error`).
  - Tela de conexão mostra `Aguardando aprovação no PC… (Ns)` com contagem
    regressiva enquanto o PC espera o clique; ao aprovar mostra
    `Aprovado no PC. Conectando…`.
  - Em reconexão automática (sessão remota ainda aberta) o aviso aparece no
    banner sobre o vídeo (`Aguardando aprovação no PC…` / `Aprovado no PC.
    Reconectando…`).
  - Erros novos do servidor ganharam dicas em `hintForFailure`: conexão
    negada, aprovação expirada, acesso bloqueado no PC, limite de sessões e
    limite de duração da sessão. Continuam sendo erros fatais (sem retry).
- **Biometria ao conectar** (`MainActivity.kt`, `activity_main.xml`,
  `strings.xml`, `build.gradle.kts`):
  - Nova dependência oficial `androidx.biometric:biometric:1.1.0`;
    `MainActivity` passou a estender `FragmentActivity` (exigido pelo
    `BiometricPrompt` da AndroidX).
  - Novo botão discreto **Biometria ao conectar: ligada/desligada** na tela de
    conexão, guardado em `prefs` (`bio_lock`, padrão **desligado**). Só aparece
    quando o aparelho tem biometria cadastrada (ou quando está ligado e o
    aparelho perdeu a biometria, para permitir desligar); com hardware mas sem
    cadastro mostra "cadastre uma biometria no Android".
  - Com a trava ligada, `doConnect` (botão Conectar, último PC, recentes,
    re-parear) e `doPairing` (QR/link) pedem `BiometricPrompt` (biometria
    fraca ou forte, incluindo rosto) antes de continuar. Cancelar ou falhar
    **não** conecta sem biometria; se a biometria sumir do aparelho, avisa e
    pede para desligar a trava em vez de liberar em silêncio.
  - Reconexão automática após queda de rede não pede biometria de novo (a
    sessão já foi autenticada pelo usuário no início).
- **Testes**
  - `:app:compileDebugKotlin` e `:app:assembleDebug` passam.
  - APK debug gerado; instalação no aparelho de teste não foi feita porque o
    app instalado está assinado com a chave de release (assinatura diferente),
    evitando desinstalar e perder os dados/pareamento do aparelho.
- **Próximos itens**: alertas de nova rede + Tailscale, cliente web e
  Wake-on-LAN.

### 7.3 Modo viagem no PC — concluído

- **Política (`server/trust.py`)**:
  - Chave `travel_mode` em `trust.json` (padrão **desligado**), com
    `set_travel_mode` e exposição no `snapshot`.
  - Auxiliares `is_tailscale_ip` (`100.64.0.0/10` e
    `fd7a:115c:a1e0::/48`, inclusive IPv6 mapeado) e `is_local_or_tailscale`
    (Tailscale ou loopback/USB `127.0.0.1`/`::1`).
- **Servidor (`server/server.py`)**:
  - Com o modo viagem ligado, qualquer conexão fora do Tailscale/USB é
    recusada logo na entrada, antes do desafio, com
    `MSG_INFO {"error": "modo viagem ativo no PC; conecte pelo Tailscale ou USB"}`.
  - A descoberta UDP fica muda (o app conecta pelo IP do Tailscale/perfil
    Fora), sem precisar reiniciar o servidor ao alternar a chave.
  - O QR de pareamento passa a preferir um IP do Tailscale quando o modo
    viagem está ligado; fora dele continua preferindo a LAN privada.
  - Loga o modo ativo ao iniciar e corrige um bug latente do handler UDP de
    descoberta (usava `self` da classe `Protocol` em vez do `Server`).
- **Janela do PC (`server/desktop/window.py`)**:
  - Nova chave **Modo viagem (só Tailscale/USB)** no cartão CONFIANÇA, com
    aviso ao ligar/desligar.
- **App Android (`MainActivity.kt`)**: dica em `hintForFailure` para o erro
  de modo viagem (use o perfil Fora com Tailscale ou o cabo USB).
- **Testes (`server/test_trust.py`, 96 verificações)**:
  - Unitário: padrão, persistência e leitura de `travel_mode`, faixas IPv4 e
    IPv6 do Tailscale, IPv6 mapeado, loopback permitido e LAN/endereço
    inválido barrados.
  - Integração: loopback aceito com modo viagem; QR prefere IP do Tailscale
    e volta para a LAN fora do modo; conexão de um IP local fora do Tailscale
    recusada com erro de modo viagem e fechada; descoberta UDP responde
    normalmente fora do modo e fica silenciosa com ele ligado.
  - `test_trust.py` (96), `test_pair.py`, `test_power.py` (12) e
    `test_stats.py` (22) passam; `ruff check .` limpo e
    `:app:compileDebugKotlin` passa.
- **Próximos itens**: alertas de nova rede + Tailscale, cliente web e
  Wake-on-LAN.

### 7.4 Alertas de nova rede no PC e no app + documentação Tailscale — concluído

- **PC: aparelho pareado em rede nova** (`server/trust.py`, `server/server.py`,
  `server/tray.py`, `server/desktop/`):
  - `TrustStore` guarda em `trust.json` (`networks`) até 20 IPs já vistos por
    aparelho pareado. `note_network` grava o primeiro IP em silêncio e devolve
    `True` quando o aparelho já tinha rede registrada e aparece de outro IP;
    `known_networks`, `forget_network` e `clear_networks` completam a API.
  - Depois da autenticação e do bloqueio (controle e canal de arquivos), o
    servidor registra o IP e, se for rede nova, escreve no log
    (`alerta: <aparelho> conectou de uma rede nova: <ip>`) e avisa sem
    bloquear: callback opcional `network_cb` (janela desktop mostra toast +
    notificação da bandeja) ou `tray.notify` no modo console. Callback que
    falha não derruba a sessão.
  - Revogar/esquecer aparelhos (`--forget-devices`, janela e bandeja) limpa o
    histórico de redes do aparelho/todos.
- **App: troca de rede e busca local** (`MainActivity.kt`):
  - `ConnectivityManager.registerDefaultNetworkCallback` observa a rede
    padrão e mudanças de capacidade/VPN; a primeira leitura só guarda a
    referência.
  - Ao trocar (Wi-Fi ↔ dados móveis ↔ cabo ↔ VPN/Tailscale), mostra
    **“Nova rede: … (antes: …)”** com dica: USB não depende da rede, conexão
    pelo Tailscale/MagicDNS reconecta sozinha e, fora do Wi-Fi, sugere o perfil
    **Fora** com Tailscale.
  - A busca por PCs na rede local avisa quando não há Wi-Fi/cabo em vez de
    procurar em vão (“Use o perfil Fora com Tailscale ou o cabo USB”).
  - Nenhuma permissão nova no Android.
- **Documentação Tailscale** (`README.md`, `README.en.md`):
  - Nova seção **Modo viagem e alertas de nova rede** explicando a chave
    **Modo viagem (só Tailscale/USB)**, o QR pelo IP do Tailscale, a descoberta
    silenciosa, os avisos de nova rede no celular e no PC e o diagnóstico
    quando `100.x.y.z` não responde (Tailscale online nos dois lados, economia
    de bateria e firewall do Windows na rede do Tailscale, nome MagicDNS como
    alternativa).
- **Testes**:
  - `test_trust.py` agora com **114 verificações**: unitários de
    `note_network` (primeiro IP silencioso, repetição sem alerta, IP novo com
    alerta, limite de 20, persistência, snapshot, `forget_network` e
    `clear_networks`) e integração real: primeiro IP não alerta, conexão de
    outro IP (`::1` em listener próprio) chama `network_cb` com nome/IP/aparelho
    e registra a rede, repetição no mesmo IP não alerta.
  - `test_trust.py` (114), `test_pair.py`, `test_magicdns.py` (38),
    `test_version.py` (10), `test_power.py` (12) e `test_stats.py` (22)
    passam; `ruff check .` limpo e `:app:compileDebugKotlin` passa.
- **Próximos itens**: cliente web e Wake-on-LAN.

---

### 7.5 Cliente web no navegador (mesma porta TLS) — concluído

- **Mesma porta, dois protocolos** (`server/security.py`, `server/server.py`):
  - `build_ssl_context` passa a anunciar ALPN `http/1.1`.
  - Em `Server.handle_client`, se o TLS negociou `http/1.1` (navegador), a
    conexão vai para `webclient.handle_http`; o app Android e clientes antigos
    não anunciam ALPN e continuam exatamente no protocolo binário de sempre.
  - `--no-tls` continua só binário (WebCrypto do navegador exige contexto
    seguro HTTPS).
- **HTTP + WebSocket sem dependências novas** (`server/webclient.py`):
  - HTTP/1.1 mínimo com GET/HEAD, `/health`, páginas estáticas de
    `server/web/` (`index.html`, `app.js`, `style.css`, `favicon.svg`,
    `fantasma.png`, `icone.png`, `pixelify-sans.ttf`),
    `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`,
    `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` e CSP restritiva;
    POST → 405 e rota fora da pasta → 404.
  - Upgrade WebSocket RFC 6455 em `/ws`: valida `Upgrade`, `Connection`,
    versão 13, chave e `Origin` (bloqueia página de outro site → 403);
    aceita frames binários mascarados, fragmentação, ping/pong e close;
    recusa frames de texto (1003) e mensagens acima de 2 MiB.
  - Depois do upgrade, `_VirtualReader`/`_VirtualWriter` ligam o WebSocket ao
    **`Server.handle_client`**, então PIN, bloqueio, aprovação no PC, modo
    viagem, limites de sessão e alerta de rede nova valem sem duplicar lógica.
    O IP real do cliente chega em `_sessions`/`device_id` e o fluxo de vídeo
    continua com `drain`/backlog (contrapressão).
- **Página do cliente** (`server/web/`):
  - Página com a **mesma identidade visual do site e do app** (paleta azul-noite
    de `docs/assets/css/estilo.css`, fantasma em pixel art, ícone oficial,
    estrelas no fundo e fonte **Pixelify Sans** local em
    `server/web/pixelify-sans.ttf`, sem depender de internet): arte em
    `fantasma.png`/`icone.png`, cartão de conexão com o fantasminha flutuando,
    título e assinatura **Assombre seu PC**, campos escuros e botão azul-claro.
    O vermelho ficou só para erros e para **Sair**.
  - Formulário de PIN, nome do dispositivo, qualidade e FPS; aceita o
    certificado local no aviso do navegador e conecta em `wss://<host>/ws`.
  - Deriva a chave do PIN no navegador com **WebCrypto PBKDF2-SHA256 +
    HMAC-SHA256** sobre o desafio do servidor (mesmo esquema do app, o PIN
    nunca sai em claro).
  - Vídeo JPEG (`0x01`) em `<canvas>` com cursor desenhado por cima, mouse por
    toque/clique, roda de rolagem, botão direito, teclado físico e teclado
    escondido para digitação no celular, troca de monitor, tela cheia, ping/RTT
    e avisos (aprovação pendente com contagem, tela protegida, display).
  - **Paridade ampliada com o app** (sem mudar o protocolo; só campos opcionais
    já aceitos pelo servidor): barra inferior com modo **Toque/Touchpad**
    (gestos: toque clique, segurar arrasta, dois dedos rolam, toque duplo e dois
    dedos = direito; sensibilidade 0,5–3,0× em `localStorage`), painel de
    **Teclas** (modificadores Ctrl/Alt/Shift/Win e 24 teclas especiais),
    **Macros** no formato do app (até 24 passos, `wait:`/`texto:`, comentários
    `#`, salvas no navegador), **Ajustes** (7 presets, latência mínima,
    apagar/acender monitor, clipboard manual e automático) e **Som** do PC
    (Opus/`MSG_AUDIO` decodificado com WebCodecs `AudioDecoder` + `AudioContext`;
    botão desabilitado com aviso se o navegador ou servidor não suportarem).
    WOL, envio de arquivos e UAC continuam fora do cliente web.
  - Só anuncia `video: ["jpeg"]`, então o servidor usa JPEG mesmo quando há
    H.264/HEVC no PC.
- **Desktop e empacotamento**:
  - Servidor mostra no boot o endereço `https://<host>:<porta>/` do cliente web.
  - Janela desktop ganhou a linha **NO NAVEGADOR** (copiar) e o link **Abrir no
    navegador**; `Poltergeist.spec` inclui a pasta `web` nos dados.
- **Testes** (`server/test_web.py`, novo):
  - HTTP real sobre TLS com ALPN: página, JS, CSS, HEAD, 404, path traversal,
    POST 405, `/ws` sem upgrade 400, origem externa 403; cliente sem ALPN
    continua recebendo `CHALLENGE` binário.
  - Sessão completa por WebSocket: `CHALLENGE` → `HELLO` (PBKDF2/HMAC) →
    `SCREEN`, sessão com IP real/nome, `PING`/`PONG`, ping de controle do
    WebSocket, fechar o WebSocket encerra a sessão, PIN errado devolve erro e
    não deixa sessão ativa.
  - Controles de confiança no cliente web: com aprovação obrigatória o
    navegador recebe `approval/pending`, o pedido chega ao PC e aprovar libera
    o `SCREEN`.
  - Comandos do cliente web pelo WebSocket com fakes de mouse/teclado/áudio:
    mouse absoluto/relativo/botões/clique duplo/rolagem, tecla com modificador,
    texto, macro, mudança de qualidade/latência, clipboard, `AUDIO_CFG` +
    pacote Opus + ligar/desligar som, e fechar o WebSocket encerra a sessão.
- **Validação**: `test_web.py` (38 verificações) passa; `ruff check .` limpo;
  `node --check server/web/app.js` ok; página e assets testados com o IP real
  da rede local (e pelo Tailscale) no Edge headless, em desktop e celular,
  incluindo o fluxo E2E de toque/touchpad, teclas, macros, ajustes, clipboard
  e decodificação Opus/WebCodecs (sem exceções nem erros de console).
- **Próximo item**: Wake-on-LAN.

---

### 7.6 Wake-on-LAN no servidor e no app — concluído

- **Servidor** (`server/wol.py`, `server/server.py`):
  - `normalize_mac` valida o formato `aa:bb:cc:dd:ee:ff`, aceita `-`/maiúsculas
    e recusa broadcast, tudo zero e multicast; `build_magic_packet` monta os
    102 bytes (`6×FF` + 16 repetições do MAC); `adapter_usable` só aceita
    Ethernet (tipo 6) e Wi-Fi (tipo 71) e descarta descrições de placas
    virtuais, VPN/Tailscale/WireGuard, TAP, loopback, Bluetooth e túneis.
  - `local_macs()` lê os adaptadores no Windows por `GetAdaptersInfo`
    (`iphlpapi` via `ctypes`), sem dependência nova e sem falhar o boot se o
    Windows negar a leitura.
  - `SCREEN` ganha a chave opcional `wol_macs` (só quando há MACs) e a resposta
    da descoberta UDP também leva `wol_macs`; app/servidor antigo ignora a
    chave, então a compatibilidade continua.
- **App Android** (`WakeOnLan.kt`, `Discovery.kt`, `MainActivity.kt`, layout e
  strings):
  - `WakeOnLan.kt` normaliza, monta o pacote mágico e envia em broadcast UDP
    (portas 9 e 7, `255.255.255.255` + broadcast de cada interface) reutilizando
    `Discovery.broadcastAddresses()`.
  - `Discovery.Device` passa a carregar `macs`; `MainActivity` guarda por perfil
    (`wol_macs_<perfil>`) os MACs recebidos no `SCREEN` e na descoberta UDP.
  - Novo botão **Ligar PC (Wake-on-LAN)** na tela inicial, visível quando há MAC
    salvo no perfil; avisa se não houver Wi-Fi/cabo na mesma rede e roda o envio
    em thread própria, sem travar a UI. Nenhuma permissão nova no Android.
- **Documentação**: README/README.en explicam o botão, os requisitos de
  BIOS/UEFI e driver (Wake on Magic Packet/PME), a necessidade de a mesma rede
  local e o fato de apenas MACs de placas físicas serem anunciados; protocolo
  atualizado com `wol_macs?`.
- **Testes** (`server/test_wol.py`, novo, 27 verificações):
  - normalização/recusa de MACs, pacote mágico (102 bytes, prefixo e 16
    repetições), filtro de adaptadores físicos/virtuais e `local_macs()` real;
  - integração TLS: `SCREEN` anuncia `wol_macs`, descoberta UDP anuncia
    `wol_macs` e, com a lista vazia, a chave fica ausente.
- **Validação**: `test_wol.py` (27) passa; `ruff check .` limpo;
  `:app:compileDebugKotlin` passa.
### 7.7 HTTPS confiável no navegador (Tailscale/Let's Encrypt) — concluído

- **Certificado confiável opcional** (`server/tailscale_cert.py`, novo):
  - `fetch` chama `tailscale cert --cert-file ... --key-file ... <nome>.ts.net`
    (o CLI é localizado pelos mesmos caminhos do `magicdns`), grava em
    temporários, confere SAN do nome, correspondência da chave e validade com
    `cryptography` e só então substitui `trusted.pem`/`trusted.key` na pasta de
    dados (chave com permissão restrita; arquivos ignorados pelo Git).
  - Confere a cada boot: renova sozinho quando faltam menos de 14 dias (ou
    venceu), mas só se o par já existe (quem nunca ativou não chama o CLI);
    falha de renovação mantém um certificado ainda válido e arquivo
    corrompido/vencido cai no autoassinado sem derrubar o servidor.
  - Traduz os erros do Tailscale: conta sem **HTTPS Certificates** aponta
    `https://login.tailscale.com/admin/dns`; timeout e CLI ausente viram
    mensagens claras. Nenhuma chave ou senha vai para o repositório.
- **Troca de certificado por SNI** (`server/security.py`):
  - `build_ssl_context` aceita um segundo contexto TLS 1.3 + ALPN
    `http/1.1` com o par confiável e um callback de SNI: somente quando o
    navegador abre o nome `.ts.net` ele passa a receber o certificado Let's
    Encrypt; conexões sem SNI ou por IP (app Android e clientes antigos)
    continuam recebendo o certificado autoassinado e o pinning SPKI.
- **Servidor e janela desktop** (`server/server.py`, `desktop/host.py`,
  `desktop/window.py`, `desktop/dialogs.py`):
  - Boot e `server.py` preparam o par confiável de forma best-effort e passam
    `trusted_https` ao `Server`; o log mostra a URL `.ts.net` sem aviso e a URL
    LAN como alternativa.
  - Cartão SERVIDOR ganhou a linha de status **HTTPS confiável** e o link
    **Ativar HTTPS confiável**/**Gerenciar**, que abre o `HttpsModal` (status,
    dias restantes, botão ativar/renovar/remover, aviso para habilitar HTTPS
    Certificates no painel Tailscale e saída de erro). O servidor é reiniciado
    ao ativar/remover para o novo contexto valer na hora; a linha **NO
    NAVEGADOR** passa a mostrar o endereço `.ts.net` quando ativo.
  - Página do cliente web atualizada para explicar que o aviso local some com
    o HTTPS confiável/Tailscale.
- **App Android** (`PinningTrustManager.kt`, `RemoteClient.kt`, `FileClient.kt`):
  - O pin SPKI continua obrigatório para IP e para o autoassinado; quando o
    host conectado é um nome DNS e o servidor apresenta um certificado de CA
    pública válido para aquele nome (cadeia do sistema + SAN), a conexão é
    aceita — é o mesmo caminho do navegador, sem afrouxar o pin para IPs nem
    remover o aviso de MITM quando a chave muda.
- **Testes** (`server/test_tls_cert.py`, novo, 72 verificações):
  - nome MagicDNS válido/normalizado, tradução de erros do Tailscale,
    validação do par (SAN, chave trocada, vencido, corrompido, dias restantes,
    remoção), `fetch` com runner falso (sucesso, renovação, timeout, erro da
    conta, outro nome, par inconsistente, temporários limpos), renovação no
    boot (`prepare`), estado/ações do host sem servidor ligado e handshake TLS
    real provando a troca por SNI: nome `.ts.net` → certificado confiável (TLS
    1.3 + ALPN `http/1.1`), outro SNI e conexão sem SNI/IP → autoassinado.
  - Validação: `test_tls_cert.py` passa (72), `ruff check .` limpo,
    `test_web.py` e `test_magicdns.py` continuam passando e
    `:app:compileDebugKotlin` passa.
- **Validação real (conta Tailscale com HTTPS Certificates habilitado)**:
  - `tailscale status --json` passou a listar o nome `.ts.net` em
    `CertDomains` e o `tailscale cert` emitiu um certificado real da cadeia
    Let's Encrypt (`YE2`, SAN do nome MagicDNS, validade de ~90 dias).
  - Na janela do PC, **Ativar HTTPS confiável** gravou `trusted.pem`/
    `trusted.key` em `%LOCALAPPDATA%\Poltergeist`, reiniciou o servidor e o log
    passou a mostrar `cliente web: https://<nome>.ts.net:8765/ (HTTPS confiável
    via Tailscale, sem aviso no navegador)` e a URL LAN como alternativa.
  - Validado com o Edge headless (página do cliente web carregada com o
    certificado verificado, sem aviso), com `fetch` do Node em `/health`
    (200 `ok`) e no uso real pelo iPhone/Tailscale do usuário; conexões por IP
    continuam recebendo o certificado autoassinado. O executável novo
    (incluindo `tailscale_cert.py`) foi gerado, instalado em
    `C:\Program Files\Poltergeist` com `Poltergeist.exe.sha256` e
    `manifest.json` atualizados, e o serviço `Poltergeist` segue ativo.
- **Fechamento**: PR #64 mesclado em `main` sem criar tag nem release; o passo
  de publicação fica para quando o usuário decidir (seguir `RELEASING.md`).

---

### Fase 7 concluída

Itens 7.1 a 7.7 implementados, testados e documentados; versão `2.7.0`,
README/README.en, CHANGELOG e roadmap atualizados.
