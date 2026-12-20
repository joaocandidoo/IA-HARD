"""Servidor HTTP do Hardware Intelligence Studio (porta padrão 8788)."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
from http import HTTPStatus
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.auth import AuthManager
from agent.config import REPORTER_HOST, REPORTER_PORT, REPORTS_DIR
from agent.http_base import SecureHTTPHandler, wrap_server_tls
from reporter_app.report_generator import HardwareReportGenerator

log = logging.getLogger(__name__)
UI_DIR = Path(__file__).resolve().parent / "ui"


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
                if self._stop_event.is_set() or not self.auto_schedule_enabled:
                    continue
                try:
                    self.generator.generate_and_save(tag="periodico")
                except OSError as exc:
                    log.warning("Falha ao gravar relatório periódico: %s", exc)

        self._thread = threading.Thread(target=_loop, name="HardwareReportScheduler", daemon=True)
        self._thread.start()

    def stop_scheduler(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=3.0)


def make_handler(service: ReporterService, auth: AuthManager) -> type[SecureHTTPHandler]:
    class ReporterHTTPHandler(SecureHTTPHandler):
        app_title = "Hardware Intelligence Studio"
        app_subtitle = "Painel de Relatórios e Vida Útil de Peças"
        ui_dir = UI_DIR

        def handle_get(self, path: str, user: str) -> bool:
            if path == "/api/dashboard":
                # GET não grava snapshot no banco a cada polling de 6s
                payload = service.generator.build_report_payload(refresh_if_empty=True, persist_health=False)
                payload["auth_user"] = user
                payload["saved_reports"] = service.generator.list_saved_reports(limit=25)
                payload["scheduler"] = {
                    "enabled": service.auto_schedule_enabled,
                    "interval_minutes": service.interval_minutes,
                }
                self.send_json(payload)
                return True

            if path.startswith("/reports/"):
                fname = Path(path.removeprefix("/reports/")).name
                fpath = REPORTS_DIR / fname
                if not fpath.exists() or not fpath.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND, "Relatorio nao encontrado")
                    return True
                ctype = (
                    "text/html; charset=utf-8" if fname.endswith(".html")
                    else "text/markdown; charset=utf-8" if fname.endswith(".md")
                    else "application/json; charset=utf-8"
                )
                self._send_bytes(fpath.read_bytes(), ctype)
                return True

            return False

        def handle_post(self, path: str, user: str, body: dict[str, Any]) -> bool:
            if path == "/api/generate":
                self.send_json(service.generator.generate_and_save(tag=str(body.get("tag") or "manual")))
                return True

            if path == "/api/scheduler":
                if "enabled" in body:
                    service.auto_schedule_enabled = bool(body["enabled"])
                if "interval_minutes" in body:
                    service.interval_minutes = max(1, min(1440, int(body["interval_minutes"])))
                self.send_json(
                    {"ok": True, "enabled": service.auto_schedule_enabled, "interval_minutes": service.interval_minutes}
                )
                return True

            return False

    ReporterHTTPHandler.auth = auth
    return ReporterHTTPHandler


def run_reporter(
    host: str = REPORTER_HOST,
    port: int = REPORTER_PORT,
    interval_minutes: int = 30,
    use_https: bool = False,
) -> None:
    service = ReporterService(interval_minutes=interval_minutes)
    auth = AuthManager(storage=service.generator.storage)
    service.start_scheduler()
    server = ThreadingHTTPServer((host, port), make_handler(service, auth))
    scheme = "https" if use_https else "http"
    if use_https:
        wrap_server_tls(server)

    print(f"[Hardware Reporter] {scheme}://{host}:{port} | Intervalo: {interval_minutes} min | Pasta: {REPORTS_DIR}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[Hardware Reporter] Encerrando...")
    finally:
        service.stop_scheduler()
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Servidor do Hardware Intelligence Studio")
    parser.add_argument("--host", default=REPORTER_HOST)
    parser.add_argument("--port", type=int, default=REPORTER_PORT)
    parser.add_argument("--interval", type=int, default=30, help="Intervalo em minutos para relatórios periódicos")
    parser.add_argument("--https", action="store_true", help="Ativa HTTPS local (certificado em data/tls)")
    parser.add_argument("--generate-once", action="store_true", help="Gera um relatório e encerra")
    args = parser.parse_args()
    if args.generate_once:
        print(json.dumps(HardwareReportGenerator().generate_and_save(tag="cli"), indent=2, ensure_ascii=False))
    else:
        run_reporter(host=args.host, port=args.port, interval_minutes=args.interval, use_https=args.https)
