"""
Módulo 3 — Estratégias para Esquentar Menos:
- Controle automatizado de Turbo Boost (desativar/limitar em tarefas leves).
- Contenção inteligente de processos vilões em segundo plano (prioridade BELOW_NORMAL + E-Cores).
- Diagnóstico assistido de Undervolt (NUNCA aplica voltagens cegamente; analisa travas reais da CPU/BIOS/VBS).
- Proposta com aprovação humana (HITL) para desbloquear visibilidade do Turbo Boost no Painel de Controle.
"""

from __future__ import annotations

from typing import Any

from .config import (
    BACKGROUND_THROTTLE_CANDIDATES,
    POWERCFG_PERFBOOSTMODE,
    POWERCFG_SUB_PROCESSOR,
    PROTECTED_PROCESSES,
    ThermalProfile,
)
from .safety_guardrails import SafetyGuardrails
from .storage import AgentStorage
from .win32_native import (
    BELOW_NORMAL_PRIORITY_CLASS,
    set_process_affinity,
    set_process_priority,
)

# No Intel Core i5-13420H (4 P-Cores com HT = CPUs 0..7; 4 E-Cores = CPUs 8..11):
# Máscara 0x0F00 (bits 8, 9, 10, 11) direciona processos de fundo para os E-Cores de baixo consumo!
ECORE_AFFINITY_MASK_13420H = 0x0F00


class CoolingStrategies:
    def __init__(self, storage: AgentStorage, guardrails: SafetyGuardrails) -> None:
        self.storage = storage
        self.guardrails = guardrails
        self._throttled_pids: set[int] = set()

    def detect_heat_villains(
        self,
        top_processes: list[dict[str, Any]],
        fg_pid: int,
        fg_process: str,
        cpu_threshold: float = 10.0,
    ) -> list[dict[str, Any]]:
        """Identifica processos em segundo plano gerando calor sem estarem em foco."""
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
                            "Reduzir prioridade para BELOW_NORMAL e confinar aos E-Cores (eficiência)"
                            if is_known_bg
                            else "Processo desconhecido consumindo CPU em segundo plano — sugerir redução de prioridade ou aprovação humana"
                        ),
                    }
                )
        return villains

    def contain_background_villains(
        self,
        villains: list[dict[str, Any]],
        profile: ThermalProfile,
    ) -> list[dict[str, Any]]:
        """Reduz prioridade e move vilões conhecidos de segundo plano para os E-Cores (sem matar nada!)."""
        actions = []
        for v in villains[:4]:
            pid = v["pid"]
            name = v["name"]
            if pid in self._throttled_pids:
                continue

            if not v["known_background_app"] and v["cpu_pct"] >= 35.0:
                # Processo desconhecido com consumo muito alto -> apenas sugere/enfileira HITL, nunca encerra sozinho
                dec = self.guardrails.validate_action(
                    action_type="terminate_unknown_process",
                    title=f"Avaliar processo desconhecido '{name}' (PID {pid} — {v['cpu_pct']}% CPU)",
                    description=(
                        f"O processo '{name}' em segundo plano está consumindo {v['cpu_pct']}% da CPU e {v['ram_mb']} MB de RAM, "
                        "elevando a temperatura do notebook. Por segurança, exige sua aprovação antes de qualquer ação drástica."
                    ),
                    command_preview=f"Stop-Process -Id {pid} -Confirm  # Ou reduzir prioridade manualmente",
                    payload={"pid": pid, "name": name, "cpu_pct": v["cpu_pct"]},
                    risk_level="medium",
                    target_process=name,
                )
                actions.append({"pid": pid, "name": name, "status": "queued_for_approval", "approval_id": dec.approval_id})
                continue

            cmd_preview = f"SetPriorityClass(PID={pid}, BELOW_NORMAL) + SetProcessAffinityMask(PID={pid}, E-Cores 0x0F00)"
            dec = self.guardrails.validate_action(
                action_type="background_process_throttle",
                title=f"Conter processo de fundo '{name}' (PID {pid})",
                description=f"Consumindo {v['cpu_pct']}% CPU em background no {profile.name}. Movendo para E-Cores com prioridade reduzida.",
                command_preview=cmd_preview,
                payload=v,
                risk_level="low",
                target_process=name,
            )
            if not dec.allowed:
                actions.append({"pid": pid, "name": name, "status": "simulated", "preview": cmd_preview})
                continue

            ok_p, msg_p = set_process_priority(pid, BELOW_NORMAL_PRIORITY_CLASS)
            ok_a, msg_a = set_process_affinity(pid, ECORE_AFFINITY_MASK_13420H)
            if ok_p or ok_a:
                self._throttled_pids.add(pid)
            self.storage.log_action(
                "live",
                "cooling_strategy",
                f"Contenção de vilão '{name}' (PID {pid})",
                "applied" if (ok_p or ok_a) else "failed",
                f"Prioridade: {msg_p} | Afinidade E-Cores: {msg_a}",
                cmd_preview,
            )
            actions.append({"pid": pid, "name": name, "status": "applied" if (ok_p or ok_a) else "failed"})
        return actions

    def request_unlock_turbo_boost_ui(self) -> dict[str, Any]:
        """
        Propõe (via Human-in-the-Loop, pois envolve registro do sistema) exibir a opção
        'Modo de aumento de desempenho do processador' nas Opções de Energia do Windows.
        """
        cmd = f"powercfg -attributes {POWERCFG_SUB_PROCESSOR} {POWERCFG_PERFBOOSTMODE} -ATTRIB_HIDE"
        dec = self.guardrails.validate_action(
            action_type="unlock_hidden_power_knob",
            title="Desbloquear controle de Turbo Boost no Painel de Energia (Registro)",
            description=(
                "No Windows 11 com Modern Standby (S0ix), o controle de Turbo Boost (PERFBOOSTMODE) vem oculto. "
                "Este comando seguro remove apenas a flag ATTRIB_HIDE no registro de energia."
            ),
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
        """Diagnóstico assistido de Undervolt — 100% informativo e seguro."""
        locks = diagnostics.get("security_and_locks") or {}
        cpu_name = locks.get("cpu_name") or "13th Gen Intel Core i5-13420H"
        supported = bool(locks.get("undervolt_software_supported", False))
        vbs = bool(locks.get("vbs_running", True))

        return {
            "cpu": cpu_name,
            "undervolt_available": supported,
            "vbs_hvci_active": vbs,
            "auto_apply_allowed": False,  # Regra absoluta: nunca aplicar voltagem automaticamente
            "status_badge": "BLOQUEADO POR FIRMWARE/VBS" if not supported else "REQUER VALIDAÇÃO MANUAL",
            "explanation": (
                f"O processador {cpu_name} (Intel 13ª Ger. Série H) possui bloqueio de fábrica contra undervolt via "
                "software (Plundervolt / OC Lock na BIOS QDCN32WW), e o Isolamento de Núcleo (VBS/HVCI) do Windows 11 "
                "também protege os registradores MSR. Por segurança, o agente NÃO tenta alterar voltagens."
            ),
            "effective_alternatives_active": [
                "Desativar Turbo Boost em tarefas leves (PERFBOOSTMODE = 0) reduz picos térmicos em 10 °C a 18 °C.",
                "Limitar Estado Máximo do Processador (PROCTHROTTLEMAX 80–90%) mantém clocks eficientes sem picos de 45 W.",
                "Confinar processos em segundo plano aos 4 E-Cores (CPUs lógicas 8–11) economiza energia e calor.",
                "Usar Lenovo SmartFan (Quiet / Balanced) via WMI oficial quando elevado como Administrador.",
            ],
        }
