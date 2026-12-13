#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
复盘神器 v2 · FastAPI 后端
"""

import os
import sys
import uuid
import hashlib
import json
import logging
from datetime import datetime, timedelta
from typing import Optional, List

from fastapi import FastAPI, APIRouter, UploadFile, File, Form, HTTPException, Depends, Header, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

SERVER_BOOT_ID = str(uuid.uuid4())

# 确保能找到同目录下的模块
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import database as db
from business_rules import (
    engagement_rate as calculate_engagement_rate,
    has_continuous_weekly_comparison,
    rank_top_content,
    weekly_cover_click_rate_percent,
)
import deep_analysis
import ocr_extract
import insight_engine
import weekly_optimize
from report_service import ReportService, ReportServiceError
from report_api import build_report_router
from reports.api import build_local_report_router
from reports.service import LocalReportService
from material_supplement import build_material_supplement_router
from preview_session_store import PreviewSessionIssue, PreviewSessionStore
from security_config import AUTH_ENABLED, get_allowed_origins, validate_runtime_security


PREVIEW_SESSIONS = PreviewSessionStore(boot_id=SERVER_BOOT_ID)
IMPORT_PREVIEW_PROTOCOLS = {"import_excel", "import_text"}

report_service = ReportService()
local_report_service = LocalReportService(lambda: report_service)

api_router = APIRouter()


def handle_report_service_error(request, exc: ReportServiceError):
    payload = exc.payload()
    if request.url.path.startswith('/api/generation/') or '/edits' in request.url.path:
        from generation_store import safe_error
        payload = safe_error(exc.code, exc.message)
        payload['category'] = 'capacity' if exc.status_code in (413, 429) else 'validation'
    return JSONResponse(status_code=exc.status_code, content={"error": payload})

# ══════════════════════════════════════════
# 最小密码保护
# ══════════════════════════════════════════

# 认证开关：AUTH_ENABLED=true 时启用登录，否则免登录
# 生产环境必须设置 APP_PASSWORD；未设置时使用默认弱密码，仅限本地开发
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")
# 开发环境默认密码，仅用于本地开发
DEFAULT_DEV_PASSWORD = "fanpan123"


def get_expected_password():
    return APP_PASSWORD if APP_PASSWORD else DEFAULT_DEV_PASSWORD


def generate_auth_token(password: str) -> str:
    return hashlib.sha256(f"fanpan-auth:{password}".encode()).hexdigest()[:32]


def verify_auth(authorization: str = Header(None)):
    from application_db import phase3_enabled,actor_required
    if phase3_enabled():return actor_required()["subject"]
    if not AUTH_ENABLED:
        return authorization
    expected = generate_auth_token(get_expected_password())
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    if authorization[7:] != expected:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    return authorization


class LoginRequest(BaseModel):
    password: str


@api_router.get("/api/auth/status")
def auth_status():
    return {"auth_enabled": AUTH_ENABLED, "server_boot_id": SERVER_BOOT_ID}


@api_router.post("/api/auth/login")
def login(body: LoginRequest):
    if not AUTH_ENABLED:
        return {"token": generate_auth_token(get_expected_password())}
    if body.password != get_expected_password():
        raise HTTPException(status_code=401, detail="密码错误")
    return {"token": generate_auth_token(get_expected_password())}


# 启动时初始化数据库
def startup():
    from application_db import phase3_enabled,current_target
    if phase3_enabled():
        current_target().connect().close()
    else:
        db.init_db()


# ══════════════════════════════════════════
# 账号管理
# ══════════════════════════════════════════

class AccountCreate(BaseModel):
    name: str
    xhs_id: str = ""


@api_router.get("/api/accounts")
def list_accounts(auth: str = Depends(verify_auth)):
    return {"accounts": db.get_accounts()}


@api_router.post("/api/accounts")
def create_account(body: AccountCreate, auth: str = Depends(verify_auth)):
    aid = db.add_account(body.name, body.xhs_id)
    return {"id": aid, "name": body.name}


@api_router.put("/api/accounts/{account_id}")
def update_account(account_id: int, body: AccountCreate, auth: str = Depends(verify_auth)):
    db.update_account(account_id, body.name, body.xhs_id)
    return {"ok": True}


@api_router.delete("/api/accounts/{account_id}")
def delete_account(account_id: int, auth: str = Depends(verify_auth)):
    db.delete_account(account_id)
    return {"ok": True}


# ══════════════════════════════════════════
# 周数据
# ══════════════════════════════════════════

class WeeklyData(BaseModel):
    account_id: int
    week_date: str
    followers: int = 0
    new_followers: int = 0
    total_likes: int = 0
    total_saves: int = 0
    total_comments: int = 0
    profile_visits: int = 0
    notes_count: int = 0
    impressions: int = 0
    views: int = 0
    cover_click_rate: float = 0


class NoteUpdate(BaseModel):
    content: Optional[str] = None
    cover_url: Optional[str] = None


@api_router.get("/api/weekly")
def get_weekly(account_id: Optional[int] = None, start: Optional[str] = None, end: Optional[str] = None, auth: str = Depends(verify_auth)):
    data = db.get_weekly_data(account_id, start, end)
    return {"data": data}


@api_router.post("/api/weekly")
def add_weekly(body: WeeklyData, auth: str = Depends(verify_auth)):
    if not db.get_account(body.account_id):
        raise HTTPException(status_code=400, detail="账号不存在")
    db.add_weekly_data(
        body.account_id, body.week_date, body.followers, body.new_followers,
        body.total_likes, body.total_saves, body.total_comments,
        body.profile_visits, body.notes_count,
        body.impressions, body.views, body.cover_click_rate
    )
    return {"ok": True}


@api_router.delete("/api/weekly/{record_id}")
def delete_weekly(record_id: int, auth: str = Depends(verify_auth)):
    db.delete_weekly_data(record_id)
    return {"ok": True}


@api_router.get("/api/daily_trend")
def get_daily_trend(
    account_ids: Optional[str] = None,
    account_id: Optional[int] = None,
    days: int = 7,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    auth: str = Depends(verify_auth),
):
    """按发布日期分组；响应 week_date 是 publish_date 兼容名，非账号周周期。

    days=0 使用默认 7 天，负数收敛为 1 天；显式日期范围优先。
    """
    ids = None
    if account_ids:
        try:
            ids = [int(x) for x in account_ids.split(",") if x]
        except ValueError:
            ids = None
    if ids is None and account_id:
        ids = [account_id]
    data = db.get_daily_trend(ids, days, start_date, end_date)
    return {"data": data}


# ══════════════════════════════════════════
# 笔记数据
# ══════════════════════════════════════════

@api_router.get("/api/notes")
def list_notes(
    response: Response,
    account_id: Optional[int] = None,
    sort_by: str = "views",
    sort_order: str = "desc",
    limit: int = 50,
    page: Optional[int] = None,
    page_size: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    auth: str = Depends(verify_auth),
):
    response.headers["Cache-Control"] = "no-store"
    for field, value in (("start_date", start_date), ("end_date", end_date)):
        if value is None:
            continue
        if len(value) != 10 or value[4] != "-" or value[7] != "-":
            raise HTTPException(400, f"{field} 必须是合法的 YYYY-MM-DD 日期")
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(400, f"{field} 必须是合法的 YYYY-MM-DD 日期")
    if page is not None and page < 1:
        raise HTTPException(400, "page 必须大于等于 1")
    if page_size is not None and not 1 <= page_size <= 500:
        raise HTTPException(400, "page_size 必须在 1 到 500 之间")
    # Negative LIMIT means "no limit" in SQLite; the frontend never asks for more than 5000.
    if not 1 <= limit <= 5000:
        raise HTTPException(400, "limit 必须在 1 到 5000 之间")
    query_limit = limit
    offset = 0
    if page is not None and page_size is not None:
        query_limit = page_size
        offset = (page - 1) * page_size
    elif page_size is not None:
        query_limit = page_size
    notes = db.get_notes(
        account_id, sort_by, query_limit, sort_order=sort_order,
        start_date=start_date, end_date=end_date, offset=offset,
    )
    total = db.get_notes_count(account_id=account_id, start_date=start_date, end_date=end_date)
    return {"notes": notes, "total": total}


@api_router.get("/api/notes/{note_id}")
def get_note(note_id: int, auth: str = Depends(verify_auth)):
    note = db.get_note_by_id(note_id)
    if not note:
        raise HTTPException(404, "笔记不存在")
    return {"note": note}


@api_router.patch("/api/notes/{note_id}")
def update_note(note_id: int, body: NoteUpdate, auth: str = Depends(verify_auth)):
    note = db.get_note_by_id(note_id)
    if not note:
        raise HTTPException(404, "笔记不存在")
    if body.content is None and body.cover_url is None:
        raise HTTPException(400, "没有可更新的笔记内容")
    updated = db.update_note_fields(
        note_id,
        content=body.content,
        cover_url=body.cover_url,
    )
    return {"ok": True, "note": updated}


@api_router.delete("/api/notes/{note_id}")
def remove_note(note_id: int, auth: str = Depends(verify_auth)):
    db.delete_note(note_id)
    return {"ok": True}


@api_router.post("/api/notes/{note_id}/hide")
def hide_note(note_id: int, auth: str = Depends(verify_auth)):
    db.hide_note(note_id)
    return {"ok": True}


@api_router.post("/api/notes/{note_id}/unhide")
def unhide_note(note_id: int, auth: str = Depends(verify_auth)):
    db.unhide_note(note_id)
    return {"ok": True}


# ══════════════════════════════════════════
# 导入
# ══════════════════════════════════════════

class ImportConfirmRequest(BaseModel):
    preview_session_id: str
    preview_sha256: Optional[str] = None
    account_id: int
    confirmed: bool

    class Config:
        extra = "forbid"


def _build_preview_items(items):
    """构建前端展示用的 preview items，隐藏内部 _excel_data/_text_data"""
    return [
        {
            "title": it["title"],
            "publish_date": it["publish_date"],
            "publish_at": it.get("publish_at", ""),
            "content_excerpt": it.get("content_excerpt", ""),
            "cover_url": it.get("cover_url", ""),
            "cover_status": it.get("cover_status", "empty"),
            "date_status": it.get("date_status", "valid" if it.get("publish_date") else "missing"),
            "date_reason": it.get("date_reason", ""),
            "publish_location": it.get("publish_location", ""),
            "enters_date_statistics": it.get("enters_date_statistics", bool(it.get("publish_date"))),
            "body_status": it.get("body_status", "missing"),
            "image_url_count": it.get("image_url_count", 0),
            "body_image_url_count": it.get("body_image_url_count", 0),
            "body_image_page_count": it.get("body_image_page_count", it.get("body_image_url_count", 0)),
            "body_ocr_completeness": it.get("body_ocr_completeness", ""),
            "clean_body_length": it.get("clean_body_length", 0),
            "clean_body_page_indexes": it.get("clean_body_page_indexes", []),
            "matched_note_id": it.get("_matched_note_id"),
            "material_importable": it.get("material_importable", False),
            "row_status": it.get("row_status", "valid"),
            "row_number": it.get("row_number"),
            "planned_action": it.get("planned_action", it.get("row_status", "error")),
            "warnings": it.get("warnings", []),
            "field_errors": it.get("field_errors", []),
        }
        for it in items
    ]


MAX_EXCEL_BYTES = 10 * 1024 * 1024
MAX_OCR_IMAGE_BYTES = 10 * 1024 * 1024
logger = logging.getLogger(__name__)


def _read_upload(file: UploadFile, limit: int, too_large_message: str) -> bytes:
    """Read at most limit+1 bytes so an oversized upload is never loaded whole into memory."""
    raw = file.file.read(limit + 1)
    if len(raw) > limit:
        raise HTTPException(status_code=413, detail=too_large_message)
    return raw


@api_router.post("/api/import/excel/preview")
def import_excel_preview(account_id: int = Form(...), overwrite: bool = Form(False), file: UploadFile = File(...), auth: str = Depends(verify_auth)):
    account = db.get_account(account_id)
    if not account:
        raise HTTPException(status_code=400, detail="账号不存在")

    content = _read_upload(file, MAX_EXCEL_BYTES, "Excel 文件超过 10MB，请拆分后再上传")
    from application_db import phase3_enabled
    if phase3_enabled():
        from application_imports import preview
        return preview(account, "excel", content, overwrite)
    items, summary = db.parse_notes_from_excel(account_id, content, overwrite)
    preview_session_id = PREVIEW_SESSIONS.create("import_excel", {
        "account_id": account_id,
        "mode": "excel",
        "items": items,
        "summary": summary,
        "overwrite": overwrite,
    })

    return {
        "preview_session_id": preview_session_id,
        "mode": "excel",
        "account": {"id": account_id, "name": account.get("name", "")},
        "summary": summary,
        "items": _build_preview_items(items),
    }


@api_router.post("/api/import/text/preview")
def import_text_preview(account_id: int = Form(...), text: str = Form(...), clean_body_payload: str = Form(""), overwrite: bool = Form(False), auth: str = Depends(verify_auth)):
    account = db.get_account(account_id)
    if not account:
        raise HTTPException(status_code=400, detail="账号不存在")

    from application_db import phase3_enabled
    if phase3_enabled():
        from application_imports import preview
        return preview(account, "text", text, overwrite, clean_body_payload)

    try:
        clean_body_items = json.loads(clean_body_payload) if clean_body_payload else None
        items, summary = db.parse_notes_from_text(
            account_id,
            text,
            overwrite,
            clean_body_items=clean_body_items,
        )
    except (json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    preview_session_id = PREVIEW_SESSIONS.create("import_text", {
        "account_id": account_id,
        "mode": "text",
        "items": items,
        "summary": summary,
        "overwrite": overwrite,
    })

    return {
        "preview_session_id": preview_session_id,
        "mode": "text",
        "account": {"id": account_id, "name": account.get("name", "")},
        "summary": summary,
        "items": _build_preview_items(items),
    }


@api_router.post("/api/import/confirm")
def import_confirm(req: ImportConfirmRequest, auth: str = Depends(verify_auth)):
    from application_db import phase3_enabled
    if phase3_enabled():
        from application_imports import confirm
        return confirm(req)
    if not req.confirmed:
        raise HTTPException(status_code=400, detail="请先确认当前预览")

    try:
        with PREVIEW_SESSIONS.consume(
            req.preview_session_id,
            expected_protocols=IMPORT_PREVIEW_PROTOCOLS,
            account_id=req.account_id,
        ) as session:
            account = db.get_account(req.account_id)
            if not account:
                raise HTTPException(status_code=400, detail="当前账号不可用，请重新选择账号并预览")

            items = session.get("items", [])
            mode = session.get("mode")
            overwrite = session.get("overwrite", False)
            if mode not in {"excel", "text"}:
                raise HTTPException(
                    status_code=400,
                    detail="预览类型与当前导入方式不匹配，请重新进行预览",
                )
            source_name = mode

            try:
                db.validate_text_import_items(req.account_id, items)
            except ValueError as exc:
                raise HTTPException(
                    status_code=400,
                    detail="预览内容已变化，请重新进行预览",
                ) from exc

            preview_summary = session.get("summary", {})
            commit_items = items
            if mode == "text":
                commit_items = [
                    item for item in items if item.get("planned_action") in {"insert", "update"}
                ]
            conn = None
            try:
                conn = db.get_connection()
                conn.execute("BEGIN IMMEDIATE")
                inserted, updated, skipped, missing_dates, errors = db.commit_import_items(
                    req.account_id,
                    commit_items,
                    mode=mode,
                    overwrite=overwrite,
                    source_name=source_name,
                    conn=conn,
                )
                if mode == "text":
                    skipped = preview_summary.get("skip_count", 0)
                    missing_dates = preview_summary.get("missing_date_count", 0)
                    errors = [
                        f"第 {item.get('row_number', '?')} 行「{item.get('title', '')[:20]}」未导入："
                        + "; ".join(
                            error.get("reason", "数据错误") for error in item.get("field_errors", [])
                        )
                        for item in items
                        if item.get("planned_action") == "error"
                    ]

                total_count = len(items)
                review_count = preview_summary.get("review_count", 0)
                error_count = preview_summary.get("error_count", len(errors))
                import_id = db.add_import_record(
                    account_id=req.account_id,
                    account_name_snapshot=account.get("name", ""),
                    mode=mode,
                    source_name=source_name,
                    total_count=total_count,
                    inserted_count=inserted,
                    updated_count=updated,
                    skipped_count=skipped + review_count,
                    failed_count=error_count,
                    missing_dates=missing_dates,
                    conn=conn,
                )
                conn.commit()
            except ValueError as exc:
                if conn is not None:
                    conn.rollback()
                raise HTTPException(
                    status_code=400,
                    detail="预览数据校验失败，请重新进行预览",
                ) from exc
            except Exception as exc:
                if conn is not None:
                    conn.rollback()
                raise HTTPException(
                    status_code=500,
                    detail="导入暂未完成，请使用当前预览重试",
                ) from exc
            finally:
                if conn is not None:
                    conn.close()

            return {
                "ok": True,
                "import_id": import_id,
                "inserted": inserted,
                "updated": updated,
                "skipped": skipped,
                "review": review_count,
                "error": error_count,
                "missing_dates": missing_dates,
                "errors": errors,
            }
    except PreviewSessionIssue as exc:
        raise HTTPException(status_code=400, detail=exc.detail) from exc


@api_router.post("/api/import/excel")
def import_excel(auth: str = Depends(verify_auth)):
    raise HTTPException(
        status_code=400,
        detail="导入流程已改为先预览再确认，请使用 /api/import/excel/preview 或 /api/import/text/preview"
    )


@api_router.post("/api/import/text")
def import_text(auth: str = Depends(verify_auth)):
    raise HTTPException(
        status_code=400,
        detail="导入流程已改为先预览再确认，请使用 /api/import/excel/preview 或 /api/import/text/preview"
    )


# ══════════════════════════════════════════
# 深度分析
# ══════════════════════════════════════════

def _require_generation_command():
    from application_db import phase3_enabled
    if phase3_enabled():
        raise ReportServiceError('generation_command_required', '请使用新版报告任务入口', 409)


class AnalyzeRequest(BaseModel):
    account_id: int
    note_id: int
    note_text: str = ""
    manual: bool = False


@api_router.post("/api/analyze")
def analyze(req: AnalyzeRequest, auth: str = Depends(verify_auth)):
    """单篇笔记 AI 深度分析 —— 必须手动触发"""
    _require_generation_command()
    if not req.manual:
        return {"ok": False, "error": "AI 分析需要用户手动触发"}
    cover_error = deep_analysis.validate_note_cover_urls(req.account_id, req.note_id)
    if cover_error:
        return {"ok": False, "error": cover_error, "error_type": "image_security"}
    result = deep_analysis.analyze_note(
        account_id=req.account_id,
        note_id=req.note_id,
        note_text=req.note_text,
        images=None,
    )
    return result


# ══════════════════════════════════════════
# OCR 截图识别
# ══════════════════════════════════════════

@api_router.post("/api/ocr/text")
def ocr_text(file: UploadFile = File(...), auth: str = Depends(verify_auth)):
    """上传图片，OCR 识别并返回原始文字"""
    if not ocr_extract.is_ocr_available():
        return {"ok": False, "error": "OCR 仅在 macOS 上可用"}

    content = _read_upload(file, MAX_OCR_IMAGE_BYTES, "截图超过 10MB，请压缩后再上传")
    try:
        texts, err = ocr_extract.extract_text_from_image(content)
        if err:
            return {"ok": False, "error": err}
        return {"ok": True, "texts": texts, "full_text": "\n".join(texts)}
    except Exception:
        logger.exception("OCR text extraction failed")
        return {"ok": False, "error": "识别失败，请换一张截图重试"}


@api_router.post("/api/ocr")
def ocr_screenshot(file: UploadFile = File(...), auth: str = Depends(verify_auth)):
    """上传截图，OCR 识别创作者后台数据指标"""
    if not ocr_extract.is_ocr_available():
        return {"ok": False, "error": "OCR 仅在 macOS 上可用"}

    content = _read_upload(file, MAX_OCR_IMAGE_BYTES, "截图超过 10MB，请压缩后再上传")
    try:
        metrics, err = ocr_extract.extract_metrics_from_image(content)
        if err:
            return {"ok": False, "error": err}
        return {"ok": True, "metrics": metrics}
    except Exception:
        logger.exception("OCR metric extraction failed")
        return {"ok": False, "error": "识别失败，请换一张截图重试"}


# ══════════════════════════════════════════
# 图片 URL 批量 OCR（P1.9-C1）
# ══════════════════════════════════════════

class OcrUrlBatchRequest(BaseModel):
    urls: List[str]
    labels: Optional[List[str]] = None


@api_router.post("/api/ocr/url-batch")
def ocr_url_batch(req: OcrUrlBatchRequest, auth: str = Depends(verify_auth)):
    """
    接收图片 URL 列表，后端下载并 OCR，返回按顺序排列的结果。
    单图失败不阻塞整体。
    """
    urls = req.urls or []
    labels = req.labels or []

    if not urls:
        raise HTTPException(status_code=400, detail="urls 不能为空")

    if len(urls) > 30:
        raise HTTPException(status_code=400, detail="每次最多处理 30 张图片")

    # 导入并执行批量处理
    import ocr_url_fetch
    result = ocr_url_fetch.process_url_batch(urls, labels)

    return {
        "success": True,
        "total": result["total"],
        "succeeded": result["succeeded"],
        "failed": result["failed"],
        "results": result["results"],
    }


# ══════════════════════════════════════════
# AI 洞察
# ══════════════════════════════════════════

class InsightRequest(BaseModel):
    account_id: int
    weeks: int = 2


@api_router.get("/api/insight")
def get_insight(
    account_id: int,
    weeks: int = 2,
    manual: bool = False,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    date_anchor: Optional[str] = None,
    date_mode: Optional[str] = None,
    auth: str = Depends(verify_auth),
):
    """生成 AI 洞察报告 —— 必须手动触发"""
    _require_generation_command()
    if not manual:
        return {"ok": False, "error": "AI 分析需要用户手动触发"}
    result = insight_engine.generate_insight(
        account_id,
        weeks=weeks,
        start_date=start_date,
        end_date=end_date,
        date_anchor=date_anchor,
        date_mode=date_mode,
    )
    return result


class PeriodInfo(BaseModel):
    start: Optional[str] = None
    end: Optional[str] = None
    label: Optional[str] = None


class WeeklyOptimizeRequest(BaseModel):
    scope: str
    reportMarkdown: str
    mode: Optional[str] = "optimize"  # "optimize" | "direct_generate"
    period: Optional[PeriodInfo] = None
    accounts: Optional[List[str]] = None
    style: Optional[str] = None
    modules: Optional[List[str]] = None
    metadata: Optional[dict] = None
    evidenceNotes: Optional[List[dict]] = None


def _weekly_request_has_evidence_notes(body: WeeklyOptimizeRequest) -> bool:
    fields_set = getattr(body, "model_fields_set", None)
    if fields_set is None:
        fields_set = getattr(body, "__fields_set__", None)
    return fields_set is not None and "evidenceNotes" in fields_set


def _weekly_invalid_evidence(message: str):
    return {
        "success": False,
        "error": message,
        "errorType": "AI_INVALID_EVIDENCE",
        "retryable": False,
    }


def _positive_note_id(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value or "").strip()
    if not text.isdigit():
        return None
    note_id = int(text)
    return note_id if note_id > 0 else None


def _resolve_weekly_evidence_notes(raw_notes):
    if not isinstance(raw_notes, list):
        return None, _weekly_invalid_evidence(
            "逐篇材料证据格式无效，未发起 AI 请求"
        )
    authoritative_notes = []
    seen_note_ids = set()
    for item in raw_notes:
        if not isinstance(item, dict):
            return None, _weekly_invalid_evidence(
                "逐篇材料证据格式无效，未发起 AI 请求"
            )
        note_id = _positive_note_id(item.get("noteId"))
        if note_id is None or note_id in seen_note_ids:
            return None, _weekly_invalid_evidence(
                "逐篇材料证据缺少唯一稳定身份，未发起 AI 请求"
            )
        client_account_id = item.get("accountId")
        if (
            isinstance(client_account_id, bool)
            or client_account_id is None
            or not str(client_account_id).strip()
        ):
            return None, _weekly_invalid_evidence(
                "逐篇材料证据缺少账号身份，未发起 AI 请求"
            )
        database_note = db.get_note_by_id(note_id)
        if not isinstance(database_note, dict):
            return None, _weekly_invalid_evidence(
                "逐篇材料证据未通过后端身份核对，未发起 AI 请求"
            )
        if str(database_note.get("account_id") or "").strip() != str(
            client_account_id
        ).strip():
            return None, _weekly_invalid_evidence(
                "逐篇材料证据账号归属不一致，未发起 AI 请求"
            )
        seen_note_ids.add(note_id)
        authoritative_notes.append(dict(database_note))
    return authoritative_notes, None


def _weekly_scope_account_tokens(values):
    if not isinstance(values, list):
        return set()
    return {
        str(value).strip()
        for value in values
        if not isinstance(value, bool) and str(value or "").strip()
    }


def _weekly_scope_date(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text[:10]).date()
    except ValueError:
        return None


def _validate_weekly_evidence_scope(body, authoritative_notes):
    if not authoritative_notes:
        return None

    account_ids = {
        str(note.get("account_id") or "").strip()
        for note in authoritative_notes
        if str(note.get("account_id") or "").strip()
    }
    if body.scope == "single" and len(account_ids) != 1:
        return _weekly_invalid_evidence(
            "单账号周报证据跨越了多个账号，未发起 AI 请求"
        )

    requested_accounts = _weekly_scope_account_tokens(body.accounts)
    if body.scope == "single" and len(requested_accounts) > 1:
        return _weekly_invalid_evidence(
            "单账号周报请求范围包含多个账号，未发起 AI 请求"
        )
    if requested_accounts:
        for note in authoritative_notes:
            note_tokens = {
                str(note.get("account_id") or "").strip(),
                str(note.get("account_name") or "").strip(),
            }
            note_tokens.discard("")
            if requested_accounts.isdisjoint(note_tokens):
                return _weekly_invalid_evidence(
                    "逐篇材料证据超出请求账号范围，未发起 AI 请求"
                )

    period = body.period
    start_text = getattr(period, "start", None) if period else None
    end_text = getattr(period, "end", None) if period else None
    start_date = _weekly_scope_date(start_text)
    end_date = _weekly_scope_date(end_text)
    if (start_text and start_date is None) or (end_text and end_date is None):
        return _weekly_invalid_evidence(
            "周报周期格式无效，未发起 AI 请求"
        )
    if start_date and end_date and start_date > end_date:
        return _weekly_invalid_evidence(
            "周报周期起止顺序无效，未发起 AI 请求"
        )
    if start_date or end_date:
        for note in authoritative_notes:
            publish_date = _weekly_scope_date(note.get("publish_date"))
            if publish_date is None:
                return _weekly_invalid_evidence(
                    "逐篇材料证据缺少可核对发布日期，未发起 AI 请求"
                )
            if start_date and publish_date < start_date:
                return _weekly_invalid_evidence(
                    "逐篇材料证据超出请求周期，未发起 AI 请求"
                )
            if end_date and publish_date > end_date:
                return _weekly_invalid_evidence(
                    "逐篇材料证据超出请求周期，未发起 AI 请求"
                )
    return None


@api_router.post("/api/weekly/optimize")
def weekly_optimize_endpoint(body: WeeklyOptimizeRequest, auth: str = Depends(verify_auth)):
    """对本地周报 markdown 进行 AI 优化或直接生成完整报告，支持矩阵和单账号周报。"""
    _require_generation_command()
    mode = body.mode or "optimize"
    if not _weekly_request_has_evidence_notes(body):
        if mode == "direct_generate":
            return weekly_optimize.direct_generate_weekly_report(body)
        return weekly_optimize.optimize_weekly_report(body)
    authoritative_notes, evidence_error = _resolve_weekly_evidence_notes(
        body.evidenceNotes
    )
    if evidence_error:
        return evidence_error
    scope_error = _validate_weekly_evidence_scope(body, authoritative_notes)
    if scope_error:
        return scope_error
    if mode == "direct_generate":
        return weekly_optimize.direct_generate_weekly_report(
            body,
            authoritative_evidence_notes=authoritative_notes,
        )
    return weekly_optimize.optimize_weekly_report(
        body,
        authoritative_evidence_notes=authoritative_notes,
    )


# ══════════════════════════════════════════
# 看板数据（前端首页用）
# ══════════════════════════════════════════

@api_router.get("/api/dashboard")
def dashboard_data(account_id: Optional[int] = None, auth: str = Depends(verify_auth)):
    """
    返回首页看板需要的所有数据：
    - 账号信息
    - 本周 vs 上周数据
    - Top 笔记
    - AI 洞察
    """
    accounts = db.get_accounts()
    if not accounts:
        return {"error": "还没有添加账号"}

    # 默认取第一个账号，或指定账号
    target_account = None
    for a in accounts:
        if account_id is None or a["id"] == account_id:
            target_account = a
            break
    if not target_account:
        target_account = accounts[0]

    account_id = target_account["id"]
    account_name = target_account["name"]

    # 取最近两周的周数据
    weekly = db.get_weekly_data(account_id)
    if not weekly:
        return {
            "account_name": account_name,
            "report_period": "暂无数据",
            "has_data": False,
        }

    this_week = weekly[0] if weekly else None
    last_week = weekly[1] if len(weekly) > 1 else None
    has_weekly_comparison = has_continuous_weekly_comparison(this_week, last_week)

    # 计算变化率
    def _pct_change(current, previous):
        if not previous or previous == 0:
            return 0
        return round((current - previous) / previous * 100, 1)

    followers = this_week.get("followers", 0) if this_week else 0
    followers_change = _pct_change(
        this_week.get("followers", 0) if this_week else 0,
        last_week.get("followers", 0) if last_week else 0,
    ) if has_weekly_comparison else 0

    engagement_rate = calculate_engagement_rate(this_week, decimals=1) if this_week else None

    last_engagement_rate = calculate_engagement_rate(last_week, decimals=1) if last_week else None
    engagement_change = (
        round(engagement_rate - last_engagement_rate, 1)
        if has_weekly_comparison and engagement_rate is not None and last_engagement_rate is not None
        else None
    )

    weekly_views = this_week.get("views", 0) if this_week else 0
    last_weekly_views = last_week.get("views", 0) if last_week else 0
    views_change = _pct_change(weekly_views, last_weekly_views) if has_weekly_comparison else 0

    account_notes = db.get_notes(account_id, sort_by="publish_date", limit=5000)

    def _parse_note_date(note):
        if not note.get("publish_date"):
            return None
        try:
            return datetime.strptime(str(note["publish_date"])[:10], "%Y-%m-%d")
        except ValueError:
            return None

    note_dates = [date for date in (_parse_note_date(note) for note in account_notes) if date]
    period_end = max(note_dates) if note_dates else None
    period_start = period_end - timedelta(days=6) if period_end else None

    def _is_note_in_period(note):
        if not period_start or not period_end:
            return False
        publish_date = _parse_note_date(note)
        if not publish_date:
            return False
        return period_start <= publish_date <= period_end

    current_period_notes = [
        note for note in account_notes if _is_note_in_period(note)
    ]
    recent_notes = rank_top_content(current_period_notes, metric="views", limit=5)
    s_note = recent_notes[0] if len(recent_notes) > 0 else None
    a_note = recent_notes[1] if len(recent_notes) > 1 else None

    # AI 洞察
    recent_stats = deep_analysis._get_account_recent_stats(account_id, weeks=4)
    ai_insight = _generate_ai_insight(recent_stats, this_week, last_week)

    # 改进策略
    actions = _generate_action_items(recent_stats, recent_notes)

    cover_click = weekly_cover_click_rate_percent(this_week.get("cover_click_rate")) if this_week else None
    last_cover_click = weekly_cover_click_rate_percent(last_week.get("cover_click_rate")) if last_week else None
    cover_click_change = (
        round(cover_click - last_cover_click, 1)
        if has_weekly_comparison and cover_click is not None and last_cover_click is not None
        else None
    )

    report_period = this_week.get("week_date", "") if this_week else ""

    return {
        "has_data": True,
        "has_weekly_comparison": has_weekly_comparison,
        "weekly_comparison_label": "" if has_weekly_comparison else "缺少连续周数据",
        "account_name": account_name,
        "report_period": report_period,
        "top_content_period": (
            f"{period_start.strftime('%Y-%m-%d')} 至 {period_end.strftime('%Y-%m-%d')}"
            if period_start and period_end else "暂无数据"
        ),
        "followers": _fmt_number(followers),
        "followers_change": abs(followers_change),
        "followers_color": "#adb5bd" if followers_change == 0 else ("#fa5252" if followers_change > 0 else "#2fb344"),
        "followers_arrow": "→" if followers_change == 0 else ("↑" if followers_change > 0 else "↓"),
        "engagement_rate": engagement_rate,
        "engagement_change": abs(engagement_change) if engagement_change is not None else None,
        "engagement_color": "#adb5bd" if engagement_change in (None, 0) else ("#fa5252" if engagement_change > 0 else "#2fb344"),
        "engagement_arrow": "→" if engagement_change in (None, 0) else ("↑" if engagement_change > 0 else "↓"),
        "weekly_views": _fmt_number(weekly_views),
        "views_change": abs(views_change),
        "views_color": "#adb5bd" if views_change == 0 else ("#fa5252" if views_change > 0 else "#2fb344"),
        "views_arrow": "→" if views_change == 0 else ("↑" if views_change > 0 else "↓"),
        "cover_click_rate": round(cover_click, 1) if cover_click is not None else None,
        "cover_click_change": abs(cover_click_change) if cover_click_change is not None else None,
        "cover_click_color": "#adb5bd" if cover_click_change in (None, 0) else ("#fa5252" if cover_click_change > 0 else "#2fb344"),
        "cover_click_arrow": "→" if cover_click_change in (None, 0) else ("↑" if cover_click_change > 0 else "↓"),
        "note_cover_s": s_note.get("cover_url", "").split("|")[0] if s_note else "",
        "note_title_s": s_note.get("title", "暂无数据") if s_note else "暂无数据",
        "views_s": s_note.get("views", 0) if s_note else 0,
        "likes_s": s_note.get("likes", 0) if s_note else 0,
        "comments_s": s_note.get("comments", 0) if s_note else 0,
        "saves_s": s_note.get("saves", 0) if s_note else 0,
        "attribution_s": "当前阅读 TOP1" if s_note else "暂无数据",
        "note_cover_a": a_note.get("cover_url", "").split("|")[0] if a_note else "",
        "note_title_a": a_note.get("title", "暂无数据") if a_note else "暂无数据",
        "views_a": a_note.get("views", 0) if a_note else 0,
        "likes_a": a_note.get("likes", 0) if a_note else 0,
        "comments_a": a_note.get("comments", 0) if a_note else 0,
        "saves_a": a_note.get("saves", 0) if a_note else 0,
        "attribution_a": "当前阅读 TOP2" if a_note else "暂无数据",
        "ai_insight_full": ai_insight,
        "action_title_1": actions[0]["title"],
        "action_desc_1": actions[0]["desc"],
        "action_title_2": actions[1]["title"],
        "action_desc_2": actions[1]["desc"],
        "action_title_3": actions[2]["title"],
        "action_desc_3": actions[2]["desc"],
    }


def _fmt_number(n):
    if n is None:
        return "0"
    n = int(n)
    if n >= 1000000:
        return f"{n / 1000000:.1f}M"
    if n >= 1000:
        return f"{n / 1000:.1f}K"
    return str(n)


def _fmt_pct(val):
    """格式化百分比：如果值小于1且大于0，认为是小数形式，乘以100"""
    if val is None:
        return "0"
    v = float(val)
    if 0 < v < 1:
        v = v * 100
    return f"{v:.1f}"


def _generate_ai_insight(recent_stats, this_week, last_week):
    """基于数据生成 AI 洞察摘要"""
    lines = []
    if recent_stats:
        lines.append(f"近 {recent_stats['weeks']} 周共发布 {recent_stats['note_count']} 篇笔记。")
        lines.append(f"平均点赞 {recent_stats['avg_likes']}，平均收藏 {recent_stats['avg_saves']}。")
        if recent_stats.get("avg_cover_click_rate"):
            lines.append(f"平均封面点击率 {_fmt_pct(recent_stats['avg_cover_click_rate'])}% 。")
    if this_week:
        lines.append(f"本周总曝光 {this_week.get('impressions', 0)}，总观看 {this_week.get('views', 0)}。")
    return "\n".join(lines) if lines else "暂无足够数据生成洞察。"


def _generate_action_items(recent_stats, recent_notes):
    """生成改进策略"""
    items = [
        {"title": "持续输出优质内容", "desc": "保持稳定更新频率，建议每周至少 3-4 篇，培养用户阅读习惯。"},
        {"title": "优化封面设计", "desc": "封面点击率直接影响流量入口，建议 A/B 测试不同风格的封面图。"},
        {"title": "加强互动引导", "desc": "在正文中增加 CTA（行动号召），引导用户点赞、收藏和评论。"},
    ]
    if recent_stats and recent_stats.get("note_count", 0) < 10:
        items[0]["title"] = "增加内容产出"
        items[0]["desc"] = "当前笔记数量较少，建议加大更新频率，积累更多数据样本。"
    if recent_notes:
        top = recent_notes[0]
        if top.get("saves", 0) > top.get("likes", 0):
            items[1]["title"] = "强化收藏价值"
            items[1]["desc"] = "收藏数高于点赞数，说明内容有实用价值，可在标题中突出「干货」「攻略」等关键词。"
    return items


def create_app(*, start_generation_worker=False) -> FastAPI:
    # API docs expose every route and schema; keep them off unless explicitly enabled for development.
    docs_enabled = os.environ.get("FUPAN_API_DOCS", "").strip().lower() in {"1", "true", "yes", "on"}
    app = FastAPI(
        title="复盘神器 API",
        version="2.0.0",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    from application_db import phase3_enabled
    from pilot_identity import ResourceNotFound
    from pilot_imports import ImportIssue
    @app.exception_handler(ResourceNotFound)
    async def missing_resource(request,exc):
        return JSONResponse(status_code=404,content={'detail':'资源不存在或无权访问'})
    @app.exception_handler(ImportIssue)
    async def import_issue(request,exc):
        return JSONResponse(status_code=exc.status,content={'code':exc.code,'detail':'预览或确认未完成，请检查提示后重试'})
    from pilot_materials import MaterialConflict, MaterialIntegrityError
    @app.exception_handler(MaterialConflict)
    async def material_conflict(request,exc):
        return JSONResponse(status_code=409,content={'detail':'材料版本已变化，请重新预览'})
    @app.exception_handler(MaterialIntegrityError)
    async def material_integrity(request,exc):
        return JSONResponse(status_code=409,content={'detail':'材料完整性校验未通过'})
    if phase3_enabled():
        from auth_api import install
        install(app,SERVER_BOOT_ID)
    app.add_exception_handler(ReportServiceError, handle_report_service_error)
    # 允许前端跨域
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(get_allowed_origins()),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_event_handler("startup", startup)
    app.include_router(build_local_report_router(verify_auth=verify_auth, local_service=local_report_service))
    app.include_router(build_report_router(
        verify_auth=verify_auth,
        service_provider=lambda: report_service,
    ))
    app.include_router(build_material_supplement_router(
        verify_auth=verify_auth,
        session_store=PREVIEW_SESSIONS,
    ))
    from generation_api import router as generation_router
    app.include_router(generation_router())
    if start_generation_worker and phase3_enabled():
        from generation_worker import GenerationWorker
        from application_db import current_target
        executor = GenerationWorker(current_target())
        app.state.generation_worker = executor
        app.add_event_handler("startup", executor.start)
        app.add_event_handler("shutdown", executor.stop)
    app.include_router(api_router)
    return app


app = create_app(start_generation_worker=True)


if __name__ == "__main__":
    from ai_config import load_local_ai_env
    import uvicorn

    load_local_ai_env()
    uvicorn.run(app, host=validate_runtime_security(APP_PASSWORD, DEFAULT_DEV_PASSWORD), port=8000)
