"""Synthetic-only observation history: semantic, isolation and recovery counterexamples."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import db_governance as governance
from db_inventory import inventory_database
from migration_integrity import validate_manifest
import pilot_metrics as metrics
from pilot_identity import ResourceNotFound, record_identity
from pilot_schema import PILOT_MANIFEST, PILOT_MIGRATIONS, migrate_synthetic, synthetic_connection
from test_pilot_identity import initialize_synthetic, seed_ownership, snapshot

A = 'issuer:user-a'
B = 'issuer:user-b'
T1 = '2026-09-01T10:00:00+00:00'
T2 = '2026-09-02T10:00:00+00:00'
T3 = '2026-09-03T10:00:00+00:00'


class MetricHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'synthetic.db'
        self.backups = self.root / 'backups'
        initialize_synthetic(self.path)
        migrate_synthetic(self.path, self.backups)
        seed_ownership(self.path)

    def write(self, key='first', **kwargs):
        args = dict(source_record_key=key, metrics={'views': 100}, units_version='fraction-v1',
                    observed_at=T1, time_confidence='reliable', metric_scope='cumulative')
        args.update(kwargs)
        return metrics.record_observation(self.path, A, 11, **args)

    def at(self, time, **kwargs):
        return metrics.read_as_of(self.path, A, 11, as_of=time, metric_scope='cumulative', **kwargs)

    def test_100_then_300_retains_both_and_does_not_change_original_tables(self):
        before = snapshot(self.path)
        first = self.write()
        second = self.write('second', metrics={'views': 300}, observed_at=T2)
        self.assertEqual([r['views'] for r in metrics.read_history(self.path, A, 11)['reliable']], [100, 300])
        self.assertNotEqual(first['id'], second['id'])
        after = snapshot(self.path)
        for name in before['tables']:
            if name != 'note_metric_observations':
                self.assertEqual(before['tables'][name], after['tables'][name], name)

    def test_null_zero_negative_followers_and_explicit_unit_conversion(self):
        for unit, rate in [('fraction-v1', .25), ('percent-v1', 25)]:
            row = self.write(unit, units_version=unit,
                             metrics={'views': None, 'likes': 0, 'new_followers': -5, 'cover_click_rate': rate})
            self.assertIsNone(row['views'])
            self.assertEqual((row['likes'], row['new_followers'], row['cover_click_rate']), (0, -5, .25))
            self.assertEqual(json.loads(row['raw_metrics_json'])['metrics']['cover_click_rate'], rate)
            self.assertEqual(json.loads(row['raw_metrics_json'])['units_version'], unit)
        self.assertEqual(self.write('small-percent', units_version='percent-v1', metrics={'cover_click_rate': .25})['cover_click_rate'], .0025)

    def test_invalid_inputs_leave_no_partial_history(self):
        cases = [{'metrics': {key: -1}} for key in metrics.METRICS if key != 'new_followers']
        cases += [{'metrics': {'views': value}} for value in [True, '3', 1.5, 2**63, 10**1000, float('nan'), float('inf')]]
        cases += [{'metrics': {'avg_view_duration': 10**1000}}, {'metrics': {'typo': 1}}, {'units_version': 'guess'}, {'source_record_key': ''},
                  {'metrics': {'cover_click_rate': 1.01}}, {'observed_at': '2026-09-01'},
                  {'observed_at': None}, {'time_confidence': 'inferred'}, {'metric_scope': 'guess'},
                  {'period_start': T1}, {'metric_scope': 'period'},
                  {'metric_scope': 'period', 'period_start': T2, 'period_end': T1},
                  {'metric_scope': 'period', 'period_start': T1, 'period_end': T2}]
        before = snapshot(self.path)
        for args in cases:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.write(**args)
        self.assertEqual(before, snapshot(self.path))

    def test_retry_conflict_and_same_key_for_other_note(self):
        first = self.write()
        self.assertEqual(first, self.write())
        for args in [{'metrics': {'views': 300}}, {'source_batch_id': 'another'}, {'observed_at': T2}]:
            with self.subTest(args=args), self.assertRaises(metrics.ObservationConflict):
                self.write(**args)
        with self.assertRaises(metrics.ObservationConflict):
            metrics.record_observation(self.path, A, 12, source_record_key='first', metrics={'views': 100}, units_version='fraction-v1')
        other = metrics.record_observation(self.path, B, 21, source_record_key='first', metrics={'views': 9}, units_version='fraction-v1')
        self.assertNotEqual(other['workspace_id'], first['workspace_id'])

    def test_concurrent_same_key_returns_one_persistent_record(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(lambda _: self.write(), range(2)))
        self.assertEqual(rows[0], rows[1])
        self.assertEqual(snapshot(self.path)['tables']['note_metric_observations']['count'], 1)

    def test_legacy_exact_values_unknown_semantics_and_repeat_after_projection_changes(self):
        with closing(synthetic_connection(self.path)) as conn, conn:
            conn.execute('''UPDATE notes SET views=NULL, likes=0, new_followers=-4,
                impressions=-8, cover_click_rate=25, record_date='unknown old date' WHERE id=11''')
        before = snapshot(self.path)['tables']['notes']
        row = metrics.capture_legacy(self.path, A, 11)
        self.assertEqual((row['views'], row['likes'], row['new_followers'], row['impressions'], row['cover_click_rate']),
                         (None, 0, -4, -8, 25))
        self.assertEqual(row['legacy_record_date'], 'unknown old date')
        self.assertEqual((row['observed_at'], row['metric_scope'], row['units_version']), (None, 'unknown', 'legacy-notes-v1'))
        with closing(synthetic_connection(self.path)) as conn:
            note = conn.execute('SELECT * FROM notes WHERE id=11').fetchone()
            for key in metrics.METRICS:
                self.assertEqual(row[key], note[key])
        self.assertEqual(before, snapshot(self.path)['tables']['notes'])
        with closing(synthetic_connection(self.path)) as conn, conn:
            conn.execute('UPDATE notes SET views=999 WHERE id=11')
        self.assertEqual(row, metrics.capture_legacy(self.path, A, 11))
        self.assertEqual(len(metrics.read_history(self.path, A, 11)['legacy']), 1)
        self.assertEqual(self.at('2099-01-01T00:00:00Z')['status'], 'missing')

    def test_as_of_excludes_later_import_and_future_observation(self):
        with patch.object(metrics, '_utc_now', return_value=metrics._timestamp(T1)):
            first = self.write()
            self.write('future', observed_at=T3, metrics={'views': 999})
        with patch.object(metrics, '_utc_now', return_value=metrics._timestamp(T3)):
            self.write('late-import', observed_at=T2, metrics={'views': 200})
        self.assertEqual(self.at(T2)['observation']['id'], first['id'])
        self.assertEqual(self.at('2026-09-01T09:59:59Z')['status'], 'missing')
        self.assertEqual(self.at(T3)['observation']['views'], 999)
        self.assertEqual(self.at('2026-09-01T18:00:00+08:00')['observation']['id'], first['id'])

    def test_unknown_time_or_scope_never_masquerades_as_reliable_history(self):
        with patch.object(metrics, '_utc_now', return_value=metrics._timestamp(T1)):
            self.write('unknown-date', observed_at=None, time_confidence='unknown')
            self.write('untrusted-date', time_confidence='unknown')
            self.write('unknown-scope', metric_scope='unknown')
        self.assertEqual(len(metrics.read_history(self.path, A, 11)['unknown']), 3)
        self.assertEqual(self.at(T3)['status'], 'missing')

    def test_period_read_requires_exact_interval_and_does_not_replace_cumulative(self):
        with patch.object(metrics, '_utc_now', return_value=metrics._timestamp(T2)):
            cumulative = self.write()
            period = self.write('period', metric_scope='period', period_start=T1, period_end=T2, observed_at=T2)
        self.assertEqual(self.at(T3)['observation']['id'], cumulative['id'])
        row = metrics.read_as_of(self.path, A, 11, as_of=T3, metric_scope='period', period_start=T1, period_end=T2)
        self.assertEqual(row['observation']['id'], period['id'])
        self.assertEqual(metrics.read_as_of(self.path, A, 11, as_of=T3, metric_scope='period', period_start=T1, period_end=T3)['status'], 'missing')

    def test_authorization_for_all_services_and_membership_revocation(self):
        self.write()
        before = snapshot(self.path)
        for subject, note_id in [(B, 11), (A, 21), (A, 31), (A, 999), ('absent', 11), ('', 11)]:
            calls = [lambda: metrics.read_history(self.path, subject, note_id),
                     lambda: metrics.capture_legacy(self.path, subject, note_id),
                     lambda: metrics.read_as_of(self.path, subject, note_id, as_of=T3, metric_scope='cumulative'),
                     lambda: metrics.record_observation(self.path, subject, note_id, source_record_key='bad', metrics={}, units_version='fraction-v1')]
            for call in calls:
                with self.subTest(subject=subject, note_id=note_id), self.assertRaises(ResourceNotFound):
                    call()
        self.assertEqual(before, snapshot(self.path))
        with closing(synthetic_connection(self.path)) as conn, conn:
            conn.execute("DELETE FROM workspace_memberships WHERE user_id='u-a'")
        with self.assertRaises(ResourceNotFound):
            metrics.read_history(self.path, A, 11)

    def test_database_rejects_updates_deletes_replaces_and_cross_scope_inserts(self):
        row = self.write()
        before = snapshot(self.path)
        with closing(synthetic_connection(self.path)) as conn:
            statements = [('UPDATE note_metric_observations SET views=300', ()),
                          ('DELETE FROM note_metric_observations', ())]
            for field, value in [('account_id', 2), ('workspace_id', 'w-b'), ('note_id', 999), ('views', -1), ('cover_click_rate', 2)]:
                changed = dict(row, id=99, source_record_key='invalid')
                changed[field] = value
                statements.append((f'INSERT INTO note_metric_observations ({",".join(changed)}) VALUES ({",".join("?" for _ in changed)})', tuple(changed.values())))
            statements.append((f'INSERT OR REPLACE INTO note_metric_observations ({",".join(row)}) VALUES ({",".join("?" for _ in row)})', tuple(row.values())))
            for sql, values in statements:
                with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(sql, values)
                conn.rollback()
        self.assertEqual(before, snapshot(self.path))

    def test_insert_failure_rolls_back_and_retry_succeeds(self):
        original = metrics._insert
        def fail(*args):
            original(*args)
            raise OSError('simulated failure after insert')
        before = snapshot(self.path)
        for call in [self.write, lambda: metrics.capture_legacy(self.path, A, 11)]:
            with patch.object(metrics, '_insert', side_effect=fail), self.assertRaises(OSError):
                call()
            self.assertEqual(before, snapshot(self.path))
        self.write()
        metrics.capture_legacy(self.path, A, 11)

    def test_backup_restore_reproduces_entire_inventory_and_read_model(self):
        self.write()
        metrics.capture_legacy(self.path, A, 11)
        before = snapshot(self.path)
        history = metrics.read_history(self.path, A, 11)
        backup, _, _ = governance.create_backup(self.path, self.backups)
        self.write('second')
        governance.restore_backup(backup, self.path, self.backups, confirm=True)
        self.assertEqual(before, snapshot(self.path))
        self.assertEqual(history, metrics.read_history(self.path, A, 11))
        record_identity(self.path, A, 11, platform_note_id='a' * 24)

    def test_history_index_is_used(self):
        with closing(synthetic_connection(self.path)) as conn:
            plan = conn.execute('EXPLAIN QUERY PLAN SELECT * FROM note_metric_observations WHERE workspace_id=? AND note_id=? AND observed_at<=? ORDER BY observed_at DESC, id DESC', ('w-a', 11, T3)).fetchall()
        self.assertIn('idx_observations_history', str([tuple(row) for row in plan]))


class MetricMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'synthetic.db'
        self.backups = self.root / 'backups'
        initialize_synthetic(self.path)
        manifest = json.loads(PILOT_MANIFEST.read_text())
        manifest['migrations'] = manifest['migrations'][:3]
        self.v3_manifest = self.root / 'v3.json'
        self.v3_manifest.write_text(json.dumps(manifest))
        governance.apply_migrations(self.path, self.backups, migrations=PILOT_MIGRATIONS[:3], manifest_path=self.v3_manifest)
        seed_ownership(self.path)

    def old_snapshot(self):
        return inventory_database(self.path, migrations=PILOT_MIGRATIONS[:3], manifest_path=self.v3_manifest)

    def test_v3_to_v4_preserves_all_prior_rows_and_frozen_entries(self):
        before = self.old_snapshot()
        status, _ = migrate_synthetic(self.path, self.backups)
        self.assertEqual(status.current_version, PILOT_MIGRATIONS[-1].version)
        after = snapshot(self.path)
        for name in before['tables']:
            if name != 'schema_migrations':
                self.assertEqual(before['tables'][name], after['tables'][name])
        old_rows = before['tables']['schema_migrations']['rows']
        self.assertEqual(old_rows, [r for r in after['tables']['schema_migrations']['rows'] if r['id_sha256'] in {v['id_sha256'] for v in old_rows}])
        self.assertEqual(validate_manifest(PILOT_MIGRATIONS, PILOT_MANIFEST)[:3], validate_manifest(PILOT_MIGRATIONS[:3], self.v3_manifest))
        contents = self.path.read_bytes()
        self.assertIsNone(migrate_synthetic(self.path, self.backups)[1])
        self.assertEqual(contents, self.path.read_bytes())

    def test_every_v4_write_failure_rolls_back_schema_ledger_and_version(self):
        before = self.old_snapshot()
        opener = governance._existing_database
        class Fault:
            def __init__(self, conn, step):
                self.conn, self.step, self.count = conn, step, 0
            def __getattr__(self, name):
                return getattr(self.conn, name)
            def __enter__(self):
                return self
            def __exit__(self, *args):
                try:
                    return self.conn.__exit__(*args)
                finally:
                    self.conn.close()
            def execute(self, sql, *args):
                result = self.conn.execute(sql, *args)
                if sql.lstrip().upper().startswith(('CREATE ', 'INSERT INTO SCHEMA_MIGRATIONS', 'PRAGMA USER_VERSION =')):
                    self.count += 1
                    if self.count == self.step:
                        raise OSError('simulated failure')
                return result
        for step in range(1, 7):
            def open_fault(path, *, writable=False):
                conn = opener(path, writable=writable)
                return Fault(conn, step) if writable else conn
            with self.subTest(step=step), patch.object(governance, '_existing_database', side_effect=open_fault):
                with self.assertRaises(governance.DatabaseGovernanceError):
                    migrate_synthetic(self.path, self.backups)
            self.assertEqual(before, self.old_snapshot())

    def test_process_exit_during_v4_ddl_recovers_to_v3(self):
        before = self.old_snapshot()
        code = '''
import os, sqlite3, sys
from pilot_schema import create_metric_observations
conn = sqlite3.connect(sys.argv[1])
conn.execute('BEGIN IMMEDIATE')
class Interrupted:
    def execute(self, sql):
        conn.execute(sql)
        if 'CREATE INDEX' in sql:
            os._exit(73)
create_metric_observations(Interrupted())
'''
        result = subprocess.run([sys.executable, '-c', code, str(self.path)],
                                env=dict(os.environ, PYTHONPATH=os.pathsep.join([str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)])),
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 73, result.stderr.decode())
        self.assertEqual(before, self.old_snapshot())
        migrate_synthetic(self.path, self.backups)
        self.assertEqual(snapshot(self.path)['schema_version'], PILOT_MIGRATIONS[-1].version)


if __name__ == '__main__':
    unittest.main()
