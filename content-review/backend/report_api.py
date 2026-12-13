"""Report history HTTP boundary with stable paths and DTOs."""

from typing import Callable, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from report_service import ReportService, ReportServiceError


class ReportCreateRequest(BaseModel):
    reportType: str
    generationMode: str
    title: str
    accountScope: dict
    period: dict
    configuration: dict
    businessRulesVersion: str
    reportSchemaVersion: int
    applicationVersion: str
    sourceReportId: Optional[str] = None


class ReportCompleteRequest(BaseModel):
    factsSnapshot: dict
    contentSnapshot: dict


class ReportFailedRequest(BaseModel):
    error: dict


def require_server_generation():
    from application_db import phase3_enabled
    if phase3_enabled():
        raise ReportServiceError('generation_command_required', '报告事实和可信结论必须由服务端任务生成', 409)


def build_report_router(
    *,
    verify_auth: Callable,
    service_provider: Callable[[], ReportService],
) -> APIRouter:
    router = APIRouter()

    @router.post("/api/reports", status_code=201)
    def create_report(body: ReportCreateRequest, auth: str = Depends(verify_auth)):
        require_server_generation()
        service = service_provider()
        report = service.create_report(
            report_type=body.reportType,
            generation_mode=body.generationMode,
            title=body.title,
            account_scope=body.accountScope,
            period=body.period,
            configuration=body.configuration,
            business_rules_version=body.businessRulesVersion,
            report_schema_version=body.reportSchemaVersion,
            application_version=body.applicationVersion,
            source_report_id=body.sourceReportId,
        )
        return {"report": report}

    @router.post("/api/reports/{report_id}/complete")
    def complete_report(report_id: str, body: ReportCompleteRequest, auth: str = Depends(verify_auth)):
        require_server_generation()
        return {
            "report": service_provider().mark_report_completed(
                report_id,
                facts_snapshot=body.factsSnapshot,
                content_snapshot=body.contentSnapshot,
            )
        }

    @router.post("/api/reports/{report_id}/fail")
    def fail_report(report_id: str, body: ReportFailedRequest, auth: str = Depends(verify_auth)):
        return {"report": service_provider().mark_report_failed(report_id, body.error)}

    @router.get("/api/reports/{report_id}")
    def get_report(report_id: str, include_archived: bool = False, auth: str = Depends(verify_auth)):
        return {"report": service_provider().get_report(report_id, include_archived=include_archived)}

    @router.get("/api/reports")
    def list_reports(
        page: int = 1,
        page_size: int = 20,
        report_type: Optional[str] = None,
        account_id: Optional[int] = None,
        status: Optional[str] = None,
        created_from: Optional[str] = None,
        created_to: Optional[str] = None,
        auth: str = Depends(verify_auth),
    ):
        return service_provider().list_reports(
            page=page,
            page_size=page_size,
            report_type=report_type,
            account_id=account_id,
            status=status,
            created_from=created_from,
            created_to=created_to,
        )

    @router.post("/api/reports/{report_id}/archive")
    def archive_report(report_id: str, auth: str = Depends(verify_auth)):
        return {"report": service_provider().archive_report(report_id)}

    @router.post("/api/reports/{report_id}/restore")
    def restore_report(report_id: str, auth: str = Depends(verify_auth)):
        return {"report": service_provider().restore_report(report_id)}

    return router
