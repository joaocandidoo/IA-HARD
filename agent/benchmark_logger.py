"""
Sistema de Logs Comparativos (Antes vs. Depois das otimizações).
Agrupa telemetria por fase ('baseline' vs 'optimized') e calcula ganhos reais
de temperatura média, picos térmicos, pressão de RAM e eventos de throttling.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .storage import AgentStorage


class BenchmarkLogger:
    def __init__(self, storage: AgentStorage) -> None:
        self.storage = storage
        self._active_phase: str | None = None
        self._phase_start: str | None = None
        self._phase_profile: str = "balanced"
        self._buffer: list[dict[str, Any]] = []

    def start_capture(self, phase: str, profile_id: str) -> dict[str, Any]:
        """Inicia janela de captura comparativa ('baseline' = Antes, 'optimized' = Depois)."""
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

        temps = [float(s["temp_c"]) for s in self._buffer if s.get("temp_c") is not None]
        cpus = [float(s["cpu_pct"]) for s in self._buffer if s.get("cpu_pct") is not None]
        freqs = [float(s["cpu_freq_mhz"]) for s in self._buffer if s.get("cpu_freq_mhz") is not None]
        rams = [float(s["ram_used_pct"]) for s in self._buffer if s.get("ram_used_pct") is not None]
        throttles = sum(1 for s in self._buffer if int(s.get("throttle_reasons") or 0) > 0)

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
            "throttle_events": throttles,
            "notes": notes,
        }
        sid = self.storage.save_benchmark_session(session)
        session["id"] = sid
        self._active_phase = None
        self._buffer = []
        return {"ok": True, "session": session}

    def get_comparison_summary(self) -> dict[str, Any]:
        sessions = self.storage.get_benchmark_sessions(limit=40)
        baselines = [s for s in sessions if s["phase"] == "baseline"]
        optimized = [s for s in sessions if s["phase"] == "optimized"]

        latest_base = baselines[0] if baselines else None
        latest_opt = optimized[0] if optimized else None

        deltas = {}
        if latest_base and latest_opt:
            if latest_base.get("avg_temp_c") is not None and latest_opt.get("avg_temp_c") is not None:
                deltas["avg_temp_delta_c"] = round(latest_opt["avg_temp_c"] - latest_base["avg_temp_c"], 2)
            if latest_base.get("max_temp_c") is not None and latest_opt.get("max_temp_c") is not None:
                deltas["max_temp_delta_c"] = round(latest_opt["max_temp_c"] - latest_base["max_temp_c"], 2)
            if latest_base.get("avg_ram_pct") is not None and latest_opt.get("avg_ram_pct") is not None:
                deltas["avg_ram_delta_pct"] = round(latest_opt["avg_ram_pct"] - latest_base["avg_ram_pct"], 2)
            if latest_base.get("avg_cpu_freq_mhz") is not None and latest_opt.get("avg_cpu_freq_mhz") is not None:
                deltas["avg_freq_delta_mhz"] = round(latest_opt["avg_cpu_freq_mhz"] - latest_base["avg_cpu_freq_mhz"], 1)

        return {
            "active_capture": self._active_phase,
            "active_samples": len(self._buffer),
            "latest_baseline": latest_base,
            "latest_optimized": latest_opt,
            "deltas": deltas,
            "sessions": sessions[:12],
        }
