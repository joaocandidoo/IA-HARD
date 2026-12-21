"""Orquestrador principal do agente térmico: decide perfis, aplica guardrails e registra histórico."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any

from .benchmark_logger import BenchmarkLogger
from .config import (
    FAILSAFE_TEMP_C,
    FAST_POLL_INTERVAL_SEC,
    HEALTH_EVAL_INTERVAL_SEC,
    POWERCFG_PERFBOOSTMODE,
    POWERCFG_SUB_PROCESSOR,
    PROFILES,
    PROFILE_SWITCH_COOLDOWN_SEC,
    ThermalProfile,
)
from .cooling_strategies import CoolingStrategies
from .flow_control import FlowController
from .health_advisor import HardwareHealthAdvisor
from .performance_optimizer import PerformanceOptimizer
from .safety_guardrails import SafetyGuardrails
from .storage import AgentStorage, utc_now_iso
from .telemetry import TelemetryCollector
from .win32_native import is_admin, run_command

log = logging.getLogger(__name__)


def _serialize_profile(p: ThermalProfile) -> dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "max_proc_ac": p.max_proc_ac,
        "max_proc_dc": p.max_proc_dc,
        "target_temp_c": p.target_temp_c,
    }


def _format_machine_label(diagnostics: dict[str, Any]) -> str:
    hw = diagnostics.get("hardware") or {}
    comp = hw.get("computer") or {}
    cpus = hw.get("cpu") or []
    gpus = hw.get("gpus") or []
    ram_total = comp.get("TotalPhysicalMemory")
    ram_gb = f"{round(int(ram_total) / (1024**3))} GB RAM" if ram_total else ""
    parts = [
        f"{comp.get('Manufacturer', '')} {comp.get('SystemFamily', '')}".strip(),
        cpus[0].get("Name", "") if isinstance(cpus, list) and cpus else "",
        ram_gb,
        gpus[0].get("Name", "") if isinstance(gpus, list) and gpus else "",
    ]
    return " • ".join(p for p in parts if p) or "Hardware Local"


class ThermalAIAgent:
    def __init__(self, dry_run: bool = True, auto_mode: bool = True) -> None:
        self.storage = AgentStorage()
        self.telemetry = TelemetryCollector()
        self.guardrails = SafetyGuardrails(self.storage, dry_run=dry_run)
        self.flow = FlowController(self.storage, self.guardrails)
        self.cooling = CoolingStrategies(self.storage, self.guardrails)
        self.perf = PerformanceOptimizer(self.storage, self.guardrails)
        self.health_advisor = HardwareHealthAdvisor()
        self.benchmarks = BenchmarkLogger(self.storage)

        self.auto_mode = auto_mode
        self.active_profile_id = "balanced"
        self.last_profile_switch_ts = 0.0
        self.last_health_eval_ts = 0.0
        self.last_ai_reasoning = "Inicializando motor adaptativo..."
        self.latest_sample: dict[str, Any] = {}
        self.latest_health: dict[str, Any] | None = self.storage.get_latest_health_snapshot()
        self.latest_villains: list[dict[str, Any]] = []
        self.latest_io_findings: list[str] = []

        self._temp_window: deque[float] = deque(maxlen=15)
        self._cpu_window: deque[float] = deque(maxlen=15)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._machine_label = _format_machine_label(self.telemetry.get_hardware_profile())

        self.step(force_deep=True, force_health=True)
        self._ensure_initial_baseline()

    def _ensure_initial_baseline(self) -> None:
        if self.storage.get_benchmark_sessions(limit=1) or not self.latest_sample:
            return
        s = self.latest_sample
        self.storage.save_benchmark_session(
            {
                "ts_start": s["ts"],
                "ts_end": s["ts"],
                "phase": "baseline",
                "profile_id": "balanced",
                "sample_count": 1,
                "avg_temp_c": s.get("temp_c"),
                "max_temp_c": s.get("temp_c"),
                "avg_cpu_pct": s.get("cpu_pct"),
                "avg_cpu_freq_mhz": s.get("cpu_freq_mhz"),
                "avg_ram_pct": s.get("ram_used_pct"),
                "throttle_events": 1 if int(s.get("throttle_reasons") or 0) > 0 else 0,
                "notes": "Baseline inicial automático antes de otimizações ativas",
            }
        )

    @property
    def active_profile(self) -> ThermalProfile:
        return PROFILES[self.active_profile_id]

    def set_dry_run(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.guardrails.dry_run = bool(enabled)
            self.storage.log_action(
                "system", "mode_change",
                f"Modo Simulação (Dry-Run) -> {'ATIVADO' if enabled else 'DESATIVADO (Ativo)'}",
                "applied", "Alterado pelo usuário",
            )
            return {"ok": True, "dry_run": self.guardrails.dry_run}

    def set_profile(self, profile_id: str, manual: bool = True) -> dict[str, Any]:
        if profile_id not in PROFILES:
            return {"ok": False, "error": f"Perfil inválido: {profile_id}"}
        with self._lock:
            self.active_profile_id = profile_id
            if manual:
                self.auto_mode = False
            self.last_profile_switch_ts = time.monotonic()
            self.last_ai_reasoning = (
                f"Perfil '{PROFILES[profile_id].name}' escolhido manualmente."
                if manual
                else f"Motor adaptativo ativou '{PROFILES[profile_id].name}'."
            )
            on_ac = bool(self.latest_sample.get("on_ac", True))
            fs = self.guardrails.failsafe.active
            res_pwr = self.flow.apply_power_profile(self.active_profile, on_ac=on_ac, failsafe=fs, force=True)
            res_fan = self.flow.apply_lenovo_fan_curve(self.active_profile, self.latest_sample.get("temp_c"), failsafe=fs)
            return {"ok": True, "profile": profile_id, "auto_mode": self.auto_mode, "power": res_pwr, "fan": res_fan}

    def set_auto_mode(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.auto_mode = bool(enabled)
            self.last_ai_reasoning = (
                "Modo adaptativo ativado: ajustando perfil conforme app em foco, energia e temperatura."
                if enabled
                else f"Modo manual fixo em '{self.active_profile.name}'."
            )
            return {"ok": True, "auto_mode": self.auto_mode}

    def _decide_adaptive_profile(self, sample: dict[str, Any]) -> tuple[str, str]:
        on_ac = bool(sample.get("on_ac", True))
        bat_pct = sample.get("battery_pct")
        fg_cat = str(sample.get("fg_category") or "general")
        fg_proc = str(sample.get("fg_process") or "desktop")
        temp_c = sample.get("temp_c")
        avg_cpu = sum(self._cpu_window) / len(self._cpu_window) if self._cpu_window else float(sample.get("cpu_pct") or 0.0)
        avg_temp = sum(self._temp_window) / len(self._temp_window) if self._temp_window else (float(temp_c) if temp_c is not None else 45.0)

        if not on_ac:
            if (bat_pct is not None and bat_pct <= 35) or fg_cat in {"light_productivity", "general"}:
                return "quiet", f"Na bateria ({bat_pct}%) com '{fg_proc}' — priorizando autonomia e baixa temperatura."
            return "balanced", f"Na bateria ({bat_pct}%) com carga ativa ('{fg_proc}') — mantendo equilíbrio."

        if fg_cat in {"gaming", "heavy_creative"}:
            if avg_temp >= 80.0:
                return "balanced", f"'{fg_proc}' ativo, mas média em {avg_temp:.1f} °C — segurando em Equilibrado."
            return "performance", f"Tomada AC + '{fg_proc}' ({fg_cat}) em foco com folga térmica ({avg_temp:.1f} °C)."

        if fg_cat == "dev_ide":
            if avg_cpu >= 55.0 and avg_temp < 76.0:
                return "performance", f"Carga pesada em IDE ('{fg_proc}', CPU {avg_cpu:.0f}%) — acelerando build."
            return "balanced", f"Ambiente de desenvolvimento ('{fg_proc}') — Fluxo Ideal (Equilibrado)."

        if avg_cpu < 18.0 and float(sample.get("gpu_pct") or 0.0) < 20.0:
            return "quiet", f"Uso leve ('{fg_proc}', CPU {avg_cpu:.0f}%, {avg_temp:.1f} °C) — Modo Frio/Silencioso."

        return "balanced", f"Uso misto ('{fg_proc}', CPU {avg_cpu:.0f}%, {avg_temp:.1f} °C) — Modo Equilibrado."

    def step(self, force_deep: bool = False, force_health: bool = False) -> dict[str, Any]:
        # Coleta CIM/PowerShell fora do lock para não travar requisições HTTP enquanto o PowerShell responde
        with self._lock:
            cur_profile = self.active_profile_id
            cur_fs = self.guardrails.failsafe.active

        sample = self.telemetry.collect(active_profile=cur_profile, failsafe_active=cur_fs, force_deep=force_deep)

        with self._lock:
            if sample.get("temp_c") is not None:
                self._temp_window.append(float(sample["temp_c"]))
            if sample.get("cpu_pct") is not None:
                self._cpu_window.append(float(sample["cpu_pct"]))

            fs_changed, fs_msg = self.guardrails.evaluate_failsafe(
                sample.get("temp_c"), int(sample.get("throttle_reasons") or 0)
            )
            sample["failsafe_active"] = self.guardrails.failsafe.active
            if fs_changed:
                self.last_ai_reasoning = fs_msg
                self.storage.log_action(
                    "failsafe", "thermal_failsafe", "Failsafe Térmico",
                    "triggered" if self.guardrails.failsafe.active else "released", fs_msg,
                )

            now_mono = time.monotonic()
            on_ac = bool(sample.get("on_ac", True))
            if self.guardrails.failsafe.active:
                self.flow.apply_power_profile(self.active_profile, on_ac=on_ac, failsafe=True)
                self.flow.apply_lenovo_fan_curve(self.active_profile, sample.get("temp_c"), failsafe=True)
            else:
                if self.auto_mode:
                    desired_id, reason = self._decide_adaptive_profile(sample)
                    if desired_id == self.active_profile_id:
                        self.last_ai_reasoning = reason
                    elif (now_mono - self.last_profile_switch_ts) >= PROFILE_SWITCH_COOLDOWN_SEC:
                        self.active_profile_id = desired_id
                        self.last_profile_switch_ts = now_mono
                        self.last_ai_reasoning = reason

                sample["active_profile"] = self.active_profile_id
                self.flow.apply_power_profile(self.active_profile, on_ac=on_ac, failsafe=False)
                self.flow.apply_lenovo_fan_curve(self.active_profile, sample.get("temp_c"), failsafe=False)

            fg_pid = int(sample.get("fg_pid") or 0)
            fg_proc = str(sample.get("fg_process") or "")
            top_procs = sample.get("top_processes") or []

            self.latest_villains = self.cooling.detect_heat_villains(
                top_procs, fg_pid, fg_proc, cpu_threshold=self.active_profile.bg_cpu_villain_threshold_pct
            )
            if self.latest_villains:
                self.cooling.contain_background_villains(self.latest_villains, self.active_profile)

            self.perf.optimize_foreground_app(
                fg_pid, fg_proc, str(sample.get("fg_category") or "general"),
                failsafe=self.guardrails.failsafe.active,
            )
            self.perf.optimize_ram_pressure(float(sample.get("ram_used_pct") or 0.0), top_procs, fg_pid, self.active_profile)
            self.latest_io_findings = self.perf.analyze_io_bottlenecks(sample)

            self.latest_sample = sample
            self.storage.insert_telemetry(sample)
            self.benchmarks.record_sample(sample)

            if force_health or (now_mono - self.last_health_eval_ts) >= HEALTH_EVAL_INTERVAL_SEC:
                recent = self.storage.get_recent_telemetry(limit=60)
                self.latest_health = self.health_advisor.evaluate(sample, recent, self.telemetry.get_hardware_profile())
                self.storage.save_health_snapshot(self.latest_health)
                self.last_health_eval_ts = now_mono

            return sample

    def approve_action(self, approval_id: int, approve: bool, note: str = "") -> dict[str, Any]:
        item = self.storage.get_approval_by_id(approval_id)
        if not item:
            return {"ok": False, "error": f"Solicitação #{approval_id} não encontrada."}
        if item["status"] != "pending":
            return {"ok": False, "error": f"Solicitação #{approval_id} já resolvida ({item['status']})."}

        if not approve:
            self.storage.resolve_approval(approval_id, "rejected", note or "Recusado pelo usuário")
            self.storage.log_action("hitl", item["action_type"], item["title"], "rejected", note or "Recusado pelo usuário")
            return {"ok": True, "status": "rejected"}

        atype = item["action_type"]
        payload = item.get("payload") or {}
        final_status = "executed"
        exec_msg = "Aprovação registrada."

        if atype == "unlock_hidden_power_knob":
            if not is_admin():
                final_status = "approved_pending_admin"
                exec_msg = "Requer privilégio de Administrador (execute scripts/launch_agent_admin.bat)."
            else:
                ok, out, err = run_command(
                    ["powercfg", "-attributes", POWERCFG_SUB_PROCESSOR, POWERCFG_PERFBOOSTMODE, "-ATTRIB_HIDE"]
                )
                final_status = "executed" if ok else "execution_failed"
                exec_msg = out or err or "Turbo Boost desbloqueado no Painel de Energia."
        elif atype == "terminate_unknown_process":
            pid = int(payload.get("pid") or 0)
            ok, out, err = run_command(["taskkill", "/PID", str(pid)])
            final_status = "executed" if ok else "execution_failed"
            exec_msg = out or err or f"Processo {pid} encerrado."
        elif atype == "tdp_limit":
            final_status = "approved_advisory"
            exec_msg = "Aprovado; com VBS/HVCI ativo o controle é aplicado via Lenovo SmartFan/powercfg."

        self.storage.resolve_approval(approval_id, final_status, exec_msg)
        self.storage.log_action("hitl_approved", atype, item["title"], final_status, exec_msg, item.get("command_preview", ""))
        return {"ok": True, "status": final_status, "message": exec_msg}

    def start_background_loop(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                try:
                    self.step()
                except Exception:
                    log.exception("Erro no ciclo de telemetria do agente")
                self._stop_event.wait(FAST_POLL_INTERVAL_SEC)

        self._thread = threading.Thread(target=_loop, name="ThermalAIAgentLoop", daemon=True)
        self._thread.start()

    def stop_background_loop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5.0)

    def get_full_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ts": utc_now_iso(),
                "is_admin": is_admin(),
                "dry_run": self.guardrails.dry_run,
                "auto_mode": self.auto_mode,
                "machine_label": self._machine_label,
                "active_profile": _serialize_profile(self.active_profile),
                "available_profiles": [_serialize_profile(p) for p in PROFILES.values()],
                "ai_reasoning": self.last_ai_reasoning,
                "failsafe": {
                    "active": self.guardrails.failsafe.active,
                    "threshold_c": FAILSAFE_TEMP_C,
                    "events_count": self.guardrails.failsafe.events_count,
                    "last_reason": self.guardrails.failsafe.last_reason,
                },
                "telemetry": self.latest_sample,
                "history": self.storage.get_recent_telemetry(limit=60),
                "villains": self.latest_villains,
                "io_findings": self.latest_io_findings,
                "undervolt_advisory": self.cooling.get_undervolt_advisory(self.telemetry.get_hardware_profile()),
                "health": self.latest_health,
                "approvals_pending": self.storage.get_approvals(status="pending", limit=20),
                "recent_actions": self.storage.get_recent_actions(limit=25),
                "benchmarks": self.benchmarks.get_comparison_summary(),
                "factory_snapshot": self.storage.get_original_factory_snapshot(),
                "db_security": self.storage.get_security_status(),
            }
