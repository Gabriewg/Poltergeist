# Serviço do Windows (`SYSTEM`): projeto e decisões

**Status:** proposta (Fase 0). Nenhum código privilegiado faz parte desta
mudança.

**Decisões já tomadas pelo mantenedor:**

- **D1 — escopo:** o controle inclui **clicar no UAC** (não só visualizar).
- **D2 — arquitetura:** serviço `SYSTEM` mínimo (broker) + agente na sessão +
  servidor de rede **sem privilégio**.
- **D3 — ordem:** projeto e modelo de ameaça primeiro; código depois, atrás de
  feature flag e com revisão de segurança antes de qualquer release.

> **Aviso.** Quando ativo, este recurso permite que o aparelho pareado aprove
> UAC, desbloqueie o PC e digite em janelas elevadas. O celular passa a valer
> tanto quanto a sessão desbloqueada do PC. Leia a
> [matriz de ameaças](servico-windows-ameacas.md) antes de habilitar.

## 1. Contexto

Hoje o `Poltergeist.exe` roda como um programa comum na sessão do usuário, sem
elevação. Por isso o Windows bloqueia:

- captura da **tela segura** (`Winlogon`): UAC, bloqueio, login e Ctrl+Alt+Del;
- injeção de entrada em **janelas elevadas** (UIPI).

O README descreve essas limitações e aponta um serviço `SYSTEM` como solução.
Este documento define como fazê-lo sem transformar o servidor de rede em um
processo privilegiado.

## 2. Objetivos

1. **Ver e controlar** a tela de bloqueio, a tela de login (inclusive após
   reiniciar o PC), o UAC (visualizar e clicar) e janelas elevadas.
2. **Opt-in:** nada é instalado nem ligado sem ação explícita no PC; padrão
   desligado.
3. **Compatibilidade:** app e servidor antigos continuam funcionando sem
   mudança; o recurso é anunciado por capacidade.
4. **Menor privilégio:** a rede nunca roda em processo privilegiado e o
   processo privilegiado nunca abre porta de rede.
5. **Auditabilidade:** cada ativação do modo privilegiado fica registrada.

## 3. Não-objetivos (v1)

- Enviar **Ctrl+Alt+Del** (SAS). Exige `SendSAS` e política
  (`SoftwareSASGeneration`), fica para uma fase futura.
- **RDP simultâneo** e vários usuários interativos ao mesmo tempo. A v1 segue a
  sessão ativa do console e trata troca de usuário re-targetando o agente.
- Áudio, arquivos, clipboard e pareamento **dentro** do processo privilegiado.
- Burlar DRM/proteção de conteúdo.
- Telemetria ou nuvem.

## 4. Modelo de confiança em uma frase

> A rede e o aparelho Android continuam tratados como **não confiáveis**; o
> serviço só aceita comandos de um cliente local autenticado pelo SID
> interativo e pela imagem do executável. O que muda é o **impacto** de um
> aparelho comprometido: ele passa a poder aprovar UAC e desbloquear o PC.

## 5. Arquitetura

### 5.1 Componentes

| Componente | Sessão / token | Responsabilidade |
|---|---|---|
| `Poltergeist.exe` (atual) | sessão do usuário, token do usuário | TLS, vídeo, arquivos, clipboard, pareamento, UI. **Sem privilégio.** |
| `PoltergeistService.exe` | sessão 0, `LocalSystem` | SCM, ciclo de vida, servidor do named pipe, watchdog e auditoria. **Sem rede.** |
| `PoltergeistAgent.exe` | sessão ativa do console, token `SYSTEM` | `OpenInputDesktop`, `SetThreadDesktop`, captura GDI e `SendInput` na tela segura/janelas elevadas. **Sem rede.** |
| `PoltergeistSvcCtl.exe` | elevação sob demanda | Instalar/remover/iniciar/parar o serviço (chamado pela UI com UAC). |

O agente é criado pelo serviço com `CreateProcessAsUser` a partir de uma cópia
do token `SYSTEM`, com `TokenSessionId = WTSGetActiveConsoleSessionId()` e
`lpDesktop = "winsta0\\default"`. Um processo da sessão 0 **não** enxerga os
desktops da sessão 1; por isso o trabalho privilegiado precisa acontecer no
agente, e não no serviço.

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

### 5.2 Sessões e ciclo de vida

- O serviço inicia no boot (`auto`, atrasado) quando instalado, mas **não**
  cria o agente até o modo privilegiado ser habilitado no PC.
- O agente é (re)criado na sessão ativa do console. Em troca de usuário,
  bloqueio ou logoff, o serviço recebe `WM_WTSSESSION_CHANGE`
  (`WTSRegisterSessionNotification`) e:
  1. fecha os handles de desktop do agente antigo;
  2. encerra o agente;
  3. recria na nova sessão ativa, se o modo continuar habilitado.
- Sem sessão ativa (raro), o serviço fica ocioso e registra o motivo.
- O agente só atende **um** cliente por vez e encerra a sessão de captura
  quando o cliente desconecta.

### 5.3 Modos de operação

**Modo A — sessão aberta (Fases 1–3).** O servidor do usuário está rodando; o
agente cobre bloqueio, UAC e janelas elevadas. É o caso de uso principal.

**Modo B — pré-login (Fase 4).** Para controlar a tela de login **depois de
reiniciar**, não existe servidor de usuário antes do logon. O serviço passa a
iniciar uma instância do servidor com **token restrito** (baixa integridade,
sem privilégios administrativos) na sessão ativa, antes do logon, usando
`%ProgramData%\Poltergeist` como pasta de dados. Essa instância não enxerga a
tela segura; quem enxerga continua sendo o agente, via pipe. O Modo B exige
revisão de segurança adicional (ACL de `ProgramData`, dois servidores, ciclo de
vida) e só entra depois das Fases 1–3 estarem estáveis.

> **Modo B é a parte de maior risco do projeto.** Antes do logon não existe
> token de usuário; qualquer servidor de rede pré-login herda parte do contexto
> do sistema, o que enfraquece o invariante I2. Por isso o Modo B só avança com
> revisão dedicada e **pode ser adiado**: as Fases 1–3 já entregam UAC, bloqueio
> e janelas elevadas com a sessão aberta. Se não for possível provar que o token
> restrito não abre o desktop `Winlogon`, o Modo B não será liberado.

## 6. Transporte interno

- **Named pipe:** `\\.\pipe\poltergeist-broker-v1`, modo mensagem.
- `PIPE_REJECT_REMOTE_CLIENTS`: impede acesso por SMB de outra máquina.
- `FILE_FLAG_FIRST_PIPE_INSTANCE`: impede *pipe squatting* (outro processo criar
  o pipe antes do serviço).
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
- O servidor só abre o pipe quando detecta tela segura/elevada e o modo está
  ligado; fora disso, o caminho normal (DXGI/mss + `SendInput` do usuário)
  continua igual.

## 8. Segurança

### 8.1 Controles obrigatórios

- **Opt-in no PC, não no celular.** Instalar e habilitar exige ação física no
  PC (UI com UAC). O app **não** liga o modo sozinho.
- **Dois interruptores separados:**
  - **“Controlar tela de bloqueio/login”** — necessário para desbloquear;
  - **“Permitir aprovar UAC”** — desligado por padrão, com aviso vermelho
    (“quem controlar o celular poderá elevar programas no PC”).
- **Kill switch:** botão **Desativar agora** na bandeja encerra o agente e o
  pipe; o app mostra que o modo caiu.
- **Expiração:** o modo privilegiado volta a desligar quando o serviço para, o
  usuário sai e, opcionalmente, após N minutos ocioso (a definir).
- **Auditoria:** `%ProgramData%\Poltergeist\service.log` (ACL só
  `SYSTEM`/Administradores) registra: instalação, início/parada, sessão, PID,
  desktop ativo, cada conexão do pipe e cada bloco de entrada em tela segura.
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

## 9. Empacotamento e instalação

- **Binários novos:** `PoltergeistService.exe` (host do SCM) e
  `PoltergeistAgent.exe` (ou um único exe com `--service` / `--agent`).
  Decisão de linguagem na Fase 1: `pywin32` mantém uma base Python; um host
  C#/.NET reduz dependências do serviço. O protocolo do pipe é o mesmo nos dois.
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
- O aviso `0x12 INFO {"warn":"secure_desktop"}` passa a incluir
  `{"control":"none"|"view"|"input"}` e, quando aplicável, `{"uac":true}`.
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

### Fase 2 — captura da tela segura (somente leitura)

- Agente na sessão ativa; `OpenInputDesktop`/`SetThreadDesktop`; GDI; frames
  para o servidor.
- UAC, bloqueio e login aparecem no app (login após reboot ainda não, por
  falta do Modo B).
- **Saída:** imagem nítida e fluida; volta ao vídeo normal sem reconectar;
  nenhum vazamento entre sessões na troca de usuário.

### Fase 3 — entrada em tela segura e janelas elevadas

- `SendInput` no desktop correto; janela elevada controlável; clique no UAC
  **somente** com o interruptor ligado; desligado = somente leitura com banner.
- **Saída:** desbloquear, digitar senha e controlar `cmd` elevado; testes
  negativos passam; auditoria registra cada ativação.

### Fase 4 — UAC por padrão seguro + pré-login + hardening

- Interruptor de UAC com confirmação física e expiração; Modo B (servidor
  restrito pré-login em `%ProgramData%`); revisão de segurança final; release.
- **Saída:** login após reiniciar funciona; checklist completo; parecer de
  segurança registrado; rollback testado.

## 12. Testes

**Unitários (CI, sem admin):**

- enquadramento/limites do pipe; parser de entrada reaproveitado;
- avaliação de ACL/SDDL e checagem de SID/sessão com mocks;
- negociação de capacidades (`secure`, `secure_ok`) com app/servidor antigos;
- re-target de sessão (máquina de estados).

**Integração (VM Windows, manual, com admin):** ver
[`servico-windows-validacao.md`](servico-windows-validacao.md).

**Negativos obrigatórios:**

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
| 1 | Linguagem/host do serviço | `pywin32` vs host C#/.NET | Fase 1 |
| 2 | Expiração do modo privilegiado | por sessão / N minutos ocioso / manual | Fase 3 |
| 3 | Pasta de dados do Modo B | `%ProgramData%\Poltergeist` com ACL dedicada | Fase 4 |
| 4 | Multi-monitor na tela segura | tela virtual inteira vs monitor primário | Fase 2 |
| 5 | Assinatura Authenticode | certificado próprio vs só SHA-256 | Release |
| 6 | `Ctrl+Alt+Del` | `SendSAS` + política vs fora de escopo | Futuro |

## 14. Rollback

- Flag desligada ⇒ agente não sobe e o servidor usa o caminho atual.
- Serviço desinstalado ⇒ comportamento idêntico ao 2.3.2.
- Nenhum dado do usuário é migrado ou apagado na instalação/desinstalação.
- O app detecta `secure_ok` ausente/`ERROR` e volta ao banner informativo.

## 15. Referências

- Microsoft Learn: `WTSGetActiveConsoleSessionId`, `WTSQueryUserToken`,
  `CreateProcessAsUser`, `SetTokenInformation(TokenSessionId)`,
  `OpenInputDesktop`, `SetThreadDesktop`, `SendInput`, `SendSAS`,
  `WTSRegisterSessionNotification`, `GetNamedPipeClientProcessId`,
  `QueryFullProcessImageName`, `PIPE_REJECT_REMOTE_CLIENTS`.
- Documentação de segurança do Windows: UIPI, UAC e isolamento de sessão 0.
