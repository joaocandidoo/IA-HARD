"""Autenticação de sessão local integrada às tabelas db_users e auth_sessions."""

from __future__ import annotations

import html
import logging
import secrets
import threading
import time
from http.cookies import CookieError, SimpleCookie

from .crypto_vault import hash_session_token
from .storage import AgentStorage

log = logging.getLogger(__name__)

COOKIE_NAME = "thermal_ai_session"
SESSION_TTL_SECONDS = 12 * 3600


class AuthManager:
    def __init__(self, storage: AgentStorage | None = None) -> None:
        self.storage = storage if storage is not None else AgentStorage()
        self._lock = threading.RLock()
        self._failed_attempts: dict[str, list[float]] = {}

    def is_configured(self) -> bool:
        return self.storage.has_any_user()

    def set_user(self, username: str, password: str, role: str = "admin") -> None:
        self.storage.update_admin_password(username, password)

    def _is_rate_limited(self, client_ip: str) -> bool:
        now = time.time()
        recent = [t for t in self._failed_attempts.get(client_ip, []) if (now - t) < 120]
        self._failed_attempts[client_ip] = recent
        return len(recent) >= 8

    def authenticate(self, username: str, password: str, client_ip: str = "127.0.0.1") -> tuple[bool, str | None, str]:
        uname = username.strip()
        with self._lock:
            if self._is_rate_limited(client_ip):
                self.storage.record_audit(uname or "unknown", "login_rate_limited", {"ip": client_ip})
                return False, None, "Muitas tentativas inválidas. Aguarde 2 minutos."

            if not self.storage.verify_user_credentials(uname, password):
                self._failed_attempts.setdefault(client_ip, []).append(time.time())
                self.storage.record_audit(uname or "unknown", "login_failed", {"ip": client_ip})
                return False, None, "Usuário ou senha incorretos."

            self._failed_attempts.pop(client_ip, None)
            token = secrets.token_urlsafe(32)
            self.storage.create_session(hash_session_token(token), uname, time.time() + SESSION_TTL_SECONDS)
            self.storage.record_audit(uname, "login_success", {"ip": client_ip})
            return True, token, "Autenticado com sucesso."

    def _extract_session_token(self, cookie_header: str | None) -> str | None:
        if not cookie_header:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
        except CookieError as exc:
            log.debug("Cookie malformado ignorado: %s", exc)
            return None
        morsel = cookie.get(COOKIE_NAME)
        return morsel.value.strip() if (morsel and morsel.value) else None

    def validate_cookie_header(self, cookie_header: str | None) -> str | None:
        if not self.is_configured():
            return "anonymous"
        token = self._extract_session_token(cookie_header)
        if not token:
            return None
        return self.storage.get_session_user(hash_session_token(token))

    def revoke_cookie_header(self, cookie_header: str | None) -> None:
        token = self._extract_session_token(cookie_header)
        if not token:
            return
        token_hash = hash_session_token(token)
        user = self.storage.get_session_user(token_hash) or "admin"
        self.storage.revoke_session(token_hash)
        self.storage.record_audit(user, "logout", {})

    @staticmethod
    def build_set_cookie(token: str) -> str:
        return f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL_SECONDS}"

    @staticmethod
    def build_clear_cookie() -> str:
        return f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"


def render_login_html(app_title: str, subtitle: str, error_msg: str = "") -> bytes:
    err_block = f'<div class="err">{html.escape(error_msg)}</div>' if error_msg else ""
    page = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Login — {html.escape(app_title)}</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: 'Segoe UI Variable', 'Segoe UI', system-ui, sans-serif;
    min-height: 100vh; display: grid; place-items: center; padding: 24px;
    background:
      radial-gradient(800px 400px at 15% 10%, rgba(56,189,248,0.14), transparent 60%),
      radial-gradient(700px 400px at 85% 90%, rgba(99,102,241,0.14), transparent 60%),
      #060a14;
    color: #f8fafc;
  }}
  .card {{
    width: 100%; max-width: 420px; padding: 32px 30px; border-radius: 20px;
    background: #0d1424; border: 1px solid rgba(148,163,184,0.18);
    box-shadow: 0 25px 60px rgba(0,0,0,0.5);
  }}
  .eyebrow {{ font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.14em; color: #38bdf8; font-weight: 700; }}
  h1 {{ font-size: 1.45rem; letter-spacing: -0.02em; margin: 6px 0 4px; }}
  .sub {{ font-size: 0.84rem; color: #94a3b8; margin-bottom: 22px; }}
  label {{ display: block; font-size: 0.8rem; font-weight: 600; color: #cbd5e1; margin-bottom: 6px; }}
  input {{
    width: 100%; padding: 11px 13px; border-radius: 10px; border: 1px solid rgba(148,163,184,0.22);
    background: #070c17; color: #fff; font-size: 0.92rem; margin-bottom: 15px; outline: none;
  }}
  input:focus {{ border-color: #38bdf8; box-shadow: 0 0 0 3px rgba(56,189,248,0.18); }}
  button {{
    width: 100%; padding: 11px 16px; border: none; border-radius: 11px; cursor: pointer;
    background: linear-gradient(135deg, #0ea5e9, #6366f1); color: #fff;
    font-size: 0.92rem; font-weight: 700; box-shadow: 0 10px 24px rgba(14,165,233,0.25);
  }}
  button:hover {{ filter: brightness(1.08); }}
  .err {{
    background: rgba(244,63,94,0.16); border: 1px solid rgba(244,63,94,0.45);
    color: #fda4af; padding: 10px 12px; border-radius: 10px; font-size: 0.83rem; margin-bottom: 16px;
  }}
  .foot {{ margin-top: 16px; font-size: 0.74rem; color: #64748b; text-align: center; }}
</style>
</head>
<body>
  <div class="card">
    <div class="eyebrow">Cofre Criptografado • AES-256-GCM + Scrypt</div>
    <h1>{html.escape(app_title)}</h1>
    <div class="sub">{html.escape(subtitle)}</div>
    {err_block}
    <form method="POST" action="/login">
      <label for="username">Usuário</label>
      <input id="username" name="username" type="text" autocomplete="username" required autofocus value="admin">
      <label for="password">Senha</label>
      <input id="password" name="password" type="password" autocomplete="current-password" required>
      <button type="submit">Desbloquear e Entrar</button>
    </form>
    <div class="foot">Banco criptografado • Sessão SHA-256 HttpOnly • Cadeia HMAC</div>
  </div>
</body>
</html>"""
    return page.encode("utf-8")
