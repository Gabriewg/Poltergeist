/* SPDX-License-Identifier: AGPL-3.0-or-later */
/* Cliente web do Poltergeist: fala o mesmo protocolo binario do app Android
 * dentro de um WebSocket TLS. So' usa JPEG (0x01), entao funciona em qualquer
 * navegador com Canvas sem depender de H.264/MediaCodec. */
(() => {
  "use strict";

  const TYPE_VIDEO = 0x01;
  const TYPE_SCREEN = 0x02;
  const TYPE_CURSOR = 0x03;
  const TYPE_HELLO = 0x10;
  const TYPE_INPUT = 0x11;
  const TYPE_INFO = 0x12;
  const TYPE_PING = 0x13;
  const TYPE_PONG = 0x14;
  const TYPE_CHALLENGE = 0x15;
  const TYPE_CLIP = 0x1a;
  const TYPE_AUDIO = 0x1c;
  const TYPE_AUDIO_CFG = 0x1d;
  const TYPE_STATS = 0x1e;

  const MAX_MESSAGE = 16 * 1024 * 1024;
  const MAX_CLIP_BYTES = 16 * 1024;
  const MACRO_MAX_STEPS = 24;
  const MOD_KEYS = new Set(["ctrl", "alt", "shift", "win"]);
  const STORAGE_MODE = "poltergeist.mode";
  const STORAGE_MACROS = "poltergeist.macros";
  const STORAGE_CLIP_AUTO = "poltergeist.clipAuto";
  const STORAGE_SENS = "poltergeist.sensitivity";
  const DEFAULT_SENS = 1.2;
  const AUDIO_FRAME_US = 20000;

  // Cabecalho OpusHead minimo (RFC 7845): 48 kHz, estereo, pre-skip 312.
  // O WebCodecs usa esse cabecalho para configurar o decoder Opus, igual ao
  // MediaCodec do app Android.
  const OPUS_HEAD = new Uint8Array([
    0x4f, 0x70, 0x75, 0x73, 0x48, 0x65, 0x61, 0x64,
    0x01, 0x02, 0x38, 0x01, 0x80, 0xbb, 0x00, 0x00,
    0x00, 0x00, 0x00,
  ]);
  const AUDIO_DECODER_CONFIG = {
    codec: "opus",
    sampleRate: 48000,
    numberOfChannels: 2,
    description: OPUS_HEAD,
  };

  const PRESETS = [
    { label: "Baixa", width: 960, quality: 55, fps: 30, bitrate: 2500000 },
    { label: "Média", width: 1280, quality: 65, fps: 30, bitrate: 4000000 },
    { label: "Alta", width: 1600, quality: 72, fps: 30, bitrate: 6000000 },
    { label: "Máxima", width: 1920, quality: 80, fps: 30, bitrate: 8000000 },
    { label: "Fluida 60", width: 1280, quality: 65, fps: 60, bitrate: 6000000 },
    { label: "60 exp.", width: 1600, quality: 72, fps: 60, bitrate: 10000000 },
    { label: "1080p60", width: 1920, quality: 80, fps: 60, bitrate: 12000000 },
  ];

  const PANEL_TITLES = {
    keys: "Teclas especiais",
    macros: "Macros",
    settings: "Ajustes",
  };

  const stage = document.getElementById("stage");
  const canvas = document.getElementById("screen");
  const ctx = canvas.getContext("2d");
  const cursorCanvas = document.getElementById("cursorLayer");
  const cursorCtx = cursorCanvas.getContext("2d");
  const overlay = document.getElementById("overlay");
  const statusMsg = document.getElementById("statusMsg");
  const errorMsg = document.getElementById("errorMsg");
  const connectForm = document.getElementById("connectForm");
  const connectBtn = document.getElementById("connectBtn");
  const pinInput = document.getElementById("pin");
  const devNameInput = document.getElementById("devName");
  const qualityInput = document.getElementById("quality");
  const fpsInput = document.getElementById("fps");
  const hud = document.getElementById("hud");
  const pcName = document.getElementById("pcName");
  const netStats = document.getElementById("netStats");
  const kbdBtn = document.getElementById("kbdBtn");
  const monBtn = document.getElementById("monBtn");
  const fsBtn = document.getElementById("fsBtn");
  const discBtn = document.getElementById("discBtn");
  const hiddenKbd = document.getElementById("hiddenKbd");
  const toastEl = document.getElementById("toast");
  const modeBtn = document.getElementById("modeBtn");
  const toolbar = document.getElementById("toolbar");
  const touchpadHint = document.getElementById("touchpadHint");
  const sheet = document.getElementById("sheet");
  const sheetScrim = document.getElementById("sheetScrim");
  const sheetTitle = document.getElementById("sheetTitle");
  const sheetClose = document.getElementById("sheetClose");
  const panels = Array.from(document.querySelectorAll(".panel"));
  const panelButtons = Array.from(document.querySelectorAll("#toolbar [data-panel]"));
  const modButtons = Array.from(document.querySelectorAll("[data-mod]"));
  const keyButtons = Array.from(document.querySelectorAll("[data-key]"));
  const keysBtn = document.getElementById("keysBtn");
  const macrosBtn = document.getElementById("macrosBtn");
  const settingsBtn = document.getElementById("settingsBtn");
  const macroListView = document.getElementById("macroListView");
  const macroList = document.getElementById("macroList");
  const macroEmpty = document.getElementById("macroEmpty");
  const macroNewBtn = document.getElementById("macroNewBtn");
  const macroForm = document.getElementById("macroForm");
  const macroName = document.getElementById("macroName");
  const macroSteps = document.getElementById("macroSteps");
  const macroError = document.getElementById("macroError");
  const macroCancelBtn = document.getElementById("macroCancelBtn");
  const presetGrid = document.getElementById("presetGrid");
  const latencyBtn = document.getElementById("latencyBtn");
  const displayBtn = document.getElementById("displayBtn");
  const sensRange = document.getElementById("sensRange");
  const sensValue = document.getElementById("sensValue");
  const clipText = document.getElementById("clipText");
  const clipPullBtn = document.getElementById("clipPullBtn");
  const clipCopyBtn = document.getElementById("clipCopyBtn");
  const clipSendBtn = document.getElementById("clipSendBtn");
  const clipAutoBtn = document.getElementById("clipAutoBtn");
  const clipStatus = document.getElementById("clipStatus");
  const audioBtn = document.getElementById("audioBtn");

  let ws = null;
  let live = false;
  let connecting = false;
  let fatalError = false;
  let rx = new Uint8Array(0);
  let challenge = null;
  let screenInfo = null;
  let monitorIndex = 1;
  let currentBitmap = null;
  let frameBusy = false;
  let pendingJpeg = null;
  let cursor = { x: 0.5, y: 0.5 };
  let pingTimer = null;
  let pingPending = null;
  let lastRtt = 0;
  let lastFps = 0;
  let approvalTimer = null;
  let toastTimer = null;
  let pendingMove = null;
  let moveRaf = 0;
  const heldButtons = new Set();
  let inputMode = "touch";
  let activePanel = null;
  let stickyMods = new Set();
  let macros = [];
  let editingMacro = -1;
  let activePreset = 1;
  let lowLatency = false;
  let displayOff = false;
  let clipAuto = false;
  let sensitivity = DEFAULT_SENS;
  let touchpad = null;
  let lastTouchpadTapAt = 0;
  let presetButtons = [];
  let audioSupportChecked = false;
  let audioBrowserOk = false;
  let audioOn = false;
  let audioStarting = false;
  let audioStartTimer = 0;
  let audioCtx = null;
  let audioDecoder = null;
  let audioNextTime = 0;
  let audioTimestamp = 0;
  let audioFailures = 0;
  const audioSources = new Set();

  // ------------------------------------------------------------ utilidades

  const clamp01 = (v) => Math.max(0, Math.min(1, v));
  const nowMs = () => Math.round(performance.now());

  function loadPref(key, fallback) {
    try {
      const value = localStorage.getItem(key);
      return value === null ? fallback : value;
    } catch (_) {
      return fallback;
    }
  }

  function savePref(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch (_) {}
  }

  function isEditableTarget(target) {
    if (!target) return false;
    return (
      target.tagName === "INPUT" ||
      target.tagName === "SELECT" ||
      target.tagName === "TEXTAREA"
    );
  }

  function showToast(text) {
    if (!text) return;
    toastEl.textContent = text;
    toastEl.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.add("hidden"), 3600);
  }

  function setStatus(text) {
    statusMsg.textContent = text;
  }

  function showError(text) {
    errorMsg.textContent = text || "";
  }

  function b64ToBytes(text) {
    const raw = atob(text);
    const out = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }

  function bytesToB64(bytes) {
    let raw = "";
    const step = 0x8000;
    for (let i = 0; i < bytes.length; i += step) {
      raw += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
    }
    return btoa(raw);
  }

  async function pinMac(pin, chal) {
    const enc = new TextEncoder();
    const salt = b64ToBytes(chal.salt);
    const nonce = b64ToBytes(chal.nonce);
    const iterations = Number(chal.iter) || 210000;
    const material = await crypto.subtle.importKey(
      "raw",
      enc.encode(pin),
      "PBKDF2",
      false,
      ["deriveBits"]
    );
    const bits = await crypto.subtle.deriveBits(
      { name: "PBKDF2", hash: "SHA-256", salt, iterations },
      material,
      256
    );
    const hmacKey = await crypto.subtle.importKey(
      "raw",
      bits,
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"]
    );
    const sig = await crypto.subtle.sign("HMAC", hmacKey, nonce);
    return bytesToB64(new Uint8Array(sig));
  }

  function sendBytes(bytes) {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(bytes);
  }

  function sendMessage(type, obj) {
    if (!live && type !== TYPE_HELLO && type !== TYPE_INPUT) return;
    const payload = new TextEncoder().encode(JSON.stringify(obj));
    const packet = new Uint8Array(5 + payload.length);
    const len = payload.length + 1;
    packet[0] = (len >>> 24) & 0xff;
    packet[1] = (len >>> 16) & 0xff;
    packet[2] = (len >>> 8) & 0xff;
    packet[3] = len & 0xff;
    packet[4] = type;
    packet.set(payload, 5);
    sendBytes(packet);
  }

  function sendInput(obj) {
    sendMessage(TYPE_INPUT, obj);
  }

  // ------------------------------------------------------------ layout

  function fitStage() {
    const w = canvas.width || 1280;
    const h = canvas.height || 720;
    const sw = stage.clientWidth || window.innerWidth;
    const sh = stage.clientHeight || window.innerHeight;
    const scale = Math.min(sw / w, sh / h);
    const dw = Math.max(1, Math.floor(w * scale));
    const dh = Math.max(1, Math.floor(h * scale));
    const left = Math.floor((sw - dw) / 2);
    const top = Math.floor((sh - dh) / 2);
    for (const el of [canvas, cursorCanvas]) {
      el.style.width = dw + "px";
      el.style.height = dh + "px";
      el.style.left = left + "px";
      el.style.top = top + "px";
    }
  }

  function drawCursor() {
    const w = cursorCanvas.width;
    const h = cursorCanvas.height;
    cursorCtx.clearRect(0, 0, w, h);
    if (!currentBitmap) return;
    const s = Math.max(1, Math.min(w, h) / 720);
    const px = clamp01(cursor.x) * w;
    const py = clamp01(cursor.y) * h;
    cursorCtx.save();
    cursorCtx.translate(px, py);
    cursorCtx.scale(s, s);
    cursorCtx.beginPath();
    cursorCtx.moveTo(0, 0);
    cursorCtx.lineTo(0, 19);
    cursorCtx.lineTo(5, 14.5);
    cursorCtx.lineTo(8.5, 22);
    cursorCtx.lineTo(11.5, 20.5);
    cursorCtx.lineTo(8, 13.5);
    cursorCtx.lineTo(14.5, 13.5);
    cursorCtx.closePath();
    cursorCtx.fillStyle = "#ffffff";
    cursorCtx.strokeStyle = "#000000";
    cursorCtx.lineWidth = 1.6;
    cursorCtx.lineJoin = "round";
    cursorCtx.fill();
    cursorCtx.stroke();
    cursorCtx.restore();
  }

  function resizeCanvases(w, h) {
    if (canvas.width === w && canvas.height === h) return;
    canvas.width = w;
    canvas.height = h;
    cursorCanvas.width = w;
    cursorCanvas.height = h;
    fitStage();
  }

  function drawBitmap(bitmap) {
    resizeCanvases(bitmap.width, bitmap.height);
    ctx.drawImage(bitmap, 0, 0);
    drawCursor();
  }

  function renderCursorOnly() {
    drawCursor();
  }

  function eventToNorm(ev) {
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return { x: 0.5, y: 0.5 };
    return {
      x: clamp01((ev.clientX - rect.left) / rect.width),
      y: clamp01((ev.clientY - rect.top) / rect.height),
    };
  }

  // ------------------------------------------------------------ video

  async function ingestJpeg(jpeg) {
    pendingJpeg = jpeg;
    if (frameBusy) return;
    frameBusy = true;
    try {
      while (pendingJpeg) {
        const data = pendingJpeg;
        pendingJpeg = null;
        let bitmap;
        try {
          bitmap = await createImageBitmap(new Blob([data], { type: "image/jpeg" }));
        } catch (_) {
          continue;
        }
        if (currentBitmap && currentBitmap.close) currentBitmap.close();
        currentBitmap = bitmap;
        drawBitmap(bitmap);
      }
    } finally {
      frameBusy = false;
      if (pendingJpeg) ingestJpeg(pendingJpeg);
    }
  }

  function handleVideo(payload) {
    if (payload.length < 8) return;
    const cx = ((payload[0] << 8) | payload[1]) / 65535;
    const cy = ((payload[2] << 8) | payload[3]) / 65535;
    cursor.x = cx;
    cursor.y = cy;
    const jpeg = payload.slice(4);
    ingestJpeg(jpeg);
  }

  function handleCursor(payload) {
    if (payload.length < 4) return;
    cursor.x = ((payload[0] << 8) | payload[1]) / 65535;
    cursor.y = ((payload[2] << 8) | payload[3]) / 65535;
    renderCursorOnly();
  }

  // ------------------------------------------------------------ estado

  function stopApprovalCountdown() {
    if (approvalTimer) {
      clearInterval(approvalTimer);
      approvalTimer = null;
    }
  }

  function startApprovalCountdown(timeoutSec) {
    stopApprovalCountdown();
    const deadline = performance.now() + Math.max(1, Number(timeoutSec) || 30) * 1000;
    const update = () => {
      const resta = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
      setStatus(`Aguardando aprovação no PC… (${resta}s)`);
      if (resta <= 0) stopApprovalCountdown();
    };
    update();
    approvalTimer = setInterval(update, 250);
  }

  function applyMode() {
    const tp = inputMode === "touchpad";
    modeBtn.textContent = tp ? "Touchpad" : "Toque";
    modeBtn.classList.toggle("active", tp);
    touchpadHint.classList.toggle("hidden", !tp || !live);
    stage.classList.toggle("mode-touchpad", tp);
  }

  function closeSheet() {
    activePanel = null;
    sheet.classList.add("hidden");
    sheetScrim.classList.add("hidden");
    panelButtons.forEach((btn) => btn.classList.remove("active"));
  }

  function cancelAllPointers() {
    for (const info of activePointers.values()) {
      if (info.longTimer) clearTimeout(info.longTimer);
    }
    activePointers.clear();
    cancelTouchpad();
    lastTouchpadTapAt = 0;
  }

  function setLive(on) {
    const wasLive = live;
    live = on;
    canvas.classList.toggle("live", on);
    hud.classList.toggle("hidden", !on);
    toolbar.classList.toggle("hidden", !on);
    overlay.classList.toggle("hidden", on);
    if (!on) {
      disposeAudio(wasLive);
      cursorCtx.clearRect(0, 0, cursorCanvas.width, cursorCanvas.height);
      stopApprovalCountdown();
      stopPing();
      closeSheet();
      cancelAllPointers();
      releaseAll();
      stickyMods.clear();
      refreshMods();
      displayOff = false;
      updateDisplayButton();
      lastFps = 0;
      lastRtt = 0;
      setClipStatus("");
    }
    applyMode();
    updateAudioUi();
    updateClipUi();
  }

  function showOverlay(text) {
    setLive(false);
    if (text) setStatus(text);
  }

  function stopPing() {
    if (pingTimer) {
      clearInterval(pingTimer);
      pingTimer = null;
    }
    pingPending = null;
  }

  function startPing() {
    stopPing();
    const ping = () => {
      if (!live) return;
      const ts = performance.now();
      pingPending = { ts, at: performance.now() };
      const msg = { t: "ping", ts };
      if (lastRtt > 0) msg.rtt = Math.round(lastRtt);
      sendInput(msg);
    };
    pingTimer = setInterval(ping, 2000);
    ping();
  }

  function updateStatsText() {
    const parts = [];
    if (screenInfo) {
      const w = screenInfo.vw || screenInfo.w;
      const h = screenInfo.vh || screenInfo.h;
      if (w && h) parts.push(`${w}×${h}`);
      if (lastFps > 0) parts.push(`${Math.round(lastFps)} fps`);
      if (lastRtt > 0) parts.push(`${Math.round(lastRtt)} ms`);
    }
    netStats.textContent = parts.join(" • ");
  }

  function applyScreenInfo(info) {
    screenInfo = info || {};
    if (screenInfo.name) {
      pcName.textContent = screenInfo.name;
      document.title = `${screenInfo.name} — Poltergeist`;
    }
    monitorIndex = Number(screenInfo.monitor) || 1;
    monBtn.classList.toggle("hidden", !(Number(screenInfo.monitors) > 1));
    lastFps = 0;
    updateStatsText();
    if (screenInfo.audio_ok !== true && (audioOn || audioStarting)) {
      disposeAudio(true);
      showToast("O som do PC parou nesta sessão.");
    }
    updateAudioUi();
    updateClipUi();
  }

  function handleClip(payload) {
    let msg;
    try {
      msg = JSON.parse(new TextDecoder().decode(payload));
    } catch (_) {
      return;
    }
    if (!msg || typeof msg !== "object") return;
    if (typeof msg.text === "string") {
      clipText.value = msg.text;
      setClipStatus("Texto recebido do PC.");
      showToast("Texto do PC recebido.");
    } else if (msg.empty) {
      setClipStatus("A área de transferência do PC está vazia.");
      showToast("Nada copiado no PC.");
    } else if (msg.error) {
      setClipStatus("PC: " + msg.error);
      showToast("Área de transferência: " + msg.error);
    } else if (msg.ok) {
      setClipStatus("Texto enviado ao PC.");
      showToast("Texto enviado ao PC.");
    }
  }

  function handleInfo(payload) {
    let info;
    try {
      info = JSON.parse(new TextDecoder().decode(payload));
    } catch (_) {
      return;
    }
    if (typeof info.error === "string" && info.error) {
      fatalError = true;
      showError(info.error);
      setStatus("Não foi possível conectar.");
      try {
        if (ws) ws.close();
      } catch (_) {}
      return;
    }
    if (info.t === "approval") {
      if (info.state === "pending") {
        startApprovalCountdown(info.timeout);
      } else if (info.state === "approved") {
        stopApprovalCountdown();
        setStatus("Aprovado no PC. Abrindo a tela…");
      }
      return;
    }
    if (info.warn) {
      if (info.on === false) return;
      if (info.warn === "secure_desktop") {
        showToast("Tela protegida do Windows: o vídeo pausa até você entrar de novo.");
      } else if (info.warn === "admin_window") {
        showToast("Janela de administrador aberta: alguns cliques podem ser bloqueados.");
      } else {
        showToast("Aviso do PC: " + info.warn);
      }
      return;
    }
    if (info.t === "display") {
      if (info.ok === false) {
        // O PC nao mudou o estado: volta o botao para o estado anterior.
        displayOff = !Boolean(info.off);
        updateDisplayButton();
        showToast("Não foi possível mudar o monitor do PC.");
      } else {
        displayOff = Boolean(info.off);
        updateDisplayButton();
        showToast(info.off ? "Monitor do PC apagado." : "Monitor do PC aceso.");
      }
    }
  }

  function handleStats(payload) {
    try {
      const info = JSON.parse(new TextDecoder().decode(payload));
      if (typeof info.rtt === "number" && info.rtt >= 0) {
        lastRtt = info.rtt;
      }
      if (info.fps !== undefined) {
        lastFps = Number(info.fps) || 0;
        if (info.w) screenInfo = { ...(screenInfo || {}), vw: info.w, vh: info.h };
        updateStatsText();
      } else {
        updateStatsText();
      }
    } catch (_) {}
  }

  function handlePong(payload) {
    if (!pingPending) return;
    let data = null;
    try {
      data = JSON.parse(new TextDecoder().decode(payload));
    } catch (_) {}
    if (data && data.ts !== undefined && data.ts !== pingPending.ts) return;
    lastRtt = performance.now() - pingPending.at;
    pingPending = null;
    updateStatsText();
  }

  function handleChallenge(payload) {
    let chal;
    try {
      chal = JSON.parse(new TextDecoder().decode(payload));
    } catch (_) {
      fail("Desafio inválido do PC.");
      return;
    }
    if (chal.auth === false) {
      fail("O PC não tem PIN configurado.");
      return;
    }
    challenge = chal;
    if (!window.crypto || !window.crypto.subtle) {
      fail("Este navegador não oferece WebCrypto. Use HTTPS e um navegador atualizado.");
      return;
    }
    const pin = pinInput.value;
    if (!pin) {
      fail("Digite o PIN do PC.");
      return;
    }
    const name = (devNameInput.value || "Navegador").trim().slice(0, 32) || "Navegador";
    const width = 1280;
    const quality = Number(qualityInput.value) || 65;
    const fps = Number(fpsInput.value) || 30;
    pinMac(pin, chal)
      .then((mac) => {
        if (!ws || ws.readyState !== WebSocket.OPEN) return;
        sendMessage(TYPE_HELLO, {
          v: 5,
          name,
          width,
          quality,
          fps,
          bitrate: 4_000_000,
          video: ["jpeg"],
          clip: true,
          clip_auto: clipAuto,
          latency: lowLatency ? "min" : "normal",
          mac,
        });
        setStatus("Autenticando…");
      })
      .catch(() => fail("Não foi possível derivar a chave do PIN neste navegador."));
  }

  function dispatch(type, payload) {
    switch (type) {
      case TYPE_CHALLENGE:
        handleChallenge(payload);
        break;
      case TYPE_SCREEN: {
        let info = null;
        try {
          info = JSON.parse(new TextDecoder().decode(payload));
        } catch (_) {}
        applyScreenInfo(info || {});
        if (!live) {
          setLive(true);
          setStatus("");
          startPing();
          showToast("Conectado. Use o mouse/toque na tela; o teclado vai para o PC.");
        }
        break;
      }
      case TYPE_VIDEO:
        handleVideo(payload);
        break;
      case TYPE_CURSOR:
        handleCursor(payload);
        break;
      case TYPE_INFO:
        handleInfo(payload);
        break;
      case TYPE_CLIP:
        handleClip(payload);
        break;
      case TYPE_AUDIO_CFG:
        handleAudioCfg(payload);
        break;
      case TYPE_AUDIO:
        handleAudioPacket(payload);
        break;
      case TYPE_STATS:
        handleStats(payload);
        break;
      case TYPE_PONG:
        handlePong(payload);
        break;
      default:
        break;
    }
  }

  function onBinary(buffer) {
    const chunk = new Uint8Array(buffer);
    if (rx.length === 0) {
      rx = chunk;
    } else {
      const merged = new Uint8Array(rx.length + chunk.length);
      merged.set(rx);
      merged.set(chunk, rx.length);
      rx = merged;
    }
    while (rx.length >= 5) {
      const size = ((rx[0] << 24) | (rx[1] << 16) | (rx[2] << 8) | rx[3]) >>> 0;
      if (size < 1 || size > MAX_MESSAGE) {
        fail("Mensagem inválida recebida do PC.");
        return;
      }
      if (rx.length < 4 + size) break;
      const type = rx[4];
      const payload = rx.subarray(5, 4 + size);
      const remaining = rx.subarray(4 + size);
      rx = remaining.length ? remaining.slice() : new Uint8Array(0);
      dispatch(type, payload);
      if (fatalError) return;
    }
  }

  function fail(message) {
    fatalError = true;
    showError(message);
    setStatus("Não foi possível conectar.");
    connecting = false;
    connectBtn.disabled = false;
    if (ws) {
      try {
        ws.close();
      } catch (_) {}
    }
  }

  // ------------------------------------------------------------ conexao

  function connect() {
    if (connecting) return;
    showError("");
    fatalError = false;
    stopApprovalCountdown();
    rx = new Uint8Array(0);
    challenge = null;
    currentBitmap = null;
    frameBusy = false;
    pendingJpeg = null;
    screenInfo = null;
    lastRtt = 0;
    pingPending = null;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    cursorCtx.clearRect(0, 0, cursorCanvas.width, cursorCanvas.height);

    if (!window.isSecureContext || location.protocol !== "https:") {
      fail("Abra o cliente por HTTPS (https://IP-DO-PC:8765/).");
      return;
    }
    const proto = "wss://";
    const url = proto + location.host + "/ws";
    connecting = true;
    connectBtn.disabled = true;
    setStatus("Conectando ao PC…");
    setLive(false);
    overlay.classList.remove("hidden");

    let socket;
    try {
      socket = new WebSocket(url);
    } catch (_) {
      fail("Não foi possível abrir o WebSocket.");
      return;
    }
    socket.binaryType = "arraybuffer";
    ws = socket;

    socket.onopen = () => {
      if (ws !== socket) return;
      setStatus("Aguardando desafio do PC…");
    };
    socket.onmessage = (ev) => {
      if (ws !== socket) return;
      if (ev.data instanceof ArrayBuffer) onBinary(ev.data);
    };
    socket.onerror = () => {
      if (ws !== socket) return;
      if (!fatalError) showError("Falha de rede ou certificado não aceito.");
    };
    socket.onclose = () => {
      if (ws !== socket) return;
      ws = null;
      const wasConnecting = connecting;
      connecting = false;
      connectBtn.disabled = false;
      if (!fatalError) {
        if (live) {
          showOverlay("Conexão encerrada.");
        } else if (wasConnecting) {
          setStatus("Conexão encerrada.");
          if (!errorMsg.textContent) {
            showError("Não foi possível conectar. Verifique o PIN e o certificado do PC.");
          }
        }
      }
      setLive(false);
    };
  }

  function disconnect() {
    fatalError = false;
    connecting = false;
    connectBtn.disabled = false;
    const old = ws;
    ws = null;
    setLive(false);
    overlay.classList.remove("hidden");
    setStatus("Desconectado.");
    showError("");
    if (old) {
      try {
        old.close(1000, "sair");
      } catch (_) {}
    }
  }

  // ------------------------------------------------------------ teclas especiais

  function refreshMods() {
    modButtons.forEach((btn) => {
      btn.classList.toggle("active", stickyMods.has(btn.dataset.mod));
    });
  }

  function clickSpecialKey(key) {
    if (!live) {
      showToast("Conecte-se ao PC primeiro.");
      return;
    }
    sendKeyTap(key, Array.from(stickyMods));
    stickyMods.clear();
    refreshMods();
  }

  // ------------------------------------------------------------ macros

  function sanitizeSteps(rawSteps) {
    if (!Array.isArray(rawSteps)) return [];
    const out = [];
    for (const step of rawSteps.slice(0, MACRO_MAX_STEPS)) {
      if (!step || typeof step !== "object") continue;
      if (typeof step.kt === "string") {
        const text = step.kt.slice(0, 200);
        if (text) out.push({ kt: text });
        continue;
      }
      if (step.delay !== undefined) {
        const ms = Math.trunc(Number(step.delay));
        if (Number.isFinite(ms)) {
          out.push({ delay: Math.min(1000, Math.max(10, ms)) });
        }
        continue;
      }
      if (typeof step.k === "string" && step.k.trim()) {
        const key = step.k.trim().toLowerCase().slice(0, 12);
        const mods = Array.isArray(step.mods)
          ? step.mods
              .filter((m) => typeof m === "string" && MOD_KEYS.has(m.toLowerCase()))
              .map((m) => m.toLowerCase())
              .slice(0, 4)
          : [];
        out.push({ k: key, mods });
      }
    }
    return out;
  }

  function loadStoredMacros() {
    let raw;
    try {
      raw = JSON.parse(localStorage.getItem(STORAGE_MACROS) || "[]");
    } catch (_) {
      return [];
    }
    if (!Array.isArray(raw)) return [];
    const out = [];
    for (const item of raw.slice(0, 50)) {
      if (!item || typeof item !== "object") continue;
      const name = String(item.n || "").trim().slice(0, 40);
      const steps = sanitizeSteps(item.s);
      if (name && steps.length) out.push({ n: name, s: steps });
    }
    return out;
  }

  function persistMacros() {
    savePref(STORAGE_MACROS, JSON.stringify(macros));
  }

  /**
   * Converte o texto do editor em passos para o PC. Mesmo formato do app:
   * uma linha por passo, `ctrl+shift+esc`, `texto: oi`, `wait: 300` e `#`.
   */
  function parseMacroText(text) {
    const steps = [];
    for (const line of String(text || "").split(/\r?\n/)) {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith("#")) continue;
      const low = trimmed.toLowerCase();
      if (low.startsWith("wait:") || low.startsWith("espera:")) {
        const raw = low.slice(low.indexOf(":") + 1).trim();
        if (!/^-?\d+$/.test(raw)) continue;
        const ms = Number(raw);
        steps.push({ delay: Math.min(1000, Math.max(10, ms)) });
      } else if (low.startsWith("text:") || low.startsWith("texto:")) {
        const value = trimmed.slice(trimmed.indexOf(":") + 1).trim();
        if (value) steps.push({ kt: value.slice(0, 200) });
      } else {
        const parts = trimmed
          .split("+")
          .map((part) => part.trim().toLowerCase())
          .filter(Boolean);
        if (!parts.length) continue;
        const key = parts[parts.length - 1].slice(0, 12);
        const mods = parts
          .slice(0, -1)
          .filter((mod) => MOD_KEYS.has(mod))
          .slice(0, 4);
        if (key) steps.push({ k: key, mods });
      }
      if (steps.length > MACRO_MAX_STEPS) break;
    }
    return steps;
  }

  function stepsToText(steps) {
    if (!Array.isArray(steps)) return "";
    return steps
      .map((step) => {
        if (step && typeof step.kt === "string") return "texto: " + step.kt;
        if (step && step.delay !== undefined) return "wait: " + step.delay;
        const mods =
          step && Array.isArray(step.mods) && step.mods.length
            ? step.mods.join("+") + "+"
            : "";
        return mods + ((step && step.k) || "");
      })
      .join("\n");
  }

  function renderMacroList() {
    macroList.textContent = "";
    macroEmpty.classList.toggle("hidden", macros.length > 0);
    macros.forEach((macro, index) => {
      const item = document.createElement("div");
      item.className = "macro-item";
      const name = document.createElement("div");
      name.className = "macro-item__name";
      name.textContent = macro.n;
      const actions = document.createElement("div");
      actions.className = "macro-item__actions";

      const run = document.createElement("button");
      run.type = "button";
      run.className = "btn btn--primary btn--small";
      run.textContent = "Executar";
      run.addEventListener("click", () => runMacro(index));

      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "btn btn--small";
      edit.textContent = "Editar";
      edit.addEventListener("click", () => openMacroEditor(index));

      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn btn--small";
      del.textContent = "Excluir";
      del.addEventListener("click", () => {
        macros.splice(index, 1);
        persistMacros();
        renderMacroList();
        showToast("Macro excluída.");
      });

      actions.append(run, edit, del);
      item.append(name, actions);
      macroList.append(item);
    });
  }

  function showMacroList() {
    editingMacro = -1;
    macroError.textContent = "";
    macroForm.classList.add("hidden");
    macroListView.classList.remove("hidden");
    renderMacroList();
  }

  function openMacroEditor(index) {
    editingMacro = index;
    const current = index >= 0 && index < macros.length ? macros[index] : null;
    macroName.value = current ? current.n : "";
    macroSteps.value = current ? stepsToText(current.s) : "";
    macroError.textContent = "";
    macroListView.classList.add("hidden");
    macroForm.classList.remove("hidden");
    macroName.focus();
  }

  function runMacro(index) {
    const macro = macros[index];
    if (!macro) return;
    if (!live) {
      showToast("Conecte-se ao PC primeiro.");
      return;
    }
    sendInput({ t: "macro", s: macro.s });
    showToast(`Executando: ${macro.n}`);
  }

  // ------------------------------------------------------------ ajustes

  function updatePresetButtons() {
    presetButtons.forEach((button, index) => {
      button.classList.toggle("active", index === activePreset);
    });
  }

  function applyPreset(index) {
    const preset = PRESETS[index];
    if (!preset) return;
    activePreset = index;
    updatePresetButtons();
    if (!live) return;
    sendInput({
      t: "r",
      width: preset.width,
      quality: preset.quality,
      fps: preset.fps,
      bitrate: preset.bitrate,
    });
    showToast(`Qualidade: ${preset.label}`);
  }

  function updateLatencyButton() {
    latencyBtn.setAttribute("aria-pressed", lowLatency ? "true" : "false");
    latencyBtn.textContent = lowLatency
      ? "Latência mínima: ligada"
      : "Latência mínima: desligada";
  }

  function updateDisplayButton() {
    displayBtn.textContent = displayOff
      ? "Acender monitor do PC"
      : "Apagar monitor do PC";
  }

  function clipUsable() {
    return Boolean(screenInfo && screenInfo.clip_ok === true);
  }

  function updateClipUi() {
    const ok = clipUsable();
    clipSendBtn.disabled = !ok;
    clipPullBtn.disabled = !ok;
    clipAutoBtn.disabled = !ok;
    clipAutoBtn.setAttribute("aria-pressed", clipAuto ? "true" : "false");
    clipAutoBtn.textContent = clipAuto
      ? "Receber mudanças do PC automaticamente: ligado"
      : "Receber mudanças do PC automaticamente: desligado";
    clipPullBtn.title = ok ? "" : "Atualize o servidor do PC para usar a área de transferência.";
  }

  function setClipStatus(text) {
    clipStatus.textContent = text || "";
  }

  function sendClipboardText() {
    if (!live) {
      showToast("Conecte-se ao PC primeiro.");
      return;
    }
    if (!clipUsable()) {
      setClipStatus("Este servidor não oferece área de transferência.");
      showToast("Atualize o servidor do PC para usar a área de transferência.");
      return;
    }
    const text = clipText.value;
    if (!text) {
      setClipStatus("Digite ou cole um texto para enviar.");
      showToast("Nada para enviar.");
      return;
    }
    if (new TextEncoder().encode(text).length > MAX_CLIP_BYTES) {
      setClipStatus("Texto grande demais (limite de 16 KiB).");
      showToast("Texto grande demais (limite de 16 KiB).");
      return;
    }
    sendMessage(TYPE_CLIP, { text });
    setClipStatus("Enviando texto ao PC…");
  }

  function pullClipboard() {
    if (!live) {
      showToast("Conecte-se ao PC primeiro.");
      return;
    }
    if (!clipUsable()) {
      setClipStatus("Este servidor não oferece área de transferência.");
      showToast("Atualize o servidor do PC para usar a área de transferência.");
      return;
    }
    sendMessage(TYPE_CLIP, { pull: true });
    setClipStatus("Pedindo texto ao PC…");
  }

  function toggleClipAuto() {
    if (!clipUsable()) {
      showToast("Atualize o servidor do PC para usar a área de transferência.");
      return;
    }
    clipAuto = !clipAuto;
    savePref(STORAGE_CLIP_AUTO, clipAuto ? "1" : "0");
    updateClipUi();
    if (live) sendMessage(TYPE_CLIP, { auto: clipAuto });
    setClipStatus(
      clipAuto
        ? "O texto copiado no PC vem para cá automaticamente."
        : "Sincronização automática desligada."
    );
    showToast(clipAuto ? "Sincronização automática ligada." : "Sincronização automática desligada.");
  }

  async function copyClipboardLocal() {
    const text = clipText.value;
    if (!text) {
      showToast("Nada para copiar.");
      return;
    }
    try {
      if (!navigator.clipboard || !navigator.clipboard.writeText) {
        throw new Error("sem clipboard");
      }
      await navigator.clipboard.writeText(text);
      setClipStatus("Texto copiado para este aparelho.");
      showToast("Texto copiado.");
    } catch (_) {
      clipText.focus();
      clipText.select();
      setClipStatus("Selecione e copie o texto manualmente.");
    }
  }

  // ------------------------------------------------------------ som do PC

  function checkAudioSupport() {
    if (typeof window.AudioDecoder !== "function" || typeof (window.AudioContext || window.webkitAudioContext) !== "function") {
      audioSupportChecked = true;
      audioBrowserOk = false;
      updateAudioUi();
      return;
    }
    try {
      window.AudioDecoder.isConfigSupported(AUDIO_DECODER_CONFIG)
        .then((res) => {
          audioBrowserOk = Boolean(res && res.supported);
          audioSupportChecked = true;
          updateAudioUi();
        })
        .catch(() => {
          audioBrowserOk = false;
          audioSupportChecked = true;
          updateAudioUi();
        });
    } catch (_) {
      audioBrowserOk = false;
      audioSupportChecked = true;
      updateAudioUi();
    }
  }

  function audioUnavailableReason() {
    if (!audioSupportChecked) return "Verificando suporte a som…";
    if (!audioBrowserOk) return "Este navegador não suporta o som do PC (WebCodecs Opus).";
    if (!screenInfo || !Object.prototype.hasOwnProperty.call(screenInfo, "audio_ok")) {
      return "Atualize o servidor do PC para ouvir o som.";
    }
    if (screenInfo.audio_ok !== true) return "Este PC não conseguiu capturar o som.";
    return "";
  }

  function updateAudioUi() {
    const on = audioOn || audioStarting;
    audioBtn.textContent = audioStarting ? "Som…" : "Som";
    audioBtn.classList.toggle("active", on);
    audioBtn.setAttribute("aria-pressed", on ? "true" : "false");
    const reason = audioUnavailableReason();
    audioBtn.title = on ? "Desligar o som do PC" : reason || "Ouvir o som do PC";
    audioBtn.classList.toggle("unavailable", !on && Boolean(reason) && live);
  }

  function disposeAudio(notify) {
    if (audioStartTimer) {
      clearTimeout(audioStartTimer);
      audioStartTimer = 0;
    }
    const active = audioOn || audioStarting || Boolean(audioDecoder);
    if (notify && active) sendInput({ t: "audio", on: false });
    const decoder = audioDecoder;
    audioDecoder = null;
    if (decoder) {
      try {
        decoder.close();
      } catch (_) {}
    }
    for (const source of audioSources) {
      try {
        source.stop();
      } catch (_) {}
      try {
        source.disconnect();
      } catch (_) {}
    }
    audioSources.clear();
    const ctx = audioCtx;
    audioCtx = null;
    if (ctx) {
      try {
        ctx.close();
      } catch (_) {}
    }
    audioOn = false;
    audioStarting = false;
    audioNextTime = 0;
    audioTimestamp = 0;
    audioFailures = 0;
    updateAudioUi();
  }

  function failAudio(message) {
    disposeAudio(true);
    showToast(message);
  }

  function onAudioData(audioData) {
    try {
      const frames = audioData.numberOfFrames;
      const channels = audioData.numberOfChannels;
      const rate = audioData.sampleRate;
      if (!audioCtx || !frames || !channels || !rate) return;
      if (audioCtx.state === "suspended") {
        const resume = audioCtx.resume();
        if (resume && resume.catch) resume.catch(() => {});
      }
      const now = audioCtx.currentTime;
      if (audioNextTime <= 0 || audioNextTime < now + 0.015) {
        audioNextTime = now + 0.08;
      }
      if (audioNextTime > now + 0.4) {
        for (const source of audioSources) {
          try {
            source.stop();
          } catch (_) {}
        }
        audioSources.clear();
        audioNextTime = now + 0.08;
      }
      const buffer = audioCtx.createBuffer(channels, frames, rate);
      for (let ch = 0; ch < channels; ch++) {
        const plane = new Float32Array(frames);
        audioData.copyTo(plane, { planeIndex: ch, format: "f32-planar" });
        buffer.copyToChannel(plane, ch);
      }
      const source = audioCtx.createBufferSource();
      source.buffer = buffer;
      source.connect(audioCtx.destination);
      source.onended = () => {
        audioSources.delete(source);
        try {
          source.disconnect();
        } catch (_) {}
      };
      source.start(audioNextTime);
      audioSources.add(source);
      audioNextTime += frames / rate;
    } catch (_) {
      // Um quadro invalido nao derruba a sessao.
    } finally {
      try {
        audioData.close();
      } catch (_) {}
    }
  }

  function onAudioError(error) {
    if (!audioOn && !audioStarting) return;
    const detail = error && error.message ? error.message : "erro";
    failAudio("Som do PC indisponível: " + detail);
  }

  function startAudio() {
    const reason = audioUnavailableReason();
    if (reason) {
      showToast(reason);
      return;
    }
    const Ctx = window.AudioContext || window.webkitAudioContext;
    try {
      if (!audioCtx) audioCtx = new Ctx();
      const resume = audioCtx.resume();
      if (resume && resume.catch) resume.catch(() => {});
      const decoder = new window.AudioDecoder({
        output: onAudioData,
        error: onAudioError,
      });
      decoder.configure(AUDIO_DECODER_CONFIG);
      audioDecoder = decoder;
      audioStarting = true;
      audioNextTime = 0;
      audioTimestamp = 0;
      audioFailures = 0;
      updateAudioUi();
      sendInput({ t: "audio", on: true });
      audioStartTimer = setTimeout(() => {
        audioStartTimer = 0;
        if (audioStarting && !audioOn) {
          disposeAudio(true);
          showToast("O PC não respondeu ao pedido de som.");
        }
      }, 4000);
    } catch (_) {
      disposeAudio(true);
      showToast("Não foi possível iniciar o som do PC.");
    }
  }

  function toggleAudio() {
    if (!live) {
      showToast("Conecte-se ao PC primeiro.");
      return;
    }
    if (audioOn || audioStarting) {
      disposeAudio(true);
      showToast("Som do PC desligado.");
      return;
    }
    startAudio();
  }

  function handleAudioCfg(payload) {
    let msg;
    try {
      msg = JSON.parse(new TextDecoder().decode(payload));
    } catch (_) {
      return;
    }
    if (!msg || typeof msg !== "object") return;
    if (msg.ok !== true) {
      disposeAudio(false);
      showToast("Som do PC: " + (msg.error || "indisponível"));
      return;
    }
    if (
      (msg.codec && msg.codec !== "opus") ||
      (msg.rate && Number(msg.rate) !== 48000) ||
      (msg.ch && Number(msg.ch) !== 2)
    ) {
      disposeAudio(true);
      showToast("Configuração de som do PC não suportada.");
      return;
    }
    if (!audioStarting && !audioOn) return;
    if (audioStartTimer) {
      clearTimeout(audioStartTimer);
      audioStartTimer = 0;
    }
    audioStarting = false;
    audioOn = true;
    updateAudioUi();
    showToast("Som do PC ligado.");
  }

  function handleAudioPacket(payload) {
    if (!audioOn || !audioDecoder) return;
    if (audioDecoder.state !== "configured") return;
    // Se o aparelho nao acompanhar, descarta em vez de acumular atraso.
    if (audioDecoder.decodeQueueSize > 24) return;
    try {
      audioTimestamp += AUDIO_FRAME_US;
      const chunk = new EncodedAudioChunk({
        type: "key",
        timestamp: audioTimestamp,
        duration: AUDIO_FRAME_US,
        data: payload,
      });
      audioDecoder.decode(chunk);
    } catch (_) {
      audioFailures += 1;
      if (audioFailures > 10) failAudio("Falha ao decodificar o som do PC.");
    }
  }

  // ------------------------------------------------------------ paineis

  function openPanel(name) {
    if (!live) return;
    if (activePanel === name) {
      closeSheet();
      return;
    }
    activePanel = name;
    sheetTitle.textContent = PANEL_TITLES[name] || "";
    panels.forEach((panel) => {
      panel.classList.toggle("hidden", panel.dataset.panel !== name);
    });
    sheet.classList.remove("hidden");
    sheetScrim.classList.remove("hidden");
    panelButtons.forEach((button) => {
      button.classList.toggle("active", button.dataset.panel === name);
    });
    if (name === "macros") showMacroList();
    if (name === "keys") refreshMods();
    if (name === "settings") {
      updateClipUi();
      if (!clipUsable()) {
        setClipStatus("Este servidor não oferece área de transferência.");
      }
    }
  }

  // ------------------------------------------------------------ entrada

  function moveNow(nx, ny) {
    if (!live) return;
    sendInput({ t: "m", x: nx, y: ny });
  }

  function queueMove(nx, ny) {
    if (!live) return;
    pendingMove = { x: nx, y: ny };
    if (moveRaf) return;
    moveRaf = requestAnimationFrame(() => {
      moveRaf = 0;
      if (pendingMove && live) {
        sendInput({ t: "m", x: pendingMove.x, y: pendingMove.y });
      }
      pendingMove = null;
    });
  }

  const btnNames = { 0: "left", 1: "middle", 2: "right" };
  const activePointers = new Map();

  function sendButton(btn, down, nx, ny) {
    if (!live) return;
    if (down) heldButtons.add(btn);
    else heldButtons.delete(btn);
    moveNow(nx, ny);
    sendInput({ t: "b", btn, down, ts: nowMs() });
  }

  function pressButton(btn, down) {
    if (!live) return;
    if (down) heldButtons.add(btn);
    else heldButtons.delete(btn);
    sendInput({ t: "b", btn, down, ts: nowMs() });
  }

  function releaseAll() {
    const buttons = Array.from(heldButtons);
    heldButtons.clear();
    for (const btn of buttons) {
      sendInput({ t: "b", btn, down: false, ts: nowMs() });
    }
  }

  function touchpadAvg() {
    let sx = 0;
    let sy = 0;
    let n = 0;
    for (const info of activePointers.values()) {
      sx += info.lastX;
      sy += info.lastY;
      n += 1;
    }
    return n ? { x: sx / n, y: sy / n } : { x: 0, y: 0 };
  }

  function clearTouchpadTimer() {
    if (touchpad && touchpad.longTimer) {
      clearTimeout(touchpad.longTimer);
      touchpad.longTimer = 0;
    }
  }

  function cancelTouchpad() {
    if (touchpad) {
      clearTouchpadTimer();
      touchpad = null;
    }
  }

  function endTouchpadDrag() {
    if (touchpad && touchpad.dragging) {
      touchpad.dragging = false;
      pressButton("left", false);
    }
  }

  function touchpadDown(ev) {
    try {
      canvas.setPointerCapture(ev.pointerId);
    } catch (_) {}
    activePointers.set(ev.pointerId, {
      startX: ev.clientX,
      startY: ev.clientY,
      lastX: ev.clientX,
      lastY: ev.clientY,
      moved: false,
      longTimer: 0,
    });
    if (!touchpad) {
      touchpad = {
        longTimer: 0,
        dragging: false,
        multi: false,
        scrolled: false,
        longFired: false,
        moved: false,
        lastTapAt: 0,
        scrollAccX: 0,
        scrollAccY: 0,
        lastAvgX: ev.clientX,
        lastAvgY: ev.clientY,
      };
    }
    if (activePointers.size === 1) {
      const pointerId = ev.pointerId;
      touchpad.longTimer = setTimeout(() => {
        if (
          !touchpad ||
          inputMode !== "touchpad" ||
          !live ||
          activePointers.size !== 1 ||
          touchpad.longFired
        ) {
          return;
        }
        const info = activePointers.get(pointerId);
        if (!info || info.moved) return;
        touchpad.longTimer = 0;
        touchpad.longFired = true;
        touchpad.dragging = true;
        heldButtons.add("left");
        sendInput({ t: "b", btn: "left", down: true, ts: nowMs() });
      }, 420);
    } else if (activePointers.size >= 2) {
      touchpad.multi = true;
      touchpad.scrolled = false;
      clearTouchpadTimer();
      endTouchpadDrag();
      const avg = touchpadAvg();
      touchpad.lastAvgX = avg.x;
      touchpad.lastAvgY = avg.y;
      touchpad.scrollAccX = 0;
      touchpad.scrollAccY = 0;
    }
  }

  function touchpadMove(ev) {
    const info = activePointers.get(ev.pointerId);
    if (!info || !touchpad) return;
    const dx = ev.clientX - info.lastX;
    const dy = ev.clientY - info.lastY;
    info.lastX = ev.clientX;
    info.lastY = ev.clientY;
    if (Math.hypot(ev.clientX - info.startX, ev.clientY - info.startY) > 10) {
      info.moved = true;
      touchpad.moved = true;
      if (!touchpad.longFired) clearTouchpadTimer();
    }
    if (activePointers.size >= 2) {
      const avg = touchpadAvg();
      const ddx = touchpad.lastAvgX - avg.x;
      const ddy = touchpad.lastAvgY - avg.y;
      touchpad.lastAvgX = avg.x;
      touchpad.lastAvgY = avg.y;
      if (Math.abs(ddx) > 0.5 || Math.abs(ddy) > 0.5) touchpad.scrolled = true;
      const scrollGain = 3.2 * (sensitivity / DEFAULT_SENS);
      touchpad.scrollAccX += ddx * scrollGain;
      touchpad.scrollAccY += ddy * scrollGain;
      if (
        Math.abs(touchpad.scrollAccY) >= 100 ||
        Math.abs(touchpad.scrollAccX) >= 100
      ) {
        sendInput({
          t: "s",
          dy: touchpad.scrollAccY,
          dx: touchpad.scrollAccX,
        });
        touchpad.scrollAccX = 0;
        touchpad.scrollAccY = 0;
      }
      return;
    }
    if (!dx && !dy) return;
    const rect = canvas.getBoundingClientRect();
    const pcW = (screenInfo && (screenInfo.w || screenInfo.vw)) || canvas.width || 1280;
    const pcH = (screenInfo && (screenInfo.h || screenInfo.vh)) || canvas.height || 720;
    const scaleX = pcW / Math.max(1, rect.width);
    const scaleY = pcH / Math.max(1, rect.height);
    sendInput({
      t: "mr",
      dx: dx * scaleX * sensitivity,
      dy: dy * scaleY * sensitivity,
    });
  }

  function touchpadUp(ev) {
    const info = activePointers.get(ev.pointerId);
    activePointers.delete(ev.pointerId);
    if (!touchpad) return;
    if (touchpad.dragging) {
      clearTouchpadTimer();
      endTouchpadDrag();
      if (activePointers.size === 0) cancelTouchpad();
      return;
    }
    if (activePointers.size === 0) {
      clearTouchpadTimer();
      if (touchpad.multi) {
        if (!touchpad.scrolled && !touchpad.longFired) {
          sendInput({ t: "c", btn: "right", count: 1, ts: nowMs() });
        }
      } else if (info && !info.moved && !touchpad.longFired) {
        const now = performance.now();
        const double = now - lastTouchpadTapAt < 340;
        sendInput({
          t: "c",
          btn: "left",
          count: double ? 2 : 1,
          ts: nowMs(),
        });
        lastTouchpadTapAt = double ? 0 : now;
      }
      cancelTouchpad();
    } else {
      clearTouchpadTimer();
    }
  }

  function touchpadCancel(ev) {
    activePointers.delete(ev.pointerId);
    if (!touchpad) return;
    clearTouchpadTimer();
    endTouchpadDrag();
    if (activePointers.size === 0) cancelTouchpad();
  }

  function clearDirectTimer(info) {
    if (info && info.longTimer) {
      clearTimeout(info.longTimer);
      info.longTimer = 0;
    }
  }

  function handlePointerDown(ev) {
    if (!live) return;
    if (ev.pointerType === "touch" && inputMode === "touchpad") {
      ev.preventDefault();
      touchpadDown(ev);
      return;
    }
    if (ev.button === 2) ev.preventDefault();
    const p = eventToNorm(ev);
    try {
      canvas.setPointerCapture(ev.pointerId);
    } catch (_) {}
    if (ev.pointerType === "touch") {
      const info = {
        startX: ev.clientX,
        startY: ev.clientY,
        nx: p.x,
        ny: p.y,
        moved: false,
        dragging: false,
        multi: false,
        longTimer: 0,
      };
      activePointers.set(ev.pointerId, info);
      moveNow(p.x, p.y);
      if (activePointers.size === 1) {
        const pointerId = ev.pointerId;
        info.longTimer = setTimeout(() => {
          const atual = activePointers.get(pointerId);
          if (
            !live ||
            inputMode !== "touch" ||
            atual !== info ||
            info.moved ||
            info.multi ||
            activePointers.size !== 1
          ) {
            return;
          }
          info.longTimer = 0;
          info.dragging = true;
          heldButtons.add("left");
          sendInput({ t: "b", btn: "left", down: true, ts: nowMs() });
        }, 420);
      } else {
        // Dois dedos no modo toque: nao vira clique nem arrasto acidental.
        for (const other of activePointers.values()) {
          clearDirectTimer(other);
          other.multi = true;
          if (other.dragging) {
            other.dragging = false;
            pressButton("left", false);
          }
        }
      }
    } else {
      const btn = btnNames[ev.button] || "left";
      sendButton(btn, true, p.x, p.y);
    }
  }

  function handlePointerMove(ev) {
    if (!live) return;
    if (ev.pointerType === "touch" && inputMode === "touchpad") {
      touchpadMove(ev);
      return;
    }
    const p = eventToNorm(ev);
    if (ev.pointerType === "touch") {
      const info = activePointers.get(ev.pointerId);
      if (!info || info.multi) return;
      if (Math.hypot(ev.clientX - info.startX, ev.clientY - info.startY) > 8) {
        info.moved = true;
        if (!info.dragging) clearDirectTimer(info);
      }
      info.nx = p.x;
      info.ny = p.y;
      queueMove(p.x, p.y);
    } else {
      queueMove(p.x, p.y);
    }
  }

  function handlePointerUp(ev) {
    if (!live) return;
    if (ev.pointerType === "touch" && inputMode === "touchpad") {
      touchpadUp(ev);
      return;
    }
    const p = eventToNorm(ev);
    if (ev.pointerType === "touch") {
      const info = activePointers.get(ev.pointerId);
      activePointers.delete(ev.pointerId);
      if (!info) return;
      clearDirectTimer(info);
      if (info.multi) return;
      if (info.dragging) {
        pressButton("left", false);
        return;
      }
      if (!info.moved) {
        moveNow(p.x, p.y);
        const last = Number(canvas.dataset.lastTap || 0);
        const same =
          Math.hypot(
            p.x - Number(canvas.dataset.tapX || 0),
            p.y - Number(canvas.dataset.tapY || 0)
          ) < 0.04;
        const double = Date.now() - last < 320 && same;
        sendInput({ t: "c", btn: "left", count: double ? 2 : 1, ts: nowMs() });
        canvas.dataset.lastTap = double ? "0" : String(Date.now());
        canvas.dataset.tapX = String(p.x);
        canvas.dataset.tapY = String(p.y);
      }
    } else {
      const btn = btnNames[ev.button] || "left";
      sendButton(btn, false, p.x, p.y);
    }
  }

  function handlePointerCancel(ev) {
    if (ev.pointerType === "touch" && inputMode === "touchpad") {
      touchpadCancel(ev);
      return;
    }
    const info = activePointers.get(ev.pointerId);
    if (info) {
      clearDirectTimer(info);
      if (info.dragging) pressButton("left", false);
    }
    activePointers.delete(ev.pointerId);
  }

  function handleWheel(ev) {
    if (!live) return;
    ev.preventDefault();
    const unit = ev.deltaMode === 1 ? 16 : ev.deltaMode === 2 ? 400 : 1;
    const dy = -ev.deltaY * unit * 1.2;
    const dx = -ev.deltaX * unit * 1.2;
    if (Math.abs(dy) >= 1 || Math.abs(dx) >= 1) {
      sendInput({ t: "s", dy, dx });
    }
  }

  // ------------------------------------------------------------ teclado

  const KEY_NAMES = {
    Escape: "esc",
    Tab: "tab",
    Enter: "enter",
    Backspace: "backspace",
    Delete: "delete",
    Insert: "insert",
    Home: "home",
    End: "end",
    PageUp: "pageup",
    PageDown: "pagedown",
    ArrowLeft: "left",
    ArrowUp: "up",
    ArrowRight: "right",
    ArrowDown: "down",
    " ": "space",
    CapsLock: "capslock",
    NumLock: "numlock",
    PrintScreen: "printscreen",
    Meta: "win",
    OS: "win",
    ContextMenu: "apps",
    F1: "f1",
    F2: "f2",
    F3: "f3",
    F4: "f4",
    F5: "f5",
    F6: "f6",
    F7: "f7",
    F8: "f8",
    F9: "f9",
    F10: "f10",
    F11: "f11",
    F12: "f12",
  };

  function currentMods(ev) {
    const mods = [];
    if (ev.ctrlKey) mods.push("ctrl");
    if (ev.shiftKey) mods.push("shift");
    if (ev.altKey) mods.push("alt");
    if (ev.metaKey) mods.push("win");
    return mods;
  }

  function sendKeyTap(key, mods) {
    const msg = { t: "k", key, mods, ts: nowMs() };
    sendInput(msg);
  }

  function sendText(text) {
    if (!live || !text) return;
    sendInput({ t: "kt", text, ts: nowMs() });
  }

  function handleKeyDown(ev) {
    if (!live) return;
    if (ev.target === hiddenKbd) return;
    if (isEditableTarget(ev.target)) {
      if (ev.key === "Escape" && activePanel) closeSheet();
      return;
    }
    if (activePanel && ev.key === "Escape") {
      ev.preventDefault();
      closeSheet();
      return;
    }
    const key = ev.key;
    if (key === "Control" || key === "Shift" || key === "Alt" || key === "Meta" || key === "OS") {
      return;
    }
    const mods = currentMods(ev);
    const altGraph = ev.getModifierState && ev.getModifierState("AltGraph");
    const mapped = KEY_NAMES[key];
    if (mapped) {
      ev.preventDefault();
      sendKeyTap(mapped, mods);
      return;
    }
    if (key.length === 1) {
      ev.preventDefault();
      if (!ev.ctrlKey && !ev.altKey && !ev.metaKey) {
        sendText(key);
      } else if (altGraph) {
        sendText(key);
      } else {
        sendKeyTap(key.toLowerCase(), mods);
      }
    }
  }

  function handleHiddenInput() {
    if (!live) {
      hiddenKbd.value = "";
      return;
    }
    const value = hiddenKbd.value;
    if (value) {
      sendText(value);
      hiddenKbd.value = "";
    }
  }

  function handleHiddenKeyDown(ev) {
    if (!live) return;
    const mapped = KEY_NAMES[ev.key];
    if (mapped) {
      ev.preventDefault();
      ev.stopPropagation();
      sendKeyTap(mapped, currentMods(ev));
      hiddenKbd.value = "";
    }
  }

  // ------------------------------------------------------------ botoes

  connectForm.addEventListener("submit", (ev) => {
    ev.preventDefault();
    connect();
  });

  discBtn.addEventListener("click", disconnect);
  audioBtn.addEventListener("click", toggleAudio);

  modeBtn.addEventListener("click", () => {
    inputMode = inputMode === "touchpad" ? "touch" : "touchpad";
    savePref(STORAGE_MODE, inputMode);
    cancelAllPointers();
    releaseAll();
    applyMode();
    showToast(
      inputMode === "touchpad"
        ? "Modo touchpad: arraste para mover, toque para clicar, segure para arrastar e use dois dedos para rolar."
        : "Modo toque: o cursor vai direto ao ponto tocado."
    );
  });

  kbdBtn.addEventListener("click", () => {
    closeSheet();
    hiddenKbd.value = "";
    hiddenKbd.focus();
  });

  keysBtn.addEventListener("click", () => openPanel("keys"));
  macrosBtn.addEventListener("click", () => openPanel("macros"));
  settingsBtn.addEventListener("click", () => openPanel("settings"));
  sheetClose.addEventListener("click", closeSheet);
  sheetScrim.addEventListener("click", closeSheet);

  modButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const mod = btn.dataset.mod;
      if (stickyMods.has(mod)) stickyMods.delete(mod);
      else stickyMods.add(mod);
      refreshMods();
    });
  });

  keyButtons.forEach((btn) => {
    btn.addEventListener("click", () => clickSpecialKey(btn.dataset.key));
  });

  macroNewBtn.addEventListener("click", () => openMacroEditor(-1));
  macroCancelBtn.addEventListener("click", showMacroList);
  macroForm.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const name = macroName.value.trim().slice(0, 40);
    const steps = parseMacroText(macroSteps.value);
    if (!name || !steps.length) {
      macroError.textContent = "Dê um nome e pelo menos um passo.";
      return;
    }
    if (steps.length > MACRO_MAX_STEPS) {
      macroError.textContent = `Máximo de ${MACRO_MAX_STEPS} passos.`;
      return;
    }
    const item = { n: name, s: steps };
    if (editingMacro >= 0 && editingMacro < macros.length) {
      macros[editingMacro] = item;
    } else {
      macros.push(item);
    }
    persistMacros();
    showMacroList();
    showToast("Macro salva.");
  });

  latencyBtn.addEventListener("click", () => {
    lowLatency = !lowLatency;
    updateLatencyButton();
    if (!live) return;
    sendInput({ t: "r", latency: lowLatency ? "min" : "normal" });
    showToast(lowLatency ? "Latência mínima ligada." : "Latência mínima desligada.");
  });

  displayBtn.addEventListener("click", () => {
    if (!live) {
      showToast("Conecte-se ao PC primeiro.");
      return;
    }
    displayOff = !displayOff;
    updateDisplayButton();
    sendInput({ t: "display", off: displayOff });
    showToast(displayOff ? "Apagando o monitor do PC…" : "Acendendo o monitor do PC…");
  });

  clipPullBtn.addEventListener("click", pullClipboard);
  clipSendBtn.addEventListener("click", sendClipboardText);
  clipCopyBtn.addEventListener("click", copyClipboardLocal);
  clipAutoBtn.addEventListener("click", toggleClipAuto);

  sensRange.addEventListener("input", () => {
    sensitivity = Math.max(0.5, Math.min(3, Number(sensRange.value) || DEFAULT_SENS));
    sensValue.textContent = sensitivity.toFixed(1).replace(".", ",") + "×";
    savePref(STORAGE_SENS, String(sensitivity));
  });

  monBtn.addEventListener("click", () => {
    if (!screenInfo) return;
    const total = Number(screenInfo.monitors) || 1;
    if (total <= 1) return;
    monitorIndex = (monitorIndex % total) + 1;
    sendInput({ t: "mon", i: monitorIndex });
  });

  fsBtn.addEventListener("click", async () => {
    try {
      if (document.fullscreenElement) {
        await document.exitFullscreen();
      } else {
        await document.documentElement.requestFullscreen();
      }
    } catch (_) {}
  });

  document.addEventListener("fullscreenchange", fitStage);
  window.addEventListener("resize", fitStage);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) fitStage();
  });

  canvas.addEventListener("pointerdown", handlePointerDown);
  canvas.addEventListener("pointermove", handlePointerMove);
  canvas.addEventListener("pointerup", handlePointerUp);
  canvas.addEventListener("pointercancel", handlePointerCancel);
  canvas.addEventListener("contextmenu", (ev) => ev.preventDefault());
  canvas.addEventListener("wheel", handleWheel, { passive: false });

  hiddenKbd.addEventListener("input", handleHiddenInput);
  hiddenKbd.addEventListener("keydown", handleHiddenKeyDown);
  hiddenKbd.addEventListener("blur", () => {
    hiddenKbd.value = "";
  });

  window.addEventListener("keydown", handleKeyDown, { passive: false });

  // Solta botoes do mouse se a janela perder foco durante um arrasto.
  window.addEventListener("blur", () => {
    cancelAllPointers();
    releaseAll();
  });

  // ------------------------------------------------------------ inicializacao

  function init() {
    inputMode = loadPref(STORAGE_MODE, "touch") === "touchpad" ? "touchpad" : "touch";
    macros = loadStoredMacros();
    clipAuto = loadPref(STORAGE_CLIP_AUTO, "0") === "1";
    const storedSens = Number(loadPref(STORAGE_SENS, String(DEFAULT_SENS)));
    sensitivity = Number.isFinite(storedSens)
      ? Math.max(0.5, Math.min(3, storedSens))
      : DEFAULT_SENS;
    sensRange.value = String(sensitivity);
    sensValue.textContent = sensitivity.toFixed(1).replace(".", ",") + "×";

    PRESETS.forEach((preset, index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "preset";
      button.title = `q${preset.quality} • ${(preset.bitrate / 1000000).toFixed(1)} Mbps`;
      const label = document.createElement("span");
      label.textContent = preset.label;
      const detail = document.createElement("small");
      detail.textContent = `${preset.width}px • ${preset.fps} fps`;
      button.append(label, detail);
      button.addEventListener("click", () => applyPreset(index));
      presetGrid.append(button);
      presetButtons.push(button);
    });

    updatePresetButtons();
    updateLatencyButton();
    updateDisplayButton();
    updateClipUi();
    updateAudioUi();
    checkAudioSupport();
    refreshMods();
    applyMode();
    pinInput.focus();
    fitStage();
  }

  init();
})();
