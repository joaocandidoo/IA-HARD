"""Testes de integração do novo painel IA-HARD, ações rápidas e chat acoplado do Zé (Nível 1)."""

from __future__ import annotations

import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.config import PROFILES
from agent.performance_optimizer import PerformanceOptimizer
from agent.safety_guardrails import SafetyGuardrails
from agent.storage import AgentStorage
from agent.web_server import ZeWebChatBridge, is_port_in_use
from ze_assistant.config import ZeConfig


def _make_fake_agent(storage: AgentStorage, guardrails: SafetyGuardrails) -> MagicMock:
    agent = MagicMock()
    agent.storage = storage
    agent.guardrails = guardrails
    agent.perf = PerformanceOptimizer(storage, guardrails)
    agent.auto_mode = True
    agent.active_profile_id = "balanced"
    agent.active_profile = PROFILES["balanced"]
    agent.latest_villains = [
        {"pid": 4444, "name": "epicwebhelper.exe", "cpu_pct": 19.5, "ram_mb": 340.0, "known_background_app": True}
    ]
    agent.latest_io_findings = []
    sample = {
        "ts": "2026-12-26T22:00:00Z",
        "temp_c": 61.5,
        "cpu_pct": 28.4,
        "cpu_freq_mhz": 2600.0,
        "gpu_pct": 6.0,
        "ram_used_pct": 76.0,
        "ram_avail_mb": 1950.0,
        "ram_total_mb": 8192.0,
        "disk_free_gb": 210.5,
        "disk_total_gb": 475.0,
        "disk_used_pct": 55.7,
        "on_ac": True,
        "battery_pct": 95,
        "fg_pid": 1111,
        "fg_process": "code.exe",
        "top_processes": [
            {"pid": 2222, "name": "chrome.exe", "cpu_pct": 22.3, "ram_mb": 920.0, "responding": True, "is_protected": False},
            {"pid": 4444, "name": "epicwebhelper.exe", "cpu_pct": 19.5, "ram_mb": 340.0, "responding": True, "is_protected": False},
            {"pid": 5555, "name": "app_travado.exe", "cpu_pct": 4.0, "ram_mb": 210.0, "responding": False, "is_protected": False},
        ],
    }
    agent.latest_sample = sample
    agent.step.return_value = sample
    agent.latest_health = {"overall_score": 88.0, "overall_status": "saudavel", "replacement_alerts": []}

    def _set_profile(pid: str, manual: bool = True) -> dict:
        agent.active_profile_id = pid
        agent.active_profile = PROFILES[pid]
        if manual:
            agent.auto_mode = False
        return {"ok": True, "profile": pid}

    def _set_auto(enabled: bool) -> dict:
        agent.auto_mode = enabled
        return {"ok": True, "auto_mode": enabled}

    agent.set_profile.side_effect = _set_profile
    agent.set_auto_mode.side_effect = _set_auto
    agent.get_full_state.return_value = {
        "dry_run": True,
        "auto_mode": agent.auto_mode,
        "active_profile": {"id": agent.active_profile_id, "name": agent.active_profile.name},
        "failsafe": {"active": False},
        "is_admin": False,
        "telemetry": sample,
        "health": agent.latest_health,
    }
    return agent


class TestPanelRedesignAndZeBridge(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp_dir = Path(self._tmp.name)
        self.storage = AgentStorage(
            db_path=tmp_dir / "test.db",
            dpapi_path=tmp_dir / "test.dpapi",
            admin_username="admin",
            admin_password="test_password_123",
        )
        self.guardrails = SafetyGuardrails(self.storage, dry_run=True)
        self.agent = _make_fake_agent(self.storage, self.guardrails)
        self.quota_path = tmp_dir / "quota.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_protected_processes_cannot_be_terminated(self) -> None:
        for pname in ("lsass.exe", "explorer.exe", "svchost.exe", "python.exe", "pythonw.exe"):
            res = self.agent.perf.terminate_process_safe(name=pname)
            self.assertFalse(res["ok"])
            self.assertIn("protegido", res["error"].lower())

    def test_clean_temp_files_in_isolated_temp_dir(self) -> None:
        isolated_temp = Path(self._tmp.name) / "fake_temp"
        isolated_temp.mkdir()
        (isolated_temp / "cache_a.tmp").write_bytes(b"x" * 4096)
        sub = isolated_temp / "sub_temp"
        sub.mkdir()
        (sub / "cache_b.log").write_bytes(b"y" * 2048)

        with patch.dict("os.environ", {"TEMP": str(isolated_temp)}):
            res = self.agent.perf.clean_temp_files()

        self.assertTrue(res["ok"])
        self.assertEqual(res["deleted_files"], 2)
        self.assertGreaterEqual(res["freed_bytes"], 6144)

    def test_ze_web_chat_executes_hardware_commands_locally_with_zero_tokens(self) -> None:
        cfg = ZeConfig(
            gemini_api_key="",
            groq_api_key="",
            obsidian_vault_path=None,
            gemini_model="gemini-2.5-flash",
            groq_model="llama-3.3-70b-versatile",
            groq_stt_model="whisper-large-v3-turbo",
            tts_voice="pt-BR-AntonioNeural",
            tts_rate="+5%",
            daily_llm_limit=100,
            vad_rms_threshold=0.015,
            sample_rate=16000,
            sensitive_obsidian_dirs=frozenset(),
            quota_path=self.quota_path,
        )

        with (
            patch("agent.web_server.load_ze_config", return_value=cfg),
            patch.object(
                self.agent.perf,
                "optimize_ram_now",
                return_value={
                    "ok": True,
                    "freed_mb": 245.5,
                    "trimmed_processes": 14,
                    "before": {"used_pct": 81.0, "avail_mb": 1500.0},
                    "after": {"used_pct": 75.0, "avail_mb": 1745.5},
                },
            ),
            patch.object(
                self.agent.perf,
                "clean_temp_files",
                return_value={
                    "ok": True,
                    "freed_bytes": 52_428_800,
                    "freed_mb": 50.0,
                    "freed_label": "50,0 MB",
                    "deleted_files": 33,
                    "skipped_locked": 4,
                    "message": "Temporários limpos: 50,0 MB liberados.",
                },
            ),
        ):
            bridge = ZeWebChatBridge(self.agent)
            try:
                r1 = bridge.send_message("o PC tá travando")
                self.assertTrue(r1["ok"])
                self.assertEqual(r1["route"], "local")
                self.assertIn("245.5 MB", r1["reply"])
                self.assertIn("app_travado.exe", r1["reply"])

                r2 = bridge.send_message("otimiza a RAM")
                self.assertEqual(r2["route"], "local")
                self.assertIn("245.5 MB", r2["reply"])

                r3 = bridge.send_message("limpa os temporários")
                self.assertEqual(r3["route"], "local")
                self.assertIn("50,0 MB", r3["reply"])

                r4 = bridge.send_message("qual processo tá puxando mais CPU?")
                self.assertEqual(r4["route"], "local")
                self.assertIn("chrome.exe", r4["reply"])

                r5 = bridge.send_message("muda pro modo desempenho")
                self.assertEqual(r5["route"], "local")
                self.assertEqual(self.agent.active_profile_id, "performance")

                q = bridge.brain.quota.get_summary()
                self.assertEqual(q["used"], 0)
                self.assertEqual(q["local_zero_llm_calls"], 5)
            finally:
                bridge.close()

    def test_port_conflict_detection(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        try:
            self.assertTrue(is_port_in_use("127.0.0.1", port))
        finally:
            sock.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
