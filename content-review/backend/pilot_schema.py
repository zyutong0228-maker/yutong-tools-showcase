"""Explicit synthetic-only schema pilot. Never registered by the production app."""

from contextlib import closing
from pathlib import Path
import sqlite3

from db_migrations import MIGRATIONS, Migration
import settings

SYNTHETIC_APPLICATION_ID = 0x46555053
PILOT_MANIFEST = Path(__file__).with_name("pilot_migration_manifest.json")


def create_identity_foundation(conn):
    # Self-contained migration: no executescript (which would break atomic rollback).
    conn.execute("CREATE UNIQUE INDEX idx_notes_id_account ON notes(id, account_id)")
    conn.execute("""
        CREATE TABLE users (
            id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
            external_subject TEXT NOT NULL UNIQUE CHECK(length(trim(external_subject)) > 0),
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE workspaces (
            id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id)) > 0),
            name TEXT NOT NULL CHECK(length(trim(name)) > 0),
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE workspace_memberships (
            workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            role TEXT NOT NULL CHECK(role IN ('owner', 'member')),
            PRIMARY KEY(workspace_id, user_id)
        )
    """)
    conn.execute("""
        CREATE TABLE account_workspaces (
            account_id INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE RESTRICT,
            workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
            UNIQUE(account_id, workspace_id)
        )
    """)
    conn.execute("""
        CREATE TABLE note_identities (
            note_id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL,
            workspace_id TEXT NOT NULL,
            platform TEXT NOT NULL CHECK(platform = 'xiaohongshu'),
            platform_note_id TEXT,
            canonical_url TEXT,
            identity_status TEXT NOT NULL CHECK(identity_status IN ('known', 'unknown', 'review')),
            FOREIGN KEY(note_id, account_id) REFERENCES notes(id, account_id) ON DELETE RESTRICT,
            FOREIGN KEY(account_id, workspace_id)
                REFERENCES account_workspaces(account_id, workspace_id) ON DELETE RESTRICT,
            UNIQUE(note_id, workspace_id),
            UNIQUE(workspace_id, account_id, platform, platform_note_id),
            CHECK (
                (identity_status = 'known' AND platform_note_id IS NOT NULL
                 AND length(platform_note_id) = 24 AND platform_note_id NOT GLOB '*[^0-9a-f]*'
                 AND canonical_url IS NOT NULL
                 AND canonical_url = 'https://www.xiaohongshu.com/explore/' || platform_note_id)
                OR (identity_status IN ('unknown', 'review')
                    AND platform_note_id IS NULL AND canonical_url IS NULL)
            )
        )
    """)
    conn.execute("""
        CREATE TABLE migration_review_items (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            entity_type TEXT NOT NULL CHECK(entity_type = 'note'),
            entity_id INTEGER NOT NULL,
            reason_code TEXT NOT NULL,
            candidate_json TEXT NOT NULL CHECK(json_valid(candidate_json)),
            resolution_status TEXT NOT NULL DEFAULT 'pending'
                CHECK(resolution_status IN ('pending', 'resolved', 'dismissed')),
            FOREIGN KEY(entity_id, workspace_id)
                REFERENCES note_identities(note_id, workspace_id) ON DELETE RESTRICT,
            UNIQUE(workspace_id, entity_type, entity_id, reason_code, candidate_json)
        )
    """)


def create_metric_observations(conn):
    # Frozen, self-contained v4; legacy values deliberately bypass new-value checks.
    conn.execute("""
        CREATE TABLE note_metric_observations (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            account_id INTEGER NOT NULL,
            note_id INTEGER NOT NULL,
            source_kind TEXT NOT NULL CHECK(source_kind IN ('legacy', 'synthetic')),
            source_batch_id TEXT,
            source_record_key TEXT NOT NULL CHECK(length(trim(source_record_key)) > 0),
            payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64),
            contract_version INTEGER NOT NULL CHECK(contract_version = 1),
            imported_at TEXT NOT NULL,
            observed_at TEXT,
            time_confidence TEXT NOT NULL CHECK(time_confidence IN ('reliable', 'unknown')),
            metric_scope TEXT NOT NULL CHECK(metric_scope IN ('cumulative', 'period', 'unknown')),
            period_start TEXT,
            period_end TEXT,
            legacy_record_date TEXT,
            impressions INTEGER, views INTEGER, cover_click_rate REAL,
            likes INTEGER, comments INTEGER, saves INTEGER, new_followers INTEGER,
            shares INTEGER, avg_view_duration REAL, danmaku INTEGER, private_messages INTEGER,
            raw_metrics_json TEXT NOT NULL CHECK(json_valid(raw_metrics_json)),
            units_version TEXT NOT NULL,
            FOREIGN KEY(note_id, account_id) REFERENCES notes(id, account_id) ON DELETE RESTRICT,
            FOREIGN KEY(account_id, workspace_id)
                REFERENCES account_workspaces(account_id, workspace_id) ON DELETE RESTRICT,
            UNIQUE(workspace_id, source_kind, source_record_key),
            CHECK(time_confidence != 'reliable' OR observed_at IS NOT NULL),
            CHECK((metric_scope = 'period' AND period_start IS NOT NULL AND period_end IS NOT NULL
                   AND period_start <= period_end AND observed_at IS NOT NULL AND period_end <= observed_at)
                  OR (metric_scope != 'period' AND period_start IS NULL AND period_end IS NULL)),
            CHECK(source_kind != 'legacy' OR (units_version = 'legacy-notes-v1'
                  AND observed_at IS NULL AND time_confidence = 'unknown' AND metric_scope = 'unknown')),
            CHECK(source_kind = 'legacy' OR (units_version = 'fraction-v1' AND legacy_record_date IS NULL
                  AND (impressions IS NULL OR (typeof(impressions) = 'integer' AND impressions >= 0))
                  AND (views IS NULL OR (typeof(views) = 'integer' AND views >= 0))
                  AND (likes IS NULL OR (typeof(likes) = 'integer' AND likes >= 0))
                  AND (comments IS NULL OR (typeof(comments) = 'integer' AND comments >= 0))
                  AND (saves IS NULL OR (typeof(saves) = 'integer' AND saves >= 0))
                  AND (shares IS NULL OR (typeof(shares) = 'integer' AND shares >= 0))
                  AND (danmaku IS NULL OR (typeof(danmaku) = 'integer' AND danmaku >= 0))
                  AND (private_messages IS NULL OR (typeof(private_messages) = 'integer' AND private_messages >= 0))
                  AND (new_followers IS NULL OR typeof(new_followers) = 'integer')
                  AND (cover_click_rate IS NULL OR cover_click_rate BETWEEN 0 AND 1)
                  AND (avg_view_duration IS NULL OR avg_view_duration >= 0)))
        )
    """)
    conn.execute("CREATE INDEX idx_observations_history ON note_metric_observations(workspace_id, note_id, observed_at, id)")
    conn.execute("""CREATE TRIGGER observations_no_update BEFORE UPDATE ON note_metric_observations
                    BEGIN SELECT RAISE(ABORT, 'observations are immutable'); END""")
    conn.execute("""CREATE TRIGGER observations_no_delete BEFORE DELETE ON note_metric_observations
                    BEGIN SELECT RAISE(ABORT, 'observations are immutable'); END""")


def create_material_versions(conn):
    # Frozen v5: full material snapshots, only in premarked synthetic databases.
    conn.execute("""
        CREATE TABLE note_content (
            id INTEGER PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            account_id INTEGER NOT NULL,
            note_id INTEGER NOT NULL,
            material_version INTEGER NOT NULL CHECK(typeof(material_version)='integer' AND material_version>=1),
            source_kind TEXT NOT NULL CHECK(source_kind IN ('legacy','synthetic')),
            source_record_key TEXT NOT NULL CHECK(length(trim(source_record_key))>0),
            source_batch_id TEXT CHECK(source_batch_id IS NULL OR length(trim(source_batch_id))>0),
            payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256)=64 AND payload_sha256 NOT GLOB '*[^0-9a-f]*'),
            contract_version INTEGER NOT NULL CHECK(typeof(contract_version)='integer' AND contract_version=1),
            parser_version TEXT NOT NULL CHECK(parser_version='material-v1'),
            imported_at TEXT NOT NULL,
            raw_content TEXT,
            raw_cover_url TEXT,
            raw_content_type TEXT,
            raw_source_json TEXT NOT NULL CHECK(json_valid(raw_source_json) AND json_type(raw_source_json)='object'),
            page_description TEXT,
            hashtags TEXT,
            cover_ocr_text TEXT,
            body_ocr_text TEXT,
            effective_body TEXT NOT NULL,
            body_source TEXT NOT NULL CHECK(body_source IN ('none','page_description','body_ocr','page_description_and_body_ocr','legacy_text')),
            body_completeness TEXT NOT NULL CHECK(body_completeness IN ('missing','partial','complete','unknown')),
            body_ocr_state TEXT NOT NULL CHECK(body_ocr_state IN ('missing','not_started','partial','complete','failed','unknown')),
            expected_body_pages INTEGER CHECK(expected_body_pages IS NULL OR (typeof(expected_body_pages)='integer' AND expected_body_pages>=0)),
            asset_count INTEGER NOT NULL CHECK(typeof(asset_count)='integer' AND asset_count>=0),
            review_reasons_json TEXT NOT NULL CHECK(json_valid(review_reasons_json) AND json_type(review_reasons_json)='array'),
            FOREIGN KEY(note_id, account_id) REFERENCES notes(id, account_id) ON DELETE RESTRICT,
            FOREIGN KEY(account_id, workspace_id) REFERENCES account_workspaces(account_id, workspace_id) ON DELETE RESTRICT,
            UNIQUE(workspace_id, note_id, material_version),
            UNIQUE(workspace_id, source_kind, source_record_key),
            UNIQUE(id, workspace_id),
            CHECK((body_source='none')=(effective_body='')),
            CHECK(body_completeness!='complete' OR effective_body!=''),
            CHECK(body_completeness!='missing' OR effective_body='')
        )
    """)
    conn.execute("""
        CREATE TABLE note_assets (
            id INTEGER PRIMARY KEY,
            content_id INTEGER NOT NULL,
            workspace_id TEXT NOT NULL,
            position INTEGER NOT NULL CHECK(typeof(position)='integer' AND position>=1),
            page_index INTEGER CHECK(page_index IS NULL OR (typeof(page_index)='integer' AND page_index>=1)),
            image_url TEXT,
            is_cover INTEGER NOT NULL CHECK(typeof(is_cover)='integer' AND is_cover IN (0,1)),
            is_body_image INTEGER NOT NULL CHECK(typeof(is_body_image)='integer' AND is_body_image IN (0,1)),
            role_source TEXT NOT NULL CHECK(role_source IN ('unknown','legacy_declaration','media_container','official_metadata','user_confirmed_upload')),
            role_confirmed INTEGER NOT NULL CHECK(typeof(role_confirmed)='integer' AND role_confirmed IN (0,1)),
            confirmed_by TEXT,
            confirmed_at TEXT,
            ocr_status TEXT NOT NULL CHECK(ocr_status IN ('unknown','not_started','success','failed','skipped')),
            ocr_raw_text TEXT,
            source_evidence_json TEXT NOT NULL CHECK(json_valid(source_evidence_json) AND json_type(source_evidence_json)='object'),
            FOREIGN KEY(content_id, workspace_id) REFERENCES note_content(id, workspace_id) ON DELETE RESTRICT,
            UNIQUE(content_id, position),
            UNIQUE(content_id, page_index),
            CHECK(role_confirmed=0 OR ((is_cover=1 OR is_body_image=1) AND role_source IN ('media_container','official_metadata','user_confirmed_upload'))),
            CHECK((role_source='user_confirmed_upload' AND role_confirmed=1 AND confirmed_by IS NOT NULL AND length(trim(confirmed_by))>0 AND confirmed_at IS NOT NULL)
                  OR ((role_source!='user_confirmed_upload' OR role_confirmed=0) AND confirmed_by IS NULL AND confirmed_at IS NULL))
        )
    """)
    conn.execute("CREATE UNIQUE INDEX idx_content_one_legacy ON note_content(workspace_id,note_id) WHERE source_kind='legacy'")
    conn.execute("""CREATE TRIGGER content_no_update BEFORE UPDATE ON note_content
                    BEGIN SELECT RAISE(ABORT, 'material versions are immutable'); END""")
    conn.execute("""CREATE TRIGGER content_no_delete BEFORE DELETE ON note_content
                    BEGIN SELECT RAISE(ABORT, 'material versions are immutable'); END""")
    conn.execute("""CREATE TRIGGER assets_no_update BEFORE UPDATE ON note_assets
                    BEGIN SELECT RAISE(ABORT, 'material assets are immutable'); END""")
    conn.execute("""CREATE TRIGGER assets_no_delete BEFORE DELETE ON note_assets
                    BEGIN SELECT RAISE(ABORT, 'material assets are immutable'); END""")


def create_import_protocol(conn):
    # Self-contained and frozen: previews and receipts are append-only.
    conn.execute("""
        CREATE TABLE import_batches (
            batch_id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(batch_id))>0),
            workspace_id TEXT NOT NULL,
            account_id INTEGER NOT NULL,
            created_by TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            mode TEXT NOT NULL CHECK(mode IN ('excel','text')),
            contract_version INTEGER NOT NULL CHECK(typeof(contract_version)='integer' AND contract_version=1),
            parser_version TEXT NOT NULL CHECK(length(trim(parser_version))>0),
            source_sha256 TEXT NOT NULL CHECK(length(source_sha256)=64 AND source_sha256 NOT GLOB '*[^0-9a-f]*'),
            preview_sha256 TEXT NOT NULL CHECK(length(preview_sha256)=64 AND preview_sha256 NOT GLOB '*[^0-9a-f]*'),
            overwrite INTEGER NOT NULL CHECK(typeof(overwrite)='integer' AND overwrite IN (0,1)),
            item_count INTEGER NOT NULL CHECK(typeof(item_count)='integer' AND item_count>=1),
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL CHECK(expires_at>created_at),
            UNIQUE(batch_id,workspace_id,account_id),
            FOREIGN KEY(account_id,workspace_id) REFERENCES account_workspaces(account_id,workspace_id) ON DELETE RESTRICT
        )
    """)
    conn.execute("""
        CREATE TABLE import_items (
            batch_id TEXT NOT NULL,
            workspace_id TEXT NOT NULL,
            account_id INTEGER NOT NULL,
            item_no INTEGER NOT NULL CHECK(typeof(item_no)='integer' AND item_no>=1),
            source_row INTEGER CHECK(source_row IS NULL OR (typeof(source_row)='integer' AND source_row>=1)),
            planned_action TEXT NOT NULL CHECK(planned_action IN ('insert','update','skip','review','error')),
            matched_note_id INTEGER,
            expected_target_sha256 TEXT CHECK(expected_target_sha256 IS NULL OR
                (length(expected_target_sha256)=64 AND expected_target_sha256 NOT GLOB '*[^0-9a-f]*')),
            expected_material_version INTEGER CHECK(expected_material_version IS NULL OR
                (typeof(expected_material_version)='integer' AND expected_material_version>=0)),
            normalized_json TEXT NOT NULL CHECK(json_valid(normalized_json) AND json_type(normalized_json)='object'),
            diagnostics_json TEXT NOT NULL CHECK(json_valid(diagnostics_json) AND json_type(diagnostics_json)='object'),
            PRIMARY KEY(batch_id,item_no),
            FOREIGN KEY(batch_id,workspace_id,account_id) REFERENCES import_batches(batch_id,workspace_id,account_id) ON DELETE RESTRICT,
            FOREIGN KEY(matched_note_id,account_id) REFERENCES notes(id,account_id) ON DELETE RESTRICT,
            CHECK((planned_action='update' AND matched_note_id IS NOT NULL AND expected_target_sha256 IS NOT NULL AND expected_material_version IS NOT NULL)
               OR (planned_action='insert' AND matched_note_id IS NULL AND expected_target_sha256 IS NULL AND expected_material_version IS NOT NULL AND expected_material_version=0)
               OR (planned_action IN ('skip','review','error') AND expected_target_sha256 IS NULL AND expected_material_version IS NULL))
        )
    """)
    conn.execute("""
        CREATE TABLE import_receipts (
            batch_id TEXT PRIMARY KEY NOT NULL,
            workspace_id TEXT NOT NULL,
            account_id INTEGER NOT NULL,
            confirmed_by TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            preview_sha256 TEXT NOT NULL CHECK(length(preview_sha256)=64 AND preview_sha256 NOT GLOB '*[^0-9a-f]*'),
            receipt_version INTEGER NOT NULL CHECK(typeof(receipt_version)='integer' AND receipt_version=1),
            committed_at TEXT NOT NULL,
            result_json TEXT NOT NULL CHECK(json_valid(result_json) AND json_type(result_json)='object'),
            result_sha256 TEXT NOT NULL CHECK(length(result_sha256)=64 AND result_sha256 NOT GLOB '*[^0-9a-f]*'),
            FOREIGN KEY(batch_id,workspace_id,account_id) REFERENCES import_batches(batch_id,workspace_id,account_id) ON DELETE RESTRICT
        )
    """)
    conn.execute('CREATE INDEX idx_import_batches_account_created ON import_batches(workspace_id,account_id,created_at,batch_id)')
    for table in ('import_batches', 'import_items', 'import_receipts'):
        for operation in ('update', 'delete'):
            conn.execute(f"CREATE TRIGGER {table}_no_{operation} BEFORE {operation.upper()} ON {table} "
                         "BEGIN SELECT RAISE(ABORT, 'import records are immutable'); END")


PILOT_MIGRATIONS = (*MIGRATIONS, Migration(3, "create_identity_foundation", create_identity_foundation),
                    Migration(4, "create_metric_observations", create_metric_observations),
                    Migration(5, "create_material_versions", create_material_versions),
                    Migration(6, "create_import_protocol", create_import_protocol))


def synthetic_connection(path):
    """Open only a premarked synthetic file, without creating or relabeling files."""
    database = Path(path).expanduser().resolve()
    protected = Path(__file__).resolve().parent.parent / "data" / "database"
    if database == Path(settings.DB_PATH).resolve() or database.is_relative_to(protected.resolve()):
        raise ValueError("试点禁止使用正式库路径")
    conn = sqlite3.connect(f"{database.as_uri()}?mode=rw", uri=True, timeout=5)
    try:
        if conn.execute("PRAGMA application_id").fetchone()[0] != SYNTHETIC_APPLICATION_ID:
            raise ValueError("试点只接受已标记的合成数据库")
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA recursive_triggers=ON")
        return conn
    except Exception:
        conn.close()
        raise


def migrate_synthetic(path, backup_dir):
    from db_governance import apply_migrations
    with closing(synthetic_connection(path)):
        pass
    return apply_migrations(
        path, backup_dir, migrations=PILOT_MIGRATIONS, manifest_path=PILOT_MANIFEST,
    )
