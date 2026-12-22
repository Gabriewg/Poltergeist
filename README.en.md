<p align="center">
  <img src="banner.jpg" alt="Poltergeist" width="100%">
</p>

# Poltergeist

**English** · [Português](README.md)

[![License: AGPL v3+](https://img.shields.io/badge/license-AGPL--3.0--or--later-7E1836.svg)](LICENSE)
[![Server: Python 3.10+](https://img.shields.io/badge/server-Python%203.10%2B-3776AB.svg)](#requirements)
[![Client: Android 10+](https://img.shields.io/badge/client-Android%2010%2B-3DDC84.svg)](#requirements)
[![Platform: Windows 10/11](https://img.shields.io/badge/server-Windows%2010%2F11-0078D4.svg)](#requirements)

Remote control of a Windows PC from an Android phone — **no cloud, no account, no
internet required**. A Python server on the PC captures the screen and streams it
over TCP/TLS; a native Android app renders the video and turns touches and keys
into real mouse and keyboard input.

Works over **Wi-Fi** (same network) or **USB** (faster and more stable, using
`adb reverse`). For access from anywhere, the recommended path is
[Tailscale](https://tailscale.com/), which creates a private WireGuard VPN
between the devices.

```
 phone (APK)                         PC (server.py)
 ┌────────────────┐   TCP 8765      ┌──────────────────────┐
 │ video + touch  │ ──────────────▶ │ events → SendInput   │
 │ RemoteView     │ ◀────────────── │ JPEG ← screen capture│
 └────────────────┘                 └──────────────────────┘
        ▲                                     ▲
        └──────── UDP 8766 (discovery) ───────┘
```

## Windows app (Poltergeist.exe)

The recommended way to run it on the PC is the **Poltergeist.exe** desktop app: a
single dark window (black + wine) with the server switch, pairing QR, PIN, paired
devices and live sessions — no `.bat` files and no console.

1. Download `Poltergeist.exe` from
   [Releases](https://github.com/Gabriewg/Poltergeist/releases).
2. Verify the SHA-256 (the release also ships `Poltergeist.exe.sha256` and
   `PoltergeistService.exe.sha256`):

   ```powershell
   Get-FileHash .\Poltergeist.exe -Algorithm SHA256
   Get-FileHash .\PoltergeistService.exe -Algorithm SHA256   # if you use the service
   ```

   > **Windows warning:** because `Poltergeist.exe` has no paid code-signing
   > certificate, SmartScreen may show *"Windows protected your PC"* and some
   > antivirus tools may flag it. That is expected for an unsigned portable
   > program. Check the SHA-256 above; if it matches, click **More info → Run
   > anyway**.

3. Double-click it. On first run the window asks for a PIN and creates the TLS
   certificate; the server starts enabled.

The release also ships **`PoltergeistService.exe`** (optional): it is the service
that mirrors the UAC to the phone and allows controlling elevated windows. Only
install it if you want that; in an **elevated console**, in the folder with both
`.exe` files:

```powershell
.\PoltergeistService.exe --install
```

It copies the binaries to `C:\Program Files\Poltergeist` and registers the
service. The switches live in
[`docs/servico-windows.md`](docs/servico-windows.md).

Closing the window minimizes it to the tray; use **Sair (Quit)** in the tray menu
or the window footer to stop the server.

### Android: the app

Download `Poltergeist-<version>.apk` from the same
[Releases](https://github.com/Gabriewg/Poltergeist/releases) page and install it
on the phone (sideload). The app requires **Android 10+ (API 29)**, the minimum
version with TLS 1.3. Older devices refuse the installation on purpose, because
without TLS there is no secure connection.

The app warns when a new version is available (daily check of the public GitHub
API), but it **only opens the official releases page in the browser** — it never
downloads or installs anything by itself.

The APK is signed with the project's private release key, kept in **GitHub
Secrets** (never in the repository): a new version installs **over** the
previous one. The exception is anyone who installed **2.0.0**, which used a key
that became public: uninstall once (this erases the pairing saved in the app)
and install 2.0.1 or newer.

### Where the data lives

The executable bundles **no secrets**. PIN, certificate, devices and logs are
created in `%LOCALAPPDATA%\Poltergeist` on first run. Set `POLTERGEIST_DATA_DIR`
to use another folder (portable mode or tests).

If you already used the old name (**PocketDesk**), nothing is lost: on first run
the app copies `%LOCALAPPDATA%\PocketDesk` into the new folder (PIN, certificate
and paired devices included) and logs it. The old folder is kept as a backup;
delete it once you are sure. `POCKETDESK_DATA_DIR` is still accepted too.

If you had the old app (`com.localcontrol`), you can uninstall it: it is a
separate package and shares no data with the new one.

If you used to run the server from Python, its data lives in `server/` (PIN,
certificate and devices) and is separate from the executable's folder: after
switching to `Poltergeist.exe` the app reports a different key ("Possible
interception") and offers **Re-pair** — accept only because you made the change
yourself.

Old QR links (`localcontrol://...`) and the previous APK keep working: the app
accepts both schemes and the server still answers the old UDP discovery magic.
Only the new link, `poltergeist://`, is generated from now on.

## What this project demonstrates

This is a self-contained, end-to-end systems project: two codebases, a custom
wire protocol, applied cryptography, Windows internals and a custom Android
rendering/gesture layer. No remote-desktop framework (VNC, RDP, WebRTC) is used.

| Area | What was built |
|---|---|
| **Windows internals (Python/ctypes)** | `SendInput` injection with absolute/relative mouse and Unicode keys; DXGI Desktop Duplication capture via `dxcam`; GDI fallback via `mss`; DPI awareness; `OpenInputDesktop` + token-elevation checks to detect secure desktop and UIPI-protected windows |
| **Concurrent networking** | `asyncio` TCP server, per-client streaming tasks, explicit backpressure (frame dropping instead of latency growth), keepalive and PING/PONG latency measurement |
| **Applied cryptography** | TLS 1.3 with ECDSA P-256, SPKI pinning, PBKDF2-HMAC-SHA256 PIN storage, HMAC challenge-response (the PIN never travels), single-use QR pairing tokens, per-device 32-byte credentials, constant-time comparison |
| **Protocol design** | Length-prefixed binary framing with a type byte, JSON control messages, binary video payloads, strict 64 KB inbound limit, 5 s handshake timeout, forward-compatible optional fields |
| **Android / Kotlin** | Custom `View` for video rendering and gestures (pinch zoom, pan, absolute/touchpad modes), `SSLSocket` with a custom `X509TrustManager` that pins the SPKI, hand-written PBKDF2 for API 24 compatibility, QR scanning with ZXing |
| **Reliability** | Automatic GPU→GDI fallback and DXGI re-creation, capture paused on secure screens, watchdog that restarts a stuck capture in a new generation, connection survival through UAC/lock/login, hysteresis-based state detection, graceful degradation on capture failure |
| **Testing** | 646 automated checks without a phone: pairing, files, clipboard, audio, H.264 pipeline, encoder (H.264/HEVC, latency profile, color conversion), cursor, stats, reconnect, touchpad-only mode (video off, UAC frame tag), power, macros, MagicDNS, trusted HTTPS and the 157 Windows service checks - plus an integration suite (TLS, replay, oversized frames, handshake timeout, persistent IP blocking, no-TLS policy) and a headless client that exercises the full pipeline without a phone |

## Features

- **Desktop app (`Poltergeist.exe`)**: server switch, pairing QR, PIN, paired
  devices and live sessions in one dark window.
- JPEG screen streaming with quality, resolution and FPS adjustable in real time.
- **H.264** video by default (MediaCodec on the phone; QSV/NVENC/AMF/libx264
  on the PC, preferring a hardware encoder) and **HEVC** only as the explicit
  **Data saver** option (menu **⋯**), enabled only when the PC has a hardware
  HEVC encoder and the phone can decode HEVC, with automatic fallback to H.264
  and then JPEG (see
  [H.264/HEVC video](#h264hevc-video-optional-with-fallback)).
- **DXGI Desktop Duplication** capture (GPU, ~8 ms/frame) with automatic fallback
  to **GDI** (`mss`, ~33 ms).
- Mouse (absolute and touchpad), keyboard, scrolling, right click, drag and zoom.
- **Special keys** (Esc, Tab, Win, arrows, PrtSc and **F1–F12**) in a panel that
  scrolls horizontally.
- **Macros**: a named sequence of keys, text and pauses that runs on the PC with
  one tap. Saved on the phone and sent as a single `INPUT` message, so the PC
  executes the steps in order without the network delay between them.
- **Favorite macros bar**: star macros in **⋯ → Macros** or tick **Favorite on
  the fixed bar** in the editor; favorites appear as borderless buttons in list
  order, scroll horizontally and run with one tap. The bar sits above the bottom
  bar (or at the bottom edge when the bottom bar is hidden) and hides when there
  are no favorites, in PiP, in touchpad-only mode, with the keyboard or gamepad
  on, or during UAC.
- **PiP (Picture-in-Picture)**: the **PiP** button at the top or Home/Recent
  Apps opens the video in a small window to keep watching the PC while using
  another app. PiP keeps only video and PC sound (if on), without controls or
  macros; reconnect and UAC requests show a compact notice and the UAC decision
  happens when expanding. PiP is not available in touchpad-only mode.
- **Multi-monitor** support.
- **Automatic discovery** of the PC on the local network (UDP broadcast).
- **Web client in the browser**: open `https://PC-IP:8765/` on the phone or
  computer (accept the local certificate), enter the PIN and control the PC
  from the browser: touch/touchpad with gestures, keyboard and special keys,
  macros, settings (presets, minimum latency, sensitivity, monitor), clipboard
  and PC audio — HTTP/HTTPS and WebSocket on the app's same TLS port (ALPN
  `http/1.1`), JPEG video and the same trust controls, blocking, travel mode
  and session limits. With **Tailscale**, enable **trusted HTTPS** in the PC
  window to open the `.ts.net` name without the browser certificate warning.
- **Wake-on-LAN**: the server announces physical NIC MACs in `SCREEN` and UDP
  discovery; the app stores them per profile and the **Wake PC (Wake-on-LAN)**
  button sends the magic packet in broadcast (ports 9 and 7) to wake a powered
  off PC on the same network.
- **Trust controls**: optional approval on the PC (with temporary trust),
  block by device/IP, simultaneous-session and duration limits, travel mode
  (Tailscale/USB only), new-network alerts on the PC and phone, biometric
  unlock when connecting and a pending-approval countdown in the app.
- **Last PC in one tap**: the home screen remembers the name, mode and last
  session of each profile and reconnects with one tap; **Network**/**USB** swap
  the address without retyping the IP.
- **Ghost avatar per profile**: **Customize ghost** on the home screen picks one
  of 10 ghosts (Classic, Coffee, Skull, Cowboy, Energetic, Happy, DJ, Stylish,
  Nerd, Angry). The choice is saved for **Home** and **Away** separately and
  shows up on the home cover, on the last-PC card avatar and on the bubble that
  confirms the switch; without a saved choice the profile uses **Classic**.
- **Recent PCs** (up to 8, local only): **⋯ → Recent PCs** or the **Recent PCs**
  button on the connect screen — one tap reconnects, long press removes. USB
  sessions are not listed because the address is the same for any PC.
- **Tailscale name (MagicDNS)**: the server reads its own `Self.DNSName` once and
  announces it as `dns` in `SCREEN`; the app stores it and offers **Connect by
  Tailscale name** for PCs whose `100.x.y.z` address changes. Without
  Tailscale, the CLI or within the timeout, the field is simply absent.
- **QR pairing** with a single-use token (2–5 min): the app scans the QR, pins the
  PC's public key and receives a device credential — no PIN typing, no manual
  fingerprint comparison.
- **Two-way file transfer** (PC ↔ phone) without cloud: a dedicated TLS channel
  on the same port, resumable `.part`, verified SHA-256 and a bandwidth cap
  that does not hurt the video. The phone sends through the Android picker
  (SAF) and receives into `Download/Poltergeist`; the PC receives into
  `Downloads\Poltergeist`. Up to 5,000 files per batch (a whole folder tree at
  once), with one summary at the end instead of one notification per file.
- **Two-way clipboard sync** (text, up to 16 KiB): the **Clip** button sends the
  text copied on the phone, fetches the PC text and toggles automatic sync in
  both directions. The automatic path skips text that just arrived (anti-echo) and
  does not dump whatever was already copied before connecting.
- **PC sound on the phone** (opt-in per session): the **PC sound** item captures
  the PC output through **WASAPI loopback**, encodes **Opus 48 kHz/stereo**
  (64 kbps, 20 ms frames) and plays it with `MediaCodec`/`AudioTrack`. It starts
  off; late packets are dropped instead of adding latency, and with no output
  device the session continues with video only.
- **Per-device credential** (`devices.json`): later connections skip the PIN, and
  each device can be revoked on the PC, which drops its open session (control
  and files) immediately.
- **TLS 1.3** with an ECDSA P-256 certificate and public-key pinning in the app.
- **Challenge-response PIN**: the PIN never crosses the wire; the app signs a
  nonce with HMAC-SHA256 and the server stores only the derived key (PBKDF2).
- **Active-connection warning on the PC**: tray icon turns red, a notification
  appears and the log records `>>> CONEXAO ATIVA` when someone connects.
- **Protected-screen warning**: detects UAC, lock screen, login screen and
  elevated windows and shows a banner in the app without dropping the session.
  Capture pauses during the secure screen and resumes on its own; if a native
  call hangs for more than 4 s, a watchdog dumps the thread stacks to the log
  and restarts capture. An admin request also vibrates the phone and, when the
  app is in the background, posts a notification; tapping it opens the
  confirmation right away, each request needs a new decision and the app never
  answers on its own.
- **Semantic UAC card** (opt-in Windows service): with the `uac` switch on, the
  helper reads `consent.exe` through UI Automation (program, publisher, path and
  the real buttons) and the phone shows a card with **Deny** (one tap) and
  **Approve** (hold for 1 s). The decision invokes the real Windows button and is
  bound to the token of the request the app saw, so a new prompt invalidates the
  previous decision. Each prompt accepts at most 3 decisions, 1 s apart, and
  expires after 60 s; everything is audited. The UAC-mode banner can be dismissed
  with a tap; it returns on the next connection or when the mode is toggled back
  on.
- **Idle shutdown of the privileged mode**: `PoltergeistService.exe --set-idle MIN`
  (0/`off` disables) writes `enabled=false` in the broker after `MIN` minutes
  without a client or pipe traffic. The phone cannot turn it back on.
- **Rate limiting** per IP and globally, with progressive delay and blocking that
  survives restarts.
- **User-chosen quality**: the app preset (or the web client setting) defines
  resolution, JPEG quality, fps and bitrate; the server applies exactly those
  values and never changes quality on its own. The RTT the app sends with each
  ping is used only for diagnostics.
- **Minimum latency** (menu **⋯**, saved in the app): optional profile that keeps
  the encoder from queueing (`async_depth=1` on QSV H.264/HEVC) and requests a
  keyframe when toggled; old apps stay on the default profile.
- **Data saver (optional HEVC)** in menu **⋯**: persisted preference that is
  only available when the PC has a hardware HEVC encoder and the phone can
  decode HEVC; with automatic fallback to H.264/JPEG, **instant reconnect**
  (capture and encoder survive a drop for 10 s and the last IDR/IRAP is
  cached), **60 Hz cursor independent of video**, **coalesced input** on the
  app and a **diagnostics HUD** in menu **⋯** (fps, kbps, costs, queue, RTT
  and resolution from the PC, plus the input RTT measured on the phone).
- **PC awake and monitor under control**: while a session is authenticated
  Windows neither sleeps nor turns the monitor off for idle; the **Turn PC
  screen off** / **Turn PC screen on** item (menu **⋯**) controls the physical
  monitor.
- Flow control: on a slow network the server **drops frames** instead of
  accumulating latency.
- The app is almost dependency-free: ZXing (plus `androidx.core`) only for QR
  scanning; everything else uses Android APIs.

## Design decisions and trade-offs

- **Custom protocol instead of VNC/RDP.** The goal was to learn and control the
  whole pipeline: capture, encode, transport, input injection. A ~10-message
  protocol keeps the server small and the latency predictable.
- **H.264 over TCP when available, JPEG fallback.** JPEG is stateless and
  cheap to encode; TCP gives ordering and reliability on LAN/USB without a
  jitter buffer. When the app advertises MediaCodec support and the server has a
  working H.264 encoder (PyAV, hardware preferred), the stream uses H.264
  without losing the JPEG path. HEVC is opt-in ("Data saver") and requires a
  hardware HEVC encoder on the PC plus HEVC decoding on the phone. The fallback
  is automatic.
- **Frame dropping under backpressure.** Reading the transport buffer size lets
  the server skip frames when the client cannot keep up, keeping latency flat
  instead of growing a queue.
- **Pin the SPKI, not the certificate.** Renewing the certificate with the same
  `key.pem` does not require re-pairing, while a real key change still triggers a
  visible MITM warning and blocks the connection.
- **Challenge-response instead of sending the PIN.** Even inside TLS, the PIN is
  never transmitted. The server stores a PBKDF2 hash, so a leaked `pin.txt` does
  not reveal the PIN.
- **Fail visible, never silent.** UAC/lock/elevated-window states are detected and
  surfaced as a non-fatal banner, so the user knows the session is alive but
  Windows is blocking input.

## Repository layout

```
.
├── server/                     # Python server (Windows)
│   ├── app.py                  # desktop window (Poltergeist.exe)
│   ├── desktop/                # theme, widgets, host, tray and dialogs
│   ├── server.py               # TCP/TLS, capture, protocol, discovery, pairing
│   ├── h264.py                 # H.264/HEVC encoding (PyAV: QSV/NVENC/AMF/x264; HEVC hardware only)
│   ├── power.py                # keeps the PC awake and turns the monitor off/on
│   ├── files.py                # file channel (protocol, .part, SHA-256, bandwidth)
│   ├── clipboard.py            # Windows clipboard (ctypes, text only)
│   ├── audio.py                # PC sound (WASAPI loopback + Opus via PyAV)
│   ├── magicdns.py             # PC name on Tailscale (MagicDNS)
│   ├── tailscale_cert.py       # trusted HTTPS certificate via `tailscale cert` (optional)
│   ├── security.py             # PIN (PBKDF2), HMAC challenge, tokens, devices, TLS
│   ├── securelink.py           # secure-screen service client (local pipe)
│   ├── stallwatch.py           # stall watchdog (thread stacks + new capture generation)
│   ├── service/                # SYSTEM service: broker, UAC agent, config and pipe
│   ├── tray.py                 # console-mode system tray icon
│   ├── wininput.py             # mouse/keyboard injection via SendInput
│   ├── iniciar.bat             # opens the window (--console for the old mode)
│   ├── definir-pin.bat         # sets/changes the PIN in the terminal (console mode)
│   ├── autostart.bat           # background execution (used by the .vbs)
│   ├── iniciar-oculto.vbs      # starts the server without a window (legacy)
│   ├── instalar-autostart.bat  # shortcut in the Windows Startup folder (legacy)
│   ├── liberar-firewall.ps1    # opens ports 8765/TCP and 8766/UDP
│   ├── build-exe.bat           # builds dist/Poltergeist.exe + SHA-256
│   ├── build-service.bat       # builds PoltergeistService.exe + SHA-256
│   ├── Poltergeist.spec        # PyInstaller recipe (app)
│   ├── PoltergeistService.spec # PyInstaller recipe (service)
│   ├── gerar_icone_exe.py      # builds .ico and brand.png from icon.jpg
│   ├── test_client.py          # headless test client (no phone needed)
│   ├── test_files.py           # file-channel tests (no phone needed)
│   ├── test_clip.py            # clipboard tests (no phone needed)
│   ├── test_audio.py           # audio tests (WASAPI format and Opus)
│   ├── test_pipeline.py        # H.264 pipeline tests (secure pause, watchdog, camera)
│   ├── test_encoder.py         # H.264/HEVC encoder, latency profile and color conversion
│   ├── test_power.py           # keep-awake and monitor off/on tests
│   ├── test_cursor.py          # cursor independent of video tests
│   ├── test_stats.py           # diagnostics tests (STATS and INPUT_ACK)
│   ├── test_reconnect.py       # instant reconnect and IDR cache tests
│   ├── test_macro.py           # macro tests (custom shortcuts)
│   ├── test_magicdns.py        # Tailscale MagicDNS name tests
│   ├── test_tls_cert.py        # trusted HTTPS (Tailscale/Let's Encrypt and SNI) tests
│   ├── test_pair.py            # QR pairing and device-credential tests
│   ├── test_service.py         # Windows service tests (phases 1 to 4)
│   ├── test_version.py         # version matches server, exes, app and changelog
│   ├── bench*.py               # capture/encoding benchmarks
│   └── requirements.txt
├── android/                    # Android app (Kotlin)
│   ├── app/src/main/java/io/github/gabriewg/poltergeist/
│   │   ├── MainActivity.kt     # UI, profiles, pairing/MITM handling
│   │   ├── RemoteClient.kt     # TLS, handshake, video receiving
│   │   ├── VideoDecoder.kt     # H.264/HEVC decoding via MediaCodec
│   │   ├── AudioPlayer.kt      # Opus decoder (MediaCodec) and AudioTrack output
│   │   ├── FileClient.kt       # file channel (send/receive and resume)
│   │   ├── FileTransferService.kt # foreground service + progress notification
│   │   ├── Pairing.kt          # poltergeist:// link and token parser
│   │   ├── LocalCrypto.kt      # PBKDF2, HMAC, SPKI fingerprint
│   │   ├── PinningTrustManager.kt # trusts only the paired public key
│   │   ├── RemoteView.kt       # video drawing and gestures
│   │   ├── StarfieldView.kt    # home screen animated background
│   │   └── Discovery.kt        # UDP server discovery
│   ├── gerar_icone.py          # generates icons from icon.jpg
│   ├── build-apk.bat           # builds the debug APK
│   ├── instalar-apk.bat        # installs on the phone via adb
│   └── gradlew(.bat)           # Gradle Wrapper (pinned version)
├── docs/                       # static site and Windows service docs
├── .github/dependabot.yml      # automated pip and Gradle updates
├── .github/workflows/release.yml # builds the exe, the APK and the SHA-256
├── icon.jpg                    # source image for the app icon
├── conectar-usb.bat            # sets up the USB tunnel (adb reverse)
├── SECURITY.md                 # threat model and reporting channel
├── CONTRIBUTING.md
├── CHANGELOG.md
└── LICENSE
```

## Requirements

| Part | Requirements |
|---|---|
| Server | Windows 10/11. `Poltergeist.exe` bundles everything; to run from Python, 3.10+ (dependencies are installed by `iniciar.bat`) |
| App | **Android 10+** (API 29), the minimum version with TLS 1.3; older versions refuse the installation |
| Building the app | JDK 17 and Android SDK (API 34); Gradle 8.7 is downloaded by the wrapper |

## Quick start

### 1. Run the server on the PC

The recommended path is **`Poltergeist.exe`** (see
[Windows app](#windows-app-poltergeistexe)): the window starts the server, shows
the QR, creates the PIN on first run and warns you when someone connects.

For development, double-click **`server/iniciar.bat`** (opens the same window) or
use `iniciar.bat --console` for the old terminal mode. Manually:

```powershell
cd server
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\pythonw.exe app.py                # desktop window
.venv\Scripts\python.exe server.py --set-pin    # PIN in the terminal (console mode)
.venv\Scripts\python.exe server.py              # console server
```

In console mode `--set-pin` asks for the PIN twice (it never goes into shell
history). The server prints its version, IP addresses, the public-key
fingerprint and the pairing QR:

```
[2026-01-01 12:00:00] versao 2.8.0
[2026-01-01 12:00:00] TLS 1.3 ativo (certificado ECDSA P-256).
[2026-01-01 12:00:00] impressao digital da chave publica (confira no app):
[2026-01-01 12:00:00]   nkIw NS/a dvHD L5Fg ipLe G0/t /KuQ B7Lm 7bgt TohR vYc=
[2026-01-01 12:00:00] ouvindo em 192.168.0.10:8765
[2026-01-01 12:00:00] pronto. Abra o app no celular e conecte.
```

The fingerprint is that of the **public key (SPKI)**, not the whole certificate.
If you renew the certificate while keeping `key.pem`, the app does not need to
re-pair.

#### Options

The desktop window accepts `--port`, `--discovery-port` and `--no-gpu`; everything
else (PIN, devices, QR, autostart) is done in the window. `server.py` keeps the
console options:

| Option | Default | Description |
|---|---|---|
| `--port` | `8765` | TCP port |
| `--discovery-port` | `8766` | UDP discovery port |
| `--bind` | `0.0.0.0` | Listen interface |
| `--monitor` | `1` | Initial monitor (1 = primary) |
| `--set-pin` | — | Sets/changes the PIN and exits |
| `--no-tls` | — | Disables TLS (**diagnostics only**; requires an 8+ character PIN) |
| `--cert` / `--key` | `cert.pem` / `key.pem` | Alternative certificate/key pair |
| `--width` | `1600` | Initial video width |
| `--quality` | `70` | Initial JPEG quality |
| `--fps` | `30` | Initial FPS |
| `--video` | `auto` | `auto` (H.264 by default with a hardware encoder when available; HEVC only as "Data saver" requested by the app), `h264`, `hevc` (preferred, requires hardware HEVC) or `jpeg` |
| `--encoder` | `auto` | `auto`, `h264_qsv`, `h264_nvenc`, `h264_amf`, `libx264`, `hevc_qsv`, `hevc_nvenc` or `hevc_amf` |
| `--no-gpu` | — | Forces GDI (`mss`) capture instead of DXGI |
| `--pair-ttl` | `180` | QR validity in seconds (30–600) |
| `--no-qr` | — | Does not show the QR at startup (press `q` in the console) |
| `--qr-open` | — | Opens `pair.png` in the image viewer at startup |
| `--no-tray` | — | No tray icon (warnings only in the console) |
| `--forget-devices` | — | Revokes all paired devices and exits |

#### Local files (all git-ignored)

With `Poltergeist.exe` these files live in `%LOCALAPPDATA%\Poltergeist`; when run
from Python they stay in `server/`:

| File | Contents |
|---|---|
| `pin.txt` | salt + derived PIN key (PBKDF2-HMAC-SHA256, 210k iterations). **Does not contain the PIN.** |
| `cert.pem` | self-signed ECDSA P-256 certificate, 5-year validity |
| `key.pem` | private key (permissions restricted to your account) |
| `trusted.pem` | Let's Encrypt certificate for the MagicDNS name from `tailscale cert` (optional; used only for `.ts.net` SNI) |
| `trusted.key` | private key for the trusted certificate (restricted permissions) |
| `auth_state.json` | PIN attempts/blocks (persist across restarts) |
| `devices.json` | paired-device credentials (ID + 32-byte key) |
| `trust.json` | trust controls: approval, temporary trust, blocks, limits, travel mode and known networks (git-ignored) |
| `pair.png` | last pairing QR from console mode (delete it after use) |
| `server.log` | rotating log with date/time and IP of every failure |

PIN policy: **with TLS** (default) the minimum is 4 characters; **without TLS**
(`--no-tls`) it is **8 characters**, and the server refuses to start otherwise.

### 2. Build the Android app

To just use it, download the APK from the release (see
[Android: the app](#android-the-app)). The rest of this section is for building:

```powershell
cd android
.\build-apk.bat
```

Output: `android/app/build/outputs/apk/debug/app-debug.apk`.

```powershell
adb install -r android\app\build\outputs\apk\debug\app-debug.apk
```

You can also open `android/` in Android Studio and use **Build → Build APK(s)**.

### 3. Connect

**QR pairing (recommended).** With the server running, the QR appears in the
window (in console mode it is also saved as `server/pair.png`). In
the app, tap **Pair with QR Code** and point the camera — or paste the link. The
app verifies the PC's public key, proves the token and receives a device
credential; from then on it connects without a PIN.

The QR is valid for **180 seconds** (adjustable with `--pair-ttl`, 30–600) and can
be used **once**. The link format is:

```
poltergeist://192.168.0.10:8765?v=1&fp=<SPKI base64url>&t=<token>&n=<PC>
```

**USB.** Enable USB debugging, connect the cable, run `conectar-usb.bat` on the
PC (`adb reverse tcp:8765 tcp:8765`) and connect to `127.0.0.1:8765` in the app.

**Wi-Fi.** Same network; tap **Scan network** (UDP discovery) or type the IP shown
by the server.

**From anywhere.** Use Tailscale on both devices and the PC's `100.x.y.z` address
with the **Away** profile. Never expose port 8765 on the router. For frequent
remote use, enable **Travel mode (Tailscale/USB only)** in the PC's **CONFIANÇA**
card: the server then accepts only Tailscale or USB (`127.0.0.1`) connections,
silences LAN discovery and uses the Tailscale IP in the pairing QR. The app warns
**"Nova rede"** when the phone changes network (Wi-Fi ↔ mobile or Tailscale
on/off) and suggests the Away profile/Tailscale when needed. On the PC, a paired
device connecting from a new IP shows a **"Nova rede"** notice in the window and
tray without blocking; the first IP is recorded silently in `trust.json`. If
`100.x.y.z` is unreachable, check Tailscale is online on both ends, Android
battery optimization for Tailscale and the Windows firewall on the Tailscale
network; the MagicDNS name from `SCREEN` is a stable fallback.

**Web client (browser).** Open `https://PC-IP:8765/` on the phone or computer
and accept the local certificate warning (the certificate is self-signed; the
connection is still protected by TLS 1.3). Enter the PC PIN, pick quality/FPS
and tap **Connect**. The web client uses JPEG only, draws screen and cursor on
`<canvas>`, sends mouse/touch, scrolling, right click, keyboard and monitor
switching, and shows pending approval on the PC with a countdown. Under the
hood the browser speaks HTTP/HTTPS and WebSocket on the app's same port (ALPN
`http/1.1`), so PIN, blocking, approval, travel mode, session limits and
new-network alerts are the same as in the app. TLS is required (`--no-tls` has
no web client) because browser WebCrypto only works in a secure context. The
desktop window has **Open in browser** and the **IN THE BROWSER** row to copy
the address.

To open it **without the browser certificate warning**, use **Tailscale**:

1. Turn Tailscale on for the PC and the phone (same account) and enable
   **HTTPS Certificates** in the Tailscale admin panel
   (`https://login.tailscale.com/admin/dns`). Without it, `tailscale cert`
   replies that the account does not support TLS certificates.
2. In the PC window, **SERVER** card, click **Ativar HTTPS confiável**. The
   server asks Tailscale for a Let's Encrypt certificate for the MagicDNS name
   (`<pc>.<tailnet>.ts.net`), checks name/key/validity and stores it in
   `trusted.pem`/`trusted.key` (renewed automatically near expiry).
3. Open `https://<pc>.<tailnet>.ts.net:8765/` in the browser: the server
   presents that certificate only when the browser requests that name via SNI.
   IP connections and the Android app stay on the self-signed certificate with
   SPKI pinning, so already-paired devices need no change. The same modal can
   renew or remove the certificate and shows days left; without it everything
   works as before (accepting the local warning).

The bottom bar holds **Touch/Touchpad**, **Sound**, **Keyboard**, **Keys**,
**Macros** and **Settings**. Touchpad mode follows the app (tap = click, hold =
drag, two fingers = scroll, double tap = double click, two-finger tap = right
click) with 0.5×–3.0× sensitivity saved in the browser. **Keys** has sticky
modifiers (Ctrl/Alt/Shift/Win) and special keys; **Macros** creates, edits and
runs shortcuts in the app's format (up to 24 steps, `wait:` and `text:`);
**Settings** switches preset/FPS, turns on minimum latency, turns the PC monitor
off/on, and sends or pulls clipboard text. With automatic sync on, text copied
on the PC fills the browser field (the browser cannot read the local clipboard
without a gesture, so sending from browser to PC stays manual). **Sound**
streams PC audio as Opus to the browser's WebCodecs when supported. Wake-on-LAN,
file transfer and the app's UAC cards are out of scope for the web client.

If the page opens **unstyled** (plain text, gray buttons), make sure you are on
`https://PC-IP:8765/` and not opening `server/web/index.html` directly from
Explorer; reload with **Ctrl+F5**. To check, open
`https://PC-IP:8765/style.css`: it should show the CSS source, not a 404.

**Wake the off PC (Wake-on-LAN).** Once connected with the PC on, the server
announces the physical NIC MACs (Ethernet/Wi-Fi) in `SCREEN` and UDP discovery;
the app stores them per profile and shows **Wake PC (Wake-on-LAN)** on the home
screen. Tap it with the phone on the **same Wi-Fi/Ethernet network**: the app
sends the magic packet in broadcast on ports 9 and 7. For the PC to actually
wake up:

- enable **Wake on LAN / Power on by PCI-E (PME)** in BIOS/UEFI;
- on Windows enable **Wake on Magic Packet** in the adapter properties (Device
  Manager → Network adapter → Advanced) and allow the adapter to wake the
  computer;
- if the PC does not wake from a full shutdown, disable Windows **Fast Startup**
  (Control Panel → Power Options → Choose what the power buttons do → Change
  settings that are currently unavailable);
- only physical NIC MACs are announced (virtual adapters, VPN, Tailscale,
  Bluetooth and tunnels are skipped).

WOL only works on the local network (it does not cross Tailscale/4G) and the PC
must be shut down in S5 or suspended with the NIC still powered.

## Wire protocol

Every message in both directions:

```
[4 bytes: big-endian length][1 byte: type][payload]
```

The same TLS port also serves the **web client**: browsers negotiate ALPN
`http/1.1` and get HTTP/HTTPS + WebSocket on `/ws`, which inside uses the same
binary protocol above (`HELLO {"v":5,...,"mac"}` with `video:["jpeg"]`); clients
without ALPN (Android app and old clients) stay on the plain binary protocol.
The web client does not use H.264/HEVC.

| Type | Direction | Payload |
|---|---|---|
| `0x01` VIDEO | server → app | `[2 bytes cursorX][2 bytes cursorY][JPEG]` |
| `0x02` SCREEN | server → app | JSON `{name, version, w, h, monitor, monitors, tls, codec, encoder, data_saver_ok?, data_saver?, fps, bitrate, vw, vh, files_ok?, files?, clip_ok?, audio_ok?, secure_ok?, secure_uac_ok?, secure_uac_input_ok?, secure_elevated_input_ok?, secure_idle_minutes?, dns?, wol_macs?}` |
| `0x03` CURSOR | server → app | `[2 bytes cursorX][2 bytes cursorY]` (cursor only, ~60 Hz independent of video) |
| `0x10` HELLO | app → server | JSON `{v:5, name, width, quality, fps, bitrate, video, hevc_decode?, data_saver?, clip?, clip_auto?, latency?, mac}` + `pid` (QR) or `device`; `video` lists `h264`/`jpeg` and only includes `hevc` when "Data saver" is on; `hevc_decode` reports that the phone can decode HEVC |
| `0x11` INPUT | app → server | Event JSON (`{"t":"audio","on":bool}` and `{"t":"macro","s":[…]}` included); `{"t":"r",...,"video":"h264"\|"hevc"\|"jpeg","latency":"min"\|"normal"}` reconfigures; `{"t":"key"}` requests IDR/IRAP; `{"t":"display","off":bool}` turns the monitor off/on; `{"t":"ping","ts","rtt"}` measures latency; `ts` on `b`/`c`/`s`/`k`/`kt` triggers `INPUT_ACK` |
| `0x12` INFO | server → app | JSON `{warn?, on?, control?, uac?, uac_req?, error?}` (non-fatal warning or fatal error) |
| `0x13/0x14` PING/PONG | both | JSON `{ts}`; the new app sends `{"t":"ping","ts","rtt"}` in `INPUT` and gets the PONG with `{ts}` |
| `0x15` CHALLENGE | server → app | JSON `{v, kdf, iter, salt, nonce, auth}` |
| `0x16` PAIR_OK | server → app | JSON `{v, id, key, name}` (device credential, pairing only) |
| `0x17` VIDEO_H264 | server → app | `[2 bytes cursorX][2 bytes cursorY][1 byte flags][Annex-B]` (bit0 = keyframe); carries H.264 or HEVC according to `codec` in `SCREEN` |
| `0x18` VIDEO_CONFIG | server → app | H.264: `[2 bytes width][2 bytes height][SPS/PPS Annex-B]`; HEVC: `[2 bytes width][2 bytes height][0x01][VPS/SPS/PPS Annex-B]` |
| `0x19` FILE_READY | server → app | JSON `{ok, max, chunk, rate, dir, resume}` |
| `0x1A` CLIP | both | JSON `{"text":...}` (text both ways), `{"pull":true}` (asks for the PC text), `{"auto":bool}` (automatic sync); answers `{"ok":true}`, `{"text":...}`, `{"empty":true}` or `{"error":...}` |
| `0x1B` UAC | both | server → app: `{"t":"info","info":{...}}` with the `consent.exe` details (`token, pid, title, program, publisher, path, texts, buttons, can_decide, approve, deny, expires_in, reason`) or `{"t":"result", ok, code, msg}`; app → server: `{"t":"refresh"}` or `{"t":"decide","approve":bool,"token":...}` |
| `0x1C` AUDIO | server → app | Opus packet (48 kHz, 20 ms, 64 kbps) |
| `0x1D` AUDIO_CFG | server → app | JSON `{ok, rate, ch, codec, frame_ms}` or `{ok:false, error}` |
| `0x1E` STATS | server → app | JSON every 1 s `{fps, target, kbps, bitrate, enc_ms, cap_ms, grab_ms, queue, rtt, codec, enc, w, h}` |
| `0x1F` INPUT_ACK | server → app | JSON `{ts}` echoed from a discrete event (`b`/`c`/`s`/`k`/`kt` with `ts`) |
| `0x20` FILE_OFFER | both | JSON `{id, name, size, mtime, batch, index, total[, rel]}` |
| `0x21` FILE_ACCEPT | both | JSON `{id, offset}` (`offset < 0` = refused) |
| `0x22` FILE_DATA | both | `[4 bytes id][4 bytes seq][data]` (64 KiB blocks) |
| `0x23` FILE_ACK | both | JSON `{id, received}` (cumulative ack) |
| `0x24` FILE_END | both | JSON `{id, sha256}` |
| `0x25` FILE_RESULT | both | JSON `{id, ok, saved, error}` |
| `0x26` FILE_CANCEL | both | JSON `{id, reason}` |
| `0x28` FILES_AVAILABLE | server → app | JSON `{count, from, first}` (control connection only) |
| `0x30`–`0x32` | reserved | folder browsing (v2, per-device opt-in) |

`0x19`–`0x26` only travel on the **second TLS connection** (same port), opened
with `HELLO {"purpose":"files"}`. The control connection keeps only video,
cursor, input and the `0x28` hint. Old servers send neither `files_ok` in
`SCREEN` nor `0x28`; in that case the file button is disabled with a hint to
update the server.

`0x1A` also travels on the control connection, but **only after the app
announces `"clip": true` in HELLO**; the server confirms with `clip_ok` in
`SCREEN`. Old apps never send the capability and keep receiving only
video/input; old servers do not send `clip_ok`, so the **Clip** button stays
disabled.

`INFO` with `{"warn":"secure_desktop","on":true}` (UAC/lock/login) or
`{"warn":"admin_window","on":true}` (elevated window) is **non-fatal**: the app
shows a banner, keeps gestures and the session, and hides the banner on
`{"warn":"","on":false}`. Warnings are sent only on state changes; older servers
omit the field and older apps ignore it. `error` remains fatal.

With the Windows service running, `INFO` also carries `control`
(`none`/`view`/`input`) and, while a UAC prompt is up, `uac:true` plus `uac_req`
with the details read from `consent.exe` (`token, title, program, publisher,
path, texts, buttons, can_decide, expires_in`). The app only offers
**Approve/Deny** when `secure_uac_input_ok` is true, `uac_req.token` is present
and `can_decide` came back true; otherwise it keeps the current mirror
(coordinate taps) instead of guessing a button. If the `consent.exe` read takes
longer than 2 s, `INFO` announces the UAC first and the details arrive later in
`0x1B` (and `INFO` again with `uac_req`).

`0x1C`/`0x1D` only flow after the app asks with `{"t":"audio","on":true}` on the
control connection, and stop on `on:false`. A server without audio omits
`audio_ok` in `SCREEN`, so the app says the PC server must be updated instead of
blaming the sound device; with the key present and `audio_ok:false` the message
is about the capture device.

### H.264/HEVC video (optional, with fallback)

**H.264 is the default**, using a hardware encoder when available (`h264_qsv`,
`h264_nvenc`, `h264_amf`, in that order, with `libx264` as CPU fallback). The
app advertises the codecs it accepts in `HELLO` (`video: ["h264","jpeg"]`,
depending on the phone), the target bitrate, `hevc_decode` (can the phone decode
HEVC?) and `data_saver` (did the user turn on **Data saver**?). **HEVC** is no
longer automatic: it is only chosen when the app sends `data_saver: true` (or
the server runs with `--video hevc`), the phone offers/decodes HEVC and the PC
has a **hardware** HEVC encoder (`hevc_qsv`, `hevc_nvenc` or `hevc_amf`;
`libx265` is not detected for this option). Otherwise the server keeps H.264;
old apps never send `data_saver` and stay on H.264/JPEG. `SCREEN` reports the
active `codec` (`h264`/`hevc`/`jpeg`), the `encoder`, `data_saver_ok` (can PC
and phone use HEVC?) and `data_saver` (request active), and the server sends
`0x18` (CSD) followed by `0x17`. The app decodes straight into the `TextureView`
with **MediaCodec**; `RemoteView` becomes a transparent cursor/gesture layer.

For HEVC the CSD carries VPS+SPS+PPS and `VIDEO_CONFIG` has a `0x01` marker
before the Annex-B data; for H.264 the historical format (SPS/PPS, no marker)
is unchanged. Old apps never announce `hevc` and keep receiving H.264/JPEG only;
old servers do not know the marker. If the phone decoder fails, the app asks for
H.264 (`{"t":"r","video":"h264"}`) before falling back to JPEG; if the HEVC
encoder fails on the PC, the server takes the same path without dropping the
session. Explicit switching uses `{"t":"r","video":"hevc"}` (turns data saver
on) and `{"t":"r","video":"h264"}` (back to the default); requesting JPEG
(`{"t":"r","video":"jpeg"}`) still works, and the app can request an IDR/IRAP
keyframe with `{"t":"key"}`.

60 fps presets are **optional** and 30 fps remains the default. `Fluida 60`
(720p60) is the target on machines with a strong encoder; modest PCs deliver
what they can (for example, ~45–50 fps on an Intel UHD 620). The app shows
**real/requested fps** in the status bar (e.g. `47/60 fps`), so it is clear when
the PC cannot keep up. `60 exp.` and `1080p60` are experimental.

The **Minimum latency** profile (menu **⋯**) turns off the extra QSV queue
(`async_depth=1`) and reopens the encoder with a keyframe when toggled; without
it the previous behavior stays. Every encoder gets an approximate VBV/CBR cap
(`max_bit_rate` and a 0.5 s buffer), and `libx264` uses `intra-refresh=1` with
`scenecut=0` (`libx265` remains only for low-level/test encoding, not for data
saver): no periodic giant IDR, while an explicit keyframe still goes out as
IDR/IRAP. Color conversion reuses the resize buffer per stream and builds NV12
directly (no swscale), ~27–34% faster at 1080p→720p.

Quality is chosen by the user: the preset selected in the app/web client (or
a live adjustment) sends resolution, JPEG quality, fps and bitrate, and the
server applies exactly those values. There is no automatic adjustment of
resolution, fps or bitrate. The RTT the app sends with each ping
(`{"t":"ping","ts":.,"rtt":132}`) is kept only for diagnostics/`STATS`.

Changing the preset live re-anchors the encoder: the server forces a keyframe
and resends the CSD, and the app reconfigures the decoder and recomputes the
framing. That prevents the frozen picture and the "zoomed"/cropped video when
the resolution changes.

When switching codec or monitor, or entering/leaving a UAC prompt, capture is
paused and resumed in a new generation — DXGI/mss objects are only touched by
the thread that created them. On the secure screen (UAC/lock/login) the capture
thread does not call `dxcam`/`mss`: it stays paused and reopens the duplicator
once the normal desktop is back. If a native call hangs for more than 4 s, the
watchdog (`stallwatch.py`) dumps every thread stack to the log and restarts
capture in a new generation, abandoning the stuck thread without touching the
current camera.

On reconnect, capture/encoder stay alive for **10 s** and the last IDR/IRAP
(with CSD and resolution) is cached for 10 s; if the app comes back within that
window, the first frame comes from the cache before the next keyframe, without
waiting for the screen to change.

### File transfer (PC ↔ phone)

Files **never share the video connection**: the app opens a second TLS
connection on the same port, authenticated by the same CHALLENGE/HELLO, with
`"purpose":"files"`. The video backlog, `drain()` and capture are therefore
never affected by a transfer.

- **PC → phone**: with an active session, use the **Enviar arquivo** link in the
  device row (or drag files onto the window), or **Enviar pasta** to send a whole
  tree at once. The phone shows name, size and batch count and asks before
  accepting. Files go to `Download/Poltergeist` through MediaStore (no storage
  permission), recreating the chosen folder's subfolders.
- **Phone → PC**: the **Arquivos** and **Pasta** buttons in the app bar → Android
  picker (SAF) → batch summary confirmation. The PC shows which device sent it
  and asks once. The destination is `Downloads\Poltergeist`, with an **Open
  folder** button and a notification when saved.
- **Folders**: choosing a folder sends (or receives) every file and subfolder
  with **a single accept**. The relative path travels in the optional `rel` field
  of `FILE_OFFER` (e.g. `Photos/2026/a.jpg`); the destination recreates the same
  tree. Empty folders, empty files and symlinks are ignored, and the relative
  path is validated against `..`, absolute paths and excessive depth. Without
  `rel`, the old flat-file behavior is unchanged.
- **Resume**: the receiver writes a `.part` identified by path+size+mtime. If the
  connection drops, the next offer resumes from the saved offset
  (`FILE_ACCEPT {"id","offset"}`). The file is only renamed/copied into its final
  destination after the SHA-256 matches. The `.part` is opened only on the first
  block, so a folder with thousands of files does not keep thousands of handles
  open.
- **Bandwidth**: default **4 MB/s** while a video session is active, adjustable
  in the PC window (2/4/8 MB/s or unlimited, with a warning) and stored in
  `files.json`. With no one controlling the PC the cap rises to ~32 MB/s. It
  applies in both directions; phone → PC the server throttles by delaying the
  `FILE_ACK`, without relying on the app.
- **Limits**: up to **4 GB per file** (the ceiling travels in `FILE_READY`),
  64-bit sizes and offsets, 64 KiB blocks, a 2 MiB in-flight window and an ACK
  every 512 KiB. The receiver requires free space beyond the file size.
- **Batches**: up to **5,000 files at a time** (each side warns and trims the
  excess); save/failure warnings are aggregated and shown **at the end of the
  batch**, so a whole folder becomes one summary. A refused or expired offer
  closes the PC bar with the reason instead of leaving it stuck on "waiting for
  the phone".
- **Name collision**: if a file with the same name already exists at the
  destination, the new one becomes `name (1).ext`, `name (2).ext`... — it never
  overwrites.
- **Remote folder browsing**: types `0x30`–`0x32` and the `allow_browse` field in
  `devices.json` remain reserved for v2 (remote explorer, per-device opt-in).
  Sending/receiving folders already works without them.
- **Windowless console mode**: there is no one to ask, so phone offers are
  refused immediately and logged.

### Clipboard (text, PC ↔ phone)

The **Clip** button uses the control connection itself (type `0x1A`, JSON) and
does not touch the video or the file channel.

- **Phone → PC**: copy text in any app. With auto-send on, the app notices the
  change (and checks again when it regains focus) and writes it to the PC
  clipboard; **Send phone text** does the same immediately. Android 10+ only
  delivers clipboard changes while the app is in the foreground.
- **PC → phone**: with **Sync automatically** on, the server
  compares `GetClipboardSequenceNumber` every 0.5 s and pushes new text;
  **Fetch PC text** forces a read. The app applies it with `setPrimaryClip`, so
  it can be pasted into any field. Turning the switch off stops both automatic
  directions; the manual buttons keep working.
- **Anti-echo and baseline**: text that just arrived is not sent back (per
  session SHA-256 hash) and whatever was already copied when connecting is not
  pushed to the other side.
- **Limit**: 16 KiB of UTF-8 per text, leaving room under the 64 KiB cap for
  app → PC messages; empty, non-text and oversized content is ignored (pull
  answers `{"error":"texto grande"}`). Images are left for a future version.

### PC sound (Opus, opt-in per session)

The **PC sound** item (menu **⋯**) uses the control connection and starts
**off**; nothing is captured until the user taps it.

- **Capture**: WASAPI *loopback* on the default output device, inside the user
  session — no audio driver and no administrator. The buffer is converted to
  16-bit PCM (float, 24/32-bit or 6 channels become the first two).
- **Codec**: Opus 48 kHz, stereo, 64 kbps, 20 ms frames, encoded by PyAV
  (`libopus`) which already ships for H.264. The app decodes with `MediaCodec`
  and plays through `AudioTrack` in streaming mode.
- **Latency**: the queue is short (50 packets on the app, 40 on the PC). On a
  congested network audio packets are **dropped**, never queued: late sound has
  no value. The `AudioTrack` keeps ~160 ms of headroom and waits for 9 packets
  before starting, so the stream does not crackle when it starts.
- **Failures**: with no output device (or if it disappears) the PC answers
  `AUDIO_CFG {"ok":false}` and the app warns; video keeps working. Turning the
  item off stops the capture immediately (`{"t":"audio","on":false}`).

### Macros (custom shortcuts)

In **⋯ → Macros** each macro has a name and a list of steps, one per line, in the
app editor:

| Line | What it does |
|---|---|
| `ctrl+shift+esc` | Key with modifiers (`ctrl`, `alt`, `shift`, `win`) |
| `win+r` | Opens the Windows Run dialog |
| `text: notepad` | Types the text (up to 200 characters) |
| `wait: 300` | Waits 300 ms (10–1000 ms) |
| `# comment` | Ignores the line |

An example "Open Notepad" macro:

```
win+r
wait: 300
text: notepad
enter
```

The macro is saved on the phone (`SharedPreferences`) and runs with one tap. The
whole sequence travels in **one** `INPUT` message (`{"t":"macro","s":[…]}`) and
the PC executes the steps in order, with 30 ms between keys — no network delay
between steps. Limits: **24 steps** and **2 s** per macro, so a macro never holds
input. During UAC (secure desktop) the macro is refused like any other input; an
old app never sends this type and keeps working.

Each macro can be marked as a favorite with the star in the list or the
**Favorite on the fixed bar** checkbox in the editor (flag `f` in the saved
JSON). Favorites become buttons on the fixed bar in list order, with no limit
and horizontal scrolling; one tap runs it and repeated taps within 300 ms are
ignored. The bar has no background strip and sits right above the bottom bar;
when the bottom bar is hidden, the buttons move to the bottom edge.

### PiP (watch the PC)

The **PiP** button at the top (or Home/Recent Apps) opens the session in a
view-only window: video and, if enabled, PC sound continue; touch, buttons,
keyboard, gamepad and macros stay out. On Android 12+ PiP enters automatically
when leaving the app; on Android 10/11 the app uses `onUserLeaveHint`. The
window shows "Reconnecting… (n/10)" when the network drops and "Admin request
on the PC — tap to open" during UAC (with a notification); expanding brings
back the UAC card, banners and controls. Opening the file picker, QR scanner,
update link or Downloads does not enter PiP. Touchpad-only mode has no PiP. If
the connection fails for good or the server refuses, PiP closes and the app
returns to the connect screen.

### Recent PCs and Tailscale name (MagicDNS)

The app keeps the last PCs (up to 8, no repeated address+port) in **⋯ → Recent
PCs** and in the **Recent PCs** button on the connect screen: one tap reconnects,
long press removes. The history is local only (`SharedPreferences`), with name,
address and when it was last used; USB sessions (`127.0.0.1`) are not listed
because the address is the same for any PC.

With Tailscale you get an address that does not change: the server reads its own
PC name once (`tailscale status --json`, `Self.DNSName`) and announces it in
`SCREEN` as `dns` (`<machine>.<tailnet>.ts.net`). The app stores the name and, for
each recent PC, offers **Connect by Tailscale name** — useful when the
`100.x.y.z` address changes. If the connection fails and the name is known, the
hint on screen suggests that address.

None of this becomes a dependency: without Tailscale, without the CLI in `PATH`
or on timeout, `SCREEN` simply has no `dns` key and the app stays the same (an old
server does not send it, an old app ignores it).

Because the name only resolves with **Tailscale on** on the phone, connecting by
it without the VPN fails with an invalid-address error, and the app explains that
the phone could not resolve the name and that Tailscale (MagicDNS) must be on
there.

### Handshake

1. The app opens **TLS 1.3** and compares the server's public key (SPKI) with the
   one stored during pairing.
2. The server sends `CHALLENGE` with a **fresh 32-byte nonce**.
3. The app replies `HELLO` in one of three modes:
   - **PIN**: `mac = HMAC-SHA256(PBKDF2(pin, salt, 210000, 32), nonce)`;
   - **QR**: `pid = SHA-256(token)[:32]` and `mac = HMAC-SHA256(token, nonce)`;
   - **device**: `device = <id>` and `mac = HMAC-SHA256(device_key, nonce)`.
4. The server compares with `hmac.compare_digest`. The PIN **never leaves the
   phone**, and the MAC cannot be replayed because the nonce changes per
   connection.
5. In QR mode the server consumes the token atomically, creates the device
   credential and returns it in `PAIR_OK`. The app stores it only after the PC has
   proven it owns the QR key.

Input events:

```json
{"t":"m","x":0.5,"y":0.5}           // absolute cursor (0..1)
{"t":"mr","dx":12,"dy":-3}          // relative cursor (pixels)
{"t":"b","btn":"left","down":true,"ts":123}  // button (ts triggers INPUT_ACK)
{"t":"c","btn":"left","count":1,"ts":124}    // click
{"t":"s","dy":-120,"dx":0,"ts":125}          // scroll
{"t":"k","key":"c","mods":["ctrl"],"ts":126} // key + modifiers
{"t":"kt","text":"hello world","ts":127}     // typed text
{"t":"r","width":1600,"quality":72,"fps":30,"video":"hevc","latency":"min"}
{"t":"key"}                         // requests IDR/IRAP
{"t":"display","off":true}          // turns the PC monitor off
{"t":"ping","ts":128,"rtt":42}      // latency measured on the app
{"t":"mon","i":2}
```

The cursor is drawn by the app (Windows does not capture it in the frame), so its
position travels with every frame — and in a tiny `0x03` packet at ~60 Hz
whenever it changes, independent of video (even with the screen idle or on a
UAC prompt), keeping the cursor smooth.

## Security design

- **Encrypted transport.** Self-signed ECDSA P-256 certificate generated on first
  run, valid for 5 years, with `minimum_version = TLSv1_3` and a 5 s handshake
  timeout. Optionally, `tailscale cert` supplies a Let's Encrypt certificate for
  the MagicDNS name (`trusted.pem`/`trusted.key`, validated at boot and renewed
  near expiry); it is only served when the client requests that `.ts.net` name
  via SNI, so IP/app connections keep the self-signed SPKI pinning.
- **PIN never travels.** Per-connection nonce + HMAC; `pin.txt` stores only the
  KDF output (salt + derived key).
- **Single-use QR.** 32-byte token, 180 s TTL, memory-only, consumed on first use;
  only its hash and an HMAC are sent.
- **Per-device credentials.** 32-byte keys stored in `devices.json` (atomic
  writes, restricted ACL) and in the app's preferences; revocable at any time,
  and revoking drops the open connection (control and files) immediately.
- **No silent MITM.** A changed PC key shows both fingerprints, blocks the
  connection and only allows re-pairing through explicit user action.
- **Brute-force protection.** Progressive delay `2^(n-1)` capped at 15 s, per-IP
  and global blocks (persistent across restarts), every failure logged with date
  and IP.
- **Strict parsing.** Inbound messages are capped at 64 KB *before* reading the
  body; the `HELLO` must arrive within 5 s.
- **Least surprise.** Active-connection tray warning, rotating logs, and secrets
  excluded from Git (`key.pem`, `pin.txt`, `devices.json`, `pair.png`,
  `auth_state.json`, `*.log`).

The full threat model — what the project protects, what it does **not** protect
and what is out of scope — is in [SECURITY.md](SECURITY.md). To report a
vulnerability, use the
[private Security Advisory](https://github.com/Gabriewg/Poltergeist/security/advisories/new);
please do not open a public issue.

> The server grants **full control** of the PC to anyone who authenticates. Run it
> as a standard user and never expose port 8765 to the internet. `--no-tls` exists
> for diagnostics only.

## Testing and validation

Everything below runs without a phone:

```powershell
cd server
.venv\Scripts\python.exe test_pair.py                      # 28 pairing tests
.venv\Scripts\python.exe test_files.py                     # 22 file-channel tests
.venv\Scripts\python.exe test_clip.py                      # 5 clipboard tests
.venv\Scripts\python.exe test_audio.py                     # WASAPI format + float32 conversion + Opus
.venv\Scripts\python.exe test_pipeline.py                  # H.264 pipeline (pause, watchdog, camera)
.venv\Scripts\python.exe test_encoder.py                   # H.264/HEVC encoder, latency profile, color conversion
.venv\Scripts\python.exe test_power.py                     # keep-awake and monitor off/on
.venv\Scripts\python.exe test_cursor.py                    # cursor independent of video
.venv\Scripts\python.exe test_stats.py                     # diagnostics (STATS and INPUT_ACK)
.venv\Scripts\python.exe test_reconnect.py                 # instant reconnect and IDR cache
.venv\Scripts\python.exe test_touchpad_only.py             # touchpad-only mode and UAC frame tag (69 checks)
.venv\Scripts\python.exe test_macro.py                     # macros (steps, limits)
.venv\Scripts\python.exe test_magicdns.py                  # Tailscale name parsing
.venv\Scripts\python.exe test_trust.py                     # trust controls (114 checks)
.venv\Scripts\python.exe test_web.py                       # browser client over TLS/WebSocket (38 checks)
.venv\Scripts\python.exe test_tls_cert.py                  # trusted HTTPS: Tailscale/Let's Encrypt + SNI (72 checks)
.venv\Scripts\python.exe test_wol.py                       # Wake-on-LAN MACs/SCREEN/discovery (27 checks)
.venv\Scripts\python.exe test_service.py                   # service phases 1-4 (no admin needed)
.venv\Scripts\python.exe test_version.py                   # version matches server, exe, app, changelog
.venv\Scripts\python.exe test_client.py 127.0.0.1 8765 40 SEU_PIN
.venv\Scripts\python.exe test_client.py 127.0.0.1 8765 120 SEU_PIN --video h264 --fps 60 --width 1280 --save-h264 frame.h264
.venv\Scripts\python.exe test_client.py 127.0.0.1 8765 0 "" --show-fingerprint
```

CI (`.github/workflows/ci.yml`) runs every suite above plus `ruff` on each PR
and push to `main`. The Android JVM tests (`testDebugUnitTest`) also run in CI:
`UacFrameGateTest` (3), `PipRulesTest` (4) and `MacroFavoritesTest` (4), 11 in
total. To run the lint locally (`ruff.toml` at the repo root):

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m ruff check .
```

Runtime dependencies are declared in `requirements.in` (ranges) and resolved
into the pinned `requirements.txt` lock. To refresh the lock:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m piptools compile --output-file requirements.txt requirements.in
```

The headless client performs the same handshake as the app (TLS 1.3 +
challenge/HMAC), saves `frame.jpg` (or decodes `frame.h264` with `--video h264`)
and moves the PC cursor to the center — if the cursor moves, the whole chain
(capture → network → injection) works.

Verified scenarios:

- correct PIN connects; wrong PIN, MAC replay and a 4 GB length header are
  rejected;
- a stalled `HELLO` is dropped after 5 s;
- the IP block persists across restarts;
- `--no-tls` rejects short PINs and accepts 8+ characters;
- QR pairs once; expired/reused tokens are rejected; a wrong MAC does not consume
  the token; the device credential reconnects without a PIN;
- protected-screen banner appears and disappears on the real device;
- the file channel (`test_files.py`, 22 tests): offer/accept/refuse, resume from
  `.part` offsets, SHA-256 mismatch rejected, batch limits (5,000 files), folder
  trees preserved, relative-path traversal refused, empty files ignored (and
  handled for old clients), expired offers and cancel paths, without a phone;
- on a physical Moto G86 5G (Android 16) over USB (`adb reverse`): folder trees
  sent and received both ways with matching SHA-256, name collisions renamed to
  `name (1).ext`, and zero-byte files ignored without a "failed" batch;
- clipboard on the same phone: PC text arrives automatically (the **Clip**
  dialog shows the status), phone text reaches the PC, turning the switch off
  blocks both automatic directions, manual send/fetch still works, a 12,000-byte
  text goes through and a 20,000-byte one is refused both ways;
- audio on the same phone, with a 110/440/2500 Hz mix playing on the PC: clean
  PCM reaches the decoder (peak ≈19,100, RMS ≈8,000, no clipped samples), the
  `AudioTrack` reports **0 underruns in 30 s** and the stream stays continuous;
  a 48 kHz/stereo sound card that delivers `WAVEFORMATEXTENSIBLE` float32 is
  recognized as `is_float`, with the 40 raw bytes kept as a regression test;
- the encoder suite covers H.264/HEVC options, CSD and keyframes for both codecs,
  H.264 as the default, HEVC only with "Data saver"/`hevc_decode` and a hardware
  encoder, old app/server compatibility and the HEVC → H.264 → JPEG fallback,
  the latency profile, intra-refresh and color conversion (with measured gains)
  and skips the real encode only if no encoder exists;
- cursor tests (4), diagnostics tests (22: STATS fields, stale RTT becoming -1,
  zeroed counters and INPUT_ACK only for events with `ts`), reconnect tests (24:
  capture grace, IDR cache per codec, first frame from cache), trust tests (114:
  approval, temporary trust, block by device/IP, session/duration limits,
  travel mode, new-network alerts and web/discovery checks), web client tests
  (38: HTTP/static assets, CSP, traversal, WebSocket upgrade/origin, full PIN
  session, PING/PONG, wrong PIN, PC approval, touchpad/gestures, keys, macros,
  settings, clipboard and Opus audio over the WebSocket) and Wake-on-LAN tests
  (27: MAC normalization, 102-byte magic packet, physical/virtual adapter filter and
  `wol_macs` in SCREEN/UDP discovery) and power tests (12: session counter,
  keep-awake and monitor off/on without touching hardware);
- macros run 24 steps within 2 s, refuse longer sequences and are rejected while
  a UAC prompt is up;
- the service suites cover phases 1–4 without administrator: pipe ACL and image
  hash, `consent.exe` parsing, token-bound decision, rate limit and idle switch;
- DXGI failure falls back to GDI and recovers without dropping the session;
- four consecutive UAC cycles on the 2.5.2 build (Deny/Approve/Deny/Approve) with
  the phone connected over ADB: video resumed on its own in ~1 s every time,
  with no reconnect and no 0 fps stall (see
  `docs/servico-windows-validacao.md` §9.2).

## Known limitations

- **Login and lock screens (`Win+L`).** The project assumes the PC is on with
  the session unlocked: lock and login screens are never transmitted or
  controlled.
- **Ctrl+Alt+Del** cannot be sent by software. Use the PC's physical keyboard or
  the Windows security button.
- **Fully black screens for other reasons** (DRM/content protection, monitor off,
  video driver) may trigger the protected-screen warning in the app. It is only a
  warning: the session stays alive and video returns when the screen does.
- If you will be away from home: leave the PC on, unlocked and awake (this reduces
  physical security: anyone near the PC has access to the session).

### UAC and elevated windows (optional service)

UAC and elevated windows work through an **opt-in** Windows `SYSTEM` service
(`PoltergeistService.exe --install`; see
[`docs/servico-windows.md`](docs/servico-windows.md) and
[`docs/servico-windows-ameacas.md`](docs/servico-windows-ameacas.md), with the
manual validation checklist in
[`docs/servico-windows-validacao.md`](docs/servico-windows-validacao.md)). The
network stays unprivileged: the server runs as the user and talks over a local
pipe to a minimal broker; a helper in the active session is what touches the
secure desktop. The service is off by default, the switches (`enabled`,
`elevated`, `uac`) can only be enabled on the PC, and `uac` warns that the phone
can then elevate programs.

With the privileged mode on, UAC shows up in the app for viewing and elevated
`cmd`/windows become controllable with the elevated-windows switch. Clicking UAC
is **semantic**: the helper reads `consent.exe` through UI Automation (program,
publisher, path and the real buttons) and the app shows a card with **Deny**
(one tap) and **Approve** (hold 1 second). The decision invokes the real Windows
button, bound to the token of the request the app saw — a new prompt invalidates
the previous decision. Each prompt accepts at most 3 decisions, 1 s apart, with a
60 s expiry; everything is audited. If the read fails or the buttons are not
recognized, the app warns and falls back to the current mirror (coordinate
taps), never picking a button blindly. The agent is created on demand and does
not stay alive without a client.

Without the service installed, UAC shows the protected-screen warning and video
returns on its own when the prompt closes; capture pauses on the secure screen
and elevated windows are view-only (Windows ignores clicks and keys from a
non-elevated process, UIPI). Idle shutdown (`PoltergeistService.exe --set-idle
MIN`) turns the privileged mode off after `MIN` minutes without use; the phone
cannot turn it back on.

## Roadmap

- [x] H.264/HEVC and MediaCodec video (less bandwidth, more FPS)
- [x] Idle screen stays "live": GDI checks the screen every 180 ms while DXGI is
      quiet and, after any touch/key, on every frame for 0.6 s; an H.264
      heartbeat keeps the real fps above zero. Changes made on the PC (menus,
      buttons, text) show up on the phone right away without moving the mouse.
- [x] H.264 zoom/pan applied on the gesture itself (matrix on the `TextureView`
      with `invalidate()`), without waiting for the next `onDraw`.
- [x] Video pipeline on its own thread: capture and encode overlapped, keeping
      only the newest frame so latency does not accumulate; JPEG stays serial.
- [x] Capture watchdog: native capture pauses on the secure screen and resumes
      on its own; if a native call hangs, the watchdog logs all thread stacks
      and restarts capture in a new generation without dropping the session.
- [x] PC audio → phone (WASAPI loopback + Opus, opt-in per session)
- [x] File transfer (drag and drop)
- [x] Clipboard sync (copy and paste between PC and phone)
- [x] Special-keys bar (Esc, Tab, Win, F1–F12)
- [x] Custom shortcuts and macros
- [x] Phase 1 — Touchpad-only mode (video off on the PC; relative tap, scroll,
      right click and drag)
- [x] Phase 2 — Watch-only PiP (with PC sound) and fixed favorite-macros bar
- [x] Automatic reconnect in the app when the network drops
- [x] Phase 6 - Latency and fluidity: minimum latency profile, VBV/CBR with
      intra-refresh, optional HEVC, faster color conversion, coalesced input,
      60 Hz cursor independent of video, diagnostics HUD, PC kept awake +
      monitor off and instant reconnect (capture grace + cached IDR)
- [x] Phase 7 - Trust controls: approval on the PC, temporary trust, block by
      device/IP, session duration/count limits, phone biometrics, travel mode,
      new-network alerts, browser web client and Wake-on-LAN
- [x] Drop the session immediately when a device is revoked
- [x] TLS 1.3 with local certificate and public-key pinning
- [x] Challenge-response PIN + persistent rate limiting
- [x] QR pairing with single-use token and per-device credential
- [x] Server packaged as a `.exe` (PyInstaller), no Python required
- [x] Connect without typing an IP (last PC in one tap, Network/USB switch, UDP
      discovery, recent PCs and MagicDNS name)
- [x] Ghost avatar per profile (**Home**/**Away**) and themed in-app notices
- [x] Windows service (`SYSTEM`): RFC + STRIDE threat model + validation
      checklist ([`docs/servico-windows.md`](docs/servico-windows.md),
      [`docs/servico-windows-ameacas.md`](docs/servico-windows-ameacas.md),
      [`docs/servico-windows-validacao.md`](docs/servico-windows-validacao.md))
- [x] Windows service - Phase 1: skeleton (install/uninstall, ACL'd pipe, flag
      off)
- [x] Windows service - Phase 2: read-only UAC and input into elevated windows
      (validated on a real PC)
- [x] Windows service - Phase 3: opt-in UAC click and hardening
- [x] Windows service - Phase 4: semantic UAC (UI Automation read, Deny/Approve
      card in the app and decision through the real Windows button)
- [x] Windows service - hardening: idle shutdown of the privileged mode
      (`--set-idle MIN`, off by default)

## Contributing

Contributions are welcome! Read [CONTRIBUTING.md](CONTRIBUTING.md) (in Portuguese)
for how to open issues, propose changes and send pull requests.

## License

Distributed under the **GNU Affero General Public License v3.0 or later**
(`AGPL-3.0-or-later`) — see [LICENSE](LICENSE).

The AGPL requires that anyone offering Poltergeist as a network service also makes
the corresponding source code available. Every `.py` and `.kt` file carries the
`SPDX-License-Identifier: AGPL-3.0-or-later` header.

The app icon is generated from `icon.jpg`; if you redistribute the project under
another visual identity, replace that image with your own assets.
