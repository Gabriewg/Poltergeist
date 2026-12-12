# -*- mode: python ; coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build do PoltergeistService.exe (PyInstaller, arquivo unico, sem console).

O executavel contem apenas o host do SCM, o broker do pipe e o cliente local.
Nao empacota tkinter, video, TLS, PIN nem dados do usuario: o pacote `service`
nao importa nada disso por construcao.
"""

from pathlib import Path

RAIZ = Path(SPECPATH).resolve()                 # server/
ICONE = RAIZ / "poltergeist.ico"

if not ICONE.exists():
    raise SystemExit("Rode 'python gerar_icone_exe.py' antes do PyInstaller.")

a = Analysis(
    [str(RAIZ / "service_entry.py")],
    pathex=[str(RAIZ)],
    binaries=[],
    datas=[],
    hiddenimports=["service"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "av",
        "cv2",
        "dxcam",
        "mss",
        "numpy",
        "PIL",
        "pystray",
        "qrcode",
        "tkinter",
        "tkinterdnd2",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="PoltergeistService",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICONE),
    version=str(RAIZ / "service_version_info.txt"),
)
