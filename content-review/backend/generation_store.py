"""Durable commands and fenced commits. No network or HTTP state in this module."""
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import time
import uuid

from application_db import live_actor
from pilot_identity import _account, _note, ResourceNotFound
from report_service import ReportServiceError, _serialize_json, _utc_now, _validate_report_id

ACTIVE = ('queued', 'running')
LEASE_SECONDS = 180
DOCUMENT_LIMIT = 8 * 1024 * 1024


def encoded(value):
    return _serialize_json('content_snapshot', value, dict, max_bytes=DOCUMENT_LIMIT)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def safe_error(code, message, *, action='none', provider='not_sent'):
    return dict(code=code, userMessage=message, message=message, category='generation',
                retryAction=action, taskId=None, providerRequestState=provider)


def configuration_error(candidate, task_id=None):
    message = {
        'api_key_missing': 'AI服务未配置可用密钥，本次未发出模型请求，本地报告已保留',
        'config_missing': 'AI服务配置不可用，本次未发出模型请求，本地报告已保留',
        'client_init_failed': 'AI客户端初始化失败，本次未发出模型请求，本地报告已保留',
    }.get((candidate or {}).get('error_type'))
    if not message:
        return None
    return {**safe_error('generation_provider_configuration', message, action='new_generation'), 'taskId': task_id}


class GenerationStore:
    def __init__(self, target, subject):
        self.target, self.subject = target, subject

    @contextmanager
    def transaction(self, write=False):
        conn = self.target.connect()
        try:
            if conn.execute('PRAGMA user_version').fetchone()[0] != 10:
                raise ReportServiceError('generation_migration_required', '请先完成报告任务数据库升级', 503)
            conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            who = live_actor(conn, self.subject)
            yield conn, who
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def authorize(self, conn, who, command):
        for account_id in command['accountIds']:
            row = _account(conn, self.subject, account_id)
            if row['workspace_id'] != who['workspace_id']:
                raise ResourceNotFound()
        if command.get('noteId'):
            note = _note(conn, self.subject, command['noteId'])
            if note['account_id'] not in command['accountIds']:
                raise ResourceNotFound()
        if command.get('sourceTaskId') and not conn.execute('SELECT 1 FROM generation_jobs WHERE job_id=? AND workspace_id=? AND created_by=?',
                (command['sourceTaskId'], who['workspace_id'], who['user_id'])).fetchone():
            raise ResourceNotFound()
        if command.get('sourceReportId'):
            if not conn.execute('SELECT 1 FROM report_workspaces WHERE report_id=? AND workspace_id=?',
                                (command['sourceReportId'], who['workspace_id'])).fetchone():
                raise ResourceNotFound()

    def row(self, conn, who, job_id, *, resources=True):
        row = conn.execute('SELECT * FROM generation_jobs WHERE job_id=? AND workspace_id=? AND created_by=?',
                           (job_id, who['workspace_id'], who['user_id'])).fetchone()
        if not row:
            raise ResourceNotFound()
        if resources:
            self.authorize(conn, who, json.loads(row['command_json']))
        return dict(row)

    @staticmethod
    def put(conn, job_id, kind, value):
        data = encoded(value)
        sha = hashlib.sha256(data.encode()).hexdigest()
        old = conn.execute('SELECT sha256 FROM generation_artifacts WHERE job_id=? AND kind=?',
                           (job_id, kind)).fetchone()
        if old:
            if old[0] != sha:
                raise ReportServiceError('artifact_conflict', '任务结果发生冲突，已停止保存', 409)
            return
        conn.execute('INSERT INTO generation_artifacts VALUES(?,?,?,?,?,?,?)',
                     (str(uuid.uuid4()), job_id, kind, 2, data, sha, _utc_now()))

    @staticmethod
    def artifact(conn, job_id, kind):
        row = conn.execute('SELECT content_json,sha256 FROM generation_artifacts WHERE job_id=? AND kind=?',
                           (job_id, kind)).fetchone()
        if row is None:
            return None
        if hashlib.sha256(row[0].encode()).hexdigest() != row[1]:
            raise ReportServiceError('artifact_corrupt', '任务快照校验失败', 422)
        return json.loads(row[0])

    @staticmethod
    def save_report(conn, who, report_id, document, request_digest):
        created, complete = document['create'], document['complete']
        config = {**created['configuration'], 'localRequest': {'digest': request_digest}}
        fields = [_serialize_json(name, value, dict, max_bytes=DOCUMENT_LIMIT if name in ('facts_snapshot', 'content_snapshot') else None) for name, value in (
            ('account_scope', created['accountScope']), ('period', created['period']),
            ('configuration', config), ('facts_snapshot', complete['factsSnapshot']),
            ('content_snapshot', complete['contentSnapshot']))]
        old = conn.execute('SELECT configuration_json FROM reports WHERE report_id=?', (report_id,)).fetchone()
        if old:
            if json.loads(old[0]).get('localRequest', {}).get('digest') != request_digest:
                raise ReportServiceError('report_request_conflict', '报告保存请求冲突', 409)
            if not conn.execute('SELECT 1 FROM report_workspaces WHERE report_id=? AND workspace_id=?',
                                (report_id, who['workspace_id'])).fetchone():
                raise ResourceNotFound()
            return
        stamp = _utc_now()
        conn.execute('''INSERT INTO reports(report_id,report_type,generation_mode,status,title,
            account_scope_json,period_json,configuration_json,facts_snapshot_json,content_snapshot_json,
            business_rules_version,report_schema_version,application_version,source_report_id,created_at,completed_at)
            VALUES(?,?,?,'completed',?,?,?,?,?,?,?,?,?,?,?,?)''',
                     (report_id, created['reportType'], created['generationMode'], created['title'],
                      *fields, created['businessRulesVersion'], 2, created['applicationVersion'],
                      created.get('sourceReportId'), stamp, stamp))
        conn.execute('INSERT INTO report_workspaces VALUES(?,?,?,?)',
                     (report_id, who['workspace_id'], stamp, who['user_id']))
        conn.executemany('INSERT INTO report_accounts VALUES(?,?,?)',
                         [(report_id, a['id'], a['name']) for a in created['accountScope']['accounts']])

    def submit(self, command, prepare):
        request_id = _validate_report_id(command['requestId'])
        request_digest = digest(command)
        with self.transaction(True) as (conn, who):
            self.authorize(conn, who, command)
            old = conn.execute('SELECT job_id,request_digest FROM generation_jobs WHERE workspace_id=? AND created_by=? AND request_id=?',
                               (who['workspace_id'], who['user_id'], request_id)).fetchone()
            if old:
                if old['request_digest'] != request_digest:
                    raise ReportServiceError('generation_request_conflict', '同一请求不能更换范围或配置', 409)
                job_id = old['job_id']
            else:
                total = conn.execute("SELECT COUNT(*) FROM generation_jobs WHERE status IN ('queued','running')").fetchone()[0]
                own = conn.execute("SELECT COUNT(*) FROM generation_jobs WHERE created_by=? AND status IN ('queued','running')", (who['user_id'],)).fetchone()[0]
                if total >= 20 or own >= 5:
                    raise ReportServiceError('generation_queue_full', '任务队列已满，请等待已有任务完成', 429)
                prepared = prepare(conn, who, command)
                job_id, stamp = str(uuid.uuid4()), _utc_now()
                local_id = str(uuid.uuid4()) if command['kind'] in ('single', 'matrix') else None
                if local_id and command.get('sourceReportId'):
                    source = conn.execute("SELECT * FROM reports WHERE report_id=? AND status='completed' AND generation_mode='local' AND report_schema_version=2", (command['sourceReportId'],)).fetchone()
                    if source:
                        def comparable(value):
                            value = deepcopy(value)
                            value.pop('readAt', None)
                            value.get('display', {}).get('settings', {}).pop('aiMode', None)
                            value.get('viewModel', {}).get('settings', {}).pop('aiMode', None)
                            return value
                        doc = prepared['local']['document']
                        facts, content = json.loads(source['facts_snapshot_json']), json.loads(source['content_snapshot_json'])
                        if comparable(facts) == comparable(doc['complete']['factsSnapshot']) and comparable(content) == comparable(doc['complete']['contentSnapshot']):
                            local_id = source['report_id']
                            doc['complete'].update(factsSnapshot=facts, contentSnapshot=content)
                            doc['create']['sourceReportId'] = source['source_report_id']
                if local_id and local_id != command.get('sourceReportId'):
                    self.save_report(conn, who, local_id, prepared['local']['document'], request_digest)
                conn.execute('''INSERT INTO generation_jobs(job_id,workspace_id,created_by,request_id,request_digest,
                    kind,mode,command_json,status,checkpoint,created_at,updated_at,local_report_id)
                    VALUES(?,?,?,?,?,?,?,?,'queued','preparing',?,?,?)''',
                             (job_id, who['workspace_id'], who['user_id'], request_id, request_digest,
                              command['kind'], command['mode'], encoded(command), stamp, stamp, local_id))
                self.put(conn, job_id, 'input', prepared['input'])
                self.put(conn, job_id, 'local', prepared['local'])
        return self.get(job_id)

    def get(self, job_id):
        with self.transaction() as (conn, who):
            row = self.row(conn, who, job_id)
            result = self.artifact(conn, job_id, 'result')
            local = self.artifact(conn, job_id, 'local')
            error = json.loads(row['error_json']) if row['error_json'] else None
            # Explain older generic failures from their immutable evidence, without rewriting history.
            if row['status'] == 'failed' and error and error.get('code') == 'generation_provider_failed':
                error = configuration_error(self.artifact(conn, job_id, 'candidate'), job_id) or error
            return dict(taskId=job_id, requestId=row['request_id'], kind=row['kind'], mode=row['mode'],
                        status=row['status'], checkpoint=row['checkpoint'], createdAt=row['created_at'],
                        command=json.loads(row['command_json']), localReportId=row['local_report_id'],
                        reportId=row['result_report_id'], result=result, local=local,
                        error=error)

    def list(self):
        with self.transaction() as (conn, who):
            rows = conn.execute('''SELECT job_id FROM generation_jobs WHERE workspace_id=? AND created_by=?
                ORDER BY created_at DESC LIMIT 50''', (who['workspace_id'], who['user_id'])).fetchall()
        tasks = []
        for row in rows:
            try:
                task = self.get(row[0])
            except ResourceNotFound:
                continue
            tasks.append({k: v for k, v in task.items() if k not in ('result', 'local')})
        return tasks

    def claim(self, job_id):
        with self.transaction(True) as (conn, who):
            row = self.row(conn, who, job_id)
            if row['status'] == 'running' and (row['lease_until'] or 0) > time.time():
                return None
            if row['status'] not in ACTIVE:
                return None
            candidate = self.artifact(conn, job_id, 'candidate')
            if row['checkpoint'] == 'dispatching' and candidate is None:
                error = safe_error('generation_interrupted', '请求可能已送达AI，恢复不会再次调用；可查看本地结果或主动重新生成', action='new_generation', provider='unknown')
                conn.execute("UPDATE generation_jobs SET status='interrupted',error_json=?,updated_at=? WHERE job_id=?",
                             (encoded(error), _utc_now(), job_id))
                conn.execute("UPDATE generation_attempts SET state='uncertain',finished_at=? WHERE job_id=? AND state='dispatching'", (_utc_now(), job_id))
                return None
            if row['mode'] == 'ai' and conn.execute("SELECT 1 FROM generation_jobs WHERE job_id!=? AND mode='ai' AND status='running' AND lease_until>? LIMIT 1", (job_id, time.time())).fetchone():
                return None
            version = row['claim_version'] + 1
            conn.execute("UPDATE generation_jobs SET status='running',claim_version=?,lease_until=?,updated_at=? WHERE job_id=?",
                         (version, time.time() + LEASE_SECONDS, _utc_now(), job_id))
            return dict(version=version, command=json.loads(row['command_json']),
                        input=self.artifact(conn, job_id, 'input'), local=self.artifact(conn, job_id, 'local'),
                        candidate=candidate, localReportId=row['local_report_id'])

    def fenced(self, conn, who, job_id, version):
        row = self.row(conn, who, job_id)
        if row['status'] != 'running' or row['claim_version'] != version or (row['lease_until'] or 0) <= time.time():
            raise ReportServiceError('generation_claim_lost', '任务执行权已变更，请恢复查看', 409)
        return row

    def heartbeat(self, job_id, version):
        with self.transaction(True) as (conn, who):
            self.fenced(conn, who, job_id, version)
            conn.execute('UPDATE generation_jobs SET lease_until=? WHERE job_id=?', (time.time() + LEASE_SECONDS, job_id))

    def dispatch(self, job_id, version):
        with self.transaction(True) as (conn, who):
            self.fenced(conn, who, job_id, version)
            if conn.execute('SELECT 1 FROM generation_attempts WHERE job_id=?', (job_id,)).fetchone():
                raise ReportServiceError('generation_already_dispatched', '该任务已发起AI请求，禁止重复调用', 409)
            conn.execute("UPDATE generation_jobs SET checkpoint='dispatching',updated_at=? WHERE job_id=?", (_utc_now(), job_id))
            conn.execute("INSERT INTO generation_attempts(attempt_id,job_id,attempt_no,state,dispatched_at) VALUES(?,?,1,'dispatching',?)",
                         (str(uuid.uuid4()), job_id, _utc_now()))

    def candidate(self, job_id, version, value):
        with self.transaction(True) as (conn, who):
            self.fenced(conn, who, job_id, version)
            self.put(conn, job_id, 'candidate', value)
            conn.execute("UPDATE generation_jobs SET checkpoint='validating',updated_at=? WHERE job_id=?", (_utc_now(), job_id))
            usage = value.get('usage')
            conn.execute("UPDATE generation_attempts SET state='responded',provider=?,model=?,usage_json=?,finished_at=? WHERE job_id=?",
                         (str(value.get('provider', ''))[:100], str(value.get('model', ''))[:200],
                          encoded(usage) if isinstance(usage, dict) else None, _utc_now(), job_id))

    def finish(self, job_id, version, result, error=None):
        with self.transaction(True) as (conn, who):
            row = self.fenced(conn, who, job_id, version)
            result = deepcopy(result)
            if not error and result.get('document') and row['mode'] == 'ai':
                result['document']['create']['sourceReportId'] = row['local_report_id']
            self.put(conn, job_id, 'result', result)
            report_id = row['local_report_id']
            if not error and result.get('document') and row['mode'] == 'ai':
                report_id = job_id
                result['document']['create']['sourceReportId'] = row['local_report_id']
                self.save_report(conn, who, report_id, result['document'], row['request_digest'])
            conn.execute('''UPDATE generation_jobs SET status=?,checkpoint='done',result_report_id=?,
                lease_until=NULL,error_json=?,updated_at=? WHERE job_id=?''',
                         (('interrupted' if error.get('providerRequestState') == 'unknown' else 'failed') if error else 'succeeded', report_id, encoded(error) if error else None, _utc_now(), job_id))

    def cancel(self, job_id):
        with self.transaction(True) as (conn, who):
            row = self.row(conn, who, job_id)
            if row['status'] in ACTIVE:
                conn.execute("UPDATE generation_jobs SET status='cancelled',claim_version=claim_version+1,lease_until=NULL,updated_at=? WHERE job_id=?", (_utc_now(), job_id))
                conn.execute("UPDATE generation_attempts SET state='cancelled',finished_at=? WHERE job_id=? AND state='dispatching'", (_utc_now(), job_id))
        return self.get(job_id)
