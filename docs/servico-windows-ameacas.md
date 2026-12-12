# Serviço do Windows: modelo de ameaças (STRIDE)

Documento companheiro de [`servico-windows.md`](servico-windows.md). Ele assume
as decisões **D1** (controlar UAC, inclusive clicar), **D2** (broker `SYSTEM`
mínimo + servidor sem privilégio) e a arquitetura ali descrita.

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
| **Credenciais digitadas na tela de login** | senha do Windows em texto claro na captura |
| Token `SYSTEM` do agente | privilégio máximo local |
| Binários do serviço | substituição = persistência privilegiada |
| Log de auditoria | detecção e responsabilização |
| Pipe do broker | canal de comando privilegiado |

## 3. Fronteiras de confiança

```
[celular] ──rede não confiável──▶ [Poltergeist.exe: usuário] ──pipe local──▶
[broker: SYSTEM, sessão 0] ──token SYSTEM/sessão 1──▶ [agente privilegiado]
                                                          │
                                                          ▼
                                                  [desktop seguro/Winlogon]
```

Fronteiras novas: **usuário → broker**, **sessão 0 → sessão 1**, **agente →
desktop seguro** e **instalador → binários do serviço**.

## 4. Premissas

- A conta do usuário e o aparelho pareado são confiáveis (como no
  `SECURITY.md`). Malware na mesma conta está **fora de escopo**.
- O PC não tem outro administrador hostil no momento do uso.
- O Windows e os binários do projeto não estão comprometidos.

## 5. Matriz STRIDE

| ID | Categoria | Ameaça | Vetor | Impacto | Mitigação | Residual |
|---|---|---|---|---|---|---|
| **S1** | Spoofing | Broker falso no pipe | Processo local cria `\\.\pipe\poltergeist-broker-v1` antes do serviço e recebe comandos/entrada | Alto (roubo de entrada e frames) | `FILE_FLAG_FIRST_PIPE_INSTANCE`; cliente valida PID, caminho em `%ProgramFiles%` e hash do servidor | Baixo |
| **S2** | Spoofing | Cliente falso do pipe | Outro processo/usuário se passa pelo servidor | **Crítico** (entrada em Winlogon/UAC) | ACL por SID; validação de PID, SID, sessão, caminho e hash; `PIPE_REJECT_REMOTE_CLIENTS` | Médio (malware na mesma conta) |
| **S3** | Spoofing | Agente falso na sessão | Processo malicioso se passa pelo agente | Alto | Serviço cria o agente e mantém o handle; nome/pipe com nonce por boot; valida PID/hash | Baixo |
| **T1** | Tampering | Injeção/alteração de mensagens no pipe | Processo local com acesso ao pipe | Alto | ACL restrita; enquadramento com tamanho; schema fechado; sem caminhos/comandos; limites | Médio (mesma conta) |
| **T2** | Tampering | Substituição dos binários do serviço | Escrita em `%ProgramFiles%` sem admin | **Crítico** (persistência SYSTEM) | ACL admin-only; manifesto de hash; assinatura Authenticode quando houver; instalação eleva | Baixo |
| **T3** | Tampering | Alteração do log de auditoria | Processo do usuário | Médio (apaga rastro) | `%ProgramData%` com ACL só SYSTEM/Administradores; anexação; integridade por hash encadeado (opcional) | Baixo |
| **R1** | Repudiation | Negar uso do modo privilegiado | Usuário/aparelho | Médio | Log com sessão, PID, desktop e horário; correlação com o log do servidor | Baixo |
| **I1** | Information disclosure | Frames da tela de login (senha) vazam | Rede, app comprometido, log em disco | **Alta** | Só trafega dentro do TLS já autenticado; nunca gravar em disco; buffers zerados; sem cache; aviso no app | Médio (celular comprometido) |
| **I2** | Information disclosure | Segredos do usuário lidos pelo serviço | Broker lê perfil do usuário | Alto | Invariante I5 do projeto: broker não lê `pin.txt`/`key.pem`/`devices.json`; código restrito ao pipe | Baixo |
| **I3** | Information disclosure | Vazamento entre sessões na troca de usuário | Handles antigos do agente | **Crítico** (um usuário vê/controla o outro) | Fechar handles e encerrar agente na troca; validar `ProcessIdToSessionId`; testar com dois usuários | Baixo |
| **DOS1** | Denial of service | Inundação do pipe/frames | Cliente local | Médio (trava a UI) | Fila de 1 quadro; descarte; timeouts; um cliente por vez; limites de mensagem | Baixo |
| **DOS2** | Denial of service | Agente ou serviço derrubado | Usuário/AV | Médio | Watchdog; reinício com backoff; app mostra “modo privilegiado indisponível” | Baixo |
| **E1** | Elevation of privilege | Clique remoto no UAC | Celular pareado | **Crítico** (por design, D1) | Interruptor separado default off, só no PC; banner; log; desligar na hora | **Aceito** (celular comprometido eleva) |
| **E2** | Elevation of privilege | Entrada em Winlogon sem autorização | Falha de ACL/identidade | **Crítico** | S2 + modo opt-in; agente só com cliente autenticado; kill switch | Médio (mesma conta) |
| **E3** | Elevation of privilege | Falha no servidor de rede vira SYSTEM | Rodar servidor como SYSTEM | **Crítico** | Invariantes I1/I2 do projeto: rede separada do privilégio; revisão obrigatória | Baixo |
| **E4** | Elevation of privilege | Uso do broker por processo do mesmo usuário | Malware local chama o pipe | Alto (ganha UAC) | Fora de escopo por premissa (mesma conta), mas: validação de imagem/hash, auditoria e modo expira | **Aceito** (documentado) |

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

Se qualquer item faltar, a Fase 4 **não** deve ser liberada.

### 6.2 Credenciais na tela de login (I1)

A captura da tela de login mostra a senha do Windows sendo digitada. Controles:

- o frame só sai pelo TLS já autenticado (PIN/aparelho);
- nada de `pair.png`, screenshot automático ou log de conteúdo;
- buffers de frame zerados após o envio;
- o app não deve permitir gravar/print da tela segura (quando possível);
- o usuário é avisado de que o celular passa a valer como a senha do PC.

### 6.3 Isolamento de sessão (I3)

O agente roda na sessão ativa. Em troca de usuário/RDP, handles de desktop,
janelas e threads antigas precisam ser descartados **antes** de mirar a nova
sessão. Teste obrigatório com dois usuários: o segundo não pode ver nem
controlar a sessão do primeiro.

### 6.4 Cadeia de suprimentos (T2)

O serviço é um alvo de persistência. Mitigações: pasta admin-only, manifesto
de hash, verificação na instalação/atualização, assinatura Authenticode quando
houver certificado e release com SHA-256 publicado.

### 6.5 Pré-login (Modo B)

Antes do logon não há token de usuário. Um servidor de rede iniciado pelo
serviço herda necessariamente parte do contexto do sistema, o que enfraquece o
invariante I2 (rede sem privilégio). Controles mínimos:

- token dedicado, de baixa integridade, com o menor conjunto de SIDs e
  privilégios possível, construído e testado explicitamente;
- o servidor pré-login **não** pode abrir `Winlogon` nem `OpenInputDesktop` da
  tela segura (teste negativo obrigatório);
- dados em `%ProgramData%\Poltergeist` com ACL dedicada;
- revisão de segurança separada e aprovação explícita antes da Fase 4.

Se não for possível provar o isolamento, o Modo B fica fora da release.

## 7. Riscos aceitos

| Risco | Justificativa | Condição |
|---|---|---|
| Celular comprometido pode aprovar UAC e desbloquear o PC | D1: é o objetivo do recurso | Interruptores explícitos, banner e log |
| Malware na mesma conta pode dirigir o broker | Já está fora do escopo do `SECURITY.md`; a conta é confiável | Auditoria e expiração do modo |
| Tela de login é capturada | Necessário para login remoto | TLS, sem disco, aviso claro |
| Sem assinatura Authenticode na v1 | Custo de certificado | Hash + pasta admin-only; assinatura depois |

## 8. Critérios para bloquear a release

Não publicar se qualquer item abaixo falhar:

- [ ] Nenhuma porta TCP/UDP nova com o serviço instalado.
- [ ] Outro usuário/sessão recebe `ACCESS_DENIED` no pipe.
- [ ] Cliente/servidor do pipe validam imagem + hash.
- [ ] Troca de usuário não vaza handles entre sessões.
- [ ] UAC só é clicável com o interruptor dedicado ligado.
- [ ] Desligar/parar o serviço corta o privilégio na hora.
- [ ] App/servidor antigos não quebram (feature off = 2.3.2).
- [ ] Nenhum segredo (`pin.txt`, `key.pem`, `devices.json`) é lido pelo broker.
- [ ] Servidor pré-login (Modo B) não abre a tela segura.
- [ ] Log de auditoria gravado com ACL restrita.
- [ ] Rollback (desinstalar) testado.
