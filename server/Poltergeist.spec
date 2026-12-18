# -*- mode: python ; coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build do Poltergeist.exe (PyInstaller, arquivo unico, sem console).

Nada de segredo entra aqui: pin.txt, cert.pem, key.pem, devices.json e
auth_state.json sao criados em %LOCALAPPDATA%\\Poltergeist na primeira execucao.
O dxcam vai junto: ele usa Desktop Duplication (DXGI) e sustenta os 30 fps;
sem ele o servidor cai para GDI, que nao acompanha o H.264 em 720p.

O PyAV/FFmpeg (video H.264) e' coletado pelo hook oficial `hook-av` do
pyinstaller-hooks-contrib, inclusive as DLLs de site-packages/av.libs. Se o
hook nao estiver instalado, o .exe cai automaticamente para JPEG.
"""

from pathlib import Path

RAIZ = Path(SPECPATH).resolve()                 # server/
REPO = RAIZ.parent
ICONE = RAIZ / "poltergeist.ico"
MARCA = RAIZ / "brand.png"

if not ICONE.exists() or not MARCA.exists():
    raise SystemExit("Rode 'python gerar_icone_exe.py' antes do PyInstaller.")

# Arrastar-e-soltar e' opcional: se o tkinterdnd2 estiver instalado, entra no
# .exe com as DLLs do tkdnd; sem ele o app sobe normal, so' sem drag-and-drop.
dnd_datas = []
dnd_bins = []
dnd_hidden = []
try:
    from PyInstaller.utils.hooks import collect_all

    _dnd_datas, _dnd_bins, _dnd_hidden = collect_all("tkinterdnd2")
    dnd_datas, dnd_bins, dnd_hidden = _dnd_datas, _dnd_bins, _dnd_hidden
except Exception:  # noqa: BLE001
    pass

a = Analysis(
    [str(RAIZ / "app.py")],
    pathex=[str(RAIZ)],
    binaries=dnd_bins,
    datas=[(str(MARCA), "."), (str(RAIZ / "assets"), "assets"), (str(RAIZ / "web"), "web"), *dnd_datas],
    hiddenimports=[
        "pystray._win32",
        "PIL._tkinter_finder",
        *dnd_hidden,
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "pytest",
        "tkinter.test",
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
    name="Poltergeist",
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
    version=str(RAIZ / "version_info.txt"),
)
