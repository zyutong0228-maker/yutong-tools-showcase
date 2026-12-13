import json
import os
import sqlite3
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import database
import db_governance
import main
import settings
from report_service import ReportService
from reports.service import LocalReportService


class SingleLocalReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/'synthetic.db'
        self.path_patch = patch.object(settings,'DB_PATH',self.path)
        self.path_patch.start()
        database.init_db()
        db_governance.apply_migrations(self.path,Path(self.temp.name)/'backups')
        self.client = TestClient(main.app)
        self.account = self.client.post('/api/accounts',json={'name':'合成账号'}).json()['id']
        self.other = self.client.post('/api/accounts',json={'name':'另一个账号'}).json()['id']
        self.body = dict(accountId=self.account,period=dict(mode='week',timezone='Asia/Shanghai'),configuration={},requestId=str(uuid.uuid4()))

    def tearDown(self):
        self.client.close()
        self.path_patch.stop()
        self.temp.cleanup()

    def insert(self,views=10,date='2026-09-29',account=None,hidden=0):
        with database.get_connection() as conn:
            cur=conn.execute('INSERT INTO notes (account_id,title,publish_date,views,likes,saves,comments,is_hidden) VALUES (?,?,?,?,0,0,0,?)',(account or self.account,'合成标题',date,views,hidden))
            return cur.lastrowid

    def generate(self,body=None):
        return self.client.post('/api/reports/single-local/generate',json=body or self.body)

    def schema(self):
        with database.get_connection() as conn:
            return conn.execute("SELECT type,name,sql FROM sqlite_master ORDER BY type,name").fetchall(),conn.execute('PRAGMA user_version').fetchone()[0]

    def test_complete_sample_ignores_500_old_high_view_notes_and_other_hidden_notes(self):
        for _ in range(500): self.insert(100000,'2026-08-01')
        fresh=self.insert(1)
        self.insert(999999,account=self.other)
        self.insert(999999,hidden=1)
        self.insert(999999,date='')
        response=self.generate()
        self.assertEqual(response.status_code,201,response.text[:300])
        report=response.json()['report']
        self.assertEqual([n['id'] for n in report['contentSnapshot']['report']['allNotes']],[fresh])
        preview=self.client.get('/api/reports/single-local/preview-summary',params={'account_id':self.account}).json()
        self.assertEqual(preview['noteCount'],1)
        self.assertEqual(preview['missingPublishDateCount'],1)
        self.assertEqual(preview['window']['anchor'],'2026-09-29')

    def test_over_500_current_notes_are_included_or_never_silently_truncated(self):
        for _ in range(501): self.insert()
        result=self.generate().json()
        self.assertEqual(len(result['report']['contentSnapshot']['report']['allNotes']),501)
        self.assertTrue(result['saved'])

    def test_snapshot_readback_and_schema_are_unchanged(self):
        self.insert()
        before=self.schema()
        result=self.generate().json()
        detail=self.client.get('/api/reports/'+result['report']['reportId']).json()['report']
        self.assertEqual(detail,result['report'])
        self.assertEqual(self.schema(),before)
        self.assertIn('本期全部 1 篇',detail['contentSnapshot']['markdown'])
        self.assertEqual(detail['status'],'completed')

    def test_response_lost_retry_survives_service_restart_and_current_data_change(self):
        note=self.insert()
        first=self.generate().json()['report']
        with database.get_connection() as conn: conn.execute('UPDATE notes SET views=5000 WHERE id=?',(note,))
        # A new service instance has no in-memory pending cache.
        restarted=LocalReportService(lambda:main.report_service)
        from reports.api import GenerateRequest
        repeat=restarted.generate(GenerateRequest(**{**self.body,'retry':True}).model_dump())
        self.assertEqual(repeat['report'],first)
        self.assertEqual(self.client.get('/api/reports').json()['total'],1)
        self.body['requestId']=str(uuid.uuid4())
        newer=self.generate().json()['report']
        self.assertNotEqual(newer['reportId'],first['reportId'])
        self.assertEqual(newer['contentSnapshot']['report']['allNotes'][0]['views'],5000)

    def test_same_request_different_configuration_rejected(self):
        self.insert(); self.generate()
        changed={**self.body,'configuration':{'includeNotes':False}}
        response=self.generate(changed)
        self.assertEqual(response.status_code,409)
        self.assertEqual(response.json()['error']['code'],'report_request_conflict')

    def test_save_failure_keeps_frozen_result_and_retry_saves_same_document(self):
        note=self.insert()
        with patch.object(ReportService,'save_completed_local',side_effect=sqlite3.OperationalError('private db path')):
            failure=self.generate().json()
        self.assertFalse(failure['saved'])
        self.assertNotIn('private db path',json.dumps(failure))
        self.assertEqual(self.client.get('/api/reports').json()['total'],0)
        with database.get_connection() as conn: conn.execute('UPDATE notes SET views=777 WHERE id=?',(note,))
        retry=self.generate({**self.body,'retry':True}).json()
        self.assertTrue(retry['saved'])
        self.assertEqual(retry['report']['contentSnapshot'],failure['report']['contentSnapshot'])
        self.assertEqual(retry['report']['reportId'],failure['report']['reportId'])

    def test_failure_between_report_and_account_insert_rolls_back_everything(self):
        self.insert()
        with database.get_connection() as conn:
            conn.execute("CREATE TRIGGER fail_report_account BEFORE INSERT ON report_accounts BEGIN SELECT RAISE(ABORT,'injected'); END")
        result=self.generate().json()
        self.assertFalse(result['saved'])
        with database.get_connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM reports').fetchone()[0],0)
            conn.execute('DROP TRIGGER fail_report_account')
        self.assertTrue(self.generate({**self.body,'retry':True}).json()['saved'])

    def test_empty_valid_window_is_a_saved_empty_report(self):
        self.insert(date='2026-08-01')
        body={**self.body,'period':dict(mode='custom',dateFrom='2026-09-01',dateTo='2026-09-07',timezone='Asia/Shanghai')}
        result=self.generate(body)
        self.assertEqual(result.status_code,201)
        report=result.json()['report']['contentSnapshot']['report']
        self.assertEqual(report['allNotes'],[])
        self.assertIn('暂无有效发布日期',report['conclusion'])
        self.assertEqual(len(report['nextActions']),3)

    def test_month_and_open_custom_windows(self):
        old=self.insert(date='2026-08-31'); recent=self.insert(date='2026-09-29'); self.insert(date='2026-08-29')
        for mode,start,end,ids in [('month',None,None,[recent,old]),('custom','2026-09-01',None,[recent]),('custom',None,'2026-08-31',[old])]:
            body={**self.body,'requestId':str(uuid.uuid4()),'period':dict(mode=mode,dateFrom=start,dateTo=end,timezone='Asia/Shanghai')}
            actual=self.generate(body).json()['report']['contentSnapshot']['report']['allNotes']
            # End-only includes both August notes.
            if mode=='custom' and start is None: self.assertEqual(len(actual),2)
            else: self.assertEqual([n['id'] for n in actual],ids)

    def test_validation_and_authentication(self):
        for period in [dict(mode='custom',dateFrom='2026-09-99',timezone='Asia/Shanghai'),dict(mode='custom',dateFrom='2026-09-30',dateTo='2026-09-01',timezone='Asia/Shanghai')]:
            self.assertEqual(self.generate({**self.body,'period':period}).status_code,400)
        self.assertEqual(self.generate({**self.body,'accountId':999}).status_code,404)
        self.assertEqual(self.generate({**self.body,'accountId':True}).status_code,422)
        self.assertEqual(self.generate({**self.body,'configuration':{'includeNotes':'false'}}).status_code,422)
        with patch.object(main,'AUTH_ENABLED',True): self.assertEqual(self.generate().status_code,401)

    def test_expired_failed_save_does_not_recompute_silently(self):
        self.insert()
        from reports.api import GenerateRequest
        service=LocalReportService(lambda:main.report_service,ttl=0)
        body=GenerateRequest(**self.body).model_dump()
        with patch.object(ReportService,'save_completed_local',side_effect=sqlite3.OperationalError()): service.generate(body)
        from report_service import ReportServiceError
        with self.assertRaises(ReportServiceError) as error: service.generate({**body,'retry':True})
        self.assertEqual(error.exception.code,'report_retry_expired')

    def test_parallel_same_identity_creates_one_snapshot(self):
        self.insert()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:self.generate().json(),range(2)))
        self.assertEqual(results[0]['report']['reportId'],results[1]['report']['reportId'])
        self.assertEqual(self.client.get('/api/reports').json()['total'],1)
