"""
Testes rigorosos do Banco de Dados Criptografado Ponta a Ponta (AES-256-GCM + Scrypt + HMAC Chain).
Comprova:
1. Nenhum dado sensível existe em texto claro dentro do arquivo .db em disco.
2. Senha incorreta falha ao tentar desembrulhar a chave DEK (InvalidTag).
3. Qualquer adulteração de 1 único byte em disco é detectada por verify_integrity().
4. Rotação de chave DEK (v1 -> v2) preserva leitura de registros antigos e novos.
5. Backup criptografado (.encvault) só descriptografa com usuário e senha corretos.
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

from cryptography.exceptions import InvalidTag

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.storage import AgentStorage


class TestSecureDatabaseVault(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "vault.db"
        self.dpapi_path = Path(self._tmp.name) / "vault.dpapi"
        self.storage = AgentStorage(
            db_path=self.db_path,
            dpapi_path=self.dpapi_path,
            admin_username="admin",
            admin_password="secret_vault_pass",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_no_plaintext_leaks_on_disk(self) -> None:
        secret_marker = "CONFIDENCIAL_PROCESSO_XYZ_998877"
        self.storage.insert_telemetry(
            {
                "temp_c": 42.5,
                "cpu_pct": 18.0,
                "ram_used_pct": 81.0,
                "fg_process": secret_marker,
                "top_processes": [{"pid": 1234, "name": secret_marker, "cpu_pct": 12.0, "ram_mb": 300.0}],
            }
        )
        self.storage.log_action("live", "test", secret_marker, "applied", reason="DETALHE_SECRETO_UNICO")

        # Força checkpoint do WAL para o .db principal e varre os bytes brutos em disco
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.close()

        raw_bytes = self.db_path.read_bytes()
        self.assertNotIn(secret_marker.encode("utf-8"), raw_bytes)
        self.assertNotIn(b"DETALHE_SECRETO_UNICO", raw_bytes)

        # Leitura via camada autenticada recupera exatamente o dado original
        rows = self.storage.get_recent_telemetry(limit=5)
        self.assertEqual(rows[-1]["fg_process"], secret_marker)

    def test_wrong_password_cannot_unlock_dek(self) -> None:
        with self.assertRaises(InvalidTag):
            self.storage.unlock_vault("admin", "senha_incorreta")

        self.assertTrue(self.storage.unlock_vault("admin", "secret_vault_pass"))
        self.assertTrue(self.storage.verify_user_credentials("admin", "secret_vault_pass"))
        self.assertFalse(self.storage.verify_user_credentials("admin", "senha_incorreta"))

    def test_tamper_detection_in_audit_and_data(self) -> None:
        self.storage.insert_telemetry({"temp_c": 38.0, "cpu_pct": 10.0, "ram_used_pct": 70.0})
        self.storage.record_audit("admin", "test_event", {"info": "ok"})

        ok_res = self.storage.verify_integrity()
        self.assertTrue(ok_res["ok"])

        # Simula um atacante adulterando 1 byte no payload criptografado da telemetria
        conn = sqlite3.connect(str(self.db_path))
        row = conn.execute("SELECT id, enc_payload FROM telemetry_samples LIMIT 1").fetchone()
        corrupted = bytearray(row[1])
        corrupted[0] ^= 0xFF
        conn.execute("UPDATE telemetry_samples SET enc_payload = ? WHERE id = ?", (bytes(corrupted), row[0]))
        conn.commit()
        conn.close()

        tampered_res = self.storage.verify_integrity()
        self.assertFalse(tampered_res["ok"])
        self.assertGreaterEqual(len(tampered_res["errors"]), 1)

    def test_dek_rotation_and_encrypted_backup(self) -> None:
        self.storage.insert_telemetry({"temp_c": 35.0, "fg_process": "antes_rotacao.exe"})
        rot = self.storage.rotate_dek(actor="admin")
        self.assertTrue(rot["ok"])
        self.assertEqual(rot["active_key_version"], 2)

        self.storage.insert_telemetry({"temp_c": 36.0, "fg_process": "depois_rotacao.exe"})
        items = self.storage.get_recent_telemetry(limit=10)
        self.assertEqual([i["fg_process"] for i in items], ["antes_rotacao.exe", "depois_rotacao.exe"])
        self.assertTrue(self.storage.verify_integrity()["ok"])

        bkp = self.storage.export_encrypted_backup(output_dir=Path(self._tmp.name) / "backups")
        self.assertTrue(bkp["ok"])
        bkp_path = Path(bkp["path"])

        # Backup também não contém texto claro
        self.assertNotIn(b"antes_rotacao.exe", bkp_path.read_bytes())

        # Descriptografa com senha correta e falha com senha errada
        with self.assertRaises(InvalidTag):
            AgentStorage.decrypt_backup_file(bkp_path, "admin", "errada")
        restored = AgentStorage.decrypt_backup_file(bkp_path, "admin", "secret_vault_pass")
        self.assertEqual(len(restored["telemetry_samples"]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
