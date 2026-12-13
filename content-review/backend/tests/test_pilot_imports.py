"""Synthetic import protocol: actual parsers, authorization, process faults and restore."""
from contextlib import closing
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, StrictStr

import database
import db_governance as governance
from db_inventory import inventory_database
from migration_integrity import validate_manifest
import pilot_identity as identity
import pilot_imports as imports
import pilot_materials as materials
import pilot_metrics as metrics
from pilot_schema import PILOT_MANIFEST, PILOT_MIGRATIONS, migrate_synthetic, synthetic_connection
from test_pilot_identity import initialize_synthetic, seed_ownership, snapshot
from test_pilot_materials import complete_material, seed_historical_sentinels

A, B = 'issuer:user-a', 'issuer:user-b'


def text_source(title='虚构新笔记', date='2026-10-01', extra='', content='【页面描述】\n虚构正文'):
    return f'---笔记START---\n标题: {title}\n发布时间: {date}\n{extra}正文: {content}\n---笔记END---'


def excel_source(rows=None):
    import pandas as pd
    out = io.BytesIO()
    pd.DataFrame(rows if rows is not None else [{'笔记标题':'虚构表格笔记','发布日期':'2026-10-01','点赞':0,'涨粉':-3,'封面点击率':'12%'}]).to_excel(out,index=False)
    return out.getvalue()


def record(title='虚构新笔记', date='2026-10-01', observation=None, material=None):
    r = imports._record({'title':title,'publish_date':date}, '虚构原始输入', 1)
    r.update(observation=observation,material=material)
    return r


class ConfirmPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    account_id: StrictInt
    batch_id: StrictStr
    preview_sha256: StrictStr
    confirmed: StrictBool


def test_app(path):
    app = FastAPI()
    def actor(authorization: str = Header(default='')):
        subject = {'Bearer synthetic-a':A,'Bearer synthetic-b':B}.get(authorization)
        if subject is None: raise HTTPException(401,'unauthenticated')
        return subject
    def call(fn,*args,**kwargs):
        try: return fn(path,*args,**kwargs)
        except identity.ResourceNotFound: raise HTTPException(404,'unavailable')
        except imports.ImportIssue as exc: raise HTTPException(exc.status,exc.code)
    @app.post('/confirm')
    def confirm(payload: ConfirmPayload, subject=Depends(actor)):
        return call(imports.confirm_import,subject,**payload.model_dump())
    @app.get('/preview/{account_id}/{batch_id}')
    def preview(account_id:int,batch_id:str,subject=Depends(actor)):
        return call(imports.read_preview,subject,account_id,batch_id)
    return app


class ExcelFieldAliasTests(unittest.TestCase):
    def test_help_documented_columns_keep_metrics(self):
        rows = imports._parse_excel(excel_source([{'笔记标题':'模拟笔记','发布日期':'2026-10-03',
            '阅读数':100,'点赞数':10,'收藏数':3,'评论数':1,'内容类型':'图文'}]))
        self.assertEqual(rows[0]['observation']['metrics'], dict(views=100,likes=10,saves=3,comments=1))
        self.assertEqual(rows[0]['fields']['content_type'], '图文')

    def test_alias_collision_is_rejected_instead_of_discarding_data(self):
        with self.assertRaises(imports.ImportIssue):
            imports._parse_excel(excel_source([{'笔记标题':'模拟笔记','观看量':1,'阅读数':2}]))


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root/'synthetic.db'
        self.backups = self.root/'backups'
        initialize_synthetic(self.path)
        migrate_synthetic(self.path,self.backups)
        seed_ownership(self.path)

    def preview(self, mode='text', source=None, **kwargs):
        return imports.preview_import(self.path,A,1,mode=mode,
            source=source if source is not None else text_source() if mode=='text' else excel_source(),**kwargs)

    def records(self, rows, overwrite=False, account=1, subject=A):
        return imports._save_preview(self.path,subject,account,'text','a'*64,rows,overwrite)

    def confirm(self, preview, subject=A, account=1, **kwargs):
        batch = preview['batch']
        return imports.confirm_import(self.path,subject,account,**dict(batch_id=batch['batch_id'],
            preview_sha256=batch['preview_sha256'],confirmed=True,**kwargs))

    def row(self, sql, params=()):
        with closing(synthetic_connection(self.path)) as conn:
            return conn.execute(sql,params).fetchone()

    def mutate(self, sql, params=()):
        with closing(synthetic_connection(self.path)) as conn, conn:
            conn.execute(sql,params)

    def issue(self, code, call):
        with self.assertRaises(imports.ImportIssue) as caught: call()
        self.assertEqual(caught.exception.code,code)
        return caught.exception

    def test_raw_excel_and_text_never_open_default_connection_and_keep_numeric_semantics(self):
        with patch.object(database,'get_connection',side_effect=AssertionError('default connection forbidden')):
            excel = self.confirm(self.preview('excel'))
            text = self.confirm(self.preview(source=text_source(extra='点赞: 0\n评论: \n')))
        note = self.row('SELECT * FROM notes WHERE id=?',(excel['items'][0]['note_id'],))
        self.assertEqual((note['likes'],note['new_followers'],note['cover_click_rate']),(0,-3,0.12))
        self.assertIsNone(note['views'])
        other = self.row('SELECT * FROM notes WHERE id=?',(text['items'][0]['note_id'],))
        self.assertEqual(other['likes'],0)
        self.assertIsNone(other['comments'])
        self.assertIsNone(other['saves'])
        obs = self.row('SELECT * FROM note_metric_observations WHERE id=?',(text['items'][0]['observation_id'],))
        self.assertIsNone(obs['observed_at'])
        self.assertEqual(obs['time_confidence'],'unknown')

    def test_excel_omitted_column_preserves_value_explicit_blank_clears(self):
        self.mutate('UPDATE notes SET views=100,likes=20 WHERE id=11')
        p = self.preview('excel',excel_source([{'笔记标题':'同名笔记','发布日期':'2026-09-01','点赞':None}]),overwrite=True)
        self.confirm(p)
        note = self.row('SELECT views,likes FROM notes WHERE id=11')
        self.assertEqual(tuple(note),(100,None))

    def test_fraction_units_are_explicit_and_invalid_numbers_are_preview_errors(self):
        for value in [1.2,True,float('inf')]:
            p = self.records([record(observation=dict(metrics={'cover_click_rate':value},units_version='fraction-v1'))])
            self.assertEqual(p['items'][0]['planned_action'],'error')
            self.issue('no_executable_items',lambda:self.confirm(p))
        p = self.records([record(observation=dict(metrics={'cover_click_rate':12},units_version='percent-v1'))])
        result = self.confirm(p)
        self.assertEqual(self.row('SELECT cover_click_rate FROM notes WHERE id=?',(result['items'][0]['note_id'],))[0],0.12)

    def test_receipt_accepts_integer_inputs_stored_with_real_affinity(self):
        for value in (0,1):
            p=self.records([record('数值存储'+str(value),observation=dict(
                metrics={'cover_click_rate':value,'avg_view_duration':value},units_version='fraction-v1'))])
            result=self.confirm(p)
            self.assertEqual(result,self.confirm(p))
            self.assertEqual(result,imports.read_preview(self.path,A,1,p['batch']['batch_id'])['receipt'])
            row=self.row('SELECT cover_click_rate,avg_view_duration FROM note_metric_observations WHERE id=?',
                         (result['items'][0]['observation_id'],))
            self.assertEqual(tuple(row),(float(value),float(value)))

    def test_five_actions_counts_and_nonexecuted_rows(self):
        self.mutate("INSERT INTO notes(account_id,title,publish_date) VALUES (1,'第二篇','2026-09-02')")
        change = record('同名笔记','2026-09-01',dict(metrics={'likes':5},units_version='fraction-v1'))
        same = record('同名笔记','2026-09-01')
        bad = record(''); review = record('第二篇','2026-09-02')
        p = self.records([record(),change,same,bad,review],True)
        self.assertEqual([r['planned_action'] for r in p['items']],['insert','update','skip','error','review'])
        result = self.confirm(p)
        self.assertEqual(result['counts'],dict.fromkeys(imports.ACTIONS,1))
        self.assertEqual([r['outcome'] for r in result['items']],['written','written','not_written','not_written','not_written'])
        self.assertEqual(self.row('SELECT COUNT(*) FROM notes')[0],7)

    def test_same_batch_duplicate_target_and_identity_all_require_review(self):
        for rows in [[record(),record()], [record('同名笔记','2026-09-01',dict(metrics={'likes':2},units_version='fraction-v1'))]*2]:
            p=self.records(rows,True)
            self.assertEqual([r['planned_action'] for r in p['items']],['review','review'])
            self.issue('no_executable_items',lambda:self.confirm(p))
        a,b=record('甲'),record('乙')
        a['identity']=b['identity']={'platform_note_id':'a'*24}
        p=self.records([a,b]);self.assertTrue(all(i['planned_action']=='review' for i in p['items']))

    def test_empty_invalid_and_all_skipped_batches(self):
        self.issue('empty_batch',lambda:self.preview(source=''))
        self.issue('invalid_request',lambda:self.preview(mode='csv'))
        p=self.records([record('同名笔记','2026-09-01')])
        self.issue('no_executable_items',lambda:self.confirm(p))
        self.assertEqual(self.row('SELECT COUNT(*) FROM import_receipts')[0],0)

    def test_mixed_identity_duplicate_and_existing_pending_review_cannot_write(self):
        a,b=record(),record()
        a['identity']={'platform_note_id':'a'*24}
        p=self.records([a,b])
        self.assertEqual([i['planned_action'] for i in p['items']],['review','review'])
        identity.record_identity(self.path,A,11,platform_note_id='a'*24)
        identity.record_identity(self.path,A,11,url='invalid-url')
        r=record('同名笔记','2026-09-01',dict(metrics={'likes':7},units_version='fraction-v1'))
        r['identity']={'platform_note_id':'a'*24}
        p=self.records([r],True)
        self.assertEqual(p['items'][0]['planned_action'],'review')
        self.issue('no_executable_items',lambda:self.confirm(p))

    def test_invalid_excel_large_integer_and_empty_material(self):
        self.issue('invalid_source',lambda:self.preview('excel',b'invalid spreadsheet'))
        p=self.preview('excel',excel_source([{'笔记标题':'大数字','发布日期':'2026-10-01','点赞':'1e9999'}]))
        self.assertEqual(p['items'][0]['planned_action'],'error')
        result=self.confirm(self.preview(source=text_source(content='')))
        self.assertIsNone(result['items'][0]['content_id'])

    def test_explicit_content_type_not_reverted_by_inherited_material_field(self):
        r=record('同名笔记','2026-09-01',material={'raw_content':'新正文'})
        r['fields']['content_type']='图文'
        result=self.confirm(self.records([r],True))
        self.assertEqual(self.row('SELECT content_type FROM notes WHERE id=11')[0],'图文')
        content=materials.read_content(self.path,A,result['items'][0]['content_id'])
        self.assertEqual(content['raw_content_type'],'图文')

    def test_reliable_period_metadata_retained_without_guessing_publish_date(self):
        obs=dict(metrics={'views':0,'new_followers':-2},units_version='fraction-v1',
                 observed_at='2026-10-01T00:00:00Z',time_confidence='reliable',metric_scope='period',
                 period_start='2026-09-24T00:00:00Z',period_end='2026-10-01T00:00:00Z')
        result=self.confirm(self.records([record(observation=obs)]))
        row=self.row('SELECT * FROM note_metric_observations WHERE id=?',(result['items'][0]['observation_id'],))
        self.assertEqual((row['metric_scope'],row['time_confidence'],row['views']),('period','reliable',0))
        self.assertTrue(row['period_start'].startswith('2026-09-24'))
        self.assertTrue(row['observed_at'].startswith('2026-10-01'))

    def test_same_batch_response_loss_returns_identical_receipt_even_after_target_changes(self):
        p=self.preview();first=self.confirm(p)
        self.mutate("UPDATE notes SET title='后续编辑' WHERE id=?",(first['items'][0]['note_id'],))
        before=snapshot(self.path)
        self.assertEqual(first,self.confirm(p))
        with patch.object(imports,'_now',return_value='2099-01-01T00:00:00.000000+00:00'):
            self.assertEqual(first,self.confirm(p))
        self.assertEqual(before,snapshot(self.path))
        bad=deepcopy(p);bad['batch']['preview_sha256']='b'*64
        self.issue('digest_conflict',lambda:self.confirm(bad))

    def test_expired_unconfirmed_preview_does_not_write_or_disappear(self):
        p=self.preview();before=snapshot(self.path)
        with patch.object(imports,'_now',return_value='2099-01-01T00:00:00.000000+00:00'):
            self.issue('expired',lambda:self.confirm(p))
            self.assertEqual(imports.read_preview(self.path,A,1,p['batch']['batch_id'])['state'],'expired')
        self.assertEqual(before,snapshot(self.path))

    def test_unauthorized_same_space_other_creator_and_revocation(self):
        p=self.preview();identifier=p['batch']['batch_id']
        for subject,account in [(B,1),(A,2),(A,4),('absent',1)]:
            for call in [lambda:self.confirm(p,subject,account),lambda:imports.read_preview(self.path,subject,account,identifier)]:
                with self.assertRaises(identity.ResourceNotFound):call()
        self.mutate("INSERT INTO workspace_memberships VALUES ('w-a','u-b','member')")
        with self.assertRaises(identity.ResourceNotFound):self.confirm(p,B)
        self.assertEqual(imports.list_batches(self.path,B,1),[])
        self.confirm(p)
        self.mutate("DELETE FROM workspace_memberships WHERE user_id='u-a'")
        for call in [lambda:self.confirm(p),lambda:imports.read_preview(self.path,A,1,identifier),lambda:self.preview()]:
            with self.assertRaises(identity.ResourceNotFound):call()

    def test_revocation_between_preview_and_first_confirmation(self):
        p=self.preview()
        self.mutate("DELETE FROM workspace_memberships WHERE user_id='u-a'")
        before=snapshot(self.path)
        with self.assertRaises(identity.ResourceNotFound):self.confirm(p)
        self.assertEqual(before,snapshot(self.path))

    def test_http_strict_payload_no_subject_override_and_error_statuses(self):
        p=self.preview();b=p['batch']
        request=dict(account_id=1,batch_id=b['batch_id'],preview_sha256=b['preview_sha256'],confirmed=True)
        with TestClient(test_app(self.path)) as client:
            for extra in [dict(workspace_id='w-b'),dict(subject=B),dict(items=[]),dict(confirmed='true')]:
                self.assertEqual(client.post('/confirm',json=dict(request,**extra),headers={'Authorization':'Bearer synthetic-a'}).status_code,422)
            self.assertEqual(client.post('/confirm',json=request).status_code,401)
            self.assertEqual(client.post('/confirm',json=request,headers={'Authorization':'Bearer synthetic-b'}).status_code,404)
            for identifier in [b['batch_id'],'absent']:
                response=client.get('/preview/1/'+identifier,headers={'Authorization':'Bearer synthetic-b'})
                self.assertEqual((response.status_code,response.json()),(404,{'detail':'unavailable'}))
            self.assertEqual(client.post('/confirm',json=dict(request,confirmed=False),headers={'Authorization':'Bearer synthetic-a'}).status_code,400)
            self.assertEqual(client.post('/confirm',json=dict(request,preview_sha256='b'*64),headers={'Authorization':'Bearer synthetic-a'}).status_code,409)
            with patch.object(imports,'_now',return_value='2099-01-01T00:00:00.000000+00:00'):
                self.assertEqual(client.post('/confirm',json=request,headers={'Authorization':'Bearer synthetic-a'}).status_code,410)
            first=client.post('/confirm',json=request,headers={'Authorization':'Bearer synthetic-a'})
            self.assertEqual(first.status_code,200)
            self.assertEqual(first.json(),client.post('/confirm',json=request,headers={'Authorization':'Bearer synthetic-a'}).json())

    def test_all_target_changes_conflict_without_partial_writes(self):
        changes=[lambda:self.mutate('UPDATE notes SET views=123 WHERE id=11'),
            lambda:metrics.record_observation(self.path,A,11,source_record_key='outside',metrics={'likes':9},units_version='fraction-v1'),
            lambda:materials.record_material(self.path,A,11,source_record_key='outside',expected_material_version=0,material={'raw_content':'另一版'}),
            lambda:self.mutate("UPDATE notes SET title='改名' WHERE id=11")]
        backup,_,_=governance.create_backup(self.path,self.backups)
        changes.append(lambda:identity.record_identity(self.path,A,11,url='bad'))
        for i,change in enumerate(changes):
            governance.restore_backup(backup,self.path,self.backups,confirm=True)
            p=self.records([record('独立新增'+str(i)),record('同名笔记','2026-09-01',dict(metrics={'likes':i+30},units_version='fraction-v1'))],True)
            self.assertEqual(p['items'][1]['planned_action'],'update')
            change();before=snapshot(self.path)
            self.issue('conflict',lambda:self.confirm(p))
            self.assertEqual(before,snapshot(self.path))

    def test_two_batches_same_target_second_conflicts(self):
        rows=[record('同名笔记','2026-09-01',dict(metrics={'likes':3},units_version='fraction-v1'))]
        a=self.records(rows,True);b=self.records(rows,True)
        self.confirm(a);before=snapshot(self.path)
        self.issue('conflict',lambda:self.confirm(b));self.assertEqual(before,snapshot(self.path))

    def test_insert_candidate_appears_and_new_upload_is_not_same_batch(self):
        a=self.preview();b=self.preview()
        self.assertNotEqual(a['batch']['batch_id'],b['batch']['batch_id'])
        self.confirm(a);before=snapshot(self.path)
        self.issue('conflict',lambda:self.confirm(b));self.assertEqual(before,snapshot(self.path))

    def test_different_accounts_and_targets_succeed_independently(self):
        a=self.records([record()]);b=self.records([record()],account=2,subject=B)
        self.confirm(a);self.confirm(b,B,2)
        self.assertEqual(self.row('SELECT COUNT(*) FROM import_receipts')[0],2)

    def test_target_deletion_is_restricted_and_external_loss_detected(self):
        p=self.records([record('同名笔记','2026-09-01',dict(metrics={'likes':3},units_version='fraction-v1'))],True)
        with self.assertRaises(sqlite3.IntegrityError):self.mutate('DELETE FROM notes WHERE id=11')
        # Deliberate corruption through an outside connection; service deletion is disallowed.
        with sqlite3.connect(self.path) as conn: conn.execute('DELETE FROM notes WHERE id=11')
        self.issue('conflict',lambda:self.confirm(p))

    def test_unknown_dates_and_conflicting_identity_are_conservative(self):
        p=self.preview(source=text_source('同名笔记',''))
        self.assertEqual(p['items'][0]['planned_action'],'review')
        p=self.records([dict(record(),identity={'url':'https://example.invalid/a'})])
        self.assertEqual(p['items'][0]['planned_action'],'review')
        identity.record_identity(self.path,A,11,platform_note_id='a'*24)
        p=self.records([dict(record('同名笔记','2026-09-01'),identity={'platform_note_id':'a'*24})],True)
        self.assertEqual(p['items'][0]['planned_action'],'skip')

    def test_raw_text_keeps_duplicate_image_urls_and_never_confirms_legacy_cover(self):
        body='【页面描述】\n正文\n【正文图片 OCR】\n【图片1】\n第一张原文\n【图片2】\n第二张原文\n【采集状态】\n封面图: 有\n图片1角色: 正文第一页\n正文图片 OCR: 部分失败'
        p=self.preview(source=text_source(extra='封面: https://example.invalid/a.png\n图片2: https://example.invalid/a.png\n',content=body))
        result=self.confirm(p);content=materials.read_content(self.path,A,result['items'][0]['content_id'])
        self.assertEqual(content['raw_content'],body)
        self.assertEqual([a['image_url'] for a in content['assets'] if a['image_url']],['https://example.invalid/a.png']*2)
        self.assertFalse(any(a['role_confirmed'] for a in content['assets']))
        self.assertNotEqual(content['body_ocr_state'],'complete')

    def test_source_slices_recover_crlf_spaces_and_whole_original_input(self):
        source=' \r\n'+text_source('原文一',content='  【页面描述】\n正文  ').replace('\n','\r\n')+'\r\n\r\n'+text_source('原文二').replace('\n','\r\n')+'\r\n '
        p=self.preview(source=source)
        self.assertEqual(''.join(json.loads(i['normalized_json'])['input']['raw_input'] for i in p['items']),source)
        self.confirm(p)
        saved=imports.read_preview(self.path,A,1,p['batch']['batch_id'])
        self.assertEqual(''.join(json.loads(i['normalized_json'])['input']['raw_input'] for i in saved['items']),source)

    def test_synthetic_ocr_evidence_and_material_versions_share_receipt(self):
        r=record(material=complete_material(),observation=dict(metrics={'likes':0,'new_followers':-2},units_version='fraction-v1'))
        result=self.confirm(self.records([r]))
        content=materials.read_content(self.path,A,result['items'][0]['content_id'])
        self.assertEqual(content['body_ocr_state'],'complete')
        self.assertEqual(content['source_batch_id'],result['batch_id'])
        r['material']['assets'][1].update(ocr_status='failed',ocr_raw_text=None)
        second=self.confirm(self.records([r],True))
        content=materials.read_content(self.path,A,second['items'][0]['content_id'])
        self.assertEqual(content['material_version'],2)
        self.assertNotEqual(content['body_ocr_state'],'complete')

    def test_material_omissions_preserve_group_and_unchanged_does_not_append(self):
        r=record(material=complete_material());first=self.confirm(self.records([r]))
        same=self.records([r],True)
        self.assertEqual(same['items'][0]['planned_action'],'skip')
        self.issue('no_executable_items',lambda:self.confirm(same))
        changed=record(material={'raw_content':'【页面描述】\n更新正文'})
        second=self.confirm(self.records([changed],True))
        content=materials.read_content(self.path,A,second['items'][0]['content_id'])
        self.assertEqual(len(content['assets']),2)
        self.assertEqual(first['items'][0]['material_version'],1)

    def test_nonoverwrite_does_not_replace_existing_material(self):
        p=self.records([record('同名笔记','2026-09-01',material={'raw_content':'新材料'})])
        self.assertEqual(p['items'][0]['planned_action'],'skip')
        self.assertEqual(self.row('SELECT content FROM notes WHERE id=11')[0],'甲的正文')

    def test_unsupported_parser_rejects_pending_but_not_success_receipt(self):
        a=self.preview();self.confirm(a);b=self.preview(source=text_source('另一个'))
        with patch.object(imports,'PARSER_VERSION','future'):
            self.confirm(a)
            self.issue('unsupported_contract',lambda:self.confirm(b))

    def test_all_six_triggers_replace_foreign_keys_and_read_index(self):
        p=self.preview();self.confirm(p);before=snapshot(self.path)
        with closing(synthetic_connection(self.path)) as conn:
            for table in ['import_batches','import_items','import_receipts']:
                row=dict(conn.execute('SELECT * FROM '+table+' LIMIT 1').fetchone())
                for sql in ['UPDATE '+table+' SET batch_id=batch_id','DELETE FROM '+table]:
                    with self.assertRaises(sqlite3.IntegrityError):conn.execute(sql)
                    conn.rollback()
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(f'INSERT OR REPLACE INTO {table} ({",".join(row)}) VALUES ({",".join("?" for _ in row)})',tuple(row.values()))
                conn.rollback()
            item=dict(conn.execute('SELECT * FROM import_items LIMIT 1').fetchone())
            for changes in [dict(item_no=10,workspace_id='w-b'),dict(item_no=10,matched_note_id=21,planned_action='skip',expected_material_version=None)]:
                with self.assertRaises(sqlite3.IntegrityError):imports._insert(conn,'import_items',dict(item,**changes))
                conn.rollback()
            plan=conn.execute('EXPLAIN QUERY PLAN SELECT batch_id FROM import_batches WHERE workspace_id=? AND account_id=? ORDER BY created_at,batch_id',('w-a',1)).fetchall()
            self.assertIn('idx_import_batches_account_created',str([tuple(r) for r in plan]))
        self.assertEqual(before,snapshot(self.path))

    def test_payload_tampering_missing_extra_and_reordered_rows_detected(self):
        p=self.records([record('一'),record('二')]);identifier=p['batch']['batch_id']
        self.mutate('DROP TRIGGER import_items_no_update')
        self.mutate("UPDATE import_items SET normalized_json='{}' WHERE batch_id=? AND item_no=1",(identifier,))
        self.issue('preview_integrity',lambda:self.confirm(p))
        q=self.preview();self.mutate('DROP TRIGGER import_items_no_delete')
        self.mutate('DELETE FROM import_items WHERE batch_id=?',(q['batch']['batch_id'],))
        self.issue('preview_integrity',lambda:self.confirm(q))
        r=self.preview();item=dict(r['items'][0],item_no=2)
        with closing(synthetic_connection(self.path)) as conn,conn:imports._insert(conn,'import_items',item)
        self.issue('preview_integrity',lambda:self.confirm(r))
        t=self.records([record('三'),record('四')])
        self.mutate('UPDATE import_items SET item_no=item_no+10 WHERE batch_id=?',(t['batch']['batch_id'],))
        self.issue('preview_integrity',lambda:self.confirm(t))

    def test_receipt_corruption_is_detected_on_read_and_retry(self):
        p=self.preview();self.confirm(p)
        self.mutate('DROP TRIGGER import_receipts_no_update')
        self.mutate("UPDATE import_receipts SET result_json='{}'")
        self.issue('receipt_integrity',lambda:self.confirm(p))
        self.issue('receipt_integrity',lambda:imports.read_preview(self.path,A,1,p['batch']['batch_id']))

    def test_receipt_validates_observation_content_not_only_its_reference(self):
        p=self.preview('excel');self.confirm(p)
        self.mutate('DROP TRIGGER observations_no_update')
        self.mutate('UPDATE note_metric_observations SET likes=123')
        self.issue('receipt_integrity',lambda:self.confirm(p))

    def test_missing_reference_rejected_even_with_recomputed_receipt_digest(self):
        p=self.preview('excel');result=self.confirm(p)
        result['items'][0]['observation_id']=None
        self.mutate('DROP TRIGGER import_receipts_no_update')
        self.mutate('UPDATE import_receipts SET result_json=?,result_sha256=?',
                    (imports._json(result),imports._digest(result)))
        self.issue('receipt_integrity',lambda:self.confirm(p))

    def test_backup_actual_restore_replays_original_receipt(self):
        p=self.preview();first=self.confirm(p);before=snapshot(self.path)
        backup,_,_=governance.create_backup(self.path,self.backups)
        self.confirm(self.preview(source=text_source('后来新增')))
        governance.restore_backup(backup,self.path,self.backups,confirm=True)
        self.assertEqual(before,snapshot(self.path));self.assertEqual(first,self.confirm(p))

    def test_import_preserves_unrelated_old_history_and_rows(self):
        seed_historical_sentinels(self.path);before=snapshot(self.path)
        self.confirm(self.preview())
        after=snapshot(self.path)
        changed={'notes','sqlite_sequence','note_identities','note_content','note_assets','import_batches','import_items','import_receipts'}
        for name in before['tables']:
            if name not in changed:self.assertEqual(before['tables'][name],after['tables'][name],name)
        old=before['tables']['notes']['rows'];ids={r['id_sha256'] for r in old}
        self.assertEqual(old,[r for r in after['tables']['notes']['rows'] if r['id_sha256'] in ids])
        self.assertEqual(self.row("SELECT seq FROM sqlite_sequence WHERE name='notes'")[0],42)

    def process(self, code, *args):
        return subprocess.run([sys.executable,'-c',code,str(self.path),*args],capture_output=True,timeout=20,
            env=dict(os.environ,PYTHONPATH=os.pathsep.join([str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)])))

    def test_pending_preview_survives_restart_and_response_lost_after_commit(self):
        p=self.preview();request=json.dumps(dict(batch_id=p['batch']['batch_id'],preview_sha256=p['batch']['preview_sha256'],confirmed=True))
        code="import os,sys,json; from pilot_imports import confirm_import; confirm_import(sys.argv[1], 'issuer:user-a',1,**json.loads(sys.argv[2])); os._exit(73)"
        result=self.process(code,request);self.assertEqual(result.returncode,73,result.stderr)
        first=self.confirm(p);self.assertEqual(first,self.confirm(p))
        self.assertEqual(self.row('SELECT COUNT(*) FROM import_receipts')[0],1)

    def test_two_independent_processes_same_batch_return_identical_result(self):
        p=self.preview();request=json.dumps(dict(batch_id=p['batch']['batch_id'],preview_sha256=p['batch']['preview_sha256'],confirmed=True))
        code="import sys,json; from pilot_imports import confirm_import; print(json.dumps(confirm_import(sys.argv[1], 'issuer:user-a',1,**json.loads(sys.argv[2])),sort_keys=True))"
        env=dict(os.environ,PYTHONPATH=os.pathsep.join([str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]))
        children=[subprocess.Popen([sys.executable,'-c',code,str(self.path),request],stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env) for _ in range(2)]
        outputs=[p.communicate(timeout=20) for p in children]
        self.assertEqual([p.returncode for p in children],[0,0],outputs)
        self.assertEqual(outputs[0][0],outputs[1][0]);self.assertEqual(self.row('SELECT COUNT(*) FROM import_receipts')[0],1)

    def test_two_processes_different_batches_same_target_have_one_conflict(self):
        rows=[record('同名笔记','2026-09-01',dict(metrics={'likes':8},units_version='fraction-v1'))]
        previews=[self.records(rows,True),self.records(rows,True)]
        code='''
import sys,json
from pilot_imports import confirm_import,ImportIssue
try:
    confirm_import(sys.argv[1],'issuer:user-a',1,**json.loads(sys.argv[2]))
    print('written')
except ImportIssue as exc:print(exc.code)
'''
        env=dict(os.environ,PYTHONPATH=os.pathsep.join([str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]))
        children=[]
        for p in previews:
            b=p['batch'];request=json.dumps(dict(batch_id=b['batch_id'],preview_sha256=b['preview_sha256'],confirmed=True))
            children.append(subprocess.Popen([sys.executable,'-c',code,str(self.path),request],stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env))
        outputs=[p.communicate(timeout=20) for p in children]
        self.assertEqual([p.returncode for p in children],[0,0],outputs)
        self.assertCountEqual([o[0].decode().strip() for o in outputs],['written','conflict'])
        self.assertEqual(self.row('SELECT COUNT(*) FROM import_receipts')[0],1)

    def test_each_business_sql_failure_rolls_back_both_modes_and_all_rows(self):
        opener=identity.synthetic_connection
        class Fault:
            def __init__(self,conn,step):self.conn,self.step,self.count=conn,step,0
            def __getattr__(self,name):return getattr(self.conn,name)
            def execute(self,sql,*args):
                result=self.conn.execute(sql,*args)
                if sql.lstrip().upper().startswith(('INSERT ','UPDATE ')):
                    self.count+=1
                    if self.count==self.step:raise sqlite3.OperationalError('simulated write failure')
                return result
        for mode in ['text','excel']:
            source='\n'.join(text_source('条目'+str(i),extra='点赞: 0\n') for i in range(3)) if mode=='text' else excel_source([{'笔记标题':'表格'+str(i),'发布日期':'2026-10-01','点赞':i} for i in range(3)])
            p=self.preview(mode,source);before=snapshot(self.path)
            step=1
            while True:
                proxies=[]
                def faulty(path):
                    proxy=Fault(opener(path),step);proxies.append(proxy);return proxy
                with patch.object(identity,'synthetic_connection',side_effect=faulty):
                    try:result=self.confirm(p)
                    except imports.ImportIssue as exc:self.assertEqual(exc.code,'retryable')
                    else:
                        self.assertGreater(step,proxies[0].count)
                        break
                self.assertEqual(before,snapshot(self.path),(mode,step))
                step+=1
                self.assertLess(step,50)
            self.assertEqual(result['counts']['insert'],3)

    def test_asset_write_failure_rolls_back_notes_metrics_and_identity(self):
        r=record(material=complete_material(),observation=dict(metrics={'likes':2},units_version='fraction-v1'))
        p=self.records([r]);before=snapshot(self.path);original=materials._insert_row
        for step in [1,2,3]:
            count=[0]
            def fail(*args):
                result=original(*args);count[0]+=1
                if count[0]==step:raise sqlite3.OperationalError('asset failure')
                return result
            with patch.object(materials,'_insert_row',side_effect=fail):self.issue('retryable',lambda:self.confirm(p))
            self.assertEqual(before,snapshot(self.path))
        self.confirm(p)

    def test_preview_write_failure_leaves_no_partial_batch(self):
        before=snapshot(self.path);original=imports._insert
        def fail(*args):
            result=original(*args)
            if args[1]=='import_items':raise sqlite3.OperationalError('preview failure')
            return result
        with patch.object(imports,'_insert',side_effect=fail):self.issue('retryable',lambda:self.preview())
        self.assertEqual(before,snapshot(self.path))

    def test_process_exit_before_commit_rolls_back_and_same_preview_retries(self):
        p=self.preview();before=snapshot(self.path)
        request=json.dumps(dict(batch_id=p['batch']['batch_id'],preview_sha256=p['batch']['preview_sha256'],confirmed=True))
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
        result=self.process(code,request);self.assertEqual(result.returncode,73,result.stderr)
        self.assertEqual(before,snapshot(self.path));self.confirm(p)

    def test_commit_failure_before_and_after_commit_resolves_by_same_batch(self):
        opener=identity.synthetic_connection
        for after in [False,True]:
            p=self.preview(source=text_source('提交边界'+str(after)));before=snapshot(self.path)
            class Fault:
                def __init__(self,conn):self.conn=conn
                def __getattr__(self,name):return getattr(self.conn,name)
                def commit(self):
                    if after:self.conn.commit()
                    raise sqlite3.OperationalError('ambiguous commit failure')
            with patch.object(identity,'synthetic_connection',side_effect=lambda path:Fault(opener(path))):
                self.issue('retryable',lambda:self.confirm(p))
            if not after:self.assertEqual(before,snapshot(self.path))
            first=self.confirm(p);self.assertEqual(first,self.confirm(p))

    def test_real_lock_contention_returns_retryable_then_succeeds(self):
        p=self.preview();opener=identity.synthetic_connection
        def quick(path):
            conn=opener(path);conn.execute('PRAGMA busy_timeout=1');return conn
        with closing(synthetic_connection(self.path)) as blocker:
            blocker.execute('BEGIN IMMEDIATE')
            with patch.object(identity,'synthetic_connection',side_effect=quick):
                self.assertEqual(self.issue('retryable',lambda:self.confirm(p)).status,503)
            blocker.rollback()
        self.confirm(p)

    def test_undated_excel_and_text_keep_note_raw_input_and_receipt(self):
        for mode in ('excel','text'):
            for index,date in enumerate(('09-01','02/29','',None)):
                title='无年'+mode+str(index)
                if mode=='excel':
                    row={'笔记标题':title,'点赞':0}
                    if date is not None:row['发布日期']=date
                    source=excel_source([row])
                else:
                    source=text_source(title,date or '',extra='点赞: 0\n')
                    if date is None:source=source.replace('发布时间: \n','')
                p=self.preview(mode,source)
                self.assertEqual(p['items'][0]['planned_action'],'insert')
                frozen=json.loads(p['items'][0]['normalized_json'])['input']
                if mode=='excel':
                    if date:self.assertEqual(frozen['raw_input']['发布日期'],date)
                else:self.assertEqual(frozen['raw_input'],source)
                result=self.confirm(p);self.assertEqual(result,self.confirm(p))
                row=self.row('SELECT * FROM notes WHERE id=?',(result['items'][0]['note_id'],))
                self.assertEqual((row['publish_date'],row['publish_at'],row['likes']),('','',0))
                self.assertIsNone(self.row('SELECT observed_at FROM note_metric_observations WHERE note_id=?',(row['id'],))[0])

    def test_undated_notes_remain_visible_but_all_report_windows_exclude_them(self):
        from reports.service import LocalReportService
        from report_service import ReportService
        service=LocalReportService(lambda:ReportService(connect=lambda:synthetic_connection(self.path)))
        p=self.preview('excel',excel_source([{'笔记标题':'日期未知','发布日期':'09-01','观看量':9999}]))
        result=self.confirm(p);note_id=result['items'][0]['note_id']
        self.assertEqual(identity.read_note(self.path,A,note_id)['title'],'日期未知')
        for mode in ('week','month','custom'):
            selected,_,_,_,missing=service.query(dict(accountId=1,period=dict(mode=mode,timezone='Asia/Shanghai')))
            self.assertNotIn(note_id,[n['id'] for n in selected])
            self.assertEqual(missing,1)
            self.assertTrue(selected)

    def test_undated_ambiguity_duplicates_and_concurrent_previews_still_review(self):
        for mode in ('excel','text'):
            source=excel_source([{'笔记标题':'同名笔记','发布日期':'09-01'}]) if mode=='excel' else text_source('同名笔记','09-01')
            p=self.preview(mode,source,overwrite=True)
            self.assertEqual(p['items'][0]['planned_action'],'review')
        source=excel_source([{'笔记标题':'无年重复','发布日期':'09-01'}]*2)
        p=self.preview('excel',source)
        self.assertEqual([i['planned_action'] for i in p['items']],['review','review'])
        source=excel_source([{'笔记标题':'无年并发','发布日期':'09-01','点赞':0}])
        a,b=self.preview('excel',source),self.preview('excel',source)
        self.confirm(a)
        self.issue('conflict',lambda:self.confirm(b))
        self.assertEqual(self.preview('excel',source)['items'][0]['planned_action'],'review')

    def test_missing_year_never_clears_known_date_and_invalid_dates_stay_errors(self):
        pid='a'*24;identity.record_identity(self.path,A,11,platform_note_id=pid)
        for mode in ('excel','text'):
            source=excel_source([{'笔记标题':'同名笔记','发布日期':'09-01','链接':'https://www.xiaohongshu.com/explore/'+pid,'点赞':7}]) if mode=='excel' else text_source('同名笔记','09-01',extra='链接: https://www.xiaohongshu.com/explore/'+pid+'\n',content='新的虚构正文')
            p=self.preview(mode,source,overwrite=True);self.confirm(p)
            self.assertEqual(self.row('SELECT publish_date FROM notes WHERE id=11')[0],'2026-09-01')
        for value in ('13-40','02-30','2026-02-30','not-a-date'):
            for mode in ('excel','text'):
                source=excel_source([{'笔记标题':'错误日期','发布日期':value}]) if mode=='excel' else text_source('错误日期',value)
                self.assertEqual(self.preview(mode,source)['items'][0]['planned_action'],'error')

    def test_date_policy_version_keeps_success_receipts_but_rejects_old_pending(self):
        with patch.object(imports,'PARSER_VERSION','synthetic-import-v1'):
            pending=self.preview(source=text_source('旧预览'))
            done=self.preview(source=text_source('旧成功'));receipt=self.confirm(done)
        self.issue('unsupported_contract',lambda:self.confirm(pending))
        self.assertEqual(self.confirm(done),receipt)


class ImportMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.path=self.root/'synthetic.db';self.backups=self.root/'backups'
        initialize_synthetic(self.path)
        manifest=json.loads(PILOT_MANIFEST.read_text());manifest['migrations']=manifest['migrations'][:5]
        self.old_manifest=self.root/'v5.json';self.old_manifest.write_text(json.dumps(manifest))
        governance.apply_migrations(self.path,self.backups,migrations=PILOT_MIGRATIONS[:5],manifest_path=self.old_manifest)
        seed_ownership(self.path);seed_historical_sentinels(self.path)

    def before(self):return inventory_database(self.path,migrations=PILOT_MIGRATIONS[:5],manifest_path=self.old_manifest)

    def test_upgrade_old_sentinels_frozen_checksums_empty_install_and_repeat(self):
        before=self.before();migrate_synthetic(self.path,self.backups);after=snapshot(self.path)
        for table in before['tables']:
            if table!='schema_migrations':self.assertEqual(before['tables'][table],after['tables'][table],table)
        old=before['tables']['schema_migrations']['rows'];ids={r['id_sha256'] for r in old}
        self.assertEqual(old,[r for r in after['tables']['schema_migrations']['rows'] if r['id_sha256'] in ids])
        self.assertEqual(validate_manifest(PILOT_MIGRATIONS,PILOT_MANIFEST)[:5],validate_manifest(PILOT_MIGRATIONS[:5],self.old_manifest))
        self.assertIsNone(migrate_synthetic(self.path,self.backups)[1]);self.assertEqual(after,snapshot(self.path))
        fresh=self.root/'fresh.db';initialize_synthetic(fresh);migrate_synthetic(fresh,self.root/'fresh-backups')
        # A historical sentinel exists only in the upgrade fixture, not the application schema.
        def schema(path):
            with closing(synthetic_connection(path)) as conn:
                return [tuple(r) for r in conn.execute("SELECT type,name,sql FROM sqlite_master WHERE name!='materials' ORDER BY name")]
        self.assertEqual(schema(self.path),schema(fresh))

    def test_all_twelve_migration_writes_roll_back(self):
        before=self.before();opener=governance._existing_database
        class Fault:
            def __init__(self,conn,step):self.conn,self.step,self.count=conn,step,0
            def __getattr__(self,name):return getattr(self.conn,name)
            def __enter__(self):return self
            def __exit__(self,*args):
                try:return self.conn.__exit__(*args)
                finally:self.conn.close()
            def execute(self,sql,*args):
                result=self.conn.execute(sql,*args)
                if sql.lstrip().upper().startswith(('CREATE ','INSERT INTO SCHEMA_MIGRATIONS','PRAGMA USER_VERSION =')):
                    self.count+=1
                    if self.count==self.step:raise OSError('migration fault')
                return result
        for step in range(1,13):
            def faulty(path,*,writable=False):
                conn=opener(path,writable=writable);return Fault(conn,step) if writable else conn
            with patch.object(governance,'_existing_database',side_effect=faulty),self.assertRaises(governance.DatabaseGovernanceError):
                migrate_synthetic(self.path,self.backups)
            self.assertEqual(before,self.before(),step)

    def test_process_exit_during_ddl_recovers_v5(self):
        before=self.before()
        code='''
import os,sqlite3,sys
from pilot_schema import create_import_protocol
conn=sqlite3.connect(sys.argv[1]);conn.execute('BEGIN IMMEDIATE')
class Fault:
    def execute(self,sql):
        conn.execute(sql)
        if 'CREATE TABLE import_receipts' in sql:os._exit(73)
create_import_protocol(Fault())
'''
        result=subprocess.run([sys.executable,'-c',code,str(self.path)],capture_output=True,timeout=10,
            env=dict(os.environ,PYTHONPATH=os.pathsep.join([str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)])))
        self.assertEqual(result.returncode,73,result.stderr);self.assertEqual(before,self.before())
        migrate_synthetic(self.path,self.backups);self.assertEqual(snapshot(self.path)['schema_version'],6)

    def test_ledger_and_manifest_drift_rejected(self):
        with sqlite3.connect(self.path) as conn:conn.execute('PRAGMA user_version=4')
        with self.assertRaises(governance.DatabaseGovernanceError):migrate_synthetic(self.path,self.backups)
        manifest=json.loads(PILOT_MANIFEST.read_text());manifest['migrations'][-1]['implementation']['sha256']='a'*64
        path=self.root/'bad.json';path.write_text(json.dumps(manifest))
        with self.assertRaises(ValueError):validate_manifest(PILOT_MIGRATIONS,path)


if __name__=='__main__':unittest.main()
