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
