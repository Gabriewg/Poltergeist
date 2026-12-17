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
  const TYPE_STATS = 0x1e;

  const MAX_MESSAGE = 16 * 1024 * 1024;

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
  let approvalTimer = null;
  let toastTimer = null;
  let pendingMove = null;
  let moveRaf = 0;
  const heldButtons = new Set();

  // ------------------------------------------------------------ utilidades

  const clamp01 = (v) => Math.max(0, Math.min(1, v));
  const nowMs = () => Math.round(performance.now());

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

  function setLive(on) {
    live = on;
    canvas.classList.toggle("live", on);
    hud.classList.toggle("hidden", !on);
    overlay.classList.toggle("hidden", on);
    if (!on) {
      cursorCtx.clearRect(0, 0, cursorCanvas.width, cursorCanvas.height);
      stopApprovalCountdown();
      stopPing();
      releaseAll();
      heldButtons.clear();
    }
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
    updateStatsText();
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
      showToast(info.off ? "Monitor do PC apagado." : "Monitor do PC aceso.");
    }
  }

  function handleStats(payload) {
    try {
      const info = JSON.parse(new TextDecoder().decode(payload));
      if (typeof info.rtt === "number" && info.rtt >= 0) {
        lastRtt = info.rtt;
      }
      if (info.fps !== undefined) {
        const parts = [];
        const w = info.w || (screenInfo && (screenInfo.vw || screenInfo.w));
        const h = info.h || (screenInfo && (screenInfo.vh || screenInfo.h));
        if (w && h) parts.push(`${w}×${h}`);
        parts.push(`${Math.round(info.fps)} fps`);
        if (lastRtt > 0) parts.push(`${Math.round(lastRtt)} ms`);
        netStats.textContent = parts.join(" • ");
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
          clip: false,
          latency: "normal",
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

  function releaseAll() {
    if (!live) {
      heldButtons.clear();
      return;
    }
    for (const btn of Array.from(heldButtons)) {
      sendInput({ t: "b", btn, down: false, ts: nowMs() });
    }
    heldButtons.clear();
  }

  function handlePointerDown(ev) {
    if (!live) return;
    if (ev.button === 2) ev.preventDefault();
    const p = eventToNorm(ev);
    try {
      canvas.setPointerCapture(ev.pointerId);
    } catch (_) {}
    if (ev.pointerType === "touch") {
      activePointers.set(ev.pointerId, {
        startX: ev.clientX,
        startY: ev.clientY,
        moved: false,
        nx: p.x,
        ny: p.y,
      });
      moveNow(p.x, p.y);
    } else {
      const btn = btnNames[ev.button] || "left";
      sendButton(btn, true, p.x, p.y);
    }
  }

  function handlePointerMove(ev) {
    if (!live) return;
    const p = eventToNorm(ev);
    if (ev.pointerType === "touch") {
      const info = activePointers.get(ev.pointerId);
      if (!info) return;
      if (Math.hypot(ev.clientX - info.startX, ev.clientY - info.startY) > 8) {
        info.moved = true;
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
    const p = eventToNorm(ev);
    if (ev.pointerType === "touch") {
      const info = activePointers.get(ev.pointerId);
      activePointers.delete(ev.pointerId);
      if (info && !info.moved) {
        moveNow(p.x, p.y);
        const last = Number(canvas.dataset.lastTap || 0);
        const same = Math.hypot(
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
    activePointers.delete(ev.pointerId);
  }

  function handleWheel(ev) {
    if (!live) return;
    ev.preventDefault();
    const dy = -ev.deltaY * 1.2;
    const dx = -ev.deltaX * 1.2;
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
    if (ev.target && ev.target.tagName === "INPUT") return;
    if (ev.target && ev.target.tagName === "SELECT") return;
    if (ev.target === hiddenKbd) return;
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
    if (ev.key === "Enter" || ev.key === "Backspace" || ev.key === "Tab" || ev.key === "Escape") {
      ev.preventDefault();
      ev.stopPropagation();
      const mapped = KEY_NAMES[ev.key] || ev.key.toLowerCase();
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

  kbdBtn.addEventListener("click", () => {
    hiddenKbd.value = "";
    hiddenKbd.focus();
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
  window.addEventListener("blur", releaseAll);

  pinInput.focus();
  fitStage();
})();
