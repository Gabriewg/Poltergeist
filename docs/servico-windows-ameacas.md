# Serviço do Windows: modelo de ameaças (STRIDE)

Documento companheiro de [`servico-windows.md`](servico-windows.md). Assume as
decisões **D1** (controlar UAC, inclusive clicar), **D2** (broker `SYSTEM`
mínimo + servidor sem privilégio) e **D4** (sem tela de login/bloqueio e sem
pré-login).

## 1. Método

- **STRIDE** por elemento e por fronteira de confiança.
- Severidade: **Crítica** (compromete o PC inteiro), **Alta** (eleva
  privilégio/expõe segredo), **Média** (nega serviço/quebra isolamento),
  **Baixa** (impacto limitado).
- Cada ameaça tem mitigação e **risco residual**; riscos aceitos são explícitos.

## 2. Ativos

| Ativo | Por que importa |
|---|---|
| Controle do PC | mouse/teclado/tela; já é o ativo central do projeto |
| **Decisão do UAC** | aprovar elevação = executar código como administrador |
| Conteúdo do UAC | nome do programa, editor e detalhes que podem ser sensíveis |
| Token `SYSTEM` do agente | privilégio máximo local |
| Binários do serviço | substituição = persistência privilegiada |
| Log de auditoria | detecção e responsabilização |
| Pipe do broker | canal de comando privilegiado |

> A senha do Windows **não** é um ativo deste recurso: a tela de login/bloqueio
> nunca é capturada (D4 + invariante I6).

## 3. Fronteiras de confiança

```
[celular] ──rede não confiável──▶ [Poltergeist.exe: usuário] ──pipe local──▶
[broker: SYSTEM, sessão 0] ──token SYSTEM/sessão 1──▶ [agente privilegiado]
                                                          │
                                                          ▼
                                              [desktop de UAC/Winlogon]
```

Fronteiras novas: **usuário → broker**, **sessão 0 → sessão 1**, **agente →
desktop de UAC** e **instalador → binários do serviço**.

## 4. Premissas

- A conta do usuário e o aparelho pareado são confiáveis (como no
  `SECURITY.md`). Malware na mesma conta está **fora de escopo**.
- O PC não tem outro administrador hostil no momento do uso.
- O Windows e os binários do projeto não estão comprometidos.
- A sessão já está aberta; não há controle de login/bloqueio (D4).

## 5. Matriz STRIDE

| ID | Categoria | Ameaça | Vetor | Impacto | Mitigação | Residual |
|---|---|---|---|---|---|---|
| **S1** | Spoofing | Broker falso no pipe | Processo local cria `\\.\pipe\poltergeist-broker-v1` antes do serviço e recebe comandos/entrada | Alto (roubo de entrada e frames) | `FILE_FLAG_FIRST_PIPE_INSTANCE`; cliente valida PID, caminho em `%ProgramFiles%` e hash do servidor | Baixo |
| **S2** | Spoofing | Cliente falso do pipe | Outro processo/usuário se passa pelo servidor | **Crítico** (entrada no UAC) | ACL por SID; validação de PID, SID, sessão, caminho e hash; `PIPE_REJECT_REMOTE_CLIENTS` | Médio (malware na mesma conta) |
| **S3** | Spoofing | Agente falso na sessão | Processo malicioso se passa pelo agente | Alto | Serviço cria o agente e mantém o handle; nome/pipe com nonce por boot; valida PID/hash | Baixo |
| **T1** | Tampering | Injeção/alteração de mensagens no pipe | Processo local com acesso ao pipe | Alto | ACL restrita; enquadramento com tamanho; schema fechado; sem caminhos/comandos; limites | Médio (mesma conta) |
| **T2** | Tampering | Substituição dos binários do serviço | Escrita em `%ProgramFiles%` sem admin | **Crítico** (persistência SYSTEM) | ACL admin-only; manifesto de hash; assinatura Authenticode quando houver; instalação eleva | Baixo |
| **T3** | Tampering | Alteração do log de auditoria | Processo do usuário | Médio (apaga rastro) | `%ProgramData%` com ACL só SYSTEM/Administradores; anexação; integridade por hash encadeado (opcional) | Baixo |
| **R1** | Repudiation | Negar uso do modo privilegiado | Usuário/aparelho | Médio | Log com sessão, PID, desktop e horário; correlação com o log do servidor | Baixo |
| **I1** | Information disclosure | Frames do UAC vazam | Rede, app comprometido, log em disco | Média (nome do programa/editor) | Só trafega dentro do TLS já autenticado; nunca gravar em disco; buffers zerados; sem cache | Baixo |
| **I2** | Information disclosure | Segredos do usuário lidos pelo serviço | Broker lê perfil do usuário | Alto | Invariante I5: broker não lê `pin.txt`/`key.pem`/`devices.json`; código restrito ao pipe | Baixo |
| **I3** | Information disclosure | Vazamento entre sessões na troca de usuário | Handles antigos do agente | **Crítico** (um usuário vê/controla o outro) | Fechar handles e encerrar agente na troca; validar `ProcessIdToSessionId`; testar com dois usuários | Baixo |
| **I4** | Information disclosure | Tela de bloqueio/login exibida por engano | Gate falho do `consent.exe` | Alta (senha exposta) | **I6**: só anexa se o primeiro plano for `consent.exe`; `LogonUI.exe` ⇒ `uac:false` e fecha handles; teste negativo com `Win+L` | Baixo |
| **DOS1** | Denial of service | Inundação do pipe/frames | Cliente local | Médio (trava a UI) | Fila de 1 quadro; descarte; timeouts; um cliente por vez; limites de mensagem | Baixo |
| **DOS2** | Denial of service | Agente ou serviço derrubado | Usuário/AV | Médio | Watchdog; reinício com backoff; app mostra “modo privilegiado indisponível” | Baixo |
| **E1** | Elevation of privilege | Clique remoto no UAC | Celular pareado | **Crítico** (por design, D1) | Interruptor separado default off, só no PC; banner; log; desligar na hora | **Aceito** (celular comprometido eleva) |
| **E2** | Elevation of privilege | Entrada no UAC sem autorização | Falha de ACL/identidade/gate | **Crítico** | S2 + modo opt-in; agente só com cliente autenticado; gate do `consent.exe`; kill switch | Médio (mesma conta) |
| **E3** | Elevation of privilege | Falha no servidor de rede vira SYSTEM | Rodar servidor como SYSTEM | **Crítico** | Invariantes I1/I2: rede separada do privilégio; revisão obrigatória | Baixo |
| **E4** | Elevation of privilege | Uso do broker por processo do mesmo usuário | Malware local chama o pipe | Alto (ganha UAC) | Fora de escopo por premissa (mesma conta), mas: validação de imagem/hash, auditoria e expiração | **Aceito** (documentado) |

## 6. Análises especiais

### 6.1 UAC (E1) — decisão explícita

O UAC existe para impedir que um processo não elevado eleve outro sem
consentimento. Ao permitir clicar “Sim” remotamente, o consentimento passa a
ser do **aparelho**, não de alguém fisicamente no PC. Isso é aceito por D1, mas
exige:

1. interruptor **“Permitir aprovar UAC”** separado, default **off**;
2. ativação apenas no PC (UI física), nunca pelo app;
3. banner vermelho permanente no app enquanto ativo;
4. log de cada bloco de entrada no desktop de UAC;
5. volta imediata ao modo somente-leitura ao desligar;
6. aviso no `SECURITY.md` de que o celular passa a poder elevar o PC.

Se qualquer item faltar, a Fase 3 **não** deve ser liberada.

**Estado:** os seis controles estão implementados (interruptor separado,
`--set-uac` só no PC, banner vermelho, auditoria no agente, recusa imediata ao
desligar e aviso no `SECURITY.md`). A liberação continua condicionada à
validação manual dos itens 3.1–3.14 do
[`servico-windows-validacao.md`](servico-windows-validacao.md).

### 6.2 Gate do `consent.exe` (I4/I6)

O desktop seguro é compartilhado por UAC (`consent.exe`) e bloqueio/login
(`LogonUI.exe`). Para nunca transmitir a senha:

- o agente anexa ao desktop de entrada apenas para **inspecionar** o primeiro
  plano;
- se o processo for `consent.exe`, pode capturar/injetar (respeitando o
  interruptor);
- se for `LogonUI.exe` ou qualquer outro, responde `uac:false` e **fecha os
  handles imediatamente**;
- na dúvida (processo não identificado, erro de API), **recusa** (fail closed);
- teste obrigatório: `Win+L` com o serviço ligado **não** pode mostrar a tela
  de bloqueio.

### 6.3 Isolamento de sessão (I3)

O agente roda na sessão ativa. Em troca de usuário/RDP, handles de desktop,
janelas e threads antigas precisam ser descartados **antes** de mirar a nova
sessão. Teste obrigatório com dois usuários: o segundo não pode ver nem
controlar a sessão do primeiro.

### 6.4 Cadeia de suprimentos (T2)

O serviço é um alvo de persistência. Mitigações: pasta admin-only, manifesto
de hash, verificação na instalação/atualização, assinatura Authenticode quando
houver certificado e release com SHA-256 publicado. O instalador copia o
binário para `%ProgramFiles%\Poltergeist`, grava `manifest.json` e aplica DACL
protegida; a pasta de dados (`%ProgramData%\Poltergeist`) recusa dono
inesperado e só é criada/ajustada com elevação.

## 7. Riscos aceitos

| Risco | Justificativa | Condição |
|---|---|---|
| Celular comprometido pode aprovar UAC e elevar programas | D1: é o objetivo do recurso | Interruptores explícitos, banner e log |
| Malware na mesma conta pode dirigir o broker | Já está fora do escopo do `SECURITY.md`; a conta é confiável | Auditoria e expiração do modo |
| Conteúdo do UAC visível no app | Necessário para decidir | TLS, sem disco, aviso claro |
| Sem assinatura Authenticode na v1 | Custo de certificado | Hash + pasta admin-only; assinatura depois |

## 8. Critérios para bloquear a release

Não publicar se qualquer item abaixo falhar:

- [ ] Nenhuma porta TCP/UDP nova com o serviço instalado.
- [ ] Outro usuário/sessão recebe `ACCESS_DENIED` no pipe.
- [ ] Cliente/servidor do pipe validam imagem + hash.
- [ ] Troca de usuário não vaza handles entre sessões.
- [ ] **`Win+L` não transmite a tela de bloqueio** (gate do `consent.exe`).
- [ ] UAC só é clicável com o interruptor dedicado ligado.
- [ ] Desligar/parar o serviço corta o privilégio na hora.
- [ ] App/servidor antigos não quebram (feature off = 2.3.2).
- [ ] Nenhum segredo (`pin.txt`, `key.pem`, `devices.json`) é lido pelo broker.
- [ ] Log de auditoria gravado com ACL restrita.
- [ ] Rollback (desinstalar) testado.
