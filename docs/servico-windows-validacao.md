# Serviço do Windows: checklist de validação

Roteiro manual para as fases 1–4 do [`servico-windows.md`](servico-windows.md).
Não roda no GitHub Actions (exige administrador, sessão interativa e reinício);
o CI cobre só os testes unitários.

## 0. Preparação

- [ ] VM Windows 10/11 (não use o PC principal).
- [ ] Dois usuários locais: **A** (admin) e **B** (padrão), ambos com senha.
- [ ] Snapshot limpo antes de instalar.
- [ ] Celular pareado com o servidor da VM.
- [ ] `netstat -ano` (ou `Get-NetTCPConnection`) salvo como baseline.
- [ ] Anotar versão do serviço, do servidor e do app.

## 1. Instalação e features desligadas (Fase 1)

| # | Passo | Esperado |
|---|---|---|
| 1.1 | Instalar o serviço pela UI (UAC) | Serviço `Poltergeist` existe, `auto`/atrasado |
| 1.2 | `Get-Service` e `sc qc` | Estado `Running`, binário em `%ProgramFiles%` |
| 1.3 | `netstat` comparado ao baseline | **Nenhuma** porta TCP/UDP nova |
| 1.4 | Usar o app normalmente | Vídeo, arquivos, clipboard e pareamento iguais ao 2.3.2 |
| 1.5 | Ver o log do serviço | Instalação e início registrados, sem segredos |
| 1.6 | Conectar ao pipe como usuário **B** | `ACCESS_DENIED` |
| 1.7 | Desinstalar | Serviço e binários removidos; dados do usuário intactos |

## 2. Captura da tela segura (Fase 2)

| # | Passo | Esperado |
|---|---|---|
| 2.1 | Habilitar “Controlar tela de bloqueio/login” no PC | Agente sobe; log registra |
| 2.2 | `Win+L` e abrir o app | Tela de bloqueio **visível**, nítida |
| 2.3 | Desbloquear pelo app | Entrada funciona (Fase 3) ou somente leitura (Fase 2) |
| 2.4 | Voltar ao desktop | Vídeo normal sem reconectar; sem banner preso |
| 2.5 | Abrir UAC (ex.: `mmc`) | UAC visível; banner de modo privilegiado |
| 2.6 | Trocar para o usuário **B** | Sessão de **A** não vaza; agente re-targeta; logs |
| 2.7 | Voltar para **A** | Captura/entrada voltam à sessão correta |
| 2.8 | Desligar o interruptor | Agente encerra; banner some; comportamento 2.3.2 |

## 3. Entrada em tela segura e janelas elevadas (Fase 3)

| # | Passo | Esperado |
|---|---|---|
| 3.1 | Bloquear e digitar a senha pelo app | Desbloqueia |
| 3.2 | Abrir `cmd` como administrador | Janela elevada **controlável** |
| 3.3 | Clicar/digitar em app normal | Sem duplicação e sem atraso extra |
| 3.4 | UAC com “Permitir aprovar UAC” **off** | Visível, **não clicável**; banner “somente leitura” |
| 3.5 | UAC com o interruptor **on** | Clique em “Não” funciona; clique em “Sim” eleva |
| 3.6 | Desligar o interruptor no meio | Clique para de funcionar na hora |
| 3.7 | Parar o serviço pelo `services.msc` | App mostra modo indisponível; nada privilegiado |
| 3.8 | Matar o app | Agente encerra a sessão de captura; sem entrada órfã |
| 3.9 | Log de auditoria | Sessão, PID, desktop e horários registrados |

## 4. Pré-login e hardening (Fase 4)

| # | Passo | Esperado |
|---|---|---|
| 4.1 | Reiniciar a VM sem ninguém logado | Tela de login visível no app |
| 4.2 | Logar como **A** pelo app | Login conclui |
| 4.3 | Reiniciar e logar como **B** | Sem vazamento entre contas |
| 4.4 | Deixar o modo ocioso além do limite | Expira e volta a somente leitura |
| 4.5 | Substituir o `Poltergeist.exe` por outro binário | Broker recusa (hash/imagem) |
| 4.6 | Substituir o binário do serviço sem admin | Negado pelo Windows |
| 4.7 | Rodar antivírus/EDR | Sem alerta falso bloqueante (ou documentar) |
| 4.8 | Rollback: desinstalar e reiniciar | Comportamento 2.3.2; dados intactos |

## 5. Testes negativos (obrigatórios)

- [ ] Processo de outro SID/sessão no pipe → `ACCESS_DENIED`.
- [ ] Cliente com caminho fora de `%ProgramFiles%` → recusado.
- [ ] Cliente com hash divergente → recusado.
- [ ] `HELLO` inválido/versão errada → `ERROR` + fechamento ≤ 5 s.
- [ ] Mensagem acima de 64 KiB / frame acima de 8 MiB → rejeitada.
- [ ] Tipo de mensagem desconhecido → `ERROR`, sem crash.
- [ ] Flood de `CAPTURE`/`INPUT` → descarte, sem travar a UI.
- [ ] Serviço instalado com flag off → nenhum frame/entrada privilegiada.
- [ ] `netstat` após todas as fases → nenhuma porta nova.
- [ ] App antigo + servidor novo → banner informativo, sem quebra.
- [ ] App novo + servidor antigo → seção do serviço desabilitada.

## 6. Evidências a guardar

- [ ] Saída de `sc qc`, `Get-Service` e `netstat` antes/depois.
- [ ] Trechos do `service.log` (sem dados sensíveis).
- [ ] Capturas de tela do app nos cenários 2.2, 3.4/3.5 e 4.1.
- [ ] Hashes dos binários instalados.
- [ ] Resultado dos testes negativos.

## 7. Critério de aprovação

Todas as linhas das seções 1–5 marcadas, nenhuma falha aberta de severidade
**Alta** ou **Crítica**, e o parecer de segurança registrado no PR da fase.
