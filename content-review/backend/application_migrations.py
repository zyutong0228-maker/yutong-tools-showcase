"""Explicit application registry. v1-v6 functions remain frozen and unchanged."""
from pathlib import Path
from db_migrations import Migration
from pilot_schema import PILOT_MIGRATIONS

MANIFEST = Path(__file__).with_name('application_migration_manifest.json')


def create_application_auth(conn):
    # v4-v6 were synthetic experiments. On a freshly upgraded REAL v2 copy,
    # widen ONLY the new, empty model tables before capturing any legacy data.
    # Never relabel rows or rebuild an existing populated model silently.
    from pilot_schema import create_metric_observations, create_material_versions, create_import_protocol
    tables = ('import_receipts','import_items','import_batches','note_assets','note_content','note_metric_observations')
    for table in tables:
        if conn.execute('SELECT 1 FROM ' + table + ' LIMIT 1').fetchone():
            raise ValueError('Application adoption requires empty model tables; existing pilot data is not real data')
    for table in tables:
        conn.execute('DROP TABLE ' + table)
    class RealSchema:
        def execute(self, sql):
            sql = sql.replace("('legacy', 'synthetic')", "('legacy', 'synthetic', 'import', 'manual', 'material')")
            sql = sql.replace("('legacy','synthetic')", "('legacy','synthetic','import','manual','material')")
            return conn.execute(sql)
    create_metric_observations(RealSchema())
    create_material_versions(RealSchema())
    create_import_protocol(RealSchema())
    conn.execute('''CREATE TABLE auth_credentials (
        user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE RESTRICT,
        login_name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        password_hash TEXT, enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
        is_admin INTEGER NOT NULL DEFAULT 0 CHECK(is_admin IN (0,1)),
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''')
    conn.execute('''CREATE TABLE auth_sessions (
        token_digest TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
        csrf_digest TEXT NOT NULL, created_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
        expires_at TEXT NOT NULL, revoked_at TEXT)''')
    conn.execute('CREATE INDEX idx_auth_session_user ON auth_sessions(user_id,expires_at)')
    conn.execute('''CREATE TABLE auth_throttles (
        key_digest TEXT PRIMARY KEY, failures INTEGER NOT NULL CHECK(failures>=0),
        window_start TEXT NOT NULL, blocked_until TEXT)''')
    conn.execute('CREATE INDEX idx_auth_throttle_window ON auth_throttles(window_start)')


def create_application_scope(conn):
    conn.execute('''CREATE TABLE report_workspaces (
        report_id TEXT PRIMARY KEY REFERENCES reports(report_id) ON DELETE RESTRICT,
        workspace_id TEXT NOT NULL REFERENCES workspaces(id),
        assigned_at TEXT NOT NULL, created_by TEXT REFERENCES users(id))''')
    conn.execute('''CREATE TABLE material_workspaces (
        material_id INTEGER PRIMARY KEY REFERENCES materials(id) ON DELETE RESTRICT,
        workspace_id TEXT NOT NULL REFERENCES workspaces(id),
        assigned_at TEXT NOT NULL, created_by TEXT REFERENCES users(id))''')
    conn.execute('''CREATE TABLE resource_lifecycle (
        workspace_id TEXT NOT NULL REFERENCES workspaces(id),
        entity_type TEXT NOT NULL CHECK(entity_type IN ('account','note')),
        entity_id INTEGER NOT NULL,
        removed_at TEXT, removed_by TEXT REFERENCES users(id),
        restored_at TEXT, restored_by TEXT REFERENCES users(id),
        PRIMARY KEY(workspace_id,entity_type,entity_id))''')
    conn.execute('CREATE INDEX idx_report_workspace ON report_workspaces(workspace_id,report_id)')
    conn.execute('CREATE INDEX idx_material_workspace ON material_workspaces(workspace_id,material_id)')
    conn.execute('CREATE INDEX idx_lifecycle_removed ON resource_lifecycle(workspace_id,removed_at)')
    for table in ('report_workspaces','material_workspaces'):
        conn.execute(f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OF workspace_id ON {table} BEGIN SELECT RAISE(ABORT,'resource ownership is immutable'); END")


def create_material_confirmation(conn):
    conn.execute('''CREATE TABLE material_confirmation_batches (
        batch_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
        account_id INTEGER NOT NULL REFERENCES accounts(id), created_by TEXT NOT NULL REFERENCES users(id),
        preview_sha256 TEXT NOT NULL, parser_version TEXT NOT NULL,
        preview_json TEXT NOT NULL CHECK(json_valid(preview_json)), payload_sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL, expires_at TEXT NOT NULL)''')
    conn.execute('''CREATE TABLE material_confirmation_items (
        batch_id TEXT NOT NULL REFERENCES material_confirmation_batches(batch_id),
        note_id INTEGER NOT NULL REFERENCES notes(id), expected_version INTEGER NOT NULL,
        target_sha256 TEXT NOT NULL, material_json TEXT NOT NULL CHECK(json_valid(material_json)),
        PRIMARY KEY(batch_id,note_id))''')
    conn.execute('''CREATE TABLE material_confirmation_receipts (
        batch_id TEXT PRIMARY KEY REFERENCES material_confirmation_batches(batch_id),
        committed_by TEXT NOT NULL REFERENCES users(id), committed_at TEXT NOT NULL,
        result_json TEXT NOT NULL CHECK(json_valid(result_json)), result_sha256 TEXT NOT NULL)''')
    conn.execute('CREATE INDEX idx_material_batch_account ON material_confirmation_batches(workspace_id,account_id,created_at)')
    for table in ('material_confirmation_batches','material_confirmation_items','material_confirmation_receipts'):
        for operation in ('UPDATE','DELETE'):
            conn.execute(f"CREATE TRIGGER {table}_no_{operation.lower()} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'material confirmation is immutable'); END")


from generation_schema import create_generation_tasks

MIGRATIONS = (*PILOT_MIGRATIONS, Migration(7,'create_application_auth',create_application_auth),
              Migration(8,'create_application_scope',create_application_scope),
              Migration(9,'create_material_confirmation',create_material_confirmation),
              Migration(10,'create_generation_tasks',create_generation_tasks))
