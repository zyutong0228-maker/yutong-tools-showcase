"""Synthetic-only identity pilot: schema, authorization, matching, rollback, recovery."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
import subprocess
import sys
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Optional
from unittest.mock import patch

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict

import database
import db_governance as governance
import settings
from db_inventory import inventory_database
from db_migrations import MIGRATIONS
from migration_integrity import validate_manifest
import pilot_identity as identity
from pilot_schema import (
    PILOT_MANIFEST, PILOT_MIGRATIONS, SYNTHETIC_APPLICATION_ID,
    migrate_synthetic, synthetic_connection,
)

ID_A = 'a' * 24
ID_B = 'b' * 24
ID_C = 'c' * 24
URL_A = 'https://www.xiaohongshu.com/explore/' + ID_A


def initialize_synthetic(path):
    with patch.object(settings, 'DB_PATH', path):
        database.init_db()
    with sqlite3.connect(path) as conn:
        conn.execute(f'PRAGMA application_id={SYNTHETIC_APPLICATION_ID}')
        conn.executemany('INSERT INTO accounts(id, name) VALUES (?, ?)',
                         [(1, '虚构账号甲'), (2, '虚构账号乙'), (3, '未分配'), (4, '甲的第二账号')])
        conn.executemany('INSERT INTO notes(id, account_id, title, publish_date, content) VALUES (?, ?, ?, ?, ?)', [
            (11, 1, '同名笔记', '2026-09-01', '甲的正文'),
            (12, 1, '第二篇', '2026-09-02', '甲的其他正文'),
            (21, 2, '同名笔记', '2026-09-01', '乙的正文'),
            (31, 3, '未归属', '2026-09-01', '不向任何人默认公开'),
            (41, 4, '同名笔记', '2026-09-01', '同用户不同运营账号'),
        ])


def seed_ownership(path):
    with closing(synthetic_connection(path)) as conn, conn:
        conn.executemany('INSERT INTO users VALUES (?, ?, ?)',
                         [('u-a', 'issuer:user-a', '2026-09-30'), ('u-b', 'issuer:user-b', '2026-09-30')])
        conn.executemany('INSERT INTO workspaces VALUES (?, ?, ?)',
                         [('w-a', '甲的空间', '2026-09-30'), ('w-b', '乙的空间', '2026-09-30')])
        conn.executemany('INSERT INTO workspace_memberships VALUES (?, ?, ?)',
                         [('w-a', 'u-a', 'owner'), ('w-b', 'u-b', 'owner')])
        conn.executemany('INSERT INTO account_workspaces VALUES (?, ?)', [(1, 'w-a'), (2, 'w-b'), (4, 'w-a')])


def snapshot(path):
    return inventory_database(path, migrations=PILOT_MIGRATIONS, manifest_path=PILOT_MANIFEST)


class IdentityPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    platform_note_id: Optional[str] = None
    url: Optional[str] = None


def test_app(path):
    # Test-only credential mapping, never mounted in main.app or exposed by a server.
    app = FastAPI()
    def actor(authorization: str = Header(default='')):
        subject = {'Bearer synthetic-a': 'issuer:user-a', 'Bearer synthetic-b': 'issuer:user-b'}.get(authorization)
        if not subject:
            raise HTTPException(401, '未认证')
        return subject

    def call(fn, *args, **kwargs):
        try:
            return fn(path, *args, **kwargs)
        except identity.ResourceNotFound:
            raise HTTPException(404, '资源不存在或无权访问')

    @app.get('/accounts')
    def accounts(subject=Depends(actor)):
        return call(identity.list_accounts, subject)

    @app.get('/notes/{note_id}')
    def note(note_id: int, subject=Depends(actor)):
        return call(identity.read_note, subject, note_id)

    @app.post('/notes/{note_id}/identity')
    def identify(note_id: int, payload: IdentityPayload, subject=Depends(actor)):
        return call(identity.record_identity, subject, note_id, **payload.model_dump())

    @app.get('/accounts/{account_id}/reviews')
    def reviews(account_id: int, subject=Depends(actor)):
        return call(identity.list_reviews, subject, account_id)

    return app


class PilotSchemaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'synthetic.db'
        self.backups = self.root / 'backups'
        initialize_synthetic(self.path)

    def test_production_registry_and_cli_remain_at_version_two(self):
        self.assertEqual([m.version for m in MIGRATIONS], [1, 2])
        self.assertEqual(governance.get_status(self.path).latest_version, 2)
        with sqlite3.connect(self.path) as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='users'").fetchone())

    def test_guard_rejects_missing_unmarked_and_configured_live_paths(self):
        with self.assertRaises(sqlite3.OperationalError):
            migrate_synthetic(self.root / 'missing.db', self.backups)
        self.assertFalse((self.root / 'missing.db').exists())
        with sqlite3.connect(self.path) as conn:
            conn.execute('PRAGMA application_id=0')
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, '合成数据库'):
            migrate_synthetic(self.path, self.backups)
        self.assertEqual(before, self.path.read_bytes())
        with patch.object(settings, 'DB_PATH', self.path):
            with self.assertRaisesRegex(ValueError, '正式库'):
                migrate_synthetic(self.path, self.backups)

    def test_six_tables_and_content_checksum_no_legacy_mutation(self):
        original = inventory_database(self.path)
        status, backup = migrate_synthetic(self.path, self.backups)
        self.assertEqual(status.current_version, PILOT_MIGRATIONS[-1].version)
        self.assertTrue(status.applied[-1]['checksum'].startswith('sha256:'))
        self.assertTrue(backup.is_file())
        after = snapshot(self.path)
        for table in original['tables']:
            self.assertEqual(original['tables'][table], after['tables'][table])
        expected = {'users', 'workspaces', 'workspace_memberships', 'account_workspaces',
                    'note_identities', 'migration_review_items', 'note_metric_observations', 'note_content', 'note_assets',
                    'import_batches', 'import_items', 'import_receipts', 'reports', 'report_accounts', 'schema_migrations'}
        self.assertEqual(set(after['tables']) - set(original['tables']), expected)
        self.assertEqual(after['tables']['account_workspaces']['count'], 0)
        before = self.path.read_bytes()
        _, backup = migrate_synthetic(self.path, self.backups)
        self.assertIsNone(backup)
        self.assertEqual(before, self.path.read_bytes())
        canonical = validate_manifest()
        self.assertEqual(validate_manifest(PILOT_MIGRATIONS, PILOT_MANIFEST)[:2], canonical)

    def test_new_install_and_version_two_upgrade_have_same_schema_and_data(self):
        other = self.root / 'upgrade.db'
        initialize_synthetic(other)
        governance.apply_migrations(other, self.backups)
        migrate_synthetic(other, self.backups)
        migrate_synthetic(self.path, self.backups)
        first, second = snapshot(self.path), snapshot(other)
        self.assertEqual(first['schema'], second['schema'])
        for name in set(first['tables']) - {'schema_migrations'}:
            self.assertEqual(first['tables'][name], second['tables'][name])

    def test_each_v3_write_failure_rolls_back_to_exact_v2_inventory(self):
        governance.apply_migrations(self.path, self.backups)
        original_inventory = inventory_database(self.path)
        opener = governance._existing_database

        class FaultConnection:
            def __init__(self, conn, failure):
                self.conn, self.failure, self.count = conn, failure, 0
            def __enter__(self):
                return self
            def __exit__(self, *args):
                try:
                    return self.conn.__exit__(*args)
                finally:
                    self.conn.close()
            def __getattr__(self, name):
                return getattr(self.conn, name)
            def execute(self, sql, *args):
                cursor = self.conn.execute(sql, *args)
                if sql.lstrip().upper().startswith(('CREATE ', 'INSERT INTO SCHEMA_MIGRATIONS', 'PRAGMA USER_VERSION =')):
                    self.count += 1
                    if self.count == self.failure:
                        raise OSError('simulated disk failure after write')
                return cursor

        for step in range(1, 10):  # unique index + six tables + ledger + version
            with self.subTest(step=step):
                def open_fault(path, *, writable=False):
                    conn = opener(path, writable=writable)
                    return FaultConnection(conn, step) if writable else conn
                with patch.object(governance, '_existing_database', side_effect=open_fault):
                    with self.assertRaisesRegex(governance.DatabaseGovernanceError, '事务已回滚'):
                        migrate_synthetic(self.path, self.backups)
                self.assertEqual(original_inventory, inventory_database(self.path))
        migrate_synthetic(self.path, self.backups)
        self.assertEqual(snapshot(self.path)['schema_version'], PILOT_MIGRATIONS[-1].version)

    def test_process_exit_during_ddl_recovers_without_partial_schema(self):
        governance.apply_migrations(self.path, self.backups)
        before = inventory_database(self.path)
        code = """
import os, sqlite3, sys
from pilot_schema import create_identity_foundation
conn = sqlite3.connect(sys.argv[1])
conn.execute('BEGIN IMMEDIATE')
class Interrupted:
    def execute(self, sql):
        conn.execute(sql)
        if 'CREATE TABLE users' in sql:
            os._exit(73)
create_identity_foundation(Interrupted())
"""
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]))
        result = subprocess.run([sys.executable, '-c', code, str(self.path)], env=env,
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 73, result.stderr.decode())
        self.assertEqual(before, inventory_database(self.path))
        migrate_synthetic(self.path, self.backups)
        self.assertEqual(snapshot(self.path)['schema_version'], PILOT_MIGRATIONS[-1].version)

    def test_upgrade_preserves_existing_report_snapshot_bytes_and_ledger(self):
        governance.apply_migrations(self.path, self.backups)
        with sqlite3.connect(self.path) as conn:
            conn.execute("""INSERT INTO reports
                (report_id, report_type, generation_mode, status, title,
                 account_scope_json, period_json, configuration_json, facts_snapshot_json,
                 content_snapshot_json, business_rules_version, report_schema_version,
                 application_version, created_at)
                VALUES ('fixture-report', 'single', 'local', 'completed', '虚构历史报告',
                        '[1]', '{ "label": "旧周期" }', '{}', '{ "views": null }',
                        '{ "markdown": "旧正文" }', 'legacy', 1, 'test', '2026-09-01')""")
            conn.execute("INSERT INTO report_accounts VALUES ('fixture-report', 1, '虚构旧账号名')")
        before = inventory_database(self.path)
        migrate_synthetic(self.path, self.backups)
        after = snapshot(self.path)
        for name in ['reports', 'report_accounts', 'notes', 'accounts']:
            self.assertEqual(before['tables'][name], after['tables'][name])
        self.assertEqual(before['tables']['schema_migrations']['rows'],
                         [row for row in after['tables']['schema_migrations']['rows']
                          if row['id_sha256'] in {r['id_sha256'] for r in before['tables']['schema_migrations']['rows']}])

    def test_foreign_keys_prevent_cross_account_or_cross_workspace_identity(self):
        migrate_synthetic(self.path, self.backups)
        seed_ownership(self.path)
        with closing(synthetic_connection(self.path)) as conn:
            for values in [(11, 2, 'w-b'), (11, 1, 'w-b'), (999, 1, 'w-a')]:
                with self.subTest(values=values), self.assertRaises(sqlite3.IntegrityError):
                    conn.execute('''INSERT INTO note_identities
                        (note_id, account_id, workspace_id, platform, identity_status)
                        VALUES (?, ?, ?, 'xiaohongshu', 'unknown')''', values)
                conn.rollback()

    def test_constraints_reject_bad_memberships_identity_states_and_review_scope(self):
        migrate_synthetic(self.path, self.backups)
        seed_ownership(self.path)
        identity.record_identity(self.path, 'issuer:user-a', 11, platform_note_id=ID_A)
        statements = [
            ("INSERT INTO workspace_memberships VALUES ('w-a','u-b','admin')", ()),
            ("INSERT INTO workspace_memberships VALUES ('w-a','absent','member')", ()),
            ("INSERT INTO account_workspaces VALUES (1,'w-b')", ()),
            ("UPDATE note_identities SET canonical_url=NULL WHERE note_id=11", ()),
            ("UPDATE note_identities SET platform_note_id='' WHERE note_id=11", ()),
            ("UPDATE note_identities SET identity_status='unknown' WHERE note_id=11", ()),
            ("INSERT INTO migration_review_items(workspace_id,entity_type,entity_id,reason_code,candidate_json) VALUES ('w-b','note',11,'conflict','{}')", ()),
            ("UPDATE account_workspaces SET workspace_id='w-b' WHERE account_id=1", ()),
            ("UPDATE notes SET account_id=2 WHERE id=11", ()),
        ]
        with closing(synthetic_connection(self.path)) as conn:
            for sql, values in statements:
                with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(sql, values)
                conn.rollback()
        self.assertEqual(snapshot(self.path)['foreign_key_violations'], [])

    def test_backup_restore_preserves_ownership_identity_reviews_and_original_text(self):
        migrate_synthetic(self.path, self.backups)
        seed_ownership(self.path)
        identity.record_identity(self.path, 'issuer:user-a', 11, platform_note_id=ID_A)
        identity.record_identity(self.path, 'issuer:user-a', 12, platform_note_id=ID_A)
        before = snapshot(self.path)
        backup, _, _ = governance.create_backup(self.path, self.backups)
        with closing(synthetic_connection(self.path)) as conn, conn:
            conn.execute("UPDATE workspaces SET name='changed' WHERE id='w-a'")
        governance.restore_backup(backup, self.path, self.backups, confirm=True)
        self.assertEqual(before, snapshot(self.path))
        with self.assertRaises(identity.ResourceNotFound):
            identity.read_note(self.path, 'issuer:user-b', 11)


class PilotIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'synthetic.db'
        initialize_synthetic(self.path)
        migrate_synthetic(self.path, self.root / 'backups')
        seed_ownership(self.path)

    def test_accounts_and_notes_are_scoped_to_authenticated_subject(self):
        for subject, accounts, allowed, denied in [
            ('issuer:user-a', [1, 4], 11, 21), ('issuer:user-b', [2], 21, 11),
        ]:
            with self.subTest(subject=subject):
                self.assertEqual([a['id'] for a in identity.list_accounts(self.path, subject)], accounts)
                self.assertEqual(identity.read_note(self.path, subject, allowed)['id'], allowed)
                for note_id in [denied, 31, 999]:
                    with self.assertRaises(identity.ResourceNotFound):
                        identity.read_note(self.path, subject, note_id)

    def test_unknown_subject_and_sql_injection_do_not_grant_access(self):
        for subject in ['absent', "issuer:user-a' OR 1=1 --"]:
            self.assertEqual(identity.list_accounts(self.path, subject), [])
            with self.assertRaises(identity.ResourceNotFound):
                identity.read_note(self.path, subject, 11)

    def test_unauthorized_identity_write_does_not_change_any_data(self):
        before = snapshot(self.path)
        with self.assertRaises(identity.ResourceNotFound):
            identity.record_identity(self.path, 'issuer:user-b', 11, platform_note_id=ID_A)
        self.assertEqual(before, snapshot(self.path))
        with self.assertRaises(identity.ResourceNotFound):
            identity.match_note(self.path, 'issuer:user-b', 1, platform_note_id=ID_A)

    def test_membership_revocation_is_effective_on_next_request(self):
        self.assertEqual(identity.read_note(self.path, 'issuer:user-a', 11)['id'], 11)
        with closing(synthetic_connection(self.path)) as conn, conn:
            conn.execute("DELETE FROM workspace_memberships WHERE user_id='u-a'")
        with self.assertRaises(identity.ResourceNotFound):
            identity.record_identity(self.path, 'issuer:user-a', 11, platform_note_id=ID_A)

    def test_duplicate_registration_and_match_do_not_duplicate_or_change_notes(self):
        before = snapshot(self.path)['tables']['notes']
        first = identity.record_identity(self.path, 'issuer:user-a', 11, url=URL_A + '?xsec_token=never-store')
        second = identity.record_identity(self.path, 'issuer:user-a', 11, platform_note_id=ID_A)
        self.assertEqual(first, second)
        result = identity.match_note(self.path, 'issuer:user-a', 1, url=URL_A)
        self.assertEqual(result, {'status': 'identity_match', 'note_ids': [11]})
        self.assertEqual(snapshot(self.path)['tables']['note_identities']['count'], 1)
        self.assertEqual(before, snapshot(self.path)['tables']['notes'])
        with closing(synthetic_connection(self.path)) as conn:
            self.assertEqual(conn.execute('SELECT canonical_url FROM note_identities').fetchone()[0], URL_A)

    def test_identity_is_unique_within_account_but_not_across_accounts_or_users(self):
        for subject, note_id in [('issuer:user-a', 11), ('issuer:user-b', 21), ('issuer:user-a', 41)]:
            self.assertEqual(identity.record_identity(self.path, subject, note_id, url=URL_A)['status'], 'known')
        for subject, account_id, note_id in [('issuer:user-a', 1, 11), ('issuer:user-b', 2, 21), ('issuer:user-a', 4, 41)]:
            self.assertEqual(identity.match_note(self.path, subject, account_id, url=URL_A)['note_ids'], [note_id])

    def test_collision_is_durable_idempotent_review_not_merge(self):
        identity.record_identity(self.path, 'issuer:user-a', 11, url=URL_A)
        before = snapshot(self.path)['tables']['notes']
        for _ in range(2):
            result = identity.record_identity(self.path, 'issuer:user-a', 12, url=URL_A)
            self.assertEqual(result['reason'], 'duplicate_identity')
        reviews = identity.list_reviews(self.path, 'issuer:user-a', 1)
        self.assertEqual(len(reviews), 1)
        self.assertEqual(json.loads(reviews[0]['candidate_json'])['existing_note_id'], 11)
        self.assertEqual(identity.match_note(self.path, 'issuer:user-a', 1, url=URL_A)['status'], 'review')
        self.assertEqual(before, snapshot(self.path)['tables']['notes'])
        self.assertEqual(identity.list_reviews(self.path, 'issuer:user-b', 2), [])
        with self.assertRaises(identity.ResourceNotFound):
            identity.list_reviews(self.path, 'issuer:user-b', 1)

    def test_known_identity_cannot_be_overwritten(self):
        identity.record_identity(self.path, 'issuer:user-a', 11, url=URL_A)
        result = identity.record_identity(self.path, 'issuer:user-a', 11, platform_note_id=ID_B)
        self.assertEqual(result['reason'], 'existing_identity_mismatch')
        with closing(synthetic_connection(self.path)) as conn:
            row = conn.execute('SELECT * FROM note_identities WHERE note_id=11').fetchone()
            self.assertEqual((row['platform_note_id'], row['identity_status']), (ID_A, 'known'))

    def test_missing_identity_stays_null_and_legacy_match_is_account_scoped(self):
        result = identity.record_identity(self.path, 'issuer:user-a', 11)
        self.assertEqual(result['status'], 'unknown')
        with closing(synthetic_connection(self.path)) as conn:
            self.assertIsNone(conn.execute('SELECT platform_note_id FROM note_identities').fetchone()[0])
        result = identity.match_note(self.path, 'issuer:user-a', 1, title='同名笔记', publish_date='2026-09-01')
        self.assertEqual(result, {'status': 'legacy_match', 'note_ids': [11]})

    def test_ambiguous_legacy_match_requires_review(self):
        with closing(synthetic_connection(self.path)) as conn, conn:
            conn.execute("UPDATE notes SET title='同名笔记', publish_date='2026-09-01' WHERE id=12")
        result = identity.match_note(self.path, 'issuer:user-a', 1, title='同名笔记', publish_date='2026-09-01')
        self.assertEqual(result, {'status': 'review', 'note_ids': [11, 12]})

    def test_new_identity_never_matches_different_known_identity_by_title(self):
        identity.record_identity(self.path, 'issuer:user-a', 11, url=URL_A)
        result = identity.match_note(self.path, 'issuer:user-a', 1, platform_note_id=ID_B,
                                     title='同名笔记', publish_date='2026-09-01')
        self.assertEqual(result, {'status': 'unmatched', 'note_ids': []})

    def test_new_identity_with_legacy_candidate_needs_review_before_binding(self):
        result = identity.match_note(self.path, 'issuer:user-a', 1, url=URL_A,
                                     title='同名笔记', publish_date='2026-09-01')
        self.assertEqual(result, {'status': 'review', 'note_ids': [11]})
        self.assertEqual(snapshot(self.path)['tables']['note_identities']['count'], 0)

    def test_unknown_shortlink_invalid_host_and_mismatching_ids_are_reviewed(self):
        cases = [
            {'url': 'https://xhslink.com/example'},
            {'url': 'https://www.xiaohongshu.com.evil.test/explore/' + ID_A},
            {'url': 'https://evil.test@www.xiaohongshu.com/explore/' + ID_A},
            {'url': URL_A, 'platform_note_id': ID_B},
            {'platform_note_id': 'not-an-id'},
            {'url': URL_A.replace('https:', 'http:')},
            {'url': URL_A.replace('/explore/', '/user/profile/')},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assertEqual(identity.record_identity(self.path, 'issuer:user-a', 12, **case)['status'], 'review')
        reviews = identity.list_reviews(self.path, 'issuer:user-a', 1)
        self.assertEqual(len(reviews), len(cases))
        self.assertNotIn('https', json.dumps(reviews))
        self.assertEqual(identity.record_identity(self.path, 'issuer:user-a', 12, url=URL_A)['reason'], 'pending_review')

    def test_alternate_detail_path_and_uppercase_id_are_canonicalized(self):
        url = 'https://www.xiaohongshu.com/discovery/item/' + ID_A.upper() + '?source=share'
        self.assertEqual(identity.parse_identity(url=url), (ID_A, None))

    def test_concurrent_identity_collision_preserves_both_notes(self):
        before = snapshot(self.path)['tables']['notes']
        def register(note_id):
            return identity.record_identity(self.path, 'issuer:user-a', note_id, url=URL_A)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(register, [11, 12]))
        self.assertEqual(sorted(row['status'] for row in results), ['known', 'review'])
        self.assertEqual(len(identity.list_reviews(self.path, 'issuer:user-a', 1)), 1)
        self.assertEqual(before, snapshot(self.path)['tables']['notes'])
        self.assertEqual(snapshot(self.path)['foreign_key_violations'], [])

    def test_review_write_failure_rolls_back_identity_and_review_together(self):
        identity.record_identity(self.path, 'issuer:user-a', 11, url=URL_A)
        before = snapshot(self.path)
        original = identity._review
        def fail_after_review(*args):
            original(*args)
            raise OSError('simulated write failure')
        with patch.object(identity, '_review', side_effect=fail_after_review):
            with self.assertRaises(OSError):
                identity.record_identity(self.path, 'issuer:user-a', 12, url=URL_A)
        self.assertEqual(before, snapshot(self.path))
        self.assertEqual(identity.record_identity(self.path, 'issuer:user-a', 12, url=URL_A)['status'], 'review')

    def test_committed_identity_can_be_retried_after_response_loss(self):
        identity.record_identity(self.path, 'issuer:user-a', 11, url=URL_A)
        before = snapshot(self.path)
        # A new invocation/connection stands in for the client retry after a lost response.
        self.assertEqual(identity.record_identity(self.path, 'issuer:user-a', 11, url=URL_A)['status'], 'known')
        self.assertEqual(before, snapshot(self.path))

    def test_http_subject_is_from_auth_not_client_supplied_user_or_workspace(self):
        with TestClient(test_app(self.path)) as client:
            a, b = {'Authorization': 'Bearer synthetic-a'}, {'Authorization': 'Bearer synthetic-b'}
            self.assertEqual(client.get('/notes/11').status_code, 401)
            self.assertEqual(client.get('/notes/11', headers=a).status_code, 200)
            self.assertEqual(client.get('/notes/11?user_id=u-a&workspace_id=w-a', headers=b).status_code, 404)
            absent = client.get('/notes/999', headers=b)
            denied = client.get('/notes/11', headers=b)
            self.assertEqual(absent.json(), denied.json())
            self.assertEqual(client.post('/notes/11/identity', headers=b, json={'url': URL_A}).status_code, 404)
            self.assertEqual(client.post('/notes/11/identity', headers=b,
                                        json={'url': URL_A, 'user_id': 'u-a', 'workspace_id': 'w-a'}).status_code, 422)
            self.assertEqual(client.post('/notes/11/identity', headers=a, json={'url': URL_A}).status_code, 200)
            self.assertEqual([row['id'] for row in client.get('/accounts', headers=b).json()], [2])


if __name__ == '__main__':
    unittest.main()
