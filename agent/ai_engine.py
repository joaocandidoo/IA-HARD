"""
Motor de IA Adaptativo Central (Thermal & Performance AI Agent).
Molda continuamente perfis de energia, fluxo de ar, contenção de processos e
otimização de RAM conforme o sistema está sendo usado em tempo real, obedecendo
estritamente a todos os Guardrails de Segurança.
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

from .benchmark_logger import BenchmarkLogger
from .config import (
    FAST_POLL_INTERVAL_SEC,
    HEALTH_EVAL_INTERVAL_SEC,
    PROFILES,
    PROFILE_SWITCH_COOLDOWN_SEC,
    ThermalProfile,
)
from .cooling_strategies import CoolingStrategies
from .flow_control import FlowController
from .health_advisor import HardwareHealthAdvisor
from .performance_optimizer import PerformanceOptimizer
from .safety_guardrails import SafetyGuardrails
from .storage import AgentStorage
from .telemetry import TelemetryCollector
from .win32_native import is_admin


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

        # Coleta inicial imediata para popular estado e saúde
        self.step(force_deep=True, force_health=True)

        # Garante ao menos um baseline inicial registrado para comparativo Antes vs Depois
        if not self.storage.get_benchmark_sessions(limit=1) and self.latest_sample:
            self.storage.save_benchmark_session(
                {
                    "ts_start": self.latest_sample["ts"],
                    "ts_end": self.latest_sample["ts"],
                    "phase": "baseline",
                    "profile_id": "balanced",
                    "sample_count": 1,
                    "avg_temp_c": self.latest_sample.get("temp_c"),
                    "max_temp_c": self.latest_sample.get("temp_c"),
                    "avg_cpu_pct": self.latest_sample.get("cpu_pct"),
                    "avg_cpu_freq_mhz": self.latest_sample.get("cpu_freq_mhz"),
                    "avg_ram_pct": self.latest_sample.get("ram_used_pct"),
                    "throttle_events": 1 if int(self.latest_sample.get("throttle_reasons") or 0) > 0 else 0,
                    "notes": "Baseline inicial automático (estado original antes de otimizações ativas)",
                }
            )

    @property
    def active_profile(self) -> ThermalProfile:
        return PROFILES[self.active_profile_id]

    def set_dry_run(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.guardrails.dry_run = bool(enabled)
            self.storage.log_action(
                "system",
                "mode_change",
                f"Modo Simulação (Dry-Run) -> {'ATIVADO' if enabled else 'DESATIVADO (Ativo)'}",
                "applied",
                "Alterado pelo usuário",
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
                f"Perfil '{PROFILES[profile_id].name}' selecionado manualmente pelo usuário."
                if manual
                else f"Motor IA selecionou '{PROFILES[profile_id].name}'."
            )
            on_ac = bool(self.latest_sample.get("on_ac", True))
            res_pwr = self.flow.apply_power_profile(
                self.active_profile, on_ac=on_ac, failsafe=self.guardrails.failsafe.active, force=True
            )
            res_fan = self.flow.apply_lenovo_fan_curve(
                self.active_profile, self.latest_sample.get("temp_c"), failsafe=self.guardrails.failsafe.active
            )
            return {"ok": True, "profile": profile_id, "auto_mode": self.auto_mode, "power": res_pwr, "fan": res_fan}

    def set_auto_mode(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.auto_mode = bool(enabled)
            self.last_ai_reasoning = (
                "Modo IA Adaptativo ATIVADO: moldando energia, ventoinhas e processos conforme uso real."
                if enabled
                else f"Modo Manual fixo em '{self.active_profile.name}'."
            )
            return {"ok": True, "auto_mode": self.auto_mode}

    def _decide_adaptive_profile(self, sample: dict[str, Any]) -> tuple[str, str]:
        """
        Motor de decisão contextual:
        Combina app em foco + fonte de energia (AC vs Bateria) + tendência térmica + carga de CPU/GPU.
        """
        on_ac = bool(sample.get("on_ac", True))
        bat_pct = sample.get("battery_pct")
        fg_cat = str(sample.get("fg_category") or "general")
        fg_proc = str(sample.get("fg_process") or "desktop")
        temp_c = sample.get("temp_c")
        avg_cpu = sum(self._cpu_window) / len(self._cpu_window) if self._cpu_window else float(sample.get("cpu_pct") or 0.0)
        avg_temp = sum(self._temp_window) / len(self._temp_window) if self._temp_window else (float(temp_c) if temp_c is not None else 45.0)

        # Regra 1: Na bateria com carga baixa ou tarefa leve -> Modo Frio/Silencioso
        if not on_ac:
            if (bat_pct is not None and bat_pct <= 35) or fg_cat in {"light_productivity", "general"}:
                return (
                    "quiet",
                    f"Na bateria ({bat_pct}%) com '{fg_proc}' ({fg_cat}) — priorizando autonomia e temperatura baixa.",
                )
            return (
                "balanced",
                f"Na bateria ({bat_pct}%) com carga moderada/ativa ('{fg_proc}') — mantendo equilíbrio térmico.",
            )

        # Regra 2: Na tomada (AC) com Jogo ou Renderização Pesada -> Desempenho (se temperatura permitir)
        if fg_cat in {"gaming", "heavy_creative"}:
            if avg_temp >= 80.0:
                return (
                    "balanced",
                    f"'{fg_proc}' ({fg_cat}) ativo, mas temperatura média alta ({avg_temp:.1f} °C) — segurando em Equilibrado para evitar throttling.",
                )
            return (
                "performance",
                f"Tomada AC + '{fg_proc}' ({fg_cat}) em primeiro plano com margem térmica ({avg_temp:.1f} °C) — liberando Desempenho Máximo controlado.",
            )

        # Regra 3: IDE / Desenvolvimento -> Equilibrado (ou Desempenho sob compilação pesada)
        if fg_cat == "dev_ide":
            if avg_cpu >= 55.0 and avg_temp < 76.0:
                return (
                    "performance",
                    f"Carga intensa em IDE/Dev ('{fg_proc}', CPU média {avg_cpu:.0f}%) — acelerando compilação/build com segurança.",
                )
            return (
                "balanced",
                f"Ambiente de desenvolvimento ('{fg_proc}') — Fluxo Ideal (Equilibrado) com Turbo eficiente.",
            )

        # Regra 4: Tarefas leves ou ocioso -> Frio/Silencioso para reduzir aquecimento e ruído
        if avg_cpu < 18.0 and float(sample.get("gpu_pct") or 0.0) < 20.0:
            return (
                "quiet",
                f"Uso leve/ocioso ('{fg_proc}', CPU média {avg_cpu:.0f}%, Temp {avg_temp:.1f} °C) — Modo Frio/Silencioso para máxima vida útil.",
            )

        return (
            "balanced",
            f"Uso misto ('{fg_proc}', CPU {avg_cpu:.0f}%, Temp {avg_temp:.1f} °C) — mantendo Modo Equilibrado (Fluxo Ideal).",
        )

    def step(self, force_deep: bool = False, force_health: bool = False) -> dict[str, Any]:
        with self._lock:
            sample = self.telemetry.collect(
                active_profile=self.active_profile_id,
                failsafe_active=self.guardrails.failsafe.active,
                force_deep=force_deep,
            )

            if sample.get("temp_c") is not None:
                self._temp_window.append(float(sample["temp_c"]))
            if sample.get("cpu_pct") is not None:
                self._cpu_window.append(float(sample["cpu_pct"]))

            # 1. Failsafe Térmico >= 85°C (Prioridade absoluta!)
            fs_changed, fs_msg = self.guardrails.evaluate_failsafe(
                sample.get("temp_c"), int(sample.get("throttle_reasons") or 0)
            )
            sample["failsafe_active"] = self.guardrails.failsafe.active
            if fs_changed:
                self.last_ai_reasoning = fs_msg
                self.storage.log_action(
                    "failsafe",
                    "thermal_failsafe",
                    "Evento de Failsafe Térmico",
                    "triggered" if self.guardrails.failsafe.active else "released",
                    fs_msg,
                )

            # 2. Decisão Adaptativa do Perfil (com histerese/cooldown)
            now_mono = time.monotonic()
            if self.guardrails.failsafe.active:
                self.flow.apply_power_profile(self.active_profile, on_ac=bool(sample.get("on_ac", True)), failsafe=True)
                self.flow.apply_lenovo_fan_curve(self.active_profile, sample.get("temp_c"), failsafe=True)
            else:
                if self.auto_mode:
                    desired_id, reason = self._decide_adaptive_profile(sample)
                    if desired_id != self.active_profile_id:
                        if (now_mono - self.last_profile_switch_ts) >= PROFILE_SWITCH_COOLDOWN_SEC:
                            self.active_profile_id = desired_id
                            self.last_profile_switch_ts = now_mono
                            self.last_ai_reasoning = reason
                    else:
                        self.last_ai_reasoning = reason

                sample["active_profile"] = self.active_profile_id
                self.flow.apply_power_profile(self.active_profile, on_ac=bool(sample.get("on_ac", True)), failsafe=False)
                self.flow.apply_lenovo_fan_curve(self.active_profile, sample.get("temp_c"), failsafe=False)

            # 3. Estratégias para Esquentar Menos (detecção + contenção de vilões em segundo plano)
            self.latest_villains = self.cooling.detect_heat_villains(
                sample.get("top_processes") or [],
                int(sample.get("fg_pid") or 0),
                str(sample.get("fg_process") or ""),
                cpu_threshold=self.active_profile.bg_cpu_villain_threshold_pct,
            )
            if self.latest_villains:
                self.cooling.contain_background_villains(self.latest_villains, self.active_profile)

            # 4. Otimização de Desempenho (primeiro plano + alívio de RAM 8 GB + análise de I/O)
            self.perf.optimize_foreground_app(
                int(sample.get("fg_pid") or 0),
                str(sample.get("fg_process") or ""),
                str(sample.get("fg_category") or "general"),
                self.active_profile,
                failsafe=self.guardrails.failsafe.active,
            )
            self.perf.optimize_ram_pressure(
                float(sample.get("ram_used_pct") or 0.0),
                sample.get("top_processes") or [],
                int(sample.get("fg_pid") or 0),
                self.active_profile,
            )
            self.latest_io_findings = self.perf.analyze_io_bottlenecks(sample)

            # 5. Persiste telemetria + benchmark ativo
            self.latest_sample = sample
            self.storage.insert_telemetry(sample)
            self.benchmarks.record_sample(sample)

            # 6. Avaliação Preditiva de Saúde e Limite de Peças
            if force_health or (now_mono - self.last_health_eval_ts) >= HEALTH_EVAL_INTERVAL_SEC:
                recent = self.storage.get_recent_telemetry(limit=60)
                self.latest_health = self.health_advisor.evaluate(
                    sample, recent, self.telemetry.get_hardware_profile()
                )
                self.storage.save_health_snapshot(self.latest_health)
                self.last_health_eval_ts = now_mono

            return sample

    def approve_action(self, approval_id: int, approve: bool, note: str = "") -> dict[str, Any]:
        """Resolve item da fila de Aprovação Humana (Human-in-the-Loop)."""
        item = self.storage.get_approval_by_id(approval_id)
        if not item:
            return {"ok": False, "error": f"Solicitação #{approval_id} não encontrada."}
        if item["status"] != "pending":
            return {"ok": False, "error": f"Solicitação #{approval_id} já foi resolvida ({item['status']})."}

        if not approve:
            self.storage.resolve_approval(approval_id, "rejected", note or "Recusado pelo usuário")
            self.storage.log_action("hitl", item["action_type"], item["title"], "rejected", note or "Recusado pelo usuário")
            return {"ok": True, "status": "rejected"}

        # Execução aprovada explicitamente pelo usuário
        atype = item["action_type"]
        payload = item.get("payload") or {}
        exec_ok = False
        exec_msg = ""

        if atype == "unlock_hidden_power_knob":
            cmd = str(payload.get("command") or "")
            if not is_admin():
                exec_msg = "Requer privilégio de Administrador (reinicie via launch_agent_admin.bat)."
            else:
                p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=10)
                exec_ok = p.returncode == 0
                exec_msg = p.stdout.strip() or p.stderr.strip() or "Turbo Boost desbloqueado no Painel de Energia."
        elif atype == "terminate_unknown_process":
            pid = int(payload.get("pid") or 0)
            p = subprocess.run(["taskkill", "/PID", str(pid)], capture_output=True, text=True, timeout=10)
            exec_ok = p.returncode == 0
            exec_msg = p.stdout.strip() or p.stderr.strip()
        elif atype == "tdp_limit":
            exec_ok = False
            exec_msg = "Aprovado e registrado; no i5-13420H com VBS/HVCI ativo, o limite de potência é aplicado via Lenovo SmartFan/powercfg seguro."
        else:
            exec_ok = True
            exec_msg = "Aprovação registrada."

        final_status = "executed" if exec_ok else "approved_pending_admin"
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
                    pass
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
                "ts": datetime.now(timezone.utc).isoformat(),
                "is_admin": is_admin(),
                "dry_run": self.guardrails.dry_run,
                "auto_mode": self.auto_mode,
                "active_profile": {
                    "id": self.active_profile.id,
                    "name": self.active_profile.name,
                    "description": self.active_profile.description,
                    "max_proc_ac": self.active_profile.max_proc_ac,
                    "max_proc_dc": self.active_profile.max_proc_dc,
                    "target_temp_c": self.active_profile.target_temp_c,
                },
                "available_profiles": [
                    {
                        "id": p.id,
                        "name": p.name,
                        "description": p.description,
                        "max_proc_ac": p.max_proc_ac,
                        "max_proc_dc": p.max_proc_dc,
                        "target_temp_c": p.target_temp_c,
                    }
                    for p in PROFILES.values()
                ],
                "ai_reasoning": self.last_ai_reasoning,
                "failsafe": {
                    "active": self.guardrails.failsafe.active,
                    "threshold_c": 85.0,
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
                "hardware_summary": self.telemetry.get_hardware_profile().get("hardware", {}),
                "db_security": self.storage.get_security_status(),
            }
