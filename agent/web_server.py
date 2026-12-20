"""Servidor HTTP do painel de controle do Thermal AI Agent (porta padrão 8765)."""

from __future__ import annotations

import argparse
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.ai_engine import ThermalAIAgent
from agent.auth import AuthManager
from agent.config import AGENT_HOST, AGENT_PORT
from agent.http_base import SecureHTTPHandler, wrap_server_tls

UI_DIR = BASE_DIR / "agent_ui"


def make_handler(agent: ThermalAIAgent, auth: AuthManager) -> type[SecureHTTPHandler]:
    class AgentHTTPHandler(SecureHTTPHandler):
        app_title = "Thermal AI Agent"
        app_subtitle = "Controlador Térmico e de Desempenho"
        ui_dir = UI_DIR

        def handle_get(self, path: str, user: str) -> bool:
            if path == "/api/state":
                st = agent.get_full_state()
                st["auth_user"] = user
                self.send_json(st)
                return True
            if path == "/api/health":
                self.send_json({"ok": True, "auth_user": user, "health": agent.latest_health})
                return True
            if path == "/api/db/status":
                self.send_json({"ok": True, "db_security": agent.storage.get_security_status()})
                return True
            return False

        def handle_post(self, path: str, user: str, body: dict[str, Any]) -> bool:
            if path == "/api/auth/change_password":
                new_pw = str(body.get("new_password") or "")
                if len(new_pw) < 4:
                    self.send_json({"ok": False, "error": "Senha muito curta (mínimo 4 caracteres)."}, status=400)
                    return True
                auth.set_user(user, new_pw, role="admin")
                self.send_json({"ok": True, "message": "Senha atualizada com sucesso."})
                return True

            routes: dict[str, Any] = {
                "/api/profile": lambda: agent.set_profile(str(body.get("profile_id") or ""), manual=bool(body.get("manual", True))),
                "/api/auto_mode": lambda: agent.set_auto_mode(bool(body.get("enabled", True))),
                "/api/dry_run": lambda: agent.set_dry_run(bool(body.get("enabled", True))),
                "/api/approval": lambda: agent.approve_action(int(body.get("id") or 0), bool(body.get("approve", False)), str(body.get("note") or "")),
                "/api/factory_reset": lambda: agent.guardrails.restore_factory_defaults(execute=body.get("execute")),
                "/api/unlock_turbo_request": lambda: agent.cooling.request_unlock_turbo_boost_ui(),
                "/api/benchmark/start": lambda: agent.benchmarks.start_capture(str(body.get("phase") or "optimized"), agent.active_profile_id),
                "/api/benchmark/finish": lambda: agent.benchmarks.finish_capture(str(body.get("notes") or "")),
                "/api/refresh": lambda: {"ok": True, "sample": agent.step(force_deep=True, force_health=True)},
                "/api/optimize_ram": lambda: _run_ram_opt(),
                "/api/db/verify": lambda: agent.storage.verify_integrity(),
                "/api/db/backup": lambda: agent.storage.export_encrypted_backup(actor=user),
                "/api/db/rotate_key": lambda: agent.storage.rotate_dek(actor=user),
            }

            def _run_ram_opt() -> dict[str, Any]:
                res = agent.perf.optimize_ram_now(fg_pid=int(agent.latest_sample.get("fg_pid") or 0))
                agent.step(force_deep=True, force_health=True)
                return res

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
    agent = ThermalAIAgent(dry_run=dry_run, auto_mode=auto_mode)
    auth = AuthManager(storage=agent.storage)
    agent.start_background_loop()
    server = ThreadingHTTPServer((host, port), make_handler(agent, auth))
    scheme = "https" if use_https else "http"
    if use_https:
        wrap_server_tls(server)

    print(f"[ThermalAI Agent] {scheme}://{host}:{port} | Dry-Run: {dry_run} | Admin OS: {agent.latest_sample.get('is_admin')}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[ThermalAI Agent] Encerrando...")
    finally:
        agent.stop_background_loop()
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Servidor web do Thermal AI Agent")
    parser.add_argument("--host", default=AGENT_HOST)
    parser.add_argument("--port", type=int, default=AGENT_PORT)
    parser.add_argument("--live", action="store_true", help="Inicia fora do modo Dry-Run")
    parser.add_argument("--https", action="store_true", help="Ativa HTTPS local (certificado em data/tls)")
    args = parser.parse_args()
    run_server(host=args.host, port=args.port, dry_run=not args.live, use_https=args.https)
