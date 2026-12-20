"""Persistência SQLite criptografada (AES-256-GCM por linha, envelope Scrypt e auditoria HMAC)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import BACKUPS_DIR, DB_PATH, DPAPI_KEY_PATH, LEGACY_DB_PATH
from .crypto_vault import (
    KEY_LEN,
    NONCE_LEN,
    VaultCipher,
    derive_kek,
    dpapi_protect,
    dpapi_unprotect,
    harden_file_acl,
    hash_password_scrypt,
    verify_password_scrypt,
)

log = logging.getLogger(__name__)

_ENCRYPTED_TABLES: tuple[tuple[str, str], ...] = (
    ("telemetry_samples", "ts"),
    ("agent_actions", "ts"),
    ("approval_queue", "ts"),
    ("factory_snapshots", "ts"),
    ("benchmark_sessions", "ts_start"),
    ("hardware_health_snapshots", "ts"),
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS vault_keyring (
    key_version INTEGER PRIMARY KEY,
    is_active INTEGER NOT NULL DEFAULT 1,
    owner_username TEXT NOT NULL,
    kdf_algo TEXT NOT NULL,
    kdf_salt BLOB NOT NULL,
    wrap_nonce BLOB NOT NULL,
    wrapped_dek BLOB NOT NULL,
    created_ts TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS db_users (
    username TEXT PRIMARY KEY,
    role TEXT NOT NULL DEFAULT 'admin',
    pw_salt BLOB NOT NULL,
    pw_hash BLOB NOT NULL,
    kdf_algo TEXT NOT NULL DEFAULT 'scrypt-32768-8-1',
    created_ts TEXT NOT NULL,
    updated_ts TEXT NOT NULL,
    last_login_ts TEXT
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    token_sha256 TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    FOREIGN KEY (username) REFERENCES db_users(username) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS telemetry_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    key_version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    enc_payload BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sec_tel_ts ON telemetry_samples(ts);

CREATE TABLE IF NOT EXISTS agent_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    key_version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    enc_payload BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS approval_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    dedupe_hash TEXT,
    key_version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    enc_payload BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sec_app_status ON approval_queue(status);

CREATE TABLE IF NOT EXISTS factory_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    is_original INTEGER NOT NULL DEFAULT 0,
    key_version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    enc_payload BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS benchmark_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_start TEXT NOT NULL,
    phase TEXT NOT NULL,
    key_version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    enc_payload BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS hardware_health_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    key_version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    enc_payload BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS security_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor TEXT NOT NULL,
    event_type TEXT NOT NULL,
    key_version INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    enc_payload BLOB NOT NULL,
    prev_hash TEXT NOT NULL,
    record_hash TEXT NOT NULL
);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AgentStorage:
    def __init__(
        self,
        db_path: Path = DB_PATH,
        dpapi_path: Path | None = None,
        admin_username: str | None = None,
        admin_password: str | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.dpapi_path = (
            Path(dpapi_path)
            if dpapi_path is not None
            else (DPAPI_KEY_PATH if self.db_path == DB_PATH else self.db_path.with_suffix(".dpapi"))
        )
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._cipher: VaultCipher | None = None
        self._unlocked_user = "admin"

        with self._lock, self._connect() as conn:
            conn.executescript(_SCHEMA_SQL)
        self._bootstrap_or_unlock(admin_username, admin_password)
        harden_file_acl(self.db_path)

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=FULL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        # Sobrescreve páginas apagadas com zeros e mantém temporários só na RAM
        conn.execute("PRAGMA secure_delete=ON;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _require_cipher(self) -> VaultCipher:
        if self._cipher is None:
            raise RuntimeError("Cofre do banco de dados está trancado.")
        return self._cipher

    def _save_dpapi_credentials(self, username: str, password: str) -> None:
        if os.name != "nt":
            return
        blob = dpapi_protect(json.dumps({"u": username, "p": password}).encode("utf-8"))
        self.dpapi_path.parent.mkdir(parents=True, exist_ok=True)
        self.dpapi_path.write_bytes(blob)
        harden_file_acl(self.dpapi_path)

    def _load_dpapi_credentials(self) -> tuple[str, str] | None:
        if os.name != "nt" or not self.dpapi_path.exists():
            return None
        try:
            data = json.loads(dpapi_unprotect(self.dpapi_path.read_bytes()).decode("utf-8"))
            return str(data["u"]), str(data["p"])
        except (OSError, ValueError, KeyError) as exc:
            log.warning("Não foi possível ler credenciais DPAPI: %s", exc)
            return None

    def _bootstrap_or_unlock(self, username: str | None, password: str | None) -> None:
        with self._lock:
            with self._connect() as conn:
                has_keys = conn.execute("SELECT COUNT(*) FROM vault_keyring").fetchone()[0] > 0

            if not has_keys:
                if not username or not password:
                    creds = self._load_dpapi_credentials()
                    username, password = creds if creds else (os.environ.get("THERMAL_DB_USER"), os.environ.get("THERMAL_DB_PASS"))
                if not username or not password:
                    raise RuntimeError("Cofre não inicializado: informe admin_username e admin_password.")
                self.initialize_vault(username, password)
                return

            if username and password:
                self.unlock_vault(username, password)
                return
            creds = self._load_dpapi_credentials()
            if creds:
                self.unlock_vault(creds[0], creds[1])
                return
            raise RuntimeError("Cofre trancado: informe as credenciais de admin para desbloquear.")

    def initialize_vault(self, username: str, password: str) -> None:
        uname = username.strip()
        if not uname or not password:
            raise ValueError("Usuário e senha do banco são obrigatórios.")

        with self._lock:
            kdf_salt = os.urandom(32)
            dek = os.urandom(KEY_LEN)
            wrap_nonce, wrapped_dek = VaultCipher.wrap_dek(dek, derive_kek(uname, password, kdf_salt), uname, 1)
            pw_salt, pw_hash = hash_password_scrypt(password)
            now = utc_now_iso()

            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO vault_keyring
                        (key_version, is_active, owner_username, kdf_algo, kdf_salt, wrap_nonce, wrapped_dek, created_ts)
                    VALUES (1, 1, ?, 'scrypt-32768-8-1', ?, ?, ?, ?)
                    """,
                    (uname, kdf_salt, wrap_nonce, wrapped_dek, now),
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO db_users
                        (username, role, pw_salt, pw_hash, kdf_algo, created_ts, updated_ts)
                    VALUES (?, 'admin', ?, ?, 'scrypt-32768-8-1', ?, ?)
                    """,
                    (uname, pw_salt, pw_hash, now, now),
                )

            self._cipher = VaultCipher({1: dek}, active_version=1)
            self._unlocked_user = uname
            self._save_dpapi_credentials(uname, password)
            self.record_audit(uname, "vault_initialized", {"cipher": "AES-256-GCM", "key_version": 1})

    def unlock_vault(self, username: str, password: str) -> bool:
        uname = username.strip()
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute("SELECT * FROM vault_keyring ORDER BY key_version ASC").fetchall()
            if not rows:
                raise RuntimeError("Keyring vazio.")

            deks: dict[int, bytes] = {}
            active_ver = 1
            for r in rows:
                ver = int(r["key_version"])
                kek = derive_kek(uname, password, bytes(r["kdf_salt"]))
                deks[ver] = VaultCipher.unwrap_dek(
                    bytes(r["wrap_nonce"]), bytes(r["wrapped_dek"]), kek, str(r["owner_username"]), ver
                )
                if int(r["is_active"]) == 1:
                    active_ver = ver

            self._cipher = VaultCipher(deks, active_version=active_ver)
            self._unlocked_user = uname
            return True

    # -- Helpers genéricos para tabelas criptografadas --

    def _insert_encrypted(
        self,
        table: str,
        ts_col: str,
        ts_val: str,
        payload: dict[str, Any],
        extra_cols: dict[str, Any] | None = None,
        retain_limit: int | None = None,
    ) -> int:
        cipher = self._require_cipher()
        nonce, enc, ver = cipher.encrypt_json(payload, f"table:{table}|ts:{ts_val}")
        cols = [ts_col, "key_version", "nonce", "enc_payload"]
        vals: list[Any] = [ts_val, ver, nonce, enc]
        for k, v in (extra_cols or {}).items():
            cols.append(k)
            vals.append(v)

        placeholders = ", ".join("?" for _ in cols)
        col_list = ", ".join(cols)
        with self._lock, self._connect() as conn:
            cur = conn.execute(f"INSERT INTO {table} ({col_list}) VALUES ({placeholders})", vals)
            if retain_limit is not None:
                conn.execute(
                    f"DELETE FROM {table} WHERE id NOT IN (SELECT id FROM {table} ORDER BY id DESC LIMIT ?)",
                    (retain_limit,),
                )
            return int(cur.lastrowid)

    def _decrypt_row(self, row: sqlite3.Row, table: str, ts_col: str = "ts") -> dict[str, Any]:
        cipher = self._require_cipher()
        data = cipher.decrypt_json(
            bytes(row["nonce"]),
            bytes(row["enc_payload"]),
            int(row["key_version"]),
            f"table:{table}|ts:{row[ts_col]}",
        )
        data["id"] = row["id"]
        return data

    def _fetch_encrypted(
        self,
        table: str,
        ts_col: str = "ts",
        limit: int = 60,
        ascending: bool = False,
        where_sql: str = "",
        params: tuple[Any, ...] = (),
    ) -> list[dict[str, Any]]:
        clause = f"WHERE {where_sql}" if where_sql else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM {table} {clause} ORDER BY id DESC LIMIT ?", (*params, limit)
            ).fetchall()
        ordered = reversed(rows) if ascending else rows
        return [self._decrypt_row(r, table, ts_col) for r in ordered]

    # -- Usuários e sessões --

    def verify_user_credentials(self, username: str, password: str) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT pw_salt, pw_hash FROM db_users WHERE username = ?", (username.strip(),)
            ).fetchone()
            if not row or not verify_password_scrypt(password, bytes(row["pw_salt"]), bytes(row["pw_hash"])):
                return False
            conn.execute("UPDATE db_users SET last_login_ts = ? WHERE username = ?", (utc_now_iso(), username.strip()))
            return True

    def has_any_user(self) -> bool:
        with self._lock, self._connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM db_users").fetchone()[0] > 0

    def update_admin_password(self, username: str, new_password: str) -> None:
        """Re-embrulha todas as DEKs com a nova senha sem precisar re-cifrar os registros."""
        cipher = self._require_cipher()
        uname = username.strip()
        pw_salt, pw_hash = hash_password_scrypt(new_password)

        with self._lock, self._connect() as conn:
            for ver, dek in cipher._deks.items():
                new_salt = os.urandom(32)
                wrap_nonce, wrapped_dek = VaultCipher.wrap_dek(dek, derive_kek(uname, new_password, new_salt), uname, ver)
                conn.execute(
                    """
                    UPDATE vault_keyring
                    SET owner_username = ?, kdf_salt = ?, wrap_nonce = ?, wrapped_dek = ?
                    WHERE key_version = ?
                    """,
                    (uname, new_salt, wrap_nonce, wrapped_dek, ver),
                )
            conn.execute(
                "UPDATE db_users SET pw_salt = ?, pw_hash = ?, updated_ts = ? WHERE username = ?",
                (pw_salt, pw_hash, utc_now_iso(), uname),
            )
        self._save_dpapi_credentials(uname, new_password)
        self.record_audit(uname, "password_and_kek_rotated", {"keys_rewrapped": len(cipher._deks)})

    def rotate_dek(self, actor: str = "admin") -> dict[str, Any]:
        """Cria nova chave DEK (versão N+1) mantendo leitura das versões anteriores."""
        cipher = self._require_cipher()
        creds = self._load_dpapi_credentials()
        if not creds:
            return {"ok": False, "error": "Credenciais DPAPI indisponíveis para embrulhar nova DEK."}

        uname, password = creds
        new_ver = max(cipher._deks) + 1
        new_dek = os.urandom(KEY_LEN)
        new_salt = os.urandom(32)
        wrap_nonce, wrapped_dek = VaultCipher.wrap_dek(new_dek, derive_kek(uname, password, new_salt), uname, new_ver)

        with self._lock, self._connect() as conn:
            conn.execute("UPDATE vault_keyring SET is_active = 0")
            conn.execute(
                """
                INSERT INTO vault_keyring
                    (key_version, is_active, owner_username, kdf_algo, kdf_salt, wrap_nonce, wrapped_dek, created_ts)
                VALUES (?, 1, ?, 'scrypt-32768-8-1', ?, ?, ?, ?)
                """,
                (new_ver, uname, new_salt, wrap_nonce, wrapped_dek, utc_now_iso()),
            )

        deks = {**cipher._deks, new_ver: new_dek}
        self._cipher = VaultCipher(deks, active_version=new_ver)
        self.record_audit(actor, "dek_rotated", {"new_key_version": new_ver})
        return {"ok": True, "active_key_version": new_ver, "total_key_versions": len(deks)}

    def create_session(self, token_sha256: str, username: str, expires_at: float) -> None:
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (now,))
            conn.execute(
                "INSERT INTO auth_sessions (token_sha256, username, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token_sha256, username.strip(), now, expires_at),
            )

    def get_session_user(self, token_sha256: str) -> str | None:
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT username, expires_at FROM auth_sessions WHERE token_sha256 = ?", (token_sha256,)
            ).fetchone()
            if not row:
                return None
            if float(row["expires_at"]) < now:
                conn.execute("DELETE FROM auth_sessions WHERE token_sha256 = ?", (token_sha256,))
                return None
            return str(row["username"])

    def revoke_session(self, token_sha256: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM auth_sessions WHERE token_sha256 = ?", (token_sha256,))

    # -- Cadeia de auditoria HMAC --

    def record_audit(self, actor: str, event_type: str, details: dict[str, Any] | None = None) -> int:
        cipher = self._require_cipher()
        ts = utc_now_iso()
        nonce, enc, ver = cipher.encrypt_json(details or {}, f"table:security_audit_log|ts:{ts}")
        with self._lock, self._connect() as conn:
            prev = conn.execute("SELECT record_hash FROM security_audit_log ORDER BY id DESC LIMIT 1").fetchone()
            prev_hash = str(prev["record_hash"]) if prev else ("0" * 64)
            rec_hash = cipher.compute_audit_mac(prev_hash, ts, actor, event_type, enc, key_version=ver)
            cur = conn.execute(
                """
                INSERT INTO security_audit_log
                    (ts, actor, event_type, key_version, nonce, enc_payload, prev_hash, record_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, actor, event_type, ver, nonce, enc, prev_hash, rec_hash),
            )
            return int(cur.lastrowid)

    def get_audit_logs(self, limit: int = 25) -> list[dict[str, Any]]:
        cipher = self._require_cipher()
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM security_audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            details = cipher.decrypt_json(
                bytes(r["nonce"]), bytes(r["enc_payload"]), int(r["key_version"]), f"table:security_audit_log|ts:{r['ts']}"
            )
            out.append(
                {
                    "id": r["id"],
                    "ts": r["ts"],
                    "actor": r["actor"],
                    "event_type": r["event_type"],
                    "key_version": r["key_version"],
                    "details": details,
                    "record_hash_short": str(r["record_hash"])[:16],
                }
            )
        return out

    def verify_integrity(self) -> dict[str, Any]:
        """Valida toda a cadeia HMAC da auditoria e as tags AEAD das tabelas cifradas."""
        cipher = self._require_cipher()
        errors: list[str] = []
        checked_audit = 0
        checked_records = 0

        with self._lock, self._connect() as conn:
            expected_prev = "0" * 64
            for r in conn.execute("SELECT * FROM security_audit_log ORDER BY id ASC").fetchall():
                checked_audit += 1
                if str(r["prev_hash"]) != expected_prev:
                    errors.append(f"Quebra de cadeia em security_audit_log id={r['id']}")
                expected_mac = cipher.compute_audit_mac(
                    str(r["prev_hash"]), str(r["ts"]), str(r["actor"]),
                    str(r["event_type"]), bytes(r["enc_payload"]), key_version=int(r["key_version"]),
                )
                if expected_mac != str(r["record_hash"]):
                    errors.append(f"HMAC inválido em security_audit_log id={r['id']}")
                try:
                    cipher.decrypt_json(
                        bytes(r["nonce"]), bytes(r["enc_payload"]), int(r["key_version"]),
                        f"table:security_audit_log|ts:{r['ts']}",
                    )
                except (InvalidTag, KeyError, ValueError):
                    errors.append(f"Tag AEAD inválida em security_audit_log id={r['id']}")
                expected_prev = str(r["record_hash"])

            for tbl, ts_col in _ENCRYPTED_TABLES:
                rows = conn.execute(
                    f"SELECT id, {ts_col} AS ts_val, key_version, nonce, enc_payload FROM {tbl} ORDER BY id DESC LIMIT 100"
                ).fetchall()
                for r in rows:
                    checked_records += 1
                    try:
                        cipher.decrypt_json(
                            bytes(r["nonce"]), bytes(r["enc_payload"]), int(r["key_version"]),
                            f"table:{tbl}|ts:{r['ts_val']}",
                        )
                    except (InvalidTag, KeyError, ValueError):
                        errors.append(f"Adulteração detectada (AEAD) em {tbl} id={r['id']}")

        return {
            "ok": not errors,
            "verified_at": utc_now_iso(),
            "audit_chain_entries": checked_audit,
            "aead_records_verified": checked_records,
            "errors": errors,
        }

    # -- Operações de dados do agente --

    def insert_telemetry(self, sample: dict[str, Any]) -> None:
        ts = str(sample.get("ts") or utc_now_iso())
        self._insert_encrypted("telemetry_samples", "ts", ts, {**sample, "ts": ts}, retain_limit=15000)

    def get_recent_telemetry(self, limit: int = 120) -> list[dict[str, Any]]:
        return self._fetch_encrypted("telemetry_samples", "ts", limit=limit, ascending=True)

    def log_action(
        self,
        execution_mode: str,
        category: str,
        action_name: str,
        status: str,
        reason: str = "",
        command_preview: str = "",
        before_value: str = "",
        after_value: str = "",
        details: dict[str, Any] | None = None,
    ) -> int:
        ts = utc_now_iso()
        payload = {
            "ts": ts,
            "execution_mode": execution_mode,
            "category": category,
            "action_name": action_name,
            "status": status,
            "reason": reason,
            "command_preview": command_preview,
            "before_value": before_value,
            "after_value": after_value,
            "details": details or {},
        }
        return self._insert_encrypted("agent_actions", "ts", ts, payload, retain_limit=2000)

    def get_recent_actions(self, limit: int = 60) -> list[dict[str, Any]]:
        return self._fetch_encrypted("agent_actions", "ts", limit=limit)

    def enqueue_approval(
        self,
        risk_level: str,
        action_type: str,
        title: str,
        description: str,
        command_preview: str,
        payload: dict[str, Any],
    ) -> int:
        dedupe = hashlib.sha256(f"{action_type}|{title}".encode("utf-8")).hexdigest()
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM approval_queue WHERE status = 'pending' AND dedupe_hash = ? ORDER BY id DESC LIMIT 1",
                (dedupe,),
            ).fetchone()
            if existing:
                return int(existing["id"])

        ts = utc_now_iso()
        doc = {
            "ts": ts,
            "risk_level": risk_level,
            "action_type": action_type,
            "title": title,
            "description": description,
            "command_preview": command_preview,
            "payload": payload,
            "status": "pending",
            "resolved_ts": None,
            "resolution_note": "",
        }
        return self._insert_encrypted(
            "approval_queue", "ts", ts, doc, extra_cols={"status": "pending", "dedupe_hash": dedupe}
        )

    def get_approvals(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        where = "status = ?" if status else ""
        params = (status,) if status else ()
        return self._fetch_encrypted("approval_queue", "ts", limit=limit, where_sql=where, params=params)

    def get_approval_by_id(self, approval_id: int) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM approval_queue WHERE id = ?", (approval_id,)).fetchone()
        if not row:
            return None
        doc = self._decrypt_row(row, "approval_queue")
        doc["status"] = row["status"]
        return doc

    def resolve_approval(self, approval_id: int, status: str, note: str = "") -> None:
        item = self.get_approval_by_id(approval_id)
        if not item:
            return
        ts = item["ts"]
        item["status"] = status
        item["resolved_ts"] = utc_now_iso()
        item["resolution_note"] = note
        nonce, enc, ver = self._require_cipher().encrypt_json(item, f"table:approval_queue|ts:{ts}")
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE approval_queue SET status = ?, key_version = ?, nonce = ?, enc_payload = ? WHERE id = ?",
                (status, ver, nonce, enc, approval_id),
            )
        self.record_audit(self._unlocked_user, "approval_resolved", {"approval_id": approval_id, "status": status, "note": note})

    def save_factory_snapshot(self, snapshot: dict[str, Any], is_original: bool = False) -> int:
        if is_original:
            with self._lock, self._connect() as conn:
                exists = conn.execute("SELECT id FROM factory_snapshots WHERE is_original = 1 LIMIT 1").fetchone()
                if exists:
                    return int(exists["id"])
        return self._insert_encrypted(
            "factory_snapshots", "ts", utc_now_iso(), snapshot, extra_cols={"is_original": 1 if is_original else 0}
        )

    def get_original_factory_snapshot(self) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            r = conn.execute("SELECT * FROM factory_snapshots WHERE is_original = 1 ORDER BY id ASC LIMIT 1").fetchone()
        if not r:
            return None
        snap = self._require_cipher().decrypt_json(
            bytes(r["nonce"]), bytes(r["enc_payload"]), int(r["key_version"]), f"table:factory_snapshots|ts:{r['ts']}"
        )
        return {"id": r["id"], "ts": r["ts"], "snapshot": snap}

    def save_benchmark_session(self, session: dict[str, Any]) -> int:
        ts_start = str(session.get("ts_start") or utc_now_iso())
        phase = str(session.get("phase") or "baseline")
        return self._insert_encrypted(
            "benchmark_sessions", "ts_start", ts_start, {**session, "ts_start": ts_start, "phase": phase},
            extra_cols={"phase": phase},
        )

    def get_benchmark_sessions(self, limit: int = 30) -> list[dict[str, Any]]:
        return self._fetch_encrypted("benchmark_sessions", "ts_start", limit=limit)

    def save_health_snapshot(self, health_report: dict[str, Any]) -> int:
        ts = str(health_report.get("ts") or utc_now_iso())
        return self._insert_encrypted(
            "hardware_health_snapshots", "ts", ts, {**health_report, "ts": ts}, retain_limit=500
        )

    def get_latest_health_snapshot(self) -> dict[str, Any] | None:
        items = self._fetch_encrypted("hardware_health_snapshots", "ts", limit=1)
        return items[0] if items else None

    def get_health_history(self, limit: int = 40) -> list[dict[str, Any]]:
        items = self._fetch_encrypted("hardware_health_snapshots", "ts", limit=limit, ascending=True)
        return [
            {
                "ts": rep.get("ts"),
                "overall_score": rep.get("overall_score", 0),
                "overall_status": rep.get("overall_status", "saudavel"),
                "alerts_count": len(rep.get("replacement_alerts") or []),
            }
            for rep in items
        ]

    # -- Backup cifrado e status --

    def export_encrypted_backup(self, output_dir: Path = BACKUPS_DIR, actor: str = "admin") -> dict[str, Any]:
        creds = self._load_dpapi_credentials()
        if not creds:
            return {"ok": False, "error": "Credenciais DPAPI indisponíveis."}
        uname, password = creds

        output_dir.mkdir(parents=True, exist_ok=True)
        bundle = {
            "exported_at": utc_now_iso(),
            "schema_version": 2,
            "telemetry_samples": self.get_recent_telemetry(limit=5000),
            "agent_actions": self.get_recent_actions(limit=500),
            "approval_queue": self.get_approvals(limit=200),
            "factory_snapshot": self.get_original_factory_snapshot(),
            "benchmark_sessions": self.get_benchmark_sessions(limit=200),
            "health_latest": self.get_latest_health_snapshot(),
            "audit_logs": self.get_audit_logs(limit=200),
        }
        salt = os.urandom(32)
        nonce = os.urandom(NONCE_LEN)
        raw = json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ct = AESGCM(derive_kek(uname, password, salt)).encrypt(nonce, raw, f"thermal-ai:backup:v1:{uname}".encode("utf-8"))

        # Layout binário: MAGIC (8B) | SALT (32B) | NONCE (12B) | CIPHERTEXT+TAG
        blob = b"THAI_VLT" + salt + nonce + ct
        out_path = output_dir / f"vault_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.encvault"
        out_path.write_bytes(blob)
        harden_file_acl(out_path)

        self.record_audit(actor, "encrypted_backup_exported", {"file": out_path.name, "size_bytes": len(blob)})
        return {"ok": True, "file": out_path.name, "path": str(out_path), "size_bytes": len(blob)}

    @staticmethod
    def decrypt_backup_file(backup_path: Path, username: str, password: str) -> dict[str, Any]:
        blob = backup_path.read_bytes()
        if len(blob) < 68 or blob[:8] != b"THAI_VLT":
            raise ValueError("Arquivo de backup inválido.")
        uname = username.strip()
        raw = AESGCM(derive_kek(uname, password, blob[8:40])).decrypt(
            blob[40:52], blob[52:], f"thermal-ai:backup:v1:{uname}".encode("utf-8")
        )
        return json.loads(raw.decode("utf-8"))

    def get_security_status(self) -> dict[str, Any]:
        cipher = self._require_cipher()
        all_tables = [t for t, _ in _ENCRYPTED_TABLES] + ["security_audit_log"]
        with self._lock, self._connect() as conn:
            counts = {t: int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]) for t in all_tables}
            users = [dict(u) for u in conn.execute("SELECT username, role, last_login_ts FROM db_users").fetchall()]
            key_versions = int(conn.execute("SELECT COUNT(*) FROM vault_keyring").fetchone()[0])

        return {
            "db_file": self.db_path.name,
            "db_size_kb": round(self.db_path.stat().st_size / 1024.0, 1) if self.db_path.exists() else 0.0,
            "encryption_algo": "AES-256-GCM (AEAD) + Envelope Encryption",
            "kdf_algo": "Scrypt (N=32768, r=8, p=1, 256-bit)",
            "audit_chain_algo": "HMAC-SHA256 Tamper-Evident Chain",
            "local_key_protection": "Windows DPAPI (CurrentUser) + NTFS ACL",
            "active_key_version": cipher.active_version,
            "total_key_versions": key_versions,
            "users": users,
            "encrypted_records_total": sum(counts.values()),
            "table_counts": counts,
            "recent_audit": self.get_audit_logs(limit=8),
        }

    def migrate_from_legacy(self, legacy_path: Path = LEGACY_DB_PATH) -> dict[str, Any]:
        """Migra registros do antigo thermal_agent.db sem criptografia e apaga os arquivos legados."""
        if not legacy_path.exists():
            return {"migrated": False, "reason": "Sem banco legado."}

        counts = {"telemetry": 0, "benchmarks": 0, "snapshots": 0}
        try:
            old = sqlite3.connect(str(legacy_path), timeout=5.0)
            old.row_factory = sqlite3.Row
            try:
                for r in old.execute("SELECT * FROM telemetry_samples ORDER BY id ASC LIMIT 1000").fetchall():
                    d = dict(r)
                    d.pop("id", None)
                    d["top_processes"] = json.loads(d.pop("top_processes_json", "[]") or "[]")
                    self.insert_telemetry(d)
                    counts["telemetry"] += 1
                for r in old.execute("SELECT * FROM benchmark_sessions ORDER BY id ASC").fetchall():
                    d = dict(r)
                    d.pop("id", None)
                    self.save_benchmark_session(d)
                    counts["benchmarks"] += 1
                snap = old.execute("SELECT snapshot_json FROM factory_snapshots WHERE is_original = 1 LIMIT 1").fetchone()
                if snap:
                    self.save_factory_snapshot(json.loads(snap["snapshot_json"]), is_original=True)
                    counts["snapshots"] += 1
            finally:
                old.close()

            for p in (legacy_path, Path(f"{legacy_path}-wal"), Path(f"{legacy_path}-shm")):
                if p.exists():
                    p.unlink(missing_ok=True)
            self.record_audit(self._unlocked_user, "legacy_db_migrated", counts)
            return {"migrated": True, "counts": counts}
        except (sqlite3.Error, OSError, ValueError) as exc:
            log.warning("Erro ao migrar banco legado: %s", exc)
            return {"migrated": False, "error": str(exc)}
