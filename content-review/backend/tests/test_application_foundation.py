"""Application models are tested only on fictional, separately owned files."""
from contextlib import closing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sqlite3

import database
import settings
import db_governance as governance
from application_db import ApplicationTarget, ACTOR, live_actor
from application_migrations import MIGRATIONS,MANIFEST
from phase3_transition import adopt_copy
from auth_service import login,resolve,revoke,create_user,HASHER,AuthError
import pilot_imports as imports
from pilot_identity import ResourceNotFound
from test_pilot_imports import text_source
from test_pilot_rehearsal import closed_governance_connections
from pilot_schema import synthetic_connection


def application_fixture(root):
    source=root/'source.db'
    with patch.object(settings,'DB_PATH',source):database.init_db()
    with closing(sqlite3.connect(source)) as conn,conn:
        conn.execute('CREATE TABLE materials(id INTEGER PRIMARY KEY,note_id INTEGER,account_id INTEGER,original_text TEXT)')
        conn.execute("INSERT INTO accounts(id,name) VALUES(1,'虚构账号')")
        conn.execute("INSERT INTO notes(id,account_id,title,publish_date,content) VALUES(1,1,'虚构旧文','2026-09-01','虚构原文')")
    with closed_governance_connections():governance.apply_migrations(source,root/'backups')
    proof=adopt_copy(source,root/'app.db',root/'backups')
    target=ApplicationTarget(root/'app.db')
    with closing(target.connect()) as conn,conn:
        conn.execute('UPDATE auth_credentials SET password_hash=? WHERE user_id=?',(HASHER.hash('fictional-owner-password'),proof['owner']['user_id']))
    return target,proof


class ApplicationCase(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.target,self.proof=application_fixture(self.root)
        self.subject=self.proof['owner']['subject']


class ApplicationFoundationTests(ApplicationCase):
    def test_eight_character_password_can_login_and_seven_is_rejected(self):
        with closing(self.target.connect()) as conn,conn:
            with self.assertRaises(AuthError) as exc:
                create_user(conn,'short_user','Abc123!')
            self.assertEqual(exc.exception.code,'password_length')
            create_user(conn,'eight_user','Abc123!?')
        token,csrf=login(self.target,'eight_user','Abc123!?','password-boundary-test')
        self.assertEqual(resolve(self.target,token,csrf=csrf)['login_name'],'eight_user')

    def test_real_copy_preserves_original_and_synthetic_guard(self):
        with self.assertRaises(ValueError):synthetic_connection(self.target.path)
        with closing(self.target.connect()) as conn:
            self.assertEqual(conn.execute('SELECT source_kind FROM note_metric_observations').fetchone()[0],'legacy')
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0],10)
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_real_import_has_real_source_and_durable_receipt(self):
        p=imports.preview_import(self.target,self.subject,1,mode='text',source=text_source())
        b=p['batch'];kw=dict(batch_id=b['batch_id'],preview_sha256=b['preview_sha256'],confirmed=True)
        receipt=imports.confirm_import(self.target,self.subject,1,**kw)
        self.assertEqual(receipt,imports.confirm_import(self.target,self.subject,1,**kw))
        self.assertEqual(b['parser_version'],'application-import-v1')
        with closing(self.target.connect()) as conn:
            self.assertEqual(conn.execute('SELECT source_kind FROM note_content ORDER BY id DESC').fetchone()[0],'import')

    def test_login_revoke_and_independent_users(self):
        token,csrf=login(self.target,'owner','fictional-owner-password','local-test')
        actor=resolve(self.target,token,csrf=csrf)
        self.assertEqual(actor['subject'],self.subject)
        with self.assertRaises(AuthError):resolve(self.target,token,csrf='wrong')
        revoke(self.target,actor)
        with self.assertRaises(AuthError):resolve(self.target,token)
        with closing(self.target.connect()) as conn,conn:
            other=create_user(conn,'second','fictional-second-password')
        with self.assertRaises(ResourceNotFound):imports.preview_import(self.target,other['subject'],1,mode='text',source=text_source())

    def test_failed_login_is_persisted_and_disable_blocks_live_actor(self):
        for _ in range(8):
            with self.assertRaises(AuthError):login(self.target,'owner','incorrect-password','test-ip')
        with self.assertRaises(AuthError) as exc:login(self.target,'owner','fictional-owner-password','test-ip')
        self.assertEqual(exc.exception.status,429)
        with closing(self.target.connect()) as conn,conn:
            conn.execute('UPDATE auth_credentials SET enabled=0')
        with self.assertRaises(ResourceNotFound):imports.preview_import(self.target,self.subject,1,mode='text',source=text_source())


class ApplicationHttpTests(ApplicationCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(patch.stopall)
        patch.object(settings,'DB_PATH',self.target.path).start()
        patch.object(settings,'PHASE3_ENABLED',True).start()
        patch.object(settings,'APPLICATION_TARGET_PATH',None).start()
        from fastapi.testclient import TestClient
        from main import create_app
        self.client=TestClient(create_app(),base_url='http://127.0.0.1:8000')
        self.addCleanup(self.client.close)
        self.client.headers['Origin']='http://127.0.0.1:8000'
        response=self.client.post('/api/auth/login',json={'username':'owner','password':'fictional-owner-password'})
        self.assertEqual(response.status_code,200,response.text)
        from auth_service import CSRF_COOKIE
        self.client.headers['X-CSRF-Token']=self.client.cookies[CSRF_COOKIE]

    def test_scoped_crud_import_and_restore(self):
        self.assertEqual(len(self.client.get('/api/accounts').json()['accounts']),1)
        response=self.client.post('/api/accounts',json={'name':'虚构第二账号','xhs_id':''})
        self.assertEqual(response.status_code,200,response.text)
        p=self.client.post('/api/import/text/preview',data={'account_id':1,'text':text_source()})
        self.assertEqual(p.status_code,200,p.text);p=p.json()
        request={k:p[k] for k in ('preview_session_id','preview_sha256')};request.update(account_id=1,confirmed=True)
        r=self.client.post('/api/import/confirm',json=request)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json(),self.client.post('/api/import/confirm',json=request).json())
        self.assertEqual(self.client.delete('/api/notes/1').status_code,200)
        self.assertEqual(self.client.get('/api/notes/1').status_code,404)
        self.assertEqual(self.client.post('/api/removed/note/1/restore').status_code,200)
        self.assertEqual(self.client.get('/api/notes/1').status_code,200)

    def test_manual_material_receipt_survives_session_clear(self):
        from main import PREVIEW_SESSIONS
        p=self.client.post('/api/materials/manual/preview',json={'account_id':1,'note_id':1,'content':'这是一篇虚构的完整正文，用于演练材料补充。'})
        self.assertEqual(p.status_code,200,p.text)
        p=p.json();body=dict(account_id=1,note_id=1,confirmed=True,preview_session_id=p['preview_session_id'],preview_digest=p['preview_digest'])
        r=self.client.post('/api/materials/confirm',json=body)
        self.assertEqual(r.status_code,200,r.text)
        second=self.client.post('/api/materials/confirm',json=body)
        self.assertEqual(second.status_code,200,second.text)
        self.assertEqual(r.json()['receipt_id'],second.json()['receipt_id'])
        with closing(self.target.connect()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM note_content WHERE source_kind='material'").fetchone()[0],1)

    def test_cross_user_reads_writes_and_admin_are_denied(self):
        response=self.client.post('/api/auth/users',json={'username':'second','password':'fictional-second-password'})
        self.assertEqual(response.status_code,200,response.text)
        self.client.post('/api/auth/logout')
        response=self.client.post('/api/auth/login',json={'username':'second','password':'fictional-second-password'})
        from auth_service import CSRF_COOKIE
        self.client.headers['X-CSRF-Token']=self.client.cookies[CSRF_COOKIE]
        self.assertEqual(self.client.get('/api/accounts').json()['accounts'],[])
        self.assertEqual(self.client.get('/api/notes/1').status_code,404)
        self.assertEqual(self.client.delete('/api/accounts/1').status_code,404)
        self.assertEqual(self.client.post('/api/removed/note/1/restore').status_code,404)
        self.assertEqual(self.client.get('/api/auth/users').status_code,403)
        self.assertEqual(self.client.post('/api/import/text/preview',data={'account_id':1,'text':text_source()}).status_code,400)

    def test_csrf_logout_and_admin_reset_revoke_sessions(self):
        from auth_service import COOKIE,CSRF_COOKIE
        token=self.client.cookies[COOKIE]
        self.client.headers['X-CSRF-Token']='wrong'
        self.assertEqual(self.client.post('/api/accounts',json={'name':'forbidden'}).status_code,403)
        self.client.headers['X-CSRF-Token']=self.client.cookies[CSRF_COOKIE]
        response=self.client.post('/api/auth/users/'+self.proof['owner']['user_id']+'/password',json={'new_password':'fictional-reset-password'})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.client.get('/api/accounts').status_code,401)
        with self.assertRaises(AuthError):resolve(self.target,token)

    def test_report_snapshot_scope_archive_and_removal(self):
        from report_service import ReportService,ReportServiceError
        from test_report_service import ReportServiceTests
        service=ReportService();fixture=ReportServiceTests()
        actor=self.proof['owner'];context=ACTOR.set(actor)
        try:
            report=service.create_report(**fixture.create_payload())
            report=service.mark_report_completed(report['reportId'],**fixture.snapshots())
            before=report['contentSnapshot']
            from application_service import lifecycle
            lifecycle('note',1,True)
            self.assertEqual(service.get_report(report['reportId'])['contentSnapshot'],before)
            service.archive_report(report['reportId'])
            self.assertEqual(service.restore_report(report['reportId'])['contentSnapshot'],before)
            with closing(self.target.connect()) as conn,conn:other=create_user(conn,'reader','fictional-reader-password')
            ACTOR.set(other)
            with self.assertRaises(ReportServiceError):service.get_report(report['reportId'])
            payload=fixture.create_payload();payload['source_report_id']=report['reportId']
            with self.assertRaises(ReportServiceError):service.create_report(**payload)
        finally:ACTOR.reset(context)

    def test_material_conflict_and_failure_roll_back(self):
        p=self.client.post('/api/materials/manual/preview',json={'account_id':1,'note_id':1,'content':'虚构正文修改，用于失败回滚测试。'}).json()
        body=dict(account_id=1,note_id=1,confirmed=True,preview_session_id=p['preview_session_id'],preview_digest=p['preview_digest'])
        import application_materials
        original=application_materials._insert
        def fail(conn,table,values):
            if table=='material_confirmation_receipts':raise RuntimeError('injected receipt failure')
            return original(conn,table,values)
        with patch.object(application_materials,'_insert',side_effect=fail),self.assertRaises(RuntimeError):self.client.post('/api/materials/confirm',json=body)
        with closing(self.target.connect()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM note_content WHERE source_kind='material'").fetchone()[0],0)
            self.assertEqual(conn.execute('SELECT content FROM notes WHERE id=1').fetchone()[0],'虚构原文')
        self.assertEqual(self.client.post('/api/materials/confirm',json=body).status_code,200)

    def test_partial_ocr_stays_partial_and_raw_pages_survive(self):
        import material_supplement as supplement
        with patch.object(supplement,'_validate_image_file',return_value={'digest':'a'*64,'filename':'fictional.png','bytes':b'fictional'}),patch.object(supplement.ocr_extract,'extract_text_from_image',side_effect=[(['虚构第一张图片正文'],None),([], 'fixture failure')]):
            p=self.client.post('/api/materials/body-images/ocr-preview',data={'account_id':1,'note_id':1},files=[('files',('fictional-1.png',b'a','image/png')),('files',('fictional-2.png',b'b','image/png'))])
        self.assertEqual(p.status_code,200,p.text);p=p.json()
        request=dict(account_id=1,note_id=1,confirmed=True,preview_session_id=p['preview_session_id'],preview_digest=p['preview_digest'])
        response=self.client.post('/api/materials/confirm',json=request)
        self.assertEqual(response.status_code,200,response.text)
        evidence=response.json()['material_evidence']
        self.assertFalse(evidence['allowedCapabilities']['imageText'])
        self.assertEqual(evidence['bodyOcrState'],'partial')
        with closing(self.target.connect()) as conn:
            pages=conn.execute("SELECT a.ocr_status,a.ocr_raw_text FROM note_assets a JOIN note_content c ON c.id=a.content_id WHERE c.source_kind='material' ORDER BY position").fetchall()
            self.assertEqual([tuple(r) for r in pages],[('success','虚构第一张图片正文'),('failed',None)])
        note=self.client.get('/api/notes/1').json()
        # API response shape is stable; evidence comes from immutable model.
        if 'note' in note:note=note['note']
        self.assertEqual(note['materialEvidence']['bodyOcrState'],'partial')

    def test_material_snapshot_prevents_forged_complete_evidence(self):
        from material_evidence import evaluate_material_evidence
        context=ACTOR.set(self.proof['owner'])
        try:
            note=database.get_note_by_id(1)
            from application_evidence import GovernedEvidence
            self.assertIsInstance(note['material_source_evidence'],GovernedEvidence)
            self.assertFalse(evaluate_material_evidence(note)['hasReliableCover'])
            # Serialized/client metadata has no ability to create trusted evidence.
            fake={'content':'','material_source_evidence':{'governed':True},'materialEvidence':{'hasReliableCover':True}}
            self.assertFalse(evaluate_material_evidence(fake)['hasReliableCover'])
        finally:ACTOR.reset(context)

    def test_bootstrap_is_local_once_and_requires_nonce(self):
        import auth_api
        from fastapi.testclient import TestClient
        from main import create_app
        with closing(self.target.connect()) as conn,conn:
            conn.execute('UPDATE auth_credentials SET password_hash=NULL')
        with patch.object(auth_api,'BOOTSTRAP_FILE',self.root/'bootstrap.json'):
            path=auth_api.create_bootstrap(self.target)
            import json
            nonce=json.loads(path.read_text())['bootstrap_token']
            with TestClient(create_app(),base_url='http://127.0.0.1:8000',client=('127.0.0.1',6000)) as local:
                local.headers['Origin']='http://127.0.0.1:8000'
                body=dict(username='owner',password='fictional-setup-password',bootstrap_token='wrong')
                self.assertEqual(local.post('/api/auth/setup',json=body).status_code,403)
                body['bootstrap_token']=nonce
                self.assertEqual(local.post('/api/auth/setup',json=body).status_code,200)
                self.assertEqual(local.post('/api/auth/setup',json=body).status_code,403)
                self.assertNotIn(nonce,path.read_text())

    def test_saved_preview_can_be_reopened_and_wrong_browser_scope_denied(self):
        p=self.client.post('/api/import/text/preview',data={'account_id':1,'text':text_source()}).json()
        listing=self.client.get('/api/import/batches',params={'account_id':1})
        self.assertEqual(listing.status_code,200,listing.text)
        self.assertEqual(listing.json()['batches'][0]['batch_id'],p['preview_session_id'])
        response=self.client.get('/api/import/batches/'+p['preview_session_id'],params={'account_id':1})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['preview_sha256'],p['preview_sha256'])
        self.client.headers['X-User-Scope']='different-user'
        self.assertEqual(self.client.get('/api/accounts').status_code,401)

    def test_structured_multiple_notes_commit_atomically(self):
        p=imports.preview_import(self.target,self.subject,1,mode='text',source=text_source('虚构第二篇'))
        b=p['batch'];receipt=imports.confirm_import(self.target,self.subject,1,batch_id=b['batch_id'],preview_sha256=b['preview_sha256'],confirmed=True)
        second_id=receipt['items'][0]['note_id']
        source=text_source('虚构旧文','2026-09-01',content='【页面描述】\n虚构第一篇补充正文')+'\n'+text_source('虚构第二篇',content='【页面描述】\n虚构第二篇补充正文')
        response=self.client.post('/api/materials/structured/preview',data={'account_id':1,'note_id':1},files={'file':('fictional.txt',source.encode(),'text/plain')})
        self.assertEqual(response.status_code,200,response.text)
        p=response.json();self.assertEqual(p['summary']['update_count'],2)
        request=dict(account_id=1,note_id=1,confirmed=True,preview_session_id=p['preview_session_id'],preview_digest=p['preview_digest'])
        import application_materials
        original=application_materials.materials._write
        def fail_second(conn,note,*args,**kwargs):
            if note['id']==second_id:raise RuntimeError('injected second-note failure')
            return original(conn,note,*args,**kwargs)
        with patch.object(application_materials.materials,'_write',side_effect=fail_second),self.assertRaises(RuntimeError):self.client.post('/api/materials/confirm',json=request)
        with closing(self.target.connect()) as conn:self.assertEqual(conn.execute("SELECT COUNT(*) FROM note_content WHERE source_kind='material'").fetchone()[0],0)
        response=self.client.post('/api/materials/confirm',json=request)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['updated_note_ids'],[1,second_id])

    def test_manual_edit_returns_governed_material_and_appends_history(self):
        response=self.client.patch('/api/notes/1',json={'content':'虚构的手工修改正文，用于验收。'})
        self.assertEqual(response.status_code,200,response.text)
        note=response.json()['note']
        self.assertTrue(note['material_source_evidence']['governed'])
        self.assertTrue(note['materialEvidence']['hasEffectiveBody'])
        with closing(self.target.connect()) as conn:
            versions=conn.execute('SELECT source_kind,raw_content FROM note_content WHERE note_id=1 ORDER BY material_version').fetchall()
            self.assertEqual([tuple(v) for v in versions],[('legacy','虚构原文'),('manual','虚构的手工修改正文，用于验收。')])
