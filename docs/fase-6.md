# Fase 6 — Latência e fluidez

Branch: `fase-6-latencia`  
Base: `2.5.5`  
Objetivo: mais FPS estáveis, menos latência percebida e uso confortável fora de casa.

Cada item concluído é registrado aqui com o que mudou, como foi testado e o que
ficou pendente. O roadmap oficial só é atualizado no `README.md` ao final da fase.

## Andamento

### 6.9 Manter o PC acordado + apagar monitor — concluído

- **Servidor**
  - Novo módulo `server/power.py`:
    - `keep_awake()` / `allow_sleep()` com contador de sessões e thread própria
      (`SetThreadExecutionState` com `ES_CONTINUOUS | ES_SYSTEM_REQUIRED |
      ES_DISPLAY_REQUIRED`, renovado a cada 30 s). Enquanto houver ao menos uma
      sessão autenticada, o Windows não suspende nem apaga o monitor por
      inatividade local.
    - `monitor_off()` / `monitor_on()` usando `WM_SYSCOMMAND` +
      `SC_MONITORPOWER` (`2` / `-1`) em `HWND_BROADCAST`.
  - `server.py`:
    - `handle_client` chama `power.keep_awake()` ao iniciar a sessão e
      `power.allow_sleep()` no `finally` (com flag para casar mesmo em erro no
      meio da abertura).
    - Novo comando de entrada `{"t":"display","off":true|false}` (autenticado,
      mesma conexão TLS/HELLO) que apaga/acende o monitor e responde por
      `MSG_INFO` não fatal (`{"t":"display","off":...,"ok":...}`).
- **App Android**
  - `RemoteClient.setDisplay(off)` envia o comando.
  - Menu "mais" ganhou a opção **Apagar tela do PC** / **Acender tela do PC**
    (`displayBtn`), com estado local resetado ao desconectar.
- **Testes**
  - `server/test_power.py` cobre contador de sessões, soltura da suspensão,
    release extra e mapeamento apagar/acender sem tocar no monitor real.
  - `:app:compileDebugKotlin` passou.
- **Observação**
  - `keep_awake` vale para toda sessão autenticada; não há interruptor para
    desligar. Se virar incômodo (ex.: PC de sala), transformar em opção do app
    ou argumento do servidor.

### 6.6 Cursor independente do vídeo — pendente

### 6.5 Entrada coalescida — pendente

### 6.10 Reconexão instantânea — pendente

### 6.7 HUD de diagnóstico — pendente

### 6.1 Perfil "Latência mínima" — pendente

### 6.2 CBR/VBV + intra-refresh — pendente

### 6.3 HEVC opcional — pendente

### 6.4 Conversão de cor mais rápida — pendente

### 6.8 Vazão medida + escada de resolução — pendente
