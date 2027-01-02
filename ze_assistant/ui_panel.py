"""Ponte Python/JS do aplicativo desktop 'Zé IA' via pywebview."""

from __future__ import annotations

import ctypes
import json
import logging
import os
import queue
import sys
import threading
import uuid
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any

import webview

from .brain import ZeBrain
from .config import ZeConfig
from .llm_providers import PROVIDER_ORDER, PROVIDER_SPECS, save_api_key
from .mcp_bridge import DEFAULT_MCP_CONFIG_PATH, read_mcp_config_text, save_mcp_config
from .settings_store import (
    delete_app_project,
    find_app_project,
    load_settings,
    update_settings_section,
    upsert_app_project,
)
from .voice_io import VoiceIO, extract_wake_command, is_meaningless_utterance, is_whisper_hallucination

log = logging.getLogger(__name__)

WEB_UI_DIR = Path(__file__).resolve().parent / "web_ui"
CHAT_WORKER_TIMEOUT_SEC = 90.0
MAX_SESSION_CONVERSATIONS = 15
SESSION_TITLE_MAX_LEN = 30

_HWND_TOPMOST = -1
_HWND_NOTOPMOST = -2
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010


def _now_time() -> str:
    return datetime.now().strftime("%H:%M")


def _make_conversation_title(text: str) -> str:
    clean = " ".join((text or "").split())
    if not clean:
        return "Nova conversa"
    if len(clean) <= SESSION_TITLE_MAX_LEN:
        return clean
    return clean[: SESSION_TITLE_MAX_LEN - 1].rstrip() + "…"


def _find_window_hwnd_win32(window: webview.Window) -> int | None:
    """Resolve o HWND nativo da janela pywebview sem acessar propriedades WinForms fora da STA."""
    native = getattr(window, "native", None)
    if native is not None:
        try:
            handle = getattr(native, "Handle", None)
            if handle is not None:
                hwnd = int(handle.ToInt64()) if hasattr(handle, "ToInt64") else int(handle)
                if hwnd:
                    return hwnd
        except Exception as exc:
            log.debug("Leitura direta de native.Handle indisponível: %s", exc)

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    current_pid = os.getpid()
    target_title = str(getattr(window, "title", "") or "Zé IA")
    found_hwnd: list[int] = []

    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value != current_pid:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        if buf.value == target_title:
            found_hwnd.insert(0, int(hwnd))
            return False
        if not found_hwnd:
            found_hwnd.append(int(hwnd))
        return True

    user32.EnumWindows(enum_proc(_callback), 0)
    return found_hwnd[0] if found_hwnd else None


def _apply_native_always_on_top(window: webview.Window, enabled: bool) -> None:
    """Aplica estado topmost via Win32 SetWindowPos (seguro em qualquer thread)."""
    if sys.platform != "win32":
        window.on_top = bool(enabled)
        return

    hwnd = _find_window_hwnd_win32(window)
    if not hwnd:
        raise RuntimeError("Handle nativo (HWND) da janela não encontrado.")

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetWindowPos.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL

    insert_after = _HWND_TOPMOST if enabled else _HWND_NOTOPMOST
    flags = _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE
    ok = user32.SetWindowPos(
        ctypes.c_void_p(hwnd),
        ctypes.c_void_p(insert_after),
        0,
        0,
        0,
        0,
        flags,
    )
    if not ok:
        err_code = ctypes.get_last_error()
        raise OSError(err_code, f"SetWindowPos falhou (WinError {err_code})")


def _format_tool_label(tool_name: str) -> str:
    raw = (tool_name or "").strip()
    if not raw:
        return "ferramenta"
    if raw.startswith("mcp__"):
        parts = [p for p in raw.split("__") if p]
        if len(parts) >= 3:
            return f"{parts[1]} · {parts[2]}"
        if len(parts) == 2:
            return parts[1]
    return raw


def _extract_mcp_errors(mcp_status: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    if not isinstance(mcp_status, dict):
        return issues

    top_err = str(mcp_status.get("error") or "").strip()
    if top_err:
        issues.append(top_err)

    raw_errors = mcp_status.get("errors")
    if isinstance(raw_errors, dict):
        for srv, msg in raw_errors.items():
            if msg:
                issues.append(f"{srv}: {msg}")
    elif isinstance(raw_errors, list):
        for item in raw_errors:
            if item:
                issues.append(str(item))

    servers = mcp_status.get("servers")
    if isinstance(servers, list):
        for srv in servers:
            if isinstance(srv, dict) and srv.get("error"):
                name = srv.get("name") or srv.get("id") or "servidor"
                entry = f"{name}: {srv['error']}"
                if entry not in issues:
                    issues.append(entry)
    elif isinstance(servers, dict):
        for name, srv in servers.items():
            if isinstance(srv, dict) and srv.get("error"):
                entry = f"{name}: {srv['error']}"
                if entry not in issues:
                    issues.append(entry)
    return issues


class _ZeBridgeApi:
    """API exposta ao frontend via `window.pywebview.api`."""

    def __init__(self, app: ZeDesktopApp) -> None:
        self._app = app

    def get_initial_state(self) -> dict[str, Any]:
        return self._app.build_state_snapshot()

    def send_message(self, text: str, request_id: str | None = None) -> dict[str, Any]:
        return self._app.submit_text_message(text, client_request_id=request_id)

    def cancel_current_action(self) -> dict[str, Any]:
        return self._app.cancel_current_action()

    def start_new_conversation(self) -> dict[str, Any]:
        return self._app.start_new_conversation()

    def select_conversation(self, session_id: str) -> dict[str, Any]:
        return self._app.select_conversation(session_id)

    def delete_conversation(self, session_id: str) -> dict[str, Any]:
        return self._app.delete_conversation(session_id)

    def select_model(self, provider: str, model: str) -> dict[str, Any]:
        return self._app.select_model(provider, model)

    def toggle_always_on_top(self) -> dict[str, Any]:
        return self._app.toggle_always_on_top()

    def toggle_full_control(self) -> dict[str, Any]:
        return self._app.toggle_full_control()

    def toggle_wake_listening(self) -> dict[str, Any]:
        return self._app.toggle_wake_listening()

    def start_voice_dictation(self) -> dict[str, Any]:
        return self._app.start_voice_dictation()

    def finish_voice_dictation(self) -> dict[str, Any]:
        return self._app.finish_voice_dictation()

    def cancel_voice_dictation(self) -> dict[str, Any]:
        return self._app.cancel_voice_dictation()

    def resolve_confirmation(self, request_id: str, approved: bool) -> dict[str, Any]:
        return self._app.resolve_confirmation(request_id, approved)

    # Apps & Projetos
    def list_apps_projects(self) -> dict[str, Any]:
        return self._app.list_apps_projects()

    def save_app_project(self, entry: dict[str, Any]) -> dict[str, Any]:
        return self._app.save_app_project(entry)

    def delete_app_project(self, project_id: str) -> dict[str, Any]:
        return self._app.delete_app_project(project_id)

    def open_app_project(self, project_id: str) -> dict[str, Any]:
        return self._app.open_app_project(project_id)

    # MCP & Ferramentas
    def get_mcp_panel_data(self) -> dict[str, Any]:
        return self._app.get_mcp_panel_data()

    def set_mcp_auto_connect(self, enabled: bool) -> dict[str, Any]:
        return self._app.set_mcp_auto_connect(enabled)

    def save_mcp_config_json(self, json_text: str) -> dict[str, Any]:
        return self._app.save_mcp_config_json(json_text)

    def reconnect_mcp(self) -> dict[str, Any]:
        return self._app.reconnect_mcp()

    # Configurações
    def get_settings_data(self) -> dict[str, Any]:
        return self._app.get_settings_data()

    def save_provider_key(self, provider: str, api_key: str) -> dict[str, Any]:
        return self._app.save_provider_key(provider, api_key)

    def update_voice_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        return self._app.update_voice_settings(updates)

    def save_personality(self, custom_instructions: str) -> dict[str, Any]:
        return self._app.save_personality(custom_instructions)

    def set_always_on_top(self, enabled: bool) -> dict[str, Any]:
        return self._app.set_always_on_top(enabled)


class ZeDesktopApp:
    """Controlador da janela nativa pywebview com fila assíncrona de eventos e cancelamento real."""

    def __init__(
        self,
        config: ZeConfig,
        brain: ZeBrain,
        voice: VoiceIO,
        start_wake_listening: bool = True,
    ) -> None:
        self.config = config
        self.brain = brain
        self.voice = voice

        settings = load_settings()
        self._always_on_top = bool(settings["window"]["always_on_top"])
        self._auto_connect_mcp = bool(settings["mcp"]["auto_connect"])
        self._wake_desired = bool(start_wake_listening and settings["voice"]["wake_on_startup"])

        self.voice.tts.enabled = bool(settings["voice"]["tts_enabled"] and not settings["voice"]["muted"])

        self._window: webview.Window | None = None
        self._window_ready = threading.Event()
        self._api = _ZeBridgeApi(self)

        self._event_queue: queue.Queue[tuple[str, str] | None] = queue.Queue()

        self._status: str = "ready"
        self._turn_lock = threading.Lock()
        self._turn_seq: int = 0
        self._active_request_id: str | None = None
        self._is_busy = False
        self._recording_manual = False

        self._mcp_lock = threading.Lock()
        self._mcp_pending = False
        self._mcp_transition: str = "idle"

        self._shutdown_lock = threading.Lock()
        self._is_shutting_down = False

        self._wake_lock = threading.Lock()
        self._wake_stop = threading.Event()
        self._wake_thread: threading.Thread | None = None

        self._dictation_stop = threading.Event()
        self._dictation_cancel = threading.Event()

        self._confirm_lock = threading.Lock()
        self._pending_confirms: dict[str, tuple[threading.Event, list[bool]]] = {}

        self._sessions_lock = threading.Lock()
        self._sessions: list[dict[str, Any]] = []
        self._active_session_id: str | None = None

        self._event_thread = threading.Thread(
            target=self._event_dispatch_loop,
            name="ZeEventDispatcher",
            daemon=True,
        )
        self._event_thread.start()

    # ------------------------------------------------------------------
    # Emissão centralizada e segura Python -> Frontend (`window.__zeEvent`)
    # ------------------------------------------------------------------
    def _emit_event(self, event_name: str, payload: dict[str, Any]) -> None:
        if self._is_shutting_down:
            return
        try:
            encoded_event = json.dumps(str(event_name))
            encoded_payload = json.dumps(payload if payload is not None else {}, default=str)
        except Exception:
            log.exception("Falha ao serializar payload JSON do evento '%s'", event_name)
            return

        script = "window.__zeEvent && window.__zeEvent(" + encoded_event + ", " + encoded_payload + ");"
        self._event_queue.put((event_name, script))

    def _event_dispatch_loop(self) -> None:
        while not self._is_shutting_down:
            if not self._window_ready.wait(timeout=0.25):
                continue
            try:
                item = self._event_queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if item is None:
                break
            event_name, script = item
            win = self._window
            if win is None or self._is_shutting_down:
                continue
            try:
                win.evaluate_js(script)
            except Exception as exc:
                if not self._is_shutting_down:
                    log.warning("Falha ao despachar evento '%s' via evaluate_js: %s", event_name, exc)

    def _idle_status(self) -> str:
        return "listening" if self.is_wake_active() else "ready"

    def _set_status(self, status: str) -> None:
        self._status = status
        self._emit_event(
            "status",
            {
                "status": status,
                "busy": self._is_busy,
                "recording": self._recording_manual,
                "wake_active": self.is_wake_active(),
                "active_request_id": self._active_request_id,
            },
        )

    def _build_mcp_payload(self) -> dict[str, Any]:
        st = dict(self.brain.get_mcp_status() or {})
        with self._mcp_lock:
            st["pending"] = self._mcp_pending
            st["transition"] = self._mcp_transition
        st["full_control_mode"] = bool(self.brain.full_control_mode)
        return st

    def _emit_mcp_state(self) -> None:
        self._emit_event("mcp", self._build_mcp_payload())

    def _emit_models_state(self) -> None:
        self._emit_event(
            "models",
            {
                "active_model": self.brain.get_active_model(),
                "models": self.brain.get_available_models(only_configured=False),
            },
        )

    # ------------------------------------------------------------------
    # Conversas da sessão atual (somente em memória, nunca em disco)
    # ------------------------------------------------------------------
    def _find_session_unlocked(self, session_id: str | None) -> dict[str, Any] | None:
        if not session_id:
            return None
        for conv in self._sessions:
            if conv["id"] == session_id:
                return conv
        return None

    def _serialize_sessions_payload_unlocked(self) -> dict[str, Any]:
        return {
            "active_id": self._active_session_id,
            "sessions": [
                {
                    "id": conv["id"],
                    "title": conv["title"],
                    "message_count": len(conv["messages"]),
                }
                for conv in self._sessions
            ],
        }

    def _save_active_brain_history_unlocked(self) -> None:
        active = self._find_session_unlocked(self._active_session_id)
        if active is not None:
            active["brain_history"] = self.brain.get_history_snapshot()

    def _record_user_message(self, text: str, time_label: str, source: str) -> str:
        with self._sessions_lock:
            conv = self._find_session_unlocked(self._active_session_id)
            if conv is None:
                conv = {
                    "id": f"conv-{uuid.uuid4().hex[:8]}",
                    "title": _make_conversation_title(text),
                    "messages": [],
                    "brain_history": [],
                }
                self._sessions.insert(0, conv)
                if len(self._sessions) > MAX_SESSION_CONVERSATIONS:
                    del self._sessions[MAX_SESSION_CONVERSATIONS:]
                self._active_session_id = conv["id"]
            conv["messages"].append(
                {
                    "role": "user",
                    "text": text,
                    "time": time_label,
                    "source": source,
                }
            )
            session_id = conv["id"]
            payload = self._serialize_sessions_payload_unlocked()
        self._emit_event("sessions", payload)
        return session_id

    def _record_assistant_message(
        self,
        session_id: str | None,
        request_id: str,
        text: str,
        time_label: str,
        model: str = "",
        status: str = "ok",
    ) -> None:
        with self._sessions_lock:
            conv = self._find_session_unlocked(session_id or self._active_session_id)
            if conv is None:
                return
            conv["messages"].append(
                {
                    "role": "assistant",
                    "request_id": request_id,
                    "text": text,
                    "time": time_label,
                    "model": model,
                    "status": status,
                }
            )
            if conv["id"] == self._active_session_id:
                conv["brain_history"] = self.brain.get_history_snapshot()

    def start_new_conversation(self) -> dict[str, Any]:
        try:
            with self._sessions_lock:
                active = self._find_session_unlocked(self._active_session_id)
                if active is None and not self._is_busy and not self._recording_manual:
                    payload = self._serialize_sessions_payload_unlocked()
                    return {"ok": True, "already_empty": True, **payload}

            if self._is_busy or self._recording_manual:
                self.cancel_current_action()

            with self._sessions_lock:
                self._save_active_brain_history_unlocked()
                self._active_session_id = None
                self.brain.set_history([])
                payload = self._serialize_sessions_payload_unlocked()

            self._emit_event("sessions", payload)
            self._emit_event("conversation_cleared", {})
            return {"ok": True, "already_empty": False, **payload}
        except Exception as exc:
            log.exception("Falha ao iniciar nova conversa")
            return {"ok": False, "error": f"Erro ao iniciar nova conversa: {exc}"}

    def select_conversation(self, session_id: str) -> dict[str, Any]:
        target_id = (session_id or "").strip()
        if not target_id:
            return {"ok": False, "error": "Identificador de conversa inválido."}

        try:
            with self._sessions_lock:
                if target_id == self._active_session_id:
                    active = self._find_session_unlocked(target_id)
                    if active is None:
                        return {"ok": False, "error": "Conversa não encontrada na sessão atual."}
                    payload = self._serialize_sessions_payload_unlocked()
                    return {
                        "ok": True,
                        "unchanged": True,
                        "conversation": {
                            "id": active["id"],
                            "title": active["title"],
                            "messages": list(active["messages"]),
                        },
                        **payload,
                    }

            if self._is_busy or self._recording_manual:
                self.cancel_current_action()

            with self._sessions_lock:
                target = self._find_session_unlocked(target_id)
                if target is None:
                    log.warning("Tentativa de selecionar conversa inexistente: %s", target_id)
                    return {"ok": False, "error": "Conversa não encontrada na sessão atual."}

                self._save_active_brain_history_unlocked()
                self._active_session_id = target["id"]
                self.brain.set_history(target["brain_history"])
                conv_copy = {
                    "id": target["id"],
                    "title": target["title"],
                    "messages": list(target["messages"]),
                }
                payload = self._serialize_sessions_payload_unlocked()

            self._emit_event("sessions", payload)
            return {"ok": True, "unchanged": False, "conversation": conv_copy, **payload}
        except Exception as exc:
            log.exception("Falha ao alternar para conversa '%s'", target_id)
            return {"ok": False, "error": f"Não foi possível restaurar a conversa: {exc}"}

    def delete_conversation(self, session_id: str) -> dict[str, Any]:
        target_id = (session_id or "").strip()
        if not target_id:
            return {"ok": False, "error": "Identificador de conversa inválido."}

        try:
            was_active = False
            with self._sessions_lock:
                idx = next((i for i, c in enumerate(self._sessions) if c["id"] == target_id), -1)
                if idx < 0:
                    log.warning("Tentativa de remover conversa inexistente: %s", target_id)
                    return {"ok": False, "error": "Conversa não encontrada na sessão atual."}
                was_active = self._active_session_id == target_id

            if was_active and (self._is_busy or self._recording_manual):
                self.cancel_current_action()

            with self._sessions_lock:
                self._sessions = [c for c in self._sessions if c["id"] != target_id]
                if was_active:
                    self._active_session_id = None
                    self.brain.set_history([])
                payload = self._serialize_sessions_payload_unlocked()

            self._emit_event("sessions", payload)
            if was_active:
                self._emit_event("conversation_cleared", {})
            return {"ok": True, "deleted_id": target_id, "was_active": was_active, **payload}
        except Exception as exc:
            log.exception("Falha ao remover conversa '%s'", target_id)
            return {"ok": False, "error": f"Não foi possível remover a conversa: {exc}"}

    # ------------------------------------------------------------------
    # Snapshot inicial e preferências de janela / modelo
    # ------------------------------------------------------------------
    def build_state_snapshot(self) -> dict[str, Any]:
        with self._sessions_lock:
            sessions_payload = self._serialize_sessions_payload_unlocked()
            active = self._find_session_unlocked(self._active_session_id)
            active_messages = list(active["messages"]) if active is not None else []
        return {
            "status": self._status,
            "busy": self._is_busy,
            "recording": self._recording_manual,
            "always_on_top": self._always_on_top,
            "wake_active": self.is_wake_active(),
            "active_request_id": self._active_request_id,
            "active_model": self.brain.get_active_model(),
            "models": self.brain.get_available_models(only_configured=False),
            "mcp": self._build_mcp_payload(),
            "sessions": sessions_payload["sessions"],
            "active_session_id": sessions_payload["active_id"],
            "active_messages": active_messages,
        }

    def select_model(self, provider: str, model: str) -> dict[str, Any]:
        res = self.brain.set_active_model(provider=provider, model=model, persist=True)
        self._emit_models_state()
        return res

    def set_always_on_top(self, enabled: bool) -> dict[str, Any]:
        target = bool(enabled)
        previous = self._always_on_top
        try:
            if self._window is not None:
                _apply_native_always_on_top(self._window, target)
            self._always_on_top = target
            update_settings_section("window", {"always_on_top": self._always_on_top})
            self._emit_event("window", {"always_on_top": self._always_on_top})
            return {"ok": True, "always_on_top": self._always_on_top}
        except Exception as exc:
            log.exception("Falha ao alterar 'Fixar no topo' para %s", target)
            self._always_on_top = previous
            self._emit_event("window", {"always_on_top": self._always_on_top})
            return {
                "ok": False,
                "always_on_top": self._always_on_top,
                "error": f"Não foi possível alterar 'Fixar no topo': {exc}",
            }

    def toggle_always_on_top(self) -> dict[str, Any]:
        return self.set_always_on_top(not self._always_on_top)

    # ------------------------------------------------------------------
    # Modo Faz Tudo (toggle assíncrono com bloqueio de clique duplo)
    # ------------------------------------------------------------------
    def _run_mcp_transition(self, enable: bool, is_startup: bool = False) -> dict[str, Any]:
        with self._mcp_lock:
            if self._mcp_pending:
                return {"ok": False, "pending": True, "error": "Transição do Modo Faz Tudo já em andamento."}
            self._mcp_pending = True
            self._mcp_transition = "connecting" if enable else "disconnecting"

        self._emit_mcp_state()

        def _worker() -> None:
            toast_level = "info"
            toast_msg = ""
            try:
                if enable:
                    st = self.brain.enable_full_control_mode()
                    tools = int(st.get("tool_count") or 0)
                    mcp_errors = _extract_mcp_errors(st)
                    if mcp_errors:
                        toast_level = "error"
                        toast_msg = f"Modo Faz Tudo ativo ({tools} tools), com alerta MCP: {mcp_errors[0]}"
                    elif not is_startup:
                        toast_level = "success"
                        toast_msg = f"Modo Faz Tudo ativado · {tools} ferramenta(s) pronta(s)."
                else:
                    self.brain.disable_full_control_mode()
                    toast_level = "info"
                    toast_msg = "Modo Faz Tudo desativado."
            except Exception as exc:
                log.exception("Falha ao alternar Modo Faz Tudo (enable=%s)", enable)
                if enable:
                    self.brain.full_control_mode = False
                toast_level = "error"
                toast_msg = f"Falha no Modo Faz Tudo: {exc}"
            finally:
                with self._mcp_lock:
                    self._mcp_pending = False
                    self._mcp_transition = "idle"
                self._emit_mcp_state()
                if toast_msg and not self._is_shutting_down:
                    self._emit_event("toast", {"level": toast_level, "message": toast_msg})

        threading.Thread(target=_worker, name="ZeMCPWorker", daemon=True).start()
        return {"ok": True, "pending": True, "target": enable}

    def toggle_full_control(self) -> dict[str, Any]:
        target = not bool(self.brain.full_control_mode)
        return self._run_mcp_transition(target, is_startup=False)

    def reconnect_mcp(self) -> dict[str, Any]:
        return self._run_mcp_transition(True, is_startup=False)

    # ------------------------------------------------------------------
    # Apps & Projetos
    # ------------------------------------------------------------------
    def list_apps_projects(self) -> dict[str, Any]:
        return {"ok": True, "items": load_settings().get("apps_projects") or []}

    def save_app_project(self, entry: dict[str, Any]) -> dict[str, Any]:
        try:
            saved = upsert_app_project(entry)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        self.brain._clear_cache()
        return {"ok": True, "item": saved, "items": load_settings().get("apps_projects") or []}

    def delete_app_project(self, project_id: str) -> dict[str, Any]:
        removed = delete_app_project(project_id)
        if not removed:
            return {"ok": False, "error": "Item não encontrado."}
        self.brain._clear_cache()
        return {"ok": True, "items": load_settings().get("apps_projects") or []}

    def open_app_project(self, project_id: str) -> dict[str, Any]:
        item = find_app_project(project_id)
        if item is None:
            return {"ok": False, "error": "App/projeto não encontrado."}
        return self.brain.toolkit.open_app(item["id"])

    # ------------------------------------------------------------------
    # MCP & Ferramentas
    # ------------------------------------------------------------------
    def _mcp_config_path(self) -> Path:
        if hasattr(self.brain.toolkit, "mcp_bridge"):
            return Path(self.brain.toolkit.mcp_bridge.config_path)
        return DEFAULT_MCP_CONFIG_PATH

    def get_mcp_panel_data(self) -> dict[str, Any]:
        cfg_path = self._mcp_config_path()
        settings = load_settings()
        return {
            "ok": True,
            "auto_connect": bool(settings["mcp"]["auto_connect"]),
            "config_path": str(cfg_path),
            "config_json": read_mcp_config_text(cfg_path),
            "status": self._build_mcp_payload(),
        }

    def set_mcp_auto_connect(self, enabled: bool) -> dict[str, Any]:
        self._auto_connect_mcp = bool(enabled)
        update_settings_section("mcp", {"auto_connect": self._auto_connect_mcp})
        return {"ok": True, "auto_connect": self._auto_connect_mcp}

    def save_mcp_config_json(self, json_text: str) -> dict[str, Any]:
        cfg_path = self._mcp_config_path()
        res = save_mcp_config(json_text, config_path=cfg_path)
        if res.get("ok"):
            self._emit_mcp_state()
        return res

    # ------------------------------------------------------------------
    # Configurações (Provedores, Voz & Personalidade)
    # ------------------------------------------------------------------
    def _build_providers_snapshot(self) -> list[dict[str, Any]]:
        self.brain.providers.refresh_from_environ()
        providers: list[dict[str, Any]] = []
        for pid in PROVIDER_ORDER:
            spec = PROVIDER_SPECS[pid]
            key_val = self.brain.providers.get_api_key(pid)
            providers.append(
                {
                    "id": pid,
                    "label": spec.label,
                    "env_key": spec.env_key,
                    "configured": bool(key_val),
                    "api_key": key_val,
                    "default_model": self.brain.providers.get_provider_model(pid),
                }
            )
        return providers

    def get_settings_data(self) -> dict[str, Any]:
        settings = load_settings()
        return {
            "ok": True,
            "settings": settings,
            "wake_active": self.is_wake_active(),
            "always_on_top": self._always_on_top,
            "providers": self._build_providers_snapshot(),
        }

    def save_provider_key(self, provider: str, api_key: str) -> dict[str, Any]:
        pid = (provider or "").strip().lower()
        clean_key = (api_key or "").strip()
        res = save_api_key(pid, clean_key, env_path=self.brain.providers.env_path)
        if not res.get("ok"):
            return res

        cfg_attr = f"{pid}_api_key"
        if hasattr(self.config, cfg_attr):
            try:
                setattr(self.config, cfg_attr, clean_key)
            except Exception:
                object.__setattr__(self.config, cfg_attr, clean_key)

        self.brain.providers.refresh_from_environ()
        self._emit_models_state()
        return {
            "ok": True,
            "provider": pid,
            "configured": bool(clean_key),
            "providers": self._build_providers_snapshot(),
        }

    def update_voice_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        allowed = {k: bool(v) for k, v in (updates or {}).items() if k in {"wake_on_startup", "tts_enabled", "muted"}}
        saved = update_settings_section("voice", allowed)
        voice_cfg = saved["voice"]

        tts_active = bool(voice_cfg["tts_enabled"] and not voice_cfg["muted"])
        self.voice.tts.enabled = tts_active
        if not tts_active:
            self.voice.tts.stop()

        if "wake_on_startup" in allowed:
            self._wake_desired = bool(voice_cfg["wake_on_startup"])
            if self._wake_desired:
                self._start_wake_loop()
            else:
                self._stop_wake_loop()
            self._set_status(self._idle_status())

        return {
            "ok": True,
            "voice": voice_cfg,
            "wake_active": self.is_wake_active(),
        }

    def save_personality(self, custom_instructions: str) -> dict[str, Any]:
        saved = update_settings_section("personality", {"custom_instructions": custom_instructions or ""})
        self.brain._clear_cache()
        return {"ok": True, "personality": saved["personality"]}

    # ------------------------------------------------------------------
    # Cancelamento Global (`cancel_current_action`)
    # ------------------------------------------------------------------
    def _is_turn_current(self, turn_seq: int) -> bool:
        with self._turn_lock:
            return not self._is_shutting_down and self._turn_seq == turn_seq

    def _abort_pending_confirmations(self, emit: bool = True) -> None:
        had_pending = False
        with self._confirm_lock:
            for event, holder in self._pending_confirms.values():
                holder[0] = False
                event.set()
                had_pending = True
            self._pending_confirms.clear()
        if had_pending and emit:
            self._emit_event("confirm_cancelled", {})

    def cancel_current_action(self) -> dict[str, Any]:
        with self._turn_lock:
            cancelled_req_id = self._active_request_id
            was_recording = self._recording_manual
            self._turn_seq += 1
            self._active_request_id = None
            self._is_busy = False
            self._recording_manual = False

        self._dictation_cancel.set()
        self._dictation_stop.set()
        self._abort_pending_confirmations()
        self.voice.tts.stop()
        self.brain.abort_current_action()

        if was_recording:
            self._emit_event("voice_dictation", {"state": "idle"})
        if cancelled_req_id:
            now_str = _now_time()
            self._record_assistant_message(
                self._active_session_id,
                cancelled_req_id,
                "Ação cancelada.",
                now_str,
                status="cancelled",
            )
            self._emit_event(
                "chat_cancelled",
                {
                    "request_id": cancelled_req_id,
                    "text": "Ação cancelada.",
                    "time": now_str,
                },
            )
        self._set_status(self._idle_status())
        return {"ok": True, "cancelled_request_id": cancelled_req_id}

    # ------------------------------------------------------------------
    # Chat Assíncrono com `request_id`, progresso em tempo real e timeout
    # ------------------------------------------------------------------
    def _allocate_turn(self, preferred_request_id: str | None = None) -> tuple[int, str] | None:
        with self._turn_lock:
            if self._is_busy or self._recording_manual:
                return None
            self._turn_seq += 1
            turn_seq = self._turn_seq
            req_id = (preferred_request_id or "").strip() or f"req-{turn_seq}-{uuid.uuid4().hex[:6]}"
            self._active_request_id = req_id
            self._is_busy = True
            return turn_seq, req_id

    def submit_text_message(self, raw_text: str, client_request_id: str | None = None) -> dict[str, Any]:
        text = (raw_text or "").strip()
        if not text:
            return {"ok": False, "error": "Mensagem vazia."}

        allocated = self._allocate_turn(client_request_id)
        if allocated is None:
            return {"ok": False, "error": "Aguarde a ação atual terminar ou clique em Parar."}

        turn_seq, req_id = allocated
        session_id = self._record_user_message(text, _now_time(), "text")
        threading.Thread(
            target=self._execute_turn_worker,
            args=(turn_seq, req_id, text, False, session_id),
            name=f"ZeChat-{turn_seq}",
            daemon=True,
        ).start()
        return {"ok": True, "request_id": req_id}

    def _on_turn_timeout(self, turn_seq: int, req_id: str, session_id: str | None = None) -> None:
        with self._turn_lock:
            if self._is_shutting_down or self._turn_seq != turn_seq:
                return
            self._turn_seq += 1
            self._active_request_id = None
            self._is_busy = False

        log.error("Timeout de %.0fs atingido ao processar requisição %s", CHAT_WORKER_TIMEOUT_SEC, req_id)
        self._abort_pending_confirmations()
        self.voice.tts.stop()
        self.brain.abort_current_action()
        err_msg = (
            f"Tempo limite excedido ({int(CHAT_WORKER_TIMEOUT_SEC)}s) ao aguardar o modelo ou ferramenta. "
            "Tente novamente."
        )
        now_str = _now_time()
        self._record_assistant_message(session_id, req_id, err_msg, now_str, status="error")
        self._emit_event(
            "chat_error",
            {
                "request_id": req_id,
                "error": err_msg,
                "time": now_str,
            },
        )
        self._set_status(self._idle_status())

    def _emit_turn_progress(self, turn_seq: int, req_id: str, stage: str, detail: str) -> None:
        if not self._is_turn_current(turn_seq):
            return
        if stage == "tool":
            label = f"Executando ferramenta: {_format_tool_label(detail)}..."
        elif stage == "generating":
            label = "Gerando resposta..."
        else:
            label = "Pensando..."
        self._emit_event(
            "chat_progress",
            {"request_id": req_id, "stage": stage, "label": label},
        )

    def _execute_turn_worker(
        self,
        turn_seq: int,
        req_id: str,
        text: str,
        speak_reply: bool,
        session_id: str | None = None,
    ) -> None:
        watchdog = threading.Timer(
            CHAT_WORKER_TIMEOUT_SEC,
            self._on_turn_timeout,
            args=(turn_seq, req_id, session_id),
        )
        watchdog.daemon = True
        watchdog.start()

        try:
            if not self._is_turn_current(turn_seq):
                return
            self._set_status("thinking")
            self._emit_turn_progress(turn_seq, req_id, "thinking", "")

            reply = self.brain.process(
                text,
                is_voice=speak_reply,
                on_progress=lambda stage, detail: self._emit_turn_progress(turn_seq, req_id, stage, detail),
            )
            if not self._is_turn_current(turn_seq):
                return

            now_str = _now_time()
            if reply.route == "cancelled":
                self._record_assistant_message(session_id, req_id, "Ação cancelada.", now_str, status="cancelled")
                self._emit_event(
                    "chat_cancelled",
                    {"request_id": req_id, "text": "Ação cancelada.", "time": now_str},
                )
                return

            if reply.route == "error":
                err_msg = reply.text or "Falha ao obter resposta do provedor de IA."
                self._record_assistant_message(session_id, req_id, err_msg, now_str, status="error")
                self._emit_event(
                    "chat_error",
                    {"request_id": req_id, "error": err_msg, "time": now_str},
                )
                return

            answer_text = (reply.text or "").strip()
            if not answer_text:
                if not speak_reply:
                    err_msg = "O modelo não retornou conteúdo para esta mensagem."
                    self._record_assistant_message(session_id, req_id, err_msg, now_str, status="error")
                    self._emit_event(
                        "chat_error",
                        {"request_id": req_id, "error": err_msg, "time": now_str},
                    )
                return

            active_info = self.brain.get_active_model()
            model_tag = (
                "Local · 0 LLM"
                if reply.route in {"local", "cache"}
                else str(active_info.get("model") or reply.route)
            )

            self._record_assistant_message(session_id, req_id, answer_text, now_str, model=model_tag, status="ok")
            self._emit_event(
                "chat_response",
                {
                    "request_id": req_id,
                    "text": answer_text,
                    "time": now_str,
                    "model": model_tag,
                    "route": reply.route,
                },
            )

            if speak_reply and self.voice.tts.enabled and self._is_turn_current(turn_seq):
                self._set_status("speaking")
                self.voice.speak(answer_text)

            if reply.should_exit and self._window is not None and self._is_turn_current(turn_seq):
                self._window.destroy()
        except Exception as exc:
            log.exception("Exceção não tratada ao processar comando (%s)", req_id)
            if self._is_turn_current(turn_seq):
                err_msg = f"Erro interno ao processar o pedido ({type(exc).__name__}): {exc}"
                now_str = _now_time()
                self._record_assistant_message(session_id, req_id, err_msg, now_str, status="error")
                self._emit_event(
                    "chat_error",
                    {"request_id": req_id, "error": err_msg, "time": now_str},
                )
        finally:
            watchdog.cancel()
            should_reset_status = False
            with self._turn_lock:
                if self._turn_seq == turn_seq:
                    self._active_request_id = None
                    self._is_busy = False
                    should_reset_status = not self._is_shutting_down
            if should_reset_status:
                self._set_status(self._idle_status())

    # ------------------------------------------------------------------
    # Ditado Manual com RMS ao vivo (~15 FPS) + Escuta "Ei Zé"
    # ------------------------------------------------------------------
    def is_wake_active(self) -> bool:
        t = self._wake_thread
        return bool(t is not None and t.is_alive() and not self._wake_stop.is_set())

    def toggle_wake_listening(self) -> dict[str, Any]:
        if self.is_wake_active():
            self._stop_wake_loop()
            active = False
        else:
            self._start_wake_loop()
            active = True
        self._wake_desired = active
        update_settings_section("voice", {"wake_on_startup": active})
        if not self._is_busy and not self._recording_manual:
            self._set_status("listening" if active else "ready")
        return {"ok": True, "wake_active": active}

    def _start_wake_loop(self) -> None:
        with self._wake_lock:
            if self.is_wake_active() or self._is_shutting_down:
                return
            self._wake_stop.clear()
            self._wake_thread = threading.Thread(
                target=self._wake_loop_worker,
                name="ZeWakeWordLoop",
                daemon=True,
            )
            self._wake_thread.start()

    def _stop_wake_loop(self) -> None:
        with self._wake_lock:
            self._wake_stop.set()
            thread = self._wake_thread
            self._wake_thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def _wake_loop_worker(self) -> None:
        log.info("Loop de wake word em segundo plano iniciado.")
        if not self._is_busy and not self._recording_manual:
            self._set_status("listening")

        while not self._wake_stop.is_set() and not self._is_shutting_down:
            if self._is_busy or self._recording_manual:
                self._wake_stop.wait(0.2)
                continue
            try:
                cmd = self.voice.listen_for_wake_and_command(
                    stop_event=self._wake_stop,
                    on_wake=self._on_wake_detected,
                )
            except Exception as exc:
                log.exception("Erro na escuta Ei Zé")
                self._emit_event("toast", {"level": "error", "message": f"Microfone indisponível: {exc}"})
                break

            if self._wake_stop.is_set() or self._is_shutting_down or cmd is None:
                break
            clean = cmd.strip()
            if not clean:
                if not self._is_busy and not self._recording_manual:
                    self._set_status("listening")
                continue

            allocated = self._allocate_turn()
            if allocated is None:
                continue
            turn_seq, req_id = allocated
            now_str = _now_time()
            session_id = self._record_user_message(clean, now_str, "voice")
            self._emit_event(
                "chat_turn_started",
                {
                    "request_id": req_id,
                    "user_text": clean,
                    "time": now_str,
                    "source": "voice",
                },
            )
            self._execute_turn_worker(turn_seq, req_id, clean, speak_reply=True, session_id=session_id)

        log.info("Loop de wake word encerrado.")
        if not self._is_shutting_down and not self._is_busy and not self._recording_manual:
            self._set_status("ready")

    def _on_wake_detected(self) -> None:
        self.voice.tts.play_chime(780.0, 0.09)
        self._set_status("listening")

    def _on_mic_level(self, rms_level: float) -> None:
        if self._recording_manual and not self._dictation_cancel.is_set() and not self._is_shutting_down:
            self._emit_event("voice_level", {"level": rms_level})

    def start_voice_dictation(self) -> dict[str, Any]:
        with self._turn_lock:
            if self._recording_manual:
                return self.finish_voice_dictation()
            if self._is_busy:
                return {"ok": False, "error": "Zé ocupado no momento. Clique em Parar antes de ditar."}
            self._recording_manual = True
            self._dictation_stop.clear()
            self._dictation_cancel.clear()

        self._emit_event("voice_dictation", {"state": "recording"})
        threading.Thread(target=self._manual_voice_worker, name="ZeManualMic", daemon=True).start()
        return {"ok": True, "recording": True}

    def finish_voice_dictation(self) -> dict[str, Any]:
        if not self._recording_manual:
            return {"ok": False, "recording": False}
        self._dictation_stop.set()
        self._emit_event("voice_dictation", {"state": "transcribing"})
        return {"ok": True, "recording": False, "transcribing": True}

    def cancel_voice_dictation(self) -> dict[str, Any]:
        self._dictation_cancel.set()
        self._dictation_stop.set()
        with self._turn_lock:
            self._recording_manual = False
        self._emit_event("voice_dictation", {"state": "idle"})
        if not self._is_busy:
            self._set_status(self._idle_status())
        return {"ok": True, "cancelled": True}

    def _manual_voice_worker(self) -> None:
        was_wake_running = self.is_wake_active()
        if was_wake_running:
            self._stop_wake_loop()

        transcript = ""
        cancelled = False
        try:
            self._set_status("listening")
            self.voice.tts.play_chime(740.0, 0.07)
            wav = self.voice.listener.record_utterance(
                max_duration_sec=45.0,
                silence_duration_sec=4.0,
                min_speech_duration_sec=0.20,
                wait_for_speech_timeout_sec=15.0,
                stop_event=self._dictation_stop,
                cancel_event=self._dictation_cancel,
                finalize_on_stop=True,
                on_level=self._on_mic_level,
                level_fps=15.0,
                rms_threshold_override=max(0.006, self.config.vad_rms_threshold * 0.55),
            )
            cancelled = self._dictation_cancel.is_set() or self._is_shutting_down
            if wav and not cancelled:
                self._emit_event("voice_dictation", {"state": "transcribing"})
                self._set_status("thinking")
                raw_text = self.voice._transcribe_command(wav, context="ditado painel")
                cancelled = self._dictation_cancel.is_set() or self._is_shutting_down
                if not cancelled and raw_text and not is_whisper_hallucination(raw_text):
                    woke, rem = extract_wake_command(raw_text, self.config.wake_words)
                    candidate = rem if (woke and rem) else raw_text
                    if not is_meaningless_utterance(candidate):
                        transcript = candidate.strip()
        except Exception as exc:
            log.exception("Falha na captura de áudio sob demanda")
            if not self._dictation_cancel.is_set():
                self._emit_event("toast", {"level": "error", "message": f"Falha no microfone: {exc}"})
        finally:
            with self._turn_lock:
                self._recording_manual = False
            self._emit_event("voice_dictation", {"state": "idle"})

        if transcript and not cancelled and not self._is_shutting_down:
            allocated = self._allocate_turn()
            if allocated is not None:
                turn_seq, req_id = allocated
                now_str = _now_time()
                session_id = self._record_user_message(transcript, now_str, "voice")
                self._emit_event(
                    "chat_turn_started",
                    {
                        "request_id": req_id,
                        "user_text": transcript,
                        "time": now_str,
                        "source": "voice",
                    },
                )
                self._execute_turn_worker(turn_seq, req_id, transcript, speak_reply=True, session_id=session_id)
        elif not cancelled and not self._is_shutting_down:
            self._emit_event("toast", {"level": "info", "message": "Nenhuma fala clara detectada no microfone."})

        if (was_wake_running or self._wake_desired) and not self._is_shutting_down:
            self._start_wake_loop()
        if not self._is_shutting_down and not self._is_busy:
            self._set_status(self._idle_status())

    # ------------------------------------------------------------------
    # Confirmação de ações sensíveis no modal da UI
    # ------------------------------------------------------------------
    def ask_confirmation(self, action_summary: str) -> tuple[bool, str]:
        if self._window is None or self._is_shutting_down:
            return False, "janela encerrada"

        req_id = uuid.uuid4().hex[:10]
        done = threading.Event()
        holder = [False]
        with self._confirm_lock:
            self._pending_confirms[req_id] = (done, holder)

        self._emit_event("confirm_request", {"id": req_id, "summary": action_summary})
        approved = done.wait(timeout=45.0) and holder[0]
        with self._confirm_lock:
            self._pending_confirms.pop(req_id, None)
        return (True, "confirmado na UI") if approved else (False, "cancelado na UI")

    def resolve_confirmation(self, request_id: str, approved: bool) -> dict[str, Any]:
        with self._confirm_lock:
            entry = self._pending_confirms.get(request_id)
            if entry is not None:
                event, holder = entry
                holder[0] = bool(approved)
                event.set()
        return {"ok": True}

    # ------------------------------------------------------------------
    # Ciclo de vida da janela pywebview e desligamento limpo
    # ------------------------------------------------------------------
    def _on_window_loaded(self) -> None:
        self._window_ready.set()
        if self._auto_connect_mcp and not self._is_shutting_down:
            self._run_mcp_transition(True, is_startup=True)

        if self._wake_desired and not self._is_shutting_down:
            self._start_wake_loop()

    def shutdown(self) -> None:
        """Encerra threads de voz, fila de eventos, MCP e clientes HTTP de forma idempotente."""
        with self._shutdown_lock:
            if self._is_shutting_down:
                return
            self._is_shutting_down = True

        log.info("[Zé UI] Encerrando aplicativo desktop...")
        self._window_ready.set()
        self._dictation_cancel.set()
        self._dictation_stop.set()
        self._wake_stop.set()
        self._event_queue.put(None)

        with self._turn_lock:
            self._turn_seq += 1
            self._active_request_id = None
            self._is_busy = False
            self._recording_manual = False

        self._abort_pending_confirmations(emit=False)

        self.voice.tts.stop()
        self.brain.abort_current_action()
        self._stop_wake_loop()

        if hasattr(self.brain.toolkit, "mcp_bridge"):
            try:
                self.brain.toolkit.mcp_bridge.disconnect_all()
            except Exception as exc:
                log.debug("Erro em mcp_bridge.disconnect_all(): %s", exc)

        try:
            self.voice.close()
        except Exception as exc:
            log.debug("Erro ao fechar VoiceIO: %s", exc)

        try:
            self.brain.close()
        except Exception as exc:
            log.debug("Erro ao fechar ZeBrain: %s", exc)

    def run(self) -> None:
        index_file = WEB_UI_DIR / "index.html"
        self._window = webview.create_window(
            title="Zé IA",
            url=index_file.as_uri(),
            js_api=self._api,
            width=1080,
            height=720,
            min_size=(760, 540),
            resizable=True,
            on_top=self._always_on_top,
            background_color="#0A0A0C",
            text_select=True,
        )
        self._window.events.loaded += self._on_window_loaded
        self._window.events.closed += self.shutdown
        webview.start(debug=False)
        self.shutdown()


def run_ze_ui(
    config: ZeConfig,
    brain: ZeBrain,
    voice: VoiceIO,
    start_wake_listening: bool = True,
) -> ZeDesktopApp:
    """Instancia o controlador da janela nativa `Zé IA`."""
    return ZeDesktopApp(
        config=config,
        brain=brain,
        voice=voice,
        start_wake_listening=start_wake_listening,
    )
