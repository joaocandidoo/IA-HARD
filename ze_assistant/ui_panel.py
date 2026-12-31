"""Painel desktop moderno, compacto e leve para o assistente Zé (Windows / 8 GB RAM).

Recursos:
- Interface dark compacta (~420x540px, redimensionável) em CustomTkinter.
- Cabeçalho com status em tempo real, seletor Multi-IA (llm_providers.py),
  botão Fixar no canto superior direito (-topmost) e modal de configuração de APIs (.env).
- Área de chat com bolhas separadas (Você / Zé / Sistema) e rolagem automática.
- Barra inferior com envio por texto (Enter), gravação sob demanda (🎙) e toggle "Ei Zé" ON/OFF.
- Integração com bandeja do Windows (pystray): fechar (X) oculta na bandeja sem matar o Zé.
- Thread-safety estrita: STT, wake word, LLM e TTS rodam em threads separadas e toda atualização
  de UI acontece exclusivamente via root.after(0, ...).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import customtkinter as ctk
import pystray
from PIL import Image, ImageDraw

from .brain import ZeBrain
from .config import ZeConfig
from .llm_providers import PROVIDER_ORDER, PROVIDER_SPECS, update_env_variables
from .mcp_bridge import ensure_mcp_config_file, save_mcp_config
from .voice_io import VoiceIO, extract_wake_command, is_meaningless_utterance

log = logging.getLogger(__name__)

# Paleta dark moderna (inspirada em widgets nativos de IA)
BG_APP = "#0F1117"
BG_CHAT = "#0F1117"
BG_SURFACE = "#151923"
BG_ELEVATED = "#1C2230"
BG_BUBBLE_USER = "#2563EB"
BG_BUBBLE_ZE = "#1C2230"
BG_BUBBLE_SYS = "#151A25"
BORDER_SUBTLE = "#262E3F"
TEXT_PRIMARY = "#F1F5F9"
TEXT_SECONDARY = "#94A3B8"
TEXT_USER = "#FFFFFF"
ACCENT = "#3B82F6"
ACCENT_HOVER = "#2563EB"
DANGER = "#EF4444"
DANGER_HOVER = "#DC2626"
FULL_CONTROL_ON = "#EA580C"
FULL_CONTROL_ON_HOVER = "#DC2626"
FULL_CONTROL_BORDER = "#F97316"
SUCCESS = "#22C55E"

STATUS_COLORS: dict[str, str] = {
    "Pronto": "#22C55E",
    "Ouvindo...": "#38BDF8",
    "Pensando...": "#F59E0B",
    "Falando...": "#A855F7",
    "Erro": "#EF4444",
}

DEFAULT_WIDTH = 420
DEFAULT_HEIGHT = 540
MIN_WIDTH = 360
MIN_HEIGHT = 440
MAX_CHAT_MESSAGES = 120


def _create_tray_icon_image(listening: bool = False) -> Image.Image:
    """Gera ícone nítido 64x64 em memória para a bandeja do Windows (sem arquivos externos)."""
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    ring_color = (34, 197, 94, 255) if listening else (59, 130, 246, 255)
    fill_color = (15, 17, 23, 255)

    draw.ellipse((2, 2, size - 3, size - 3), fill=fill_color, outline=ring_color, width=5)

    # Letra "Z" geométrica bem legível mesmo em 16x16 na bandeja
    stroke = (241, 245, 249, 255)
    draw.line([(20, 20), (44, 20)], fill=stroke, width=6)
    draw.line([(43, 20), (21, 44)], fill=stroke, width=6)
    draw.line([(20, 44), (44, 44)], fill=stroke, width=6)

    # Ponto de status pequeno no canto inferior direito quando escuta está ativa
    if listening:
        draw.ellipse((46, 46, 60, 60), fill=(34, 197, 94, 255), outline=(15, 17, 23, 255), width=2)

    return img


class ApiKeysModal(ctk.CTkToplevel):
    """Modal compacto para colar e salvar chaves de API no `.env` sem reiniciar."""

    def __init__(
        self,
        parent: ZeDesktopPanel,
        focus_provider: str | None = None,
    ) -> None:
        super().__init__(parent.root)
        self._panel = parent
        self._focus_provider = focus_provider
        self._entries: dict[str, ctk.CTkEntry] = {}
        self._initial_values: dict[str, str] = {}
        self._show_keys_var = ctk.BooleanVar(value=False)

        self.title("Configurar APIs — Zé")
        self.configure(fg_color=BG_APP)
        self.resizable(False, False)
        self.transient(parent.root)
        self.grab_set()

        width, height = 410, 455
        self.update_idletasks()
        px = parent.root.winfo_rootx()
        py = parent.root.winfo_rooty()
        pw = max(parent.root.winfo_width(), DEFAULT_WIDTH)
        ph = max(parent.root.winfo_height(), DEFAULT_HEIGHT)
        x = max(20, px + (pw - width) // 2)
        y = max(20, py + (ph - height) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")

        if parent._is_pinned:
            self.attributes("-topmost", True)

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _build_ui(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=16, pady=(14, 6))

        ctk.CTkLabel(
            header,
            text="Chaves de API (.env)",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(anchor="w")
        ctk.CTkLabel(
            header,
            text="Salva direto no .env e recarrega os modelos na hora.",
            font=ctk.CTkFont(size=11),
            text_color=TEXT_SECONDARY,
        ).pack(anchor="w", pady=(2, 0))

        form = ctk.CTkFrame(self, fg_color=BG_SURFACE, corner_radius=12, border_width=1, border_color=BORDER_SUBTLE)
        form.pack(fill="both", expand=True, padx=16, pady=8)

        providers = self._panel.brain.providers
        for pid in PROVIDER_ORDER:
            spec = PROVIDER_SPECS[pid]
            current_val = providers.get_api_key(pid)
            self._initial_values[spec.env_key] = current_val

            row_top = ctk.CTkFrame(form, fg_color="transparent")
            row_top.pack(fill="x", padx=12, pady=(8, 2))

            label_text = f"{spec.label} ({spec.env_key})"
            ctk.CTkLabel(
                row_top,
                text=label_text,
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=TEXT_PRIMARY,
            ).pack(side="left")

            badge_text = "Configurada" if current_val else "Não definida"
            badge_color = SUCCESS if current_val else "#F59E0B"
            ctk.CTkLabel(
                row_top,
                text=badge_text,
                font=ctk.CTkFont(size=10),
                text_color=badge_color,
            ).pack(side="right")

            entry = ctk.CTkEntry(
                form,
                height=30,
                show="•",
                placeholder_text=f"Cole sua {spec.env_key}...",
                fg_color=BG_APP,
                border_color=ACCENT if pid == self._focus_provider else BORDER_SUBTLE,
                text_color=TEXT_PRIMARY,
                font=ctk.CTkFont(size=12),
            )
            if current_val:
                entry.insert(0, current_val)
            entry.pack(fill="x", padx=12, pady=(0, 2))
            self._entries[spec.env_key] = entry

            if pid == self._focus_provider:
                entry.after(60, entry.focus_set)

        toggle_row = ctk.CTkFrame(form, fg_color="transparent")
        toggle_row.pack(fill="x", padx=12, pady=(6, 10))
        ctk.CTkCheckBox(
            toggle_row,
            text="Mostrar chaves",
            variable=self._show_keys_var,
            command=self._toggle_visibility,
            font=ctk.CTkFont(size=11),
            text_color=TEXT_SECONDARY,
            checkbox_width=16,
            checkbox_height=16,
        ).pack(side="left")

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(4, 14))

        ctk.CTkButton(
            btn_row,
            text="Cancelar",
            width=96,
            height=34,
            fg_color=BG_ELEVATED,
            hover_color="#262E3F",
            text_color=TEXT_PRIMARY,
            command=self._close,
        ).pack(side="left")

        ctk.CTkButton(
            btn_row,
            text="Salvar e Recarregar",
            height=34,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            text_color=TEXT_USER,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._save,
        ).pack(side="right", fill="x", expand=True, padx=(10, 0))

    def _toggle_visibility(self) -> None:
        mask = "" if self._show_keys_var.get() else "•"
        for entry in self._entries.values():
            entry.configure(show=mask)

    def _save(self) -> None:
        updates: dict[str, str] = {}
        for env_key, entry in self._entries.items():
            val = entry.get().strip()
            if val != self._initial_values.get(env_key, ""):
                updates[env_key] = val

        if not updates:
            self._close()
            return

        res = update_env_variables(updates, env_path=self._panel.config.env_path)
        if not res.get("ok"):
            self._panel._append_message("system", f"Erro ao salvar .env: {res.get('error', 'desconhecido')}")
            return

        self._panel._on_api_keys_saved(list(updates.keys()), focus_provider=self._focus_provider)
        self._close()

    def _close(self) -> None:
        try:
            self.grab_release()
        except Exception:
            pass
        self._panel._api_modal = None
        self.destroy()


class McpConfigModal(ctk.CTkToplevel):
    """Modal compacto para editar, validar e reconectar servidores MCP (`data/mcp_servers.json`)."""

    def __init__(self, parent: ZeDesktopPanel) -> None:
        super().__init__(parent.root)
        self._panel = parent
        self._config_path = self._resolve_config_path()

        self.title("Configurar MCP — Zé")
        self.configure(fg_color=BG_APP)
        self.resizable(True, True)
        self.minsize(420, 380)
        self.transient(parent.root)
        self.grab_set()

        width, height = 470, 440
        self.update_idletasks()
        px = parent.root.winfo_rootx()
        py = parent.root.winfo_rooty()
        pw = max(parent.root.winfo_width(), DEFAULT_WIDTH)
        ph = max(parent.root.winfo_height(), DEFAULT_HEIGHT)
        x = max(20, px + (pw - width) // 2)
        y = max(20, py + (ph - height) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")

        if parent._is_pinned:
            self.attributes("-topmost", True)

        self._build_ui()
        self._load_current_json()
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _resolve_config_path(self) -> Path:
        try:
            st = self._panel.brain.get_mcp_status()
            cfg = st.get("config_path")
            if cfg:
                return ensure_mcp_config_file(Path(cfg))
        except Exception:
            pass
        return ensure_mcp_config_file()

    def _build_ui(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=16, pady=(14, 6))

        ctk.CTkLabel(
            header,
            text="Servidores MCP (data/mcp_servers.json)",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(anchor="w")
        ctk.CTkLabel(
            header,
            text='Cole o JSON "mcpServers" (mesmo formato do Antigravity) e salve.',
            font=ctk.CTkFont(size=11),
            text_color=TEXT_SECONDARY,
        ).pack(anchor="w", pady=(2, 0))

        editor_box = ctk.CTkFrame(
            self,
            fg_color=BG_SURFACE,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        editor_box.pack(fill="both", expand=True, padx=16, pady=8)

        self._textbox = ctk.CTkTextbox(
            editor_box,
            fg_color=BG_APP,
            border_width=1,
            border_color=BORDER_SUBTLE,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Consolas", size=11),
            wrap="none",
        )
        self._textbox.pack(fill="both", expand=True, padx=10, pady=(10, 6))

        self._feedback_label = ctk.CTkLabel(
            editor_box,
            text="",
            font=ctk.CTkFont(size=11),
            text_color=TEXT_SECONDARY,
            anchor="w",
            justify="left",
            wraplength=420,
        )
        self._feedback_label.pack(fill="x", padx=10, pady=(0, 8))

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(4, 14))

        ctk.CTkButton(
            btn_row,
            text="Fechar",
            width=82,
            height=34,
            fg_color=BG_ELEVATED,
            hover_color="#262E3F",
            text_color=TEXT_PRIMARY,
            command=self._close,
        ).pack(side="left")

        ctk.CTkButton(
            btn_row,
            text="Salvar JSON",
            width=116,
            height=34,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            text_color=TEXT_USER,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._save_only,
        ).pack(side="right", padx=(8, 0))

        self._reconnect_btn = ctk.CTkButton(
            btn_row,
            text="Reconectar MCP",
            height=34,
            fg_color=FULL_CONTROL_ON,
            hover_color=FULL_CONTROL_ON_HOVER,
            text_color=TEXT_USER,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._save_and_reconnect,
        )
        self._reconnect_btn.pack(side="right", fill="x", expand=True, padx=(8, 0))

    def _load_current_json(self) -> None:
        try:
            content = self._config_path.read_text(encoding="utf-8")
        except OSError as exc:
            content = '{\n  "mcpServers": {}\n}\n'
            self._set_feedback(f"Erro ao ler arquivo: {exc}", is_error=True)
        self._textbox.delete("1.0", "end")
        self._textbox.insert("1.0", content)

    def _set_feedback(self, text: str, is_error: bool = False) -> None:
        self._feedback_label.configure(
            text=text,
            text_color=DANGER if is_error else SUCCESS,
        )

    def _validate_and_save(self) -> dict[str, Any]:
        raw = self._textbox.get("1.0", "end").strip()
        res = save_mcp_config(raw, config_path=self._config_path)
        if not res.get("ok"):
            self._set_feedback(res.get("error", "Erro ao validar JSON MCP."), is_error=True)
            return res
        count = int(res.get("count", 0))
        self._set_feedback(f"Salvo em data/mcp_servers.json ({count} servidor(es) ativo(s)).", is_error=False)
        self._panel._append_message(
            "system",
            f"Configuração MCP salva ({count} servidor(es) configurado(s)).",
        )
        return res

    def _save_only(self) -> None:
        self._validate_and_save()

    def _save_and_reconnect(self) -> None:
        res = self._validate_and_save()
        if not res.get("ok"):
            return
        self._panel.reconnect_mcp_async()
        self._close()

    def _close(self) -> None:
        try:
            self.grab_release()
        except Exception:
            pass
        self._panel._mcp_modal = None
        self.destroy()


class ZeDesktopPanel:
    """Painel flutuante nativo do Zé com chat, voz, Multi-IA e bandeja do Windows."""

    def __init__(
        self,
        config: ZeConfig,
        brain: ZeBrain,
        voice: VoiceIO,
        live: bool = False,
        start_wake_listening: bool = True,
        on_shutdown: Callable[[], None] | None = None,
    ) -> None:
        self.config = config
        self.brain = brain
        self.voice = voice
        self.live = live
        self._on_shutdown = on_shutdown

        # Sincronização e estado de threads
        self._shutdown_event = threading.Event()
        self._closing = False
        self._brain_lock = threading.Lock()
        self._mic_lock = threading.Lock()

        self._wake_enabled = bool(start_wake_listening and not voice.text_mode)
        self._wake_session_stop: threading.Event | None = None
        self._wake_thread: threading.Thread | None = None

        self._manual_recording = False
        self._manual_record_stop: threading.Event | None = None

        self._is_pinned = False
        self._current_status = "Pronto"
        self._model_map: dict[str, tuple[str, str, bool]] = {}
        self._current_model_label = ""
        self._api_modal: ApiKeysModal | None = None
        self._mcp_modal: McpConfigModal | None = None
        self._full_control_active = False
        self._full_control_busy = False
        self._full_control_lock = threading.Lock()
        self._mcp_tool_count = 0
        self._mcp_shutdown_thread: threading.Thread | None = None
        self._message_widgets: list[ctk.CTkBaseClass] = []
        self._resize_job: str | None = None
        self._bubble_labels: list[ctk.CTkLabel] = []

        self._tray_icon: pystray.Icon | None = None
        self._tray_thread: threading.Thread | None = None

        # Configuração CustomTkinter
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.root = ctk.CTk()
        self.root.title("Zé — Assistente IA")
        self.root.configure(fg_color=BG_APP)
        self.root.minsize(MIN_WIDTH, MIN_HEIGHT)
        self.root.resizable(True, True)
        self._place_initial_geometry()

        # Fechar (X) minimiza para a bandeja sem encerrar o Zé
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        self.root.bind("<Configure>", self._on_window_configure)

        self._build_ui()
        self._refresh_model_dropdown()
        self._start_tray_icon()

    # ------------------------------------------------------------------
    # Utilitários thread-safe de UI
    # ------------------------------------------------------------------
    def _ui(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        """Agenda atualização estritamente na thread principal do Tkinter."""
        if self._closing:
            return
        try:
            self.root.after(0, lambda: self._safe_run_ui(func, *args, **kwargs))
        except Exception:
            pass

    def _safe_run_ui(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        if self._closing:
            return
        try:
            func(*args, **kwargs)
        except Exception:
            log.debug("Ignorando atualização de UI após fechamento", exc_info=True)

    def _place_initial_geometry(self) -> None:
        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        x = max(0, sw - DEFAULT_WIDTH - 20)
        y = 24
        self.root.geometry(f"{DEFAULT_WIDTH}x{DEFAULT_HEIGHT}+{x}+{y}")

    def _snap_top_right(self) -> None:
        self.root.update_idletasks()
        w = max(self.root.winfo_width(), DEFAULT_WIDTH)
        h = max(self.root.winfo_height(), DEFAULT_HEIGHT)
        sw = self.root.winfo_screenwidth()
        x = max(0, sw - w - 16)
        y = 16
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    # ------------------------------------------------------------------
    # Construção da Interface
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.root.grid_rowconfigure(1, weight=1)
        self.root.grid_columnconfigure(0, weight=1)

        # === CABEÇALHO ===
        header = ctk.CTkFrame(
            self.root,
            fg_color=BG_SURFACE,
            corner_radius=0,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        header.grid(row=0, column=0, sticky="ew")

        top_row = ctk.CTkFrame(header, fg_color="transparent")
        top_row.pack(fill="x", padx=12, pady=(10, 4))

        # Identidade + Status em tempo real
        title_box = ctk.CTkFrame(top_row, fg_color="transparent")
        title_box.pack(side="left", fill="y")

        ctk.CTkLabel(
            title_box,
            text="Zé",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        status_pill = ctk.CTkFrame(
            title_box,
            fg_color=BG_ELEVATED,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        status_pill.pack(side="left", padx=(10, 0))

        self._status_dot = ctk.CTkLabel(
            status_pill,
            text="●",
            font=ctk.CTkFont(size=11),
            text_color=STATUS_COLORS["Pronto"],
            width=12,
        )
        self._status_dot.pack(side="left", padx=(8, 2), pady=2)

        self._status_label = ctk.CTkLabel(
            status_pill,
            text="Pronto",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        self._status_label.pack(side="left", padx=(0, 8), pady=2)

        # Botões de ação do cabeçalho (Fixar + Configurar APIs)
        actions_box = ctk.CTkFrame(top_row, fg_color="transparent")
        actions_box.pack(side="right")

        self._pin_btn = ctk.CTkButton(
            actions_box,
            text="📌 Fixar",
            width=72,
            height=28,
            corner_radius=8,
            fg_color=BG_ELEVATED,
            hover_color="#262E3F",
            border_width=1,
            border_color=BORDER_SUBTLE,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=11),
            command=self.toggle_pin,
        )
        self._pin_btn.pack(side="left", padx=(0, 6))

        self._mcp_btn = ctk.CTkButton(
            actions_box,
            text="MCP",
            width=46,
            height=28,
            corner_radius=8,
            fg_color=BG_ELEVATED,
            hover_color="#262E3F",
            border_width=1,
            border_color=BORDER_SUBTLE,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.open_mcp_modal,
        )
        self._mcp_btn.pack(side="left", padx=(0, 6))

        self._settings_btn = ctk.CTkButton(
            actions_box,
            text="⚙",
            width=32,
            height=28,
            corner_radius=8,
            fg_color=BG_ELEVATED,
            hover_color="#262E3F",
            border_width=1,
            border_color=BORDER_SUBTLE,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=14),
            command=lambda: self.open_api_modal(),
        )
        self._settings_btn.pack(side="left")

        # Linha do seletor dropdown de IA
        model_row = ctk.CTkFrame(header, fg_color="transparent")
        model_row.pack(fill="x", padx=12, pady=(2, 6))

        ctk.CTkLabel(
            model_row,
            text="IA",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=TEXT_SECONDARY,
            width=20,
        ).pack(side="left", padx=(0, 6))

        self._model_var = ctk.StringVar(value="Carregando modelos...")
        self._model_menu = ctk.CTkOptionMenu(
            model_row,
            variable=self._model_var,
            values=["Carregando modelos..."],
            height=28,
            corner_radius=8,
            fg_color=BG_ELEVATED,
            button_color="#273146",
            button_hover_color=ACCENT,
            dropdown_fg_color=BG_SURFACE,
            dropdown_hover_color=BG_ELEVATED,
            dropdown_text_color=TEXT_PRIMARY,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=11),
            command=self._on_model_selected,
        )
        self._model_menu.pack(side="left", fill="x", expand=True)

        # Linha compacta do Modo Faz Tudo (inicia automaticamente via root.after ao carregar a UI)
        fc_row = ctk.CTkFrame(header, fg_color="transparent")
        fc_row.pack(fill="x", padx=12, pady=(0, 10))

        self._full_control_btn = ctk.CTkButton(
            fc_row,
            text="Modo Faz Tudo: OFF",
            height=28,
            corner_radius=8,
            fg_color=BG_ELEVATED,
            hover_color="#262E3F",
            border_width=1,
            border_color=BORDER_SUBTLE,
            text_color=TEXT_SECONDARY,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_full_control_clicked,
        )
        self._full_control_btn.pack(side="left")

        self._mcp_badge = ctk.CTkLabel(
            fc_row,
            text="MCP: 0 tools",
            fg_color="#2A1B14",
            corner_radius=8,
            text_color="#FDBA74",
            font=ctk.CTkFont(size=10, weight="bold"),
            padx=8,
            pady=2,
        )

        self._abort_btn = ctk.CTkButton(
            fc_row,
            text="Parar",
            width=58,
            height=26,
            corner_radius=8,
            fg_color=DANGER,
            hover_color=DANGER_HOVER,
            text_color=TEXT_USER,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_abort_action,
        )

        # === ÁREA DE CHAT ===
        self._chat_frame = ctk.CTkScrollableFrame(
            self.root,
            fg_color=BG_CHAT,
            corner_radius=0,
            scrollbar_button_color="#262E3F",
            scrollbar_button_hover_color="#3B4760",
        )
        self._chat_frame.grid(row=1, column=0, sticky="nsew", padx=4, pady=4)
        self._chat_frame.grid_columnconfigure(0, weight=1)

        # === BARRA INFERIOR ===
        footer = ctk.CTkFrame(
            self.root,
            fg_color=BG_SURFACE,
            corner_radius=0,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        footer.grid(row=2, column=0, sticky="ew")

        # Linha 1: Campo de texto + Enviar
        input_row = ctk.CTkFrame(footer, fg_color="transparent")
        input_row.pack(fill="x", padx=10, pady=(10, 6))

        self._input_entry = ctk.CTkEntry(
            input_row,
            height=36,
            corner_radius=10,
            placeholder_text="Digite um comando ou pergunte ao Zé...",
            fg_color=BG_APP,
            border_color=BORDER_SUBTLE,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=12),
        )
        self._input_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self._input_entry.bind("<Return>", self._on_send_text)

        self._send_btn = ctk.CTkButton(
            input_row,
            text="Enviar",
            width=68,
            height=36,
            corner_radius=10,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            text_color=TEXT_USER,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._on_send_text,
        )
        self._send_btn.pack(side="right")

        # Linha 2: Gravar Áudio (🎙) + Toggle Escuta "Ei Zé"
        controls_row = ctk.CTkFrame(footer, fg_color="transparent")
        controls_row.pack(fill="x", padx=10, pady=(0, 10))

        self._mic_btn = ctk.CTkButton(
            controls_row,
            text="🎙 Gravar Áudio",
            width=132,
            height=30,
            corner_radius=8,
            fg_color=BG_ELEVATED,
            hover_color="#283247",
            border_width=1,
            border_color=BORDER_SUBTLE,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_record_button,
        )
        self._mic_btn.pack(side="left")

        self._wake_var = ctk.BooleanVar(value=self._wake_enabled)
        self._wake_switch = ctk.CTkSwitch(
            controls_row,
            text='Escuta "Ei Zé"',
            variable=self._wake_var,
            command=self._on_wake_switch_toggled,
            progress_color=SUCCESS,
            button_color=TEXT_PRIMARY,
            button_hover_color="#E2E8F0",
            fg_color="#2A3347",
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(size=11),
            switch_width=38,
            switch_height=20,
        )
        self._wake_switch.pack(side="right")

    # ------------------------------------------------------------------
    # Mensagens do chat e status
    # ------------------------------------------------------------------
    def _set_status(self, status: str) -> None:
        self._current_status = status
        color = STATUS_COLORS.get(status, TEXT_SECONDARY)
        self._status_dot.configure(text_color=color)
        self._status_label.configure(text=status)

    def _compute_wraplength(self) -> int:
        try:
            scale = float(ctk.ScalingTracker.get_window_scaling(self.root) or 1.0)
            if scale <= 0:
                scale = 1.0
            raw_w = self.root.winfo_width()
            logical_w = int(raw_w / scale) if raw_w > 1 else DEFAULT_WIDTH
            if logical_w < MIN_WIDTH:
                logical_w = DEFAULT_WIDTH
        except Exception:
            logical_w = DEFAULT_WIDTH
        return max(180, logical_w - 145)

    def _on_window_configure(self, _event: Any = None) -> None:
        if self._closing:
            return
        if self._resize_job is not None:
            try:
                self.root.after_cancel(self._resize_job)
            except Exception:
                pass
        self._resize_job = self.root.after(120, self._update_bubble_wraplengths)

    def _update_bubble_wraplengths(self) -> None:
        self._resize_job = None
        if self._closing:
            return
        wrap = self._compute_wraplength()
        alive: list[ctk.CTkLabel] = []
        for lbl in self._bubble_labels:
            try:
                if lbl.winfo_exists():
                    lbl.configure(wraplength=wrap)
                    alive.append(lbl)
            except Exception:
                pass
        self._bubble_labels = alive

    def _append_message(self, role: str, text: str, meta: str = "") -> None:
        clean = (text or "").strip()
        if not clean:
            return

        now_str = datetime.now().strftime("%H:%M")
        wrap = self._compute_wraplength()

        container = ctk.CTkFrame(self._chat_frame, fg_color="transparent")
        container.pack(fill="x", padx=6, pady=4)

        if role == "user":
            bubble = ctk.CTkFrame(container, fg_color=BG_BUBBLE_USER, corner_radius=12)
            bubble.pack(anchor="e", padx=(36, 2))

            ctk.CTkLabel(
                bubble,
                text=f"Você · {now_str}",
                font=ctk.CTkFont(size=10, weight="bold"),
                text_color="#DBEAFE",
            ).pack(anchor="e", padx=10, pady=(6, 0))

            body = ctk.CTkLabel(
                bubble,
                text=clean,
                justify="left",
                anchor="w",
                wraplength=wrap,
                font=ctk.CTkFont(size=12),
                text_color=TEXT_USER,
            )
            body.pack(anchor="w", padx=10, pady=(2, 8))
            self._bubble_labels.append(body)

        elif role == "ze":
            bubble = ctk.CTkFrame(
                container,
                fg_color=BG_BUBBLE_ZE,
                corner_radius=12,
                border_width=1,
                border_color=BORDER_SUBTLE,
            )
            bubble.pack(anchor="w", padx=(2, 36))

            caption = f"Zé · {now_str}" + (f" · {meta}" if meta else "")
            ctk.CTkLabel(
                bubble,
                text=caption,
                font=ctk.CTkFont(size=10, weight="bold"),
                text_color="#60A5FA",
            ).pack(anchor="w", padx=10, pady=(6, 0))

            body = ctk.CTkLabel(
                bubble,
                text=clean,
                justify="left",
                anchor="w",
                wraplength=wrap,
                font=ctk.CTkFont(size=12),
                text_color=TEXT_PRIMARY,
            )
            body.pack(anchor="w", padx=10, pady=(2, 8))
            self._bubble_labels.append(body)

        else:
            pill = ctk.CTkFrame(
                container,
                fg_color=BG_BUBBLE_SYS,
                corner_radius=10,
                border_width=1,
                border_color=BORDER_SUBTLE,
            )
            pill.pack(anchor="center", padx=14)

            body = ctk.CTkLabel(
                pill,
                text=clean,
                justify="center",
                wraplength=max(180, wrap - 12),
                font=ctk.CTkFont(size=11),
                text_color=TEXT_SECONDARY,
            )
            body.pack(padx=10, pady=5)
            self._bubble_labels.append(body)

        self._message_widgets.append(container)
        while len(self._message_widgets) > MAX_CHAT_MESSAGES:
            oldest = self._message_widgets.pop(0)
            try:
                oldest.destroy()
            except Exception:
                pass

        self.root.after(20, self._scroll_chat_to_bottom)

    def _scroll_chat_to_bottom(self) -> None:
        if self._closing:
            return
        try:
            self._chat_frame._parent_canvas.yview_moveto(1.0)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Seletor Multi-IA e Modal de APIs
    # ------------------------------------------------------------------
    def _refresh_model_dropdown(self) -> None:
        models = self.brain.get_available_models(only_configured=False)
        active = self.brain.get_active_model()

        options: list[str] = []
        mapping: dict[str, tuple[str, str, bool]] = {}
        active_label = ""

        for item in models:
            pid = item["provider"]
            prov_label = item["provider_label"]
            model_id = item["model"]
            configured = bool(item["configured"])
            suffix = "" if configured else " (configurar API)"
            display = f"{prov_label} · {model_id}{suffix}"
            options.append(display)
            mapping[display] = (pid, model_id, configured)
            if pid == active.get("provider") and model_id == active.get("model"):
                active_label = display

        if not options:
            options = ["Nenhum provedor disponível"]

        self._model_map = mapping
        self._model_menu.configure(values=options)
        selected = active_label or options[0]
        self._current_model_label = selected
        self._model_var.set(selected)

    def _on_model_selected(self, chosen_label: str) -> None:
        entry = self._model_map.get(chosen_label)
        if not entry:
            return
        pid, model_id, configured = entry

        if not configured:
            # Reverte visualmente e abre o modal já focado no provedor escolhido
            self._model_var.set(self._current_model_label)
            spec = PROVIDER_SPECS[pid]
            self._append_message("system", f"Configure {spec.env_key} para ativar {spec.label}.")
            self.open_api_modal(focus_provider=pid)
            return

        res = self.brain.set_active_model(pid, model_id, persist=True)
        if not res.get("ok"):
            self._model_var.set(self._current_model_label)
            self._append_message("system", res.get("error", "Não foi possível trocar de modelo."))
            return

        self._refresh_model_dropdown()
        self._append_message("system", f"IA ativa: {res['provider_label']} ({res['model']})")

    def open_api_modal(self, focus_provider: str | None = None) -> None:
        if self._api_modal is not None:
            try:
                if self._api_modal.winfo_exists():
                    self._api_modal.lift()
                    self._api_modal.focus_force()
                    return
            except Exception:
                self._api_modal = None
        self._api_modal = ApiKeysModal(self, focus_provider=focus_provider)

    def open_mcp_modal(self) -> None:
        if self._mcp_modal is not None:
            try:
                if self._mcp_modal.winfo_exists():
                    self._mcp_modal.lift()
                    self._mcp_modal.focus_force()
                    return
            except Exception:
                self._mcp_modal = None
        self._mcp_modal = McpConfigModal(self)

    # ------------------------------------------------------------------
    # Modo Faz Tudo e Bridge MCP (100% assíncrono / thread-safe)
    # ------------------------------------------------------------------
    def _render_full_control_ui(self) -> None:
        if self._full_control_busy:
            self._full_control_btn.configure(
                state="disabled",
                text="Modo Faz Tudo: ...",
                fg_color="#3B2F2F",
                hover_color="#3B2F2F",
                border_color=FULL_CONTROL_BORDER,
                text_color="#FDBA74",
            )
            self._mcp_badge.configure(text="MCP: conectando...")
            if not self._mcp_badge.winfo_ismapped():
                self._mcp_badge.pack(side="left", padx=(8, 0))
            return

        if self._full_control_active:
            self._full_control_btn.configure(
                state="normal",
                text="Modo Faz Tudo: ON",
                fg_color=FULL_CONTROL_ON,
                hover_color=FULL_CONTROL_ON_HOVER,
                border_color=FULL_CONTROL_BORDER,
                text_color=TEXT_USER,
            )
            self._mcp_badge.configure(text=f"MCP: {self._mcp_tool_count} tools")
            if not self._mcp_badge.winfo_ismapped():
                self._mcp_badge.pack(side="left", padx=(8, 0))
            if not self._abort_btn.winfo_ismapped():
                self._abort_btn.pack(side="right")
        else:
            self._full_control_btn.configure(
                state="normal",
                text="Modo Faz Tudo: OFF",
                fg_color=BG_ELEVATED,
                hover_color="#262E3F",
                border_color=BORDER_SUBTLE,
                text_color=TEXT_SECONDARY,
            )
            if self._mcp_badge.winfo_ismapped():
                self._mcp_badge.pack_forget()
            if self._abort_btn.winfo_ismapped():
                self._abort_btn.pack_forget()

    def _on_full_control_clicked(self) -> None:
        if self._closing or self._full_control_busy:
            return
        if self._full_control_active:
            self.set_full_control_async(False)
        else:
            self.set_full_control_async(True)

    def set_full_control_async(self, enable: bool) -> None:
        if self._closing or self._full_control_busy:
            return
        self._full_control_busy = True
        self._render_full_control_ui()

        target = self._enable_full_control_worker if enable else self._disable_full_control_worker
        threading.Thread(
            target=target,
            name="ze-full-control-on" if enable else "ze-full-control-off",
            daemon=True,
        ).start()

    def reconnect_mcp_async(self) -> None:
        if self._closing or self._full_control_busy:
            return
        self._full_control_busy = True
        self._render_full_control_ui()
        threading.Thread(
            target=self._reconnect_mcp_worker,
            name="ze-mcp-reconnect",
            daemon=True,
        ).start()

    def _enable_full_control_worker(self) -> None:
        with self._full_control_lock:
            try:
                self.brain.enable_full_control_mode()
                status = self.brain.get_mcp_status()
            except Exception as exc:
                log.exception("Erro ao ativar Modo Faz Tudo")
                self._full_control_active = False
                self._full_control_busy = False
                self._mcp_tool_count = 0
                self._ui(self._render_full_control_ui)
                self._ui(self._update_tray_visuals)
                self._ui(
                    self._append_message,
                    "system",
                    f"Falha ao ativar Modo Faz Tudo: {type(exc).__name__}: {exc}",
                )
                return

            connected = status.get("connected_servers") or []
            errors = status.get("errors") or {}
            tool_count = int(status.get("tool_count", 0))

            self._full_control_active = True
            self._full_control_busy = False
            self._mcp_tool_count = tool_count

            msg = (
                f"Modo Faz Tudo ATIVADO: {len(connected)} servidor(es) MCP e {tool_count} ferramenta(s) conectada(s). "
                "Refatoração ativa de código liberada."
            )
            error_details: list[str] = []
            if errors:
                for srv_name, reason in sorted(errors.items()):
                    log.error("Falha ao conectar servidor MCP '%s': %s", srv_name, reason)
                    error_details.append(f"{srv_name}: {reason}")

            self._ui(self._render_full_control_ui)
            self._ui(self._update_tray_visuals)
            self._ui(self._append_message, "system", msg)
            if error_details:
                self._ui(
                    self._append_message,
                    "system",
                    "Aviso MCP — falha ao conectar: " + " | ".join(error_details),
                )

    def _disable_full_control_worker(self) -> None:
        with self._full_control_lock:
            try:
                self.brain.disable_full_control_mode()
            except Exception as exc:
                log.exception("Erro ao desativar Modo Faz Tudo")
                self._ui(
                    self._append_message,
                    "system",
                    f"Aviso ao encerrar Modo Faz Tudo: {type(exc).__name__}: {exc}",
                )
            finally:
                self._full_control_active = False
                self._full_control_busy = False
                self._mcp_tool_count = 0

            self._ui(self._render_full_control_ui)
            self._ui(self._update_tray_visuals)
            self._ui(
                self._append_message,
                "system",
                "Modo Faz Tudo DESATIVADO. Servidores MCP encerrados com segurança.",
            )

    def _reconnect_mcp_worker(self) -> None:
        with self._full_control_lock:
            try:
                if self._full_control_active or getattr(self.brain, "full_control_mode", False):
                    self.brain.disable_full_control_mode()
                self.brain.enable_full_control_mode()
                status = self.brain.get_mcp_status()
            except Exception as exc:
                log.exception("Erro ao reconectar servidores MCP")
                self._full_control_active = False
                self._full_control_busy = False
                self._mcp_tool_count = 0
                self._ui(self._render_full_control_ui)
                self._ui(self._update_tray_visuals)
                self._ui(
                    self._append_message,
                    "system",
                    f"Erro ao reconectar MCP: {type(exc).__name__}: {exc}",
                )
                return

            connected = status.get("connected_servers") or []
            errors = status.get("errors") or {}
            tool_count = int(status.get("tool_count", 0))

            self._full_control_active = True
            self._full_control_busy = False
            self._mcp_tool_count = tool_count

            msg = (
                f"MCP reconectado: {len(connected)} servidor(es) e {tool_count} ferramenta(s) ativa(s). "
                "Refatoração ativa de código liberada."
            )
            error_details: list[str] = []
            if errors:
                for srv_name, reason in sorted(errors.items()):
                    log.error("Falha ao reconectar servidor MCP '%s': %s", srv_name, reason)
                    error_details.append(f"{srv_name}: {reason}")

            self._ui(self._render_full_control_ui)
            self._ui(self._update_tray_visuals)
            self._ui(self._append_message, "system", msg)
            if error_details:
                self._ui(
                    self._append_message,
                    "system",
                    "Aviso MCP — falha ao reconectar: " + " | ".join(error_details),
                )

    def _on_abort_action(self) -> None:
        if self._closing:
            return
        try:
            self.brain.abort_current_action()
        except Exception as exc:
            log.exception("Erro ao abortar ação atual")
            self._append_message("system", f"Erro ao interromper ação: {exc}")
            return
        try:
            self.voice.tts.stop()
        except Exception:
            pass
        self._set_status(self._idle_status())
        self._append_message("system", "Ação atual interrompida imediatamente.")

    def _on_api_keys_saved(self, updated_keys: list[str], focus_provider: str | None = None) -> None:
        # Atualiza provider manager, config em memória e cliente Whisper STT sem reiniciar
        self.brain.providers.refresh_from_environ()

        for attr, pid in (
            ("gemini_api_key", "gemini"),
            ("groq_api_key", "groq"),
            ("openai_api_key", "openai"),
            ("deepseek_api_key", "deepseek"),
            ("openrouter_api_key", "openrouter"),
        ):
            try:
                object.__setattr__(self.config, attr, self.brain.providers.get_api_key(pid))
            except Exception:
                pass
        self.voice.stt.api_key = self.brain.providers.get_api_key("groq")

        if focus_provider and self.brain.providers.get_api_key(focus_provider):
            self.brain.set_active_model(focus_provider, persist=True)

        self._refresh_model_dropdown()
        names = ", ".join(updated_keys)
        self._append_message("system", f"Chaves atualizadas no .env e modelos recarregados ({names}).")

    # ------------------------------------------------------------------
    # Fixar no canto / Sempre no topo
    # ------------------------------------------------------------------
    def toggle_pin(self) -> None:
        self._is_pinned = not self._is_pinned
        self.root.attributes("-topmost", self._is_pinned)
        if self._is_pinned:
            self._snap_top_right()
            self._pin_btn.configure(
                text="📌 Fixado",
                fg_color=ACCENT,
                hover_color=ACCENT_HOVER,
                border_color=ACCENT,
                text_color=TEXT_USER,
            )
        else:
            self._pin_btn.configure(
                text="📌 Fixar",
                fg_color=BG_ELEVATED,
                hover_color="#262E3F",
                border_color=BORDER_SUBTLE,
                text_color=TEXT_PRIMARY,
            )

    # ------------------------------------------------------------------
    # Envio de texto e processamento no Cérebro (worker thread)
    # ------------------------------------------------------------------
    def _on_send_text(self, _event: Any = None) -> None:
        text = self._input_entry.get().strip()
        if not text or self._closing:
            return
        self._input_entry.delete(0, "end")
        self._append_message("user", text)

        threading.Thread(
            target=self._process_command_worker,
            args=(text, False),
            name="ze-text-brain",
            daemon=True,
        ).start()

    def _process_command_worker(self, command: str, is_voice: bool = False) -> None:
        with self._brain_lock:
            if self._shutdown_event.is_set():
                return
            self._ui(self._set_status, "Pensando...")
            try:
                reply = self.brain.process(command, is_voice=is_voice)
            except Exception as exc:
                log.exception("Erro ao processar comando no ZeBrain")
                self._ui(self._set_status, "Erro")
                self._ui(self._append_message, "system", f"Erro no cérebro: {type(exc).__name__}: {exc}")
                time.sleep(1.0)
                self._ui(self._set_status, self._idle_status())
                return

            if reply.text:
                route_tag = reply.route if reply.route not in ("", "local") else ""
                self._ui(self._append_message, "ze", reply.text, route_tag)

                if self.voice.tts.enabled and not self._shutdown_event.is_set():
                    self._ui(self._set_status, "Falando...")
                    try:
                        self.voice.speak(reply.text)
                    except Exception as exc:
                        log.exception("Erro ao reproduzir TTS no painel")
                        self._ui(self._append_message, "system", f"Falha no TTS: {exc}")

            self._ui(self._set_status, self._idle_status())
            if reply.should_exit:
                self._ui(self.quit_app)

    def _idle_status(self) -> str:
        if self._manual_recording:
            return "Ouvindo..."
        return "Pronto"

    # ------------------------------------------------------------------
    # Gravação de áudio sob demanda (botão 🎙)
    # ------------------------------------------------------------------
    def _on_record_button(self) -> None:
        if self._closing:
            return

        if self._manual_recording:
            if self._manual_record_stop is not None:
                self._manual_record_stop.set()
            return

        self._manual_recording = True
        stop_evt = threading.Event()
        self._manual_record_stop = stop_evt
        self._mic_btn.configure(
            text="⏹ Parar",
            fg_color=DANGER,
            hover_color=DANGER_HOVER,
            border_color=DANGER,
            text_color=TEXT_USER,
        )
        self._set_status("Ouvindo...")

        threading.Thread(
            target=self._manual_record_worker,
            args=(stop_evt,),
            name="ze-manual-mic",
            daemon=True,
        ).start()

    def _manual_record_worker(self, stop_evt: threading.Event) -> None:
        resume_wake = False
        try:
            # Pausa temporariamente o wake word para liberar o microfone sem disputa
            if self._wake_enabled and self._wake_session_stop is not None:
                resume_wake = True
                self._stop_wake_worker(wait_timeout=1.5)

            with self._mic_lock:
                if self._shutdown_event.is_set() or stop_evt.is_set():
                    return

                self._ui(self._set_status, "Ouvindo...")
                try:
                    self.voice.tts.play_chime(740.0, 0.08)
                except Exception:
                    pass
                time.sleep(0.18)

                wav = self.voice.listener.record_utterance(
                    max_duration_sec=10.0,
                    silence_duration_sec=0.95,
                    min_speech_duration_sec=0.35,
                    wait_for_speech_timeout_sec=8.0,
                    stop_event=stop_evt,
                )

            if not wav:
                self._ui(self._append_message, "system", "Nenhuma fala captada pelo microfone.")
                return

            self._ui(self._set_status, "Pensando...")
            transcript = self.voice._transcribe_command(wav, context="UI-Mic")
            if not transcript:
                self._ui(self._append_message, "system", "Não consegui transcrever o áudio.")
                return

            woke, rem = extract_wake_command(transcript, self.config.wake_words)
            cmd = rem if (woke and rem) else transcript
            if is_meaningless_utterance(cmd):
                self._ui(self._append_message, "system", f"Áudio ignorado (ruído): '{transcript}'")
                return

            self._ui(self._append_message, "user", cmd)
            self._process_command_worker(cmd, is_voice=True)

        except Exception as exc:
            log.exception("Erro na gravação de áudio sob demanda")
            self._ui(self._set_status, "Erro")
            self._ui(self._append_message, "system", f"Erro no microfone: {type(exc).__name__}: {exc}")
        finally:
            self._manual_recording = False
            self._manual_record_stop = None
            self._ui(self._reset_mic_button)
            self._ui(self._set_status, "Pronto")
            if resume_wake and self._wake_enabled and not self._shutdown_event.is_set():
                self._start_wake_worker()

    def _reset_mic_button(self) -> None:
        self._mic_btn.configure(
            text="🎙 Gravar Áudio",
            fg_color=BG_ELEVATED,
            hover_color="#283247",
            border_color=BORDER_SUBTLE,
            text_color=TEXT_PRIMARY,
        )

    # ------------------------------------------------------------------
    # Escuta em segundo plano ("Ei Zé" ON/OFF)
    # ------------------------------------------------------------------
    def _on_wake_switch_toggled(self) -> None:
        desired = bool(self._wake_var.get())
        self.set_wake_listening(desired)

    def set_wake_listening(self, enabled: bool) -> None:
        self._wake_enabled = bool(enabled)
        self._wake_var.set(self._wake_enabled)
        self._update_tray_visuals()

        if self._wake_enabled:
            if not self._manual_recording:
                self._start_wake_worker()
            self._append_message("system", 'Escuta "Ei Zé" ativada em segundo plano.')
        else:
            threading.Thread(
                target=self._stop_wake_worker,
                args=(1.2,),
                name="ze-wake-stop",
                daemon=True,
            ).start()
            self._append_message("system", 'Escuta "Ei Zé" pausada.')

    def _start_wake_worker(self) -> None:
        if self._shutdown_event.is_set() or not self._wake_enabled:
            return
        if self._wake_thread is not None and self._wake_thread.is_alive():
            return

        session_stop = threading.Event()
        self._wake_session_stop = session_stop
        self._wake_thread = threading.Thread(
            target=self._wake_loop_worker,
            args=(session_stop,),
            name="ze-wake-loop",
            daemon=True,
        )
        self._wake_thread.start()

    def _stop_wake_worker(self, wait_timeout: float = 1.2) -> None:
        stop_evt = self._wake_session_stop
        worker = self._wake_thread
        if stop_evt is not None:
            stop_evt.set()
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=wait_timeout)
        if self._wake_thread is worker:
            self._wake_thread = None
            self._wake_session_stop = None

    def _wake_loop_worker(self, session_stop: threading.Event) -> None:
        log.info("Loop de wake word em segundo plano iniciado.")
        try:
            while not self._shutdown_event.is_set() and not session_stop.is_set():
                with self._mic_lock:
                    if self._shutdown_event.is_set() or session_stop.is_set():
                        break
                    command = self.voice.listen_for_wake_and_command(
                        stop_event=session_stop,
                        on_wake=lambda: self._ui(self._set_status, "Ouvindo..."),
                    )

                if command is None:
                    break
                if not command.strip():
                    self._ui(self._set_status, "Pronto")
                    continue

                self._ui(self._append_message, "user", command)
                self._process_command_worker(command, is_voice=True)
        except Exception as exc:
            log.exception("Erro na escuta wake word em segundo plano")
            self._wake_enabled = False
            self._ui(self._wake_var.set, False)
            self._ui(self._set_status, "Pronto")
            self._ui(self._update_tray_visuals)
            self._ui(
                self._append_message,
                "system",
                f'Escuta "Ei Zé" desativada por erro de áudio: {type(exc).__name__}: {exc}',
            )
        finally:
            log.info("Loop de wake word encerrado.")

    # ------------------------------------------------------------------
    # Confirmação segura para ações destrutivas (compatível com pythonw)
    # ------------------------------------------------------------------
    def ask_confirmation(self, action_summary: str) -> tuple[bool, str]:
        """Exibe modal rápido de confirmação na UI thread e retorna (confirmado, motivo)."""
        if self._closing or self._shutdown_event.is_set():
            return False, "aplicativo encerrando"

        done = threading.Event()
        result: dict[str, Any] = {"approved": False, "reason": "cancelado"}

        def _show_dialog() -> None:
            self.show_from_tray()
            dlg = ctk.CTkToplevel(self.root)
            dlg.title("Confirmar Ação — Zé")
            dlg.configure(fg_color=BG_APP)
            dlg.resizable(False, False)
            dlg.transient(self.root)
            dlg.attributes("-topmost", True)
            dlg.grab_set()

            w, h = 360, 185
            sw = dlg.winfo_screenwidth()
            sh = dlg.winfo_screenheight()
            dlg.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")

            ctk.CTkLabel(
                dlg,
                text="Confirmar ação crítica",
                font=ctk.CTkFont(size=14, weight="bold"),
                text_color="#F59E0B",
            ).pack(anchor="w", padx=16, pady=(14, 4))

            ctk.CTkLabel(
                dlg,
                text=action_summary,
                wraplength=328,
                justify="left",
                font=ctk.CTkFont(size=12),
                text_color=TEXT_PRIMARY,
            ).pack(anchor="w", padx=16, pady=(2, 14))

            def _decide(approved: bool) -> None:
                result["approved"] = approved
                result["reason"] = "confirmado no painel" if approved else "cancelado no painel"
                try:
                    dlg.grab_release()
                except Exception:
                    pass
                dlg.destroy()
                done.set()

            dlg.protocol("WM_DELETE_WINDOW", lambda: _decide(False))

            btns = ctk.CTkFrame(dlg, fg_color="transparent")
            btns.pack(fill="x", padx=16, pady=(0, 14))

            ctk.CTkButton(
                btns,
                text="Cancelar",
                width=100,
                height=34,
                fg_color=BG_ELEVATED,
                hover_color="#262E3F",
                command=lambda: _decide(False),
            ).pack(side="left")

            ctk.CTkButton(
                btns,
                text="Confirmar",
                height=34,
                fg_color=DANGER,
                hover_color=DANGER_HOVER,
                font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda: _decide(True),
            ).pack(side="right", fill="x", expand=True, padx=(10, 0))

        self._ui(_show_dialog)
        done.wait(timeout=45.0)
        return bool(result["approved"]), str(result["reason"])

    # ------------------------------------------------------------------
    # Bandeja do Windows (pystray) e Ciclo de Vida
    # ------------------------------------------------------------------
    def _start_tray_icon(self) -> None:
        menu = pystray.Menu(
            pystray.MenuItem("Abrir Painel", self._tray_open, default=True),
            pystray.MenuItem(
                lambda _item: 'Pausar Voz ("Ei Zé")' if self._wake_enabled else 'Ativar Voz ("Ei Zé")',
                self._tray_toggle_voice,
            ),
            pystray.MenuItem(
                "Desativar Modo Faz Tudo",
                self._tray_disable_full_control,
                enabled=lambda _item: self._full_control_active,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Sair do Zé", self._tray_exit),
        )
        self._tray_icon = pystray.Icon(
            "ze_assistant",
            _create_tray_icon_image(listening=self._wake_enabled),
            "Zé — Assistente IA",
            menu=menu,
        )
        self._tray_thread = threading.Thread(
            target=self._run_tray_icon,
            name="ze-tray",
            daemon=True,
        )
        self._tray_thread.start()

    def _run_tray_icon(self) -> None:
        try:
            if self._tray_icon is not None:
                self._tray_icon.run()
        except Exception:
            log.exception("Erro no ícone da bandeja (pystray)")

    def _update_tray_visuals(self) -> None:
        icon = self._tray_icon
        if icon is None:
            return
        try:
            icon.icon = _create_tray_icon_image(listening=self._wake_enabled)
            icon.update_menu()
        except Exception:
            pass

    def _tray_open(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        self._ui(self.show_from_tray)

    def _tray_toggle_voice(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        self._ui(self.set_wake_listening, not self._wake_enabled)

    def _tray_disable_full_control(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        self._ui(self.set_full_control_async, False)

    def _tray_exit(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        self._ui(self.quit_app)

    def hide_to_tray(self) -> None:
        """Oculta a janela na bandeja do Windows sem encerrar o Zé."""
        if self._closing:
            return
        try:
            self.root.withdraw()
        except Exception:
            pass

    def show_from_tray(self) -> None:
        """Restaura o painel para a frente com foco."""
        if self._closing:
            return
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            if not self._is_pinned:
                self.root.attributes("-topmost", True)
                self.root.after(120, lambda: self._safe_run_ui(self.root.attributes, "-topmost", False))
            self.root.focus_force()
            self._input_entry.focus_set()
        except Exception:
            pass

    def _shutdown_full_control_async(self) -> None:
        if not (self._full_control_active or getattr(self.brain, "full_control_mode", False)):
            return
        self._full_control_active = False

        def _cleanup() -> None:
            with self._full_control_lock:
                try:
                    self.brain.disable_full_control_mode()
                except Exception:
                    log.exception("Erro ao encerrar Modo Faz Tudo na saída")

        t = threading.Thread(target=_cleanup, name="ze-full-control-shutdown", daemon=True)
        self._mcp_shutdown_thread = t
        t.start()

    def quit_app(self) -> None:
        """Encerra com segurança todas as threads, bandeja e janela."""
        if self._closing:
            return
        self._closing = True
        self._shutdown_event.set()
        self._wake_enabled = False

        self._shutdown_full_control_async()

        if self._wake_session_stop is not None:
            self._wake_session_stop.set()
        if self._manual_record_stop is not None:
            self._manual_record_stop.set()

        try:
            self.voice.tts.stop()
        except Exception:
            pass

        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
            self._tray_icon = None

        try:
            self.root.quit()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self) -> None:
        """Inicia o painel, a mensagem inicial e o loop de eventos do Tkinter."""
        active = self.brain.get_active_model()
        mode_tag = "ATIVO" if self.live else "DRY-RUN"
        self._append_message(
            "ze",
            "Zé pronto e conectado ao IA-HARD. Pode digitar, clicar em 🎙 ou chamar 'Ei Zé'.",
            f"{mode_tag} · {active.get('provider_label', '')}",
        )
        if not self.config.groq_api_key and not self.voice.text_mode:
            self._append_message(
                "system",
                "GROQ_API_KEY não definida no .env — clique em ⚙ para configurar (STT Whisper usa Groq).",
            )

        if self._wake_enabled:
            self._start_wake_worker()

        # Auto-inicia o Modo Faz Tudo e conecta os servidores MCP em segundo plano sem travar a UI
        self.root.after(0, lambda: self.set_full_control_async(True))

        try:
            self.root.mainloop()
        finally:
            self._closing = True
            self._shutdown_event.set()
            self._stop_wake_worker(wait_timeout=1.5)
            if self._mcp_shutdown_thread is not None and self._mcp_shutdown_thread.is_alive():
                self._mcp_shutdown_thread.join(timeout=3.0)
            elif self._full_control_active or getattr(self.brain, "full_control_mode", False):
                try:
                    self.brain.disable_full_control_mode()
                except Exception:
                    log.exception("Erro ao desconectar MCP no encerramento")
            if self._tray_icon is not None:
                try:
                    self._tray_icon.stop()
                except Exception:
                    pass
                self._tray_icon = None
            if self._on_shutdown is not None:
                try:
                    self._on_shutdown()
                except Exception:
                    log.exception("Erro no callback de encerramento do painel")


def run_ze_ui(
    config: ZeConfig,
    brain: ZeBrain,
    voice: VoiceIO,
    live: bool = False,
    start_wake_listening: bool = True,
    on_shutdown: Callable[[], None] | None = None,
) -> ZeDesktopPanel:
    """Factory helper para instanciar o painel (usado por ze_assistant/main.py)."""
    return ZeDesktopPanel(
        config=config,
        brain=brain,
        voice=voice,
        live=live,
        start_wake_listening=start_wake_listening,
        on_shutdown=on_shutdown,
    )
