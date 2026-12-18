# SPDX-License-Identifier: AGPL-3.0-or-later
"""Janela principal do Poltergeist: servidor, QR, aparelhos e sessoes."""

from __future__ import annotations

import logging
import os
import queue
import random
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog
from typing import Callable

from . import platform_win
from . import theme as T
from .dialogs import ApprovalModal, ConfirmModal, HttpsModal, PinModal, UsbModal
from .host import HostError, ServerHost
from .tray import GuiTray
from .widgets import (
    Button, Card, Divider, LinkButton, ProgressBar, SlimScrollbar, StatusPill,
    Toggle,
)

import security
import server as srv


def _label(parent, text, font=T.F_BODY, fg=T.TEXT, bg=T.CARD, **kwargs) -> tk.Label:
    return tk.Label(parent, text=text, font=font, fg=fg, bg=bg, **kwargs)


def _section(parent, text: str, bg: str = T.CARD) -> tk.Label:
    return tk.Label(
        parent, text=text, font=T.F_LABEL, fg=T.TEXT_DIM, bg=bg,
    )


def _fmt_date(timestamp: int) -> str:
    if not timestamp:
        return "-"
    try:
        return datetime.fromtimestamp(timestamp).strftime("%d/%m/%Y")
    except (OverflowError, OSError, ValueError):
        return "-"


def _fmt_seen(timestamp: int) -> str:
    if not timestamp:
        return "nunca usado"
    hoje = datetime.now().date()
    try:
        dia = datetime.fromtimestamp(timestamp).date()
    except (OverflowError, OSError, ValueError):
        return "nunca usado"
    if dia == hoje:
        return "visto hoje"
    if (hoje - dia).days == 1:
        return "visto ontem"
    return f"visto em {dia.strftime('%d/%m/%Y')}"


def _fmt_uptime(seconds: int) -> str:
    if seconds < 60:
        return "agora"
    minutos = seconds // 60
    if minutos < 60:
        return f"{minutos} min"
    horas, minutos = divmod(minutos, 60)
    return f"{horas} h {minutos:02d}"


def _short_fingerprint(fingerprint: str) -> str:
    if not fingerprint:
        return "indisponivel"
    grupos = security.format_fingerprint(fingerprint).split()
    return " ".join(grupos[:3]) + (" ..." if len(grupos) > 3 else "")


_TRUST_MIN_CYCLE = (15, 30, 60, 120, 240, 480, 1440)
_BLOCK_MIN_CYCLE = (5, 10, 15, 30, 60, 120, 240)
_MAX_SESSIONS_CYCLE = (0, 1, 2, 3, 4)
_SESSION_MIN_CYCLE = (0, 30, 60, 120, 240, 480)


def _fmt_span(minutes: int) -> str:
    minutos = int(minutes)
    if minutos <= 0:
        return "sem limite"
    if minutos < 60:
        return f"{minutos} min"
    horas, resto = divmod(minutos, 60)
    return f"{horas} h" if resto == 0 else f"{horas} h {resto:02d}"


def _cycle_value(current, options):
    try:
        indice = options.index(int(current))
    except ValueError:
        indice = -1
    return options[(indice + 1) % len(options)]


class MainWindow:
    def __init__(
        self,
        root: tk.Tk,
        host: ServerHost,
        log_queue: "queue.Queue[str]",
    ) -> None:
        self.root = root
        self.host = host
        self.log_queue = log_queue
        self.resource_dir = platform_win.resource_dir()
        # Um erro dentro de um evento da interface nao pode matar o _poll:
        # sem ele a janela continua "viva" mas para de receber ofertas,
        # sessoes e log. Registramos o erro e seguimos.
        root.report_callback_exception = self._tk_error
        # Se algo externo (automacao, gerenciador de janelas) deixou a janela
        # topmost, o modal de oferta fica atras dela e a janela parece presa.
        # A janela do servidor nunca precisa ficar acima das outras.
        try:
            root.attributes("-topmost", False)
        except tk.TclError:
            pass

        self._queue: "queue.Queue" = queue.Queue()
        self._qr_photo = None
        self._qr_uri = ""
        self._qr_expires = 0.0
        self._qr_expired = False
        self._qr_used = False
        self._sessions_sig = None
        self._session_rows: dict[tuple[str, str, str], tk.Label] = {}
        self._devices_sig = None
        self._approval_queue: list[dict] = []
        self._approval_modal: ApprovalModal | None = None
        self._state = "off"
        self._quitting = False
        self._toast_after = None
        self._placeholder_cache: dict[str, object] = {}
        self._tray: GuiTray | None = None
        self._bar_visible = False
        self._file_progress_visible = False
        self._file_close_visible = False
        # Usuario fechou a barra no meio do envio: nao reabrir sozinha pelos
        # proximos eventos de progresso (volta na proxima transferencia).
        self._file_bar_hidden = False
        self._last_download_dir = ""
        self._saved_toast: tk.Frame | None = None
        self._saved_toast_after = None
        # Dialogo de oferta do celular: so' um por vez, e fecha junto com a
        # oferta (o servidor desiste depois de OFFER_TTL segundos).
        self._offer_modal: ConfirmModal | None = None
        self._offer_after = None
        # Lotes grandes (100 fotos): acumula os eventos e mostra um aviso so',
        # em vez de 100 toasts/notificacoes/cartoes em sequencia.
        self._saved_names: list[str] = []
        self._saved_bytes = 0
        self._saved_dir = ""
        self._saved_after = None
        self._sent_names: list[str] = []
        self._sent_after = None
        self._failed_msgs: list[str] = []
        self._failed_after = None
        self._error_msgs: list[str] = []
        self._error_after = None

        self._win_w, self._win_h = self._initial_size()
        # Telas baixas (768p) ou com DPI alto precisam de uma versao mais justa.
        self._compact = self._win_h / max(T.get_scale(), 0.01) < 789
        self._qr_target = 176 if self._compact else 224

        self._build()
        self._setup_window()
        self._start_dnd()
        self._refresh_devices(force=True)
        self._refresh_sessions()
        self._set_state("off")
        self._refresh_firewall()
        self._start_tray()
        self._poll()
        self._tick()
        self.root.after(80, self._fit_content)

        if self.host.has_pin:
            self.root.after(200, self.start_server)
        else:
            self.root.after(300, self._first_run_pin)

    # ================================================================ janela

    def _initial_size(self) -> tuple[int, int]:
        root = self.root
        largura = min(T.px(1180), root.winfo_screenwidth() - T.px(60))
        altura = min(T.px(790), root.winfo_screenheight() - T.px(110))
        return largura, altura

    def _setup_window(self) -> None:
        root = self.root
        root.title("Poltergeist")
        root.configure(bg=T.BG)
        root.minsize(min(T.px(980), root.winfo_screenwidth() - T.px(40)),
                     min(T.px(650), root.winfo_screenheight() - T.px(90)))
        largura, altura = self._win_w, self._win_h
        x = (root.winfo_screenwidth() - largura) // 2
        y = max(0, (root.winfo_screenheight() - altura) // 2 - T.px(18))
        root.geometry(f"{largura}x{altura}+{x}+{y}")
        platform_win.apply_dark_titlebar(root)
        platform_win.set_window_icon(root)
        # No Windows 11 o DWM as vezes so' aplica depois que a janela aparece.
        root.after(150, lambda: platform_win.apply_dark_titlebar(root))
        root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        root.bind("<Control-q>", lambda _e: self.quit())
        root.bind("<F5>", lambda _e: self.generate_qr())

    def _m(self, normal: int, compact: int | None = None) -> int:
        """Medida em px: usa a versao compacta quando a tela e' baixa."""
        if compact is None or not self._compact:
            return T.px(normal)
        return T.px(compact)

    def _build(self) -> None:
        self._build_header()

        self._toast = tk.Label(
            self.root, text="", bg=T.ACCENT_SOFT, fg=T.TEXT, font=T.F_SMALL_BOLD,
            padx=T.px(16), pady=T.px(9), bd=0,
        )

        self._build_footer()

        # Conteudo rolavel: em 768p (ou DPI alto) sobra pouco espaco, e nada
        # pode ficar escondido atras do rodape.
        shell = tk.Frame(self.root, bg=T.BG)
        shell.pack(fill="both", expand=True, padx=T.px(24), pady=(0, self._m(10, 8)))

        self._scroll = tk.Canvas(
            shell, bg=T.BG, highlightthickness=0, bd=0, takefocus=0,
        )
        self._scroll.pack(side="left", fill="both", expand=True, padx=(0, T.px(14)))
        self._scroll_bar = SlimScrollbar(
            shell, command=self._scroll.yview,
            bg=T.BG, thumb=T.BORDER, width=T.px(8),
        )
        self._scroll.configure(yscrollcommand=self._on_scroll_set)

        content = tk.Frame(self._scroll, bg=T.BG)
        self._content = content
        self._scroll_window = self._scroll.create_window(
            (0, 0), anchor="nw", window=content,
        )
        content.grid_columnconfigure(0, minsize=T.px(300))
        content.grid_columnconfigure(1, weight=1, minsize=T.px(370))
        content.grid_columnconfigure(2, minsize=T.px(320))
        content.grid_rowconfigure(0, weight=1)

        self._scroll.bind("<Configure>", self._fit_content)
        content.bind("<Configure>", self._fit_content)
        self.root.bind_all("<MouseWheel>", self._on_wheel, add="+")

        esquerda = tk.Frame(content, bg=T.BG)
        esquerda.grid(row=0, column=0, sticky="nsew", padx=(0, self._m(14, 12)))
        centro = tk.Frame(content, bg=T.BG)
        centro.grid(row=0, column=1, sticky="nsew", padx=(0, self._m(14, 12)))
        direita = tk.Frame(content, bg=T.BG)
        direita.grid(row=0, column=2, sticky="nsew")

        self._build_server_card(esquerda)
        self._build_usb_card(esquerda)
        self._build_trust_card(esquerda)
        self._build_qr_card(centro)
        self._build_sessions_card(centro)
        self._build_devices_card(direita)
        self._build_log_card(direita)

    # ---------------------------------------------------------------- rolagem

    def _fit_content(self, _event=None) -> None:
        """Estica o conteudo ate' a altura da janela (ou o quanto ele pedir)."""
        try:
            largura = max(1, self._scroll.winfo_width())
            natural = self._content.winfo_reqheight()
            altura = max(self._scroll.winfo_height(), natural)
            self._scroll.itemconfigure(
                self._scroll_window, width=largura, height=altura,
            )
            self._scroll.configure(scrollregion=(0, 0, largura, altura))
        except tk.TclError:
            return
        self.root.after_idle(self._sync_scrollbar)

    def _on_scroll_set(self, first, last) -> None:
        self._scroll_bar.set(first, last)
        self._sync_scrollbar()

    def _sync_scrollbar(self) -> None:
        try:
            precisa = (
                self._content.winfo_height() > self._scroll.winfo_height() + 1
            )
        except tk.TclError:
            return
        if precisa == self._bar_visible:
            return
        self._bar_visible = precisa
        if precisa:
            self._scroll_bar.place(
                relx=1.0, rely=0.0, anchor="ne", relheight=1.0, width=T.px(8),
            )
        else:
            self._scroll_bar.place_forget()
            self._scroll.yview_moveto(0)

    def _on_wheel(self, event) -> None:
        try:
            x0 = self._scroll.winfo_rootx()
            y0 = self._scroll.winfo_rooty()
            x1 = x0 + self._scroll.winfo_width()
            y1 = y0 + self._scroll.winfo_height()
            if not (x0 <= event.x_root < x1 and y0 <= event.y_root < y1):
                return
            if self._content.winfo_height() <= self._scroll.winfo_height():
                return
        except tk.TclError:
            return
        passo = -1 if event.delta > 0 else 1
        self._scroll.yview_scroll(passo * 3, "units")

    # ---------------------------------------------------------------- topo

    def _build_header(self) -> None:
        # Canvas para as estrelinhas do site passarem atras da marca.
        header = tk.Canvas(
            self.root, bg=T.BG, height=self._m(98, 88),
            highlightthickness=0, bd=0, takefocus=0,
        )
        header.pack(fill="x", padx=T.px(24), pady=(self._m(14, 8), self._m(4, 2)))
        self._header = header
        self._header_size = (0, 0)
        self._header_stars: list[list] = []
        self._header_rnd = random.Random(0x504F4C)
        self._header_last = 0.0

        # Fantasminha da marca (o mesmo do site), com fallback desenhado.
        self._ghost_photo = None
        self._ghost_item = None
        self._ghost_px = self._m(58, 50)
        try:
            from PIL import Image, ImageTk

            img = Image.open(T.asset_path("fantasma.png")).convert("RGBA")
            img = img.resize((self._ghost_px, self._ghost_px), Image.LANCZOS)
            self._ghost_photo = ImageTk.PhotoImage(img)
            self._ghost_item = header.create_image(
                T.px(2), 0, anchor="w", image=self._ghost_photo,
            )
        except Exception:  # noqa: BLE001
            self._ghost_item = None

        titulos = tk.Frame(header, bg=T.BG)
        tk.Label(
            titulos, text="Poltergeist", bg=T.BG, fg=T.GHOST_STRONG,
            font=T.F_DISPLAY, anchor="w",
        ).pack(anchor="w")
        tk.Label(
            titulos, text="Assombre seu PC", bg=T.BG, fg=T.ACCENT,
            font=T.F_PIXEL_SMALL, anchor="w",
        ).pack(anchor="w")
        self._titles_win = header.create_window(0, 0, anchor="w", window=titulos)

        self.pill = StatusPill(header, bg=T.BG)
        self._pill_win = header.create_window(0, 0, anchor="e", window=self.pill)

        header.bind("<Configure>", self._layout_header)
        self._tick_stars()

    # ---------------------------------------------------------------- estrelas

    def _layout_header(self, _event=None) -> None:
        try:
            largura = self._header.winfo_width()
            altura = self._header.winfo_height()
        except tk.TclError:
            return
        if largura <= 1 or altura <= 1:
            return
        meio = altura / 2
        if self._ghost_item is not None:
            self._header.coords(self._ghost_item, T.px(2), meio)
            x_texto = T.px(2) + self._ghost_px + T.px(14)
        else:
            x_texto = T.px(8)
        self._header.coords(self._titles_win, x_texto, meio)
        self._header.coords(self._pill_win, largura - T.px(2), meio)
        if (largura, altura) != self._header_size:
            self._header_size = (largura, altura)
            self._seed_header_stars(largura, altura)

    def _seed_header_stars(self, largura: int, altura: int) -> None:
        self._header.delete("star")
        self._header_stars = []
        cores = ("#51648C", "#8FA7CE", "#C9D7EC")
        for indice in range(38):
            x = self._header_rnd.uniform(0, largura)
            y = self._header_rnd.uniform(0, altura)
            raio = T.px(0.6 + self._header_rnd.random() * 1.3)
            velocidade = T.px(3 + self._header_rnd.random() * 8)
            item = self._header.create_oval(
                x - raio, y - raio, x + raio, y + raio,
                fill=cores[indice % len(cores)], outline="", tags="star",
            )
            self._header_stars.append([x, y, raio, velocidade, item])
        self._header.tag_lower("star")

    def _tick_stars(self) -> None:
        if not self._alive():
            return
        agora = time.monotonic()
        if self._header_last == 0.0:
            self._header_last = agora
        dt = min(0.08, max(0.0, agora - self._header_last))
        self._header_last = agora
        try:
            largura = self._header.winfo_width()
            altura = self._header.winfo_height()
            for estrela in self._header_stars:
                estrela[1] -= estrela[3] * dt
                if estrela[1] < -T.px(4):
                    estrela[1] = altura + T.px(4)
                    estrela[0] = self._header_rnd.uniform(0, max(1, largura))
                raio = estrela[2]
                self._header.coords(
                    estrela[4],
                    estrela[0] - raio, estrela[1] - raio,
                    estrela[0] + raio, estrela[1] + raio,
                )
            self.root.after(70, self._tick_stars)
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- rodape

    def _build_footer(self) -> None:
        borda = tk.Frame(self.root, bg=T.BORDER_SOFT)
        borda.pack(side="bottom", fill="x")
        footer = tk.Frame(borda, bg=T.BG_DEEP, height=self._m(58, 52))
        footer.pack(fill="x", pady=(1, 0))
        footer.pack_propagate(False)

        linha = tk.Frame(footer, bg=T.BG_DEEP)
        linha.pack(fill="x", padx=T.px(24), pady=self._m(11, 8))

        self.firewall_btn = Button(
            linha, "Liberar firewall", self._firewall_click,
            variant="ghost", height=T.px(34), width=T.px(150),
            bg=T.BG_DEEP, font=T.F_SMALL_BOLD,
        )
        self.firewall_btn.pack(side="left")

        auto = tk.Frame(linha, bg=T.BG_DEEP)
        auto.pack(side="left", padx=(T.px(18), 0))
        self.autostart_toggle = Toggle(
            auto, value=platform_win.autostart_enabled(),
            command=self._toggle_autostart, width=T.px(40), height=T.px(23),
            bg=T.BG_DEEP,
        )
        self.autostart_toggle.pack(side="left")
        _label(
            auto, "Iniciar com o Windows", T.F_SMALL, T.TEXT_MUTED, T.BG_DEEP,
        ).pack(side="left", padx=(T.px(9), 0))

        LinkButton(
            linha, "Pasta de dados", lambda: platform_win.open_path(self.host.data_dir),
            bg=T.BG_DEEP,
        ).pack(side="left", padx=(T.px(20), 0))

        LinkButton(
            linha, "Abrir no navegador",
            lambda: platform_win.open_url(self._web_url()),
            bg=T.BG_DEEP,
        ).pack(side="left", padx=(T.px(20), 0))

        LinkButton(
            linha, "Atualizações",
            lambda: platform_win.open_url(
                "https://github.com/Gabriewg/Poltergeist/releases/latest"
            ),
            bg=T.BG_DEEP,
        ).pack(side="left", padx=(T.px(20), 0))

        _label(
            linha, f"v{srv.VERSION}  -  porta {self.host.port}",
            T.F_TINY, T.TEXT_DIM, T.BG_DEEP,
        ).pack(side="right")

        Button(
            linha, "Sair", self.quit, variant="danger", height=T.px(34),
            bg=T.BG_DEEP, font=T.F_SMALL_BOLD,
        ).pack(side="right", padx=(0, T.px(12)))

    # ---------------------------------------------------------------- servidor

    def _build_server_card(self, parent: tk.Frame) -> None:
        card = Card(parent, pad=self._m(T.PAD, 15))
        card.pack(fill="x")
        body = card.body

        _section(body, "SERVIDOR").pack(anchor="w")
        linha = tk.Frame(body, bg=T.CARD)
        linha.pack(fill="x", pady=(self._m(14, 12), 0))

        self.toggle = Toggle(linha, value=False, command=self.toggle_server, bg=T.CARD)
        self.toggle.pack(side="left", pady=T.px(2))

        textos = tk.Frame(linha, bg=T.CARD)
        textos.pack(side="left", padx=(T.px(12), 0))
        self.server_state = _label(textos, "Servidor desligado", T.F_BODY_BOLD, T.TEXT_MUTED)
        self.server_state.pack(anchor="w")
        self.server_sub = _label(textos, "Clique na chave para ligar", T.F_SMALL, T.TEXT_DIM)
        self.server_sub.pack(anchor="w")

        Divider(body, bg=T.CARD).pack(fill="x", pady=(self._m(16, 12), self._m(14, 10)))

        self.host_label = self._info_row(body, "COMPUTADOR", platform_win.hostname())
        self.addr_label = self._info_row(
            body, "ENDERECO", f"{self.host.guess_host()}:{self.host.port}",
            mono=True, action=self._copy_address,
        )
        self.web_label = self._info_row(
            body, "NO NAVEGADOR", self._web_url(),
            mono=True, action=self._copy_web,
        )
        self.https_box = tk.Frame(body, bg=T.CARD)
        self.https_box.pack(fill="x", pady=(0, self._m(12, 9)))
        self.https_label = _label(self.https_box, "", T.F_SMALL, T.TEXT_MUTED)
        self.https_label.pack(side="left")
        self.https_link = LinkButton(
            self.https_box, "Ativar HTTPS confiavel", self._open_https,
            bg=T.CARD,
        )
        self.https_link.pack(side="right")
        self._refresh_https_row()
        self.pin_label = self._info_row(
            body, "PIN",
            "Definido" if self.host.has_pin else "Nao definido",
            action=self._pin_action,
            action_label="Trocar" if self.host.has_pin else "Definir",
        )
        self._fingerprint_label = self._info_row(
            body, "CHAVE PUBLICA", _short_fingerprint(self.host.fingerprint),
            mono=True, action=self._copy_fingerprint,
        )

    def _info_row(
        self,
        parent: tk.Frame,
        caption: str,
        value: str,
        *,
        mono: bool = False,
        action=None,
        action_label: str = "Copiar",
    ) -> tk.Label:
        linha = tk.Frame(parent, bg=T.CARD)
        linha.pack(fill="x", pady=(0, self._m(12, 9)))
        _label(linha, caption, T.F_TINY, T.TEXT_DIM).pack(anchor="w")
        valores = tk.Frame(linha, bg=T.CARD)
        valores.pack(fill="x", pady=(T.px(2), 0))
        label = tk.Label(
            valores, text=value, bg=T.CARD, fg=T.TEXT,
            font=T.F_MONO if mono else T.F_BODY_BOLD, anchor="w", justify="left",
        )
        label.pack(side="left")
        if action is not None:
            LinkButton(valores, action_label, action, bg=T.CARD).pack(side="right")
        return label

    def _build_usb_card(self, parent: tk.Frame) -> None:
        card = Card(parent, pad=self._m(T.PAD, 15))
        card.pack(fill="x", pady=(self._m(14, 12), 0))
        _section(card.body, "CONEXAO USB").pack(anchor="w")
        if not self._compact:
            _label(
                card.body,
                "Cabo + depuracao USB: mais rapido e estavel que o Wi-Fi.",
                T.F_SMALL, T.TEXT_MUTED, wraplength=T.px(240), justify="left",
            ).pack(anchor="w", pady=(T.px(8), T.px(12)))
        Button(
            card.body, "Configurar tunel USB", self._open_usb,
            variant="secondary", height=self._m(36, 34), bg=T.CARD,
        ).pack(fill="x", pady=(0 if not self._compact else self._m(0, 10), 0))

    # ---------------------------------------------------------------- confianca

    def _build_trust_card(self, parent: tk.Frame) -> None:
        card = Card(parent, pad=self._m(T.PAD, 15))
        card.pack(fill="x", pady=(self._m(14, 12), 0))
        body = card.body
        _section(body, "CONFIANCA").pack(anchor="w")

        linha = tk.Frame(body, bg=T.CARD)
        linha.pack(fill="x", pady=(self._m(12, 10), 0))
        self.trust_approval_toggle = Toggle(
            linha,
            value=self.host.trust.require_approval,
            command=self._toggle_require_approval,
            width=T.px(40), height=T.px(23), bg=T.CARD,
        )
        self.trust_approval_toggle.pack(side="left")
        textos = tk.Frame(linha, bg=T.CARD)
        textos.pack(side="left", padx=(T.px(10), 0), fill="x", expand=True)
        _label(textos, "Exigir aprovacao no PC", T.F_SMALL_BOLD, T.TEXT).pack(anchor="w")
        _label(
            textos, "Nova conexao espera Aprovar/Negar aqui.",
            T.F_TINY, T.TEXT_DIM, wraplength=T.px(190), justify="left",
        ).pack(anchor="w")

        viagem = tk.Frame(body, bg=T.CARD)
        viagem.pack(fill="x", pady=(self._m(10, 8), 0))
        self.trust_travel_toggle = Toggle(
            viagem,
            value=self.host.trust.travel_mode,
            command=self._toggle_travel_mode,
            width=T.px(40), height=T.px(23), bg=T.CARD,
        )
        self.trust_travel_toggle.pack(side="left")
        textos_viagem = tk.Frame(viagem, bg=T.CARD)
        textos_viagem.pack(side="left", padx=(T.px(10), 0), fill="x", expand=True)
        _label(
            textos_viagem, "Modo viagem (so Tailscale/USB)",
            T.F_SMALL_BOLD, T.TEXT,
        ).pack(anchor="w")
        _label(
            textos_viagem, "Cala a rede local e o QR usa o IP do Tailscale.",
            T.F_TINY, T.TEXT_DIM, wraplength=T.px(190), justify="left",
        ).pack(anchor="w")

        self.trust_trust_link = LinkButton(
            body, "", self._cycle_trust_minutes, bg=T.CARD,
        )
        self.trust_trust_link.pack(anchor="w", pady=(self._m(10, 8), 0))
        self.trust_block_link = LinkButton(
            body, "", self._cycle_block_minutes, bg=T.CARD,
        )
        self.trust_block_link.pack(anchor="w", pady=(T.px(4), 0))
        self.trust_limit_link = LinkButton(
            body, "", self._cycle_max_sessions, bg=T.CARD,
        )
        self.trust_limit_link.pack(anchor="w", pady=(T.px(4), 0))
        self.trust_duration_link = LinkButton(
            body, "", self._cycle_session_minutes, bg=T.CARD,
        )
        self.trust_duration_link.pack(anchor="w", pady=(T.px(4), 0))

        resumo = tk.Frame(body, bg=T.CARD)
        resumo.pack(fill="x", pady=(self._m(10, 8), 0))
        self.trust_summary = _label(resumo, "", T.F_TINY, T.TEXT_DIM, anchor="w")
        self.trust_summary.pack(side="left")
        self.trust_clear_link = LinkButton(resumo, "Limpar", self._clear_trust, bg=T.CARD)
        self.trust_clear_link.pack(side="right")
        self._refresh_trust()

    def _refresh_trust(self) -> None:
        tr = self.host.trust
        self.trust_travel_toggle.set(tr.travel_mode)
        self.trust_trust_link.configure(
            text=f"Confianca temporaria: {_fmt_span(tr.trust_minutes)}"
        )
        self.trust_block_link.configure(
            text=f"Bloqueio ao clicar Bloquear: {_fmt_span(tr.block_minutes)}"
        )
        limite = int(tr.max_sessions or 0)
        self.trust_limit_link.configure(
            text=(
                "Limite de sessoes: sem limite"
                if limite <= 0
                else f"Limite de sessoes: {limite}"
            )
        )
        self.trust_duration_link.configure(
            text=f"Duracao maxima da sessao: {_fmt_span(tr.session_minutes)}"
        )
        snap = tr.snapshot()
        confiados = len(snap.get("trusted") or {})
        bloqueados = len(snap.get("blocked") or {})
        self.trust_summary.configure(
            text=f"Confiados agora: {confiados}  -  Bloqueados: {bloqueados}"
        )
        self.trust_clear_link.configure(text="Limpar" if (confiados or bloqueados) else "")

    def _toggle_require_approval(self) -> None:
        valor = bool(self.trust_approval_toggle.get())
        self.host.trust.set_require_approval(valor)
        self._refresh_trust()
        self.show_toast(
            "Aprovacao no PC ligada." if valor else "Aprovacao no PC desligada.",
            "ok" if valor else "info",
        )

    def _toggle_travel_mode(self) -> None:
        valor = bool(self.trust_travel_toggle.get())
        self.host.trust.set_travel_mode(valor)
        self._refresh_trust()
        self.show_toast(
            "Modo viagem ligado: so' Tailscale ou USB."
            if valor
            else "Modo viagem desligado: rede local liberada.",
            "ok" if valor else "info",
        )

    def _cycle_trust_minutes(self) -> None:
        tr = self.host.trust
        tr.set_trust_minutes(_cycle_value(tr.trust_minutes, _TRUST_MIN_CYCLE))
        self._refresh_trust()

    def _cycle_block_minutes(self) -> None:
        tr = self.host.trust
        tr.set_block_minutes(_cycle_value(tr.block_minutes, _BLOCK_MIN_CYCLE))
        self._refresh_trust()

    def _cycle_max_sessions(self) -> None:
        tr = self.host.trust
        tr.set_max_sessions(_cycle_value(tr.max_sessions, _MAX_SESSIONS_CYCLE))
        self._refresh_trust()

    def _cycle_session_minutes(self) -> None:
        tr = self.host.trust
        tr.set_session_minutes(
            _cycle_value(tr.session_minutes, _SESSION_MIN_CYCLE)
        )
        self._refresh_trust()

    def _clear_trust(self) -> None:
        tr = self.host.trust
        confiados = tr.clear_trust()
        bloqueados = tr.unblock_all()
        self._refresh_trust()
        self.show_toast(
            f"{confiados} confianca(s) e {bloqueados} bloqueio(s) removidos.", "ok"
        )

    # ---------------------------------------------------------------- QR

    def _build_qr_card(self, parent: tk.Frame) -> None:
        card = Card(parent, pad=self._m(T.PAD, 15))
        card.pack(fill="x")
        body = card.body

        topo = tk.Frame(body, bg=T.CARD)
        topo.pack(fill="x")
        _section(topo, "PAREAMENTO").pack(side="left")
        tk.Label(
            topo, text="1 uso", bg=T.ACCENT_SOFT, fg=T.ACCENT_HOVER,
            font=T.F_TINY, padx=T.px(8), pady=T.px(2),
        ).pack(side="right")

        moldura = tk.Frame(body, bg=T.WHITE, padx=self._m(10, 8), pady=self._m(10, 8))
        moldura.pack(pady=(self._m(14, 10), 0))
        self.qr_label = tk.Label(moldura, bg=T.WHITE, bd=0)
        self.qr_label.pack()
        self.qr_label.configure(image=self._placeholder("Ligue o servidor"))

        linha = tk.Frame(body, bg=T.CARD)
        linha.pack(fill="x", pady=(self._m(14, 10), 0))
        self.qr_status = _label(linha, "Servidor desligado", T.F_SMALL, T.TEXT_MUTED)
        self.qr_status.pack(side="left")
        self.qr_time = _label(linha, "", T.F_SMALL_BOLD, T.TEXT)
        self.qr_time.pack(side="right")

        self.qr_progress = ProgressBar(body, bg=T.CARD)
        self.qr_progress.pack(fill="x", pady=(self._m(8, 6), 0))

        self.qr_button = Button(
            body, "Gerar novo QR", self.generate_qr, variant="primary",
            height=self._m(42, 38), bg=T.CARD,
        )
        self.qr_button.pack(fill="x", pady=(self._m(14, 10), 0))

        _label(
            body,
            "No celular: Poltergeist > Conectar > Ler QR Code",
            T.F_TINY, T.TEXT_DIM, wraplength=self._m(330, 300), justify="center",
        ).pack(pady=(self._m(10, 6), 0))

    # ---------------------------------------------------------------- sessoes

    def _build_sessions_card(self, parent: tk.Frame) -> None:
        card = Card(
            parent, fill=True, pad=self._m(T.PAD, 15), height=T.px(90),
        )
        self.sessions_card = card
        card.pack(fill="both", expand=True, pady=(self._m(14, 12), 0))
        topo = tk.Frame(card.body, bg=T.CARD)
        topo.pack(fill="x")
        _section(topo, "SESSOES ATIVAS").pack(side="left")
        self.sessions_count = tk.Label(
            topo, text="", bg=T.CARD_SOFT, fg=T.TEXT_MUTED,
            font=T.F_TINY, padx=T.px(8), pady=T.px(2),
        )
        self.sessions_count.pack(side="right")

        self.sessions_box = tk.Frame(card.body, bg=T.CARD)
        self.sessions_box.pack(fill="both", expand=True, pady=(self._m(12, 10), 0))

        # Linha de arquivos: estado/progresso, limite de banda e a pasta de
        # downloads (com o botao "Abrir pasta" sempre a mao).
        arquivos = tk.Frame(card.body, bg=T.CARD)
        arquivos.pack(fill="x", pady=(self._m(8, 6), 0))
        # Os botoes da direita sao empacotados antes do texto: assim o texto
        # longo do progresso nao empurra o "x" (nem o "Abrir pasta") para fora.
        # Botao para fechar a barra de progresso sem esperar a transferencia
        # terminar (ou sumir sozinha). Aparece somente com a barra visivel.
        self.file_close = LinkButton(
            arquivos, "\u00d7", self._dismiss_file_progress, bg=T.CARD,
        )
        self.file_close.pack(side="right", padx=(T.px(10), 0))
        self.downloads_link = LinkButton(
            arquivos, "Abrir pasta", self._open_downloads, bg=T.CARD,
        )
        self.downloads_link.pack(side="right", padx=(T.px(14), 0))
        self.file_rate_link = LinkButton(
            arquivos, "Limite 4 MB/s", self._cycle_file_rate, bg=T.CARD,
        )
        self.file_rate_link.pack(side="right", padx=(0, T.px(14)))
        self.file_status = _label(
            arquivos, "Arquivos: nenhuma transferencia.", T.F_TINY, T.TEXT_DIM,
            anchor="w",
        )
        self.file_status.pack(side="left", fill="x", expand=True)

        self.file_progress = ProgressBar(
            card.body, height=T.px(5), bg=T.CARD,
        )

    # ---------------------------------------------------------------- aparelhos

    def _build_devices_card(self, parent: tk.Frame) -> None:
        card = Card(parent, pad=self._m(T.PAD, 15))
        card.pack(fill="x")
        topo = tk.Frame(card.body, bg=T.CARD)
        topo.pack(fill="x")
        _section(topo, "APARELHOS PAREADOS").pack(side="left")
        self.devices_count = tk.Label(
            topo, text="", bg=T.CARD_SOFT, fg=T.TEXT_MUTED,
            font=T.F_TINY, padx=T.px(8), pady=T.px(2),
        )
        self.devices_count.pack(side="right")

        self.devices_box = tk.Frame(card.body, bg=T.CARD)
        self.devices_box.pack(fill="x", pady=(self._m(12, 10), 0))

        self.forget_btn = Button(
            card.body, "Esquecer todos", self._forget_all, variant="ghost",
            height=self._m(34, 32), bg=T.CARD, font=T.F_SMALL_BOLD,
        )
        self.forget_btn.pack(fill="x", pady=(self._m(4, 2), 0))
        self.forget_btn.set_enabled(False)

    # ---------------------------------------------------------------- atividade

    def _build_log_card(self, parent: tk.Frame) -> None:
        card = Card(
            parent, fill=True, pad=self._m(T.PAD, 15), height=T.px(180),
        )
        card.pack(fill="both", expand=True, pady=(self._m(14, 12), 0))
        topo = tk.Frame(card.body, bg=T.CARD)
        topo.pack(fill="x")
        _section(topo, "ATIVIDADE").pack(side="left")
        LinkButton(
            topo, "Abrir log",
            lambda: platform_win.open_path(self.host.data_dir / "server.log"),
            bg=T.CARD,
        ).pack(side="right", padx=(0, T.px(4)))

        self.log_text = tk.Text(
            card.body, height=6, bg=T.BG_DEEP, fg=T.TEXT_MUTED,
            font=T.F_MONO_SMALL, relief="flat", bd=0, highlightthickness=0,
            wrap="word", padx=T.px(10), pady=T.px(8), cursor="arrow",
        )
        self.log_text.pack(fill="both", expand=True, pady=(self._m(10, 8), 0))
        self.log_text.configure(state="disabled")

    # ================================================================ estado

    def _set_state(self, state: str) -> None:
        self._state = state
        if state == "on":
            self.toggle.set(True)
            self.server_state.configure(text="Servidor ligado", fg=T.TEXT)
            self.server_sub.configure(
                text=f"Ouvindo em {self.host.guess_host()}:{self.host.port}",
                fg=T.TEXT_MUTED,
            )
            self.pill.set(True, "Servidor ativo")
            self._refresh_file_rate()
        elif state == "starting":
            self.toggle.set(True)
            self.server_state.configure(text="Ligando...", fg=T.TEXT)
            self.server_sub.configure(
                text="Preparando certificado e porta", fg=T.TEXT_MUTED,
            )
            self.pill.set(False, "Iniciando...")
        elif state == "stopping":
            self.toggle.set(False)
            self.server_state.configure(text="Desligando...", fg=T.TEXT_MUTED)
            self.server_sub.configure(text="Encerrando as conexoes", fg=T.TEXT_DIM)
            self.pill.set(False, "Desligando...")
        else:
            self.toggle.set(False)
            self.server_state.configure(text="Servidor desligado", fg=T.TEXT_MUTED)
            self.server_sub.configure(
                text="Clique na chave para ligar", fg=T.TEXT_DIM,
            )
            self.pill.set(False, "Servidor parado")
            self._clear_qr()
            self._sessions_sig = None
            self._refresh_sessions()
            if self._tray is not None:
                self._tray.update(False, 0)
        self.qr_button.set_enabled(state == "on")

    # ================================================================ acoes

    def toggle_server(self) -> None:
        if self._state in ("starting", "stopping"):
            self.toggle.set(self._state == "starting")
            return
        if self._state == "on":
            self.stop_server()
        else:
            self.start_server()

    def start_server(self) -> None:
        if self._state in ("on", "starting", "stopping"):
            return
        if not self.host.has_pin:
            self._first_run_pin()
            return
        self._set_state("starting")
        self.host.start()

    def stop_server(self) -> None:
        if self._state != "on":
            return
        self._set_state("stopping")
        threading.Thread(target=self.host.stop, name="pd-stop", daemon=True).start()

    def _first_run_pin(self) -> None:
        def salvar(pin: str) -> None:
            self.host.set_pin(pin)
            self.pin_label.configure(text="Definido")
            self.show_toast("PIN criado. Ligando o servidor...", "ok")
            self.root.after(250, self.start_server)

        PinModal(
            self.root, first_run=True, on_save=salvar,
            on_cancel=self.quit,
        ).show()

    def change_pin(self) -> None:
        def salvar(pin: str) -> None:
            self.host.set_pin(pin)
            self.pin_label.configure(text="Definido")
            self.show_toast("PIN alterado. Vale para as proximas conexoes.", "ok")

        PinModal(self.root, first_run=False, on_save=salvar).show()

    def _pin_action(self) -> None:
        if self.host.has_pin:
            self.change_pin()
        else:
            self._first_run_pin()

    def generate_qr(self) -> None:
        if self._state != "on" or not self.host.ready:
            self.show_toast("Ligue o servidor para gerar o QR.", "error")
            return
        try:
            uri, expira = self.host.new_pairing()
        except Exception as exc:  # noqa: BLE001
            self.show_toast(f"Nao foi possivel gerar o QR: {exc}", "error")
            return
        if not uri:
            self.show_toast("QR indisponivel: o TLS nao esta ativo.", "error")
            return
        self._qr_uri = uri
        self._qr_expires = expira
        self._qr_expired = False
        self._qr_used = False
        self._render_qr(uri)
        self.qr_status.configure(text="Escaneie no app do celular", fg=T.TEXT_MUTED)
        self.qr_time.configure(text="", fg=T.TEXT)

    # ---------------------------------------------------------------- QR

    def _render_qr(self, uri: str) -> None:
        try:
            import qrcode
            from PIL import ImageTk
        except ImportError:
            self.qr_status.configure(text="QR indisponivel (falta a lib qrcode)")
            return
        try:
            qr = qrcode.QRCode(
                error_correction=qrcode.constants.ERROR_CORRECT_M, border=2
            )
            qr.add_data(uri)
            qr.make(fit=True)
            alvo = T.px(self._qr_target)
            modulos = qr.modules_count + 4
            qr.box_size = max(3, alvo // modulos)
            img = qr.make_image(fill_color="#0B0C15", back_color="#FFFFFF").convert("RGB")
            photo = ImageTk.PhotoImage(img)
            self.qr_label.configure(image=photo)
            self._qr_photo = photo
            self.root.after(80, self._fit_content)
        except Exception as exc:  # noqa: BLE001
            self.qr_status.configure(text=f"Falha ao desenhar o QR: {exc}")

    def _clear_qr(self) -> None:
        self._qr_uri = ""
        self._qr_expires = 0.0
        self._qr_expired = False
        self._qr_used = False
        self.qr_label.configure(image=self._placeholder("Ligue o servidor"))
        self.qr_status.configure(text="Servidor desligado", fg=T.TEXT_MUTED)
        self.qr_time.configure(text="", fg=T.TEXT)
        self.qr_progress.set(0)
        self.root.after(80, self._fit_content)

    def _placeholder(self, text: str):
        from PIL import Image, ImageDraw, ImageFont, ImageTk

        cache = self._placeholder_cache.get(text)
        if cache is not None:
            return cache
        size = T.px(self._qr_target)
        img = Image.new("RGB", (size, size), "#FFFFFF")
        draw = ImageDraw.Draw(img)
        fonte = None
        try:
            fonte = ImageFont.truetype(
                str(T.asset_path("PixelifySans-SemiBold.ttf")), T.px(16),
            )
        except Exception:  # noqa: BLE001
            pass
        if fonte is None:
            try:
                fonte = ImageFont.truetype(
                    str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "segoeui.ttf"),
                    T.px(13),
                )
            except Exception:  # noqa: BLE001
                fonte = ImageFont.load_default()

        # Quebra em ate duas linhas para caber no quadro.
        palavras = text.split()
        linhas, atual = [], ""
        for palavra in palavras:
            teste = f"{atual} {palavra}".strip()
            if draw.textlength(teste, font=fonte) > size - T.px(24) and atual:
                linhas.append(atual)
                atual = palavra
            else:
                atual = teste
        if atual:
            linhas.append(atual)
        linhas = linhas[:2]

        altura_linha = T.px(19)
        total = len(linhas) * altura_linha
        y = (size - total) / 2
        for linha in linhas:
            largura = draw.textlength(linha, font=fonte)
            draw.text(((size - largura) / 2, y), linha, fill="#5A6B8C", font=fonte)
            y += altura_linha

        photo = ImageTk.PhotoImage(img)
        self._placeholder_cache[text] = photo
        return photo

    def _tick_qr(self) -> None:
        if not self._qr_uri:
            return
        restante = self._qr_expires - time.time()
        if restante <= 0:
            if not self._qr_expired:
                self._qr_expired = True
                self.qr_status.configure(text="QR expirado", fg=T.YELLOW)
                self.qr_time.configure(text="gere um novo", fg=T.YELLOW)
                self.qr_progress.set(0)
            return
        minutos, segundos = divmod(int(restante), 60)
        self.qr_time.configure(text=f"expira em {minutos:02d}:{segundos:02d}", fg=T.TEXT)
        ttl = max(1.0, float(self.host.tokens.ttl))
        self.qr_progress.set(min(1.0, restante / ttl))

        if not self._qr_used and self.host.tokens.active_count() == 0:
            self._qr_used = True
            self.qr_status.configure(text="QR usado - aparelho pareado", fg=T.GREEN)
            self.qr_time.configure(text="1 uso", fg=T.GREEN)
            self.qr_progress.set(0)
            self._refresh_devices(force=True)

    # ---------------------------------------------------------------- sessoes

    @staticmethod
    def _set_badge(label: tk.Label, value: str) -> None:
        if value:
            if label.cget("text") != value:
                label.configure(text=value)
            if not label.winfo_manager():
                label.pack(side="right")
        elif label.winfo_manager():
            label.configure(text="")
            label.pack_forget()

    def _refresh_sessions(self) -> None:
        sessoes = self.host.session_list() if self.host.ready else []
        assinatura = tuple(
            (s["name"], s["ip"], s.get("device_id", "")) for s in sessoes
        )
        self._set_badge(self.sessions_count, str(len(sessoes)) if sessoes else "")

        if assinatura != self._sessions_sig:
            self._sessions_sig = assinatura
            for filho in self.sessions_box.winfo_children():
                filho.destroy()
            self._session_rows = {}
            if not sessoes:
                _label(
                    self.sessions_box, "Nenhum aparelho conectado agora.",
                    T.F_SMALL, T.TEXT_DIM,
                ).pack(anchor="w", pady=(T.px(4), 0))
            for sessao in sessoes:
                chave = (
                    sessao["name"],
                    sessao["ip"],
                    sessao.get("device_id", ""),
                )
                self._session_rows[chave] = self._session_row(sessao)

        self.sessions_card.fit(T.px(90))
        self.root.after_idle(self._fit_content)
        self.root.after(80, self._fit_content)

        for sessao in sessoes:
            chave = (
                sessao["name"],
                sessao["ip"],
                sessao.get("device_id", ""),
            )
            label = self._session_rows.get(chave)
            if label is not None:
                label.configure(text=_fmt_uptime(sessao["seconds"]))

    def _session_row(self, sessao: dict) -> tk.Label:
        linha = tk.Frame(self.sessions_box, bg=T.CARD_SOFT)
        linha.pack(fill="x", pady=(0, T.px(8)))
        interno = tk.Frame(linha, bg=T.CARD_SOFT)
        interno.pack(fill="x", padx=T.px(12), pady=T.px(9))

        _label(interno, "\u25cf", (T.FONT, 9), T.GREEN, T.CARD_SOFT).pack(side="left")
        textos = tk.Frame(interno, bg=T.CARD_SOFT)
        textos.pack(side="left", padx=(T.px(8), 0))
        _label(textos, sessao["name"], T.F_BODY_BOLD, T.TEXT, T.CARD_SOFT).pack(anchor="w")
        _label(textos, sessao["ip"], T.F_TINY, T.TEXT_DIM, T.CARD_SOFT).pack(anchor="w")

        tempo = _label(
            interno, _fmt_uptime(sessao["seconds"]), T.F_SMALL, T.TEXT_MUTED, T.CARD_SOFT,
        )
        tempo.pack(side="right")
        LinkButton(
            interno, "Enviar arquivo",
            lambda ip=sessao["ip"]: self.send_files_to(ip),
            bg=T.CARD_SOFT,
        ).pack(side="right", padx=(0, T.px(14)))
        LinkButton(
            interno, "Enviar pasta",
            lambda ip=sessao["ip"]: self.send_folder_to(ip),
            bg=T.CARD_SOFT,
        ).pack(side="right", padx=(0, T.px(14)))
        LinkButton(
            interno, "Bloquear",
            lambda s=sessao: self._block_session(s),
            bg=T.CARD_SOFT,
        ).pack(side="right", padx=(0, T.px(14)))
        return tempo

    def _block_session(self, sessao: dict) -> None:
        try:
            expiry = self.host.block_session(
                str(sessao["ip"]), str(sessao.get("device_id", ""))
            )
        except Exception as exc:  # noqa: BLE001
            self.show_toast(f"Nao foi possivel bloquear: {exc}", "error")
            return
        minutos = max(1, int(round((expiry - time.time()) / 60.0)))
        self.show_toast(f"{sessao['name']} bloqueado por {minutos} min.", "ok")
        self._sessions_sig = None
        self._refresh_sessions()
        self._refresh_trust()

    # ---------------------------------------------------------------- arquivos

    @staticmethod
    def _fmt_bytes(valor: object) -> str:
        try:
            n = float(valor)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return "0 B"
        for unidade in ("B", "KB", "MB", "GB", "TB"):
            if n < 1024 or unidade == "TB":
                return f"{n:.0f} {unidade}" if unidade == "B" else f"{n:.1f} {unidade}"
            n /= 1024
        return f"{n:.1f} TB"

    def _refresh_file_rate(self) -> None:
        try:
            mbps = self.host.file_rate()
        except Exception:  # noqa: BLE001
            mbps = 4.0
        texto = "Limite: sem limite" if mbps <= 0 else f"Limite {mbps:g} MB/s"
        if self.file_rate_link.cget("text") != texto:
            self.file_rate_link.configure(text=texto)

    def _cycle_file_rate(self) -> None:
        if not self.host.ready:
            self.show_toast("Ligue o servidor para ajustar o limite.", "info")
            return
        atual = self.host.file_rate()
        opcoes = [2.0, 4.0, 8.0, 0.0]
        try:
            indice = opcoes.index(atual)
        except ValueError:
            indice = 1
        novo = opcoes[(indice + 1) % len(opcoes)]
        self.host.set_file_rate(novo)
        self._refresh_file_rate()
        if novo <= 0:
            self.show_toast(
                "Sem limite: a transferencia pode derrubar o FPS do video.",
                "error",
            )
        else:
            self.show_toast(f"Limite de arquivos: {novo:g} MB/s", "ok")

    def _open_downloads(self) -> None:
        pasta = Path(self._last_download_dir) if self._last_download_dir else None
        if pasta is None or not pasta.is_dir():
            try:
                from files import destination_dir

                pasta = destination_dir()
            except Exception:  # noqa: BLE001
                pasta = None
        if pasta is None:
            self.show_toast("Nao encontrei a pasta de downloads.", "error")
            return
        platform_win.open_path(pasta)

    def _set_file_status(self, texto: str) -> None:
        try:
            self.file_status.configure(text=texto)
        except tk.TclError:
            pass

    def _set_file_progress(self, fraction: float | None) -> None:
        if not self._alive():
            return
        if fraction is None:
            mudou = False
            if self._file_progress_visible:
                self.file_progress.pack_forget()
                self._file_progress_visible = False
                mudou = True
            if self._file_close_visible:
                self.file_close.pack_forget()
                self._file_close_visible = False
                mudou = True
            if mudou:
                self.root.after_idle(self._fit_content)
            return
        if self._file_bar_hidden:
            return
        if not self._file_progress_visible:
            self.file_progress.pack(fill="x", pady=(self._m(6, 4), 0))
            # ProgressBar e' um Canvas: lift()/tkraise() do Canvas significam
            # tag_raise (e pedem tag); para subir o widget use o comando Tk.
            self.file_progress.tk.call("raise", self.file_progress._w)
            self._file_progress_visible = True
            # O cartao de arquivos e' o ultimo da tela; a barra extra cresce
            # para baixo da area visivel. Recalcula o conteudo e rola ate' o
            # fim para a barra (e o botao de fechar) aparecerem.
            self.root.after_idle(self._reveal_file_bar)
        if not self._file_close_visible:
            # "before" mantem o "x" no canto direito mesmo depois de re-empacotar.
            self.file_close.pack(
                side="right", padx=(T.px(10), 0), before=self.downloads_link,
            )
            self._file_close_visible = True
        self.file_progress.set(max(0.0, min(1.0, fraction)))

    def _reveal_file_bar(self) -> None:
        if not self._alive() or not self._file_progress_visible:
            return
        self._fit_content()
        try:
            self.root.after_idle(lambda: self._scroll.yview_moveto(1.0))
        except tk.TclError:
            pass

    def _dismiss_file_progress(self) -> None:
        """Fecha a barra de progresso (e limpa o texto de status)."""
        self._file_bar_hidden = True
        self._set_file_progress(None)
        self._set_file_status("Arquivos: nenhuma transferencia.")

    def send_files_to(self, ip: str) -> None:
        """Botao "Enviar arquivo" de uma sessao ativa."""
        caminhos = filedialog.askopenfilenames(
            parent=self.root,
            title="Enviar para o celular",
            filetypes=[("Todos os arquivos", "*.*")],
        )
        if caminhos:
            self._send_paths(ip, [Path(c) for c in caminhos])

    def send_folder_to(self, ip: str) -> None:
        """Botao "Enviar pasta" de uma sessao ativa (envia a arvore inteira)."""
        pasta = filedialog.askdirectory(
            parent=self.root,
            title="Enviar pasta para o celular",
            mustexist=True,
        )
        if pasta:
            self._send_paths(ip, [Path(pasta)])

    def send_file_dialog(self) -> None:
        """Atalho da bandeja: escolhe o aparelho e abre o seletor de arquivos."""
        self.show_window()
        sessoes = self.host.session_list() if self.host.ready else []
        if not sessoes:
            self.show_toast("Conecte um celular para enviar arquivos.", "error")
            return
        if len(sessoes) == 1:
            self.send_files_to(str(sessoes[0]["ip"]))
            return
        caminhos = filedialog.askopenfilenames(
            parent=self.root,
            title="Enviar para o celular",
            filetypes=[("Todos os arquivos", "*.*")],
        )
        if caminhos:
            self._choose_and_send([Path(c) for c in caminhos])

    def _send_paths(self, ip: str, paths: list[Path]) -> None:
        if not self.host.ready:
            self.show_toast("Ligue o servidor antes de enviar arquivos.", "error")
            return
        validos = [p for p in paths if p.is_file() or p.is_dir()]
        if not validos:
            self.show_toast("Nenhum arquivo ou pasta valido para enviar.", "error")
            return
        try:
            quantidade = self.host.send_files(ip, validos)
        except HostError as exc:
            self.show_toast(str(exc), "error")
            return
        if quantidade:
            self._file_bar_hidden = False
            self._set_file_status(
                f"{quantidade} arquivo(s) oferecidos; aceite no celular."
            )
            self.show_toast(
                f"{quantidade} arquivo(s) oferecidos. Aceite no celular.", "ok"
            )
        else:
            self.show_toast("Nada foi enviado (pasta vazia ou arquivo grande).", "error")

    def _choose_and_send(self, paths: list[Path]) -> None:
        """Escolhe o aparelho (1 sessao = direto; varias = menu no cursor)."""
        sessoes = self.host.session_list() if self.host.ready else []
        if not sessoes:
            self.show_toast("Nenhum celular conectado.", "error")
            return
        if len(sessoes) == 1:
            self._send_paths(str(sessoes[0]["ip"]), paths)
            return
        menu = tk.Menu(self.root, tearoff=0)
        for sessao in sessoes:
            menu.add_command(
                label=f"{sessao['name']} ({sessao['ip']})",
                command=lambda ip=str(sessao["ip"]): self._send_paths(ip, paths),
            )
        try:
            menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())
        finally:
            menu.grab_release()

    def _start_dnd(self) -> None:
        """Arrastar-e-soltar opcional (tkinterdnd2); sem ele o botao funciona."""
        if not hasattr(self.root, "drop_target_register"):
            return
        try:
            from tkinterdnd2 import DND_FILES

            self.root.drop_target_register(DND_FILES)
            self.root.dnd_bind("<<Drop>>", self._on_drop)
        except Exception:  # noqa: BLE001
            pass

    def _on_drop(self, event) -> None:
        try:
            itens = self.root.tk.splitlist(event.data)
        except (tk.TclError, AttributeError):
            itens = [getattr(event, "data", "")]
        paths = [Path(item) for item in itens if str(item).strip()]
        paths = [p for p in paths if p.is_file() or p.is_dir()]
        if paths:
            self._choose_and_send(paths)
            return
        self.show_toast("Solte arquivos ou pastas.", "error")

    def _on_file_event(self, evento: dict) -> None:
        tipo = str(evento.get("kind", ""))
        if tipo in ("offer", "saved", "sent", "failed"):
            # Nova transferencia (ou fim da anterior): a barra volta a aparecer.
            self._file_bar_hidden = False
        if tipo == "offer":
            self._ask_file_offer(evento)
        elif tipo == "progress":
            total = max(1, int(evento.get("total", 0) or 0))
            feito = max(0, int(evento.get("done", 0) or 0))
            fase = "Recebendo" if evento.get("phase") == "recebendo" else "Enviando"
            self._set_file_progress(feito / total)
            self._set_file_status(
                f"{fase} {evento.get('name', 'arquivo')} - "
                f"{feito * 100 // total}%"
            )
        elif tipo == "saved":
            self._queue_saved(evento)
        elif tipo == "sent":
            self._queue_sent(evento)
        elif tipo == "failed":
            self._queue_failed(evento)
        elif tipo == "batch_done":
            self._set_file_progress(None)
            self._flush_saved()
            self._flush_sent()
            self._flush_failed()
            self._flush_error()
        elif tipo == "error":
            self._queue_error(str(evento.get("error", "erro no envio")))
        elif tipo == "rate":
            self._refresh_file_rate()

    def _ask_file_offer(self, evento: dict) -> None:
        """O celular quer enviar arquivos: o PC sempre pergunta (e mostra o nome)."""
        req = int(evento.get("req", 0) or 0)
        arquivos = evento.get("files") or []
        total = evento.get("total_size", 0)
        origem = str(evento.get("device") or evento.get("ip") or "celular")
        rels = [
            str(a.get("rel") or "")
            for a in arquivos
            if isinstance(a, dict)
        ]
        # Uma pasta vira um lote unico: so' mostra o nome da raiz.
        raiz = next((r.split("/", 1)[0] for r in rels if "/" in r), "")
        linhas = [
            f"- {a.get('name')} ({self._fmt_bytes(a.get('size', 0))})"
            for a in arquivos[:8]
            if isinstance(a, dict)
        ]
        if len(arquivos) > 8:
            linhas.append(f"... e mais {len(arquivos) - 8}")
        if raiz:
            resumo = (
                f"{origem} quer enviar a pasta \"{raiz}\": "
                f"{len(arquivos)} arquivo(s) ({self._fmt_bytes(total)}):"
            )
            destino = f"\n\nSalvar em Downloads\\Poltergeist\\{raiz}?"
            titulo = f"Receber pasta \"{raiz}\""
        else:
            resumo = (
                f"{origem} quer enviar {len(arquivos)} arquivo(s) "
                f"({self._fmt_bytes(total)}):"
            )
            destino = "\n\nSalvar em Downloads\\Poltergeist?"
            titulo = "Receber arquivos"
        texto = resumo + "\n\n" + "\n".join(linhas) + destino
        self.show_window()
        # Nada de janela principal acima do modal: a oferta precisa aparecer.
        try:
            self.root.attributes("-topmost", False)
        except tk.TclError:
            pass
        if self._tray is not None:
            aviso = (
                f"{origem} quer enviar a pasta {raiz} "
                f"({len(arquivos)} arquivo(s))."
                if raiz
                else f"{origem} quer enviar {len(arquivos)} arquivo(s)."
            )
            self._tray.notify("Pedido de arquivos", aviso)
        self._dismiss_offer_modal()
        modal = ConfirmModal(
            self.root,
            titulo,
            texto,
            confirm_label="Aceitar",
            on_confirm=lambda: self._answer_offer(req, True),
            on_cancel=lambda: self._answer_offer(req, False),
        )
        self._offer_modal = modal
        modal.show()
        self._offer_after = self.root.after(122_000, self._dismiss_offer_modal)

    def _answer_offer(self, req: int, accepted: bool) -> None:
        self._offer_modal = None
        if self._offer_after is not None:
            try:
                self.root.after_cancel(self._offer_after)
            except Exception:  # noqa: BLE001
                pass
            self._offer_after = None
        self.host.answer_file_offer(req, accepted)

    def _dismiss_offer_modal(self) -> None:
        """Fecha o dialogo de oferta (o servidor ja' desistiu ou veio outro)."""
        modal = self._offer_modal
        self._offer_modal = None
        if self._offer_after is not None:
            try:
                self.root.after_cancel(self._offer_after)
            except Exception:  # noqa: BLE001
                pass
            self._offer_after = None
        if modal is None:
            return
        try:
            if modal.winfo_exists():
                modal.cancel()  # dispara on_cancel: recusa a oferta antiga
        except tk.TclError:
            pass

    def _schedule_flush(
        self, attr: str, callback: Callable[[], None], delay_ms: int = 1200
    ) -> None:
        """Agenda um flush, cancelando o anterior (rajada = um aviso so')."""
        atual = getattr(self, attr)
        if atual is not None:
            try:
                self.root.after_cancel(atual)
            except Exception:  # noqa: BLE001
                pass
        setattr(self, attr, self.root.after(delay_ms, callback))

    @staticmethod
    def _flush_delay(evento: dict) -> int:
        """Lote grande segura o resumo ate' o batch_done (15 s de reserva).

        100 fotos nao podem virar 100 toasts/notificacoes: durante o lote so'
        o status/progresso muda; o aviso sai quando o lote termina.
        """
        try:
            total = int(evento.get("total", 0) or 0)
        except (TypeError, ValueError):
            total = 0
        return 15000 if total > 1 else 1200

    def _queue_saved(self, evento: dict) -> None:
        nome = str(evento.get("name", "arquivo"))
        self._saved_names.append(nome)
        try:
            self._saved_bytes += int(evento.get("size", 0) or 0)
        except (TypeError, ValueError):
            pass
        pasta = str(evento.get("dir") or "")
        if pasta:
            self._saved_dir = pasta
        self._set_file_status(f"Salvo: {nome}")
        self._schedule_flush(
            "_saved_after", self._flush_saved, self._flush_delay(evento)
        )

    def _flush_saved(self) -> None:
        self._saved_after = None
        nomes = self._saved_names
        if not nomes:
            return
        self._set_file_progress(None)
        self._saved_names = []
        total = self._saved_bytes
        self._saved_bytes = 0
        pasta = self._saved_dir or self._last_download_dir
        if pasta:
            self._last_download_dir = pasta
        if len(nomes) == 1:
            nome = nomes[0]
            self._set_file_status(f"Salvo: {nome}")
            self.show_toast(f"Arquivo salvo: {nome}", "ok")
            if self._tray is not None:
                self._tray.notify("Arquivo recebido", f"{nome}\n{pasta}".strip())
            self._show_saved_card(nome)
            return
        resumo = f"{len(nomes)} arquivos"
        self._set_file_status(f"Salvos: {resumo}")
        self.show_toast(
            f"{resumo} salvos em {pasta or 'Downloads\\Poltergeist'} "
            f"({self._fmt_bytes(total)})",
            "ok",
        )
        if self._tray is not None:
            self._tray.notify("Arquivos recebidos", f"{resumo}\n{pasta}".strip())
        self._show_saved_card(f"{resumo} ({self._fmt_bytes(total)})")

    def _queue_sent(self, evento: dict) -> None:
        nome = str(evento.get("saved") or evento.get("name") or "arquivo")
        self._sent_names.append(nome)
        self._set_file_status(f"Celular salvou {nome}.")
        self._schedule_flush(
            "_sent_after", self._flush_sent, self._flush_delay(evento)
        )

    def _flush_sent(self) -> None:
        self._sent_after = None
        nomes = self._sent_names
        if not nomes:
            return
        self._set_file_progress(None)
        self._sent_names = []
        if len(nomes) == 1:
            self.show_toast(f"O celular salvou {nomes[0]}.", "ok")
        else:
            self.show_toast(f"O celular salvou {len(nomes)} arquivos.", "ok")

    def _queue_failed(self, evento: dict) -> None:
        nome = str(evento.get("name", "arquivo"))
        erro = str(evento.get("error", "erro desconhecido"))
        self._failed_msgs.append(f"{nome}: {erro}")
        self._set_file_status(f"Falhou: {nome}")
        self._schedule_flush(
            "_failed_after", self._flush_failed, self._flush_delay(evento)
        )

    def _flush_failed(self) -> None:
        self._failed_after = None
        msgs = self._failed_msgs
        if not msgs:
            return
        self._set_file_progress(None)
        self._failed_msgs = []
        if len(msgs) == 1:
            self.show_toast(f"Arquivo falhou: {msgs[0]}", "error")
        else:
            self.show_toast(
                f"{len(msgs)} arquivos falharam: {msgs[0]}", "error"
            )

    def _queue_error(self, mensagem: str) -> None:
        self._error_msgs.append(mensagem)
        self._schedule_flush("_error_after", self._flush_error)

    def _flush_error(self) -> None:
        self._error_after = None
        msgs = self._error_msgs
        if not msgs:
            return
        self._error_msgs = []
        if len(msgs) == 1:
            self.show_toast(msgs[0], "error")
        else:
            self.show_toast(f"{len(msgs)} avisos: {msgs[0]}", "error")

    def _show_saved_card(self, nome: str) -> None:
        """Cartao flutuante com o botao "Abrir pasta" depois de salvar."""
        if not self._alive():
            return
        if self._saved_toast is not None:
            try:
                self._saved_toast.destroy()
            except tk.TclError:
                pass
        if self._saved_toast_after is not None:
            try:
                self.root.after_cancel(self._saved_toast_after)
            except Exception:  # noqa: BLE001
                pass
        cartao = tk.Frame(self.root, bg=T.ACCENT_SOFT, padx=T.px(14), pady=T.px(10))
        tk.Label(
            cartao, text=f"Recebido: {nome}", bg=T.ACCENT_SOFT, fg=T.TEXT,
            font=T.F_SMALL_BOLD,
        ).pack(side="left")
        LinkButton(
            cartao, "\u00d7", self._hide_saved_card, bg=T.ACCENT_SOFT,
        ).pack(side="right", padx=(T.px(12), 0))
        LinkButton(
            cartao, "Abrir pasta", self._open_downloads, bg=T.ACCENT_SOFT,
        ).pack(side="right", padx=(T.px(16), 0))
        cartao.place(relx=1.0, rely=1.0, anchor="se", x=-T.px(26), y=-T.px(86))
        cartao.lift()
        self._saved_toast = cartao
        self._saved_toast_after = self.root.after(12000, self._hide_saved_card)

    def _hide_saved_card(self) -> None:
        self._saved_toast_after = None
        if self._saved_toast is not None:
            try:
                self._saved_toast.destroy()
            except tk.TclError:
                pass
            self._saved_toast = None

    # ---------------------------------------------------------------- aparelhos

    def _refresh_devices(self, force: bool = False) -> None:
        aparelhos = self.host.device_list()
        assinatura = tuple((a["id"], a["name"], a["last_seen"]) for a in aparelhos)
        self._set_badge(self.devices_count, str(len(aparelhos)) if aparelhos else "")
        self.forget_btn.set_enabled(bool(aparelhos))
        if not force and assinatura == self._devices_sig:
            return
        self._devices_sig = assinatura
        self.root.after(80, self._fit_content)

        for filho in self.devices_box.winfo_children():
            filho.destroy()

        if not aparelhos:
            _label(
                self.devices_box,
                "Nenhum aparelho pareado ainda.\nLeia o QR para conectar.",
                T.F_SMALL, T.TEXT_DIM, justify="left",
            ).pack(anchor="w", pady=(T.px(2), T.px(6)))
            return

        for aparelho in aparelhos[:6]:
            self._device_row(aparelho)

        if len(aparelhos) > 6:
            _label(
                self.devices_box, f"e mais {len(aparelhos) - 6} aparelho(s)",
                T.F_TINY, T.TEXT_DIM,
            ).pack(anchor="w", pady=(T.px(2), 0))

    def _device_row(self, aparelho: dict) -> None:
        row = Card(
            self.devices_box, pad=T.px(11), radius=T.RADIUS_SM,
            card=T.CARD_SOFT, border=T.BORDER_SOFT, bg=T.CARD,
        )
        row.pack(fill="x", pady=(0, T.px(8)))
        body = row.body

        botao = Button(
            body, "Revogar", lambda a=aparelho: self._revoke(a),
            variant="danger", height=T.px(29), padx=T.px(9),
            bg=T.CARD_SOFT, font=T.F_TINY,
        )
        botao.pack(side="right", padx=(T.px(8), 0))

        textos = tk.Frame(body, bg=T.CARD_SOFT)
        textos.pack(side="left", fill="x", expand=True)
        _label(textos, aparelho["name"], T.F_SMALL_BOLD, T.TEXT, T.CARD_SOFT).pack(anchor="w")
        _label(
            textos, f"pareado {_fmt_date(aparelho['created'])} - {_fmt_seen(aparelho['last_seen'])}",
            T.F_TINY, T.TEXT_DIM, T.CARD_SOFT,
        ).pack(anchor="w")

    def _revoke(self, aparelho: dict) -> None:
        def confirmado() -> None:
            try:
                self.host.revoke(aparelho["id"])
            except Exception as exc:  # noqa: BLE001
                self.show_toast(f"Nao foi possivel revogar: {exc}", "error")
                return
            self._refresh_devices(force=True)
            self.show_toast(f"{aparelho['name']} revogado.", "ok")

        ConfirmModal(
            self.root, "Revogar aparelho",
            f"{aparelho['name']} precisara parear de novo pelo QR ou pelo PIN. "
            "A conexao aberta sera encerrada agora.",
            confirm_label="Revogar", on_confirm=confirmado, danger=True,
        ).show()

    def _forget_all(self) -> None:
        quantidade = len(self.host.device_list())
        if quantidade == 0:
            return

        def confirmado() -> None:
            try:
                self.host.forget_all()
            except Exception as exc:  # noqa: BLE001
                self.show_toast(f"Nao foi possivel esquecer: {exc}", "error")
                return
            self._refresh_devices(force=True)
            self.show_toast(f"{quantidade} aparelho(s) esquecido(s).", "ok")

        ConfirmModal(
            self.root, "Esquecer aparelhos",
            f"Esquecer os {quantidade} aparelho(s) pareado(s)? Eles precisarao "
            "parear de novo pelo QR ou pelo PIN, e as conexoes abertas serao "
            "encerradas agora.",
            confirm_label="Esquecer todos", on_confirm=confirmado, danger=True,
        ).show()

    # ---------------------------------------------------------------- extras

    def _open_usb(self) -> None:
        UsbModal(
            self.root, port=self.host.port, post=self.post, notify=self.show_toast,
        ).show()

    def _web_url(self) -> str:
        return self.host.web_url()

    def _open_https(self) -> None:
        HttpsModal(
            self.root,
            status=self.host.https_status(),
            on_enable=self.host.enable_trusted_https,
            on_disable=self.host.disable_trusted_https,
            post=self.post,
            notify=self.show_toast,
        ).show()

    def _refresh_https_row(self) -> None:
        if not hasattr(self, "https_label"):
            return
        status = self.host.https_status()
        if not self.host.ready:
            self.https_label.configure(text="HTTPS confiavel: ligue o servidor")
            self.https_link.configure(text="Ativar HTTPS confiavel")
            return
        if status.get("active"):
            dias = int(status.get("days") or 0)
            self.https_label.configure(
                text=f"HTTPS confiavel ativo ({dias} dias)"
            )
            self.https_link.configure(text="Gerenciar")
        elif status.get("name"):
            self.https_label.configure(text="HTTPS confiavel disponivel")
            self.https_link.configure(text="Ativar HTTPS confiavel")
        else:
            self.https_label.configure(text="HTTPS confiavel exige Tailscale")
            self.https_link.configure(text="Ativar HTTPS confiavel")

    def _copy_address(self) -> None:
        self._copy(f"{self.host.guess_host()}:{self.host.port}", "Endereco")

    def _copy_web(self) -> None:
        self._copy(self._web_url(), "Endereco do cliente web")

    def _copy_fingerprint(self) -> None:
        self._copy(security.format_fingerprint(self.host.fingerprint), "Chave publica")

    def _copy(self, text: str, rotulo: str) -> None:
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except tk.TclError:
            pass
        self.show_toast(f"{rotulo} copiado.", "ok")

    def _toggle_autostart(self) -> None:
        desejado = self.autostart_toggle.get()
        ok, erro = platform_win.set_autostart(desejado)
        if not ok:
            self.autostart_toggle.set(not desejado)
            self.show_toast(f"Nao foi possivel alterar: {erro}", "error")
            return
        self.show_toast(
            "Poltergeist vai abrir junto com o Windows."
            if desejado else "Poltergeist nao abre mais sozinho.",
            "ok",
        )

    def _refresh_firewall(self) -> None:
        threading.Thread(target=self._firewall_worker, args=(False,), daemon=True).start()

    def _firewall_click(self) -> None:
        self.firewall_btn.set_enabled(False)
        threading.Thread(target=self._firewall_worker, args=(True,), daemon=True).start()

    def _firewall_worker(self, aplicar: bool) -> None:
        ativo = platform_win.firewall_enabled(self.host.port)
        if aplicar and not ativo:
            ok, erro = platform_win.open_firewall(self.host.port, self.host.discovery_port)
            if not ok:
                self.post(lambda: self._firewall_result(False, erro))
                return
            time.sleep(4.0)
            ativo = platform_win.firewall_enabled(self.host.port)
            self.post(lambda: self._firewall_result(ativo, "" if ativo else "ainda bloqueado"))
            return
        self.post(lambda: self._firewall_result(ativo, ""))

    def _firewall_result(self, ativo: bool, erro: str) -> None:
        self.firewall_btn.set_enabled(True)
        self.firewall_btn.set_text("Firewall liberado" if ativo else "Liberar firewall")
        self.firewall_btn.set_variant("success" if ativo else "ghost")
        if erro:
            self.show_toast(f"Firewall: {erro}", "error")
        elif ativo and self._state == "on":
            self.show_toast("Firewall liberado para a porta do Poltergeist.", "ok")

    # ---------------------------------------------------------------- bandeja

    def _start_tray(self) -> None:
        self._tray = GuiTray(self)
        if not self._tray.start():
            self._tray = None

    def hide_to_tray(self) -> None:
        if self._tray is None:
            self.quit()
            return
        self.root.withdraw()

    def show_window(self) -> None:
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- avisos

    def show_toast(self, texto: str, kind: str = "info") -> None:
        cores = {
            "info": (T.ACCENT_SOFT, T.TEXT),
            "ok": (T.GREEN_SOFT, T.GREEN),
            "error": (T.RED_SOFT, T.RED),
        }
        fundo, frente = cores.get(kind, cores["info"])
        try:
            self._toast.configure(text=texto, bg=fundo, fg=frente)
            self._toast.place(relx=0.5, rely=1.0, anchor="s", y=-T.px(76))
            self._toast.lift()
        except tk.TclError:
            return
        if self._toast_after is not None:
            try:
                self.root.after_cancel(self._toast_after)
            except Exception:  # noqa: BLE001
                pass
        self._toast_after = self.root.after(4200, self._toast.place_forget)

    def _append_log(self, linha: str) -> None:
        if not self.log_text.winfo_exists():
            return
        self.log_text.configure(state="normal")
        self.log_text.insert("end", linha + "\n")
        total = int(self.log_text.index("end-1c").split(".")[0])
        if total > 400:
            self.log_text.delete("1.0", "100.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    # ================================================================ loop

    def post(self, fn) -> None:
        """Agenda algo na thread da interface (usado por bandeja/threads)."""
        self._queue.put(fn)

    def _poll(self) -> None:
        try:
            while True:
                self._safe(self._queue.get_nowait())
        except queue.Empty:
            pass
        except tk.TclError:
            return

        if not self._alive():
            return

        try:
            while True:
                self._safe(self._on_event, self.host.events.get_nowait())
        except queue.Empty:
            pass

        try:
            while True:
                self._safe(self._append_log, self.log_queue.get_nowait())
        except queue.Empty:
            pass

        if not self._alive():
            return
        try:
            self.root.after(120, self._poll)
        except tk.TclError:
            pass

    def _safe(self, fn, *args) -> None:
        """Chama `fn` sem deixar um evento ruim derrubar o _poll."""
        try:
            fn(*args)
        except tk.TclError:
            pass
        except Exception as exc:  # noqa: BLE001
            logging.getLogger("poltergeist").exception("erro na janela: %r", exc)

    def _tk_error(self, exc, val, tb) -> None:
        logging.getLogger("poltergeist").error(
            "erro no Tkinter: %r", val, exc_info=(exc, val, tb)
        )

    def _refresh_fingerprint(self) -> None:
        """A chave publica so' existe depois que o servidor sobe (TLS)."""
        texto = _short_fingerprint(self.host.fingerprint)
        if self._fingerprint_label.cget("text") != texto:
            self._fingerprint_label.configure(text=texto)

    def _tick(self) -> None:
        if not self._alive():
            return
        self._tick_qr()
        self._refresh_sessions()
        self._refresh_trust()
        self._refresh_fingerprint()
        if self.host.ready:
            self._refresh_devices()
        self._fit_content()
        try:
            self.root.after(1000, self._tick)
        except tk.TclError:
            pass

    def _alive(self) -> bool:
        try:
            return bool(self.root.winfo_exists())
        except tk.TclError:
            return False

    def _on_network_alert(self, info: dict) -> None:
        nome = str(info.get("name", "aparelho"))
        ip = str(info.get("ip", ""))
        self.show_toast(f"Nova rede: {nome} conectou de {ip}.", "info")
        if self._tray is not None:
            self._tray.notify("Nova rede", f"{nome} conectou de {ip}")

    # ---------------------------------------------------------------- aprovacao

    def _queue_approval(self, info: dict) -> None:
        self._approval_queue.append(dict(info))
        if self._tray is not None:
            self._tray.notify(
                "Conexao aguardando aprovacao",
                f"{info.get('name', 'aparelho')} ({info.get('ip', '')})",
            )
        self._show_next_approval()

    def _show_next_approval(self) -> None:
        if self._approval_modal is not None or not self._approval_queue:
            return
        if not self._alive():
            self._approval_queue.clear()
            return
        info = self._approval_queue.pop(0)
        self.show_window()
        nome = str(info.get("name", "aparelho"))

        def decidir(mode: str) -> None:
            self._approval_modal = None
            aprovado = mode in ("approve", "once")
            try:
                self.host.answer_approval(
                    int(info.get("id", 0)),
                    aprovado,
                    mode if mode != "timeout" else "deny",
                )
            except Exception:  # noqa: BLE001
                pass
            if mode == "block":
                self.show_toast(f"{nome} bloqueado.", "ok")
                self._refresh_trust()
            elif mode == "approve":
                self.show_toast(f"{nome} aprovado.", "ok")
                self._refresh_trust()
            elif mode == "once":
                self.show_toast(f"{nome} aprovado so' desta vez.", "ok")
            elif mode == "timeout":
                self.show_toast(f"Aprovacao de {nome} expirou.", "info")
            else:
                self.show_toast(f"{nome} negado.", "info")
            self._show_next_approval()

        modal = ApprovalModal(
            self.root,
            name=nome,
            ip=str(info.get("ip", "")),
            trust_minutes=self.host.trust.trust_minutes,
            timeout=int(info.get("timeout", 30)),
            on_decision=decidir,
        )
        self._approval_modal = modal
        modal.show()

    def _on_event(self, evento: tuple) -> None:
        tipo = evento[0]
        if tipo == "starting":
            self._set_state("starting")
        elif tipo == "ready":
            self._set_state("on")
            self.addr_label.configure(text=f"{evento[1]}:{evento[2]}")
            url = (
                evento[3]
                if len(evento) > 3
                else f"https://{evento[1]}:{evento[2]}/"
            )
            self.web_label.configure(text=url)
            self._refresh_https_row()
            self.generate_qr()
            self._refresh_devices(force=True)
            self._refresh_sessions()
        elif tipo == "activity":
            quantidade = int(evento[1])
            nomes = str(evento[2])
            self._refresh_sessions()
            self._refresh_devices(force=True)
            if self._tray is not None:
                self._tray.update(quantidade > 0, quantidade)
            if quantidade > 0:
                self.show_toast(f"{nomes} conectado.", "ok")
        elif tipo == "file":
            self._on_file_event(evento[1])
        elif tipo == "approval":
            self._queue_approval(evento[1])
        elif tipo == "network":
            self._on_network_alert(evento[1])
        elif tipo == "error":
            self._set_state("off")
            self._refresh_https_row()
            self.show_toast(str(evento[1]), "error")
            self._append_log(f"erro: {evento[1]}")
        elif tipo == "stopped":
            self._set_state("off")
            self._refresh_https_row()

    # ================================================================ sair

    def quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self.show_toast("Encerrando...", "info")
        threading.Thread(target=self._shutdown, name="pd-quit", daemon=True).start()

    def _shutdown(self) -> None:
        try:
            self.host.stop()
        finally:
            self.post(self._destroy)

    def _destroy(self) -> None:
        if self._tray is not None:
            self._tray.stop()
        # Fecha os modais pela API do Tkinter: assim o destroy() do Modal roda
        # e limpa topmost/grab antes de a janela principal sumir.
        for widget in self.root.winfo_children():
            if isinstance(widget, tk.Toplevel):
                try:
                    widget.destroy()
                except tk.TclError:
                    pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass
