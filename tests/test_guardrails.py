"""Testes automatizados dos Guardrails Rígidos de Segurança e Motor de Saúde."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.health_advisor import HardwareHealthAdvisor
from agent.safety_guardrails import SafetyGuardrails
from agent.storage import AgentStorage


class TestSafetyGuardrails(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.storage = AgentStorage(
            db_path=Path(self._tmp.name) / "test_vault.db",
            dpapi_path=Path(self._tmp.name) / "test_vault.dpapi",
            admin_username="admin",
            admin_password="test_password_123",
        )
        self.guardrails = SafetyGuardrails(self.storage, dry_run=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_blocks_zero_fan_and_forbidden_actions(self) -> None:
        d1 = self.guardrails.validate_action(
            action_type="lenovo_fan_mode",
            title="Desligar ventoinha",
            description="Teste proibido",
            command_preview="fan=0",
            fan_target_pct=0,
            human_approved=True,
        )
        self.assertFalse(d1.allowed)
        self.assertIn("BLOQUEIO DE SEGURANÇA", d1.blocked_reason)

        d2 = self.guardrails.validate_action(
            action_type="disable_thermal_protection",
            title="Desligar PROCHOT",
            description="Teste proibido",
            command_preview="prochot=0",
            human_approved=True,
        )
        self.assertFalse(d2.allowed)

        d3 = self.guardrails.validate_action(
            action_type="background_process_throttle",
            title="Tocar em lsass",
            description="Processo critico",
            command_preview="lsass",
            target_process="lsass.exe",
            human_approved=True,
        )
        self.assertFalse(d3.allowed)

    def test_requires_human_approval_for_sensitive_actions(self) -> None:
        self.guardrails.dry_run = False
        for atype in ("registry_edit", "voltage_change", "tdp_limit", "terminate_unknown_process"):
            dec = self.guardrails.validate_action(
                action_type=atype,
                title=f"Teste {atype}",
                description="Requer HITL",
                command_preview="cmd",
            )
            self.assertFalse(dec.allowed)
            self.assertTrue(dec.requires_approval)
            self.assertIsNotNone(dec.approval_id)

    def test_failsafe_triggers_on_extreme_temp_and_releases_with_hysteresis(self) -> None:
        changed, msg = self.guardrails.evaluate_failsafe(93.0)
        self.assertTrue(changed)
        self.assertTrue(self.guardrails.failsafe.active)
        self.assertIn("FAILSAFE", msg)

        # Não deve desligar ainda em 79°C
        changed2, _ = self.guardrails.evaluate_failsafe(79.0)
        self.assertFalse(changed2)
        self.assertTrue(self.guardrails.failsafe.active)

    def test_dry_run_prevents_execution_and_logs_preview(self) -> None:
        dec = self.guardrails.validate_action(
            action_type="power_profile_update",
            title="Aplicar plano",
            description="Simulação",
            command_preview="powercfg /setactive SCHEME_CURRENT",
        )
        self.assertFalse(dec.allowed)
        self.assertFalse(dec.requires_approval)
        self.assertIn("Dry-Run", dec.blocked_reason)

    def test_factory_reset_simulation(self) -> None:
        res = self.guardrails.restore_factory_defaults(execute=False)
        self.assertTrue(res["ok"])
        self.assertTrue(res["simulated"])
        self.assertIn("powercfg", res["commands_preview"])

    def test_health_advisor_detects_hardware_limits(self) -> None:
        advisor = HardwareHealthAdvisor()
        sample = {
            "temp_c": 91.0,
            "cpu_pct": 85.0,
            "gpu_pct": 20.0,
            "ram_used_pct": 92.0,
            "ram_total_mb": 8041.0,
            "ram_commit_gb": 18.0,
            "disk_pct": 40.0,
            "disk_total_gb": 475.8,
            "disk_free_gb": 30.0,
            "throttle_reasons": 1,
            "failsafe_active": True,
            "battery_health": {"available": True, "health_percent": 55.0, "cycle_count": 650, "design_capacity_mwh": 50000, "full_charge_capacity_mwh": 27500},
        }
        report = advisor.evaluate(sample, [sample, sample], {})
        self.assertEqual(report["overall_status"], "critico")
        alert_comps = {a["component"] for a in report["replacement_alerts"]}
        self.assertIn("Memória RAM", alert_comps)
        self.assertIn("Bateria", alert_comps)
        self.assertIn("SSD NVMe", alert_comps)
        self.assertIn("Sistema de Refrigeração / Pasta Térmica", alert_comps)

    def test_dry_run_deduplicates_repeated_power_logs(self) -> None:
        from agent.config import PROFILES
        from agent.flow_control import FlowController

        flow = FlowController(self.storage, self.guardrails)
        flow.apply_power_profile(PROFILES["balanced"], on_ac=True)
        flow.apply_power_profile(PROFILES["balanced"], on_ac=True)
        flow.apply_power_profile(PROFILES["balanced"], on_ac=True)
        actions = [a for a in self.storage.get_recent_actions(limit=20) if a["category"] == "power_profile_update"]
        self.assertEqual(len(actions), 1)

    def test_report_tag_sanitization_blocks_path_traversal(self) -> None:
        from reporter_app.report_generator import _sanitize_tag

        self.assertEqual(_sanitize_tag("../../evil/tag!"), "eviltag")
        self.assertEqual(_sanitize_tag("///"), "auto")


if __name__ == "__main__":
    unittest.main(verbosity=2)
