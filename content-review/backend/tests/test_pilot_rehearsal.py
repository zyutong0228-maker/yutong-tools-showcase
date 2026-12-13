"""Phase 3.7: test-owned synthetic upgrade, persistence and cold restore rehearsal.

No application entrypoint. --report exports evidence only after every case passes.
Existing production schema/registries and services are never changed here.
"""
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import database
import db_governance as governance
import pilot_compare as compare
import pilot_identity as identity
import pilot_imports as imports
import pilot_materials as materials
import pilot_metrics as metrics
import settings
from db_inventory import inventory_database
from migration_integrity import validate_manifest
from pilot_schema import PILOT_MANIFEST, PILOT_MIGRATIONS, migrate_synthetic, synthetic_connection
from report_service import ReportService
from reports.document import build_document, DEFAULT_SETTINGS
from test_pilot_identity import initialize_synthetic as seed_database, seed_ownership
from test_pilot_compare import execute, rows, confirm
from test_pilot_imports import text_source, excel_source, record
from test_pilot_materials import asset, URL

A, B = 'issuer:user-a', 'issuer:user-b'
SEED = 'fictional-phase37-v1'
ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = {}


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def snap(path):
    inv = compare.inventory(path)
    # Add actual per-ID/per-field hashes without discarding the original values
    # from the all-table inventory. Time metadata remains in the full digest.
    fields = {}
    timing_metadata = {}
    with closing(synthetic_connection(path)) as conn:
        for table, data in inv['tables'].items():
            quoted = '"' + table.replace('"', '""') + '"'
            entries = []
            times = []
            for row in conn.execute('SELECT * FROM ' + quoted):
                row = dict(row)
                time_values = {k:v for k,v in row.items() if k in ('applied_at','created_at','imported_at','committed_at','completed_at','archived_at','expires_at')}
                if time_values:
                    times.append(dict(identity={k:row[k] for k in data['primary_key']}, values=time_values))
                entries.append(dict(identity={k: row[k] for k in data['primary_key']},
                                    fields={k: compare.digest(compare.typed(v)) for k, v in row.items()}))
            if times:
                timing_metadata[table] = times
            fields[table] = sorted(entries, key=lambda v: compare.digest(v))
    return dict(inventory=inv, field_sha256=fields, timing_metadata=timing_metadata)


def manifest_prefix(root, version):
    manifest = json.loads(PILOT_MANIFEST.read_text())
    manifest['migrations'] = manifest['migrations'][:version]
    path = root / ('manifest-v%d.json' % version)
    path.write_text(json.dumps(manifest))
    return path


def migrate_to(path, backups, version, manifest):
    with closing(synthetic_connection(path)):
        pass
    return governance.apply_migrations(path, backups, migrations=PILOT_MIGRATIONS[:version], manifest_path=manifest)


def initialize_synthetic(path):
    # The older seed helper uses sqlite's transaction context, which alone does
    # not close a connection. Explicitly own and close every initializer handle.
    original = sqlite3.connect
    opened = []
    def connect(*args, **kwargs):
        conn = original(*args, **kwargs)
        opened.append(conn)
        return conn
    try:
        with patch.object(sqlite3, 'connect', side_effect=connect):
            seed_database(path)
    finally:
        for conn in opened:
            conn.close()


def comparable_migration_state(path):
    inventory = compare.inventory(path)
    ledger = rows(path, 'SELECT version,name,checksum FROM schema_migrations ORDER BY version')
    return dict(schema=inventory['schema'], ledger=ledger,
                tables={k:v for k,v in inventory['tables'].items() if k != 'schema_migrations'})


def legacy_seed(path):
    execute(path, "UPDATE accounts SET created_at='2026-09-01 00:00:00'")
    execute(path, "UPDATE notes SET record_date='2026-09-01 00:00:00',views=100,likes=0,comments=NULL,new_followers=-3")
    execute(path, "UPDATE notes SET is_hidden=1,publish_date='' WHERE id=12")
    execute(path, "UPDATE notes SET cover_url=? WHERE id=11", (URL + '|' + URL,))
    execute(path, "INSERT INTO account_weekly(account_id,week_date,followers,new_followers) VALUES(1,'2026-09-01',0,-3)")
    execute(path, "INSERT INTO import_records(account_id,mode,source_name) VALUES(1,'text','虚构旧导入')")
    execute(path, '''INSERT INTO reports(report_id,report_type,generation_mode,status,status_before_archive,title,
        account_scope_json,period_json,configuration_json,facts_snapshot_json,content_snapshot_json,
        business_rules_version,report_schema_version,application_version,created_at,archived_at)
        VALUES('fictional-old','single','local','archived','completed','虚构旧报告',
        '{ "accounts": [{"id":1,"name":"虚构旧名"}] }','{ "label": "旧周期" }','{}',
        '{ "views": null }','{ "markdown": "# 虚构旧报告\\n\\n原文  空格" }',
        'legacy',1,'fixture','2026-09-01','2026-09-02')''')
    execute(path, "INSERT INTO report_accounts VALUES('fictional-old',1,'虚构旧名')")


@contextmanager
def closed_governance_connections():
    """sqlite Connection.__exit__ commits but does not close; close on harness exit.

    Only tracks connections returned by the existing governance opener. This is
    test orchestration, not a claim that the shared restore service stops users.
    """
    original = governance._existing_database
    opened = []
    def connect(*args, **kwargs):
        conn = original(*args, **kwargs)
        opened.append(conn)
        return conn
    def close_all():
        for conn in opened:
            conn.close()
        opened.clear()
    try:
        with patch.object(governance, '_existing_database', side_effect=connect):
            yield close_all
    finally:
        close_all()


def cold_restore(root, backup, target, backups, *, active_users=0):
    # Local harness boundary, NOT an authorization layer for the production CLI.
    # Guard protected paths before filesystem access/open, including symlinks.
    for path in (target, backup):
        resolved = Path(path).resolve()
        protected = ROOT / 'data/database'
        if resolved == Path(settings.DB_PATH).resolve() or resolved.is_relative_to(protected.resolve()):
            raise ValueError('protected target')
        if not resolved.is_relative_to(root.resolve()):
            raise ValueError('not owned by rehearsal')
    if not Path(backups).resolve().is_relative_to(root.resolve()):
        raise ValueError('backup directory not owned')
    if active_users:
        raise ValueError('all test users must stop before restore')
    for path in (target, backup):
        with closing(synthetic_connection(path)):
            pass
    with closed_governance_connections():
        return governance.restore_backup(backup, target, backups, confirm=True)


class RehearsalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='fupan-synthetic-phase37-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'synthetic.db'
        self.backups = self.root / 'backups'
        # init_db is explicitly injected by initialize_synthetic, then forbid
        # accidental default connections throughout every rehearsal operation.
        initialize_synthetic(self.path)
        self.default_guard = patch.object(database, 'get_connection', side_effect=AssertionError('default DB connection forbidden'))
        self.default_guard.start()
        self.addCleanup(self.default_guard.stop)
        tracker = closed_governance_connections()
        self.close_governance = tracker.__enter__()
        self.addCleanup(tracker.__exit__, None, None, None)

    def prepare(self):
        migrate_synthetic(self.path, self.backups)
        legacy_seed(self.path)
        seed_ownership(self.path)
        self.convert()

    def convert(self):
        for subject, ids in ((A, (11, 12, 41)), (B, (21,))):
            for note_id in ids:
                identity.record_identity(self.path, subject, note_id)
                metrics.capture_legacy(self.path, subject, note_id)
                materials.capture_legacy(self.path, subject, note_id)

    def preview(self, title, mode='text'):
        source = text_source(title) if mode == 'text' else excel_source([{'笔记标题':title,'发布日期':'2026-10-01','点赞':0,'评论':None,'涨粉':-3}])
        return imports.preview_import(self.path, A, 1, mode=mode, source=source)

    def document(self):
        left = compare.read_view(self.path, A, [1])
        right = compare.read_view(self.path, A, [1], reconstruct=True)
        self.assertEqual(left['rows'], right['rows'])
        notes = [dict(n, id=right['metadata'][key]['id']) for key, n in right['rows'].items()
                 if not n['is_hidden'] and n['publish_date'] and '2026-09-01' <= n['publish_date'][:10] <= '2026-10-07']
        return build_document(notes, {'id':1,'name':'虚构账号甲'},
            dict(label='虚构周期',dateFrom='2026-09-01',dateTo='2026-10-07',timezone='Asia/Shanghai'), DEFAULT_SETTINGS)

    def service(self):
        return ReportService(connect=lambda: synthetic_connection(self.path))

    def child(self, code, *args):
        result = subprocess.run([sys.executable, '-c', code, str(self.path), *map(str,args)],
            cwd=ROOT/'backend', capture_output=True, text=True, timeout=30)
        return result

    def test_01_install_upgrade_matrix_preserves_every_old_field(self):
        results = []
        schemas = []
        for version in (0, 2, 3, 4, 5, 6):
            with self.subTest(version=version):
                path = self.root / ('v%d.db' % version)
                with patch.object(settings,'DB_PATH',path), patch.object(database,'get_connection',self.default_guard.temp_original):
                    initialize_synthetic(path)
                if version == 0:
                    # Empty BUSINESS tables, not an empty zero-table SQLite file.
                    execute(path, 'DELETE FROM notes')
                    execute(path, 'DELETE FROM accounts')
                else:
                    migrate_to(path,self.backups,version,manifest_prefix(self.root,version))
                    legacy_seed(path)
                before = snap(path)
                backup, _, metadata = governance.create_backup(path,self.backups,label='frozen-source')
                self.assertEqual(before, snap(backup))
                migrate_synthetic(path,self.backups)
                after = snap(path)
                for table, value in before['inventory']['tables'].items():
                    if table != 'schema_migrations':
                        self.assertEqual(value, after['inventory']['tables'][table], table)
                        self.assertEqual(before['field_sha256'][table],after['field_sha256'][table])
                old_ledger = before['inventory']['tables'].get('schema_migrations',{}).get('rows',[])
                self.assertTrue(all(r in after['inventory']['tables']['schema_migrations']['rows'] for r in old_ledger))
                self.assertIsNone(migrate_synthetic(path,self.backups)[1])
                self.assertEqual(after,snap(path))
                schemas.append(after['inventory']['schema'])
                results.append(dict(from_version=version, source=before, upgraded=after, source_file_sha256=metadata['sha256']))
        self.assertTrue(all(schema == schemas[0] for schema in schemas))
        validate_manifest(PILOT_MIGRATIONS,PILOT_MANIFEST)
        EVIDENCE['R1_R2'] = dict(status='passed',matrix=results)

    def test_02_conservative_conversion_is_idempotent(self):
        self.prepare()
        before = snap(self.path)
        self.convert()
        self.assertEqual(before,snap(self.path))
        self.assertEqual(len(rows(self.path,'SELECT * FROM note_metric_observations')),4)
        self.assertEqual(len(rows(self.path,'SELECT * FROM note_content')),4)
        for row in rows(self.path,'SELECT * FROM note_metric_observations'):
            self.assertIsNone(row['observed_at'])
            self.assertEqual(row['time_confidence'],'unknown')
            self.assertEqual((row['likes'],row['comments'],row['new_followers']),(0,None,-3))
        self.assertTrue(all(r['identity_status']=='unknown' for r in rows(self.path,'SELECT * FROM note_identities')))
        payload = text_source('同名笔记',date='')
        p = imports.preview_import(self.path,A,1,mode='text',source=payload,overwrite=True)
        self.assertEqual(p['items'][0]['planned_action'],'review')
        legacy = materials.read_material(self.path,A,11)
        self.assertEqual([a['image_url'] for a in legacy['assets']],[URL,URL])
        self.assertTrue(all(a['role_confirmed']==0 for a in legacy['assets']))
        with self.assertRaises(identity.ResourceNotFound):
            identity.record_identity(self.path,A,31)
        identity.record_identity(self.path,A,11,platform_note_id='a'*24)
        conflict=identity.record_identity(self.path,A,12,platform_note_id='a'*24)
        self.assertEqual(conflict['status'],'review')
        conflict_snapshot=snap(self.path)
        identity.record_identity(self.path,A,12,platform_note_id='a'*24)
        self.assertEqual(conflict_snapshot,snap(self.path))
        EVIDENCE['R3'] = dict(status='passed',converted=before,ambiguous_action='review',unknown_identity_count=4,identity_conflict=conflict,conflict_snapshot=conflict_snapshot)

    def test_03_persist_restore_and_continue_end_to_end(self):
        self.prepare()
        old_report = rows(self.path,"SELECT * FROM reports WHERE report_id='fictional-old'")
        old_links = rows(self.path,"SELECT * FROM report_accounts WHERE report_id='fictional-old'")
        receipts = []
        previews = []
        for mode in ('excel','text'):
            p = self.preview('虚构导入'+mode,mode)
            previews.append(p)
            receipts.append(confirm(self.path,p))
        # Partial OCR supplied as a synthetic parser result to the same confirmer.
        material = dict(raw_content='【正文图片 OCR】\n虚构部分原文',expected_body_pages=2,
                        assets=[asset(1,cover=True),asset(2,status='failed',text=None)])
        p = imports._save_preview(self.path,A,1,'text','b'*64,[record('虚构部分OCR',material=material)],False)
        receipt = confirm(self.path,p)
        content = materials.read_material(self.path,A,receipt['items'][0]['note_id'])
        self.assertEqual(content['body_completeness'],'partial')
        self.assertEqual([a['image_url'] for a in content['assets']],[URL,URL])
        undated = imports.preview_import(self.path,A,1,mode='text',source=text_source('虚构无日期',date=''))
        confirm(self.path,undated)
        doc = self.document()
        service = self.service()
        saved = service.save_completed_local('00000000-0000-4000-8000-000000000037',doc,compare.digest(doc))
        self.assertEqual(saved['factsSnapshot'],doc['complete']['factsSnapshot'])
        self.assertEqual(saved['contentSnapshot'],doc['complete']['contentSnapshot'])
        self.assertEqual(saved,self.service().get_report('00000000-0000-4000-8000-000000000037'))
        archived = service.archive_report('00000000-0000-4000-8000-000000000037')
        raw_report = rows(self.path,"SELECT * FROM reports WHERE report_id='00000000-0000-4000-8000-000000000037'")
        links = rows(self.path,"SELECT * FROM report_accounts WHERE report_id='00000000-0000-4000-8000-000000000037'")
        execute(self.path,"UPDATE accounts SET name='虚构改名' WHERE id=1")
        change = imports.preview_import(self.path,A,1,mode='text',source=text_source('同名笔记','2026-09-01',extra='点赞: 7\n'),overwrite=True)
        confirm(self.path,change)
        self.assertEqual(raw_report,rows(self.path,"SELECT * FROM reports WHERE report_id='00000000-0000-4000-8000-000000000037'"))
        self.assertEqual(links,rows(self.path,"SELECT * FROM report_accounts WHERE report_id='00000000-0000-4000-8000-000000000037'"))
        self.assertEqual(old_report,rows(self.path,"SELECT * FROM reports WHERE report_id='fictional-old'"))
        self.assertEqual(old_links,rows(self.path,"SELECT * FROM report_accounts WHERE report_id='fictional-old'"))
        markdown = self.service().get_report('00000000-0000-4000-8000-000000000037',include_archived=True)['contentSnapshot']['markdown']
        export = self.root/'report.md'
        export.write_bytes(markdown.encode())
        self.assertEqual(export.read_bytes(),doc['complete']['contentSnapshot']['markdown'].encode())
        pending = self.preview('虚构备份时待确认')
        before = snap(self.path)
        # Close all governance connections used so far as well as scoped service
        # and synthetic connections. No subprocess is live in this scenario.
        with closed_governance_connections():
            backup, _, metadata = governance.create_backup(self.path,self.backups,label='full-v6')
        self.assertEqual(before,snap(backup))
        confirm(self.path,pending)
        confirm(self.path,self.preview('虚构备份后笔记'))
        service.save_completed_local('00000000-0000-4000-8000-000000000038',self.document(),'future-request')
        future = snap(self.path)
        self.assertNotEqual(before,future)
        self.close_governance()
        restored = cold_restore(self.root,backup,self.path,self.backups)
        self.assertFalse(restored['dry_run'])
        restored_snapshot=snap(self.path)
        self.assertEqual(before,restored_snapshot)
        self.assertEqual(future,snap(restored['safety_backup']))
        self.assertEqual(archived,self.service().get_report('00000000-0000-4000-8000-000000000037',include_archived=True))
        self.assertEqual(old_report,rows(self.path,"SELECT * FROM reports WHERE report_id='fictional-old'"))
        for preview, original in zip(previews,receipts):
            self.assertEqual(original,confirm(self.path,preview))
        self.assertEqual(before,snap(self.path))
        next_receipt = confirm(self.path,pending)
        self.assertEqual(next_receipt,confirm(self.path,pending))
        self.assertEqual(rows(self.path,"SELECT COUNT(*) AS n FROM notes WHERE title='虚构备份时待确认'")[0]['n'],1)
        self.assertEqual(rows(self.path,"SELECT * FROM reports WHERE report_id='00000000-0000-4000-8000-000000000038'"),[])
        self.assertEqual(raw_report,rows(self.path,"SELECT * FROM reports WHERE report_id='00000000-0000-4000-8000-000000000037'"))
        EVIDENCE['R4_R7_R8'] = dict(status='passed',backup=before,after_future_writes=future,
            restored=restored_snapshot,continued=snap(self.path),backup_file_sha256=metadata['sha256'],
            markdown_sha256=file_sha(export),partial_ocr=content,receipts=receipts,
            active_connections_at_restore=0,active_child_processes_at_restore=0)

    def test_04_migration_faults_keep_committed_versions(self):
        evidence=[]
        for version in (3,4,5,6):
            for mode in ('exception','process_exit'):
                with self.subTest(version=version,mode=mode):
                    path=self.root/('fault-%s-%d.db' % (mode,version))
                    with patch.object(database,'get_connection',self.default_guard.temp_original):
                        initialize_synthetic(path)
                    migrate_to(path,self.backups,2,manifest_prefix(self.root,2))
                    legacy_seed(path)
                    source=snap(path)
                    reference=self.root/('reference-%s-%d.db' % (mode,version))
                    with closing(synthetic_connection(path)) as source_conn, closing(sqlite3.connect(reference)) as target_conn:
                        source_conn.backup(target_conn)
                    migrate_to(reference,self.backups,version-1,manifest_prefix(self.root,version-1))
                    expected_failed=comparable_migration_state(reference)
                    migrate_synthetic(reference,self.backups)
                    expected_final=comparable_migration_state(reference)
                    code='''
import os,sys
import db_governance as g
from pilot_schema import migrate_synthetic
original=g._existing_database
class Fault:
    def __init__(self,conn):self.conn=conn
    def __getattr__(self,name):return getattr(self.conn,name)
    def __enter__(self):return self
    def __exit__(self,*args):
        try:return self.conn.__exit__(*args)
        finally:self.conn.close()
    def execute(self,sql,*args):
        result=self.conn.execute(sql,*args)
        if sql == 'PRAGMA user_version = '+sys.argv[3]:
            if sys.argv[4]=='process_exit':os._exit(73)
            raise OSError('synthetic migration fault after version write')
        return result
def connect(path,*,writable=False):
    conn=original(path,writable=writable)
    return Fault(conn) if writable else conn
g._existing_database=connect
try:migrate_synthetic(sys.argv[1],sys.argv[2])
except g.DatabaseGovernanceError:sys.exit(74)
'''
                    result=subprocess.run([sys.executable,'-c',code,str(path),str(self.backups),str(version),mode],cwd=ROOT/'backend',capture_output=True,text=True,timeout=30)
                    self.assertEqual(result.returncode,73 if mode=='process_exit' else 74,result.stderr)
                    failed=snap(path)
                    self.assertEqual(failed['inventory']['schema_version'],version-1)
                    self.assertEqual(expected_failed,comparable_migration_state(path))
                    for table,value in source['inventory']['tables'].items():
                        if table!='schema_migrations':self.assertEqual(value,failed['inventory']['tables'][table])
                    migrate_synthetic(path,self.backups)
                    final=snap(path)
                    self.assertEqual(final['inventory']['schema_version'],6)
                    self.assertEqual(expected_final,comparable_migration_state(path))
                    self.assertFalse(final['inventory']['foreign_key_violations'])
                    for table,value in source['inventory']['tables'].items():
                        if table!='schema_migrations':self.assertEqual(value,final['inventory']['tables'][table])
                    self.assertIsNone(migrate_synthetic(path,self.backups)[1])
                    evidence.append(dict(version=version,mode=mode,point='after PRAGMA user_version, before commit',
                        exit_code=result.returncode,failed=failed,retried=final,
                        fault_free_semantic_sha256=compare.digest(expected_final),
                        comparison_exclusion='schema_migrations.applied_at only; original timestamps retained in snapshots'))
        EVIDENCE['R5']=dict(status='passed',faults=evidence)

    def test_05_confirmation_process_faults_and_concurrency(self):
        self.prepare()
        evidence=[]
        base_code="import json,sys; from pilot_imports import confirm_import,ImportIssue; request=json.loads(sys.argv[2]); "
        def request(preview):
            b=preview['batch']
            return json.dumps(dict(batch_id=b['batch_id'],preview_sha256=b['preview_sha256'],confirmed=True))
        p=self.preview('虚构中断')
        before=snap(self.path)
        code='''
import os,sys,json
import pilot_imports as m
original=m._insert
def fail(*args):
    result=original(*args)
    if args[1]=='import_receipts':os._exit(73)
    return result
m._insert=fail
m.confirm_import(sys.argv[1],'issuer:user-a',1,**json.loads(sys.argv[2]))
'''
        result=self.child(code,request(p))
        self.assertEqual(result.returncode,73,result.stderr)
        self.assertEqual(before,snap(self.path))
        confirmed=confirm(self.path,p)
        evidence.append(dict(point='after receipt INSERT before commit',exit_code=73,rollback_sha256=before['inventory']['semantic_sha256']))
        p=self.preview('虚构响应丢失')
        result=self.child(base_code+"confirm_import(sys.argv[1],'issuer:user-a',1,**request); import os; os._exit(73)",request(p))
        self.assertEqual(result.returncode,73,result.stderr)
        committed=snap(self.path)
        receipt=confirm(self.path,p)
        self.assertEqual(committed,snap(self.path))
        evidence.append(dict(point='after committed response lost',exit_code=73,receipt=receipt))
        def concurrent(previews):
            code=base_code+'''\ntry:
    result=confirm_import(sys.argv[1],'issuer:user-a',1,**request)
    print(json.dumps({'receipt':result},sort_keys=True))
except ImportIssue as exc:print(json.dumps({'error':exc.code}))
'''
            children=[]
            try:
                for preview in previews:
                    children.append(subprocess.Popen([sys.executable,'-c',code,str(self.path),request(preview)],cwd=ROOT/'backend',stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True))
                outputs=[child.communicate(timeout=30) for child in children]
                self.assertEqual([c.returncode for c in children],[0,0],outputs)
                return [json.loads(o[0]) for o in outputs]
            finally:
                for child in children:
                    if child.poll() is None:child.kill()
                    child.wait(timeout=10)
        p=self.preview('虚构同批并发')
        same=concurrent([p,p])
        self.assertEqual(same[0],same[1])
        count_before=len(rows(self.path,'SELECT * FROM import_receipts'))
        p1=self.preview('虚构不同批冲突');p2=self.preview('虚构不同批冲突')
        different=concurrent([p1,p2])
        self.assertEqual(sum('receipt' in o for o in different),1)
        self.assertEqual([o['error'] for o in different if 'error' in o],['conflict'])
        self.assertEqual(len(rows(self.path,'SELECT * FROM import_receipts')),count_before+1)
        self.assertEqual(len(rows(self.path,"SELECT * FROM notes WHERE title='虚构同批并发'")),1)
        self.assertEqual(confirmed,confirm(self.path,imports.read_preview(self.path,A,1,confirmed['batch_id'])))
        EVIDENCE['R6']=dict(status='passed',faults=evidence,same_batch=same,different_batches=different,children_reaped=True)

    def test_06_reject_wrong_targets_corrupt_backup_and_users(self):
        self.prepare()
        with closed_governance_connections():
            backup,metadata_path,_=governance.create_backup(self.path,self.backups)
        before=snap(self.path)
        unmarked=self.root/'unmarked.db'
        with closing(sqlite3.connect(unmarked)) as conn:
            conn.execute('PRAGMA user_version=0')
        unmarked_sha=file_sha(unmarked)
        with self.assertRaises(ValueError):cold_restore(self.root,backup,unmarked,self.backups)
        self.assertEqual(unmarked_sha,file_sha(unmarked))
        protected=ROOT/'data/database/phase37-never-open.db'
        link=self.root/'protected-link.db'
        link.symlink_to(protected)
        for target in (protected,link,Path(settings.DB_PATH)):
            with patch.object(sqlite3,'connect',side_effect=AssertionError('must reject before connect')):
                with self.assertRaises(ValueError):cold_restore(self.root,backup,target,self.backups)
        with self.assertRaises(ValueError):cold_restore(self.root,backup,self.path,self.backups,active_users=1)
        # Actual active reader: shared restore must reject; no hot restore claim.
        with closing(synthetic_connection(self.path)) as reader:
            reader.execute('BEGIN');reader.execute('SELECT * FROM notes').fetchall()
            with self.assertRaises(governance.DatabaseGovernanceError):
                cold_restore(self.root,backup,self.path,self.backups)
            reader.rollback()
        self.assertEqual(before,snap(self.path))
        metadata=json.loads(metadata_path.read_text());metadata['sha256']='0'*64
        metadata_path.write_text(json.dumps(metadata))
        with self.assertRaises(governance.DatabaseGovernanceError):cold_restore(self.root,backup,self.path,self.backups)
        self.assertEqual(before,snap(self.path))
        p=self.preview('虚构权限')
        before_auth=snap(self.path)
        for subject,account in ((B,1),(A,2),(A,3),('unknown-user',1)):
            b=p['batch']
            with self.assertRaises(identity.ResourceNotFound):
                imports.confirm_import(self.path,subject,account,batch_id=b['batch_id'],preview_sha256=b['preview_sha256'],confirmed=True)
        self.assertEqual(before_auth,snap(self.path))
        EVIDENCE['R9']=dict(status='passed',rejections=['unmarked','protected','protected-symlink','configured-live','active-users','actual-reader-lock','bad-sha256','unauthorized-subject/account'],target_unchanged=True)


def export_report(path):
    report=dict(format_version=1,contract_version='synthetic-rehearsal-v1',seed=SEED,
        scope='synthetic-only',steps=EVIDENCE,
        implementation_sha256=file_sha(__file__),migration_manifest_sha256=file_sha(PILOT_MANIFEST),
        source_code_sha256={name:file_sha(ROOT/'backend'/name) for name in
            ('pilot_schema.py','db_migrations.py','db_governance.py','db_inventory.py','pilot_imports.py',
             'pilot_identity.py','pilot_metrics.py','pilot_materials.py','pilot_compare.py','report_service.py','reports/document.py')},
        import_parser_version=imports.PARSER_VERSION,
        metadata_policy='Full snapshots retain migration/import/report timestamps and generated IDs; cross-install schema and preserved source fields are compared independently.',
        limitations=['人工停写；非在线热恢复','真实文件系统及数据规模未验证','真实认证与资源归属未接入','真实历史 materials 表及特殊数据未读取','PDF 浏览器打印未验收','阶段3尚未收官'])
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    lines=['# 3.7 合成恢复演练','', '仅虚构数据；无新结构；正式服务与页面未接入。','',
           '| 步骤 | 结果 |','|---|---|']
    lines += ['| '+key+' | '+value['status']+' |' for key,value in EVIDENCE.items()]
    lines += ['', '覆盖空业务库与 v2/v3/v4/v5/v6；8 次迁移故障；导入中断、响应丢失、同批并发及不同批冲突；报告实际保存和归档；关闭测试使用者后实际恢复与续用。',
              '', '完整 JSON 保留源/备份/恢复的全表、逐 ID、逐字段摘要及账本。SQLite 文件物理 SHA 与语义摘要分开；跨安装不抹掉业务字段来凑相等。',
              '', '限制：'+'；'.join(report['limitations'])+'。']
    path.with_suffix('.md').write_text('\n'.join(lines)+'\n')


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--report':
        result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(RehearsalTests))
        if not result.wasSuccessful():sys.exit(1)
        export_report(Path(sys.argv[2]))
    else:unittest.main()
