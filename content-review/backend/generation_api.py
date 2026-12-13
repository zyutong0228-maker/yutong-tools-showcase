"""Typed generation commands. Users cannot submit trusted snapshots."""
from typing import Literal, Optional

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from application_db import actor_required, current_target
from generation_service import GenerationService
from generation_store import digest
from report_service import ReportService, ReportServiceError, _validate_report_id
from reports.api import Period, Configuration
from reports.document_v2 import apply_edits, from_history


class GenerationConfiguration(Configuration):
    aiMode: Literal['optimize', 'direct_generate', 'regenerate'] = 'direct_generate'


class GenerationPeriod(Period):
    mode: Literal['week', 'fortnight', 'month', 'custom'] = 'week'


class Command(BaseModel):
    model_config = ConfigDict(extra='forbid')
    requestId: str
    kind: Literal['note', 'insight', 'single', 'matrix']
    mode: Literal['local', 'ai'] = 'local'
    accountIds: list[StrictInt] = Field(min_length=1, max_length=100)
    noteId: Optional[int] = Field(default=None, gt=0, strict=True)
    period: GenerationPeriod = Field(default_factory=GenerationPeriod)
    configuration: GenerationConfiguration = Field(default_factory=GenerationConfiguration)
    sourceReportId: Optional[str] = None
    sourceTaskId: Optional[str] = None
    asOf: Optional[str] = None
    metricScope: Literal['cumulative', 'period'] = 'cumulative'
    confirmed: bool = Field(default=False, strict=True)
    acceptLimited: bool = Field(default=False, strict=True)
    preflightDigest: Optional[str] = None

    @model_validator(mode='after')
    def identities(self):
        _validate_report_id(self.requestId)
        if self.sourceReportId:
            _validate_report_id(self.sourceReportId)
        if any(type(i) is not int or i <= 0 for i in self.accountIds) or len(set(self.accountIds)) != len(self.accountIds):
            raise ValueError('账号范围无效')
        if (self.kind == 'matrix' and len(self.accountIds) < 2) or (self.kind != 'matrix' and len(self.accountIds) != 1):
            raise ValueError('账号数量与报告类型不符')
        if (self.kind == 'note') != (self.noteId is not None):
            raise ValueError('单篇诊断必须指定笔记')
        if self.sourceTaskId:
            _validate_report_id(self.sourceTaskId)
        self.accountIds.sort()
        return self


class EditCommand(BaseModel):
    model_config = ConfigDict(extra='forbid')
    requestId: str
    edits: dict[str, str]


def service():
    return GenerationService(current_target(), actor_required()['subject'])


def router():
    routes = APIRouter()

    @routes.post('/api/generation/preview')
    def preview(body: Command):
        return service().preview(body.model_dump())

    @routes.post('/api/generation/tasks', status_code=202)
    def submit(body: Command):
        return service().submit(body.model_dump())

    @routes.get('/api/generation/tasks')
    def listing():
        return {'tasks': service().store.list()}

    @routes.get('/api/generation/tasks/{job_id}')
    def detail(job_id: str):
        return service().store.get(_validate_report_id(job_id))

    @routes.post('/api/generation/tasks/{job_id}/cancel')
    def cancel(job_id: str):
        return service().store.cancel(_validate_report_id(job_id))

    @routes.post('/api/generation/tasks/{job_id}/retry-save')
    def retry_save(job_id: str):
        svc = service()
        task = svc.store.get(_validate_report_id(job_id))
        with svc.store.transaction() as (conn, who):
            svc.store.row(conn, who, job_id)
            saved = svc.store.artifact(conn, job_id, 'candidate')
        if saved is not None and task['status'] in ('queued', 'running'):
            svc.execute(job_id)
        return svc.store.get(job_id)

    @routes.post('/api/reports/{report_id}/edits/preview')
    def preview_edit(report_id: str, body: EditCommand):
        report = ReportService().require_completed_report(report_id)
        document = apply_edits(from_history(report), body.edits)
        return {'markdown': document['complete']['contentSnapshot']['markdown']}

    @routes.post('/api/reports/{report_id}/edits')
    def edit(report_id: str, body: EditCommand):
        request_id = _validate_report_id(body.requestId)
        report = ReportService().require_completed_report(report_id)
        document = from_history(report)
        document = apply_edits(document, body.edits)
        store = service().store
        with store.transaction(True) as (conn, who):
            store.authorize(conn, who, dict(accountIds=[a['id'] for a in report['accountScope']['accounts']], sourceReportId=report_id))
            store.save_report(conn, who, request_id, document, digest(dict(source=report_id, edits=body.edits)))
        return {'report': ReportService().get_report(request_id)}

    return routes
