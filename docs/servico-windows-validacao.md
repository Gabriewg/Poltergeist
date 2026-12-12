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
| 3.1 | Ligar “Permitir aprovar UAC” no PC | Confirmação explícita; banner vermelho no app; log |
| 3.2 | UAC com “Permitir aprovar UAC” **off** | Visível, **não clicável**; banner “somente leitura” |
| 3.3 | UAC com o interruptor **on** | Clique em “Não” funciona; clique em “Sim” eleva |
| 3.4 | Desligar o interruptor no meio | Clique para de funcionar na hora |
| 3.5 | `Win+L` com o serviço ligado | **Nada** é transmitido; comportamento 2.3.2 |
| 3.6 | Ctrl+Alt+Del na VM | Sem captura/entrada privilegiada (fora de escopo) |
| 3.7 | Parar o serviço pelo `services.msc` | App mostra modo indisponível; nada privilegiado |
| 3.8 | Matar o app | Agente encerra a sessão de captura; sem entrada órfã |
| 3.9 | Deixar o modo ocioso além do limite (se houver) | Expira e volta a somente leitura |
| 3.10 | Substituir o `Poltergeist.exe` por outro binário | Broker recusa (hash/imagem) |
| 3.11 | Substituir o binário do serviço sem admin | Negado pelo Windows |
| 3.12 | Log de auditoria | Sessão, PID, desktop, `uac:true` e horários registrados |
| 3.13 | Rollback: desinstalar e reiniciar | Comportamento 2.3.2; dados intactos |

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
