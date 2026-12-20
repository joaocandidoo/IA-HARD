"""
Módulo 2 — Controle de Fluxo Ideal (Energia e Resfriamento).
- Ajusta planos e limites do processador via powercfg adaptados a AC (Tomada) vs DC (Bateria).
- Controla modos de ventoinha/resfriamento Lenovo WMI (LENOVO_GAMEZONE_DATA: SmartFanMode & FanCooling)
  com histerese quando executado com privilégios de Administrador.
"""

from __future__ import annotations

import subprocess
import time
from typing import Any

from .config import (
    LENOVO_FAN_BALANCED,
    LENOVO_FAN_PERFORMANCE,
    LENOVO_FAN_QUIET,
    POWERCFG_PERFBOOSTMODE,
    POWERCFG_PROCTHROTTLEMAX,
    POWERCFG_PROCTHROTTLEMIN,
    POWERCFG_SUB_PROCESSOR,
    ThermalProfile,
)
from .safety_guardrails import SafetyGuardrails
from .storage import AgentStorage
from .win32_native import is_admin


class FlowController:
    def __init__(self, storage: AgentStorage, guardrails: SafetyGuardrails) -> None:
        self.storage = storage
        self.guardrails = guardrails
        self._last_applied_state: dict[str, Any] = {}
        self._last_fan_change_ts = 0.0
        self._fan_hysteresis_cooldown = 15.0

    def _run_cmd(self, args: list[str]) -> tuple[bool, str]:
        try:
            proc = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            return proc.returncode == 0, (proc.stderr.strip() or proc.stdout.strip())
        except Exception as exc:
            return False, str(exc)

    def apply_power_profile(
        self,
        profile: ThermalProfile,
        on_ac: bool,
        failsafe: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        """Aplica limites de energia/CPU (PROCTHROTTLEMAX/MIN + Turbo Boost) com segurança."""
        max_ac = 70 if failsafe else profile.max_proc_ac
        max_dc = 60 if failsafe else profile.max_proc_dc
        min_ac = 5 if failsafe else profile.min_proc_ac
        min_dc = 5 if failsafe else profile.min_proc_dc
        boost_ac = 0 if failsafe else profile.turbo_boost_ac
        boost_dc = 0 if failsafe else profile.turbo_boost_dc

        target_state = {
            "profile": "failsafe" if failsafe else profile.id,
            "max_ac": max_ac,
            "max_dc": max_dc,
            "min_ac": min_ac,
            "min_dc": min_dc,
            "boost_ac": boost_ac,
            "boost_dc": boost_dc,
        }
        if not force and target_state == self._last_applied_state:
            return {"ok": True, "unchanged": True, "target": target_state}

        commands = [
            ["powercfg", "/setacvalueindex", "SCHEME_CURRENT", POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMAX, str(max_ac)],
            ["powercfg", "/setdcvalueindex", "SCHEME_CURRENT", POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMAX, str(max_dc)],
            ["powercfg", "/setacvalueindex", "SCHEME_CURRENT", POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMIN, str(min_ac)],
            ["powercfg", "/setdcvalueindex", "SCHEME_CURRENT", POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMIN, str(min_dc)],
            ["powercfg", "/setacvalueindex", "SCHEME_CURRENT", POWERCFG_SUB_PROCESSOR, POWERCFG_PERFBOOSTMODE, str(boost_ac)],
            ["powercfg", "/setdcvalueindex", "SCHEME_CURRENT", POWERCFG_SUB_PROCESSOR, POWERCFG_PERFBOOSTMODE, str(boost_dc)],
            ["powercfg", "/setactive", "SCHEME_CURRENT"],
        ]
        preview = "\n".join(" ".join(c) for c in commands)

        decision = self.guardrails.validate_action(
            action_type="power_profile_update",
            title=f"Ajustar fluxo de energia -> {'FAILSAFE' if failsafe else profile.name}",
            description=f"AC max={max_ac}% (boost={boost_ac}) | Bateria max={max_dc}% (boost={boost_dc}) | Fonte atual: {'Tomada AC' if on_ac else 'Bateria'}",
            command_preview=preview,
            payload=target_state,
            risk_level="low",
            human_approved=failsafe,  # Failsafe >= 85°C tem prioridade automática conforme guardrail
        )
        if not decision.allowed:
            return {
                "ok": True,
                "simulated": True,
                "reason": decision.blocked_reason,
                "preview": preview,
                "target": target_state,
            }

        results = []
        for cmd in commands:
            ok, msg = self._run_cmd(cmd)
            results.append({"cmd": " ".join(cmd), "ok": ok, "msg": msg})

        any_ok = any(r["ok"] for r in results)
        if any_ok:
            self._last_applied_state = target_state

        self.storage.log_action(
            "live",
            "flow_control",
            f"Fluxo de Energia ({'FAILSAFE' if failsafe else profile.name})",
            "applied" if all(r["ok"] for r in results) else "partial",
            f"AC max={max_ac}%, DC max={max_dc}%, Boost AC/DC={boost_ac}/{boost_dc}",
            preview,
            details={"results": results, "is_admin": is_admin()},
        )
        return {"ok": any_ok, "simulated": False, "results": results, "target": target_state}

    def apply_lenovo_fan_curve(
        self,
        profile: ThermalProfile,
        temp_c: float | None,
        failsafe: bool = False,
    ) -> dict[str, Any]:
        """
        Ajusta o modo de ventoinha Lenovo (SmartFanMode + FanCooling) com histerese
        para evitar acelerações bruscas. Requer privilégio de Administrador.
        """
        now = time.monotonic()
        if not failsafe and (now - self._last_fan_change_ts) < self._fan_hysteresis_cooldown:
            return {"ok": True, "skipped": True, "reason": "Histerese de ventoinha ativa (evitando oscilações bruscas)"}

        # Calcula modo alvo com histerese térmica
        target_mode = profile.lenovo_fan_mode
        cooling_boost = 0
        if failsafe:
            target_mode = LENOVO_FAN_PERFORMANCE
            cooling_boost = 1
        elif temp_c is not None:
            if temp_c >= (profile.target_temp_c + profile.hysteresis_c):
                target_mode = LENOVO_FAN_PERFORMANCE
            elif temp_c <= (profile.target_temp_c - profile.hysteresis_c) and profile.id != "performance":
                target_mode = LENOVO_FAN_QUIET
            else:
                target_mode = profile.lenovo_fan_mode

        mode_labels = {
            LENOVO_FAN_QUIET: "Quiet (Silencioso)",
            LENOVO_FAN_BALANCED: "Balanced (Fluxo Ideal)",
            LENOVO_FAN_PERFORMANCE: "Performance (Alto Fluxo)",
        }
        ps_cmd = (
            "$gz = Get-CimInstance -Namespace root\\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction Stop | Select-Object -First 1; "
            f"Invoke-CimMethod -InputObject $gz -MethodName SetSmartFanMode -Arguments @{{Data={target_mode}}} | Out-Null; "
            f"Invoke-CimMethod -InputObject $gz -MethodName SetFanCooling -Arguments @{{Data={cooling_boost}}} | Out-Null"
        )

        decision = self.guardrails.validate_action(
            action_type="lenovo_fan_mode",
            title=f"Controle Lenovo SmartFan -> {mode_labels.get(target_mode, target_mode)}",
            description=f"Temp={temp_c}°C | FanCooling={'MAX (100%)' if cooling_boost else 'Automático EC'}",
            command_preview=ps_cmd,
            payload={"target_mode": target_mode, "cooling_boost": cooling_boost},
            risk_level="low",
            human_approved=failsafe,
            fan_target_pct=100 if cooling_boost else 50,
        )
        if not decision.allowed:
            return {"ok": True, "simulated": True, "reason": decision.blocked_reason, "preview": ps_cmd}

        if not is_admin():
            return {
                "ok": False,
                "needs_admin": True,
                "reason": "Controle WMI LENOVO_GAMEZONE_DATA exige execução como Administrador (use launch_agent_admin.bat).",
                "preview": ps_cmd,
            }

        ok, msg = self._run_cmd(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd])
        if ok:
            self._last_fan_change_ts = now
        self.storage.log_action(
            "live",
            "fan_control",
            f"Lenovo SmartFan -> {mode_labels.get(target_mode, target_mode)}",
            "applied" if ok else "failed",
            msg or "OK",
            ps_cmd,
        )
        return {"ok": ok, "simulated": False, "target_mode": target_mode, "cooling_boost": cooling_boost, "msg": msg}

    def propose_tdp_limit_change(self, pl1_watts: int, pl2_watts: int, reason: str) -> dict[str, Any]:
        """
        Limites de TDP (PL1/PL2) exigem aprovação humana explícita (Human-in-the-Loop).
        No i5-13420H com VBS/HVCI ativo, o agente verifica bloqueio MSR antes de propor.
        """
        preview = f"# Limite TDP sugerido: PL1={pl1_watts}W / PL2={pl2_watts}W (requer aprovação humana e acesso MSR/EC)"
        dec = self.guardrails.validate_action(
            action_type="tdp_limit",
            title=f"Ajustar Limite de TDP (PL1={pl1_watts}W / PL2={pl2_watts}W)",
            description=reason,
            command_preview=preview,
            payload={"pl1_w": pl1_watts, "pl2_w": pl2_watts},
            risk_level="high",
            human_approved=False,
        )
        return {
            "queued": dec.requires_approval,
            "approval_id": dec.approval_id,
            "message": dec.blocked_reason,
        }
