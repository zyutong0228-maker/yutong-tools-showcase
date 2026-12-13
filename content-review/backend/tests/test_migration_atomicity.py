import sqlite3
import tempfile
import unittest
from pathlib import Path

import db_governance as governance
from db_migrations import MIGRATIONS, Migration


REFERENCE_REPORT_HISTORY_DDL = """
        CREATE TABLE reports (
            report_id TEXT PRIMARY KEY,
            report_type TEXT NOT NULL CHECK (report_type IN ('single', 'matrix')),
            generation_mode TEXT NOT NULL CHECK (generation_mode IN ('local', 'ai')),
            status TEXT NOT NULL CHECK (status IN ('generating', 'completed', 'failed', 'archived')),
            status_before_archive TEXT CHECK (
                status_before_archive IS NULL OR
                status_before_archive IN ('generating', 'completed', 'failed')
            ),
            title TEXT NOT NULL,
            account_scope_json TEXT NOT NULL,
            period_json TEXT NOT NULL,
            configuration_json TEXT NOT NULL,
            facts_snapshot_json TEXT,
            content_snapshot_json TEXT,
            error_json TEXT,
            business_rules_version TEXT NOT NULL,
            report_schema_version INTEGER NOT NULL,
            application_version TEXT NOT NULL,
            source_report_id TEXT,
            created_at TEXT NOT NULL,
            completed_at TEXT,
            archived_at TEXT,
            FOREIGN KEY (source_report_id) REFERENCES reports(report_id) ON DELETE RESTRICT
        );

        CREATE TABLE report_accounts (
            report_id TEXT NOT NULL,
            account_id INTEGER NOT NULL,
            account_name_snapshot TEXT NOT NULL,
            PRIMARY KEY (report_id, account_id),
            FOREIGN KEY (report_id) REFERENCES reports(report_id) ON DELETE CASCADE
        );

        CREATE INDEX idx_reports_created_at ON reports(created_at DESC);
        CREATE INDEX idx_reports_type_created ON reports(report_type, created_at DESC);
        CREATE INDEX idx_reports_status_created ON reports(status, created_at DESC);
        CREATE INDEX idx_report_accounts_account ON report_accounts(account_id, report_id);

        CREATE TRIGGER reports_report_id_immutable
        BEFORE UPDATE OF report_id ON reports
        BEGIN
            SELECT RAISE(ABORT, 'report_id is immutable');
        END;

        CREATE TRIGGER reports_completed_snapshot_immutable
        BEFORE UPDATE OF account_scope_json, period_json, configuration_json,
            facts_snapshot_json, content_snapshot_json, business_rules_version,
            report_schema_version, application_version, source_report_id
        ON reports
        WHEN OLD.status IN ('completed', 'archived')
        BEGIN
            SELECT RAISE(ABORT, 'completed report snapshot is immutable');
        END;
        """

REPORT_HISTORY_OBJECTS = (
    "reports",
    "report_accounts",
    "idx_reports_created_at",
    "idx_reports_type_created",
    "idx_reports_status_created",
    "idx_report_accounts_account",
    "reports_report_id_immutable",
    "reports_completed_snapshot_immutable",
)


class MigrationAtomicityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.database = self.root / "database" / "test.db"
        self.backups = self.root / "backups"
        self.database.parent.mkdir()
        with sqlite3.connect(self.database) as conn:
            conn.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, value TEXT)")

    def tearDown(self):
        self.temp.cleanup()

    def schema_objects(self, path=None):
        with sqlite3.connect(path or self.database) as conn:
            return conn.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
            ).fetchall()

    def applied_versions(self):
        with sqlite3.connect(self.database) as conn:
            return [
                row[0]
                for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")
            ]

    def test_failed_migration_2_rolls_back_ddl_and_leaves_version_unchanged(self):
        governance.apply_migrations(self.database, self.backups, migrations=MIGRATIONS[:1])
        self.assertEqual(governance.schema_version(self.database), 1)

        def fail_after_ddl(conn):
            MIGRATIONS[1].up(conn)
            raise RuntimeError("simulated ddl failure")

        faulty = (*MIGRATIONS[:1], Migration(2, "create_report_history", fail_after_ddl))
        with self.assertRaisesRegex(governance.DatabaseGovernanceError, "事务已回滚"):
            governance.apply_migrations(self.database, self.backups, migrations=faulty)

        self.assertEqual(governance.schema_version(self.database), 1)
        names = {row[1] for row in self.schema_objects()}
        for name in REPORT_HISTORY_OBJECTS:
            self.assertNotIn(name, names)
        self.assertEqual(self.applied_versions(), [1])

        status, _ = governance.apply_migrations(self.database, self.backups)
        self.assertEqual(status.current_version, 2)
        names = {row[1] for row in self.schema_objects()}
        for name in REPORT_HISTORY_OBJECTS:
            self.assertIn(name, names)

    def test_migrate_to_version_2_creates_original_schema_and_is_idempotent(self):
        status, backup = governance.apply_migrations(self.database, self.backups)
        self.assertEqual(status.current_version, 2)
        self.assertEqual(len(status.applied), 2)
        self.assertTrue(backup.is_file())
        objects = self.schema_objects()
        names = {row[1] for row in objects}
        for name in REPORT_HISTORY_OBJECTS:
            self.assertIn(name, names)

        reference = self.root / "reference.db"
        with sqlite3.connect(reference) as conn:
            conn.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, value TEXT)")
            MIGRATIONS[0].up(conn)
            conn.executescript(REFERENCE_REPORT_HISTORY_DDL)
        self.assertEqual(objects, self.schema_objects(reference))

        with sqlite3.connect(self.database) as conn:
            conn.execute(
                "INSERT INTO reports ("
                "report_id, report_type, generation_mode, status, title,"
                " account_scope_json, period_json, configuration_json,"
                " business_rules_version, report_schema_version, application_version, created_at"
                ") VALUES ('r1', 'single', 'local', 'generating', 't', '{}', '{}', '{}', '1', 1, '0.1', '2026-01-01')"
            )
            with self.assertRaisesRegex(sqlite3.IntegrityError, "report_id is immutable"):
                conn.execute("UPDATE reports SET report_id = 'r2' WHERE report_id = 'r1'")

        second_status, second_backup = governance.apply_migrations(self.database, self.backups)
        self.assertEqual(second_status.current_version, 2)
        self.assertIsNone(second_backup)
        self.assertEqual(self.schema_objects(), objects)

    def test_already_applied_version_2_is_not_reexecuted(self):
        governance.apply_migrations(self.database, self.backups)
        self.assertEqual(self.applied_versions(), [1, 2])
        before = self.schema_objects()

        calls = []
        original_up = MIGRATIONS[1].up

        def spy(conn):
            calls.append(conn)
            return original_up(conn)

        migrations = (*MIGRATIONS[:1], Migration(2, "create_report_history", spy))
        status, backup = governance.apply_migrations(self.database, self.backups, migrations=migrations)
        self.assertEqual(calls, [])
        self.assertEqual(status.current_version, 2)
        self.assertIsNone(backup)
        self.assertEqual(self.schema_objects(), before)
        self.assertEqual(self.applied_versions(), [1, 2])


if __name__ == "__main__":
    unittest.main()
