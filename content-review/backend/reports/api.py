"""Typed boundary for single-account local reporting only."""
from typing import Literal, Optional
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field


class Period(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: Literal['week','month','custom'] = 'week'
    dateFrom: Optional[str] = None
    dateTo: Optional[str] = None
    timezone: Literal['Asia/Shanghai'] = 'Asia/Shanghai'


class Configuration(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)
    includeNotes: bool = True
    includeProblemNotes: bool = True
    includeDetail: bool = True
    includeActions: bool = True
    tone: Literal['direct','boss','checklist','professional','encouraging'] = 'direct'


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    accountId: int = Field(gt=0,strict=True)
    period: Period
    configuration: Configuration = Field(default_factory=Configuration)
    requestId: str
    retry: bool = False


def build_local_report_router(*, verify_auth, local_service):
    router = APIRouter()

    @router.get('/api/reports/single-local/preview-summary')
    def preview(account_id: int = 0, period_mode: str = 'week', custom_start: Optional[str] = None,
                custom_end: Optional[str] = None, auth=Depends(verify_auth)):
        from report_service import ReportServiceError
        if account_id <= 0: raise ReportServiceError('invalid_report_input','请选择有效账号')
        return local_service.preview(dict(accountId=account_id,period=dict(mode=period_mode,dateFrom=custom_start,dateTo=custom_end,timezone='Asia/Shanghai')))

    @router.post('/api/reports/single-local/generate')
    def generate(body: GenerateRequest, auth=Depends(verify_auth)):
        from report_api import require_server_generation
        require_server_generation()
        result = local_service.generate(body.model_dump())
        return JSONResponse(status_code=201 if result['saved'] else 200,content=result)

    return router
