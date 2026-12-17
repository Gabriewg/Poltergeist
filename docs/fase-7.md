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
- **Pendências / próximos itens**
  - App Android: mostrar estado "aguardando aprovação no PC" e biometria para
    conectar; modo viagem; alertas de nova rede + documentação Tailscale;
    cliente web; Wake-on-LAN.
