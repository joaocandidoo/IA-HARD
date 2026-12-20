"""
Persistência SQLite leve para telemetria, fila de aprovação humana (HITL),
snapshots de fábrica, logs comparativos (Antes vs Depois) e saúde de hardware.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import DB_PATH


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AgentStorage:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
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
                CREATE TABLE IF NOT EXISTS telemetry_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    temp_c REAL,
                    temp_source TEXT,
                    cpu_pct REAL,
                    cpu_perf_pct REAL,
                    cpu_freq_mhz REAL,
                    gpu_pct REAL,
                    ram_used_pct REAL,
                    ram_avail_mb REAL,
                    ram_commit_gb REAL,
                    ram_commit_limit_gb REAL,
                    disk_pct REAL,
                    disk_rw_mbps REAL,
                    fan_rpm INTEGER,
                    battery_pct INTEGER,
                    on_ac INTEGER,
                    fg_process TEXT,
                    fg_category TEXT,
                    active_profile TEXT,
                    throttle_reasons INTEGER DEFAULT 0,
                    failsafe_active INTEGER DEFAULT 0,
                    top_processes_json TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_telemetry_ts ON telemetry_samples(ts);

                CREATE TABLE IF NOT EXISTS agent_actions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    execution_mode TEXT NOT NULL,
                    category TEXT NOT NULL,
                    action_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    reason TEXT,
                    command_preview TEXT,
                    before_value TEXT,
                    after_value TEXT,
                    details_json TEXT
                );

                CREATE TABLE IF NOT EXISTS approval_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    risk_level TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    command_preview TEXT,
                    payload_json TEXT,
                    status TEXT NOT NULL DEFAULT 'pending',
                    resolved_ts TEXT,
                    resolution_note TEXT
                );

                CREATE TABLE IF NOT EXISTS factory_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    is_original INTEGER NOT NULL DEFAULT 0,
                    snapshot_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS benchmark_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_start TEXT NOT NULL,
                    ts_end TEXT,
                    phase TEXT NOT NULL,
                    profile_id TEXT,
                    sample_count INTEGER DEFAULT 0,
                    avg_temp_c REAL,
                    max_temp_c REAL,
                    avg_cpu_pct REAL,
                    avg_cpu_freq_mhz REAL,
                    avg_ram_pct REAL,
                    throttle_events INTEGER DEFAULT 0,
                    notes TEXT
                );

                CREATE TABLE IF NOT EXISTS hardware_health_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    overall_score REAL NOT NULL,
                    overall_status TEXT NOT NULL,
                    alerts_count INTEGER NOT NULL,
                    report_json TEXT NOT NULL
                );
                """
            )

    def insert_telemetry(self, sample: dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO telemetry_samples (
                    ts, temp_c, temp_source, cpu_pct, cpu_perf_pct, cpu_freq_mhz,
                    gpu_pct, ram_used_pct, ram_avail_mb, ram_commit_gb, ram_commit_limit_gb,
                    disk_pct, disk_rw_mbps, fan_rpm, battery_pct, on_ac,
                    fg_process, fg_category, active_profile, throttle_reasons,
                    failsafe_active, top_processes_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sample.get("ts", utc_now_iso()),
                    sample.get("temp_c"),
                    sample.get("temp_source"),
                    sample.get("cpu_pct"),
                    sample.get("cpu_perf_pct"),
                    sample.get("cpu_freq_mhz"),
                    sample.get("gpu_pct"),
                    sample.get("ram_used_pct"),
                    sample.get("ram_avail_mb"),
                    sample.get("ram_commit_gb"),
                    sample.get("ram_commit_limit_gb"),
                    sample.get("disk_pct"),
                    sample.get("disk_rw_mbps"),
                    sample.get("fan_rpm"),
                    sample.get("battery_pct"),
                    1 if sample.get("on_ac") else 0,
                    sample.get("fg_process"),
                    sample.get("fg_category"),
                    sample.get("active_profile"),
                    int(sample.get("throttle_reasons") or 0),
                    1 if sample.get("failsafe_active") else 0,
                    json.dumps(sample.get("top_processes") or [], ensure_ascii=False),
                ),
            )
            # Mantém o banco compacto (retém últimas 15.000 amostras ~ 12+ horas contínuas)
            conn.execute(
                """
                DELETE FROM telemetry_samples
                WHERE id NOT IN (SELECT id FROM telemetry_samples ORDER BY id DESC LIMIT 15000)
                """
            )

    def get_recent_telemetry(self, limit: int = 120) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM telemetry_samples ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        items = []
        for r in reversed(rows):
            d = dict(r)
            try:
                d["top_processes"] = json.loads(d.pop("top_processes_json") or "[]")
            except Exception:
                d["top_processes"] = []
            d["on_ac"] = bool(d.get("on_ac"))
            d["failsafe_active"] = bool(d.get("failsafe_active"))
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
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO agent_actions (
                    ts, execution_mode, category, action_name, status,
                    reason, command_preview, before_value, after_value, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    utc_now_iso(),
                    execution_mode,
                    category,
                    action_name,
                    status,
                    reason,
                    command_preview,
                    before_value,
                    after_value,
                    json.dumps(details or {}, ensure_ascii=False),
                ),
            )
            return int(cur.lastrowid)

    def get_recent_actions(self, limit: int = 60) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM agent_actions ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["details"] = json.loads(d.pop("details_json") or "{}")
            except Exception:
                d["details"] = {}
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
        with self._lock, self._connect() as conn:
            # Evita duplicar solicitações pendentes idênticas
            existing = conn.execute(
                """
                SELECT id FROM approval_queue
                WHERE status = 'pending' AND action_type = ? AND title = ?
                ORDER BY id DESC LIMIT 1
                """,
                (action_type, title),
            ).fetchone()
            if existing:
                return int(existing["id"])

            cur = conn.execute(
                """
                INSERT INTO approval_queue (
                    ts, risk_level, action_type, title, description,
                    command_preview, payload_json, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (
                    utc_now_iso(),
                    risk_level,
                    action_type,
                    title,
                    description,
                    command_preview,
                    json.dumps(payload, ensure_ascii=False),
                ),
            )
            return int(cur.lastrowid)

    def get_approvals(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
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
            d = dict(r)
            try:
                d["payload"] = json.loads(d.pop("payload_json") or "{}")
            except Exception:
                d["payload"] = {}
            out.append(d)
        return out

    def get_approval_by_id(self, approval_id: int) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM approval_queue WHERE id = ?", (approval_id,)
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["payload"] = json.loads(d.pop("payload_json") or "{}")
        return d

    def resolve_approval(self, approval_id: int, status: str, note: str = "") -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE approval_queue
                SET status = ?, resolved_ts = ?, resolution_note = ?
                WHERE id = ?
                """,
                (status, utc_now_iso(), note, approval_id),
            )

    def save_factory_snapshot(self, snapshot: dict[str, Any], is_original: bool = False) -> int:
        with self._lock, self._connect() as conn:
            if is_original:
                exists = conn.execute(
                    "SELECT id FROM factory_snapshots WHERE is_original = 1 LIMIT 1"
                ).fetchone()
                if exists:
                    return int(exists["id"])
            cur = conn.execute(
                "INSERT INTO factory_snapshots (ts, is_original, snapshot_json) VALUES (?, ?, ?)",
                (utc_now_iso(), 1 if is_original else 0, json.dumps(snapshot, ensure_ascii=False)),
            )
            return int(cur.lastrowid)

    def get_original_factory_snapshot(self) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM factory_snapshots WHERE is_original = 1 ORDER BY id ASC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "ts": row["ts"],
            "snapshot": json.loads(row["snapshot_json"]),
        }

    def save_benchmark_session(self, session: dict[str, Any]) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO benchmark_sessions (
                    ts_start, ts_end, phase, profile_id, sample_count,
                    avg_temp_c, max_temp_c, avg_cpu_pct, avg_cpu_freq_mhz,
                    avg_ram_pct, throttle_events, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session.get("ts_start", utc_now_iso()),
                    session.get("ts_end", utc_now_iso()),
                    session.get("phase", "baseline"),
                    session.get("profile_id", "balanced"),
                    int(session.get("sample_count", 0)),
                    session.get("avg_temp_c"),
                    session.get("max_temp_c"),
                    session.get("avg_cpu_pct"),
                    session.get("avg_cpu_freq_mhz"),
                    session.get("avg_ram_pct"),
                    int(session.get("throttle_events", 0)),
                    session.get("notes", ""),
                ),
            )
            return int(cur.lastrowid)

    def get_benchmark_sessions(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM benchmark_sessions ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def save_health_snapshot(self, health_report: dict[str, Any]) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO hardware_health_snapshots (
                    ts, overall_score, overall_status, alerts_count, report_json
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    health_report.get("ts", utc_now_iso()),
                    float(health_report.get("overall_score", 100.0)),
                    str(health_report.get("overall_status", "healthy")),
                    int(len(health_report.get("replacement_alerts") or [])),
                    json.dumps(health_report, ensure_ascii=False),
                ),
            )
            conn.execute(
                """
                DELETE FROM hardware_health_snapshots
                WHERE id NOT IN (SELECT id FROM hardware_health_snapshots ORDER BY id DESC LIMIT 500)
                """
            )
            return int(cur.lastrowid)

    def get_latest_health_snapshot(self) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT report_json FROM hardware_health_snapshots ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        return json.loads(row["report_json"])

    def get_health_history(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT ts, overall_score, overall_status, alerts_count
                FROM hardware_health_snapshots ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]
