"""Base HTTP compartilhada pelos painéis locais (auth, headers de segurança, CSRF e estáticos)."""

from __future__ import annotations

import json
import ssl
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .auth import AuthManager, render_login_html
from .config import TLS_DIR
from .crypto_vault import ensure_local_tls_certificate

MAX_BODY_BYTES = 1_048_576  # 1 MB: evita abuso de memória em POSTs locais
STATIC_MIME_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}
_LOCAL_ORIGINS = {"127.0.0.1", "localhost", "::1"}


class SecureHTTPHandler(BaseHTTPRequestHandler):
    """Subclasses definem auth, ui_dir, app_title, app_subtitle, handle_get e handle_post."""

    auth: AuthManager
    ui_dir: Path
    app_title: str = "Thermal AI"
    app_subtitle: str = ""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")

    def _send_bytes(
        self,
        data: bytes,
        content_type: str,
        status: int = 200,
        cache_control: str = "no-store",
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache_control)
        self._send_security_headers()
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, data: Any, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status=status, extra_headers=extra_headers)

    def send_html(self, content: bytes, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
        self._send_bytes(content, "text/html; charset=utf-8", status=status, extra_headers=extra_headers)

    def redirect(self, location: str, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(HTTPStatus.FOUND)
        self.send_header("Location", location)
        self._send_security_headers()
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def read_raw_body(self) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            return b""
        if length < 0 or length > MAX_BODY_BYTES:
            return None
        return self.rfile.read(length) if length > 0 else b""

    def read_json_body(self) -> dict[str, Any] | None:
        raw = self.read_raw_body()
        if raw is None:
            return None
        if not raw:
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}

    def _is_same_local_origin(self) -> bool:
        """Bloqueia POST vindo de sites externos (proteção contra CSRF)."""
        fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if fetch_site == "cross-site":
            return False

        origin = (self.headers.get("Origin") or "").strip()
        if not origin or origin.lower() == "null":
            return True

        host = (urlparse(origin).hostname or "").lower()
        return host in _LOCAL_ORIGINS

    def _current_user(self) -> str | None:
        return self.auth.validate_cookie_header(self.headers.get("Cookie"))

    def _serve_static(self, path: str) -> None:
        fname = Path(path.removeprefix("/static/")).name
        fpath = self.ui_dir / fname
        ctype = STATIC_MIME_TYPES.get(fpath.suffix.lower())
        if not ctype or not fpath.exists() or not fpath.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Arquivo estatico nao encontrado")
            return
        self._send_bytes(fpath.read_bytes(), ctype, cache_control="no-cache")

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path

        if path == "/login":
            if self._current_user():
                self.redirect("/")
                return
            self.send_html(render_login_html(self.app_title, self.app_subtitle))
            return

        if path == "/logout":
            self.auth.revoke_cookie_header(self.headers.get("Cookie"))
            self.redirect("/login", {"Set-Cookie": self.auth.build_clear_cookie()})
            return

        user = self._current_user()
        if not user:
            if path.startswith("/api/"):
                self.send_json({"ok": False, "error": "Autenticação necessária."}, status=401)
            else:
                self.redirect("/login")
            return

        if path in {"/", "/index.html"}:
            index_file = self.ui_dir / "index.html"
            if not index_file.exists():
                self.send_error(HTTPStatus.NOT_FOUND, "UI nao encontrada")
                return
            self.send_html(index_file.read_bytes())
            return

        if path.startswith("/static/"):
            self._serve_static(path)
            return

        if not self.handle_get(path, user):
            self.send_error(HTTPStatus.NOT_FOUND, "Endpoint nao encontrado")

    def do_POST(self) -> None:  # noqa: N802
        if not self._is_same_local_origin():
            self.send_json({"ok": False, "error": "Origem não permitida."}, status=403)
            return

        path = urlparse(self.path).path
        client_ip = self.client_address[0] if self.client_address else "127.0.0.1"

        if path == "/login":
            raw = self.read_raw_body()
            if raw is None:
                self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Corpo muito grande")
                return
            form = parse_qs(raw.decode("utf-8", errors="replace"))
            ok, token, msg = self.auth.authenticate(
                (form.get("username") or [""])[0],
                (form.get("password") or [""])[0],
                client_ip,
            )
            if ok and token:
                self.redirect("/", {"Set-Cookie": self.auth.build_set_cookie(token)})
            else:
                self.send_html(render_login_html(self.app_title, self.app_subtitle, msg), status=401)
            return

        if path == "/api/auth/login":
            body = self.read_json_body()
            if body is None:
                self.send_json({"ok": False, "error": "Payload excedeu o limite."}, status=413)
                return
            ok, token, msg = self.auth.authenticate(
                str(body.get("username") or ""), str(body.get("password") or ""), client_ip
            )
            if ok and token:
                self.send_json({"ok": True, "message": msg}, extra_headers={"Set-Cookie": self.auth.build_set_cookie(token)})
            else:
                self.send_json({"ok": False, "error": msg}, status=401)
            return

        if path == "/api/auth/logout":
            self.auth.revoke_cookie_header(self.headers.get("Cookie"))
            self.send_json({"ok": True}, extra_headers={"Set-Cookie": self.auth.build_clear_cookie()})
            return

        user = self._current_user()
        if not user:
            self.send_json({"ok": False, "error": "Autenticação necessária."}, status=401)
            return

        body = self.read_json_body()
        if body is None:
            self.send_json({"ok": False, "error": "Payload excedeu o limite."}, status=413)
            return

        if not self.handle_post(path, user, body):
            self.send_error(HTTPStatus.NOT_FOUND, "Endpoint POST nao encontrado")

    def handle_get(self, path: str, user: str) -> bool:
        return False

    def handle_post(self, path: str, user: str, body: dict[str, Any]) -> bool:
        return False


def wrap_server_tls(server: ThreadingHTTPServer) -> None:
    """Envolve o socket do servidor HTTP com TLS local (certificado X.509 em data/tls)."""
    cert_path, key_path = ensure_local_tls_certificate(TLS_DIR)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
