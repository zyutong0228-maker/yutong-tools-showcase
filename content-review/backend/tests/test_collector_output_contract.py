from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import database
import settings


class CollectorOutputContractTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._patcher = patch.object(
            settings, "DB_PATH", Path(self.temp_dir.name) / "collector-contract.db"
        )
        self._patcher.start()
        database.init_db()
        conn = database.get_connection()
        self.account_id = conn.execute(
            "INSERT INTO accounts (name) VALUES (?)",
            ("采集助手契约测试",),
        ).lastrowid
        conn.commit()
        conn.close()

    def tearDown(self):
        self._patcher.stop()
        self.temp_dir.cleanup()

    def test_v2_export_fixture_is_accepted_by_p28b_parser(self):
        fixture_path = (
            Path(__file__).resolve().parents[2]
            / "tools"
            / "userscripts"
            / "fixtures"
            / "p28b-compatible-export.txt"
        )
        text = fixture_path.read_text(encoding="utf-8")

        items, summary = database.parse_notes_from_text(self.account_id, text)

        self.assertEqual(len(items), 2)
        self.assertEqual(summary["insert_count"], 2)
        self.assertEqual(summary["error_count"], 0)
        self.assertTrue(all(not item["field_errors"] for item in items))
        self.assertEqual(
            [item["_identity"]["platform_note_id"] for item in items],
            ["64a1b2c3d4e5f67890123456", "64a1b2c3d4e5f67890123457"],
        )
        self.assertTrue(all(item["planned_action"] == "insert" for item in items))


if __name__ == "__main__":
    unittest.main()
