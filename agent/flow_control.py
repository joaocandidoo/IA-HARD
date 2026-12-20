"""Controle de fluxo de energia (powercfg AC/DC) e modos Lenovo SmartFan com histerese."""

from __future__ import annotations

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
from .win32_native import is_admin, run_command, run_powershell

_FAN_MODE_LABELS = {
    LENOVO_FAN_QUIET: "Quiet (Silencioso)",
    LENOVO_FAN_BALANCED: "Balanced (Fluxo Ideal)",
    LENOVO_FAN_PERFORMANCE: "Performance (Alto Fluxo)",
}


class FlowController:
    def __init__(self, storage: AgentStorage, guardrails: SafetyGuardrails) -> None:
        self.storage = storage
        self.guardrails = guardrails
        self._last_applied_state: dict[str, Any] = {}
        self._last_simulated_state: dict[str, Any] = {}
        self._last_fan_change_ts = 0.0
        self._last_fan_target: tuple[int, int, bool] | None = None
        self._fan_hysteresis_cooldown = 15.0

    def apply_power_profile(
        self,
        profile: ThermalProfile,
        on_ac: bool,
        failsafe: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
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

        # Evita reaplicar ou encher o banco com logs repetidos no modo Dry-Run
        if not force:
            if not self.guardrails.dry_run and target_state == self._last_applied_state:
                return {"ok": True, "unchanged": True, "target": target_state}
            if self.guardrails.dry_run and not failsafe and target_state == self._last_simulated_state:
                return {"ok": True, "unchanged": True, "simulated": True, "target": target_state}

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
            title=f"Ajustar energia -> {'FAILSAFE' if failsafe else profile.name}",
            description=f"AC max={max_ac}% (boost={boost_ac}) | Bateria max={max_dc}% (boost={boost_dc}) | {'Tomada AC' if on_ac else 'Bateria'}",
            command_preview=preview,
            payload=target_state,
            risk_level="low",
            human_approved=failsafe,
        )
        if not decision.allowed:
            self._last_simulated_state = target_state
            return {"ok": True, "simulated": True, "reason": decision.blocked_reason, "preview": preview, "target": target_state}

        results = []
        for cmd in commands:
            ok, out, err = run_command(cmd)
            results.append({"cmd": " ".join(cmd), "ok": ok, "msg": err or out})

        any_ok = any(r["ok"] for r in results)
        if any_ok:
            self._last_applied_state = target_state

        self.storage.log_action(
            "live", "flow_control", f"Fluxo de Energia ({'FAILSAFE' if failsafe else profile.name})",
            "applied" if all(r["ok"] for r in results) else "partial",
            f"AC max={max_ac}%, DC max={max_dc}%, Boost AC/DC={boost_ac}/{boost_dc}",
            preview, details={"results": results, "is_admin": is_admin()},
        )
        return {"ok": any_ok, "simulated": False, "results": results, "target": target_state}

    def apply_lenovo_fan_curve(
        self,
        profile: ThermalProfile,
        temp_c: float | None,
        failsafe: bool = False,
    ) -> dict[str, Any]:
        """Seleciona o modo SmartFan Lenovo com histerese para evitar troca brusca de rotação."""
        now = time.monotonic()
        if not failsafe and (now - self._last_fan_change_ts) < self._fan_hysteresis_cooldown:
            return {"ok": True, "skipped": True, "reason": "Histerese de ventoinha ativa"}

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

        target_key = (target_mode, cooling_boost, self.guardrails.dry_run)
        if not failsafe and target_key == self._last_fan_target:
            return {"ok": True, "unchanged": True, "target_mode": target_mode}

        ps_cmd = (
            "$gz = Get-CimInstance -Namespace root\\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction Stop | Select-Object -First 1; "
            f"Invoke-CimMethod -InputObject $gz -MethodName SetSmartFanMode -Arguments @{{Data={target_mode}}} | Out-Null; "
            f"Invoke-CimMethod -InputObject $gz -MethodName SetFanCooling -Arguments @{{Data={cooling_boost}}} | Out-Null"
        )
        label = _FAN_MODE_LABELS.get(target_mode, str(target_mode))

        decision = self.guardrails.validate_action(
            action_type="lenovo_fan_mode",
            title=f"Lenovo SmartFan -> {label}",
            description=f"Temp={temp_c}°C | FanCooling={'MAX (100%)' if cooling_boost else 'Automático EC'}",
            command_preview=ps_cmd,
            payload={"target_mode": target_mode, "cooling_boost": cooling_boost},
            risk_level="low",
            human_approved=failsafe,
            fan_target_pct=100 if cooling_boost else 50,
        )
        if not decision.allowed:
            self._last_fan_target = target_key
            self._last_fan_change_ts = now
            return {"ok": True, "simulated": True, "reason": decision.blocked_reason, "preview": ps_cmd}

        if not is_admin():
            self._last_fan_target = target_key
            self._last_fan_change_ts = now
            return {
                "ok": False,
                "needs_admin": True,
                "reason": "Controle Lenovo WMI exige Administrador (execute scripts/launch_agent_admin.bat).",
                "preview": ps_cmd,
            }

        ok, out, err = run_powershell(ps_cmd, timeout=10)
        msg = err or out or "OK"
        if ok:
            self._last_fan_change_ts = now
            self._last_fan_target = target_key
        self.storage.log_action("live", "fan_control", f"Lenovo SmartFan -> {label}", "applied" if ok else "failed", msg, ps_cmd)
        return {"ok": ok, "simulated": False, "target_mode": target_mode, "cooling_boost": cooling_boost, "msg": msg}

    def propose_tdp_limit_change(self, pl1_watts: int, pl2_watts: int, reason: str) -> dict[str, Any]:
        """Enfileira proposta de TDP (PL1/PL2) na fila de aprovação humana."""
        preview = f"# Limite TDP sugerido: PL1={pl1_watts}W / PL2={pl2_watts}W"
        dec = self.guardrails.validate_action(
            action_type="tdp_limit",
            title=f"Ajustar Limite de TDP (PL1={pl1_watts}W / PL2={pl2_watts}W)",
            description=reason,
            command_preview=preview,
            payload={"pl1_w": pl1_watts, "pl2_w": pl2_watts},
            risk_level="high",
            human_approved=False,
        )
        return {"queued": dec.requires_approval, "approval_id": dec.approval_id, "message": dec.blocked_reason}
