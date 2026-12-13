import io
import json
import importlib.util
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import db_governance as governance
import settings
from db_migrations import MIGRATIONS, Migration


class DatabaseGovernanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.database = self.root / "database" / "test.db"
        self.backups = self.root / "backups"
        self.database.parent.mkdir()
        with sqlite3.connect(self.database) as conn:
            conn.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO sample(value) VALUES ('original')")

    def tearDown(self):
        self.temp.cleanup()

    def value(self, path=None):
        with sqlite3.connect(path or self.database) as conn:
            return conn.execute("SELECT value FROM sample ORDER BY id LIMIT 1").fetchone()[0]

    def test_new_database_has_baseline_and_pending_migration(self):
        status = governance.get_status(self.database)
        self.assertEqual(status.current_version, 0)
        self.assertEqual(status.latest_version, 2)
        self.assertEqual(
            [(item.version, item.name) for item in status.pending],
            [(1, "create_migration_metadata"), (2, "create_report_history")],
        )
        self.assertEqual(status.applied, ())

    def test_dry_run_status_does_not_modify_database(self):
        before = self.database.read_bytes()
        status = governance.get_status(self.database)
        self.assertTrue(status.pending)
        self.assertEqual(self.database.read_bytes(), before)

    def test_successful_migration_runs_once_and_creates_backup(self):
        status, backup = governance.apply_migrations(self.database, self.backups)
        self.assertEqual(status.current_version, 2)
        self.assertTrue(backup.is_file())
        self.assertEqual(len(status.applied), 2)
        second_status, second_backup = governance.apply_migrations(self.database, self.backups)
        self.assertEqual(second_status.current_version, 2)
        self.assertIsNone(second_backup)
        with sqlite3.connect(self.database) as conn:
            count = conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
        self.assertEqual(count, 2)
        with sqlite3.connect(self.database) as conn:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
        self.assertIn("reports", tables)
        self.assertIn("report_accounts", tables)

    def test_failed_migration_rolls_back_version_and_changes(self):
        governance.apply_migrations(self.database, self.backups)

        def fail(conn):
            conn.execute("CREATE TABLE should_rollback (id INTEGER)")
            raise RuntimeError("simulated failure")

        migrations = (*MIGRATIONS, Migration(3, "simulated_failure", fail))
        with self.assertRaisesRegex(governance.DatabaseGovernanceError, "事务已回滚"):
            governance.apply_migrations(self.database, self.backups, migrations=migrations)
        self.assertEqual(governance.schema_version(self.database), 2)
        self.assertEqual(governance.quick_check(self.database), "ok")
        with sqlite3.connect(self.database) as conn:
            table = conn.execute("SELECT 1 FROM sqlite_master WHERE name='should_rollback'").fetchone()
        self.assertIsNone(table)
        pre_migration = list(self.backups.glob("*_pre_migration.db"))
        self.assertGreaterEqual(len(pre_migration), 2)
        governance.verify_backup(pre_migration[-1])

    def test_backup_has_valid_metadata_hash_and_quick_check(self):
        backup, metadata_path, metadata = governance.create_backup(self.database, self.backups)
        self.assertTrue(backup.is_file())
        self.assertTrue(metadata_path.is_file())
        verified = governance.verify_backup(backup)
        self.assertEqual(verified["sha256"], metadata["sha256"])
        self.assertEqual(verified["quick_check"], "ok")
        self.assertGreater(verified["file_size"], 0)

    def test_corrupt_backup_is_rejected(self):
        backup, _, _ = governance.create_backup(self.database, self.backups)
        backup.write_bytes(b"not sqlite")
        with self.assertRaises(governance.DatabaseGovernanceError):
            governance.verify_backup(backup)

    def test_hash_mismatch_is_rejected(self):
        backup, metadata_path, _ = governance.create_backup(self.database, self.backups)
        metadata = json.loads(metadata_path.read_text())
        metadata["sha256"] = "0" * 64
        metadata_path.write_text(json.dumps(metadata))
        with self.assertRaisesRegex(governance.DatabaseGovernanceError, "SHA-256"):
            governance.verify_backup(backup)

    def test_restore_dry_run_and_missing_confirm_do_not_modify_target(self):
        backup, _, _ = governance.create_backup(self.database, self.backups)
        with sqlite3.connect(self.database) as conn:
            conn.execute("UPDATE sample SET value='changed'")
        result = governance.restore_backup(backup, self.database, self.backups)
        self.assertTrue(result["dry_run"])
        self.assertEqual(self.value(), "changed")

    def test_restore_creates_safety_backup_and_restores_data_and_version(self):
        governance.apply_migrations(self.database, self.backups)
        backup, _, _ = governance.create_backup(self.database, self.backups)
        with sqlite3.connect(self.database) as conn:
            conn.execute("UPDATE sample SET value='changed'")
        result = governance.restore_backup(backup, self.database, self.backups, confirm=True)
        self.assertFalse(result["dry_run"])
        self.assertTrue(Path(result["safety_backup"]).is_file())
        self.assertEqual(self.value(), "original")
        self.assertEqual(governance.schema_version(self.database), 2)

    def test_restore_failure_keeps_original_database_usable(self):
        backup, _, _ = governance.create_backup(self.database, self.backups)
        with sqlite3.connect(self.database) as conn:
            conn.execute("UPDATE sample SET value='keep-me'")
        with patch("db_governance.os.replace", side_effect=OSError("simulated replace failure")):
            with self.assertRaises(OSError):
                governance.restore_backup(backup, self.database, self.backups, confirm=True)
        self.assertEqual(self.value(), "keep-me")
        self.assertEqual(governance.quick_check(self.database), "ok")

    def test_restore_rejects_locked_database(self):
        backup, _, _ = governance.create_backup(self.database, self.backups)
        blocker = sqlite3.connect(self.database)
        blocker.execute("BEGIN EXCLUSIVE")
        try:
            with self.assertRaisesRegex(governance.DatabaseGovernanceError, "正在被占用"):
                governance.restore_backup(backup, self.database, self.backups, confirm=True)
        finally:
            blocker.rollback()
            blocker.close()

    def test_restore_refuses_missing_target_instead_of_creating_empty_database(self):
        backup, _, _ = governance.create_backup(self.database, self.backups)
        missing = self.root / "missing.db"
        with self.assertRaisesRegex(governance.DatabaseGovernanceError, "目标数据库不存在"):
            governance.restore_backup(backup, missing, self.backups, confirm=True)
        self.assertFalse(missing.exists())

    def test_zero_byte_database_is_only_discovered_as_warning(self):
        empty = self.root / "old.db"
        empty.touch()
        results = governance.discover_databases(self.root, self.database)
        item = next(record for record in results if record["path"] == str(empty.resolve()))
        self.assertEqual(item["category"], "zero_byte_warning")
        with self.assertRaisesRegex(governance.DatabaseGovernanceError, "0 字节"):
            governance.get_status(empty)
        self.assertEqual(empty.stat().st_size, 0)

    def test_live_database_mutation_requires_extra_cli_confirmation(self):
        script = Path(__file__).resolve().parents[2] / "scripts" / "db_admin.py"
        spec = importlib.util.spec_from_file_location("db_admin", script)
        db_admin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(db_admin)

        with patch.object(settings, "DB_PATH", self.database.resolve()), patch.object(
            db_admin, "apply_migrations"
        ) as migrate:
            exit_code = db_admin.main(["--database", str(self.database), "migrate"])
        self.assertEqual(exit_code, 1)
        migrate.assert_not_called()


class DbAdminCliTests(unittest.TestCase):
    """db_admin.py 子命令的 exit code 与 JSON 输出契约。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.database = self.root / "database" / "cli.db"
        self.backups = self.root / "backups"
        self.database.parent.mkdir()
        with sqlite3.connect(self.database) as conn:
            conn.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO sample(value) VALUES ('original')")
        script = Path(__file__).resolve().parents[2] / "scripts" / "db_admin.py"
        spec = importlib.util.spec_from_file_location("db_admin", script)
        self.db_admin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.db_admin)
        # 把「项目当前数据库」哨兵化，确保任何子命令都不可能触到真实数据
        self.live_patch = patch.object(
            settings, "DB_PATH", self.root / "definitely-not-live.db"
        )
        self.live_patch.start()
        self.addCleanup(self.live_patch.stop)

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            exit_code = self.db_admin.main(argv)
        return exit_code, stdout.getvalue(), stderr.getvalue()

    def test_status_subcommand_outputs_version_payload(self):
        exit_code, out, _ = self.run_cli(["--database", str(self.database), "status"])
        self.assertEqual(exit_code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["current_version"], 0)
        self.assertEqual(payload["latest_version"], 2)
        self.assertEqual(
            [(item["version"], item["name"]) for item in payload["pending"]],
            [(1, "create_migration_metadata"), (2, "create_report_history")],
        )
        self.assertEqual(payload["applied"], [])

    def test_inventory_requires_explicit_non_live_database(self):
        for argv in (["inventory"], ["--database", str(self.root / "definitely-not-live.db"), "inventory"]):
            with patch.object(self.db_admin, "inventory_database") as inventory:
                code, _, err = self.run_cli(argv)
            self.assertEqual(code, 1)
            self.assertIn("显式指定", err)
            inventory.assert_not_called()

    def test_inventory_subcommand_outputs_read_only_inventory(self):
        before = self.database.read_bytes()
        code, out, _ = self.run_cli(["--database", str(self.database), "inventory"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["tables"]["sample"]["count"], 1)
        self.assertEqual(before, self.database.read_bytes())

    def test_backup_subcommand_creates_verifiable_backup(self):
        exit_code, out, _ = self.run_cli(
            ["--database", str(self.database), "--backup-dir", str(self.backups), "backup"]
        )
        self.assertEqual(exit_code, 0)
        payload = json.loads(out)
        backup = Path(payload["backup"])
        metadata = Path(payload["metadata_file"])
        self.assertTrue(backup.is_file())
        self.assertTrue(metadata.is_file())
        self.assertEqual(payload["details"]["quick_check"], "ok")
        self.assertEqual(payload["details"]["schema_version"], 0)

        exit_code, out, _ = self.run_cli(["check-backup", str(backup)])
        self.assertEqual(exit_code, 0)
        verified = json.loads(out)
        self.assertEqual(verified["quick_check"], "ok")
        self.assertEqual(verified["sha256"], payload["details"]["sha256"])

    def test_check_backup_missing_metadata_returns_exit_1(self):
        backup, metadata_path, _ = self.db_admin.create_backup(self.database, self.backups)
        metadata_path.unlink()
        exit_code, _, err = self.run_cli(["check-backup", str(backup)])
        self.assertEqual(exit_code, 1)
        self.assertIn("备份元数据不存在", err)


class BackupRepeatabilityTests(unittest.TestCase):
    """备份可重复创建、可重复恢复的行为基线。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.database = self.root / "database" / "repeat.db"
        self.backups = self.root / "backups"
        self.database.parent.mkdir()
        with sqlite3.connect(self.database) as conn:
            conn.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO sample(value) VALUES ('original')")

    def tearDown(self):
        self.temp.cleanup()

    def value(self):
        with sqlite3.connect(self.database) as conn:
            return conn.execute("SELECT value FROM sample ORDER BY id LIMIT 1").fetchone()[0]

    def set_value(self, value):
        with sqlite3.connect(self.database) as conn:
            conn.execute("UPDATE sample SET value=?", (value,))

    def test_create_backup_twice_keeps_both_and_first_still_verifies(self):
        first, _, first_meta = governance.create_backup(self.database, self.backups)
        self.set_value("changed-before-second")
        second, _, second_meta = governance.create_backup(self.database, self.backups)
        self.assertTrue(first.is_file())
        self.assertTrue(second.is_file())
        self.assertNotEqual(first, second)
        verified = governance.verify_backup(first)
        self.assertEqual(verified["sha256"], first_meta["sha256"])
        self.assertEqual(verified["quick_check"], "ok")
        self.assertNotEqual(first_meta["sha256"], second_meta["sha256"])

    def test_restore_twice_keeps_backup_value_and_creates_second_safety_backup(self):
        backup, _, _ = governance.create_backup(self.database, self.backups)
        self.set_value("changed")
        first_result = governance.restore_backup(backup, self.database, self.backups, confirm=True)
        self.assertFalse(first_result["dry_run"])
        self.assertEqual(self.value(), "original")
        self.assertTrue(Path(first_result["safety_backup"]).is_file())

        second_result = governance.restore_backup(backup, self.database, self.backups, confirm=True)
        self.assertFalse(second_result["dry_run"])
        self.assertEqual(self.value(), "original")
        self.assertTrue(Path(second_result["safety_backup"]).is_file())
        safety_backups = {
            path.resolve() for path in self.backups.glob("*_pre_restore.db")
        }
        self.assertGreaterEqual(len(safety_backups), 2)
        self.assertIn(
            Path(first_result["safety_backup"]).resolve(), safety_backups
        )
        self.assertIn(
            Path(second_result["safety_backup"]).resolve(), safety_backups
        )


if __name__ == "__main__":
    unittest.main()
