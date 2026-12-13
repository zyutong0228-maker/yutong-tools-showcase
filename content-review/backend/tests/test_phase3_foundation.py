"""Phase 3.0/3.1 checks on synthetic databases only; no application startup."""

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import db_governance as governance
import migration_integrity as integrity
from db_inventory import inventory_database
from db_migrations import MIGRATIONS, Migration


class Phase3FoundationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.database = self.root / "synthetic.db"
        self.backups = self.root / "backups"
        with sqlite3.connect(self.database) as conn:
            conn.execute('CREATE TABLE sample (id INTEGER PRIMARY KEY, metric, body TEXT, raw BLOB)')
            conn.executemany('INSERT INTO sample VALUES (?, ?, ?, ?)', [
                (3, None, '正文\n保留', b'\x00\xff'), (1, 0, '', b''), (2, -2, '{ "a": 1 }', None),
            ])

    def migrate(self):
        return governance.apply_migrations(self.database, self.backups)

    def sql(self, statement):
        with sqlite3.connect(self.database) as conn:
            conn.execute(statement)

    def assert_rejected_without_write(self, pattern):
        before = self.database.read_bytes()
        backups = list(self.backups.glob('*'))
        with self.assertRaisesRegex(governance.DatabaseGovernanceError, pattern):
            self.migrate()
        self.assertEqual(before, self.database.read_bytes())
        self.assertEqual(backups, list(self.backups.glob('*')))

    def test_legacy_checksum_values_are_preserved(self):
        self.migrate()
        before = self.database.read_bytes()
        status = governance.get_status(self.database)
        for migration, row in zip(MIGRATIONS, status.applied):
            expected = hashlib.sha256(f'{migration.version}:{migration.name}'.encode()).hexdigest()
            self.assertEqual(row['checksum'], expected)
        self.migrate()
        self.assertEqual(before, self.database.read_bytes())

    def test_missing_ledger_record_is_rejected(self):
        self.migrate()
        self.sql('DELETE FROM schema_migrations WHERE version=1')
        self.assert_rejected_without_write('缺项')

    def test_user_version_ahead_of_ledger_is_rejected(self):
        governance.apply_migrations(self.database, self.backups, migrations=MIGRATIONS[:1])
        self.sql('PRAGMA user_version=2')
        self.assert_rejected_without_write('缺项')

    def test_user_version_behind_ledger_is_rejected(self):
        self.migrate()
        self.sql('PRAGMA user_version=1')
        self.assert_rejected_without_write('不一致')

    def test_positive_version_without_ledger_is_rejected(self):
        self.sql('PRAGMA user_version=1')
        self.assert_rejected_without_write('不一致')

    def test_zero_version_with_empty_ledger_is_rejected(self):
        with sqlite3.connect(self.database) as conn:
            MIGRATIONS[0].up(conn)
        self.assert_rejected_without_write('不一致')

    def test_unknown_future_version_is_rejected(self):
        self.sql('PRAGMA user_version=99')
        self.assert_rejected_without_write('超出')

    def test_corrupt_checksum_is_rejected(self):
        self.migrate()
        self.sql("UPDATE schema_migrations SET checksum='bad' WHERE version=2")
        self.assert_rejected_without_write('账本摘要')

    def test_wrong_name_is_rejected(self):
        self.migrate()
        self.sql("UPDATE schema_migrations SET name='changed' WHERE version=1")
        self.assert_rejected_without_write('注册表')

    def test_malformed_ledger_is_actionable_error(self):
        self.sql('CREATE TABLE schema_migrations (version INTEGER)')
        self.sql('PRAGMA user_version=1')
        self.assert_rejected_without_write('结构无法识别')

    def test_registry_gaps_and_duplicate_versions_are_rejected(self):
        for registry in [(MIGRATIONS[1],), (MIGRATIONS[0], MIGRATIONS[0])]:
            with self.subTest(registry=registry), self.assertRaises(governance.DatabaseGovernanceError):
                governance.get_status(self.database, registry)

    def test_content_drift_is_rejected_before_backup(self):
        original = integrity.inspect.getsource
        def changed(function):
            return original(function) + '\n# changed SQL\n'
        with patch.object(integrity.inspect, 'getsource', changed):
            self.assert_rejected_without_write('内容摘要不一致')

    def test_manifest_missing_or_corrupt_fails_closed(self):
        missing = self.root / 'missing.json'
        with patch.object(integrity, 'MANIFEST_PATH', missing):
            self.assert_rejected_without_write('冻结清单')
        missing.write_text('{bad json')
        with patch.object(integrity, 'MANIFEST_PATH', missing):
            self.assert_rejected_without_write('冻结清单')

    def test_new_checksum_covers_dependencies_and_uses_versioned_prefix(self):
        migration = Migration(3, 'example', lambda conn: None)
        entry = {'version': 3, 'name': 'example', 'ledger_algorithm': 'content-v1',
                 'implementation': {'sha256': 'a'}, 'dependencies': {'helper.py': 'b'}}
        first = integrity.migration_checksum(migration, [entry])
        self.assertTrue(first.startswith('sha256:'))
        entry['dependencies']['helper.py'] = 'changed'
        self.assertNotEqual(first, integrity.migration_checksum(migration, [entry]))
        with self.assertRaisesRegex(ValueError, '未纳入'):
            integrity.migration_checksum(migration, [])

    def test_recheck_after_backup_avoids_reexecuting_concurrent_migration(self):
        original = governance.create_backup
        def concurrent(*args, **kwargs):
            backup = original(*args, **kwargs)
            self.migrate()
            return backup
        # A second administrator finishes between the first status read and write lock.
        def once(*args, **kwargs):
            with patch.object(governance, 'create_backup', original):
                return concurrent(*args, **kwargs)
        with patch.object(governance, 'create_backup', side_effect=once):
            status, _ = self.migrate()
        self.assertEqual([row['version'] for row in status.applied], [1, 2])

    def test_inventory_is_read_only_repeatable_and_type_sensitive(self):
        self.migrate()
        before = self.database.read_bytes()
        first = inventory_database(self.database)
        self.assertEqual(first, inventory_database(self.database))
        self.assertEqual(before, self.database.read_bytes())
        table = first['tables']['sample']
        self.assertEqual(table['count'], 3)
        self.assertEqual(table['fields']['metric'], {'null': 1, 'zero': 1, 'negative': 1})
        self.assertEqual(table['identity_mode'], 'primary_key_hash')
        self.assertNotIn('正文', json.dumps(first, ensure_ascii=False))
        self.sql("UPDATE sample SET metric='0' WHERE id=1")
        second = inventory_database(self.database)
        old = {row['id_sha256']: row['sha256'] for row in table['rows']}
        new = {row['id_sha256']: row['sha256'] for row in second['tables']['sample']['rows']}
        self.assertEqual(old.keys(), new.keys())
        self.assertEqual(sum(old[key] != new[key] for key in old), 1)

    def test_snapshot_json_whitespace_and_blob_bytes_are_preserved(self):
        before = inventory_database(self.database)
        self.sql('UPDATE sample SET body=\'{"a":1}\' WHERE id=2')
        self.assertNotEqual(before['semantic_sha256'], inventory_database(self.database)['semantic_sha256'])
        before = inventory_database(self.database)
        self.sql("UPDATE sample SET raw=X'00FE' WHERE id=3")
        self.assertNotEqual(before['semantic_sha256'], inventory_database(self.database)['semantic_sha256'])

    def test_unkeyed_duplicates_and_null_primary_keys_use_multiset(self):
        self.sql('CREATE TABLE unkeyed (value TEXT)')
        self.sql("INSERT INTO unkeyed VALUES ('same'), ('same')")
        self.sql('CREATE TABLE nullable_key (id TEXT PRIMARY KEY, value TEXT)')
        self.sql("INSERT INTO nullable_key VALUES (NULL, 'a'), (NULL, 'b')")
        inventory = inventory_database(self.database)
        for name in ['unkeyed', 'nullable_key']:
            self.assertEqual(inventory['tables'][name]['identity_mode'], 'row_multiset')
            self.assertEqual(len(inventory['tables'][name]['rows']), 2)
        self.assertEqual(*inventory['tables']['unkeyed']['rows'])

    def test_database_filename_uri_characters_are_not_interpreted(self):
        special = self.root / 'synthetic?# name.db'
        special.write_bytes(self.database.read_bytes())
        self.assertEqual(inventory_database(self.database), inventory_database(special))

    def test_backup_version_describes_copied_snapshot(self):
        original = governance.schema_version
        def stale_source(path):
            return 99 if Path(path) == self.database else original(path)
        with patch.object(governance, 'schema_version', side_effect=stale_source):
            backup, _, metadata = governance.create_backup(self.database, self.backups)
        self.assertEqual(metadata['schema_version'], 0)
        self.assertIn('_v0_', backup.name)
        self.assertEqual(governance.verify_backup(backup)['schema_version'], 0)

    def test_backup_restore_inventory_matches_every_row_and_schema(self):
        self.migrate()
        before = inventory_database(self.database)
        backup, _, metadata = governance.create_backup(self.database, self.backups)
        self.assertEqual(before, inventory_database(backup))
        self.assertEqual(metadata['sha256'], governance.verify_backup(backup)['sha256'])
        self.sql("UPDATE sample SET body='changed' WHERE id=3")
        self.assertNotEqual(before, inventory_database(self.database))
        governance.restore_backup(backup, self.database, self.backups, confirm=True)
        self.assertEqual(before, inventory_database(self.database))


if __name__ == '__main__':
    unittest.main()
