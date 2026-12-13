"""Safe preview and confirm workflow for supplementing existing note materials."""

import hashlib
import io
import json
import os
import re
import time
import uuid
from collections import Counter
from typing import List

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel

import database as db
import ocr_extract
from material_evidence import evaluate_material_evidence, parse_content_sections
from preview_session_store import (
    DEFAULT_COMPLETED_SESSION_TTL_SECONDS,
    DEFAULT_SESSION_TTL_SECONDS,
    PreviewSessionIssue,
)


SESSION_PROTOCOL = "material_supplement_v1"
SESSION_TTL_SECONDS = DEFAULT_SESSION_TTL_SECONDS
COMPLETED_SESSION_TTL_SECONDS = DEFAULT_COMPLETED_SESSION_TTL_SECONDS
MAX_MANUAL_BODY_CHARS = 200_000
MAX_TEXT_FILE_BYTES = 2 * 1024 * 1024
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
MAX_BODY_IMAGES = 20

ALLOWED_IMAGE_FORMATS = {
    "JPEG": {"extensions": {".jpg", ".jpeg"}, "mimes": {"image/jpeg"}},
    "PNG": {"extensions": {".png"}, "mimes": {"image/png"}},
    "WEBP": {"extensions": {".webp"}, "mimes": {"image/webp"}},
}
RESERVED_BODY_MARKERS = (
    "【页面描述】",
    "【页面正文】",
    "【话题标签】",
    "【封面 OCR】",
    "【正文图片 OCR】",
    "【图片 OCR 正文】",
    "【采集状态】",
)


class ManualBodyPreviewRequest(BaseModel):
    account_id: int
    note_id: int
    content: str

    class Config:
        extra = "forbid"


class MaterialConfirmRequest(BaseModel):
    preview_session_id: str
    preview_digest: str
    account_id: int
    note_id: int
    confirmed: bool

    class Config:
        extra = "forbid"


def _canonical_digest(value):
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _text_digest(value):
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


def _note_digest(note):
    return _canonical_digest({
        "id": note.get("id"),
        "account_id": note.get("account_id"),
        "title": note.get("title") or "",
        "publish_date": note.get("publish_date") or "",
        "publish_at": note.get("publish_at") or "",
        "content": note.get("content") or "",
        "cover_url": note.get("cover_url") or "",
        "content_type": note.get("content_type") or "",
    })


def _target_payload(note):
    return {
        "account_id": note["account_id"],
        "account_name": note.get("account_name") or "",
        "note_id": note["id"],
        "title": note.get("title") or "",
        "publish_date": note.get("publish_date") or "",
        "publish_at": note.get("publish_at") or "",
    }


def _require_target(account_id, note_id):
    if not isinstance(account_id, int) or isinstance(account_id, bool) or account_id <= 0:
        raise HTTPException(status_code=400, detail="account ID 格式无效")
    if not isinstance(note_id, int) or isinstance(note_id, bool) or note_id <= 0:
        raise HTTPException(status_code=400, detail="note ID 格式无效")
    note = db.get_note_by_id(note_id)
    if not note or note.get("account_id") != account_id:
        raise HTTPException(status_code=404, detail="目标笔记不存在或不属于当前账号")
    return note


def _content_excerpt(value, limit=180):
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _safe_filename(value):
    normalized = str(value or "").replace("\\", "/")
    return os.path.basename(normalized).strip()[:180]


def _safe_ocr_error(value):
    raw = str(value or "").strip()
    if not raw:
        return "识别失败"
    raw = re.sub(r"https?://\S+", "图片地址已隐藏", raw, flags=re.IGNORECASE)
    raw = re.sub(r"(?:/[^\s/:]+){2,}", "本地路径已隐藏", raw)
    if "超时" in raw:
        return "OCR 处理超时"
    if "无法读取" in raw or "无法解析" in raw:
        return "图片无法读取或解析"
    if "未识别" in raw or "无文字" in raw:
        return "图片未识别到文字"
    return raw[:120]


def _validate_manual_body(value):
    body = str(value or "").strip()
    if not body:
        raise HTTPException(status_code=400, detail="正文不能为空或只包含空白")
    if len(body) > MAX_MANUAL_BODY_CHARS:
        raise HTTPException(status_code=400, detail="正文过长，请拆分后重试")
    if any(marker in body for marker in RESERVED_BODY_MARKERS):
        parsed = parse_content_sections(body)
        if not evaluate_material_evidence({"content": body})["hasEffectiveBody"]:
            raise HTTPException(status_code=400, detail="标签、采集状态或占位内容不能作为有效正文")
        raise HTTPException(status_code=400, detail="手动正文不接收结构化分区，请改用结构化文本入口")
    if re.fullmatch(r"[\[【(（]?\s*(?:未执行|未识别|识别失败|OCR\s*失败|OCR\s*待处理|无)\s*[\]】)）]?", body, re.IGNORECASE):
        raise HTTPException(status_code=400, detail="占位内容不能作为有效正文")
    evidence = evaluate_material_evidence({"content": body})
    if not evidence["hasEffectiveBody"]:
        raise HTTPException(status_code=400, detail="标签、采集状态或占位内容不能作为有效正文")
    return body


def _manual_merged_content(existing, body):
    incoming = f"【页面描述】\n{body}"
    return db.merge_existing_and_incoming_content(existing or "", incoming)


def _structured_material_is_usable(content):
    parsed = parse_content_sections(content)
    evidence = evaluate_material_evidence({"content": content})
    return bool(
        evidence["hasEffectiveBody"]
        or parsed["bodyOcrState"] == "partial"
    )


def _public_structured_item(item):
    return {
        "row_number": item["row_number"],
        "title": item["title"],
        "publish_date": item["publish_date"],
        "matched_note_id": item.get("matched_note_id"),
        "current_excerpt": item.get("current_excerpt", ""),
        "new_excerpt": item.get("new_excerpt", ""),
        "planned_action": item["planned_action"],
        "action_reason": item["action_reason"],
        "warnings": item.get("warnings", []),
        "field_errors": item.get("field_errors", []),
        "confirmable": item["planned_action"] == "update",
    }


def _prepare_structured_items(account_id, text):
    parsed_items, _ = db.parse_notes_from_text(account_id, text, overwrite=False)
    prepared = []
    for parsed in parsed_items:
        action = parsed.get("planned_action", "error")
        matched_note_id = parsed.get("_matched_note_id")
        warnings = list(parsed.get("warnings") or [])
        field_errors = list(parsed.get("field_errors") or [])
        incoming_content = (parsed.get("_text_data") or {}).get("content", "")
        current_note = None
        merged_content = ""
        current_digest = ""
        current_excerpt = ""
        action_reason = ""

        if action == "insert":
            action = "review"
            warnings.append("材料补充页只允许更新已有笔记，未找到精确目标")
            action_reason = "未精确匹配已有笔记，禁止创建新笔记"
        elif action == "review":
            action_reason = "目标身份存在缺失或冲突，需要人工检查"
        elif action == "error":
            action_reason = "文件分区或字段格式不符合 P28B 契约"
        elif action == "skip":
            action_reason = "精确目标没有有效正文变化"
        elif action == "update":
            current_note = _require_target(account_id, matched_note_id)
            current_excerpt = _content_excerpt(current_note.get("content"))
            if not _structured_material_is_usable(incoming_content):
                action = "error"
                action_reason = "标签、采集状态或占位内容不能作为正文材料"
                field_errors.append({
                    "row_number": parsed.get("row_number"),
                    "field": "正文",
                    "raw_value": _content_excerpt(incoming_content, 80),
                    "reason": action_reason,
                })
            else:
                merged_content = db.merge_existing_and_incoming_content(
                    current_note.get("content") or "", incoming_content
                )
                if merged_content == (current_note.get("content") or ""):
                    action = "skip"
                    action_reason = "精确目标没有有效正文变化"
                else:
                    current_digest = _note_digest(current_note)
                    action_reason = "按 account ID 和内部 note ID 更新正文材料"
                    if (parsed.get("_text_data") or {}).get("cover_url"):
                        warnings.append("结构化文件中的图片地址仅用于解析，本入口不会写入封面字段")

        prepared.append({
            "row_number": parsed.get("row_number"),
            "title": parsed.get("title") or "",
            "publish_date": parsed.get("publish_date") or "",
            "matched_note_id": matched_note_id if action in {"update", "skip"} else None,
            "current_excerpt": current_excerpt,
            "new_excerpt": _content_excerpt(incoming_content),
            "planned_action": action,
            "action_reason": action_reason,
            "warnings": warnings,
            "field_errors": field_errors,
            "incoming_content": incoming_content,
            "incoming_digest": _text_digest(incoming_content),
            "merged_content": merged_content,
            "merged_digest": _text_digest(merged_content),
            "current_digest": current_digest,
        })
    return prepared


def _summarize_actions(items):
    counts = Counter(item["planned_action"] for item in items)
    return {
        "total_count": len(items),
        "update_count": counts["update"],
        "skip_count": counts["skip"],
        "review_count": counts["review"],
        "error_count": counts["error"],
    }


def _validate_text_file(file):
    raw = file.file.read(MAX_TEXT_FILE_BYTES + 1)
    if len(raw) > MAX_TEXT_FILE_BYTES:
        raise HTTPException(status_code=400, detail="结构化文本文件不能超过 2 MB")
    if not raw:
        raise HTTPException(status_code=400, detail="结构化文本文件为空")
    filename = _safe_filename(file.filename)
    if os.path.splitext(filename)[1].lower() != ".txt":
        raise HTTPException(status_code=400, detail="结构化文件只接受 .txt 格式")
    if file.content_type not in {"text/plain", "application/octet-stream", None, ""}:
        raise HTTPException(status_code=400, detail="结构化文件 MIME 类型无效")
    if b"\x00" in raw:
        raise HTTPException(status_code=400, detail="结构化文件包含无效二进制内容")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="结构化文件必须使用 UTF-8 编码") from exc
    return filename, raw, text


def _validate_image_file(file):
    raw = file.file.read(MAX_IMAGE_BYTES + 1)
    if len(raw) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="图片文件不能超过 10 MB")
    if not raw:
        raise HTTPException(status_code=400, detail="图片文件为空")
    filename = _safe_filename(file.filename)
    extension = os.path.splitext(filename)[1].lower()
    try:
        with Image.open(io.BytesIO(raw)) as image:
            actual_format = str(image.format or "").upper()
            width, height = image.size
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(status_code=400, detail="文件不是有效图片") from exc
    rules = ALLOWED_IMAGE_FORMATS.get(actual_format)
    if not rules:
        raise HTTPException(status_code=400, detail="只支持 JPG、PNG 和 WEBP 图片")
    if extension not in rules["extensions"]:
        raise HTTPException(status_code=400, detail="图片扩展名与实际格式不一致")
    if file.content_type not in rules["mimes"]:
        raise HTTPException(status_code=400, detail="图片 MIME 与实际格式不一致")
    if width <= 0 or height <= 0:
        raise HTTPException(status_code=400, detail="图片尺寸无效")
    if width * height > MAX_IMAGE_PIXELS:
        raise HTTPException(status_code=400, detail="图片像素尺寸过大")
    return {
        "filename": filename,
        "bytes": raw,
        "size": len(raw),
        "digest": hashlib.sha256(raw).hexdigest(),
        "actual_format": actual_format,
        "mime": next(iter(rules["mimes"])),
        "width": width,
        "height": height,
    }


def _replace_body_ocr_content(existing_content, successful_items, partial):
    parsed = parse_content_sections(existing_content)
    existing_ocr = parsed["bodyOcr"] if parsed["bodyOcrState"] in {"partial", "complete"} else ""
    slots = {}
    pattern = re.compile(r"【图片(\d+)】\s*\n([\s\S]*?)(?=\n\s*【图片\d+】|$)")
    for match in pattern.finditer(existing_ocr):
        slots[int(match.group(1))] = match.group(2).strip()
    unnumbered_existing = existing_ocr if existing_ocr and not slots else ""
    for item in successful_items:
        slots[item["image_number"]] = item["text"].strip()
    ocr_parts = []
    if unnumbered_existing:
        ocr_parts.append(unnumbered_existing)
    ocr_parts.extend(
        f"【图片{number}】\n{text}"
        for number, text in sorted(slots.items())
        if text
    )
    status_lines = [
        line for line in str(parsed["collectionStatus"] or "").splitlines()
        if line.strip() and not line.strip().startswith("正文图片 OCR:")
    ]
    status_lines.append("正文图片 OCR: 部分完成" if partial else "正文图片 OCR: 完整")
    page_description = parsed["pageDescription"]
    if not parsed["hasStructuredSections"] and parsed["legacyText"]:
        page_description = parsed["legacyText"]
    sections = [
        ("页面描述", page_description),
        ("话题标签", parsed["hashtags"]),
        ("封面 OCR", parsed["coverOcr"]),
        ("正文图片 OCR", "\n\n".join(ocr_parts)),
        ("采集状态", "\n".join(status_lines)),
    ]
    return "\n\n".join(f"【{name}】\n{value}" for name, value in sections)


def _session_contract(session):
    base = {
        "protocol": session["protocol"],
        "operation": session["operation"],
        "account_id": session["account_id"],
        "note_id": session["note_id"],
        "current_digest": session.get("current_digest", ""),
        "planned_action": session["planned_action"],
    }
    if session["operation"] == "manual_body":
        base.update({
            "input_digest": session["input_digest"],
            "merged_digest": session["merged_digest"],
        })
    elif session["operation"] == "structured_text":
        base.update({
            "file_digest": session["file_digest"],
            "source_text_digest": session["source_text_digest"],
            "items": [
                {
                    "row_number": item["row_number"],
                    "title": item["title"],
                    "publish_date": item["publish_date"],
                    "matched_note_id": item.get("matched_note_id"),
                    "planned_action": item["planned_action"],
                    "incoming_digest": item["incoming_digest"],
                    "merged_digest": item["merged_digest"],
                    "current_digest": item["current_digest"],
                }
                for item in session["items"]
            ],
        })
    elif session["operation"] == "body_image_ocr":
        base.update({
            "file_digests": session["file_digests"],
            "ocr_items": [
                {
                    "image_number": item["image_number"],
                    "role": item["role"],
                    "status": item["status"],
                    "text_digest": _text_digest(item.get("text", "")),
                }
                for item in session["ocr_items"]
            ],
            "merged_digest": session["merged_digest"],
        })
    return base


def _now():
    return time.time()


def _cleanup_sessions(session_store, now=None):
    session_store.cleanup(_now() if now is None else now)


def _new_session(session_store, session):
    now = _now()
    _cleanup_sessions(session_store, now)
    session.update({
        "protocol": SESSION_PROTOCOL,
        "completed": False,
        "receipt": None,
    })
    session["preview_digest"] = _canonical_digest(_session_contract(session))
    from application_db import phase3_enabled
    if phase3_enabled():
        from application_materials import save_preview
        return save_preview(session)
    session_id = session_store.create(
        SESSION_PROTOCOL,
        session,
        ttl_seconds=SESSION_TTL_SECONDS,
        now=now,
    )
    return session_id, session["preview_digest"]


def _validate_session(session, request):
    if session.get("note_id") != request.note_id:
        raise HTTPException(status_code=400, detail="预览与当前账号或笔记不匹配，请重新生成预览")
    if session.get("preview_digest") != request.preview_digest:
        raise HTTPException(status_code=400, detail="预览内容校验失败，请重新生成预览")
    current_contract_digest = _canonical_digest(_session_contract(session))
    if current_contract_digest != session.get("preview_digest"):
        raise HTTPException(status_code=400, detail="预览内容校验失败，请重新生成预览")
    return session


def _single_content_update(session, merged_content):
    note = _require_target(session["account_id"], session["note_id"])
    if _note_digest(note) != session["current_digest"]:
        raise HTTPException(status_code=409, detail="目标材料已变化，请重新生成预览")
    conn = db.get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute(
            "SELECT * FROM notes WHERE id = ? AND account_id = ?",
            (session["note_id"], session["account_id"]),
        ).fetchone()
        if not current or _note_digest(dict(current)) != session["current_digest"]:
            conn.rollback()
            raise HTTPException(status_code=409, detail="目标材料已变化，请重新生成预览")
        cursor = conn.execute(
            "UPDATE notes SET content = ? WHERE id = ? AND account_id = ?",
            (merged_content, session["note_id"], session["account_id"]),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            raise HTTPException(status_code=409, detail="目标笔记在确认阶段不可用")
        conn.commit()
    finally:
        conn.close()


def _confirm_structured(session):
    if _text_digest(session["source_text"]) != session["source_text_digest"]:
        raise HTTPException(status_code=400, detail="结构化文件摘要校验失败")
    reparsed = _prepare_structured_items(session["account_id"], session["source_text"])
    probe = dict(session)
    probe["items"] = reparsed
    if _canonical_digest(_session_contract(probe)) != session["preview_digest"]:
        raise HTTPException(status_code=409, detail="结构化文件目标或当前材料已变化，请重新预览")
    updates = [item for item in session["items"] if item["planned_action"] == "update"]
    if not updates:
        raise HTTPException(status_code=400, detail="当前预览没有可确认的更新")
    conn = db.get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        for item in updates:
            current = conn.execute(
                "SELECT * FROM notes WHERE id = ? AND account_id = ?",
                (item["matched_note_id"], session["account_id"]),
            ).fetchone()
            if not current or _note_digest(dict(current)) != item["current_digest"]:
                conn.rollback()
                raise HTTPException(status_code=409, detail="批量目标材料已变化，请重新生成预览")
            cursor = conn.execute(
                "UPDATE notes SET content = ? WHERE id = ? AND account_id = ?",
                (item["merged_content"], item["matched_note_id"], session["account_id"]),
            )
            if cursor.rowcount != 1:
                conn.rollback()
                raise HTTPException(status_code=409, detail="批量目标在确认阶段不可用")
        conn.commit()
    finally:
        conn.close()
    return [item["matched_note_id"] for item in updates]


def _receipt_for(session, updated_note_ids):
    evidence_by_note = []
    for note_id in updated_note_ids:
        note = _require_target(session["account_id"], note_id)
        evidence_by_note.append({
            "note_id": note_id,
            "material_evidence": evaluate_material_evidence(note),
        })
    anchor = next(
        (item["material_evidence"] for item in evidence_by_note if item["note_id"] == session["note_id"]),
        evidence_by_note[0]["material_evidence"] if evidence_by_note else {},
    )
    return {
        "ok": True,
        "receipt_id": str(uuid.uuid4()),
        "operation": session["operation"],
        "updated_note_ids": updated_note_ids,
        "material_evidence": anchor,
        "material_evidence_by_note": evidence_by_note,
        "source_persistence": {
            "preview_source_confirmed": True,
            "source_metadata_persisted": False,
            "ocr_text_persisted": session["operation"] == "body_image_ocr",
            "image_files_persisted": False,
        },
        "idempotent": False,
    }


def build_material_supplement_router(verify_auth, session_store):
    router = APIRouter(prefix="/api/materials", tags=["materials"])

    @router.get("/target")
    def get_target(account_id: int, note_id: int, auth: str = Depends(verify_auth)):
        note = _require_target(account_id, note_id)
        return {
            "target": _target_payload(note),
            "note": {
                "content": note.get("content") or "",
                "cover_url": note.get("cover_url") or "",
                "content_type": note.get("content_type") or "",
            },
            "material_evidence": evaluate_material_evidence(note),
            "material_digest": _note_digest(note),
        }

    @router.post("/manual/preview")
    def manual_preview(body: ManualBodyPreviewRequest, auth: str = Depends(verify_auth)):
        _cleanup_sessions(session_store)
        note = _require_target(body.account_id, body.note_id)
        content = _validate_manual_body(body.content)
        merged = _manual_merged_content(note.get("content") or "", content)
        planned_action = "skip" if merged == (note.get("content") or "") else "update"
        session = {
            "operation": "manual_body",
            "account_id": body.account_id,
            "note_id": body.note_id,
            "current_digest": _note_digest(note),
            "planned_action": planned_action,
            "raw_content": content,
            "input_digest": _text_digest(content),
            "merged_content": merged,
            "merged_digest": _text_digest(merged),
        }
        session_id, preview_digest = _new_session(session_store, session)
        current_evidence = evaluate_material_evidence(note)
        predicted_evidence = evaluate_material_evidence({**note, "content": merged})
        warnings = []
        if current_evidence["hasEffectiveBody"] and planned_action == "update":
            warnings.append("当前已有可靠正文，确认后将替换页面正文分区")
        return {
            "preview_session_id": session_id,
            "preview_digest": preview_digest,
            "expires_in_seconds": SESSION_TTL_SECONDS,
            "operation": "manual_body",
            "target": _target_payload(note),
            "planned_action": planned_action,
            "confirmable": planned_action == "update",
            "current_excerpt": _content_excerpt(note.get("content")),
            "new_excerpt": _content_excerpt(content),
            "current_material_digest": session["current_digest"],
            "new_material_digest": session["merged_digest"],
            "current_material_evidence": current_evidence,
            "predicted_material_evidence": predicted_evidence,
            "warnings": warnings,
            "source": {"preview": "manual_input", "persisted": False},
        }

    @router.post("/structured/preview")
    def structured_preview(
        account_id: int = Form(...),
        note_id: int = Form(...),
        file: UploadFile = File(...),
        auth: str = Depends(verify_auth),
    ):
        _cleanup_sessions(session_store)
        anchor_note = _require_target(account_id, note_id)
        filename, raw, text = _validate_text_file(file)
        items = _prepare_structured_items(account_id, text)
        if not items:
            raise HTTPException(status_code=400, detail="结构化文件没有可预览的笔记分区")
        summary = _summarize_actions(items)
        session = {
            "operation": "structured_text",
            "account_id": account_id,
            "note_id": note_id,
            "current_digest": _note_digest(anchor_note),
            "planned_action": "update" if summary["update_count"] else "review",
            "source_text": text,
            "file_digest": hashlib.sha256(raw).hexdigest(),
            "source_text_digest": _text_digest(text),
            "file_name": filename,
            "items": items,
        }
        session_id, preview_digest = _new_session(session_store, session)
        return {
            "preview_session_id": session_id,
            "preview_digest": preview_digest,
            "expires_in_seconds": SESSION_TTL_SECONDS,
            "operation": "structured_text",
            "target": _target_payload(anchor_note),
            "planned_action": session["planned_action"],
            "confirmable": summary["update_count"] > 0,
            "file": {"name": filename, "size": len(raw), "digest": session["file_digest"]},
            "summary": summary,
            "items": [_public_structured_item(item) for item in items],
            "source": {"preview": "structured_text_file", "persisted": False},
        }

    @router.post("/cover/preview")
    def cover_preview(
        account_id: int = Form(...),
        note_id: int = Form(...),
        file: UploadFile = File(...),
        auth: str = Depends(verify_auth),
    ):
        note = _require_target(account_id, note_id)
        image = _validate_image_file(file)
        return {
            "operation": "cover_file_validation",
            "target": _target_payload(note),
            "source": {"preview": "manual_upload", "persisted": False},
            "file_name": image["filename"],
            "file_size": image["size"],
            "file_digest": image["digest"],
            "actual_format": image["actual_format"],
            "mime": image["mime"],
            "width": image["width"],
            "height": image["height"],
            "schema_blocked": True,
            "confirmable": False,
            "block_reason": "当前 schema 缺少受治理的本地文件标识、来源和图片角色字段，文件只完成本次会话安全校验与本地预览",
            "material_evidence": evaluate_material_evidence(note),
        }

    @router.post("/body-images/ocr-preview")
    def body_image_ocr_preview(
        account_id: int = Form(...),
        note_id: int = Form(...),
        files: List[UploadFile] = File(...),
        auth: str = Depends(verify_auth),
    ):
        _cleanup_sessions(session_store)
        note = _require_target(account_id, note_id)
        if not files:
            raise HTTPException(status_code=400, detail="至少选择一张正文图片")
        if len(files) > MAX_BODY_IMAGES:
            raise HTTPException(status_code=400, detail=f"每次最多处理 {MAX_BODY_IMAGES} 张正文图片")
        ocr_items = []
        file_digests = []
        for index, upload in enumerate(files, start=1):
            base = {
                "account_id": account_id,
                "note_id": note_id,
                "image_number": index,
                "role": "body_image",
                "filename": _safe_filename(upload.filename or f"image-{index}"),
                "status": "failed",
                "text": "",
                "text_excerpt": "",
                "error": "",
            }
            try:
                image = _validate_image_file(upload)
                file_digests.append(image["digest"])
                texts, error = ocr_extract.extract_text_from_image(image["bytes"])
                text = "\n".join(texts or []).strip()
                if error:
                    base["error"] = _safe_ocr_error(error)
                elif not text:
                    base["status"] = "skipped"
                    base["error"] = "图片未识别到文字"
                else:
                    base["status"] = "success"
                    base["text"] = text
                    base["text_excerpt"] = _content_excerpt(text, 120)
            except HTTPException as exc:
                base["error"] = _safe_ocr_error(exc.detail)
                file_digests.append("")
            ocr_items.append(base)
        successful = [item for item in ocr_items if item["status"] == "success"]
        failed_count = len(ocr_items) - len(successful)
        partial = bool(successful and failed_count)
        merged = _replace_body_ocr_content(note.get("content") or "", successful, partial) if successful else (note.get("content") or "")
        session = {
            "operation": "body_image_ocr",
            "account_id": account_id,
            "note_id": note_id,
            "current_digest": _note_digest(note),
            "planned_action": "update" if successful and merged != (note.get("content") or "") else "review",
            "file_digests": file_digests,
            "ocr_items": ocr_items,
            "merged_content": merged,
            "merged_digest": _text_digest(merged),
        }
        session_id, preview_digest = _new_session(session_store, session)
        return {
            "preview_session_id": session_id,
            "preview_digest": preview_digest,
            "expires_in_seconds": SESSION_TTL_SECONDS,
            "operation": "body_image_ocr",
            "target": _target_payload(note),
            "planned_action": session["planned_action"],
            "confirmable": session["planned_action"] == "update",
            "partial_success": partial,
            "summary": {
                "total": len(ocr_items),
                "success": len(successful),
                "skipped": sum(item["status"] == "skipped" for item in ocr_items),
                "failed": sum(item["status"] == "failed" for item in ocr_items),
            },
            "ocr_items": [
                {key: value for key, value in item.items() if key != "text"}
                for item in ocr_items
            ],
            "current_material_evidence": evaluate_material_evidence(note),
            "predicted_material_evidence": evaluate_material_evidence({**note, "content": merged}),
            "source": {
                "preview": "local_body_image_upload",
                "persisted": False,
                "ocr_text_persisted_after_confirm": True,
                "per_image_status_persisted": False,
            },
        }

    @router.post("/confirm")
    def confirm_materials(body: MaterialConfirmRequest, auth: str = Depends(verify_auth)):
        from application_db import phase3_enabled
        if phase3_enabled():
            from application_materials import confirm
            return confirm(body)
        if not body.confirmed:
            raise HTTPException(status_code=400, detail="请先确认当前预览")
        try:
            with session_store.consume(
                body.preview_session_id,
                expected_protocols={SESSION_PROTOCOL},
                account_id=body.account_id,
                now_provider=_now,
            ) as session:
                _validate_session(session, body)
                if session.get("planned_action") != "update":
                    raise HTTPException(status_code=400, detail="当前预览没有可确认的写入动作")
                if session["operation"] == "manual_body":
                    if _text_digest(session["raw_content"]) != session["input_digest"]:
                        raise HTTPException(status_code=400, detail="手动正文摘要校验失败")
                    expected = _manual_merged_content(
                        _require_target(session["account_id"], session["note_id"]).get("content") or "",
                        session["raw_content"],
                    )
                    if _text_digest(expected) != session["merged_digest"]:
                        raise HTTPException(status_code=409, detail="当前正文已变化，请重新生成预览")
                    _single_content_update(session, session["merged_content"])
                    updated_note_ids = [session["note_id"]]
                elif session["operation"] == "structured_text":
                    updated_note_ids = _confirm_structured(session)
                elif session["operation"] == "body_image_ocr":
                    _single_content_update(session, session["merged_content"])
                    updated_note_ids = [session["note_id"]]
                else:
                    raise HTTPException(status_code=400, detail="预览会话操作类型无效")
                receipt = _receipt_for(session, updated_note_ids)
                session["receipt"] = receipt
                return receipt
        except PreviewSessionIssue as exc:
            if exc.state == "consumed" and exc.receipt:
                if exc.terminal.get("note_id") != body.note_id:
                    raise HTTPException(
                        status_code=400,
                        detail="预览与当前账号或笔记不匹配，请重新生成预览",
                    ) from exc
                if exc.terminal.get("preview_digest") != body.preview_digest:
                    raise HTTPException(
                        status_code=400,
                        detail="预览内容校验失败，请重新生成预览",
                    ) from exc
                receipt = dict(exc.receipt)
                receipt["idempotent"] = True
                return receipt
            raise HTTPException(status_code=400, detail=exc.detail) from exc

    return router
