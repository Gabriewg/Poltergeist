# Serviço do Windows (`SYSTEM`): projeto e decisões

**Status:** Fases 1, 2 e 3 implementadas e validadas manualmente no PC real
(captura do UAC, entrada em janelas elevadas e **aprovação remota de UAC**),
atrás de interruptores separados; os registros estão em
[`servico-windows-validacao.md`](servico-windows-validacao.md).

**Decisões já tomadas pelo mantenedor:**

- **D1 — escopo:** controlar o **UAC** (visualizar e **clicar em Sim**) e
  **janelas elevadas**. **Tela de login e de bloqueio ficam de fora.**
- **D2 — arquitetura:** serviço `SYSTEM` mínimo (broker) + agente na sessão +
  servidor de rede **sem privilégio**.
- **D3 — ordem:** projeto e modelo de ameaça primeiro; código depois, atrás de
  feature flag e com revisão de segurança antes de qualquer release.
- **D4 — sem pré-login:** não haverá servidor de rede antes do logon nem
  controle da tela de login. O PC é assumido ligado e com sessão aberta.
- **D5 — host do serviço:** Python 3.12 + `ctypes`, sem `pywin32` e sem .NET.
  Mantém uma única linguagem, reutiliza `wininput.py` nas fases seguintes e não
  adiciona dependência ao processo `SYSTEM`. O preço é mais código de API
  nativa, isolado em `server/service/`.

> **Aviso.** Quando ativo, este recurso permite que o aparelho pareado **aprove
> UAC** e digite em janelas elevadas. Isso é equivalente a dar ao celular o
> poder de elevar programas no PC. Leia a
> [matriz de ameaças](servico-windows-ameacas.md) antes de habilitar.

## 1. Contexto

Hoje o `Poltergeist.exe` roda como um programa comum na sessão do usuário, sem
elevação. Por isso o Windows bloqueia:

- a captura do **UAC** (ele roda na tela segura `Winlogon`);
- a injeção de entrada em **janelas elevadas** (UIPI).

Não há caso de uso para controlar a tela de login: o PC fica ligado e a sessão
já está aberta. O projeto, portanto, **não** cobre login nem bloqueio.

## 2. Objetivos

1. **Ver e clicar no UAC** (consentimento de administrador).
2. **Digitar e clicar em janelas elevadas** (executadas como administrador).
3. **Opt-in:** nada é instalado nem ligado sem ação explícita no PC; padrão
   desligado.
4. **Compatibilidade:** app e servidor antigos continuam funcionando; o recurso
   é anunciado por capacidade.
5. **Menor privilégio:** a rede nunca roda em processo privilegiado e o
   processo privilegiado nunca abre porta de rede.
6. **Nunca mostrar a tela de bloqueio/login:** o agente só se conecta ao
   desktop seguro quando o primeiro plano é o **UAC** (`consent.exe`).

## 3. Não-objetivos (v1)

- **Tela de login, tela de bloqueio e pré-login** (decisão D4).
- Enviar **Ctrl+Alt+Del** (SAS). Exige `SendSAS` e política
  (`SoftwareSASGeneration`), fica para o futuro.
- **RDP simultâneo** e vários usuários interativos ao mesmo tempo.
- Áudio, arquivos, clipboard e pareamento **dentro** do processo privilegiado.
- Burlar DRM/proteção de conteúdo.
- Telemetria ou nuvem.

## 4. Modelo de confiança em uma frase

> A rede e o aparelho Android continuam tratados como **não confiáveis**; o
> serviço só aceita comandos de um cliente local autenticado pelo SID
> interativo e pela imagem do executável. O que muda é o **impacto** de um
> aparelho comprometido: ele passa a poder aprovar UAC e elevar programas.

## 5. Arquitetura

### 5.1 Componentes

| Componente | Sessão / token | Responsabilidade |
|---|---|---|
| `Poltergeist.exe` (atual) | sessão do usuário, token do usuário | TLS, vídeo, arquivos, clipboard, pareamento, UI. **Sem privilégio.** |
| `PoltergeistService.exe` | sessão 0, `LocalSystem` | SCM, ciclo de vida, servidor do named pipe, watchdog e auditoria. **Sem rede.** |
| `PoltergeistAgent.exe` | sessão ativa do console, token `SYSTEM` | `OpenInputDesktop`, `SetThreadDesktop`, captura GDI e `SendInput` no UAC e em janelas elevadas. **Sem rede.** |
| `PoltergeistSvcCtl.exe` | elevação sob demanda | Instalar/remover/iniciar/parar o serviço (chamado pela UI com UAC). |

O agente é criado pelo serviço com `CreateProcessAsUser` a partir de uma cópia
do token `SYSTEM`, com `TokenSessionId = WTSGetActiveConsoleSessionId()` e
`lpDesktop = "winsta0\\default"`. Um processo da sessão 0 **não** enxerga os
desktops da sessão 1; por isso o trabalho privilegiado acontece no agente.

```
                    rede (LAN/Tailscale, não confiável)
                              │ TLS 1.3 + PIN/aparelho
                              ▼
                   ┌─────────────────────┐
                   │  Poltergeist.exe    │  sessão do usuário, sem privilégio
                   │  vídeo/arquivos/... │
                   └──────────┬──────────┘
                              │ named pipe local (ACL por SID)
                              ▼
                   ┌─────────────────────┐
                   │ PoltergeistService  │  sessão 0, SYSTEM, sem rede
                   │  broker + watchdog  │
                   └──────────┬──────────┘
                              │ CreateProcessAsUser (token SYSTEM, sessão ativa)
                              ▼
                   ┌─────────────────────┐
                   │ PoltergeistAgent    │  sessão ativa, SYSTEM, sem rede
                   │ OpenInputDesktop /  │
                   │ SendInput / GDI     │
                   └─────────────────────┘
```

**Invariantes de segurança:**

- **I1.** Nenhum processo com privilégio abre soquete TCP/UDP.
- **I2.** Nenhum processo que aceita conexão de rede executa código
  privilegiado.
- **I3.** O pipe só aceita clientes da sessão interativa e da imagem esperada.
- **I4.** O agente só existe enquanto o recurso está ligado e há um cliente
  autenticado; parar o serviço derruba o caminho privilegiado na hora.
- **I5.** O serviço não lê `pin.txt`, `key.pem` nem `devices.json`.
- **I6.** O agente **nunca** transmite a tela de bloqueio/login: só se conecta
  ao desktop seguro quando o primeiro plano é o UAC.

### 5.2 Sessões e ciclo de vida

- O serviço inicia no boot (`auto`, atrasado) quando instalado, mas **não**
  cria o agente até o modo privilegiado ser habilitado no PC.
- O agente é (re)criado na sessão ativa do console. Em troca de usuário ou
  logoff, o serviço recebe `WM_WTSSESSION_CHANGE`
  (`WTSRegisterSessionNotification`) e:
  1. fecha os handles de desktop do agente antigo;
  2. encerra o agente;
  3. recria na nova sessão ativa, se o modo continuar habilitado.
- Sem sessão ativa, o serviço fica ocioso e registra o motivo.
- O agente **não fica vivo sem cliente** (invariante I4): o supervisor só o cria
  quando o broker pede (`request_agent`) e ele encerra ao terminar de atender o
  cliente, se ninguém conectar em 30 s ou depois de 120 s sem mensagens. O
  broker recria o agente sob demanda na próxima conexão.
- O broker acompanha a sessão ativa e recria o pipe quando o usuário do console
  muda, sem reiniciar o serviço.

### 5.3 Modo único: UAC e janelas elevadas

Não há modo pré-login. O fluxo é sempre com a sessão aberta:

1. O servidor detecta que o desktop de entrada virou `Winlogon`
   (`OpenInputDesktop`) ou que a janela em primeiro plano está elevada
   (`foreground_is_elevated`).
2. Com o recurso ligado, o servidor abre o pipe e pergunta
   `DESKTOP_INFO`.
3. O agente responde `{desktop:"Winlogon", uac:true|false}`. Para decidir,
   anexa-se ao desktop de entrada e verifica se o processo da janela em
   primeiro plano é o **`consent.exe`**. Se for `LogonUI.exe` (bloqueio/login)
   ou qualquer outra coisa, responde `uac:false` e **fecha os handles**.
4. `uac:true` ⇒ captura e entrada permitidas (entrada só com o interruptor de
   UAC ligado).
5. `uac:false` ⇒ o servidor mantém o comportamento atual: aviso informativo,
   sem captura e sem entrada na tela segura.
6. Ao voltar para `Default`, o servidor manda `STOP`; o agente fecha a sessão.

## 6. Transporte interno

- **Named pipe:** `\\.\pipe\poltergeist-broker-v1`, modo mensagem.
- `PIPE_REJECT_REMOTE_CLIENTS`: impede acesso por SMB de outra máquina.
- `FILE_FLAG_FIRST_PIPE_INSTANCE`: impede *pipe squatting*.
- **ACL (SDDL):** dono `SYSTEM`; `GA` para `SY`, `BA` e o SID do usuário
  interativo. Nada de `Everyone`/`Authenticated Users`.
- **Identidade do cliente:** `GetNamedPipeClientProcessId` +
  `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` +
  `QueryFullProcessImageNameW` + `ProcessIdToSessionId`; o SID do token precisa
  estar na ACL e a imagem precisa ser o `Poltergeist.exe` instalado (hash
  conferido contra o manifesto do serviço).
- **Identidade do servidor (lado do cliente):** o servidor confere
  `GetNamedPipeServerProcessId`, o caminho em `%ProgramFiles%\Poltergeist` e o
  hash do binário, para não falar com um broker falso.
- **Limites:** mensagem de controle até **64 KiB**; quadro até **8 MiB**;
  timeout de handshake de **5 s**; fila de captura de 1 quadro (descarta o
  antigo em vez de acumular).

## 7. Protocolo interno v1

Enquadramento igual ao do protocolo externo:
`[4 bytes tamanho BE][1 byte tipo][payload]`.

| Tipo | Direção | Payload |
|---|---|---|
| `0x01` HELLO | servidor → broker | JSON `{v:1, pid, session, nonce, caps}` |
| `0x02` HELLO_OK | broker → servidor | JSON `{v:1, session, desktop, caps}` |
| `0x10` CAPTURE | servidor → broker | JSON `{monitor, max_w, quality, fps}` |
| `0x11` FRAME | broker → servidor | `[4 bytes seq][2 bytes w][2 bytes h][8 bytes ts][JPEG]` |
| `0x12` INPUT | servidor → broker | JSON com a mesma lista de eventos do `0x11 INPUT` externo |
| `0x13` DESKTOP | servidor → broker | JSON `{}` (consulta o desktop ativo) |
| `0x14` DESKTOP_INFO | broker → servidor | JSON `{name, secure, uac, elevated}` |
| `0x15` CAPS | servidor → broker | JSON `{}` (consulta os interruptores; não cria agente) |
| `0x15` CAPS | broker → servidor | JSON `{capture, input, elevated, uac, phase}` |
| `0x20` PING / `0x21` PONG | ambos | JSON `{ts}` |
| `0x30` STOP | servidor → broker | JSON `{}` (encerra a captura, mantém o agente) |
| `0x7F` ERROR | broker → servidor | JSON `{code, msg}` |

Regras:

- O broker **não aceita** caminho de arquivo, comando, shell, clipboard nem
  URL. Só captura, entrada e consulta de desktop.
- Entrada é validada com o mesmo parser do canal de controle (coordenadas
  0..1, botões conhecidos, teclas da tabela, texto com limite).
- `HELLO` sem `v:1` ou com `session` diferente da sessão do agente → `ERROR` e
  fechamento.
- `CAPTURE` e `INPUT` são recusados se `DESKTOP_INFO` não indicar `uac:true`
  (para tela segura) ou `elevated:true` (para UIPI).
- `CAPS` é somente leitura de configuração: o broker responde na hora, sem
  abrir o desktop nem criar o agente. O servidor usa isso para saber, já na
  conexão do app, se a aprovação de UAC está ligada.
- O servidor só abre o pipe quando precisa; fora disso, o caminho normal
  (DXGI/mss + `SendInput` do usuário) continua igual.

## 8. Segurança

### 8.1 Controles obrigatórios

- **Opt-in no PC, não no celular.** Instalar e habilitar exige ação física no
  PC (UI com UAC). O app **não** liga o modo sozinho.
- **Dois interruptores separados:**
  - **“Controlar janelas elevadas”** — entrada em programas de administrador;
  - **“Permitir aprovar UAC”** — desligado por padrão, com aviso vermelho
    (“quem controlar o celular poderá elevar programas no PC”).
- **Gate do `consent.exe`:** sem `consent.exe` em primeiro plano, o agente não
  captura nem injeta na tela segura. Bloqueio/login nunca é transmitido.
- **Kill switch:** botão **Desativar agora** na bandeja encerra o agente e o
  pipe; o app mostra que o modo caiu.
- **Expiração:** o modo privilegiado volta a desligar quando o serviço para, o
  usuário sai e, opcionalmente, após N minutos ocioso (a definir).
- **Auditoria:** `%ProgramData%\Poltergeist\service.log` (ACL só
  `SYSTEM`/Administradores) registra: instalação, início/parada, sessão, PID,
  desktop ativo, `uac:true/false`, cada conexão do pipe e cada bloco de entrada
  em tela segura.
- **Sem segredos no serviço:** o broker não lê PIN, chave TLS nem credenciais.
- **Binários protegidos:** `%ProgramFiles%\Poltergeist` com escrita só para
  Administradores/SYSTEM; instalação confere assinatura/hash e grava o
  manifesto; atualização exige elevação.
- **Anti-squatting:** `FILE_FLAG_FIRST_PIPE_INSTANCE` + verificação mútua de
  identidade (cliente e servidor).
- **Sem rede:** teste automatizado compara `netstat`/`Get-NetTCPConnection`
  antes e depois de instalar/ligar o serviço.

### 8.2 Risco específico do UAC (decisão D1)

Permitir clicar em “Sim” no UAC **anula a barreira que o UAC existe para
impor**: o aparelho pareado passa a conseguir elevar qualquer programa.
Controles:

1. O interruptor **“Permitir aprovar UAC”** é separado e default **off**.
2. Só pode ser ligado no PC (não pelo app).
3. O app mostra um banner permanente enquanto o modo está ativo.
4. Cada aprovação de UAC fica no log com sessão, desktop e horário.
5. Desligar o interruptor volta ao modo somente-leitura imediatamente.

Risco residual: **celular comprometido → elevação no PC**. Isso é aceito
explicitamente por D1 e documentado em `SECURITY.md`.

### 8.3 O que o servidor nunca faz

- Não envia o PIN nem a chave do aparelho ao broker.
- Não aceita do broker comandos de arquivo/clipboard.
- Não mantém o agente vivo sem cliente.
- Não injeta entrada sem o modo ligado (o broker recusa).
- Não captura tela de bloqueio/login (gate do `consent.exe`).

## 9. Empacotamento e instalação

- **Binários novos:** `PoltergeistService.exe` (host do SCM + broker + cliente
  do pipe). O agente da sessão ativa será o mesmo executável com
  `--agent` nas fases seguintes. **Decisão D5:** Python 3.12 + `ctypes`, sem
  `pywin32` e sem .NET; o protocolo do pipe é independente da linguagem.
- **Instalação:** botão **Instalar serviço de tela segura** na janela do PC →
  UAC → copia os binários para `%ProgramFiles%\Poltergeist`, cria o serviço
  (`auto`, atrasado) e grava o manifesto com hash e versão.
- **Desinstalação:** para o serviço, remove o registro e os binários; **não**
  apaga dados do usuário.
- **Atualização:** parar → substituir binários → iniciar; versão do serviço e
  do servidor precisam combinar (handshake). Versão incompatível desliga o
  recurso com mensagem clara, sem quebrar o resto.
- **Release:** o `.exe` do serviço entra no mesmo workflow, com SHA-256; se
  houver certificado de assinatura, assinar os binários.

## 10. Compatibilidade do protocolo externo

Sem quebrar app/servidor antigos:

- `HELLO` (app → servidor) ganha campos opcionais:
  `{"secure": true, "secure_uac": true}`.
- `SCREEN` (servidor → app) ganha `{"secure_ok": true, "secure_uac_ok": true}`.
  Na Fase 3 ganha também `secure_uac_input_ok` (pode aprovar UAC) e
  `secure_elevated_input_ok` (pode controlar janelas elevadas).
- O aviso `0x12 INFO {"warn":"secure_desktop"}` passa a incluir
  `{"control":"none"|"view"|"input","uac":true|false}`.
  O aviso `admin_window` ganha `{"control":"none"|"input"}`.
- App antigo ignora os campos novos e mantém o comportamento atual (banner
  informativo).
- Servidor antigo não manda `secure_ok`; o app novo desabilita a seção do
  serviço com dica de atualizar.

## 11. Fases e critérios de aceite

### Fase 0 — projeto e revisão (esta mudança)

- [x] RFC, matriz STRIDE e checklist de validação.
- [x] `SECURITY.md` corrigido (versões, revogação, assinatura do APK, escopo).
- **Saída:** revisão aprovada; nenhum código privilegiado.

### Fase 1 — esqueleto do serviço

- Instalar/desinstalar/iniciar/parar; pipe com ACL; HELLO/PING; log.
- Feature flag **off** e nenhuma captura/entrada.
- **Saída:** com o serviço instalado e a flag off, o comportamento é idêntico
  ao 2.3.2; `netstat` sem portas novas; cliente de outro usuário recebe
  `ACCESS_DENIED`.

**Implementação (esta mudança):**

| Arquivo | Papel |
|---|---|
| `server/service/framing.py` | enquadramento, tipos e limites (64 KiB / 8 MiB) |
| `server/service/protocol.py` | HELLO/HELLO_OK, PING/PONG, ERROR em JSON |
| `server/service/acl.py` | SDDL do pipe, SID interativo, DACL de pasta/arquivo |
| `server/service/identity.py` | validação de PID, sessão, SID, caminho e hash |
| `server/service/pipe.py` | named pipe sobreposto, `PIPE_REJECT_REMOTE_CLIENTS`, `FIRST_PIPE_INSTANCE` |
| `server/service/broker.py` | handshake, auditoria e recusa de CAPTURE/INPUT |
| `server/service/client.py` | cliente local que confere o servidor `SYSTEM` |
| `server/service/winsvc.py` | SCM, instalação (cópia + manifesto + ACL) e ciclo de vida |
| `server/service/cli.py` | `--install`, `--uninstall`, `--start`, `--stop`, `--status`, `--console` |
| `server/test_service.py` | testes de CI, sem admin e com round-trip real no pipe |
| `server/PoltergeistService.spec` | build PyInstaller do serviço |

Comandos:

```powershell
# build (server/)
.\build-service.bat

# instalar/remover (console elevado)
.\dist\PoltergeistService.exe --install
.\dist\PoltergeistService.exe --uninstall

# ligar/desligar o modo (elevado)
.\dist\PoltergeistService.exe --set-enabled on
.\dist\PoltergeistService.exe --set-enabled off
.\dist\PoltergeistService.exe --set-elevated on

# desligar sozinho depois de 15 min sem uso (0/off desativa)
.\dist\PoltergeistService.exe --set-idle 15

# desenvolvimento, sem instalar
python -m service --console --enable --sid current --session 1
```

Ligar/desligar o modo e o interruptor de janelas elevadas vale **sem reiniciar**
o serviço: o broker e o agente relêem o `service.json`, e o pipe é criado ou
fechado na hora.

**Desligamento por ociosidade (hardening):** com `--set-idle MIN`, o broker
grava `enabled=false` sozinho quando passa `MIN` minutos sem nenhum cliente nem
mensagem no pipe (checado a cada 15 s, entre conexões). O log registra o motivo
e um novo uso exige ligar de novo no PC — o celular não consegue religar o modo.

O instalador copia `PoltergeistService.exe` para
`%ProgramFiles%\Poltergeist`, grava `manifest.json` com SHA-256 e aplica DACL
com leitura/execução para Usuários e escrita só para SYSTEM/Administradores.
O app não elevado precisa ler o próprio binário e o manifesto para verificar o
hash do serviço; por isso os binários não podem ser exclusivos de admin.
`%ProgramData%\Poltergeist` é criada ou verificada: pasta pré-existente com dono
inesperado é recusada, e criar/ajustar sem elevação falha de propósito.

### Fase 2 — UAC (somente leitura) e janelas elevadas

- Agente na sessão ativa; captura do UAC com gate do `consent.exe`; entrada em
  janelas elevadas.
- **Saída:** UAC aparece no app, **sem** clique; `cmd` elevado controlável;
  bloqueio/login **não** aparece (banner atual); volta ao vídeo normal sem
  reconectar; nenhum vazamento entre sessões.

**Implementação (esta mudança):**

| Arquivo | Papel |
|---|---|
| `server/service/desktop.py` | gate do `consent.exe`/`LogonUI.exe`, captura GDI em BGRA e injeção via `wininput` |
| `server/service/agent.py` | agente na sessão: pipe `poltergeist-agent-v1`, `AgentSession` pura, ciclo de vida por cliente |
| `server/service/agentmgr.py` | criação sob demanda via `CreateProcessAsUserW` com token `SYSTEM` e `TokenSessionId` da sessão ativa |
| `server/service/broker.py` | `AgentBridge` (broker `SYSTEM` ↔ agente), repasse de `DESKTOP`/`CAPTURE`/`INPUT` e broker dinâmico por sessão |
| `server/service/protocol.py` | `CAPTURE`/`FRAME`/`DESKTOP_INFO`/`INPUT_ACK` e a mesma lista de eventos do `INPUT` externo |
| `server/securelink.py` | `SecureLink`/`SecureManager`: handshake com o broker e conversão do BGRA cru em JPEG |
| `server/server.py` | detecção de desktop seguro/janela elevada, vídeo do UAC (JPEG), roteamento de entrada e `secure_ok`/`secure_uac_ok` no `SCREEN` |

Comportamento nesta fase (histórico; a Fase 3 libera o clique):

- **UAC** (`uac:true`): captura liberada; na Fase 2 a entrada era sempre
  recusada com `denied` e `--set-uac on` era recusado. Na Fase 3 a entrada
  passa a valer com o interruptor `uac` ligado.
- **`LogonUI.exe`/`Win+L`**: `uac:false`, handles fechados, nada é transmitido.
- **Janela elevada**: entrada só com o interruptor `elevated` ligado; sem ele o
  app mostra o banner e a sessão cai no caminho normal.
- O agente relê a configuração a cada pedido, então desligar o interruptor vale
  na hora; o serviço encerra o agente quando o modo é desligado ou a sessão
  muda.

### Fase 3 — clique no UAC e hardening

- `SendInput` no desktop de UAC **somente** com o interruptor ligado;
  desligado = somente leitura com banner.
- **Saída:** aprovar/recusar UAC remotamente com o interruptor ligado; testes
  negativos passam; auditoria registra cada ativação; revisão final e release.

**Implementação (esta mudança):**

| Arquivo | Papel |
|---|---|
| `server/service/config.py` | `uac` só vale com `enabled` + `elevated`; capacidades da fase 3 |
| `server/service/cli.py` | `--set-uac on/off` com exigência dos dois interruptores e aviso explícito |
| `server/service/agent.py` | gate do `uac` no agente, limite de rajada e auditoria de cada bloco de entrada |
| `server/service/broker.py` | `CAPS` responde os interruptores sem criar agente |
| `server/service/framing.py` / `protocol.py` | mensagem `0x15 CAPS` |
| `server/securelink.py` | consulta/cache de capacidades e gate de entrada do UAC |
| `server/server.py` | `SCREEN` informa `secure_uac_input_ok` / `secure_elevated_input_ok` |
| `android/.../MainActivity.kt` | confirmação por prompt, banner vermelho permanente e bloqueio até permitir |

Comportamento nesta fase:

- **UAC com `uac:true` e o interruptor ligado:** captura e entrada liberadas.
  O app pede confirmação explícita **a cada novo prompt** antes de enviar
  qualquer toque/tecla; sem confirmação, nada sai do celular.
- **UAC com o interruptor desligado:** `control:"view"`; o app continua
  mostrando “somente leitura” e bloqueia a entrada localmente.
- **Limite de rajada:** no máximo 8 eventos de decisão (`b`, `c`, `k`, `kt`,
  `s`) por segundo, com burst 8; movimento do mouse não entra no limite.
  Excesso volta `rate_limited` e fica registrado.
- **Auditoria:** o agente grava no `service.log` o primeiro comando aceito em
  cada prompt e cada clique/tecla (sem o conteúdo de textos).
- **Banner permanente:** enquanto `secure_uac_input_ok` for verdadeiro, o app
  mostra uma faixa vermelha mesmo fora de um UAC.
- **Expiração:** parar o serviço, desligar o interruptor ou sair do desktop
  seguro derruba o caminho privilegiado na hora. O desligamento automático por
  ociosidade (`--set-idle MIN`, 0 = manual) foi implementado no hardening: o
  broker grava `enabled=false` após N minutos sem cliente/mensagem.

### Fase 4 — UAC semântico (botão real, sem coordenada)

Objetivo: decidir o UAC pelo **botão de verdade do Windows**, com o app sabendo
qual programa/editor está pedindo — nunca por um toque em coordenada.

**Implementação (esta mudança):**

| Arquivo | Papel |
|---|---|
| `server/service/uia.py` | leitura do `consent.exe` por UI Automation (COM puro via `ctypes`), resumo puro, token por prompt e `invoke_button` (`InvokePattern`/`LegacyIAccessible`) |
| `server/service/framing.py` / `protocol.py` | mensagens `0x17 UAC_INFO`, `0x18 UAC_DECIDE`, `0x19 UAC_RESULT` |
| `server/service/desktop.py` | `uac_info()`/`uac_decide()`, TTL do pedido, 3 decisões por prompt, intervalo mínimo de 1 s |
| `server/service/agent.py` | gate dos três interruptores, cache de token, limitador de decisões e auditoria |
| `server/service/broker.py` | repasse de `UAC_INFO`/`UAC_DECIDE` e recusa de decisão sem `uac` |
| `server/securelink.py` | `SecureLink.uac_info/uac_decide` com cache curto e gate do link |
| `server/server.py` | `0x1B UAC` no protocolo externo, `uac_req` no `INFO` e `handle_uac` (`refresh`/`decide`) |
| `android/.../RemoteClient.kt` | `TYPE_UAC`, `requestUac()` e `decideUac(approve, token)` |
| `android/.../MainActivity.kt` | cartão com programa/editor/caminho, **Negar** (toque) e **Aprovar** (segurar 1 s), contagem regressiva e fallback |

Comportamento nesta fase:

- **Leitura:** com o `consent.exe` em primeiro plano, o agente prende a thread no
  desktop seguro e lê a árvore do UI Automation: título, textos, botões e o
  caminho do executável. O app recebe `uac_req` no `INFO` do aviso e pode pedir
  `{"t":"refresh"}` a qualquer momento.
- **Decisão semântica:** `{"t":"decide","approve":bool,"token":"…"}` invoca o
  botão real (`InvokePattern`; `LegacyIAccessible` como reserva). O token é o
  hash de `pid|hwnd|título|programa|botões`; se o prompt mudou, a decisão velha
  é recusada com `uac_changed` em vez de clicar em outra coisa.
- **Limites:** o pedido vale 60 s (`expires_in`); no máximo 3 decisões por
  prompt, 1 s entre elas e um limitador de rajada no agente. Excesso volta
  `rate_limited`.
- **Gate:** sem `enabled + elevated + uac` no PC, o broker/agente recusam
  `UAC_INFO` e `UAC_DECIDE` (`denied`), mesmo que o app insista.
- **Fallback:** se a leitura falhar (janela não exposta, idioma/estrutura
  desconhecida ou botões não reconhecidos), `can_decide=false`, o app mostra
  “não foi possível ler este pedido” com **Atualizar** e o espelho antigo
  continua funcionando. Nenhum botão é escolhido no escuro.
- **Auditoria:** cada leitura nova, cada decisão (aprovado/negado, programa,
  editor, pid) e cada recusa ficam no `service.log`; o app também registra o
  pedido no log do servidor.

## 12. Testes

**Unitários (CI, sem admin):**

- enquadramento/limites do pipe; parser de entrada reaproveitado;
- avaliação de ACL/SDDL e checagem de SID/sessão com mocks;
- negociação de capacidades (`secure`, `secure_uac`) com app/servidor antigos;
- máquina de estados do gate (`consent.exe` vs `LogonUI.exe` vs `Default`);
- re-target de sessão.

**Integração (VM Windows, manual, com admin):** ver
[`servico-windows-validacao.md`](servico-windows-validacao.md).

**Negativos obrigatórios:**

- **Tela de bloqueio (`Win+L`) não é capturada nem controlada**, mesmo com o
  serviço ligado;
- outro usuário/sessão não conecta no pipe;
- processo fora de `%ProgramFiles%` ou com hash divergente é recusado;
- mensagem acima do limite, tipo desconhecido e `HELLO` inválido são rejeitados;
- serviço instalado com a flag off não captura nem injeta;
- parar o serviço/app derruba o caminho privilegiado na hora;
- nenhuma porta nova escutando;
- app/servidor antigos não quebram.

## 13. Riscos abertos e decisões pendentes

| # | Questão | Opções | Dono |
|---|---|---|---|
| 1 | Linguagem/host do serviço | **decidido (D5):** Python + `ctypes` | — |
| 2 | Expiração do modo privilegiado | **decidido:** manual + `--set-idle MIN` (0 = manual), grava `enabled=false` no broker | Hardening |
| 3 | Multi-monitor na tela de UAC | tela virtual inteira vs monitor primário | Fase 2 |
| 4 | Assinatura Authenticode | **decidido:** só SHA-256 — os `.exe` continuam sem assinatura e cada release publica o hash nos `.sha256` e nas notas; certificado próprio fica para quando houver volume de downloads | — |
| 5 | `Ctrl+Alt+Del` | `SendSAS` + política vs fora de escopo | Futuro |

## 14. Rollback

- Flag desligada ⇒ agente não sobe e o servidor usa o caminho atual.
- Serviço desinstalado ⇒ comportamento idêntico ao 2.3.2.
- Nenhum dado do usuário é migrado ou apagado na instalação/desinstalação.
- O app detecta `secure_ok` ausente/`ERROR` e volta ao banner informativo.

## 15. Referências

- Microsoft Learn: `WTSGetActiveConsoleSessionId`, `CreateProcessAsUser`,
  `SetTokenInformation(TokenSessionId)`, `OpenInputDesktop`, `SetThreadDesktop`,
  `SendInput`, `SendSAS`, `WTSRegisterSessionNotification`,
  `GetNamedPipeClientProcessId`, `QueryFullProcessImageName`,
  `PIPE_REJECT_REMOTE_CLIENTS`.
- Documentação de segurança do Windows: UIPI, UAC e isolamento de sessão 0.
