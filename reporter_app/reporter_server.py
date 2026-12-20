"""
Servidor dedicado do Programa Separado: Painel de Relatórios Constantes de Hardware.
Roda de forma independente em http://127.0.0.1:8788 com autenticação admin (compartilhada com o Agente IA)
e agendador automático para gerar relatórios constantes em HTML, Markdown e JSON.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.auth import AuthManager, render_login_html
from agent.config import REPORTER_HOST, REPORTER_PORT, REPORTS_DIR
from reporter_app.report_generator import HardwareReportGenerator

UI_DIR = Path(__file__).resolve().parent / "ui"
UI_INDEX = UI_DIR / "index.html"
STATIC_MIME_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


class ReporterService:
    def __init__(self, interval_minutes: int = 30) -> None:
        self.generator = HardwareReportGenerator()
        self.interval_minutes = max(1, int(interval_minutes))
        self.auto_schedule_enabled = True
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        if not self.generator.list_saved_reports(limit=1):
            self.generator.generate_and_save(tag="inicial")

    def start_scheduler(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                self._stop_event.wait(self.interval_minutes * 60)
                if self._stop_event.is_set():
                    break
                if self.auto_schedule_enabled:
                    try:
                        self.generator.generate_and_save(tag="periodico")
                    except Exception:
                        pass

        self._thread = threading.Thread(target=_loop, name="HardwareReportScheduler", daemon=True)
        self._thread.start()

    def stop_scheduler(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=3.0)


def make_handler(service: ReporterService, auth: AuthManager):
    class ReporterHTTPHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, data: Any, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, content: bytes, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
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

        def _read_raw(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0") or 0)
            return self.rfile.read(length) if length > 0 else b""

        def _read_json(self) -> dict[str, Any]:
            raw = self._read_raw()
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
                self._send_html(render_login_html("Hardware Intelligence Studio", "Painel de Relatórios e Vida Útil de Peças"))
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
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/dashboard":
                payload = service.generator.build_report_payload(refresh_if_empty=True)
                payload["auth_user"] = user
                payload["saved_reports"] = service.generator.list_saved_reports(limit=25)
                payload["scheduler"] = {
                    "enabled": service.auto_schedule_enabled,
                    "interval_minutes": service.interval_minutes,
                }
                self._send_json(payload)
                return

            if path.startswith("/reports/"):
                fname = Path(path.replace("/reports/", "")).name
                fpath = REPORTS_DIR / fname
                if not fpath.exists() or not fpath.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND, "Relatorio nao encontrado")
                    return
                ctype = "text/html; charset=utf-8" if fname.endswith(".html") else (
                    "text/markdown; charset=utf-8" if fname.endswith(".md") else "application/json; charset=utf-8"
                )
                data = fpath.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Endpoint nao encontrado")

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            client_ip = self.client_address[0] if self.client_address else "127.0.0.1"

            if path == "/login":
                raw = self._read_raw().decode("utf-8", errors="replace")
                form = parse_qs(raw)
                username = (form.get("username") or [""])[0]
                password = (form.get("password") or [""])[0]
                ok, token, msg = auth.authenticate(username, password, client_ip)
                if ok and token:
                    self._redirect("/", {"Set-Cookie": auth.build_set_cookie(token)})
                else:
                    self._send_html(
                        render_login_html("Hardware Intelligence Studio", "Painel de Relatórios e Vida Útil de Peças", msg),
                        status=401,
                    )
                return

            if path == "/api/auth/login":
                body = self._read_json()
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

            body = self._read_json()

            if path == "/api/generate":
                tag = str(body.get("tag") or "manual")
                res = service.generator.generate_and_save(tag=tag)
                self._send_json(res)
                return

            if path == "/api/scheduler":
                if "enabled" in body:
                    service.auto_schedule_enabled = bool(body["enabled"])
                if "interval_minutes" in body:
                    service.interval_minutes = max(1, min(1440, int(body["interval_minutes"])))
                self._send_json(
                    {
                        "ok": True,
                        "enabled": service.auto_schedule_enabled,
                        "interval_minutes": service.interval_minutes,
                    }
                )
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Endpoint POST nao encontrado")

    return ReporterHTTPHandler


def run_reporter(host: str = REPORTER_HOST, port: int = REPORTER_PORT, interval_minutes: int = 30) -> None:
    service = ReporterService(interval_minutes=interval_minutes)
    auth = AuthManager(storage=service.generator.storage)
    service.start_scheduler()
    server = ThreadingHTTPServer((host, port), make_handler(service, auth))
    print(f"[Hardware Health Reporter] Painel Profissional em http://{host}:{port} | Cofre AES-256-GCM | Auth: {auth.is_configured()}")
    print(f"[Hardware Health Reporter] Relatórios automáticos a cada {interval_minutes} min em: {REPORTS_DIR}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[Hardware Health Reporter] Encerrando...")
    finally:
        service.stop_scheduler()
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Hardware Health & Thermal Intelligence Reporter")
    parser.add_argument("--host", default=REPORTER_HOST)
    parser.add_argument("--port", type=int, default=REPORTER_PORT)
    parser.add_argument("--interval", type=int, default=30, help="Intervalo em minutos para relatórios constantes")
    parser.add_argument("--generate-once", action="store_true", help="Gera um relatório imediatamente e encerra")
    args = parser.parse_args()
    if args.generate_once:
        gen = HardwareReportGenerator()
        print(json.dumps(gen.generate_and_save(tag="cli"), indent=2, ensure_ascii=False))
    else:
        run_reporter(host=args.host, port=args.port, interval_minutes=args.interval)
