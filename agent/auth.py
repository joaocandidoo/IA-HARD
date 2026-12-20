"""
Módulo de Autenticação Local Segura para o Agente de IA (8765) e Painel de Relatórios (8788).
- Senhas armazenadas exclusivamente com PBKDF2-HMAC-SHA256 (200.000 iterações) + salt aleatório em data/auth.json.
- Sessões compartilhadas entre ambos os painéis via SQLite (cookie HttpOnly + SameSite=Lax).
- Proteção contra força bruta (rate limit por IP).
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import html
import json
import secrets
import sqlite3
import threading
import time
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any, Iterator

from .config import DATA_DIR, DB_PATH

AUTH_FILE = DATA_DIR / "auth.json"
COOKIE_NAME = "thermal_ai_session"
SESSION_TTL_SECONDS = 12 * 3600  # 12 horas
PBKDF2_ITERATIONS = 200_000


def _hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return salt.hex(), dk.hex()


def verify_password(password: str, salt_hex: str, expected_hash_hex: str) -> bool:
    _, computed = _hash_password(password, salt_hex)
    return hmac.compare_digest(computed, expected_hash_hex)


class AuthManager:
    def __init__(self, auth_file: Path = AUTH_FILE, db_path: Path = DB_PATH) -> None:
        self.auth_file = auth_file
        self.db_path = db_path
        self.auth_file.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._failed_attempts: dict[str, list[float]] = {}
        self._init_sessions_table()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_sessions_table(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    token TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                )
                """
            )

    def _load_users(self) -> dict[str, Any]:
        if not self.auth_file.exists():
            return {"users": {}}
        try:
            data = json.loads(self.auth_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("users"), dict):
                return data
        except Exception:
            pass
        return {"users": {}}

    def _save_users(self, data: dict[str, Any]) -> None:
        self.auth_file.parent.mkdir(parents=True, exist_ok=True)
        self.auth_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    def set_user(self, username: str, password: str, role: str = "admin") -> None:
        uname = username.strip()
        if not uname or not password:
            raise ValueError("Usuário e senha não podem ser vazios.")
        salt_hex, hash_hex = _hash_password(password)
        with self._lock:
            data = self._load_users()
            data["users"][uname] = {
                "role": role,
                "salt": salt_hex,
                "hash": hash_hex,
                "iterations": PBKDF2_ITERATIONS,
                "updated_at": time.time(),
            }
            self._save_users(data)

    def is_configured(self) -> bool:
        return bool(self._load_users().get("users"))

    def _is_rate_limited(self, client_ip: str) -> bool:
        now = time.time()
        window = [t for t in self._failed_attempts.get(client_ip, []) if (now - t) < 120]
        self._failed_attempts[client_ip] = window
        return len(window) >= 8

    def _record_failure(self, client_ip: str) -> None:
        self._failed_attempts.setdefault(client_ip, []).append(time.time())

    def authenticate(self, username: str, password: str, client_ip: str = "127.0.0.1") -> tuple[bool, str | None, str]:
        with self._lock:
            if self._is_rate_limited(client_ip):
                return False, None, "Muitas tentativas inválidas. Aguarde 2 minutos."

            users = self._load_users().get("users", {})
            user = users.get(username.strip())
            if not user or not verify_password(password, user["salt"], user["hash"]):
                self._record_failure(client_ip)
                return False, None, "Usuário ou senha incorretos."

            self._failed_attempts.pop(client_ip, None)
            token = secrets.token_urlsafe(32)
            now = time.time()
            expires = now + SESSION_TTL_SECONDS
            with self._connect() as conn:
                conn.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (now,))
                conn.execute(
                    "INSERT INTO auth_sessions (token, username, created_at, expires_at) VALUES (?, ?, ?, ?)",
                    (token, username.strip(), now, expires),
                )
            return True, token, "Autenticado com sucesso."

    def validate_cookie_header(self, cookie_header: str | None) -> str | None:
        """Retorna o username se a sessão for válida, ou None."""
        if not self.is_configured():
            return "anonymous"
        if not cookie_header:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
        except Exception:
            return None
        morsel = cookie.get(COOKIE_NAME)
        if not morsel or not morsel.value:
            return None
        token = morsel.value.strip()
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT username, expires_at FROM auth_sessions WHERE token = ?",
                (token,),
            ).fetchone()
            if not row:
                return None
            if float(row["expires_at"]) < now:
                conn.execute("DELETE FROM auth_sessions WHERE token = ?", (token,))
                return None
            return str(row["username"])

    def revoke_cookie_header(self, cookie_header: str | None) -> None:
        if not cookie_header:
            return
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
            morsel = cookie.get(COOKIE_NAME)
            if morsel and morsel.value:
                with self._lock, self._connect() as conn:
                    conn.execute("DELETE FROM auth_sessions WHERE token = ?", (morsel.value.strip(),))
        except Exception:
            pass

    @staticmethod
    def build_set_cookie(token: str) -> str:
        return f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL_SECONDS}"

    @staticmethod
    def build_clear_cookie() -> str:
        return f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"


def render_login_html(app_title: str, subtitle: str, error_msg: str = "") -> bytes:
    err_block = (
        f'<div class="err">{html.escape(error_msg)}</div>' if error_msg else ""
    )
    page = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Login Admin — {html.escape(app_title)}</title>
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
    width: 100%; max-width: 410px; padding: 32px 30px; border-radius: 20px;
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
  .foot {{ margin-top: 16px; font-size: 0.75rem; color: #64748b; text-align: center; }}
</style>
</head>
<body>
  <div class="card">
    <div class="eyebrow">Acesso Restrito • Administrador</div>
    <h1>{html.escape(app_title)}</h1>
    <div class="sub">{html.escape(subtitle)}</div>
    {err_block}
    <form method="POST" action="/login">
      <label for="username">Usuário</label>
      <input id="username" name="username" type="text" autocomplete="username" required autofocus value="admin">
      <label for="password">Senha</label>
      <input id="password" name="password" type="password" autocomplete="current-password" required>
      <button type="submit">Entrar no Painel</button>
    </form>
    <div class="foot">Sessão criptografada localmente (PBKDF2-SHA256 • HttpOnly)</div>
  </div>
</body>
</html>"""
    return page.encode("utf-8")
