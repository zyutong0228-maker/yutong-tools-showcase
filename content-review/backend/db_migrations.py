"""SQLite schema migrations for explicit database administration only."""

from dataclasses import dataclass
from typing import Callable
import sqlite3


MigrationRunner = Callable[[sqlite3.Connection], None]


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    up: MigrationRunner


def _create_migration_metadata(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL,
            checksum TEXT NOT NULL
        )
        """
    )


def _create_report_history(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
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
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE report_accounts (
            report_id TEXT NOT NULL,
            account_id INTEGER NOT NULL,
            account_name_snapshot TEXT NOT NULL,
            PRIMARY KEY (report_id, account_id),
            FOREIGN KEY (report_id) REFERENCES reports(report_id) ON DELETE CASCADE
        )
        """
    )
    conn.execute("CREATE INDEX idx_reports_created_at ON reports(created_at DESC)")
    conn.execute("CREATE INDEX idx_reports_type_created ON reports(report_type, created_at DESC)")
    conn.execute("CREATE INDEX idx_reports_status_created ON reports(status, created_at DESC)")
    conn.execute("CREATE INDEX idx_report_accounts_account ON report_accounts(account_id, report_id)")
    conn.execute(
        """
        CREATE TRIGGER reports_report_id_immutable
        BEFORE UPDATE OF report_id ON reports
        BEGIN
            SELECT RAISE(ABORT, 'report_id is immutable');
        END
        """
    )
    conn.execute(
        """
        CREATE TRIGGER reports_completed_snapshot_immutable
        BEFORE UPDATE OF account_scope_json, period_json, configuration_json,
            facts_snapshot_json, content_snapshot_json, business_rules_version,
            report_schema_version, application_version, source_report_id
        ON reports
        WHEN OLD.status IN ('completed', 'archived')
        BEGIN
            SELECT RAISE(ABORT, 'completed report snapshot is immutable');
        END
        """
    )


MIGRATIONS = (
    Migration(1, "create_migration_metadata", _create_migration_metadata),
    Migration(2, "create_report_history", _create_report_history),
)
