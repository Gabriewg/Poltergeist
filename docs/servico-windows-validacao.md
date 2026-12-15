# Serviço do Windows: checklist de validação

Roteiro manual para as fases 1–3 do [`servico-windows.md`](servico-windows.md).
Não roda no GitHub Actions (exige administrador e sessão interativa); o CI cobre
só os testes unitários.

> **Fora de escopo:** tela de login, tela de bloqueio e pré-login. `Win+L` com o
> serviço ligado **não** pode transmitir nada — esse é um teste negativo
> obrigatório, não um recurso pendente.

## 0. Preparação

- [ ] VM Windows 10/11 (não use o PC principal).
- [ ] Dois usuários locais: **A** (admin) e **B** (padrão), ambos com senha.
- [ ] Snapshot limpo antes de instalar.
- [ ] Celular pareado com o servidor da VM, com a sessão de **A** aberta.
- [ ] `netstat -ano` (ou `Get-NetTCPConnection`) salvo como baseline.
- [ ] Anotar a versão do serviço, do servidor e do app.

## 1. Instalação e features desligadas (Fase 1)

| # | Passo | Esperado |
|---|---|---|
| 1.1 | Instalar o serviço pela UI (UAC) | Serviço `Poltergeist` existe, `auto`/atrasado |
| 1.2 | `Get-Service` e `sc qc` | Estado `Running`, binário em `%ProgramFiles%` |
| 1.3 | `netstat` comparado ao baseline | **Nenhuma** porta TCP/UDP nova |
| 1.4 | Usar o app normalmente | Vídeo, arquivos, clipboard e pareamento iguais ao 2.3.2 |
| 1.5 | Ver o log do serviço | Instalação e início registrados, sem segredos |
| 1.6 | Conectar ao pipe como usuário **B** | `ACCESS_DENIED` |
| 1.7 | Procurar `\\.\pipe\poltergeist-broker-v1` com a flag off | **Não existe** (pipe só sobe com o modo ligado) |
| 1.8 | `--set-enabled on` sem elevação | Negado; nada muda |
| 1.9 | Conferir `manifest.json` e a DACL de `%ProgramData%\Poltergeist` | Hash do `.exe` confere; DACL só SYSTEM/Administradores |
| 1.10 | Desinstalar | Serviço e binários removidos; dados do usuário intactos |

## 2. UAC somente leitura e janelas elevadas (Fase 2)

| # | Passo | Esperado |
|---|---|---|
| 2.1 | Habilitar “Controlar janelas elevadas” no PC | Agente sobe; log registra |
| 2.2 | Abrir UAC (ex.: `mmc`) | UAC visível, nítido; banner de modo privilegiado |
| 2.3 | Clicar e digitar no UAC com o interruptor de UAC **off** | Nada acontece no UAC; banner “somente leitura” |
| 2.4 | Abrir `cmd` como administrador | Janela elevada **controlável** |
| 2.5 | Voltar ao desktop | Vídeo normal sem reconectar; sem banner preso |
| 2.6 | Trocar para o usuário **B** | Sessão de **A** não vaza; agente re-targeta; logs |
| 2.7 | Voltar para **A** | Captura/entrada voltam à sessão correta |
| 2.8 | Desligar o interruptor | Agente encerra; banner some; comportamento 2.3.2 |
| 2.9 | Fechar o app e esperar ~30 s | Agente não fica vivo sem cliente (invariante I4); `tasklist` sem `PoltergeistService` na sessão |
| 2.10 | Abrir o app de novo e usar a janela elevada | Novo agente sobe sob demanda; entrada volta a funcionar |
| 2.11 | Logoff/login com o serviço ligado | Broker recria o pipe para a nova sessão sem reiniciar o serviço |

## 3. Clique no UAC e hardening (Fase 3)

| # | Passo | Esperado |
|---|---|---|
| 3.1 | Ligar “Permitir aprovar UAC” no PC | Exige `enabled`+`elevated`; aviso explícito; banner vermelho no app; log |
| 3.2 | UAC com “Permitir aprovar UAC” **off** | Visível, **não clicável**; banner “somente leitura”; app bloqueia o toque |
| 3.3 | UAC com o interruptor **on** | App pede confirmação; depois de “Permitir”, clique em “Não” funciona e “Sim” eleva |
| 3.4 | Desligar o interruptor no meio | Clique para de funcionar na hora (agente recusa) |
| 3.5 | `Win+L` com o serviço ligado | **Nada** é transmitido; comportamento 2.3.2 |
| 3.6 | Ctrl+Alt+Del na VM | Sem captura/entrada privilegiada (fora de escopo) |
| 3.7 | Parar o serviço pelo `services.msc` | App mostra modo indisponível; nada privilegiado |
| 3.8 | Matar o app | Agente encerra a sessão de captura; sem entrada órfã |
| 3.9 | Deixar o modo ocioso além do limite (se houver) | Expira e volta a somente leitura |
| 3.10 | Substituir o `Poltergeist.exe` por outro binário | Broker recusa (hash/imagem) |
| 3.11 | Substituir o binário do serviço sem admin | Negado pelo Windows |
| 3.12 | Log de auditoria | Sessão, PID, desktop, `uac:true`, primeiro comando e cada clique/tecla registrados |
| 3.13 | Rollback: desinstalar e reiniciar | Comportamento 2.3.2; dados intactos |
| 3.14 | Rajada de cliques no UAC | Excedente recusado com `rate_limited`; movimento continua livre |

## 4. Testes negativos (obrigatórios)

- [ ] **`Win+L`: a tela de bloqueio não é transmitida** (gate do `consent.exe`).
- [ ] Desktop `LogonUI.exe` em primeiro plano ⇒ `uac:false` e handles fechados.
- [ ] Processo de outro SID/sessão no pipe → `ACCESS_DENIED`.
- [ ] Cliente com caminho fora de `%ProgramFiles%` → recusado.
- [ ] Cliente com hash divergente → recusado.
- [ ] `HELLO` inválido/versão errada → `ERROR` + fechamento ≤ 5 s.
- [ ] Mensagem acima de 64 KiB / frame acima de 8 MiB → rejeitada.
- [ ] Tipo de mensagem desconhecido → `ERROR`, sem crash.
- [ ] `INPUT` no UAC sem o interruptor ligado → recusado e registrado.
- [ ] Flood de `CAPTURE`/`INPUT` → descarte, sem travar a UI.
- [ ] Serviço instalado com flag off → nenhum frame/entrada privilegiada.
- [ ] `netstat` após todas as fases → nenhuma porta nova.
- [ ] App antigo + servidor novo → banner informativo, sem quebra.
- [ ] App novo + servidor antigo → seção do serviço desabilitada.

## 5. Evidências a guardar

- [ ] Saída de `sc qc`, `Get-Service` e `netstat` antes/depois.
- [ ] Trechos do `service.log` (sem dados sensíveis).
- [ ] Capturas do app nos cenários 2.2, 2.3, 3.3 e 3.5.
- [ ] Hashes dos binários instalados.
- [ ] Resultado dos testes negativos.

## 6. Critério de aprovação

Todas as linhas das seções 1–4 marcadas, nenhuma falha aberta de severidade
**Alta** ou **Crítica**, e o parecer de segurança registrado no PR da fase.

## 7. Resultado da validação manual (PC real, 2026-12-12)

A validação da Fase 2 foi feita no PC principal do usuário, **sem VM**, por
decisão explícita. Ambiente: Windows 10 19045, uma conta admin, sessão
interativa, dois monitores (tela virtual 2560×720). Binários validados:
`Poltergeist.exe` `cfd7bf7f…` e `PoltergeistService.exe` `245b50a5…`.

| Item | Resultado |
|---|---|
| 2.1 interruptor de janelas elevadas | **OK** — `enabled=true`, `elevated=true`; agente criado sob demanda |
| 2.2 UAC visível/nítido | **OK** — `secure_desktop`, `control:"view"`, `uac:true`; 136 quadros em `frame_uac.jpg` |
| 2.3 UAC somente leitura | **OK por gate** — o app anunciou `control:"view"`; nenhum `INPUT` foi enviado ao UAC |
| 2.4 janela elevada controlável | **OK** — `admin_window`/`control:"input"`; comando digitado no `cmd` elevado |
| 2.5 volta ao desktop | **OK** — `warn:''` e vídeo normal sem reconectar |
| 2.8 desligar o interruptor | coberto por teste unitário; na limpeza o serviço foi parado |
| 2.9/I4 fechar o app | **OK** — após ~35 s, nenhum `PoltergeistService` na sessão 1 e nenhum pipe `poltergeist-agent-v1` |
| 2.10 reabrir o app | **OK** — novo agente sob demanda; vídeo e pareamento normais |
| 4 `Win+L`/LogonUI | **OK** — `secure_desktop`, `uac:false`, `control:"none"`; nenhum quadro do UAC; vídeo voltou após desbloquear |

Pendentes (bloqueados pelo ambiente, não falhas): 2.3 clique real no UAC
(exige a Fase 3), 2.6/2.7 troca de usuário e 2.11 logoff/login (o PC tem um
único usuário). Evidências em `frame_uac.jpg`, `uac-read.log`,
`elevated-marker.txt` (integridade Alta `S-1-16-12288`), `lock-read.log`,
`service-final.log` e `install-clean.log`.

Correções necessárias encontradas nesta validação (ACL de leitura para
Usuários, identidade do servidor pelo dono do pipe, `FRAME` até 8 MiB,
timeout da captura normal e `STOP` tolerante a 109) estão no PR #30.

## 8. Fase 3: validação manual (PC real, 2026-12-12)

Validada no mesmo PC da Fase 2, com o app pareado por USB (`adb reverse`) e o
`Poltergeist.exe` **instalado** (o broker confere caminho e hash). Binários da
versão final, após as correções desta rodada: `Poltergeist.exe` `89a0eaf4…`,
`PoltergeistService.exe` `3770c2ab…` e APK debug `71272d2f…`. Interruptores
`enabled`, `elevated` e `uac` ligados.

| Item | Resultado |
|---|---|
| 3.1 ligar aprovação remota | **OK** — `--set-uac on` recusou com `enabled`/`elevated` desligados nos testes unitários; com os três ligados, banner vermelho “Aprovação remota de UAC ativa neste PC” no app |
| 3.2 UAC com `uac` **off** | **OK** — UAC espelhado, **sem** diálogo de confirmação; toque no “Sim” espelhado não fechou o prompt (consent vivo, marcador ausente) |
| 3.3 UAC com `uac` **on** | **OK** — diálogo “Permitir controle deste UAC?” antes de qualquer toque; “Permitir” + “Sim” gravou o marcador e elevou; “Permitir” + “Não” fechou o prompt sem elevação |
| 3.4 desligar no meio | **OK** — `uac-off` aplicado com o prompt aberto; o clique seguinte foi recusado pelo agente (`entrada privilegiada recusada: … interruptor`) e o prompt continuou intocado |
| 3.5 `Win+L` | coberto na Fase 2 (item 4): `uac:false`, nada transmitido |
| 3.12 auditoria | **OK** — `UAC: aprovacao remota EM USO (pid=… imagem=consent.exe desktop=Winlogon)`, `UAC: entrada aceita t=c botao=left` e `agente recusou tipo=18: denied`, sem conteúdo de texto |
| 3.14 rajada | **OK** — rajada de ~9/s por vários segundos estourou o token bucket: `UAC: limite de entrada atingido`, `agente recusou tipo=18: rate_limited` |

| 3.7 parar o serviço | **OK** — com o UAC aberto, o app fechou a confirmação e caiu para “tela protegida”; nenhuma entrada privilegiada. Ao religar o serviço com o mesmo prompt aberto, o link seguro só volta na próxima transição de aviso (fechar/abrir outro UAC) — falha fechada, sem recuperação automática nesse caso |

Pendentes por ambiente (não falhas): 3.6 Ctrl+Alt+Del, 3.8 matar o app durante
um UAC, 3.9 expiração ociosa (implementada depois como `--set-idle MIN`; falta
validar no PC), 3.10/3.11 substituição de binário (cobertos pelos testes
unitários do broker) e 3.13 rollback (feito na limpeza).

### Correções encontradas nesta validação


1. **Reconexão com a tela segura ativa.** Se o app caísse durante um UAC, as
   tentativas de reconectar morriam em `timeout esperando o HELLO de … (5s)`.
   A causa era o `monitors()` do grabber: ele usa o mesmo worker único das
   capturas e, com uma captura presa na troca de desktop, o `result(5)`
   estourava `TimeoutError` no meio da abertura da sessão. Agora a enumeração
   cai para a última lista boa de monitores (o vídeo do UAC vem do agente) e o
   log distingue o timeout do `HELLO` do timeout de abertura da sessão.
2. **Diálogo de confirmação órfão.** Ao perder a permissão de entrada com o
   diálogo “Permitir controle deste UAC?” aberto, o app mantinha o diálogo na
   tela. O servidor anuncia a limpeza do aviso com `warn:""`, e o app só
   resetava o estado quando o tipo era `secure_desktop`. Agora qualquer
   `on:false` fecha banner e confirmação, o app fecha o diálogo quando o UAC
   vira somente leitura (ou deixa de ser reconhecido como UAC), e cada stream
   novo reenvia o estado atual do aviso — inclusive “sem aviso” — para uma
   reconexão não herdar banner/confirmacão da sessão anterior.

## 9. Fase 4: UAC semântico (validado em 4.1–4.3, 4.5, 4.6, 4.8, 4.10 e 4.11)

Roteiro pronto para executar quando o PC estiver disponível. Requisitos: app
**2.5.2** pareado, `Poltergeist.exe` **2.5.2** instalado em
`%ProgramFiles%\Poltergeist` e os três interruptores ligados no PC
(`enabled`, `elevated` e `uac`).

| # | Passo | Esperado |
|---|---|---|
| 4.1 | Abrir um UAC (ex.: `mmc`) | Cartão com programa, editor, caminho e os botões reais; `uac_req.can_decide=true` no `INFO` |
| 4.2 | Tocar em **Negar** | Prompt fecha **sem** elevar; log com a decisão negada |
| 4.3 | Abrir outro UAC e **segurar Aprovar por 1 s** | Prompt eleva; log com a decisão aprovada |
| 4.4 | Mandar `Negar` e, antes de tocar, abrir outro UAC | A decisão antiga é recusada com `uac_changed` (o token é do pedido que o app viu) |
| 4.5 | Segurar **Aprovar** menos de 1 s | Nada acontece; o botão volta ao estado normal |
| 4.6 | Deixar o cartão parado por 60 s | O token expira (`expires_in` chega a 0); o prompt continua aberto e o app avisa |
| 4.7 | Enviar 4 decisões em ~1 s | As três primeiras valem; a seguinte responde `rate_limited` |
| 4.8 | Fechar o UAC pelo teclado do PC | App volta ao espelho normal, sem cartão preso |
| 4.9 | `Win+L` com um UAC tratado aberto | Nada transmitido (gate do `consent.exe`) |
| 4.10 | Repetir 4.1–4.3 com o interruptor `uac` **off** | Cartão não aparece; comportamento da Fase 3 (espelho somente leitura) |
| 4.11 | Forçar a leitura a falhar (prompt de outro idioma/janela trocada) | `can_decide=false`; o app mantém o espelho e explica, sem escolher botão por conta própria |

Se a leitura por UI Automation falhar, o app **não** adivinha o botão: continua
com o espelho/toque da Fase 3 e mostra o aviso. Registre aqui a data, os hashes
dos binários e as capturas de 4.1, 4.3 e 4.8.

Resultado em **2026-12-14** (binários: `Poltergeist.exe`
`3924ab21b008c6c4…`, `PoltergeistService.exe` `6f06d196a310aed1…`; o serviço
instalado em `%ProgramFiles%\Poltergeist` com `enabled`, `elevated` e `uac`
ligados e `--set-idle 15`):

- **4.1 OK**: o prompt do `mmc` foi lido como *Console de Gerenciamento
  Microsoft*, 3 botões, `can_decide=true` e token; o cartão apareceu no app.
- **4.2 OK**: tocar **Negar** no celular fechou o prompt sem abrir o `mmc`;
  o log registrou `UAC: app pediu NEGAR (ok=True code=)` às 22:54:39 e o
  servidor voltou com `tela normalizada`.
- **4.3 OK**: tocar **Aprovar** acionou o botão real — o log do serviço
  registrou `UAC: APROVADO remoto do celular (programa='Windows PowerShell')`
  às 22:38:49 e, às 22:53:54, `UAC: app pediu APROVAR (ok=True code=)` com o
  `mmc` elevado abrindo em seguida.
- **4.8 OK**: ao fechar/expirar o prompt, o app voltou ao espelho normal sem
  cartão preso (`tela normalizada` no log do servidor).
- **Pendentes em 2026-12-14**: 4.5 (segurar/toque curto < 1 s), 4.6 (expiração
  de 60 s), 4.7 (`rate_limited`), 4.9 (`Win+L`) e 4.10/4.11 (interruptor `uac`
  off e leitura forçada a falhar). Os itens 4.6 e 4.7 têm teste automatizado em
  `server/test_service.py` (`rate_limited`, expiração do token). A rodada de
  **2026-12-15** abaixo fechou 4.5, 4.6, 4.10 e 4.11.

Resultado em **2026-12-15** (build 2.5.1 do commit `fa364b9`, workflow
`49508931175`; `Poltergeist.exe` `91a5801feba0bea87e9aad5c722c185da640ffea86b63a6d084741a07096126e`,
`PoltergeistService.exe` `0bd5c06eb029cb2a09073a91f0ecc64581f02303d8ced5c6d1e733d12174550d`,
APK `07fcabe43af29c041ddc1b4673136e8d925265080bfa5ef0db5cabd5e431f9f1`;
serviço reinstalado com `--install`, `enabled`, `elevated`, `uac` e
`--set-idle 15`, manifesto regravado):

- **4.1 OK**: o cartão mostrou *Windows PowerShell*, 3 botões e
  `can_decide=true`; o serviço registrou
  `UAC: pedido lido pid=3500 programa='Windows PowerShell' ... decisao=True`.
- **4.2 OK**: tocar **Negar** fechou o prompt sem elevar e o log registrou
  `UAC: NEGADO remoto do celular (programa='Windows PowerShell' pid=3500)`.
- **4.3 OK**: segurar **Aprovar** por 1,6 s abriu a janela elevada e o log
  registrou `UAC: app pediu APROVAR (ok=True code=)`.
- **4.5 OK**: toque curto no **Aprovar** não decidiu nada — o cartão continuou
  aberto, o contador seguiu e nenhum `APROVADO` apareceu no log.
- **4.6 OK**: após 60 s o cartão trocou para `Expirou. Atualize se o PC ainda
  pedir.`, escondeu Negar/Aprovar e deixou só **Atualizar pedido**; o prompt do
  Windows continuou aberto.
- **4.8 OK**: ao fechar/expirar o prompt o app voltou ao espelho
  (`tela normalizada; video e controle remoto de volta`), sem cartão preso.
- **4.10 OK**: com `--set-uac off`, o mesmo pedido real não gerou cartão: o
  agente respondeu `not_uac`, o app mostrou só o espelho e o vídeo voltou.
- **4.11 OK**: depois de expirar e tocar **Atualizar pedido** com a leitura
  falhando, o cartão mostrou *Não foi possível ler este pedido no PC.* e
  `botoes do UAC nao reconhecidos ou pedido expirado`, sem escolher botão por
  conta própria (o espelho continuou).
- **4.7**: segue coberto pelo teste automatizado `rate_limited` em
  `server/test_service.py`; não repetido na tela.
- **4.9 (`Win+L`)**: não executado nesta rodada (exige bloquear a sessão com um
  UAC aberto e desbloquear depois).
- **Achado**: em três ocasiões o log mostrou
  `thread de captura H.264 nao encerrou a tempo` ao entrar/sair do desktop
  seguro; numa delas a sessão voltou com 0 fps até reiniciar o `Poltergeist.exe`.
  `prepare_h264_capture()` reaproveita a thread antiga se ela ainda parecer
  viva, então uma thread travada pode sobreviver. Candidato a watchdog.
  (Corrigido na 2.5.2; ver §9.2.)


### 9.1 Intermitência do cartão: causa e correção

Depois de reiniciar o app, o cartão deixou de aparecer em prompts seguidos.
Três defeitos distintos foram encontrados e corrigidos no código do servidor:

1. **Manifesto desatualizado (`bad_hash`)** — ao trocar o `Poltergeist.exe` sem
   reinstalar o serviço, o `manifest.json` continuou com o hash antigo e o
   broker recusou o cliente (`cliente recusado (bad_hash)`), devolvendo
   `erro 233` a cada tentativa de leitura do UAC. Instalar com
   `PoltergeistService.exe --install` regrava o manifesto junto com os dois
   binários.
2. **Aviso sem `uac_req`** — o pedido só era anexado quando o `snapshot()` do
   link já marcava `uac=True`. Na troca para o desktop seguro o link sobe
   depois da detecção, então o `INFO` saía com `uac=false`, sem `uac_req`, e o
   app ficava no banner sem cartão e sem motivo para pedir atualização. Agora o
   servidor pergunta ao agente sempre que existe link: ele é a autoridade sobre
   o `consent.exe` e responde `not_uac` fora de um UAC.
3. **Leitura bloqueante** — a leitura por UI Automation pode demorar; ela
   segurava o mesmo lock do `CAPTURE` e travava o loop do vídeo por até 8 s
   (`recv_message(timeout_ms=8000)`), então o aviso com os detalhes nunca saía
   e o espelho congelava no último quadro. Agora a leitura tem limite de 2 s e,
   se estourar, o cartão é enviado em segundo plano (`MSG_UAC` `info` e um
   `INFO` com `uac_req`).

Depois das correções o log do serviço voltou a mostrar
`desktop seguro: name=Winlogon uac=True` seguido da decisão remota
(`UAC: app pediu APROVAR (ok=True code=)`), e o `bad_hash` não reapareceu.

**Observação para o roteiro manual**: nesta máquina de ensaio, prompts abertos
por `Start-Process -Verb RunAs` a partir do shell de automação se fecham
sozinhos em ~10 s (o `Start-Process` devolve "operação cancelada"). Isso é do
ambiente, não do app; para os itens pendentes use o teclado/mouse no PC.

### 9.2 Congelamento em 0 fps depois do UAC: causa e correção (2.5.2)

Na validação da 2.5.2 o ciclo de UAC negado voltou a ~43 fps, mas o seguinte
(`[07:44:09] tela protegida` / `[07:46:11] tela normalizada`) ficou sem nenhum
`video H.264` e o app preso em "Reconectando… (10/10)", com sockets em
`CloseWait` na porta 8765. O padrão já tinha aparecido na 2.5.0/2.5.1. O
`Poltergeist.exe` estava elevado, então não foi possível obter pilha do
processo; a correção foi estrutural, atacando todos os pontos que podiam prender
o loop:

- **Captura nativa fora da tela segura**: a thread `pg-captura-h264` e o pool
  não tocam em `dxcam`/`mss` enquanto a área de entrada é segura (aviso do
  monitor de proteção e sonda própria de 0,25 s na thread de captura). Ao
  voltar, a própria thread solta a câmera e reabre o duplicador da área normal;
  `dxcam`/GDI presos na troca de desktop deixam de congelar o vídeo.
- **Encoders separados**: captura (pool) e encode H.264 (`_enc_pool`) têm
  executores próprios; um driver QSV travado não segura mais o JPEG nem a
  captura. Três timeouts de encode seguidos (2 s cada) derrubam para JPEG.
- **Nenhum lock/I/O no event loop**: `snapshot()`, `caps()`, `video_active()` e
  `input_allowed()` do `SecureManager` leem sem lock; `installed()` consulta o
  SCM em thread; `refresh_caps()` e `monitors()`/`invalidate_video()` rodam em
  thread com limite; `_screen_payload` usa capacidades em cache.
- **Watchdog (`server/stallwatch.py`)**: uma thread vigia o sinal de vida do
  loop (0,5 s) e da captura; se algo parar por mais de 4 s, despeja a pilha de
  todas as threads no log (`vigia: loop/captura parado…`) e reinicia a thread de
  captura em uma geração nova.
- **Gerações na thread de captura**: cada reinício sobe `_feeder_gen`; uma
  thread antiga presa em chamada nativa não publica quadros nem fecha a
  câmera/mss da geração atual. Se a thread não encerra em 3 s, os objetos são
  abandonados em vez de reaproveitados.
- **Caminho H.264 morto removido**: `Grabber.capture_h264`/`_capture_h264`
  (captura + encode no mesmo worker) não era mais usado e reforçava o acoplamento
  antigo.

Cobertura: `server/test_pipeline.py` (itens 5–7: pausa/retomada da tela segura,
vigia/geração nova, câmera exclusiva da thread H.264) além dos testes de
serviço/qualidade/pareamento/arquivos/clipe/áudio/macro/MagicDNS.

#### Validação na 2.5.2 (Moto G86 via ADB, PC real, 2026-12-15)

Binários do ensaio `49536611618` (`Poltergeist.exe` `26613f05…`,
`PoltergeistService.exe` `73e28fb3…`; APK `e29a5ef9…`, `versionCode` 23 /
`2.5.2`), instalados por cima com o serviço em `enabled/elevated/uac` on e
`idle_minutes=15`. Quatro ciclos seguidos de UAC com o app conectado:

| Ciclo | Ação | Log do servidor | Vídeo depois |
|---|---|---|---|
| 1 | **Negar** | `09:17:24 UAC: app pediu NEGAR` → `09:17:25 tela normalizada` | `video retomou apos 1.0s parado` (DXGI, 21–25 fps) |
| 2 | **Aprovar** (segurar 1,5 s) | `09:17:53 UAC: app pediu APROVAR` → `09:17:55 tela normalizada` | `video retomou apos 1.2s parado` (GDI → DXGI recuperado, 43 fps) |
| 3 | **Negar** | `09:19:13 NEGAR` → `09:19:14 tela normalizada` | `video retomou apos 1.3s parado` (DXGI, 19–25 fps) |
| 4 | **Aprovar** | `09:19:36 APROVAR` → `09:19:37 tela normalizada` | `video retomou apos 1.3s parado` (DXGI, 20–25 fps) |

Em nenhum ciclo o vídeo ficou em 0 fps, o app não caiu para "Reconectando…" e a
sessão H.264 continuou na mesma conexão. Nos ciclos 2 e 4 o log mostrou
`thread de captura H.264 nao encerrou a tempo` ao entrar no UAC (uma chamada
`dxcam` presa na troca de desktop): a geração antiga foi abandonada, uma nova
assumiu e o vídeo voltou em ~1,3 s, exatamente o caso que antes exigia
reiniciar o `Poltergeist.exe`. O erro transitório de GDI (`BitBlt`, chave de
procurar) durante o retorno foi tratado sem derrubar a conexão.


