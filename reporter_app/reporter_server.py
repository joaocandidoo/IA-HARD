"""
Servidor dedicado do Programa Separado: Painel de Relatórios Constantes de Hardware.
Roda de forma independente em http://127.0.0.1:8788 com agendador automático
para gerar relatórios constantes em HTML, Markdown e JSON.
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
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.config import REPORTER_HOST, REPORTER_PORT, REPORTS_DIR
from reporter_app.report_generator import HardwareReportGenerator

UI_INDEX = Path(__file__).resolve().parent / "ui" / "index.html"


class ReporterService:
    def __init__(self, interval_minutes: int = 30) -> None:
        self.generator = HardwareReportGenerator()
        self.interval_minutes = max(1, int(interval_minutes))
        self.auto_schedule_enabled = True
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        # Gera relatório inicial imediato se ainda não houver nenhum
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


def make_handler(service: ReporterService):
    class ReporterHTTPHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, data: Any, status: int = 200) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            try:
                return json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception:
                return {}

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path

            if path in {"/", "/index.html"}:
                content = UI_INDEX.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return

            if path == "/api/dashboard":
                payload = service.generator.build_report_payload(refresh_if_empty=True)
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
    service.start_scheduler()
    server = ThreadingHTTPServer((host, port), make_handler(service))
    print(f"[Hardware Health Reporter] Painel Profissional em http://{host}:{port}")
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
