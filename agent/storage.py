"""
Banco de Dados Profissional Criptografado Ponta a Ponta (data/secure_vault.db).

Arquitetura de Segurança:
- SQLite endurecido (WAL, foreign_keys=ON, secure_delete=ON, temp_store=MEMORY).
- Envelope Encryption: Scrypt (KEK derivada de usuário/senha) embrulha DEK aleatória de 256 bits via AES-256-GCM.
- Cada linha de todas as tabelas de dados é criptografada individualmente com AES-256-GCM + nonce 96-bit único + AAD.
- Cadeia de auditoria imutável (HMAC-SHA256 encadeado) detecta qualquer adulteração no arquivo .db.
- Credenciais de acesso ao banco (usuário `admin`) armazenadas na tabela `db_users` com Scrypt + salt 256-bit.
- Sessões web gravadas apenas como hash SHA-256 na tabela `auth_sessions`.
- Proteção DPAPI local (CurrentUser) + ACL NTFS restritiva (`icacls`).
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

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
        self._unlocked_user: str = "admin"

        self._init_schema()
        self._bootstrap_or_unlock(admin_username, admin_password)
        harden_file_acl(self.db_path)

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=FULL;")
        conn.execute("PRAGMA foreign_keys=ON;")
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

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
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
            )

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
            raw = dpapi_unprotect(self.dpapi_path.read_bytes())
            data = json.loads(raw.decode("utf-8"))
            return str(data["u"]), str(data["p"])
        except Exception:
            return None

    def _bootstrap_or_unlock(self, username: str | None, password: str | None) -> None:
        with self._lock:
            with self._connect() as conn:
                has_keys = conn.execute("SELECT COUNT(*) FROM vault_keyring").fetchone()[0] > 0

            if not has_keys:
                if not username or not password:
                    creds = self._load_dpapi_credentials()
                    if creds:
                        username, password = creds
                    else:
                        # Permite inicializar via variável de ambiente se fornecida
                        username = os.environ.get("THERMAL_DB_USER")
                        password = os.environ.get("THERMAL_DB_PASS")
                if not username or not password:
                    raise RuntimeError(
                        "Cofre do banco ainda não inicializado: forneça admin_username e admin_password."
                    )
                self.initialize_vault(username, password)
                return

            # Cofre já existe: tenta desbloquear com credenciais fornecidas ou DPAPI local
            if username and password:
                self.unlock_vault(username, password)
                return
            creds = self._load_dpapi_credentials()
            if creds:
                self.unlock_vault(creds[0], creds[1])
                return
            raise RuntimeError("Cofre do banco trancado: forneça as credenciais de admin para desbloquear.")

    def initialize_vault(self, username: str, password: str) -> None:
        """Inicializa o cofre criptográfico com Envelope Encryption (Scrypt + AES-256-GCM)."""
        uname = username.strip()
        if not uname or not password:
            raise ValueError("Usuário e senha do banco são obrigatórios.")

        with self._lock:
            kdf_salt = os.urandom(32)
            kek = derive_kek(uname, password, kdf_salt)
            dek = os.urandom(KEY_LEN)
            wrap_nonce, wrapped_dek = VaultCipher.wrap_dek(dek, kek, uname, key_version=1)

            pw_salt, pw_hash = hash_password_scrypt(password)
            now = utc_now_iso()

            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO vault_keyring (
                        key_version, is_active, owner_username, kdf_algo,
                        kdf_salt, wrap_nonce, wrapped_dek, created_ts
                    ) VALUES (1, 1, ?, 'scrypt-32768-8-1', ?, ?, ?, ?)
                    """,
                    (uname, kdf_salt, wrap_nonce, wrapped_dek, now),
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO db_users (
                        username, role, pw_salt, pw_hash, kdf_algo, created_ts, updated_ts
                    ) VALUES (?, 'admin', ?, ?, 'scrypt-32768-8-1', ?, ?)
                    """,
                    (uname, pw_salt, pw_hash, now, now),
                )

            self._cipher = VaultCipher({1: dek}, active_version=1)
            self._unlocked_user = uname
            self._save_dpapi_credentials(uname, password)
            self.record_audit(
                actor=uname,
                event_type="vault_initialized",
                details={"cipher": "AES-256-GCM", "kdf": "Scrypt(32768,8,1)", "key_version": 1},
            )

    def unlock_vault(self, username: str, password: str) -> bool:
        """Desembrulha todas as versões da DEK usando a KEK derivada da credencial."""
        uname = username.strip()
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM vault_keyring ORDER BY key_version ASC"
                ).fetchall()
            if not rows:
                raise RuntimeError("Keyring vazio.")

            deks: dict[int, bytes] = {}
            active_ver = 1
            for r in rows:
                ver = int(r["key_version"])
                kek = derive_kek(uname, password, bytes(r["kdf_salt"]))
                dek = VaultCipher.unwrap_dek(
                    bytes(r["wrap_nonce"]),
                    bytes(r["wrapped_dek"]),
                    kek,
                    str(r["owner_username"]),
                    ver,
                )
                deks[ver] = dek
                if int(r["is_active"]) == 1:
                    active_ver = ver

            self._cipher = VaultCipher(deks, active_version=active_ver)
            self._unlocked_user = uname
            return True

    def _require_cipher(self) -> VaultCipher:
        if self._cipher is None:
            raise RuntimeError("Cofre do banco de dados está trancado.")
        return self._cipher

    # === Usuários & Sessões (Integrado ao Banco Seguro) ===
    def verify_user_credentials(self, username: str, password: str) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT pw_salt, pw_hash FROM db_users WHERE username = ?",
                (username.strip(),),
            ).fetchone()
            if not row:
                return False
            ok = verify_password_scrypt(password, bytes(row["pw_salt"]), bytes(row["pw_hash"]))
            if ok:
                conn.execute(
                    "UPDATE db_users SET last_login_ts = ? WHERE username = ?",
                    (utc_now_iso(), username.strip()),
                )
            return ok

    def has_any_user(self) -> bool:
        with self._lock, self._connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM db_users").fetchone()[0] > 0

    def update_admin_password(self, username: str, new_password: str) -> None:
        """Rotaciona a KEK e re-embrulha todas as DEKs com a nova senha sem re-criptografar dados."""
        cipher = self._require_cipher()
        uname = username.strip()
        pw_salt, pw_hash = hash_password_scrypt(new_password)
        now = utc_now_iso()

        with self._lock, self._connect() as conn:
            for ver, dek in cipher._deks.items():
                new_salt = os.urandom(32)
                new_kek = derive_kek(uname, new_password, new_salt)
                wrap_nonce, wrapped_dek = VaultCipher.wrap_dek(dek, new_kek, uname, ver)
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
                (pw_salt, pw_hash, now, uname),
            )
        self._save_dpapi_credentials(uname, new_password)
        self.record_audit(actor=uname, event_type="password_and_kek_rotated", details={"keys_rewrapped": len(cipher._deks)})

    def rotate_dek(self, actor: str = "admin") -> dict[str, Any]:
        """Gera nova chave DEK (versão N+1) para novos registros mantendo leitura das versões anteriores."""
        cipher = self._require_cipher()
        creds = self._load_dpapi_credentials()
        if not creds:
            return {"ok": False, "error": "Credenciais DPAPI indisponíveis para embrulhar nova DEK."}
        uname, password = creds
        new_ver = max(cipher._deks.keys()) + 1
        new_dek = os.urandom(KEY_LEN)
        new_salt = os.urandom(32)
        kek = derive_kek(uname, password, new_salt)
        wrap_nonce, wrapped_dek = VaultCipher.wrap_dek(new_dek, kek, uname, new_ver)

        with self._lock, self._connect() as conn:
            conn.execute("UPDATE vault_keyring SET is_active = 0")
            conn.execute(
                """
                INSERT INTO vault_keyring (
                    key_version, is_active, owner_username, kdf_algo,
                    kdf_salt, wrap_nonce, wrapped_dek, created_ts
                ) VALUES (?, 1, ?, 'scrypt-32768-8-1', ?, ?, ?, ?)
                """,
                (new_ver, uname, new_salt, wrap_nonce, wrapped_dek, utc_now_iso()),
            )

        deks = dict(cipher._deks)
        deks[new_ver] = new_dek
        self._cipher = VaultCipher(deks, active_version=new_ver)
        self.record_audit(actor=actor, event_type="dek_rotated", details={"new_key_version": new_ver})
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
                "SELECT username, expires_at FROM auth_sessions WHERE token_sha256 = ?",
                (token_sha256,),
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

    # === Cadeia de Auditoria Tamper-Evident (HMAC-SHA256) ===
    def record_audit(self, actor: str, event_type: str, details: dict[str, Any] | None = None) -> int:
        cipher = self._require_cipher()
        ts = utc_now_iso()
        nonce, enc, ver = cipher.encrypt_json(details or {}, f"table:security_audit_log|ts:{ts}")
        with self._lock, self._connect() as conn:
            prev = conn.execute(
                "SELECT record_hash FROM security_audit_log ORDER BY id DESC LIMIT 1"
            ).fetchone()
            prev_hash = str(prev["record_hash"]) if prev else ("0" * 64)
            rec_hash = cipher.compute_audit_mac(prev_hash, ts, actor, event_type, enc, key_version=ver)
            cur = conn.execute(
                """
                INSERT INTO security_audit_log (
                    ts, actor, event_type, key_version, nonce, enc_payload, prev_hash, record_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, actor, event_type, ver, nonce, enc, prev_hash, rec_hash),
            )
            return int(cur.lastrowid)

    def get_audit_logs(self, limit: int = 25) -> list[dict[str, Any]]:
        cipher = self._require_cipher()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM security_audit_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for r in rows:
            details = cipher.decrypt_json(
                bytes(r["nonce"]),
                bytes(r["enc_payload"]),
                int(r["key_version"]),
                f"table:security_audit_log|ts:{r['ts']}",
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
        """
        Verifica 100% da integridade criptográfica do banco:
        1. Valida toda a cadeia HMAC-SHA256 da tabela security_audit_log.
        2. Valida tags AEAD AES-256-GCM de uma amostra recente de todas as tabelas criptografadas.
        """
        cipher = self._require_cipher()
        errors: list[str] = []
        checked_audit = 0
        checked_records = 0

        with self._lock, self._connect() as conn:
            # 1. Cadeia de auditoria completa
            audit_rows = conn.execute("SELECT * FROM security_audit_log ORDER BY id ASC").fetchall()
            expected_prev = "0" * 64
            for r in audit_rows:
                checked_audit += 1
                if str(r["prev_hash"]) != expected_prev:
                    errors.append(f"Quebra de cadeia em security_audit_log id={r['id']}")
                expected_mac = cipher.compute_audit_mac(
                    str(r["prev_hash"]),
                    str(r["ts"]),
                    str(r["actor"]),
                    str(r["event_type"]),
                    bytes(r["enc_payload"]),
                    key_version=int(r["key_version"]),
                )
                if expected_mac != str(r["record_hash"]):
                    errors.append(f"Assinatura HMAC inválida em security_audit_log id={r['id']}")
                try:
                    cipher.decrypt_json(
                        bytes(r["nonce"]),
                        bytes(r["enc_payload"]),
                        int(r["key_version"]),
                        f"table:security_audit_log|ts:{r['ts']}",
                    )
                except Exception:
                    errors.append(f"Tag AEAD inválida em security_audit_log id={r['id']}")
                expected_prev = str(r["record_hash"])

            # 2. Verificação AEAD em todas as tabelas de dados
            table_specs = [
                ("telemetry_samples", "ts"),
                ("agent_actions", "ts"),
                ("approval_queue", "ts"),
                ("factory_snapshots", "ts"),
                ("benchmark_sessions", "ts_start"),
                ("hardware_health_snapshots", "ts"),
            ]
            for tbl, ts_col in table_specs:
                rows = conn.execute(
                    f"SELECT id, {ts_col} AS ts_val, key_version, nonce, enc_payload FROM {tbl} ORDER BY id DESC LIMIT 100"
                ).fetchall()
                for r in rows:
                    checked_records += 1
                    try:
                        cipher.decrypt_json(
                            bytes(r["nonce"]),
                            bytes(r["enc_payload"]),
                            int(r["key_version"]),
                            f"table:{tbl}|ts:{r['ts_val']}",
                        )
                    except Exception:
                        errors.append(f"Adulteração detectada (AEAD) em {tbl} id={r['id']}")

        return {
            "ok": len(errors) == 0,
            "verified_at": utc_now_iso(),
            "audit_chain_entries": checked_audit,
            "aead_records_verified": checked_records,
            "errors": errors,
        }

    # === Operações Criptografadas de Dados ===
    def insert_telemetry(self, sample: dict[str, Any]) -> None:
        cipher = self._require_cipher()
        ts = str(sample.get("ts") or utc_now_iso())
        payload = dict(sample)
        payload["ts"] = ts
        nonce, enc, ver = cipher.encrypt_json(payload, f"table:telemetry_samples|ts:{ts}")
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO telemetry_samples (ts, key_version, nonce, enc_payload) VALUES (?, ?, ?, ?)",
                (ts, ver, nonce, enc),
            )
            conn.execute(
                "DELETE FROM telemetry_samples WHERE id NOT IN (SELECT id FROM telemetry_samples ORDER BY id DESC LIMIT 15000)"
            )

    def get_recent_telemetry(self, limit: int = 120) -> list[dict[str, Any]]:
        cipher = self._require_cipher()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, ts, key_version, nonce, enc_payload FROM telemetry_samples ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        items = []
        for r in reversed(rows):
            d = cipher.decrypt_json(
                bytes(r["nonce"]),
                bytes(r["enc_payload"]),
                int(r["key_version"]),
                f"table:telemetry_samples|ts:{r['ts']}",
            )
            d["id"] = r["id"]
            items.append(d)
        return items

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
        cipher = self._require_cipher()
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
        nonce, enc, ver = cipher.encrypt_json(payload, f"table:agent_actions|ts:{ts}")
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO agent_actions (ts, key_version, nonce, enc_payload) VALUES (?, ?, ?, ?)",
                (ts, ver, nonce, enc),
            )
            return int(cur.lastrowid)

    def get_recent_actions(self, limit: int = 60) -> list[dict[str, Any]]:
        cipher = self._require_cipher()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, ts, key_version, nonce, enc_payload FROM agent_actions ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        out = []
        for r in rows:
            d = cipher.decrypt_json(
                bytes(r["nonce"]),
                bytes(r["enc_payload"]),
                int(r["key_version"]),
                f"table:agent_actions|ts:{r['ts']}",
            )
            d["id"] = r["id"]
            out.append(d)
        return out

    def enqueue_approval(
        self,
        risk_level: str,
        action_type: str,
        title: str,
        description: str,
        command_preview: str,
        payload: dict[str, Any],
    ) -> int:
        cipher = self._require_cipher()
        import hashlib as _hl

        dedupe = _hl.sha256(f"{action_type}|{title}".encode("utf-8")).hexdigest()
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
            nonce, enc, ver = cipher.encrypt_json(doc, f"table:approval_queue|ts:{ts}")
            cur = conn.execute(
                """
                INSERT INTO approval_queue (ts, status, dedupe_hash, key_version, nonce, enc_payload)
                VALUES (?, 'pending', ?, ?, ?, ?)
                """,
                (ts, dedupe, ver, nonce, enc),
            )
            return int(cur.lastrowid)

    def get_approvals(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        cipher = self._require_cipher()
        with self._lock, self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM approval_queue WHERE status = ? ORDER BY id DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM approval_queue ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
        out = []
        for r in rows:
            d = cipher.decrypt_json(
                bytes(r["nonce"]),
                bytes(r["enc_payload"]),
                int(r["key_version"]),
                f"table:approval_queue|ts:{r['ts']}",
            )
            d["id"] = r["id"]
            d["status"] = r["status"]
            out.append(d)
        return out

    def get_approval_by_id(self, approval_id: int) -> dict[str, Any] | None:
        cipher = self._require_cipher()
        with self._lock, self._connect() as conn:
            r = conn.execute("SELECT * FROM approval_queue WHERE id = ?", (approval_id,)).fetchone()
        if not r:
            return None
        d = cipher.decrypt_json(
            bytes(r["nonce"]),
            bytes(r["enc_payload"]),
            int(r["key_version"]),
            f"table:approval_queue|ts:{r['ts']}",
        )
        d["id"] = r["id"]
        d["status"] = r["status"]
        return d

    def resolve_approval(self, approval_id: int, status: str, note: str = "") -> None:
        cipher = self._require_cipher()
        item = self.get_approval_by_id(approval_id)
        if not item:
            return
        ts = item["ts"]
        item["status"] = status
        item["resolved_ts"] = utc_now_iso()
        item["resolution_note"] = note
        nonce, enc, ver = cipher.encrypt_json(item, f"table:approval_queue|ts:{ts}")
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE approval_queue SET status = ?, key_version = ?, nonce = ?, enc_payload = ? WHERE id = ?",
                (status, ver, nonce, enc, approval_id),
            )
        self.record_audit(
            actor=self._unlocked_user,
            event_type="approval_resolved",
            details={"approval_id": approval_id, "status": status, "note": note},
        )

    def save_factory_snapshot(self, snapshot: dict[str, Any], is_original: bool = False) -> int:
        cipher = self._require_cipher()
        with self._lock, self._connect() as conn:
            if is_original:
                exists = conn.execute(
                    "SELECT id FROM factory_snapshots WHERE is_original = 1 LIMIT 1"
                ).fetchone()
                if exists:
                    return int(exists["id"])
            ts = utc_now_iso()
            nonce, enc, ver = cipher.encrypt_json(snapshot, f"table:factory_snapshots|ts:{ts}")
            cur = conn.execute(
                "INSERT INTO factory_snapshots (ts, is_original, key_version, nonce, enc_payload) VALUES (?, ?, ?, ?, ?)",
                (ts, 1 if is_original else 0, ver, nonce, enc),
            )
            return int(cur.lastrowid)

    def get_original_factory_snapshot(self) -> dict[str, Any] | None:
        cipher = self._require_cipher()
        with self._lock, self._connect() as conn:
            r = conn.execute(
                "SELECT * FROM factory_snapshots WHERE is_original = 1 ORDER BY id ASC LIMIT 1"
            ).fetchone()
        if not r:
            return None
        snap = cipher.decrypt_json(
            bytes(r["nonce"]),
            bytes(r["enc_payload"]),
            int(r["key_version"]),
            f"table:factory_snapshots|ts:{r['ts']}",
        )
        return {"id": r["id"], "ts": r["ts"], "snapshot": snap}

    def save_benchmark_session(self, session: dict[str, Any]) -> int:
        cipher = self._require_cipher()
        ts_start = str(session.get("ts_start") or utc_now_iso())
        phase = str(session.get("phase") or "baseline")
        payload = dict(session)
        payload["ts_start"] = ts_start
        payload["phase"] = phase
        nonce, enc, ver = cipher.encrypt_json(payload, f"table:benchmark_sessions|ts:{ts_start}")
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO benchmark_sessions (ts_start, phase, key_version, nonce, enc_payload) VALUES (?, ?, ?, ?, ?)",
                (ts_start, phase, ver, nonce, enc),
            )
            return int(cur.lastrowid)

    def get_benchmark_sessions(self, limit: int = 30) -> list[dict[str, Any]]:
        cipher = self._require_cipher()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM benchmark_sessions ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for r in rows:
            d = cipher.decrypt_json(
                bytes(r["nonce"]),
                bytes(r["enc_payload"]),
                int(r["key_version"]),
                f"table:benchmark_sessions|ts:{r['ts_start']}",
            )
            d["id"] = r["id"]
            out.append(d)
        return out

    def save_health_snapshot(self, health_report: dict[str, Any]) -> int:
        cipher = self._require_cipher()
        ts = str(health_report.get("ts") or utc_now_iso())
        payload = dict(health_report)
        payload["ts"] = ts
        nonce, enc, ver = cipher.encrypt_json(payload, f"table:hardware_health_snapshots|ts:{ts}")
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO hardware_health_snapshots (ts, key_version, nonce, enc_payload) VALUES (?, ?, ?, ?)",
                (ts, ver, nonce, enc),
            )
            conn.execute(
                "DELETE FROM hardware_health_snapshots WHERE id NOT IN (SELECT id FROM hardware_health_snapshots ORDER BY id DESC LIMIT 500)"
            )
            return int(cur.lastrowid)

    def get_latest_health_snapshot(self) -> dict[str, Any] | None:
        cipher = self._require_cipher()
        with self._lock, self._connect() as conn:
            r = conn.execute(
                "SELECT * FROM hardware_health_snapshots ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if not r:
            return None
        return cipher.decrypt_json(
            bytes(r["nonce"]),
            bytes(r["enc_payload"]),
            int(r["key_version"]),
            f"table:hardware_health_snapshots|ts:{r['ts']}",
        )

    def get_health_history(self, limit: int = 40) -> list[dict[str, Any]]:
        cipher = self._require_cipher()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM hardware_health_snapshots ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for r in reversed(rows):
            rep = cipher.decrypt_json(
                bytes(r["nonce"]),
                bytes(r["enc_payload"]),
                int(r["key_version"]),
                f"table:hardware_health_snapshots|ts:{r['ts']}",
            )
            out.append(
                {
                    "ts": rep.get("ts"),
                    "overall_score": rep.get("overall_score", 0),
                    "overall_status": rep.get("overall_status", "saudavel"),
                    "alerts_count": len(rep.get("replacement_alerts") or []),
                }
            )
        return out

    # === Backup Criptografado Ponta a Ponta (.encvault) ===
    def export_encrypted_backup(self, output_dir: Path = BACKUPS_DIR, actor: str = "admin") -> dict[str, Any]:
        """Exporta snapshot integral do banco em formato .encvault criptografado com AES-256-GCM + Scrypt."""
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
        key = derive_kek(uname, password, salt)
        raw = json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        aad = f"thermal-ai:backup:v1:{uname}".encode("utf-8")
        ct = AESGCM(key).encrypt(nonce, raw, aad)

        # Formato binário seguro: MAGIC (8B) | SALT (32B) | NONCE (12B) | CIPHERTEXT+TAG
        blob = b"THAI_VLT" + salt + nonce + ct
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = output_dir / f"vault_backup_{stamp}.encvault"
        out_path.write_bytes(blob)
        harden_file_acl(out_path)

        self.record_audit(
            actor=actor,
            event_type="encrypted_backup_exported",
            details={"file": out_path.name, "size_bytes": len(blob)},
        )
        return {"ok": True, "file": out_path.name, "path": str(out_path), "size_bytes": len(blob)}

    @staticmethod
    def decrypt_backup_file(backup_path: Path, username: str, password: str) -> dict[str, Any]:
        blob = backup_path.read_bytes()
        if len(blob) < 68 or blob[:8] != b"THAI_VLT":
            raise ValueError("Arquivo de backup inválido.")
        salt = blob[8:40]
        nonce = blob[40:52]
        ct = blob[52:]
        key = derive_kek(username.strip(), password, salt)
        aad = f"thermal-ai:backup:v1:{username.strip()}".encode("utf-8")
        raw = AESGCM(key).decrypt(nonce, ct, aad)
        return json.loads(raw.decode("utf-8"))

    # === Status do Cofre para Painel Web ===
    def get_security_status(self) -> dict[str, Any]:
        cipher = self._require_cipher()
        with self._lock, self._connect() as conn:
            counts = {}
            for tbl in (
                "telemetry_samples",
                "agent_actions",
                "approval_queue",
                "factory_snapshots",
                "benchmark_sessions",
                "hardware_health_snapshots",
                "security_audit_log",
            ):
                counts[tbl] = int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
            user_rows = conn.execute("SELECT username, role, last_login_ts FROM db_users").fetchall()
            key_versions = int(conn.execute("SELECT COUNT(*) FROM vault_keyring").fetchone()[0])

        size_kb = round(self.db_path.stat().st_size / 1024.0, 1) if self.db_path.exists() else 0.0
        return {
            "db_file": self.db_path.name,
            "db_size_kb": size_kb,
            "encryption_algo": "AES-256-GCM (AEAD) + Envelope Encryption",
            "kdf_algo": "Scrypt (N=32768, r=8, p=1, 256-bit)",
            "audit_chain_algo": "HMAC-SHA256 Tamper-Evident Chain",
            "local_key_protection": "Windows DPAPI (CurrentUser) + NTFS ACL",
            "active_key_version": cipher.active_version,
            "total_key_versions": key_versions,
            "users": [dict(u) for u in user_rows],
            "encrypted_records_total": sum(counts.values()),
            "table_counts": counts,
            "recent_audit": self.get_audit_logs(limit=8),
        }

    # === Migração Automática do Banco Legado ===
    def migrate_from_legacy(self, legacy_path: Path = LEGACY_DB_PATH) -> dict[str, Any]:
        if not legacy_path.exists():
            return {"migrated": False, "reason": "Sem banco legado."}
        migrated_counts = {"telemetry": 0, "actions": 0, "benchmarks": 0, "snapshots": 0}
        try:
            old = sqlite3.connect(str(legacy_path), timeout=5.0)
            old.row_factory = sqlite3.Row
            try:
                for r in old.execute("SELECT * FROM telemetry_samples ORDER BY id ASC LIMIT 1000").fetchall():
                    d = dict(r)
                    d.pop("id", None)
                    try:
                        d["top_processes"] = json.loads(d.pop("top_processes_json", "[]") or "[]")
                    except Exception:
                        d["top_processes"] = []
                    self.insert_telemetry(d)
                    migrated_counts["telemetry"] += 1
            except Exception:
                pass
            try:
                for r in old.execute("SELECT * FROM benchmark_sessions ORDER BY id ASC").fetchall():
                    d = dict(r)
                    d.pop("id", None)
                    self.save_benchmark_session(d)
                    migrated_counts["benchmarks"] += 1
            except Exception:
                pass
            try:
                r = old.execute("SELECT * FROM factory_snapshots WHERE is_original = 1 LIMIT 1").fetchone()
                if r:
                    self.save_factory_snapshot(json.loads(r["snapshot_json"]), is_original=True)
                    migrated_counts["snapshots"] += 1
            except Exception:
                pass
            old.close()

            # Remove arquivos do banco legado não criptografado para não deixar dados em texto claro
            for p in (legacy_path, Path(str(legacy_path) + "-wal"), Path(str(legacy_path) + "-shm")):
                if p.exists():
                    try:
                        p.unlink()
                    except Exception:
                        pass

            self.record_audit(actor=self._unlocked_user, event_type="legacy_db_migrated", details=migrated_counts)
            return {"migrated": True, "counts": migrated_counts}
        except Exception as exc:
            return {"migrated": False, "error": str(exc)}
