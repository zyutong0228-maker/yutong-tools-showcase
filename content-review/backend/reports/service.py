"""Local generation orchestration and bounded, temporary failed-save snapshots."""
import hashlib
import json
import sqlite3
import time
from collections import OrderedDict
from threading import RLock

from database import _hydrate_note_material_fields
from report_service import ReportServiceError, _validate_report_id
from reports.document import DEFAULT_SETTINGS, build_document
from reports.facts import material_summary
from reports.window import resolve_window, parse_date


class LocalReportService:
    def __init__(self, service_provider, *, ttl=1800, capacity=16):
        self.service_provider = service_provider
        self.ttl, self.capacity = ttl, capacity
        self.pending = OrderedDict()
        self.lock = RLock()

    def query(self, body):
        service = self.service_provider()
        with service._connection() as conn:
            # Account, publication anchor and notes share a single read snapshot.
            conn.execute('BEGIN')
            account = conn.execute('SELECT id, name FROM accounts WHERE id=?',(body['accountId'],)).fetchone()
            if not account:
                raise ReportServiceError('account_not_found','所选账号不存在',404)
            rows = conn.execute('SELECT * FROM notes WHERE account_id=? AND COALESCE(is_hidden,0)=0 ORDER BY views DESC,id DESC',(body['accountId'],)).fetchall()
        notes = [_hydrate_note_material_fields(dict(r)) for r in rows]
        selected, period, window = resolve_window(notes,body['period'])
        return selected, dict(account), period, window, sum(parse_date(n.get('publish_date')) is None for n in notes)

    def preview(self, body):
        notes, _, period, window, missing = self.query(body)
        return dict(window=window,periodLabel=period['label'],noteCount=len(notes),
                    materialSummary=material_summary(notes),missingPublishDateCount=missing)

    def generate(self, body):
        request_id = _validate_report_id(body['requestId'])
        payload = {k:body[k] for k in ('accountId','period','configuration')}
        request_hash = hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        service = self.service_provider()
        # The database identity also isolates synthetic/test databases from live state.
        with service._connection() as conn:
            database_id = conn.execute('PRAGMA database_list').fetchone()[2]
        from application_db import phase3_enabled,actor_required
        actor=actor_required() if phase3_enabled() else {}
        key = (database_id,actor.get("subject"),actor.get("workspace_id"),request_id)
        with self.lock:
            try:
                existing = service.get_report(request_id,include_archived=True)
            except ReportServiceError as exc:
                if exc.code != 'report_not_found': raise
            else:
                if existing['configuration'].get('localRequest',{}).get('digest') != request_hash:
                    raise ReportServiceError('report_request_conflict','同一生成请求不能更换账号或配置',409)
                self.pending.pop(key,None)
                return dict(saved=True,report=existing)
            now = time.monotonic()
            for old_key, (expiry,_,_) in list(self.pending.items()):
                if expiry <= now: self.pending.pop(old_key)
            cached = self.pending.get(key)
            if cached:
                _, digest, document = cached
                if digest != request_hash:
                    raise ReportServiceError('report_request_conflict','同一生成请求不能更换账号或配置',409)
            else:
                if body.get('retry'):
                    raise ReportServiceError('report_retry_expired','未保存结果已过期或服务已重启，请主动重新生成',409)
                notes, account, period, _, _ = self.query(body)
                settings = {**DEFAULT_SETTINGS,**body['configuration'], 'timeRange':body['period']['mode'],
                            'customStart':body['period'].get('dateFrom') or '', 'customEnd':body['period'].get('dateTo') or ''}
                document = build_document(notes,account,period,settings)
                if len(self.pending) >= self.capacity:
                    raise ReportServiceError('report_pending_limit','未保存报告过多，请先重试保存或稍后再生成',503)
                self.pending[key] = (now+self.ttl,request_hash,document)
            try:
                report = service.save_completed_local(request_id,document,request_hash)
            except (sqlite3.Error, ReportServiceError) as exc:
                if isinstance(exc,ReportServiceError) and exc.code not in {'report_snapshot_too_large','unsafe_report_snapshot'}:
                    raise
                # No partially created report remains. Keep the computed result visible.
                error = dict(code=exc.code if isinstance(exc,ReportServiceError) else 'report_save_failed',
                             message=('报告快照过大，请缩小周期或内容范围后重新生成' if isinstance(exc,ReportServiceError) and exc.code == 'report_snapshot_too_large' else '报告包含无法保存的内容，请检查后重新生成' if isinstance(exc,ReportServiceError) else '报告已生成但未保存，请重试保存'),category='persistence')
                return dict(saved=False,report={**document['create'],**document['complete'],
                                               'reportId':request_id,'status':'generating'},error=error)
            self.pending.pop(key,None)
            return dict(saved=True,report=report)
