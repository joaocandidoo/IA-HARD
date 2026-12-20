"""
Servidor Web Leve do Agente de IA (Python stdlib http.server, sem dependências externas).
Roda em http://127.0.0.1:8765 com autenticação admin (PBKDF2 + cookie HttpOnly) e API JSON REST.
"""

from __future__ import annotations

import argparse
import json
import ssl
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.ai_engine import ThermalAIAgent
from agent.auth import AuthManager, render_login_html
from agent.config import AGENT_HOST, AGENT_PORT, TLS_DIR
from agent.crypto_vault import ensure_local_tls_certificate

UI_DIR = BASE_DIR / "agent_ui"
UI_INDEX = UI_DIR / "index.html"
STATIC_MIME_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


def make_handler(agent: ThermalAIAgent, auth: AuthManager):
    class AgentHTTPHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_security_headers(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")

        def _send_json(self, data: Any, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers()
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, content: bytes, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers()
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(content)

        def _redirect(self, location: str, extra_headers: dict[str, str] | None = None) -> None:
            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", location)
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def _read_raw_body(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0") or 0)
            return self.rfile.read(length) if length > 0 else b""

        def _read_json_body(self) -> dict[str, Any]:
            raw = self._read_raw_body()
            if not raw:
                return {}
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                return {}

        def _current_user(self) -> str | None:
            return auth.validate_cookie_header(self.headers.get("Cookie"))

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path

            if path == "/login":
                if self._current_user():
                    self._redirect("/")
                    return
                self._send_html(render_login_html("Thermal AI Agent", "Controlador Térmico e de Desempenho"))
                return

            if path == "/logout":
                auth.revoke_cookie_header(self.headers.get("Cookie"))
                self._redirect("/login", {"Set-Cookie": auth.build_clear_cookie()})
                return

            user = self._current_user()
            if not user:
                if path.startswith("/api/"):
                    self._send_json({"ok": False, "error": "Autenticação necessária."}, status=401)
                else:
                    self._redirect("/login")
                return

            if path in {"/", "/index.html"}:
                if not UI_INDEX.exists():
                    self.send_error(HTTPStatus.NOT_FOUND, "UI nao encontrada")
                    return
                self._send_html(UI_INDEX.read_bytes())
                return

            if path.startswith("/static/"):
                fname = Path(path.replace("/static/", "")).name
                fpath = UI_DIR / fname
                ctype = STATIC_MIME_TYPES.get(fpath.suffix.lower())
                if not ctype or not fpath.exists() or not fpath.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND, "Arquivo estatico nao encontrado")
                    return
                data = fpath.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-cache")
                self._send_security_headers()
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/state":
                st = agent.get_full_state()
                st["auth_user"] = user
                self._send_json(st)
                return

            if path == "/api/health":
                self._send_json({"ok": True, "auth_user": user, "health": agent.latest_health})
                return

            if path == "/api/db/status":
                self._send_json({"ok": True, "db_security": agent.storage.get_security_status()})
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Endpoint nao encontrado")

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            client_ip = self.client_address[0] if self.client_address else "127.0.0.1"

            if path == "/login":
                raw = self._read_raw_body().decode("utf-8", errors="replace")
                form = parse_qs(raw)
                username = (form.get("username") or [""])[0]
                password = (form.get("password") or [""])[0]
                ok, token, msg = auth.authenticate(username, password, client_ip)
                if ok and token:
                    self._redirect("/", {"Set-Cookie": auth.build_set_cookie(token)})
                else:
                    self._send_html(
                        render_login_html("Thermal AI Agent", "Controlador Térmico e de Desempenho", msg),
                        status=401,
                    )
                return

            if path == "/api/auth/login":
                body = self._read_json_body()
                ok, token, msg = auth.authenticate(
                    str(body.get("username") or ""),
                    str(body.get("password") or ""),
                    client_ip,
                )
                if ok and token:
                    self._send_json({"ok": True, "message": msg}, extra_headers={"Set-Cookie": auth.build_set_cookie(token)})
                else:
                    self._send_json({"ok": False, "error": msg}, status=401)
                return

            if path == "/api/auth/logout":
                auth.revoke_cookie_header(self.headers.get("Cookie"))
                self._send_json({"ok": True}, extra_headers={"Set-Cookie": auth.build_clear_cookie()})
                return

            user = self._current_user()
            if not user:
                self._send_json({"ok": False, "error": "Autenticação necessária."}, status=401)
                return

            body = self._read_json_body()

            if path == "/api/auth/change_password":
                new_pw = str(body.get("new_password") or "")
                if len(new_pw) < 4:
                    self._send_json({"ok": False, "error": "Senha muito curta (mínimo 4 caracteres)."}, status=400)
                    return
                auth.set_user(user, new_pw, role="admin")
                self._send_json({"ok": True, "message": "Senha atualizada com sucesso."})
                return

            if path == "/api/profile":
                profile_id = str(body.get("profile_id") or "")
                manual = bool(body.get("manual", True))
                self._send_json(agent.set_profile(profile_id, manual=manual))
                return

            if path == "/api/auto_mode":
                enabled = bool(body.get("enabled", True))
                self._send_json(agent.set_auto_mode(enabled))
                return

            if path == "/api/dry_run":
                enabled = bool(body.get("enabled", True))
                self._send_json(agent.set_dry_run(enabled))
                return

            if path == "/api/approval":
                aid = int(body.get("id") or 0)
                approve = bool(body.get("approve", False))
                note = str(body.get("note") or "")
                self._send_json(agent.approve_action(aid, approve, note))
                return

            if path == "/api/factory_reset":
                execute = body.get("execute")
                self._send_json(agent.guardrails.restore_factory_defaults(execute=execute))
                return

            if path == "/api/unlock_turbo_request":
                self._send_json(agent.cooling.request_unlock_turbo_boost_ui())
                return

            if path == "/api/benchmark/start":
                phase = str(body.get("phase") or "optimized")
                self._send_json(agent.benchmarks.start_capture(phase, agent.active_profile_id))
                return

            if path == "/api/benchmark/finish":
                notes = str(body.get("notes") or "")
                self._send_json(agent.benchmarks.finish_capture(notes))
                return

            if path == "/api/refresh":
                sample = agent.step(force_deep=True, force_health=True)
                self._send_json({"ok": True, "sample": sample})
                return

            if path == "/api/optimize_ram":
                res = agent.perf.optimize_ram_now(fg_pid=int(agent.latest_sample.get("fg_pid") or 0))
                agent.step(force_deep=True, force_health=True)
                self._send_json(res)
                return

            if path == "/api/db/verify":
                self._send_json(agent.storage.verify_integrity())
                return

            if path == "/api/db/backup":
                self._send_json(agent.storage.export_encrypted_backup(actor=user))
                return

            if path == "/api/db/rotate_key":
                self._send_json(agent.storage.rotate_dek(actor=user))
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Endpoint POST nao encontrado")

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
    scheme = "http"
    if use_https:
        cert_path, key_path = ensure_local_tls_certificate(TLS_DIR)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        scheme = "https"
    print(f"[ThermalAI Agent] Rodando em {scheme}://{host}:{port} | Cofre AES-256-GCM ativo | Auth: {auth.is_configured()}")
    print(f"[ThermalAI Agent] Modo Simulação (Dry-Run): {'ATIVADO' if dry_run else 'DESATIVADO (Ativo)'} | Admin OS: {agent.latest_sample.get('is_admin')}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[ThermalAI Agent] Encerrando com segurança...")
    finally:
        agent.stop_background_loop()
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Thermal & Performance AI Agent Web Server")
    parser.add_argument("--host", default=AGENT_HOST)
    parser.add_argument("--port", type=int, default=AGENT_PORT)
    parser.add_argument("--live", action="store_true", help="Inicia fora do modo Dry-Run (padrão seguro é Dry-Run)")
    parser.add_argument("--https", action="store_true", help="Ativa TLS/HTTPS local com certificado X.509")
    args = parser.parse_args()
    run_server(host=args.host, port=args.port, dry_run=not args.live, use_https=args.https)
