"""Servidor HTTP do painel de controle do IA-HARD (porta padrão 8765) com chat acoplado do Zé."""

from __future__ import annotations

import argparse
import ctypes
import logging
import os
import socket
import threading
import time
from collections import deque
from http.server import ThreadingHTTPServer
from typing import Any

from agent.ai_engine import IAHardAgent
from agent.auth import AuthManager
from agent.config import AGENT_HOST, AGENT_PORT, BASE_DIR
from agent.http_base import SecureHTTPHandler, wrap_server_tls
from agent.storage import utc_now_iso
from ze_assistant.brain import ZeBrain
from ze_assistant.config import load_ze_config
from ze_assistant.tools import ZeToolkit

log = logging.getLogger(__name__)

UI_DIR = BASE_DIR / "agent_ui"
_ERROR_ALREADY_EXISTS = 183
_CONFIRM_WORDS = frozenset({"sim", "confirmo", "confirmar", "pode", "pode fazer", "autorizo", "ok confirmar"})
_CANCEL_WORDS = frozenset({"nao", "não", "cancelar", "cancela", "abortar"})


def is_port_in_use(host: str, port: int) -> bool:
    """Verifica se já existe um servidor escutando na porta alvo."""
    probe_host = "127.0.0.1" if host in {"0.0.0.0", "::", ""} else host
    try:
        with socket.create_connection((probe_host, port), timeout=0.7):
            return True
    except OSError:
        return False


def acquire_single_instance_mutex(port: int) -> tuple[bool, Any]:
    """Cria um Mutex nomeado no Windows para impedir duas instâncias simultâneas na mesma porta."""
    if os.name != "nt":
        return True, None
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, f"Local\\IAHardWebServer_{port}")
        if not handle:
            return True, None
        already_exists = kernel32.GetLastError() == _ERROR_ALREADY_EXISTS
        return (not already_exists), handle
    except Exception:
        return True, None


class ZeWebChatBridge:
    """Ponte thread-safe entre o painel web do IA-HARD e o cérebro de 2 níveis do Zé."""

    def __init__(self, agent: IAHardAgent) -> None:
        self.agent = agent
        self.config = load_ze_config()
        self._lock = threading.Lock()
        self._pending_confirm: dict[str, Any] | None = None
        self._one_shot_approved = False
        self._captured_confirm_summary = ""
        self.toolkit = ZeToolkit(
            agent=agent,
            config=self.config,
            confirm_fn=self._web_confirm_callback,
            auto_confirm_panel_actions=True,
        )
        self.brain = ZeBrain(config=self.config, toolkit=self.toolkit)
        self._messages: deque[dict[str, Any]] = deque(maxlen=50)
        self._msg_seq = 0
        self._seed_welcome()

    def _seed_welcome(self) -> None:
        self._push_message(
            role="assistant",
            text=(
                "Fala! Sou o Zé, acoplado direto ao núcleo do IA-HARD. "
                "Pode pedir para destravar o PC, otimizar RAM, limpar temporários, "
                "ver qual processo puxa mais CPU ou trocar de perfil."
            ),
            route="local",
        )

    def _push_message(self, role: str, text: str, route: str = "local") -> dict[str, Any]:
        self._msg_seq += 1
        entry = {
            "id": self._msg_seq,
            "role": role,
            "text": text,
            "route": route,
            "ts": utc_now_iso(),
        }
        self._messages.append(entry)
        return entry

    def _web_confirm_callback(self, summary: str) -> tuple[bool, str]:
        if self._one_shot_approved:
            return True, "confirmado_por_texto_no_painel"
        self._captured_confirm_summary = summary
        return False, "aguardando confirmação por texto"

    def get_history_payload(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "messages": list(self._messages),
                "quota": self.brain.quota.get_summary(),
                "has_pending_confirm": self._pending_confirm is not None,
            }

    def clear_history(self) -> dict[str, Any]:
        with self._lock:
            self._messages.clear()
            self._pending_confirm = None
            self.brain._history.clear()
            self.brain._clear_cache()
            self._seed_welcome()
            return {
                "ok": True,
                "messages": list(self._messages),
                "quota": self.brain.quota.get_summary(),
            }

    def send_message(self, raw_message: str) -> dict[str, Any]:
        text = (raw_message or "").strip()
        if not text:
            return {"ok": False, "error": "Digite uma mensagem para o Zé."}
        if len(text) > 2000:
            return {"ok": False, "error": "Mensagem muito longa (máximo 2000 caracteres)."}

        with self._lock:
            self._push_message(role="user", text=text, route="user")
            norm_low = text.lower().strip(" .!?")

            # Trata resposta a confirmação pendente (para comandos shell ou exclusão de arquivos)
            if self._pending_confirm is not None:
                pending = self._pending_confirm
                self._pending_confirm = None
                if (time.monotonic() - float(pending["ts"])) <= 90.0 and norm_low in _CONFIRM_WORDS:
                    self._one_shot_approved = True
                    try:
                        reply = self.brain.process(str(pending["original_text"]), is_voice=False)
                    finally:
                        self._one_shot_approved = False
                    ans = reply.text or "Ação confirmada e executada."
                    self._push_message(role="assistant", text=ans, route=reply.route)
                    return {
                        "ok": True,
                        "reply": ans,
                        "route": reply.route,
                        "messages": list(self._messages),
                        "quota": self.brain.quota.get_summary(),
                    }
                if norm_low in _CANCEL_WORDS:
                    ans = "Combinado, cancelei a ação pendente."
                    self._push_message(role="assistant", text=ans, route="local")
                    return {
                        "ok": True,
                        "reply": ans,
                        "route": "local",
                        "messages": list(self._messages),
                        "quota": self.brain.quota.get_summary(),
                    }

            self._captured_confirm_summary = ""
            reply = self.brain.process(text, is_voice=False)

            if self._captured_confirm_summary:
                summary = self._captured_confirm_summary
                self._captured_confirm_summary = ""
                self._pending_confirm = {
                    "original_text": text,
                    "summary": summary,
                    "ts": time.monotonic(),
                }
                ans = f"Por segurança, confirme digitando 'sim' para {summary} (ou 'cancelar')."
                self._push_message(role="assistant", text=ans, route="local")
                return {
                    "ok": True,
                    "reply": ans,
                    "route": "local",
                    "requires_confirm": True,
                    "messages": list(self._messages),
                    "quota": self.brain.quota.get_summary(),
                }

            ans = reply.text or "Não entendi bem — pode reformular o comando?"
            self._push_message(role="assistant", text=ans, route=reply.route)
            return {
                "ok": True,
                "reply": ans,
                "route": reply.route,
                "messages": list(self._messages),
                "quota": self.brain.quota.get_summary(),
            }

    def close(self) -> None:
        self.brain.close()


def make_handler(
    agent: IAHardAgent,
    auth: AuthManager,
    ze_bridge: ZeWebChatBridge | None = None,
) -> type[SecureHTTPHandler]:
    bridge = ze_bridge if ze_bridge is not None else ZeWebChatBridge(agent)

    class AgentHTTPHandler(SecureHTTPHandler):
        app_title = "IA-HARD"
        app_subtitle = "Controlador Térmico e de Desempenho"
        ui_dir = UI_DIR

        def handle_get(self, path: str, user: str) -> bool:
            if path == "/api/state":
                st = agent.get_full_state()
                st["auth_user"] = user
                st["ze_quota"] = bridge.brain.quota.get_summary()
                self.send_json(st)
                return True
            if path == "/api/health":
                self.send_json({"ok": True, "auth_user": user, "health": agent.latest_health})
                return True
            if path == "/api/db/status":
                self.send_json({"ok": True, "db_security": agent.storage.get_security_status()})
                return True
            if path == "/api/ze/history":
                self.send_json(bridge.get_history_payload())
                return True
            return False

        def handle_post(self, path: str, user: str, body: dict[str, Any]) -> bool:
            def _run_ram_opt() -> dict[str, Any]:
                res = agent.perf.optimize_ram_now(fg_pid=int(agent.latest_sample.get("fg_pid") or 0))
                agent.step(force_deep=False, force_health=False)
                return res

            def _run_clean_temp() -> dict[str, Any]:
                res = agent.perf.clean_temp_files()
                agent.step(force_deep=False, force_health=False)
                return res

            def _run_terminate_process() -> dict[str, Any]:
                res = agent.perf.terminate_process_safe(
                    pid=int(body.get("pid") or 0),
                    name=str(body.get("name") or ""),
                    force=bool(body.get("force", True)),
                )
                if res.get("ok"):
                    agent.step(force_deep=True, force_health=False)
                return res

            def _run_ze_chat() -> dict[str, Any]:
                res = bridge.send_message(str(body.get("message") or ""))
                if res.get("ok"):
                    st = agent.get_full_state()
                    st["auth_user"] = user
                    st["ze_quota"] = res.get("quota")
                    res["state"] = st
                return res

            routes: dict[str, Any] = {
                "/api/profile": lambda: agent.set_profile(
                    str(body.get("profile_id") or ""), manual=bool(body.get("manual", True))
                ),
                "/api/auto_mode": lambda: agent.set_auto_mode(bool(body.get("enabled", True))),
                "/api/dry_run": lambda: agent.set_dry_run(bool(body.get("enabled", True))),
                "/api/approval": lambda: agent.approve_action(
                    int(body.get("id") or 0), bool(body.get("approve", False)), str(body.get("note") or "")
                ),
                "/api/factory_reset": lambda: agent.guardrails.restore_factory_defaults(execute=body.get("execute")),
                "/api/unlock_turbo_request": lambda: agent.cooling.request_unlock_turbo_boost_ui(),
                "/api/benchmark/start": lambda: agent.benchmarks.start_capture(
                    str(body.get("phase") or "optimized"), agent.active_profile_id
                ),
                "/api/benchmark/finish": lambda: agent.benchmarks.finish_capture(str(body.get("notes") or "")),
                "/api/refresh": lambda: {"ok": True, "sample": agent.step(force_deep=True, force_health=True)},
                "/api/optimize_ram": _run_ram_opt,
                "/api/maintenance/clean_temp": _run_clean_temp,
                "/api/maintenance/restart_explorer": lambda: agent.perf.restart_explorer(),
                "/api/maintenance/flush_dns": lambda: agent.perf.flush_dns(),
                "/api/process/terminate": _run_terminate_process,
                "/api/ze/chat": _run_ze_chat,
                "/api/ze/clear": lambda: bridge.clear_history(),
                "/api/db/verify": lambda: agent.storage.verify_integrity(),
                "/api/db/backup": lambda: agent.storage.export_encrypted_backup(actor=user),
                "/api/db/rotate_key": lambda: agent.storage.rotate_dek(actor=user),
            }

            handler_fn = routes.get(path)
            if handler_fn is None:
                return False
            self.send_json(handler_fn())
            return True

    AgentHTTPHandler.auth = auth
    return AgentHTTPHandler


def run_server(
    host: str = AGENT_HOST,
    port: int = AGENT_PORT,
    dry_run: bool = True,
    auto_mode: bool = True,
    use_https: bool = False,
) -> None:
    is_unique, mutex_handle = acquire_single_instance_mutex(port)
    if not is_unique or is_port_in_use(host, port):
        scheme = "https" if use_https else "http"
        print(f"[IA-HARD] Painel já está em execução em {scheme}://{host}:{port} — evitando instância duplicada.")
        return

    agent = IAHardAgent(dry_run=dry_run, auto_mode=auto_mode)
    auth = AuthManager(storage=agent.storage)
    ze_bridge = ZeWebChatBridge(agent=agent)
    agent.start_background_loop()
    server = ThreadingHTTPServer((host, port), make_handler(agent, auth, ze_bridge))
    scheme = "https" if use_https else "http"
    if use_https:
        wrap_server_tls(server)

    print(f"[IA-HARD] {scheme}://{host}:{port} | Dry-Run: {dry_run} | Admin OS: {agent.latest_sample.get('is_admin')}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[IA-HARD] Encerrando...")
    finally:
        ze_bridge.close()
        agent.stop_background_loop()
        server.server_close()
        if mutex_handle and os.name == "nt":
            ctypes.windll.kernel32.CloseHandle(mutex_handle)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Servidor web do IA-HARD")
    parser.add_argument("--host", default=AGENT_HOST)
    parser.add_argument("--port", type=int, default=AGENT_PORT)
    parser.add_argument("--live", action="store_true", help="Inicia fora do modo Dry-Run")
    parser.add_argument("--https", action="store_true", help="Ativa HTTPS local (certificado em data/tls)")
    args = parser.parse_args()
    run_server(host=args.host, port=args.port, dry_run=not args.live, use_https=args.https)
