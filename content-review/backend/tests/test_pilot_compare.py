"""Frozen fictional fixtures; no production server, files, data or DB paths.

Run directly with --report PATH to export JSON plus Chinese summary; ordinary
unittest runs never write artifacts. The explicit exception ledger is reviewed
as data, never learned from a test result at runtime.
"""
from contextlib import closing
from copy import deepcopy
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import database
import settings
import pilot_compare as compare
import pilot_identity as identity
import pilot_imports as imports
import pilot_materials as materials
import pilot_metrics as metrics
from pilot_schema import migrate_synthetic, synthetic_connection
from preview_session_store import PreviewSessionStore, PreviewSessionIssue
from reports.document import build_document, DEFAULT_SETTINGS
from material_evidence import evaluate_material_evidence
from test_pilot_identity import initialize_synthetic, seed_ownership
from test_pilot_imports import text_source, excel_source, record
from test_pilot_materials import asset, complete_material, URL

A, B = 'issuer:user-a', 'issuer:user-b'
SEED = 'fictional-phase36-v1'
T1, T2, T3 = ('2026-09-01T10:00:00+00:00', '2026-09-02T10:00:00+00:00', '2026-09-03T10:00:00+00:00')
LEDGER = Path(__file__).resolve().parents[2] / 'tests/fixtures/phase36-synthetic-exceptions.json'


def confirm(path, preview):
    batch = preview['batch']
    return imports.confirm_import(path, A, 1, batch_id=batch['batch_id'],
                                  preview_sha256=batch['preview_sha256'], confirmed=True)


def execute(path, sql, params=()):
    with closing(synthetic_connection(path)) as conn, conn:
        conn.execute(sql, params)


def rows(path, sql, params=()):
    with closing(synthetic_connection(path)) as conn:
        return [dict(r) for r in conn.execute(sql, params)]


def create_fixture(root, name):
    path = root / (name + '.db')
    initialize_synthetic(path)
    migrate_synthetic(path, root / (name + '-backups'))
    seed_ownership(path)
    # Deterministic timestamps and deliberately non-empty legacy metric data.
    execute(path, "UPDATE accounts SET created_at='2026-09-01 00:00:00'")
    execute(path, "UPDATE notes SET record_date='2026-09-01 00:00:00', views=100, likes=0, comments=NULL, new_followers=-3")
    execute(path, "UPDATE notes SET is_hidden=1,publish_date='' WHERE id=12")
    for subject, ids in [(A, (11, 12, 41)), (B, (21,))]:
        for note_id in ids:
            identity.record_identity(path, subject, note_id)
            with patch.object(metrics, '_utc_now', return_value=T1):
                metrics.capture_legacy(path, subject, note_id)
            materials.capture_legacy(path, subject, note_id)
    # Existing report tables only: raw JSON whitespace, Markdown and archive state.
    execute(path, '''INSERT INTO reports
        (report_id,report_type,generation_mode,status,status_before_archive,title,
         account_scope_json,period_json,configuration_json,facts_snapshot_json,
         content_snapshot_json,business_rules_version,report_schema_version,application_version,created_at,archived_at)
        VALUES ('fictional-report','single','local','archived','completed','虚构历史报告',
        '[1]','{ "label": "旧周期" }','{}','{ "views": null }',
        '{ "markdown": "# 虚构旧报告\\n\\n原文  空格" }','legacy',1,'fixture','2026-09-01','2026-09-02')''')
    execute(path, "INSERT INTO report_accounts VALUES ('fictional-report',1,'虚构旧账号名')")
    return path


def clone_fixture(source, destination):
    # Both endpoints are test-owned; only a premarked synthetic source can open.
    with closing(synthetic_connection(source)) as conn, closing(sqlite3.connect(destination)) as target:
        conn.backup(target)
    return destination


def snapshot_summary(view):
    inv = view['inventory']
    return dict(snapshot_sha256=inv['semantic_sha256'], schema_version=inv['schema_version'],
                schema_sha256=compare.digest(inv['schema']),
                migration_manifest_sha256=inv['migration_manifest_sha256'],
                migration_rows_sha256=inv['tables']['schema_migrations']['sha256'])


def pair_case(case_id, left, right, **extra):
    return dict(case_id=case_id, old=left, new=right, **extra)


def write_case(root, base, case_id, source, mode='excel', overwrite=False):
    old = clone_fixture(base, root / (case_id + '-old.db'))
    new = clone_fixture(base, root / (case_id + '-new.db'))
    assert old != new
    source_hash = compare.digest(source if isinstance(source, str) else source.hex())
    source_records = imports._parse_excel(source) if mode == 'excel' else imports._parse_text(source)
    source_keys = {r['fields']['title']: 'source-row:' + str(r['source_row']) for r in source_records}
    if len(source_keys) != len(source_records):
        raise AssertionError('Fixture requires explicit disambiguation for duplicate source titles')
    # Production DB_PATH is patched only inside this test-owned legacy call.
    with patch.object(settings, 'DB_PATH', old):
        parser = database.parse_notes_from_excel if mode == 'excel' else database.parse_notes_from_text
        old_items, _ = parser(1, io.BytesIO(source) if mode == 'excel' else source, overwrite)
        database.commit_import_items(1, old_items, mode, overwrite=overwrite)
    preview = imports.preview_import(new, A, 1, mode=mode, source=source, overwrite=overwrite)
    if any(i['planned_action'] in ('insert', 'update') for i in preview['items']):
        receipt = confirm(new, preview)
    else:
        receipt = None
    # Fixture source title/date identity is unique; ambiguity is never merged.
    keys = []
    for path in (old, new):
        mapping = {}
        for r in rows(path, 'SELECT id,title,publish_date FROM notes WHERE id>41'):
            stable = source_keys.get(r['title'])
            if stable is None:
                continue
            if stable in mapping.values():
                raise AssertionError('Ambiguous fixture source identity')
            mapping[r['id']] = stable
        keys.append(mapping)
    left = compare.read_view(old, A, [1, 4], note_keys=keys[0])
    right = compare.read_view(new, A, [1, 4], reconstruct=True, note_keys=keys[1])
    # Also independently check the new protocol's current projection against replay.
    projection = compare.read_view(new, A, [1, 4], note_keys=keys[1])
    if compare.differences(case_id, projection['rows'], right['rows']):
        raise AssertionError('New projection/replay mismatch: ' + case_id)
    return pair_case(case_id,
        dict(actions=[i['planned_action'] for i in old_items], notes=left['rows']),
        dict(actions=[i['planned_action'] for i in preview['items']], notes=right['rows']),
        source_sha256=source_hash, old_snapshot=snapshot_summary(left), new_snapshot=snapshot_summary(right),
        metadata=dict(old=left['metadata'], new=right['metadata'], new_batch=preview['batch'], receipt=receipt),
        new_provenance=right['provenance'])


def protocol_cases(root, base):
    path=clone_fixture(base,root/'protocol.db')
    source=text_source('虚构协议')
    source_snapshot=snapshot_summary(compare.read_view(path,A,[1]))
    with patch.object(imports,'_now',return_value=metrics._timestamp(T1)):
        preview=imports.preview_import(path,A,1,mode='text',source=source)
        first=confirm(path,preview)
        repeat=confirm(path,preview)
    store=PreviewSessionStore('first',clock=lambda:1000)
    token=store.create('import_text',{'account_id':1})
    with store.consume(token,{'import_text'},account_id=1): pass
    try: store.resolve(token,{'import_text'},account_id=1)
    except PreviewSessionIssue as exc: old_repeat=exc.state
    restarted=PreviewSessionStore('second',clock=lambda:1000)
    try: restarted.resolve(token,{'import_text'},account_id=1)
    except PreviewSessionIssue as exc: old_restart=exc.state
    request=json.dumps(dict(batch_id=preview['batch']['batch_id'],preview_sha256=preview['batch']['preview_sha256'],confirmed=True))
    code="import json,sys; from pilot_imports import confirm_import; print(json.dumps(confirm_import(sys.argv[1],'issuer:user-a',1,**json.loads(sys.argv[2])),sort_keys=True))"
    process=subprocess.run([sys.executable,'-c',code,str(path),request],cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,timeout=20)
    assert process.returncode==0,process.stderr
    assert json.loads(process.stdout)==first==repeat
    # At one hour old is expired; new remains confirmable. At exactly 24h
    # an unconfirmed preview expires. A successful receipt survives that limit.
    token=store.create('import_text',{'account_id':1})
    try: store.resolve(token,{'import_text'},account_id=1,now=4600)
    except PreviewSessionIssue as exc: old_hour=exc.state
    with patch.object(imports,'_now',return_value=metrics._timestamp(T1)):
        pending=imports.preview_import(path,A,1,mode='text',source=text_source('虚构待确认'))
        expired=imports.preview_import(path,A,1,mode='text',source=text_source('虚构过期'))
    with patch.object(imports,'_now',return_value='2026-09-01T11:00:00.000000+00:00'):
        confirm(path,pending)
    with patch.object(imports,'_now',return_value=metrics._timestamp(T2)):
        try: confirm(path,expired)
        except imports.ImportIssue as exc: new_day=exc.code
        assert confirm(path,preview)==first
    return [pair_case('protocol',dict(repeat=old_repeat,restart=old_restart,after_one_hour=old_hour,pending_ttl_seconds=1800),
        dict(repeat='original_receipt',restart='original_receipt',after_one_hour='confirmed',pending_ttl_seconds=86400),
        metadata=dict(batch=preview['batch'],receipt=first,pending_at_24h=new_day),
        source_sha256=compare.digest(source),old_snapshot=source_snapshot,
        new_snapshot=snapshot_summary(compare.read_view(path,A,[1])))]


def fault_case(root,base):
    old=clone_fixture(base,root/'fault-old.db');new=clone_fixture(base,root/'fault-new.db')
    source=excel_source([{'笔记标题':'虚构故障'+str(i),'发布日期':'2026-10-01','点赞':i} for i in range(3)])
    class Fault:
        def __init__(self,conn): self.conn,self.count=conn,0
        def __getattr__(self,name): return getattr(self.conn,name)
        def execute(self,sql,*args):
            if sql.lstrip().upper().startswith('INSERT INTO NOTES'):
                self.count+=1
                if self.count==2: raise sqlite3.OperationalError('fictional failure')
            return self.conn.execute(sql,*args)
    with patch.object(settings,'DB_PATH',old):
        items,_=database.parse_notes_from_excel(1,source)
        opener=database.get_connection
        with patch.object(database,'get_connection',side_effect=lambda:Fault(opener())):
            result=database.commit_import_items(1,items,'excel')
    assert result[0]==2 and len(result[-1])==1
    preview=imports.preview_import(new,A,1,mode='excel',source=source)
    before=compare.inventory(new)
    original=imports._write_item;count=[0]
    def fail(*args):
        count[0]+=1
        if count[0]==2: raise sqlite3.OperationalError('fictional failure')
        return original(*args)
    with patch.object(imports,'_write_item',side_effect=fail):
        try: confirm(new,preview)
        except imports.ImportIssue as exc: assert exc.code=='retryable'
        else: raise AssertionError('failure must not commit')
    assert before==compare.inventory(new)
    def written(path): return [r['title'] for r in rows(path,"SELECT title FROM notes WHERE title LIKE '虚构故障%' ORDER BY id")]
    case=pair_case('excel-fault',dict(written=written(old)),dict(written=written(new)),
        source_sha256=compare.digest(source.hex()),old_snapshot=snapshot_summary(compare.read_view(old,A,[1])),
        new_snapshot=snapshot_summary(compare.read_view(new,A,[1])),new_rollback_full_inventory_equal=True)
    assert confirm(new,preview)['counts']['insert']==3
    return case


def report_material_case(base):
    import reports.templates as templates
    import reports.facts as facts
    payload=dict(raw_content='【正文图片 OCR】\n虚构可读但不完整的 OCR',expected_body_pages=2,
        assets=[asset(1),asset(2,status='failed',text=None)])
    content=materials.record_material(base,A,11,source_record_key='report-partial',expected_material_version=1,material=payload)
    note=dict(rows(base,'SELECT * FROM notes WHERE id=11')[0],content=payload['raw_content'])
    period=dict(label='虚构周期',dateFrom='2026-09-01',dateTo='2026-09-07',timezone='Asia/Shanghai')
    old=build_document([note],{'id':1,'name':'虚构账号甲'},period,DEFAULT_SETTINGS)
    # Test-only evidence supplier for the existing pure calculator. Production
    # report interfaces are untouched; this shows the consequence of trusting OCR.
    with patch.object(templates,'evaluate_material_evidence',return_value=content['materialEvidence']), \
         patch.object(facts,'evaluate_material_evidence',return_value=content['materialEvidence']):
        new=build_document([note],{'id':1,'name':'虚构账号甲'},period,DEFAULT_SETTINGS)
    current=snapshot_summary(compare.read_view(base,A,[1]))
    return pair_case('report-partial-ocr',old,new,source_sha256=compare.digest(payload),
        old_snapshot=current,new_snapshot=current,
        metadata=dict(evidence_adapter='test-only pure-calculator evidence substitution'),
        new_provenance=content)


def standard_cases(root):
    base = create_fixture(root, 'frozen')
    cases = []
    left = compare.read_view(base, A, [1, 4])
    right = compare.read_view(base, A, [1, 4], reconstruct=True)
    cases.append(pair_case('read-existing', left['rows'], right['rows'],
        source_sha256=left['inventory']['semantic_sha256'], old_snapshot=snapshot_summary(left),
        new_snapshot=snapshot_summary(right), metadata=right['metadata'], new_provenance=right['provenance']))
    for case_id, row, overwrite in [
        ('excel-explicit', {'笔记标题':'虚构表格','发布日期':'2026-10-01','点赞':0,'涨粉':3,'封面点击率':'12%'}, False),
        ('excel-fraction', {'笔记标题':'虚构比率','发布日期':'2026-10-01','封面点击率':0.12}, False),
        ('excel-bare-rate', {'笔记标题':'虚构裸比率','发布日期':'2026-10-01','封面点击率':12}, False),
        ('excel-negative', {'笔记标题':'虚构负涨粉','发布日期':'2026-10-01','涨粉':-3}, False),
        ('excel-partial', {'笔记标题':'同名笔记','发布日期':'2026-09-01','点赞':5}, True),
        ('excel-missing-year', {'笔记标题':'虚构无年份','发布日期':'09-01','点赞':0}, False),
        ('excel-missing-date', {'笔记标题':'虚构无日期','点赞':0}, False),
        ('excel-datetime', {'笔记标题':'虚构精确时间','首次发布时间':'2026-10-01 12:34:56','点赞':0}, False),
    ]:
        cases.append(write_case(root, base, case_id, excel_source([row]), overwrite=overwrite))
    cases.append(write_case(root, base, 'text-insert', text_source(extra='点赞: 0\n评论: \n'), 'text'))
    cases.append(write_case(root, base, 'text-material-merge',
        text_source('同名笔记', '2026-09-01', content='【页面描述】\n新增虚构材料'), 'text'))
    # More than 500 notes: compare every business field, including hidden/undated.
    with closing(synthetic_connection(base)) as conn, conn:
        conn.executemany('INSERT INTO notes(id,account_id,title,publish_date,views) VALUES (?,1,?,?,?)',
            [(1000+i, '虚构批量'+str(i), '' if i % 7 == 0 else '2026-09-01', i) for i in range(505)])
    for note_id in range(1000, 1505):
        metrics.capture_legacy(base, A, note_id)
    left = compare.read_view(base, A, [1, 4]); right = compare.read_view(base, A, [1, 4], reconstruct=True)
    assert len(left['rows']) == 508
    assert not compare.differences('bulk', left['rows'], right['rows'])
    cases.append(pair_case('read-508', dict(count=len(left['rows']), differing_fields=0),
        dict(count=len(right['rows']), differing_fields=len(compare.differences('bulk',left['rows'],right['rows']))),
        metadata=dict(old_raw_business_sha256=compare.digest(left['rows']),new_raw_business_sha256=compare.digest(right['rows'])),
        source_sha256=left['inventory']['semantic_sha256'], old_snapshot=snapshot_summary(left), new_snapshot=snapshot_summary(right)))
    cases.extend(protocol_cases(root,base))
    cases.append(fault_case(root,base))
    cases.append(report_material_case(base))
    context=snapshot_summary(left)
    for case in cases:
        case.setdefault('source_sha256',context['snapshot_sha256'])
        case.setdefault('old_snapshot',context)
        case.setdefault('new_snapshot',context)
    return cases


class CompareTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = create_fixture(self.root, 'base')

    def test_read_only_full_inventory_and_cross_space_access(self):
        before = compare.inventory(self.path)
        with patch.object(database, 'get_connection', side_effect=AssertionError('default forbidden')):
            for subject, accounts, count in [(A, [1, 4], 3), (B, [2], 1)]:
                old = compare.read_view(self.path, subject, accounts)
                new = compare.read_view(self.path, subject, accounts, reconstruct=True)
                self.assertEqual(len(old['rows']), count)
                self.assertFalse(compare.differences('read', old['rows'], new['rows']))
            for subject, accounts in [(A,[2]), (B,[1]), (A,[3]), ('', [1])]:
                with self.assertRaises(identity.ResourceNotFound):
                    compare.read_view(self.path, subject, accounts)
        self.assertEqual(before, compare.inventory(self.path))
        with patch.object(settings, 'DB_PATH', self.path), self.assertRaises(ValueError):
            compare.read_view(self.path, A, [1])
        plain = self.root/'unmarked.db'
        with sqlite3.connect(plain): pass
        with self.assertRaises(ValueError): compare.read_view(plain, A, [1])

    def test_detects_missing_wrong_account_numbers_null_body_images_and_history(self):
        baseline = compare.read_view(self.path, A, [1,4])['rows']
        key = 'w-a/1/11'
        mutations = [('views', 101), ('comments', 0), ('account_id', 4), ('content', ''), ('cover_url', URL)]
        for field, value in mutations:
            bad = deepcopy(baseline); bad[key][field] = value
            diff = compare.differences('counterexample', baseline, bad)
            self.assertEqual(len(diff), 1); self.assertTrue(diff[0]['field'].endswith('/'+field))
        bad = deepcopy(baseline); bad.pop(key)
        self.assertEqual(len(compare.differences('missing', baseline, bad)),1)
        for old, new in [([URL,URL],[URL]), ('{ "x":0}', '{"x":0}'), ('正文\r\n ', '正文\n'),
                         ({'markdown':'原文'}, {'markdown':'变化'}), (0,None)]:
            self.assertTrue(compare.differences('raw',old,new))
        self.assertFalse(compare.differences('affinity', 1, 1.0))
        self.assertTrue(compare.differences('bool', True, 1))

    def test_db_corruption_of_projection_is_detected(self):
        execute(self.path, 'UPDATE notes SET views=999,comments=0,content=? WHERE id=11', ('漏了正文',))
        old = compare.read_view(self.path,A,[1])
        new = compare.read_view(self.path,A,[1],reconstruct=True)
        self.assertEqual({d['field'].rsplit('/',1)[-1] for d in compare.differences('broken',old['rows'],new['rows'])},
                         {'views','comments','content'})

    def test_no_wildcards_stale_approvals_or_pending_auto_acceptance(self):
        case = pair_case('one', {'x':None}, {'x':0})
        diff = compare.differences('one',case['old'],case['new'])[0]
        exception = dict(diff, approval_status='pending_product',reason='未知值不应默认零',condition='固定样本')
        report = compare.build_report(SEED,[case],[exception])
        self.assertTrue(report['tool_cases_complete']);self.assertFalse(report['phase36_complete'])
        self.assertEqual(len(report['pending_approval']),1)
        with self.assertRaises(ValueError): compare.build_report(SEED,[case],[exception,exception])
        with self.assertRaises(ValueError): compare.build_report(SEED,[pair_case('one',None,2)],[exception])
        report = compare.build_report(SEED,[pair_case('new',0,1)])
        self.assertFalse(report['tool_cases_complete']);self.assertEqual(report['statistics']['unexplained'],1)

    def test_partial_observations_reconstruct_and_asof_never_borrows_future(self):
        for index, (values, observed, imported) in enumerate([
            ({'views':100,'likes':0,'comments':7},T1,T1), ({'views':300,'cover_click_rate':12},T2,T3),
            ({'comments':None,'new_followers':-5},T3,T3)]):
            r=record('同名笔记','2026-09-01',dict(metrics=values,units_version='percent-v1' if index==1 else 'fraction-v1',
                observed_at=observed,time_confidence='reliable',metric_scope='cumulative'))
            p=imports._save_preview(self.path,A,1,'text',str(index)*64,[r],True)
            with patch.object(metrics,'_utc_now',return_value=imported): confirm(self.path,p)
        new=compare.read_view(self.path,A,[1],reconstruct=True)['rows']['w-a/1/11']
        self.assertEqual((new['views'],new['likes'],new['comments'],new['new_followers']),(300,0,None,-5))
        self.assertEqual(new['cover_click_rate'],0.12)
        at=metrics.read_as_of(self.path,A,11,as_of=T2,metric_scope='cumulative')
        self.assertEqual(at['observation']['views'],100)
        self.assertEqual(metrics.read_as_of(self.path,A,11,as_of=T1,metric_scope='period',period_start=T1,period_end=T1)['status'],'missing')
        self.assertEqual(metrics.read_as_of(self.path,A,12,as_of=T3,metric_scope='cumulative')['status'],'missing')
        self.assertEqual(len(metrics.read_history(self.path,A,11)['legacy']),1)

    def test_unknown_time_and_exact_period_are_separate_from_current(self):
        with patch.object(metrics,'_utc_now',return_value=T2):
            metrics.record_observation(self.path,A,11,source_record_key='period',metrics={'views':20},
                units_version='fraction-v1',observed_at=T2,time_confidence='reliable',metric_scope='period',period_start=T1,period_end=T2)
            metrics.record_observation(self.path,A,11,source_record_key='unknown',metrics={'views':999},units_version='fraction-v1')
        exact=metrics.read_as_of(self.path,A,11,as_of=T3,metric_scope='period',period_start=T1,period_end=T2)
        self.assertEqual(exact['observation']['views'],20)
        self.assertEqual(metrics.read_as_of(self.path,A,11,as_of=T3,metric_scope='period',period_start=T1,period_end=T3)['status'],'missing')
        self.assertEqual(len(metrics.read_history(self.path,A,11)['unknown']),1)

    def test_history_report_raw_strings_associations_archive_survive_note_and_account_edits(self):
        tables=('reports','report_accounts')
        before={t:rows(self.path,'SELECT * FROM '+t) for t in tables}
        execute(self.path,"UPDATE accounts SET name='改名后虚构账号' WHERE id=1")
        p=imports.preview_import(self.path,A,1,mode='text',source=text_source('同名笔记','2026-09-01'),overwrite=True)
        confirm(self.path,p)
        after={t:rows(self.path,'SELECT * FROM '+t) for t in tables}
        self.assertFalse(compare.differences('history',before,after))
        self.assertEqual(before['reports'][0]['status'],'archived')
        changed=deepcopy(after);changed['reports'][0]['content_snapshot_json']='{}'
        self.assertTrue(compare.differences('history',before,changed))

    def test_report_facts_display_and_markdown_from_comparable_read_views(self):
        left=compare.read_view(self.path,A,[1]);right=compare.read_view(self.path,A,[1],reconstruct=True)
        def build(view):
            notes=[dict(n,id=view['metadata'][key]['id']) for key,n in view['rows'].items() if not n['is_hidden'] and n['publish_date']]
            return build_document(notes,{'id':1,'name':'虚构账号甲'},dict(label='虚构周期',dateFrom='2026-09-01',dateTo='2026-09-07',timezone='Asia/Shanghai'),DEFAULT_SETTINGS)
        old,new=build(left),build(right)
        self.assertTrue(old['complete']['contentSnapshot']['markdown'])
        self.assertFalse(compare.differences('report',old,new))

    def test_ambiguous_identity_is_review_and_mapping_cannot_hide_duplicates(self):
        execute(self.path,"INSERT INTO notes(id,account_id,title,publish_date) VALUES (42,1,'同名笔记','2026-09-01')")
        p=imports.preview_import(self.path,A,1,mode='text',source=text_source('同名笔记','2026-09-01'))
        self.assertEqual(p['items'][0]['planned_action'],'review')
        with self.assertRaises(ValueError):compare.read_view(self.path,A,[1],note_keys={11:'same',42:'same'})
        with patch.object(settings,'DB_PATH',self.path):
            items,_=database.parse_notes_from_text(1,text_source('同名笔记','2026-09-01'))
        self.assertEqual(items[0]['planned_action'],'review')

    def test_material_levels_partial_ocr_duplicate_slots_and_unknown_cover(self):
        page='【页面描述】\n虚构页面正文'
        cases=[({}, {'content':''}, {},'M0'),
            ({'raw_content':page},{'content':page},{},'M1'),
            ({'raw_content':page,'assets':[asset(body=False,cover=True)]},{'content':page,'cover_url':URL},
             {'cover_role':'cover','cover_source':'media_container','cover_confirmed':True},'M2'),
            ({'assets':[asset(status='not_started',text=None)],'expected_body_pages':1},{'content':'【正文图片 OCR】\n未执行'},
             {'body_image_urls':[URL]},'M3'),
            (complete_material(),{'content':page+'\n【正文图片 OCR】\n虚构的逐页原文','cover_url':URL},
             {'cover_role':'cover','cover_source':'media_container','cover_confirmed':True,'body_image_urls':[URL]},'M4')]
        for i,(material,old,evidence,level) in enumerate(cases):
            content=materials.record_material(self.path,A,11,source_record_key='level'+str(i),expected_material_version=i+1,material=material)
            baseline=evaluate_material_evidence(old,evidence)
            self.assertEqual(content['materialEvidence']['materialLevel'],level)
            self.assertFalse(compare.differences(level,baseline['allowedCapabilities'],content['materialEvidence']['allowedCapabilities']))
        payload=complete_material();payload['assets'][1].update(ocr_status='failed',ocr_raw_text=None)
        content=materials.record_material(self.path,A,11,source_record_key='partial',expected_material_version=6,material=payload)
        self.assertEqual([a['image_url'] for a in content['assets']],[URL,URL])
        self.assertEqual(content['body_ocr_state'],'partial')
        self.assertFalse(content['materialEvidence']['allowedCapabilities']['imageText'])
        p=imports.preview_import(self.path,A,1,mode='text',source=text_source(extra='封面: '+URL+'\n图片2: '+URL+'\n'))
        result=confirm(self.path,p)
        unknown=materials.read_content(self.path,A,result['items'][0]['content_id'])
        self.assertFalse(unknown['materialEvidence']['hasReliableCover'])
        self.assertEqual(len(unknown['assets']),2)

    def test_query_only_connection_and_changed_snapshot_fail_closed(self):
        before=compare.inventory(self.path)
        account=identity._account
        def attempted_write(conn,subject,account_id):
            conn.execute("UPDATE notes SET title='unexpected' WHERE id=11")
            return account(conn,subject,account_id)
        with patch.object(identity,'_account',side_effect=attempted_write), self.assertRaises(sqlite3.OperationalError):
            compare.read_view(self.path,A,[1])
        self.assertEqual(before,compare.inventory(self.path))
        changed=deepcopy(before);changed['semantic_sha256']='changed'
        with patch.object(compare,'inventory',side_effect=[before,changed]),self.assertRaises(ValueError):
            compare.read_view(self.path,A,[1])
        for scope in ([],[1,1],[True]):
            with self.assertRaises(ValueError):compare.read_view(self.path,A,scope)

    def test_excel_date_alias_and_time_regression_without_year_inference(self):
        for column in ('首次发布时间','发布日期','发布时间','笔记发布时间'):
            parsed=imports._parse_excel(excel_source([{'笔记标题':'虚构日期',column:'2026-10-01 12:34:56'}]))[0]
            self.assertEqual(parsed['fields']['publish_date'],'2026-10-01')
            self.assertEqual(parsed['fields']['publish_at'],'2026-10-01 12:34:56')
            self.assertFalse(parsed['review'])
        parsed=imports._parse_excel(excel_source([{'笔记标题':'虚构日期','发布日期':'09-01'}]))[0]
        self.assertFalse(parsed['review']);self.assertNotIn('publish_at',parsed['fields'])
        self.assertNotIn('publish_date',parsed['fields'])

    def test_standard_report_matches_reviewed_exact_exception_ledger(self):
        report=compare.build_report(SEED,standard_cases(self.root),json.loads(LEDGER.read_text()))
        self.assertTrue(report['tool_cases_complete'],report['statistics'])
        self.assertTrue(report['phase36_complete'])
        self.assertEqual(report['pending_approval'],[])
        self.assertEqual(report['statistics'],dict(unexplained=0,defect=0,pending_product=0,accepted_synthetic=100))
        self.assertIn('仅合成范围验收通过',compare.chinese_summary(report))


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] in ('--report','--inspect'):
        with tempfile.TemporaryDirectory() as directory:
            cases=standard_cases(Path(directory))
            exceptions=json.loads(LEDGER.read_text()) if sys.argv[1]=='--report' else []
            report=compare.build_report(SEED,cases,exceptions)
        if sys.argv[1]=='--report' and not report['tool_cases_complete']:
            raise SystemExit('Unexplained differences or defects: report acceptance failed')
        Path(sys.argv[2]).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print(compare.chinese_summary(report))
    else:
        unittest.main()
