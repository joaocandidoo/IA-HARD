"""
Regras Rígidas de Segurança (Guardrails):
1. Failsafe Térmico >= 85 °C sustentado (prioriza resfriamento máximo + redução de carga).
2. Modo Simulação (Dry-Run) por padrão — mostra o plano antes de aplicar.
3. Aprovação Humana (Human-in-the-Loop) obrigatória para registro, voltagem, TDP e encerramento de processos desconhecidos.
4. Bloqueio absoluto contra desligar ventoinhas ou desativar proteções térmicas nativas.
5. Snapshot original & Restauração Padrão de Fábrica (1 clique / 1 comando).
"""

from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass, field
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
from .win32_native import is_admin

# Ações PROIBIDAS em qualquer circunstância
HARD_FORBIDDEN_ACTIONS = frozenset(
    {
        "disable_fans",
        "zero_fan_speed",
        "disable_thermal_protection",
        "disable_prochot",
        "blind_undervolt",
    }
)

# Ações que EXIGEM aprovação humana explícita (Human-in-the-Loop)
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

    def _run_powercfg_read(self, args: list[str]) -> str:
        try:
            proc = subprocess.run(
                ["powercfg", *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            return proc.stdout.strip()
        except Exception:
            return ""

    def capture_current_system_state(self) -> dict[str, Any]:
        """Captura o estado atual de energia/processador para reversibilidade total."""
        active_raw = self._run_powercfg_read(["/getactivescheme"])
        guid_match = re.search(r"([0-9a-fA-F-]{36})", active_raw)
        active_guid = guid_match.group(1) if guid_match else "SCHEME_BALANCED"

        proc_query = self._run_powercfg_read(["/query", "SCHEME_CURRENT", POWERCFG_SUB_PROCESSOR])

        def parse_setting(guid: str) -> dict[str, int | None]:
            idx = proc_query.lower().find(guid.lower())
            if idx == -1:
                return {"ac": None, "dc": None}
            snippet = proc_query[idx : idx + 700]
            hexes = re.findall(r"0x([0-9a-fA-F]{8})", snippet)
            # Os dois últimos valores hex do bloco são AC e DC atuais
            if len(hexes) >= 2:
                return {"ac": int(hexes[-2], 16), "dc": int(hexes[-1], 16)}
            return {"ac": None, "dc": None}

        return {
            "active_scheme_guid": active_guid,
            "active_scheme_raw": active_raw,
            "procthrottlemin": parse_setting(POWERCFG_PROCTHROTTLEMIN),
            "procthrottlemax": parse_setting(POWERCFG_PROCTHROTTLEMAX),
            "perfboostmode": parse_setting(POWERCFG_PERFBOOSTMODE),
            "lenovo_fan_mode": 2,  # Balanced padrão Lenovo
            "is_admin_when_captured": is_admin(),
        }

    def _ensure_factory_snapshot(self) -> None:
        if self.storage.get_original_factory_snapshot() is None:
            snap = self.capture_current_system_state()
            self.storage.save_factory_snapshot(snap, is_original=True)

    def evaluate_failsafe(self, temp_c: float | None, throttle_reasons: int = 0) -> tuple[bool, str]:
        """
        Avalia condição do Failsafe Térmico (>= 85 °C sustentado por 12s ou >= 92 °C imediato).
        Retorna (mudou_estado, mensagem).
        """
        if temp_c is None:
            return False, ""

        now = time.monotonic()

        if not self.failsafe.active:
            if temp_c >= FAILSAFE_EXTREME_TEMP_C:
                self.failsafe.active = True
                self.failsafe.trigger_temp_c = temp_c
                self.failsafe.events_count += 1
                self.failsafe.cool_since = None
                self.failsafe.last_reason = (
                    f"FAILSAFE IMEDIATO: temperatura atingiu {temp_c:.1f} °C (>= {FAILSAFE_EXTREME_TEMP_C:.0f} °C)."
                )
                return True, self.failsafe.last_reason

            if temp_c >= FAILSAFE_TEMP_C:
                if self.failsafe.hot_since is None:
                    self.failsafe.hot_since = now
                elif (now - self.failsafe.hot_since) >= FAILSAFE_SUSTAINED_SECONDS:
                    self.failsafe.active = True
                    self.failsafe.trigger_temp_c = temp_c
                    self.failsafe.events_count += 1
                    self.failsafe.cool_since = None
                    self.failsafe.last_reason = (
                        f"FAILSAFE TÉRMICO ATIVADO: {temp_c:.1f} °C sustentados por >= {FAILSAFE_SUSTAINED_SECONDS:.0f}s."
                    )
                    return True, self.failsafe.last_reason
            else:
                self.failsafe.hot_since = None
        else:
            if temp_c <= FAILSAFE_RELEASE_TEMP_C:
                if self.failsafe.cool_since is None:
                    self.failsafe.cool_since = now
                elif (now - self.failsafe.cool_since) >= FAILSAFE_RELEASE_SECONDS:
                    self.failsafe.active = False
                    self.failsafe.hot_since = None
                    self.failsafe.cool_since = None
                    self.failsafe.last_reason = (
                        f"Failsafe encerrado com segurança: temperatura estabilizou em {temp_c:.1f} °C."
                    )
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

        # 1. Bloqueios absolutos invioláveis
        if action_type in HARD_FORBIDDEN_ACTIONS:
            reason = f"BLOQUEIO DE SEGURANÇA: ação '{action_type}' é permanentemente proibida."
            self.storage.log_action("blocked", "guardrail", title, "blocked", reason, command_preview)
            return GuardrailDecision(allowed=False, blocked_reason=reason)

        if fan_target_pct is not None and fan_target_pct <= 0:
            reason = "BLOQUEIO DE SEGURANÇA: proibido desligar completamente as ventoinhas (0%)."
            self.storage.log_action("blocked", "guardrail", title, "blocked", reason, command_preview)
            return GuardrailDecision(allowed=False, blocked_reason=reason)

        if target_process and target_process.strip().lower() in PROTECTED_PROCESSES:
            reason = f"BLOQUEIO DE SEGURANÇA: processo crítico '{target_process}' é protegido."
            self.storage.log_action("blocked", "guardrail", title, "blocked", reason, command_preview)
            return GuardrailDecision(allowed=False, blocked_reason=reason)

        # 2. Aprovação humana obrigatória (Human-in-the-Loop)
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
                "awaiting_approval",
                action_type,
                title,
                "pending_human_approval",
                description,
                command_preview,
                details={"approval_id": approval_id},
            )
            return GuardrailDecision(
                allowed=False,
                requires_approval=True,
                approval_id=approval_id,
                blocked_reason=f"Ação '{title}' requer sua aprovação explícita (ID #{approval_id}).",
                dry_run_preview=command_preview,
            )

        # 3. Modo Simulação (Dry-Run)
        if self.dry_run and not human_approved:
            self.storage.log_action(
                "dry_run",
                action_type,
                title,
                "simulated",
                description,
                command_preview,
                details=payload,
            )
            return GuardrailDecision(
                allowed=False,
                requires_approval=False,
                blocked_reason="Modo Simulação (Dry-Run) ativo — nenhuma alteração foi gravada no sistema.",
                dry_run_preview=command_preview,
            )

        return GuardrailDecision(allowed=True, dry_run_preview=command_preview)

    def restore_factory_defaults(self, execute: bool | None = None) -> dict[str, Any]:
        """Restaura todas as configurações salvas no snapshot original de fábrica."""
        orig = self.storage.get_original_factory_snapshot()
        if not orig:
            return {"ok": False, "error": "Nenhum snapshot de fábrica encontrado."}

        snap = orig["snapshot"]
        scheme = snap.get("active_scheme_guid", "SCHEME_BALANCED")
        pmax = snap.get("procthrottlemax") or {"ac": 100, "dc": 100}
        pmin = snap.get("procthrottlemin") or {"ac": 5, "dc": 5}
        boost = snap.get("perfboostmode") or {}

        commands: list[list[str]] = [
            ["powercfg", "/setactive", scheme],
            ["powercfg", "/setacvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMAX, str(pmax.get("ac") or 100)],
            ["powercfg", "/setdcvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMAX, str(pmax.get("dc") or 100)],
            ["powercfg", "/setacvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMIN, str(pmin.get("ac") or 5)],
            ["powercfg", "/setdcvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMIN, str(pmin.get("dc") or 5)],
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
                "dry_run",
                "factory_reset",
                "Restaurar Padrão de Fábrica (Simulação)",
                "simulated",
                f"Restauraria snapshot original de {orig['ts']}",
                preview,
            )
            return {
                "ok": True,
                "simulated": True,
                "snapshot_ts": orig["ts"],
                "commands_preview": preview,
            }

        results = []
        for cmd in commands:
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
                results.append({"cmd": " ".join(cmd), "ok": p.returncode == 0, "stderr": p.stderr.strip()})
            except Exception as exc:
                results.append({"cmd": " ".join(cmd), "ok": False, "stderr": str(exc)})

        # Restaura Lenovo SmartFan para Balanced (2) se Admin
        if is_admin():
            ps_fan = (
                "$gz = Get-CimInstance -Namespace root\\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction SilentlyContinue | Select-Object -First 1; "
                "if ($gz) { Invoke-CimMethod -InputObject $gz -MethodName SetFanCooling -Arguments @{Data=0} -ErrorAction SilentlyContinue | Out-Null; "
                "Invoke-CimMethod -InputObject $gz -MethodName SetSmartFanMode -Arguments @{Data=2} -ErrorAction SilentlyContinue | Out-Null }"
            )
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_fan], capture_output=True, timeout=10)

        all_ok = all(r["ok"] for r in results)
        self.storage.log_action(
            "live",
            "factory_reset",
            "Restaurar Padrão de Fábrica",
            "applied" if all_ok else "partial",
            f"Restaurado a partir do snapshot original ({orig['ts']})",
            preview,
            details={"results": results},
        )
        return {
            "ok": all_ok,
            "simulated": False,
            "snapshot_ts": orig["ts"],
            "results": results,
        }
