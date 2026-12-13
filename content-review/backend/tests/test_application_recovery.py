"""New application faults exercised on fictional databases only."""
from contextlib import closing
from pathlib import Path
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import db_governance as governance
from db_inventory import inventory_database
from application_migrations import MIGRATIONS,MANIFEST
from application_db import ApplicationTarget
from application_recovery import restore_application
from test_application_foundation import application_fixture
from test_pilot_imports import text_source
import pilot_imports as imports
import pilot_identity as identity
import pilot_metrics as metrics
import pilot_materials as materials


def inventory(path):return inventory_database(path,migrations=MIGRATIONS,manifest_path=MANIFEST)


class ApplicationRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.target,self.proof=application_fixture(self.root)
        self.subject=self.proof['owner']['subject']

    def test_conversion_replay_and_cold_restore_continue_receipts(self):
        before=inventory(self.target.path)
        for _ in range(2):
            identity.record_identity(self.target,self.subject,1)
            metrics.capture_legacy(self.target,self.subject,1)
            materials.capture_legacy(self.target,self.subject,1)
        self.assertEqual(before,inventory(self.target.path))
        preview=imports.preview_import(self.target,self.subject,1,mode='text',source=text_source())
        b=preview['batch'];kw=dict(batch_id=b['batch_id'],preview_sha256=b['preview_sha256'],confirmed=True)
        receipt=imports.confirm_import(self.target,self.subject,1,**kw)
        saved=inventory(self.target.path)
        backup,_,_=governance.create_backup(self.target.path,self.root/'backups')
        extra=imports.preview_import(self.target,self.subject,1,mode='text',source=text_source('虚构后续写入'))
        e=extra['batch'];imports.confirm_import(self.target,self.subject,1,batch_id=e['batch_id'],preview_sha256=e['preview_sha256'],confirmed=True)
        restore_application(backup,self.target.path,self.root/'backups',confirm=True)
        self.assertEqual(saved,inventory(self.target.path))
        self.assertEqual(receipt,imports.confirm_import(self.target,self.subject,1,**kw))
        self.assertEqual(saved,inventory(self.target.path))

    def test_simultaneous_receipt_confirmation_has_one_result(self):
        preview=imports.preview_import(self.target,self.subject,1,mode='text',source=text_source())
        b=preview['batch'];kw=dict(batch_id=b['batch_id'],preview_sha256=b['preview_sha256'],confirmed=True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(imports.confirm_import,self.target,self.subject,1,**kw) for _ in range(2)]
            results=[f.result() for f in futures]
        self.assertEqual(results[0],results[1])
        with closing(self.target.connect()) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM import_receipts').fetchone()[0],1)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM import_records').fetchone()[0],1)

    def test_each_new_migration_interrupt_rolls_back_and_can_resume(self):
        source=self.root/'source.db'
        (self.root/'pilot_schema.py').write_bytes((Path(__file__).resolve().parents[1]/'pilot_schema.py').read_bytes())
        for version in (7,8,9,10):
            for failure in ('exception','exit'):
                with self.subTest(version=version,failure=failure):
                    target=self.root/f'fault-{version}-{failure}.db'
                    with closing(sqlite3.connect(source)) as src,closing(sqlite3.connect(target)) as dst:src.backup(dst)
                    manifest=json.loads(MANIFEST.read_text());manifest['migrations']=manifest['migrations'][:version-1]
                    prefix=self.root/f'manifest-{version}.json';prefix.write_text(json.dumps(manifest))
                    governance.apply_migrations(target,self.root/'backups',migrations=MIGRATIONS[:version-1],manifest_path=prefix)
                    before=inventory_database(target,migrations=MIGRATIONS[:version-1],manifest_path=prefix)
                    code='''
import os,sqlite3,sys
from contextlib import closing
from application_migrations import MIGRATIONS
with closing(sqlite3.connect(sys.argv[1])) as conn:
 conn.execute('BEGIN IMMEDIATE')
 MIGRATIONS[int(sys.argv[2])-1].up(conn)
 conn.execute('PRAGMA user_version='+sys.argv[2])
 if sys.argv[3]=='exit':os._exit(73)
 raise RuntimeError('injected failure before commit')
'''
                    process=subprocess.run([sys.executable,'-c',code,str(target),str(version),failure],cwd=Path(__file__).resolve().parents[1],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                    self.assertNotEqual(process.returncode,0)
                    self.assertEqual(before,inventory_database(target,migrations=MIGRATIONS[:version-1],manifest_path=prefix))
                    governance.apply_migrations(target,self.root/'backups',migrations=MIGRATIONS,manifest_path=MANIFEST)
                    with closing(ApplicationTarget(target).connect()) as conn:self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_restore_rejects_active_write_lock_and_tampered_backup(self):
        backup,_,_=governance.create_backup(self.target.path,self.root/'backups')
        with closing(self.target.connect()) as conn:
            conn.execute('BEGIN IMMEDIATE')
            with self.assertRaises(governance.DatabaseGovernanceError):restore_application(backup,self.target.path,self.root/'backups',confirm=True)
            conn.rollback()
        before=inventory(self.target.path)
        with backup.open('ab') as out:out.write(b'tampered')
        with self.assertRaises(governance.DatabaseGovernanceError):restore_application(backup,self.target.path,self.root/'backups',confirm=True)
        self.assertEqual(before,inventory(self.target.path))

    def test_wrong_target_is_rejected_even_when_both_are_valid(self):
        backup,_,_=governance.create_backup(self.target.path,self.root/'backups')
        other=self.root/'other.db'
        with closing(sqlite3.connect(self.target.path)) as src,closing(sqlite3.connect(other)) as dst:src.backup(dst)
        before=inventory(other)
        with self.assertRaises(governance.DatabaseGovernanceError):restore_application(backup,other,self.root/'backups',confirm=True)
        self.assertEqual(before,inventory(other))
