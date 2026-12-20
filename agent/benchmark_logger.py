"""Registro de janelas comparativas (baseline vs. otimizado) para medir ganho térmico e de RAM."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .storage import AgentStorage


class BenchmarkLogger:
    def __init__(self, storage: AgentStorage) -> None:
        self.storage = storage
        self._active_phase: str | None = None
        self._phase_start: str | None = None
        self._phase_profile = "balanced"
        self._buffer: list[dict[str, Any]] = []

    def start_capture(self, phase: str, profile_id: str) -> dict[str, Any]:
        self._active_phase = phase
        self._phase_start = datetime.now(timezone.utc).isoformat()
        self._phase_profile = profile_id
        self._buffer = []
        return {"ok": True, "phase": phase, "profile_id": profile_id, "ts_start": self._phase_start}

    def record_sample(self, sample: dict[str, Any]) -> None:
        if self._active_phase is not None:
            self._buffer.append(sample)

    def finish_capture(self, notes: str = "") -> dict[str, Any]:
        if self._active_phase is None or not self._buffer:
            return {"ok": False, "error": "Nenhuma captura ativa ou sem amostras coletadas."}

        def _vals(key: str) -> list[float]:
            return [float(s[key]) for s in self._buffer if s.get(key) is not None]

        temps, cpus, freqs, rams = _vals("temp_c"), _vals("cpu_pct"), _vals("cpu_freq_mhz"), _vals("ram_used_pct")
        session = {
            "ts_start": self._phase_start,
            "ts_end": datetime.now(timezone.utc).isoformat(),
            "phase": self._active_phase,
            "profile_id": self._phase_profile,
            "sample_count": len(self._buffer),
            "avg_temp_c": round(sum(temps) / len(temps), 2) if temps else None,
            "max_temp_c": round(max(temps), 2) if temps else None,
            "avg_cpu_pct": round(sum(cpus) / len(cpus), 2) if cpus else None,
            "avg_cpu_freq_mhz": round(sum(freqs) / len(freqs), 1) if freqs else None,
            "avg_ram_pct": round(sum(rams) / len(rams), 2) if rams else None,
            "throttle_events": sum(1 for s in self._buffer if int(s.get("throttle_reasons") or 0) > 0),
            "notes": notes,
        }
        session["id"] = self.storage.save_benchmark_session(session)
        self._active_phase = None
        self._buffer = []
        return {"ok": True, "session": session}

    def get_comparison_summary(self) -> dict[str, Any]:
        sessions = self.storage.get_benchmark_sessions(limit=40)
        latest_base = next((s for s in sessions if s["phase"] == "baseline"), None)
        latest_opt = next((s for s in sessions if s["phase"] == "optimized"), None)

        deltas: dict[str, float] = {}
        if latest_base and latest_opt:
            pairs = (
                ("avg_temp_c", "avg_temp_delta_c", 2),
                ("max_temp_c", "max_temp_delta_c", 2),
                ("avg_ram_pct", "avg_ram_delta_pct", 2),
                ("avg_cpu_freq_mhz", "avg_freq_delta_mhz", 1),
            )
            for src_key, dst_key, digits in pairs:
                if latest_base.get(src_key) is not None and latest_opt.get(src_key) is not None:
                    deltas[dst_key] = round(float(latest_opt[src_key]) - float(latest_base[src_key]), digits)

        return {
            "active_capture": self._active_phase,
            "active_samples": len(self._buffer),
            "latest_baseline": latest_base,
            "latest_optimized": latest_opt,
            "deltas": deltas,
            "sessions": sessions[:12],
        }
