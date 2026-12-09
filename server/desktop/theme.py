# SPDX-License-Identifier: AGPL-3.0-or-later
"""Paleta e medidas do Poltergeist Desktop.

Mesma identidade do site (docs/assets/css/estilo.css): fundo azul-noite, cartoes
um tom acima, fantasma azul/cinza e o azul claro so' no que importa (acao
principal, estado ligado, destaque do QR). O vermelho fica reservado para o que
e' destrutivo (sair, revogar, cancelar).
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

# ------------------------------------------------------------------ cores

BG = "#0B0C15"          # fundo da janela
BG_DEEP = "#080910"     # faixas e rodape
CARD = "#14172A"        # cartoes
CARD_SOFT = "#181C31"   # campos, areas internas
CARD_HOVER = "#1D2238"
BORDER = "#262B45"      # contorno dos cartoes
BORDER_SOFT = "#1F2438"

ACCENT = "#9DC0EE"      # botao principal / estado ligado
ACCENT_HOVER = "#B5D1F6"
ACCENT_PRESS = "#7FA6DA"
ACCENT_SOFT = "#1B2740"
ACCENT_TEXT = "#0B0C15"  # texto sobre o azul claro

TEXT = "#E9EEF8"
TEXT_MUTED = "#9AA8C0"
TEXT_DIM = "#63708A"

GHOST = "#C9D7EC"
GHOST_STRONG = "#EAF2FF"

GREEN = "#3ECF8E"
GREEN_SOFT = "#12352A"
RED = "#E5646B"
RED_SOFT = "#33141A"
YELLOW = "#E5B45A"
YELLOW_SOFT = "#33280F"

WHITE = "#FFFFFF"

# ------------------------------------------------------------------ fontes

FONT = "Segoe UI"
FONT_PIXEL = "Pixelify Sans"
FONT_MONO = "Consolas"

# Tamanhos em pontos (o Tk converte para pixels conforme o DPI).
F_DISPLAY = (FONT_PIXEL, 26, "bold")
F_TITLE = (FONT_PIXEL, 15, "bold")
F_SUBTITLE = (FONT, 11, "bold")
F_BODY = (FONT, 10)
F_BODY_BOLD = (FONT, 10, "bold")
F_SMALL = (FONT, 9)
F_SMALL_BOLD = (FONT, 9, "bold")
F_TINY = (FONT, 8)
F_MONO = (FONT_MONO, 9)
F_MONO_SMALL = (FONT_MONO, 8)

# Titulos de secao, selo de status e marca usam a fonte do site.
F_LABEL = (FONT_PIXEL, 9, "bold")
F_PIXEL_SMALL = (FONT_PIXEL, 11, "bold")

# ------------------------------------------------------------------ assets

ASSETS = Path(__file__).resolve().parent.parent / "assets"


def asset_path(name: str) -> Path:
    """Caminho de um recurso visual (funciona no repo e no .exe)."""
    return ASSETS / name


def load_fonts() -> bool:
    """Registra a Pixelify Sans no processo (Windows/GDI).

    A fonte vai junto do .exe em assets/. Sem ela o Tk cai para a fonte do
    sistema: o visual continua funcionando, so' perde a letra em pixel.
    """
    caminho = asset_path("PixelifySans-SemiBold.ttf")
    if sys.platform != "win32" or not caminho.exists():
        return False
    try:
        # FR_PRIVATE: vale so' para este processo, sem instalar no Windows.
        return bool(
            ctypes.windll.gdi32.AddFontResourceExW(str(caminho), 0x10, None)
        )
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ medidas

_SCALE = 1.0


def set_scale(value: float) -> None:
    """Fator de escala do monitor (1.0 = 96 DPI)."""
    global _SCALE
    _SCALE = max(0.75, min(3.0, float(value)))


def get_scale() -> float:
    return _SCALE


def px(value: float) -> int:
    """Converte uma medida de projeto (96 DPI) para pixels da tela atual."""
    return int(round(value * _SCALE))


# Medidas de projeto mais usadas.
RADIUS = px(16)
RADIUS_SM = px(10)
PAD = px(18)
GAP = px(14)
