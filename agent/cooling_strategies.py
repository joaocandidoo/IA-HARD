"""Redução de calor: detecção/contenção de processos de fundo e diagnóstico de undervolt."""

from __future__ import annotations

import time
from typing import Any

from .config import (
    BACKGROUND_THROTTLE_CANDIDATES,
    ECORE_AFFINITY_MASK,
    POWERCFG_PERFBOOSTMODE,
    POWERCFG_SUB_PROCESSOR,
    PROTECTED_PROCESSES,
    ThermalProfile,
)
from .safety_guardrails import SafetyGuardrails
from .storage import AgentStorage
from .win32_native import BELOW_NORMAL_PRIORITY_CLASS, set_process_affinity, set_process_priority

_THROTTLE_CACHE_TTL_SEC = 300.0


class CoolingStrategies:
    def __init__(self, storage: AgentStorage, guardrails: SafetyGuardrails) -> None:
        self.storage = storage
        self.guardrails = guardrails
        # Guarda (nome_processo, timestamp) por PID para evitar reuso de PID e spam de log
        self._handled_pids: dict[int, tuple[str, float]] = {}

    def _is_recently_handled(self, pid: int, name: str, now: float) -> bool:
        self._handled_pids = {k: v for k, v in self._handled_pids.items() if (now - v[1]) < _THROTTLE_CACHE_TTL_SEC}
        entry = self._handled_pids.get(pid)
        return entry is not None and entry[0] == name.lower()

    def detect_heat_villains(
        self,
        top_processes: list[dict[str, Any]],
        fg_pid: int,
        fg_process: str,
        cpu_threshold: float = 10.0,
    ) -> list[dict[str, Any]]:
        villains = []
        fg_low = (fg_process or "").strip().lower()
        for p in top_processes:
            pid = int(p.get("pid") or 0)
            name = str(p.get("name") or "")
            low = name.lower()
            cpu = float(p.get("cpu_pct") or 0.0)
            ram = float(p.get("ram_mb") or 0.0)

            if pid <= 4 or pid == fg_pid or low == fg_low or low in PROTECTED_PROCESSES:
                continue

            is_known_bg = low in BACKGROUND_THROTTLE_CANDIDATES
            if cpu >= cpu_threshold or (is_known_bg and cpu >= max(4.0, cpu_threshold * 0.5)):
                villains.append(
                    {
                        "pid": pid,
                        "name": name,
                        "cpu_pct": cpu,
                        "ram_mb": ram,
                        "known_background_app": is_known_bg,
                        "recommendation": (
                            "Reduzir prioridade (BELOW_NORMAL) e mover para os E-Cores"
                            if is_known_bg
                            else "Processo desconhecido consumindo CPU em segundo plano"
                        ),
                    }
                )
        return villains

    def contain_background_villains(
        self,
        villains: list[dict[str, Any]],
        profile: ThermalProfile,
    ) -> list[dict[str, Any]]:
        """Diminui prioridade e confina processos de fundo aos E-Cores sem encerrá-los."""
        now = time.monotonic()
        actions = []
        for v in villains[:4]:
            pid, name = int(v["pid"]), str(v["name"])
            if self._is_recently_handled(pid, name, now):
                continue

            if not v["known_background_app"] and v["cpu_pct"] >= 35.0:
                dec = self.guardrails.validate_action(
                    action_type="terminate_unknown_process",
                    title=f"Avaliar processo desconhecido '{name}' (PID {pid} — {v['cpu_pct']}% CPU)",
                    description=(
                        f"'{name}' em segundo plano está consumindo {v['cpu_pct']}% de CPU e {v['ram_mb']} MB de RAM. "
                        "Aguarda sua aprovação antes de encerrar."
                    ),
                    command_preview=f"taskkill /PID {pid}",
                    payload={"pid": pid, "name": name, "cpu_pct": v["cpu_pct"]},
                    risk_level="medium",
                    target_process=name,
                )
                self._handled_pids[pid] = (name.lower(), now)
                actions.append({"pid": pid, "name": name, "status": "queued_for_approval", "approval_id": dec.approval_id})
                continue

            cmd_preview = f"SetPriorityClass(PID={pid}, BELOW_NORMAL) + Affinity(E-Cores 0x{ECORE_AFFINITY_MASK:04X})"
            dec = self.guardrails.validate_action(
                action_type="background_process_throttle",
                title=f"Conter processo de fundo '{name}' (PID {pid})",
                description=f"{v['cpu_pct']}% CPU em segundo plano no {profile.name}. Movendo para E-Cores.",
                command_preview=cmd_preview,
                payload=v,
                risk_level="low",
                target_process=name,
            )
            self._handled_pids[pid] = (name.lower(), now)
            if not dec.allowed:
                actions.append({"pid": pid, "name": name, "status": "simulated", "preview": cmd_preview})
                continue

            ok_p, msg_p = set_process_priority(pid, BELOW_NORMAL_PRIORITY_CLASS)
            ok_a, msg_a = set_process_affinity(pid, ECORE_AFFINITY_MASK)
            status = "applied" if (ok_p or ok_a) else "failed"
            self.storage.log_action(
                "live", "cooling_strategy", f"Contenção '{name}' (PID {pid})",
                status, f"Prioridade: {msg_p} | E-Cores: {msg_a}", cmd_preview,
            )
            actions.append({"pid": pid, "name": name, "status": status})
        return actions

    def request_unlock_turbo_boost_ui(self) -> dict[str, Any]:
        """Enfileira pedido (HITL) para desocultar o seletor de Turbo Boost no Windows."""
        cmd = f"powercfg -attributes {POWERCFG_SUB_PROCESSOR} {POWERCFG_PERFBOOSTMODE} -ATTRIB_HIDE"
        dec = self.guardrails.validate_action(
            action_type="unlock_hidden_power_knob",
            title="Desbloquear controle de Turbo Boost no Painel de Energia (Registro)",
            description="Remove apenas a flag ATTRIB_HIDE do ajuste PERFBOOSTMODE no Windows 11 S0ix.",
            command_preview=cmd,
            payload={"command": cmd},
            risk_level="medium",
        )
        return {
            "requires_approval": dec.requires_approval,
            "approval_id": dec.approval_id,
            "message": dec.blocked_reason,
            "command_preview": cmd,
        }

    def get_undervolt_advisory(self, diagnostics: dict[str, Any]) -> dict[str, Any]:
        locks = diagnostics.get("security_and_locks") or {}
        cpu_name = locks.get("cpu_name") or "CPU não identificada"
        supported = bool(locks.get("undervolt_software_supported", False))
        vbs = bool(locks.get("vbs_running", False))

        if not supported:
            explanation = (
                f"{cpu_name} tem bloqueio de voltagem no firmware (Plundervolt/OC Lock)"
                + (" e VBS/HVCI está ativo no Windows." if vbs else ".")
                + " O agente não altera voltagens automaticamente."
            )
        else:
            explanation = "Nenhum bloqueio evidente detectado; alterações de voltagem continuam exigindo validação manual."

        return {
            "cpu": cpu_name,
            "undervolt_available": supported,
            "vbs_hvci_active": vbs,
            "auto_apply_allowed": False,
            "status_badge": "BLOQUEADO POR FIRMWARE/VBS" if not supported else "REQUER VALIDAÇÃO MANUAL",
            "explanation": explanation,
            "effective_alternatives_active": [
                "Desativar Turbo Boost em tarefas leves (PERFBOOSTMODE = 0).",
                "Limitar PROCTHROTTLEMAX (80–90%) fora de carga pesada.",
                "Confinar processos de fundo aos E-Cores (0x0F00).",
                "Usar Lenovo SmartFan via WMI quando executado como Administrador.",
            ],
        }
