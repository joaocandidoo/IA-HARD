"""Guardrails de segurança: failsafe térmico, modo dry-run, aprovação humana e restauração."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

from .config import (
    FAILSAFE_EXTREME_TEMP_C,
    FAILSAFE_RELEASE_SECONDS,
    FAILSAFE_RELEASE_TEMP_C,
    FAILSAFE_SUSTAINED_SECONDS,
    FAILSAFE_TEMP_C,
    POWERCFG_PERFBOOSTMODE,
    POWERCFG_PROCTHROTTLEMAX,
    POWERCFG_PROCTHROTTLEMIN,
    POWERCFG_SUB_PROCESSOR,
    PROTECTED_PROCESSES,
)
from .storage import AgentStorage
from .win32_native import is_admin, run_command, run_powershell

HARD_FORBIDDEN_ACTIONS = frozenset(
    {
        "disable_fans",
        "zero_fan_speed",
        "disable_thermal_protection",
        "disable_prochot",
        "blind_undervolt",
    }
)

HITL_REQUIRED_TYPES = frozenset(
    {
        "registry_edit",
        "voltage_change",
        "tdp_limit",
        "terminate_unknown_process",
        "unlock_hidden_power_knob",
    }
)


@dataclass
class GuardrailDecision:
    allowed: bool
    requires_approval: bool = False
    blocked_reason: str = ""
    approval_id: int | None = None
    dry_run_preview: str = ""


@dataclass
class ThermalFailsafeState:
    active: bool = False
    hot_since: float | None = None
    cool_since: float | None = None
    trigger_temp_c: float | None = None
    events_count: int = 0
    last_reason: str = ""


class SafetyGuardrails:
    def __init__(self, storage: AgentStorage, dry_run: bool = True) -> None:
        self.storage = storage
        self.dry_run = dry_run
        self.failsafe = ThermalFailsafeState()
        self._ensure_factory_snapshot()

    def capture_current_system_state(self) -> dict[str, Any]:
        """Lê plano de energia e limites atuais do processador para permitir restauração exata."""
        _, active_raw, _ = run_command(["powercfg", "/getactivescheme"])
        guid_match = re.search(r"([0-9a-fA-F-]{36})", active_raw)
        active_guid = guid_match.group(1) if guid_match else "SCHEME_BALANCED"

        _, proc_query, _ = run_command(["powercfg", "/query", "SCHEME_CURRENT", POWERCFG_SUB_PROCESSOR])

        def parse_setting(guid: str) -> dict[str, int | None]:
            idx = proc_query.lower().find(guid.lower())
            if idx == -1:
                return {"ac": None, "dc": None}
            # Os dois últimos hex do bloco retornado pelo powercfg correspondem a AC e DC
            hexes = re.findall(r"0x([0-9a-fA-F]{8})", proc_query[idx : idx + 700])
            if len(hexes) >= 2:
                return {"ac": int(hexes[-2], 16), "dc": int(hexes[-1], 16)}
            return {"ac": None, "dc": None}

        return {
            "active_scheme_guid": active_guid,
            "active_scheme_raw": active_raw,
            "procthrottlemin": parse_setting(POWERCFG_PROCTHROTTLEMIN),
            "procthrottlemax": parse_setting(POWERCFG_PROCTHROTTLEMAX),
            "perfboostmode": parse_setting(POWERCFG_PERFBOOSTMODE),
            "lenovo_fan_mode": 2,
            "is_admin_when_captured": is_admin(),
        }

    def _ensure_factory_snapshot(self) -> None:
        if self.storage.get_original_factory_snapshot() is None:
            self.storage.save_factory_snapshot(self.capture_current_system_state(), is_original=True)

    def _trigger_failsafe(self, temp_c: float, reason: str) -> tuple[bool, str]:
        self.failsafe.active = True
        self.failsafe.trigger_temp_c = temp_c
        self.failsafe.events_count += 1
        self.failsafe.cool_since = None
        self.failsafe.last_reason = reason
        return True, reason

    def evaluate_failsafe(self, temp_c: float | None, throttle_reasons: int = 0) -> tuple[bool, str]:
        """Dispara failsafe acima de 85 °C sustentado (12s) ou 92 °C imediato; só libera <= 74 °C."""
        if temp_c is None:
            return False, ""

        now = time.monotonic()
        if not self.failsafe.active:
            if temp_c >= FAILSAFE_EXTREME_TEMP_C:
                return self._trigger_failsafe(
                    temp_c, f"FAILSAFE IMEDIATO: temperatura atingiu {temp_c:.1f} °C (>= {FAILSAFE_EXTREME_TEMP_C:.0f} °C)."
                )
            if temp_c >= FAILSAFE_TEMP_C:
                if self.failsafe.hot_since is None:
                    self.failsafe.hot_since = now
                elif (now - self.failsafe.hot_since) >= FAILSAFE_SUSTAINED_SECONDS:
                    extra = f" (throttling={throttle_reasons})" if throttle_reasons else ""
                    return self._trigger_failsafe(
                        temp_c, f"FAILSAFE TÉRMICO ATIVADO: {temp_c:.1f} °C por >= {FAILSAFE_SUSTAINED_SECONDS:.0f}s{extra}."
                    )
            else:
                self.failsafe.hot_since = None
            return False, ""

        if temp_c <= FAILSAFE_RELEASE_TEMP_C and throttle_reasons == 0:
            if self.failsafe.cool_since is None:
                self.failsafe.cool_since = now
            elif (now - self.failsafe.cool_since) >= FAILSAFE_RELEASE_SECONDS:
                self.failsafe.active = False
                self.failsafe.hot_since = None
                self.failsafe.cool_since = None
                self.failsafe.last_reason = f"Failsafe encerrado: temperatura estabilizou em {temp_c:.1f} °C."
                return True, self.failsafe.last_reason
        else:
            self.failsafe.cool_since = None

        return False, ""

    def validate_action(
        self,
        action_type: str,
        title: str,
        description: str,
        command_preview: str,
        payload: dict[str, Any] | None = None,
        risk_level: str = "low",
        human_approved: bool = False,
        target_process: str | None = None,
        fan_target_pct: int | None = None,
    ) -> GuardrailDecision:
        payload = payload or {}

        if action_type in HARD_FORBIDDEN_ACTIONS:
            reason = f"BLOQUEIO DE SEGURANÇA: ação '{action_type}' é proibida."
            self.storage.log_action("blocked", "guardrail", title, "blocked", reason, command_preview)
            return GuardrailDecision(allowed=False, blocked_reason=reason)

        if fan_target_pct is not None and fan_target_pct <= 0:
            reason = "BLOQUEIO DE SEGURANÇA: proibido zerar ventoinhas (0%)."
            self.storage.log_action("blocked", "guardrail", title, "blocked", reason, command_preview)
            return GuardrailDecision(allowed=False, blocked_reason=reason)

        if target_process and target_process.strip().lower() in PROTECTED_PROCESSES:
            reason = f"BLOQUEIO DE SEGURANÇA: processo crítico '{target_process}' é protegido."
            self.storage.log_action("blocked", "guardrail", title, "blocked", reason, command_preview)
            return GuardrailDecision(allowed=False, blocked_reason=reason)

        if action_type in HITL_REQUIRED_TYPES and not human_approved:
            approval_id = self.storage.enqueue_approval(
                risk_level=risk_level or "high",
                action_type=action_type,
                title=title,
                description=description,
                command_preview=command_preview,
                payload=payload,
            )
            self.storage.log_action(
                "awaiting_approval", action_type, title, "pending_human_approval",
                description, command_preview, details={"approval_id": approval_id},
            )
            return GuardrailDecision(
                allowed=False,
                requires_approval=True,
                approval_id=approval_id,
                blocked_reason=f"Ação '{title}' aguarda sua aprovação explícita (ID #{approval_id}).",
                dry_run_preview=command_preview,
            )

        if self.dry_run and not human_approved:
            self.storage.log_action("dry_run", action_type, title, "simulated", description, command_preview, details=payload)
            return GuardrailDecision(
                allowed=False,
                requires_approval=False,
                blocked_reason="Modo Simulação (Dry-Run) ativo — nenhuma alteração aplicada.",
                dry_run_preview=command_preview,
            )

        return GuardrailDecision(allowed=True, dry_run_preview=command_preview)

    def restore_factory_defaults(self, execute: bool | None = None) -> dict[str, Any]:
        """Reaplica os valores salvos no primeiro snapshot do sistema."""
        orig = self.storage.get_original_factory_snapshot()
        if not orig:
            return {"ok": False, "error": "Nenhum snapshot de fábrica encontrado."}

        snap = orig["snapshot"]
        scheme = snap.get("active_scheme_guid", "SCHEME_BALANCED")
        pmax = snap.get("procthrottlemax") or {}
        pmin = snap.get("procthrottlemin") or {}
        boost = snap.get("perfboostmode") or {}

        ac_max = 100 if pmax.get("ac") is None else pmax["ac"]
        dc_max = 100 if pmax.get("dc") is None else pmax["dc"]
        ac_min = 5 if pmin.get("ac") is None else pmin["ac"]
        dc_min = 5 if pmin.get("dc") is None else pmin["dc"]

        commands: list[list[str]] = [
            ["powercfg", "/setactive", scheme],
            ["powercfg", "/setacvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMAX, str(ac_max)],
            ["powercfg", "/setdcvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMAX, str(dc_max)],
            ["powercfg", "/setacvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMIN, str(ac_min)],
            ["powercfg", "/setdcvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMIN, str(dc_min)],
        ]
        if boost.get("ac") is not None:
            commands.append(["powercfg", "/setacvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PERFBOOSTMODE, str(boost["ac"])])
        if boost.get("dc") is not None:
            commands.append(["powercfg", "/setdcvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PERFBOOSTMODE, str(boost["dc"])])
        commands.append(["powercfg", "/setactive", scheme])

        preview = "\n".join(" ".join(c) for c in commands)
        should_exec = (not self.dry_run) if execute is None else execute
        if not should_exec:
            self.storage.log_action(
                "dry_run", "factory_reset", "Restaurar Padrão de Fábrica (Simulação)",
                "simulated", f"Restauraria snapshot original de {orig['ts']}", preview,
            )
            return {"ok": True, "simulated": True, "snapshot_ts": orig["ts"], "commands_preview": preview}

        results = []
        for cmd in commands:
            ok, _, err = run_command(cmd)
            results.append({"cmd": " ".join(cmd), "ok": ok, "stderr": err})

        if is_admin():
            ps_fan = (
                "$gz = Get-CimInstance -Namespace root\\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction SilentlyContinue | Select-Object -First 1; "
                "if ($gz) { Invoke-CimMethod -InputObject $gz -MethodName SetFanCooling -Arguments @{Data=0} -ErrorAction SilentlyContinue | Out-Null; "
                "Invoke-CimMethod -InputObject $gz -MethodName SetSmartFanMode -Arguments @{Data=2} -ErrorAction SilentlyContinue | Out-Null }"
            )
            run_powershell(ps_fan, timeout=10)

        all_ok = all(r["ok"] for r in results)
        self.storage.log_action(
            "live", "factory_reset", "Restaurar Padrão de Fábrica",
            "applied" if all_ok else "partial",
            f"Restaurado a partir do snapshot original ({orig['ts']})",
            preview, details={"results": results},
        )
        return {"ok": all_ok, "simulated": False, "snapshot_ts": orig["ts"], "results": results}
