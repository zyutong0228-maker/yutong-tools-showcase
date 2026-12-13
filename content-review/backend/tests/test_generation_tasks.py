"""Fictional databases; no network. Test durable behavior, not source strings."""
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
import uuid
from unittest.mock import patch

from test_application_foundation import ApplicationCase
from generation_service import GenerationService, CandidatePersistenceError
from generation_store import GenerationStore, safe_error
from pilot_identity import ResourceNotFound
from report_service import ReportServiceError
from auth_service import create_user
from reports.document_v2 import apply_edits


class GenerationTests(ApplicationCase):
    def setUp(self):
        super().setUp()
        self.calls = []
        def provider(*args, **kwargs):
            self.calls.append(args)
            return dict(ok=False, error_type='timeout')
        self.service = GenerationService(self.target, self.subject, provider)

    def command(self, kind='single', mode='local'):
        command = dict(requestId=str(uuid.uuid4()), kind=kind, mode=mode, accountIds=[1],
                       period=dict(mode='week', timezone='Asia/Shanghai'), configuration={})
        if kind == 'note':
            command['noteId'] = 1
        if kind == 'matrix':
            with closing(self.target.connect()) as conn, conn:
                conn.execute("INSERT OR IGNORE INTO accounts(id,name) VALUES(2,'虚构第二账号')")
                conn.execute('INSERT OR IGNORE INTO account_workspaces VALUES(?,?)', (2, self.proof['owner']['workspace_id']))
            command['accountIds'] = [1, 2]
        if mode == 'ai':
            command.update(confirmed=True, acceptLimited=True, preflightDigest=self.service.preview(command)['digest'])
        return command

    def expire(self, job_id):
        with closing(self.target.connect()) as conn, conn:
            conn.execute('UPDATE generation_jobs SET lease_until=0 WHERE job_id=?', (job_id,))

    def test_four_local_results_survive_service_recreation(self):
        for kind in ('note', 'insight', 'single', 'matrix'):
            task = self.service.submit(self.command(kind))
            self.service.execute(task['taskId'])
            read = GenerationStore(self.target, self.subject).get(task['taskId'])
            self.assertEqual(read['status'], 'succeeded')
            self.assertEqual(read['result'], task['local'])
        self.assertEqual(self.calls, [])

    def test_matrix_distinguishes_selected_accounts_from_data_and_avoids_trend_claim(self):
        from reports.matrix import build_matrix, markdown
        notes = [dict(id=1, account_id=1, title='虚构标题', views=100,
                      likes=10, saves=2, comments=1)]
        report = build_matrix(notes, [dict(id=1, name='有数据账号'), dict(id=2, name='无数据账号')])
        self.assertEqual(report['coreMetrics']['accountCount'], 1)
        self.assertIn('本期有数据的账号共 1 个', report['conclusion'])
        self.assertIn('未对比上一周期', report['conclusion'])
        self.assertNotIn('波动不大', markdown(report, '本期'))

    def test_matrix_directory_freezes_every_note_and_preserves_missing_metrics(self):
        command = self.command('matrix')
        with closing(self.target.connect()) as conn, conn:
            for note_id in range(2, 10):
                conn.execute('INSERT INTO notes(id,account_id,title,publish_date,views,content) VALUES(?,?,?,?,?,?)',
                             (note_id, 1, f'虚构笔记 {note_id}', '2026-09-01', None if note_id == 9 else note_id * 100, '不可放入摘要目录的正文'))
        task = self.service.submit(command)
        facts = task['local']['document']['complete']['factsSnapshot']
        directory = facts['noteSummaries']
        self.assertEqual(len(directory), 9)
        self.assertEqual(set(directory[0]), {'id', 'accountId', 'accountName', 'title', 'publishDate', 'views'})
        self.assertIsNone(next(n for n in directory if n['id'] == 9)['views'])
        with closing(self.target.connect()) as conn, conn:
            conn.execute("UPDATE notes SET views=999999,title='后来修改',publish_date='2026-10-20' WHERE id=9")
        restored = self.service.store.get(task['taskId'])['local']['document']['complete']['factsSnapshot']
        self.assertEqual(restored['noteSummaries'], directory)
        self.assertEqual(self.calls, [])

    def test_matrix_action_module_setting_matches_saved_report_and_export(self):
        command = self.command('matrix')
        command['configuration']['includeActions'] = False
        task = self.service.submit(command)
        content = task['local']['document']['complete']['contentSnapshot']
        self.assertEqual(content['report']['nextActions'], [])
        self.assertNotIn('## 下周动作', content['markdown'])

    def test_replay_keeps_frozen_content_and_rejects_changed_command(self):
        command = self.command()
        task = self.service.submit(command)
        with closing(self.target.connect()) as conn, conn:
            conn.execute("UPDATE notes SET views=12345,title='后来修改' WHERE id=1")
        self.assertEqual(self.service.submit(command), task)
        self.service.execute(task['taskId'])
        self.assertEqual(self.service.store.get(task['taskId'])['result'], task['local'])
        with self.assertRaises(ReportServiceError):
            self.service.submit({**command, 'configuration': {'tone': 'boss'}})

    def test_preflight_changes_and_missing_confirmation_never_dispatch(self):
        command = self.command(mode='ai')
        with closing(self.target.connect()) as conn, conn:
            conn.execute('UPDATE notes SET views=3 WHERE id=1')
        with self.assertRaises(ReportServiceError):
            self.service.submit(command)
        with self.assertRaises(ReportServiceError):
            self.service.submit({**command, 'confirmed': False})
        self.assertEqual(self.calls, [])

    def test_ai_failure_has_durable_matrix_local_report(self):
        task = self.service.submit(self.command('matrix', 'ai'))
        self.assertIsNotNone(task['localReportId'])
        self.service.execute(task['taskId'])
        read = self.service.store.get(task['taskId'])
        self.assertEqual(read['status'], 'interrupted')
        self.assertEqual(read['reportId'], task['localReportId'])
        self.assertEqual(read['result'], task['local'])
        self.service.execute(task['taskId'])
        self.assertEqual(len(self.calls), 1)

    def test_dispatch_checkpoint_crash_never_redelivers(self):
        task = self.service.submit(self.command(mode='ai'))
        claim = self.service.store.claim(task['taskId'])
        self.service.store.dispatch(task['taskId'], claim['version'])
        self.expire(task['taskId'])
        self.service.execute(task['taskId'])
        read = self.service.store.get(task['taskId'])
        self.assertEqual(read['status'], 'interrupted')
        self.assertEqual(read['error']['providerRequestState'], 'unknown')
        self.assertEqual(self.calls, [])

    def test_candidate_and_report_failure_resume_without_provider(self):
        task = self.service.submit(self.command(mode='ai'))
        with patch.object(self.service.store, 'finish', side_effect=sqlite3.OperationalError('fictional disk')):
            with self.assertRaises(sqlite3.OperationalError):
                self.service.execute(task['taskId'])
        self.expire(task['taskId'])
        self.service.execute(task['taskId'])
        self.assertEqual(self.service.store.get(task['taskId'])['status'], 'interrupted')
        self.assertEqual(len(self.calls), 1)

    def test_expired_worker_is_fenced_and_cancel_prevents_dispatch(self):
        task = self.service.submit(self.command())
        first = self.service.store.claim(task['taskId'])
        self.assertIsNone(self.service.store.claim(task['taskId']))
        self.expire(task['taskId'])
        second = self.service.store.claim(task['taskId'])
        self.assertGreater(second['version'], first['version'])
        with self.assertRaises(ReportServiceError):
            self.service.store.finish(task['taskId'], first['version'], task['local'])
        self.service.store.cancel(task['taskId'])
        with self.assertRaises(ReportServiceError):
            self.service.store.dispatch(task['taskId'], second['version'])

    def test_result_transaction_failure_leaves_no_result_artifact(self):
        task = self.service.submit(self.command())
        claim = self.service.store.claim(task['taskId'])
        original = self.service.store.put
        def fail_after_put(*args):
            original(*args)
            raise sqlite3.OperationalError('injected before completion')
        with patch.object(self.service.store, 'put', side_effect=fail_after_put):
            with self.assertRaises(sqlite3.OperationalError):
                self.service.store.finish(task['taskId'], claim['version'], task['local'])
        with closing(self.target.connect()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM generation_artifacts WHERE kind='result'").fetchone()[0], 0)

    def test_owner_and_live_permissions_checked_even_for_replay(self):
        command = self.command()
        task = self.service.submit(command)
        with closing(self.target.connect()) as conn, conn:
            other = create_user(conn, 'other', 'fictional-password')
            conn.execute('UPDATE workspace_memberships SET workspace_id=? WHERE user_id=?', (self.proof['owner']['workspace_id'], other['user_id']))
        with self.assertRaises(ResourceNotFound):
            GenerationStore(self.target, other['subject']).get(task['taskId'])
        with closing(self.target.connect()) as conn, conn:
            conn.execute('UPDATE auth_credentials SET enabled=0 WHERE user_id=?', (self.proof['owner']['user_id'],))
        with self.assertRaises(ResourceNotFound):
            self.service.submit(command)

    def test_queue_limit_and_artifact_immutable(self):
        task = self.service.submit(self.command())
        for _ in range(4):
            self.service.submit(self.command())
        with self.assertRaises(ReportServiceError) as exc:
            self.service.submit(self.command())
        self.assertEqual(exc.exception.status_code, 429)
        with closing(self.target.connect()) as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE generation_artifacts SET content_json='{}' WHERE job_id=?", (task['taskId'],))

    def test_edit_only_text_and_source_unchanged(self):
        task = self.service.submit(self.command())
        original = deepcopy(task['local']['document'])
        edited = apply_edits(original, {'conclusion': '人工编辑，不是AI事实'})
        self.assertEqual(edited['complete']['factsSnapshot'], original['complete']['factsSnapshot'])
        self.assertIn('人工编辑', edited['complete']['contentSnapshot']['markdown'])
        self.assertNotIn('人工编辑', original['complete']['contentSnapshot']['markdown'])
        with self.assertRaises(ReportServiceError):
            apply_edits(original, {'acceptedClaims': 'forged'})

    def test_complete_scope_and_selected_accounts_anchor(self):
        command = self.command('matrix')
        with closing(self.target.connect()) as conn, conn:
            conn.execute("INSERT INTO accounts(id,name) VALUES(3,'不选择的虚构账号')")
            conn.execute('INSERT INTO account_workspaces VALUES(?,?)', (3, self.proof['owner']['workspace_id']))
            conn.executemany('INSERT INTO notes(account_id,title,publish_date,views) VALUES(?,?,?,?)',
                             [(1, '虚构当期'+str(i), '2026-09-01', 1) for i in range(501)] +
                             [(2, '虚构旧文'+str(i), '2020-01-01', 99999) for i in range(500)] +
                             [(3, '未选账号更晚日期', '2026-10-01', 1)])
        preview = self.service.preview(command)
        self.assertEqual(preview['noteCount'], 502)
        self.assertEqual(preview['window']['anchor'], '2026-09-01')
        command.update(kind='single', accountIds=[1])
        task = self.service.submit(command)
        self.service.execute(task['taskId'])
        result = self.service.store.get(task['taskId'])['result']['document']['complete']
        self.assertEqual(len(result['contentSnapshot']['report']['allNotes']), 502)
        self.assertEqual(len(result['factsSnapshot']['sources']), 502)
        self.assertIn('本期全部 502 篇', result['contentSnapshot']['markdown'])

    def test_no_history_does_not_invent_zero(self):
        command = {**self.command(), 'asOf': '2026-09-02T00:00:00Z'}
        task = self.service.submit(command)
        facts = task['local']['document']['complete']['factsSnapshot']
        self.assertEqual(facts['sources'][0]['status'], 'missing')
        self.assertEqual(facts['sources'][0]['observationIds'], [])
        self.assertIsNone(task['local']['document']['complete']['contentSnapshot']['report']['allNotes'][0]['views'])

    def test_provider_success_all_four_kinds_and_immutable_source_link(self):
        for kind in ('note', 'insight', 'single', 'matrix'):
            command = self.command(kind, 'ai')
            claim = dict(claimId='verified-title', claimType='fact', text='标题文本已读取',
                         capability='titleTextObservation', accountId='1', noteIds=['1'], evidenceQuote=None)
            payload = dict(goal='核对已提供的标题事实', claims=[claim], limitations=[])
            if kind == 'note':
                payload = dict(trustRulesVersion='p28f-v1', diagnosis_mode=self.service.preview(command)['local']['structured']['diagnosis_mode'], claims=[claim], limitations=['当前材料不支持因果判断'])
            self.service.provider = lambda *a, **kw: dict(ok=True, content=json.dumps(payload, ensure_ascii=False), provider='fixture', model='fixture', usage={'total_tokens': 7})
            task = self.service.submit(command)
            self.service.execute(task['taskId'])
            read = self.service.store.get(task['taskId'])
            self.assertEqual(read['status'], 'succeeded', (kind, read['error']))
            if kind in ('single', 'matrix'):
                self.assertEqual(read['result']['document']['create']['sourceReportId'], task['localReportId'])
                self.assertNotEqual(read['reportId'], read['localReportId'])
            with closing(self.target.connect()) as conn:
                row = conn.execute('SELECT provider,model,usage_json FROM generation_attempts WHERE job_id=?', (task['taskId'],)).fetchone()
                self.assertEqual(tuple(row), ('fixture', 'fixture', '{"total_tokens":7}'))

    def test_candidate_write_failure_is_not_converted_to_ai_failure(self):
        task = self.service.submit(self.command('matrix', 'ai'))
        with patch.object(self.service.store, 'candidate', side_effect=sqlite3.OperationalError('fictional disk')):
            with self.assertRaises(CandidatePersistenceError):
                self.service.execute(task['taskId'])
        self.expire(task['taskId'])
        self.service.execute(task['taskId'])
        self.assertEqual(self.service.store.get(task['taskId'])['status'], 'interrupted')
        self.assertEqual(len(self.calls), 1)

    def test_worker_retains_provider_result_when_candidate_storage_recovers(self):
        from generation_worker import GenerationWorker
        task = self.service.submit(self.command(mode='ai'))
        worker = GenerationWorker(self.target, self.service.provider)
        with patch.object(GenerationStore, 'candidate', side_effect=sqlite3.OperationalError('fictional disk')):
            worker.run_once()
        self.assertIsNotNone(worker.pending)
        self.assertEqual(len(self.calls), 1)
        worker.run_once()
        self.assertIsNone(worker.pending)
        self.assertEqual(self.service.store.get(task['taskId'])['status'], 'interrupted')
        self.assertEqual(len(self.calls), 1)

    def test_only_one_ai_claim_across_workers(self):
        first = self.service.submit(self.command(mode='ai'))
        second = self.service.submit(self.command(mode='ai'))
        self.assertIsNotNone(self.service.store.claim(first['taskId']))
        self.assertIsNone(GenerationStore(self.target, self.subject).claim(second['taskId']))
        self.service.store.cancel(first['taskId'])
        self.assertIsNotNone(self.service.store.claim(second['taskId']))

    def test_v1_edit_uses_snapshot_and_preserves_original(self):
        from reports.document import build_document, DEFAULT_SETTINGS
        from reports.document_v2 import from_history
        source = build_document([], {'id': 1, 'name': '虚构账号'},
                                {'dateFrom': '2026-01-01', 'dateTo': '2026-01-07', 'timezone': 'Asia/Shanghai', 'label': '旧周期'}, DEFAULT_SETTINGS)
        report = dict(**source['create'], **source['complete'], reportId=str(uuid.uuid4()))
        original = deepcopy(report)
        adapted = apply_edits(from_history(report), {'conclusion': '人工历史说明'})
        self.assertEqual(adapted['complete']['factsSnapshot'], report['factsSnapshot'])
        self.assertIn('人工历史说明', adapted['complete']['contentSnapshot']['markdown'])
        self.assertEqual(adapted['create']['sourceReportId'], report['reportId'])
        self.assertEqual(report, original)
        report['contentSnapshot'] = {'markdown': '旧AI原文字串，不能静默遗失'}
        plain = apply_edits(from_history(report), {'conclusion': '人工补充历史说明'})
        self.assertIn('旧AI原文字串，不能静默遗失', plain['complete']['contentSnapshot']['markdown'])
        self.assertEqual(plain['complete']['contentSnapshot']['acceptedClaims'], [])

    def test_worker_restarts_and_finishes_local_queue(self):
        from generation_worker import GenerationWorker
        task = self.service.submit(self.command())
        self.assertTrue(GenerationWorker(self.target, self.service.provider).run_once())
        self.assertEqual(self.service.store.get(task['taskId'])['status'], 'succeeded')
        self.assertFalse(GenerationWorker(self.target, self.service.provider).run_once())

    def test_actual_process_exit_at_durable_boundaries(self):
        import subprocess
        import sys
        from pathlib import Path
        code = """
import os,sys
from pathlib import Path
from application_db import ApplicationTarget
from generation_store import GenerationStore,safe_error
store=GenerationStore(ApplicationTarget(Path(sys.argv[1])),sys.argv[2])
job,point=sys.argv[3:5]
if point=='before_claim':os._exit(73)
claim=store.claim(job)
if point=='claimed':os._exit(73)
store.dispatch(job,claim['version'])
if point in ('dispatch','received'):os._exit(73)
store.candidate(job,claim['version'],dict(ok=False,error_type='unavailable'))
if point=='candidate':os._exit(73)
if point=='result_transaction':
 original=store.put
 def put(conn,job,kind,value):
  original(conn,job,kind,value)
  if kind=='result':os._exit(73)
 store.put=put
store.finish(job,claim['version'],claim['local'],safe_error('test_failure','虚构失败'))
os._exit(73)
"""
        for point in ('before_claim', 'claimed', 'dispatch', 'received', 'candidate', 'result_transaction', 'completed'):
            with self.subTest(point=point):
                task = self.service.submit(self.command(mode='ai'))
                prior_calls = len(self.calls)
                process = subprocess.run([sys.executable, '-c', code, str(self.target.path), self.subject, task['taskId'], point], cwd=Path(__file__).resolve().parents[1], capture_output=True)
                self.assertEqual(process.returncode, 73, process.stderr.decode())
                self.expire(task['taskId'])
                self.service.execute(task['taskId'])
                self.assertEqual(len(self.calls)-prior_calls, 1 if point in ('before_claim', 'claimed') else 0)
                self.assertIn(self.service.store.get(task['taskId'])['status'], ('failed', 'interrupted'))

    def test_no_usable_material_rejects_paid_generation_and_missing_insight_is_not_zero(self):
        with closing(self.target.connect()) as conn, conn:
            from pilot_metrics import METRICS
            conn.execute("UPDATE notes SET title=''," + ",".join(k+"=NULL" for k in METRICS))
        command = {**self.command('insight'), 'asOf': '2026-09-02T00:00:00Z'}
        preview = self.service.preview(command)
        self.assertIn('平均阅读 暂无数据', preview['local']['diagnosis']['judgment'])
        self.assertFalse(preview['aiAllowed'])
        with self.assertRaises(ReportServiceError):
            self.service.submit({**command, 'mode': 'ai', 'confirmed': True, 'acceptLimited': True, 'preflightDigest': preview['digest']})
        self.assertEqual(self.calls, [])

    def test_backup_restore_saved_candidate_resumes_without_network(self):
        import db_governance as governance
        from application_recovery import restore_application
        task = self.service.submit(self.command(mode='ai'))
        claim = self.service.store.claim(task['taskId'])
        self.service.store.dispatch(task['taskId'], claim['version'])
        self.service.store.candidate(task['taskId'], claim['version'], dict(ok=False, error_type='unavailable'))
        self.expire(task['taskId'])
        backup, _, _ = governance.create_backup(self.target.path, self.root/'task-backups')
        self.service.store.cancel(task['taskId'])
        restore_application(backup, self.target.path, self.root/'restore-backups', confirm=True)
        self.service.execute(task['taskId'])
        self.assertEqual(self.calls, [])
        self.assertEqual(self.service.store.get(task['taskId'])['status'], 'failed')

    def test_reliable_asof_preserves_zero_negative_and_period_boundaries(self):
        from pilot_metrics import record_observation
        record = record_observation(self.target, self.subject, 1, source_record_key='time-fixture',
            metrics={'views': 0, 'new_followers': -3, 'cover_click_rate': .25}, units_version='fraction-v1',
            observed_at='2026-09-02T00:00:00Z', time_confidence='reliable', metric_scope='period',
            period_start='2026-08-26T00:00:00+08:00', period_end='2026-09-01T00:00:00+08:00')
        command = {**self.command(), 'asOf': '2099-01-01T00:00:00Z', 'metricScope': 'period'}
        task = self.service.submit(command)
        with self.service.store.transaction() as (conn, who):
            frozen = self.service.store.artifact(conn, task['taskId'], 'input')
        self.assertEqual(frozen['notes'][0]['views'], 0)
        self.assertEqual(frozen['notes'][0]['new_followers'], -3)
        self.assertEqual(frozen['notes'][0]['cover_click_rate'], .25)
        self.assertEqual(frozen['sources'][0]['observationIds'], [record['id']])
        other = {**command, 'requestId': str(uuid.uuid4()), 'period': dict(mode='month', timezone='Asia/Shanghai')}
        other_task = self.service.submit(other)
        self.assertEqual(other_task['local']['document']['complete']['factsSnapshot']['sources'][0]['status'], 'missing')

    def test_invalid_and_truncated_model_outputs_never_escape_four_entrypoints(self):
        for kind in ('note', 'insight', 'single', 'matrix'):
            for raw in [dict(ok=True, content='not JSON'), dict(ok=True, content='{}'),
                        dict(ok=True, content='untrusted', finish_reason='length'),
                        dict(ok=False, error_type='config_missing'), dict(ok=False, error_type='timeout')]:
                command = self.command(kind, 'ai')
                calls = []
                def provider(*args, **kwargs):
                    calls.append(1)
                    return raw
                self.service.provider = provider
                task = self.service.submit(command)
                self.service.execute(task['taskId'])
                self.service.execute(task['taskId'])
                result = self.service.store.get(task['taskId'])
                self.assertIn(result['status'], ('failed', 'interrupted'))
                self.assertEqual(result['result'], result['local'])
                self.assertEqual(calls, [1])
                self.assertNotIn('candidate', result)

    def test_ai_configuration_failure_is_not_reported_as_provider_response(self):
        for error_type in ('api_key_missing', 'config_missing', 'client_init_failed'):
            with self.subTest(error_type=error_type):
                self.service.provider = lambda *args, **kwargs: dict(ok=False, error_type=error_type)
                task = self.service.submit(self.command('matrix', 'ai'))
                self.service.execute(task['taskId'])
                result = self.service.store.get(task['taskId'])
                self.assertEqual(result['status'], 'failed')
                self.assertEqual(result['error']['code'], 'generation_provider_configuration')
                self.assertEqual(result['error']['providerRequestState'], 'not_sent')
                self.assertIn('本次未发出模型请求', result['error']['userMessage'])
                self.assertEqual(result['result'], result['local'])

    def test_old_configuration_failure_is_explained_without_rewriting_history(self):
        task = self.service.submit(self.command('matrix', 'ai'))
        job_id = task['taskId']
        claim = self.service.store.claim(job_id)
        self.service.store.dispatch(job_id, claim['version'])
        self.service.store.candidate(job_id, claim['version'], dict(ok=False, error_type='api_key_missing'))
        original = safe_error('generation_provider_failed', 'AI服务未返回完整结果，本地结果已保留', provider='responded')
        self.service.store.finish(job_id, claim['version'], claim['local'], original)
        result = self.service.store.get(job_id)
        self.assertEqual(result['error']['code'], 'generation_provider_configuration')
        self.assertEqual(result['error']['providerRequestState'], 'not_sent')
        self.assertEqual(result['error']['taskId'], job_id)
        self.assertEqual(result['result'], result['local'])
        with closing(self.target.connect()) as conn:
            persisted = json.loads(conn.execute('SELECT error_json FROM generation_jobs WHERE job_id=?', (job_id,)).fetchone()[0])
        self.assertEqual(persisted, original)

    def test_ai_wait_does_not_hold_sqlite_writer(self):
        def provider(*args, **kwargs):
            with closing(self.target.connect()) as conn, conn:
                conn.execute('UPDATE notes SET views=42 WHERE id=1')
            return dict(ok=False, error_type='fixture')
        self.service.provider = provider
        task = self.service.submit(self.command(mode='ai'))
        self.service.execute(task['taskId'])
        self.assertEqual(self.service.store.get(task['taskId'])['status'], 'failed')

    def test_unchanged_source_local_report_is_reused(self):
        task = self.service.submit(self.command())
        self.service.execute(task['taskId'])
        command = self.command(mode='ai')
        command['sourceReportId'] = task['localReportId']
        second = self.service.submit(command)
        self.assertEqual(second['localReportId'], task['localReportId'])



class GenerationHttpTests(ApplicationCase):
    def setUp(self):
        super().setUp()
        import settings
        from fastapi.testclient import TestClient
        from main import create_app
        from auth_service import CSRF_COOKIE
        for field, value in [('DB_PATH', self.target.path), ('PHASE3_ENABLED', True), ('APPLICATION_TARGET_PATH', None)]:
            patcher = patch.object(settings, field, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(create_app(), base_url='http://127.0.0.1:8000')
        self.addCleanup(self.client.close)
        self.client.headers['Origin'] = 'http://127.0.0.1:8000'
        self.client.post('/api/auth/login', json={'username': 'owner', 'password': 'fictional-owner-password'})
        self.client.headers['X-CSRF-Token'] = self.client.cookies[CSRF_COOKIE]

    def command(self):
        return dict(requestId=str(uuid.uuid4()), kind='single', mode='local', accountIds=[1])

    def test_strict_commands_reject_client_trust_and_coerced_ids(self):
        for change in [dict(accountIds=[True]), dict(accountIds=['1']), dict(factsSnapshot={}), dict(acceptedClaims=[]), dict(evidenceNotes=[])]:
            response = self.client.post('/api/generation/tasks', json={**self.command(), **change})
            self.assertEqual(response.status_code, 422, response.text)
        response = self.client.post('/api/generation/tasks', json=self.command())
        self.assertEqual(response.status_code, 202, response.text)
        task = response.json()
        GenerationService(self.target, self.subject).execute(task['taskId'])
        self.assertEqual(self.client.get('/api/generation/tasks/'+task['taskId']).json()['status'], 'succeeded')

    def test_save_retry_cannot_dispatch_and_legacy_ai_endpoints_are_closed(self):
        command = {**self.command(), 'mode': 'ai'}
        preview = self.client.post('/api/generation/preview', json=command).json()
        command.update(confirmed=True, acceptLimited=True, preflightDigest=preview['digest'])
        task = self.client.post('/api/generation/tasks', json=command).json()
        with patch('ai_router.run_ai_task', side_effect=AssertionError('must not call')):
            response = self.client.post('/api/generation/tasks/'+task['taskId']+'/retry-save')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['status'], 'queued')
            self.assertEqual(self.client.get('/api/insight?account_id=1&manual=true').status_code, 409)
            self.assertEqual(self.client.post('/api/analyze', json=dict(account_id=1, note_id=1, manual=True)).status_code, 409)
            self.assertEqual(self.client.post('/api/weekly/optimize', json=dict(scope='single', reportMarkdown='forged')).status_code, 409)

    def test_edits_inherit_facts_idempotently_and_cannot_write_trust(self):
        task = self.client.post('/api/generation/tasks', json=self.command()).json()
        report_id = task['localReportId']
        before = self.client.get('/api/reports/'+report_id).json()['report']
        command = dict(requestId=str(uuid.uuid4()), edits={'conclusion': '人工新版本'})
        preview = self.client.post('/api/reports/'+report_id+'/edits/preview', json=command)
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(self.client.get('/api/reports/'+report_id).json()['report'], before)
        first = self.client.post('/api/reports/'+report_id+'/edits', json=command)
        self.assertEqual(first.status_code, 200, first.text)
        report = first.json()['report']
        self.assertEqual(preview.json()['markdown'], report['contentSnapshot']['markdown'])
        self.assertEqual(report['sourceReportId'], report_id)
        self.assertEqual(report['factsSnapshot'], before['factsSnapshot'])
        self.assertEqual(first.json(), self.client.post('/api/reports/'+report_id+'/edits', json=command).json())
        self.assertEqual(self.client.get('/api/reports/'+report_id).json()['report'], before)
        bad = self.client.post('/api/reports/'+report_id+'/edits', json=dict(requestId=str(uuid.uuid4()), edits={'acceptedClaims': 'forged'}))
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.client.post('/api/reports/'+report_id+'/complete', json=dict(factsSnapshot={}, contentSnapshot={})).status_code, 409)

    def test_csrf_and_anonymous_cannot_submit(self):
        self.client.headers['X-CSRF-Token'] = 'wrong'
        self.assertEqual(self.client.post('/api/generation/tasks', json=self.command()).status_code, 403)
        self.client.cookies.clear()
        self.assertEqual(self.client.get('/api/generation/tasks').status_code, 401)

class GenerationMigrationTests(ApplicationCase):
    def test_v9_restore_refuses_new_business_writes(self):
        import db_governance as governance
        from application_recovery import restore_application
        from application_migrations import MIGRATIONS, MANIFEST
        from pathlib import Path
        (self.root/'pilot_schema.py').write_bytes((Path(__file__).resolve().parents[1]/'pilot_schema.py').read_bytes())
        path = self.root/'rollback-guard.db'
        with closing(sqlite3.connect(self.root/'source.db')) as source, closing(sqlite3.connect(path)) as destination:
            source.backup(destination)
        manifest = json.loads(MANIFEST.read_text())
        manifest['migrations'] = manifest['migrations'][:9]
        prefix = self.root/'v9-manifest.json'
        prefix.write_text(json.dumps(manifest))
        governance.apply_migrations(path, self.root/'guard-backups', migrations=MIGRATIONS[:9], manifest_path=prefix)
        backup, _, _ = governance.create_backup(path, self.root/'guard-backups')
        governance.apply_migrations(path, self.root/'guard-backups', migrations=MIGRATIONS, manifest_path=MANIFEST)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("UPDATE notes SET title='升级后新内容' WHERE id=1")
        with self.assertRaisesRegex(governance.DatabaseGovernanceError, '已有数据变化'):
            restore_application(backup, path, self.root/'guard-backups', confirm=True)
        with closing(sqlite3.connect(path)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 10)
            self.assertEqual(conn.execute('SELECT title FROM notes WHERE id=1').fetchone()[0], '升级后新内容')

    def test_each_v10_ddl_failure_rolls_back(self):
        import db_governance as governance
        from application_migrations import MIGRATIONS, MANIFEST
        from generation_schema import create_generation_tasks
        from db_inventory import inventory_database
        target = self.root/'v9.db'
        with closing(sqlite3.connect(self.root/'source.db')) as src, closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
        manifest = json.loads(MANIFEST.read_text())
        manifest['migrations'] = manifest['migrations'][:9]
        from pathlib import Path
        (self.root/'pilot_schema.py').write_bytes((Path(__file__).resolve().parents[1]/'pilot_schema.py').read_bytes())
        prefix = self.root/'v9-manifest.json'
        prefix.write_text(json.dumps(manifest))
        governance.apply_migrations(target, self.root/'backups', migrations=MIGRATIONS[:9], manifest_path=prefix)
        before = inventory_database(target, migrations=MIGRATIONS[:9], manifest_path=prefix)
        for point in range(1, 9):
            with closing(sqlite3.connect(target)) as conn:
                class FaultConnection:
                    count = 0
                    def execute(self, sql):
                        result = conn.execute(sql)
                        self.count += 1
                        if self.count == point:
                            raise sqlite3.OperationalError('injected DDL failure')
                        return result
                conn.execute('BEGIN IMMEDIATE')
                with self.assertRaises(sqlite3.OperationalError):
                    create_generation_tasks(FaultConnection())
                conn.rollback()
            self.assertEqual(before, inventory_database(target, migrations=MIGRATIONS[:9], manifest_path=prefix))
        governance.apply_migrations(target, self.root/'backups', migrations=MIGRATIONS, manifest_path=MANIFEST)
        after = inventory_database(target, migrations=MIGRATIONS, manifest_path=MANIFEST)
        for name, value in before['tables'].items():
            if name != 'schema_migrations':
                self.assertEqual(value, after['tables'][name])
        governance.apply_migrations(target, self.root/'backups', migrations=MIGRATIONS, manifest_path=MANIFEST)
        self.assertEqual(after, inventory_database(target, migrations=MIGRATIONS, manifest_path=MANIFEST))
