#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
复盘神器 · 笔记深度分析模块
"""

import base64
import copy
import json
import os
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean

import settings
from ai_goals import find_terms, format_goal_contract
from ai_output_trust import (
    TRUST_RULES_VERSION,
    build_evidence_bundle,
    classify_ai_error,
    render_trust_prompt_rules,
    validate_claims,
)
from material_evidence import evaluate_material_evidence, parse_content_sections
from safe_image_fetch import SafeImageError, fetch_image

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

try:
    from ai_router import run_ai_task
except Exception:
    run_ai_task = None
OUTPUT_DIR = os.path.join(BASE_DIR, "深度分析")

VISION_MODEL = "moonshot-v1-32k-vision-preview"


def _conn():
    # Formal mode returns the workspace-scoped reader; legacy mode is unchanged.
    import database
    conn = database.get_connection()
    conn.row_factory = sqlite3.Row
    return conn


def list_notes_for_account(account_id):
    if not Path(settings.DB_PATH).exists():
        return []
    conn = _conn()
    rows = conn.execute("""
        SELECT id, title, publish_date, content_type,
               impressions, views, cover_click_rate,
               likes, comments, saves, new_followers, shares,
               avg_view_duration, content, cover_url
        FROM notes
        WHERE account_id = ? AND COALESCE(is_hidden, 0) = 0
        ORDER BY publish_date DESC, id DESC
    """, (account_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _fmt_pct(val):
    """格式化百分比：如果值小于1且大于0，认为是小数形式，乘以100"""
    if val is None:
        return "未导入"
    v = float(val)
    if 0 < v < 1:
        v = v * 100
    return f"{v:.1f}"


METRIC_LABELS = {
    "impressions": "曝光",
    "views": "阅读",
    "cover_click_rate": "封面点击率",
    "likes": "点赞",
    "comments": "评论",
    "saves": "收藏",
    "new_followers": "涨粉",
    "shares": "分享",
    "avg_view_duration": "人均观看时长",
}

RECENT_METRIC_LABELS = {
    "avg_likes": "近 4 周平均点赞",
    "avg_saves": "近 4 周平均收藏",
    "avg_comments": "近 4 周平均评论",
    "avg_views": "近 4 周平均阅读",
    "avg_cover_click_rate": "近 4 周平均封面点击率",
    "avg_new_followers": "近 4 周平均涨粉",
}

CORE_METRIC_FIELDS = ("impressions", "views", "likes", "comments", "saves")
INTERACTION_FIELDS = ("likes", "comments", "saves", "shares")


def _is_missing_value(value):
    if value is None:
        return True
    if isinstance(value, str):
        raw = value.strip()
        if raw == "" or raw.lower() == "nan":
            return True
    return False


def _to_number_or_none(value):
    if _is_missing_value(value):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num:
        return None
    return num


def _has_value(mapping, key):
    return _to_number_or_none(mapping.get(key)) is not None


def _fmt_metric_for_prompt(value, *, percent=False, unit=""):
    num = _to_number_or_none(value)
    if num is None:
        return "未导入"
    if percent:
        return f"{_fmt_pct(num)}%"
    if float(num).is_integer():
        return f"{int(num)}{unit}"
    return f"{round(num, 2)}{unit}"


def _text_present(value):
    return bool(value and str(value).strip())


def _build_diagnosis_context(note_row, recent_stats, note_text, image_count, source_evidence=None):
    has_title = _text_present(note_row.get("title"))
    material_note = dict(note_row or {})
    authoritative_content = (
        str(note_text)
        if note_text is not None
        else str(material_note.get("content") or "")
    )
    material_note["content"] = authoritative_content
    resolved_source_evidence = source_evidence
    if not isinstance(resolved_source_evidence, dict):
        resolved_source_evidence = (
            material_note.get("material_source_evidence")
            or material_note.get("sourceEvidence")
            or {}
        )

    parsed_content = parse_content_sections(authoritative_content)
    note_id = str(
        material_note.get("id")
        or material_note.get("note_id")
        or "__current_note__"
    )
    account_id = str(
        material_note.get("account_id")
        or material_note.get("accountId")
        or "__current_account__"
    )
    raw_evidence_note = dict(material_note)
    raw_evidence_note.update({
        "noteId": note_id,
        "accountId": account_id,
        "content": authoritative_content,
        "sourceEvidence": resolved_source_evidence,
    })
    known_numbers = [
        material_note.get(field)
        for field in METRIC_LABELS
        if _to_number_or_none(material_note.get(field)) is not None
    ]
    known_numbers.extend(
        value
        for value in (recent_stats or {}).values()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    )
    known_numbers.extend([
        len(str(material_note.get("title") or "").strip()),
        len(parsed_content["effectiveBodyText"]),
    ])
    evidence_bundle = build_evidence_bundle(
        [raw_evidence_note],
        known_numbers=known_numbers,
    )
    material_evidence = evidence_bundle["notes"][0]["materialEvidence"]
    has_body = material_evidence["hasEffectiveBody"]
    has_cover = material_evidence["hasReliableCover"]
    present_core = [field for field in CORE_METRIC_FIELDS if _has_value(note_row, field)]
    present_interactions = [field for field in INTERACTION_FIELDS if _has_value(note_row, field)]
    has_traffic = _has_value(note_row, "impressions") and _has_value(note_row, "views")
    has_interactions = len(present_interactions) >= 3

    available_basis = []
    missing_basis = []
    if has_title:
        available_basis.append("标题")
    else:
        missing_basis.append("标题")
    if has_body:
        available_basis.append("正文")
    else:
        missing_basis.append("正文")
    if has_cover:
        available_basis.append("封面")
    else:
        missing_basis.append("可靠封面")
        if material_evidence["coverState"] == "candidate":
            available_basis.append("图片候选")

    for field, label in METRIC_LABELS.items():
        if _has_value(note_row, field):
            available_basis.append(label)
        else:
            missing_basis.append(label)

    recent_available = []
    for field, label in RECENT_METRIC_LABELS.items():
        if recent_stats and _has_value(recent_stats, field):
            recent_available.append(label)
    if recent_available:
        available_basis.append("近 4 周均值")
    else:
        missing_basis.append("近 4 周均值")

    forbidden_claims = []
    if not has_body:
        forbidden_claims.append("禁止评价正文结构、开头、段落、信息密度、正文承接链路")
    if not has_cover:
        forbidden_claims.append("禁止评价封面视觉、颜色、排版、图片吸引力")
    if not has_traffic:
        forbidden_claims.append("禁止判断点击转化和流量入口效率")
    if not has_interactions:
        forbidden_claims.append("禁止判断内容共鸣和互动转化")
    if not recent_stats or int(recent_stats.get("note_count") or 0) < 3:
        forbidden_claims.append("样本量不足，所有结论必须降低确定性")

    if has_title and has_body and has_cover and len(present_core) >= 4:
        diagnosis_mode = "完整诊断"
    elif has_title and len(present_core) >= 2 and (has_body or has_cover):
        diagnosis_mode = "参考诊断"
    elif has_title or len(present_core) >= 1:
        diagnosis_mode = "轻量诊断"
    else:
        diagnosis_mode = "不建议强诊断"

    return {
        "diagnosis_mode": diagnosis_mode,
        "has_title": has_title,
        "has_body": has_body,
        "has_cover": has_cover,
        "has_traffic": has_traffic,
        "has_interactions": has_interactions,
        "available_basis": available_basis,
        "missing_basis": missing_basis,
        "forbidden_claims": forbidden_claims,
        "evidence_summary": {
            "available_basis": available_basis,
            "missing_basis": missing_basis,
            "forbidden_claims": forbidden_claims,
        },
        "material_evidence": material_evidence,
        "evidence_bundle": evidence_bundle,
        "known_numbers": known_numbers,
        "metric_values": {
            field: _to_number_or_none(material_note.get(field))
            for field in METRIC_LABELS
        },
        "recent_stats": dict(recent_stats or {}),
        "title_text": str(material_note.get("title") or ""),
        "publish_date": str(material_note.get("publish_date") or ""),
        "note_id": note_id,
        "account_id": account_id,
        "reliable_partitions": {
            "effectiveBodyText": (
                parsed_content["effectiveBodyText"]
                if material_evidence["allowedCapabilities"]["bodyTheme"]
                else ""
            ),
            "coverText": (
                parsed_content["coverOcr"]
                if material_evidence["allowedCapabilities"]["coverVisual"]
                else ""
            ),
            "bodyImageOcrText": (
                parsed_content["bodyOcr"]
                if material_evidence["allowedCapabilities"]["imageText"]
                else ""
            ),
        },
    }


def _parse_date(value):
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _get_account_recent_stats(account_id, weeks=4):
    if not Path(settings.DB_PATH).exists():
        return {}
    conn = _conn()
    anchor_row = conn.execute("""
        SELECT MAX(publish_date) AS max_date
        FROM notes
        WHERE account_id = ?
          AND COALESCE(is_hidden, 0) = 0
          AND publish_date IS NOT NULL
          AND publish_date != ''
    """, (account_id,)).fetchone()
    anchor = _parse_date(anchor_row["max_date"] if anchor_row else None)
    if not anchor:
        conn.close()
        return {}
    cutoff = (anchor - timedelta(days=max(int(weeks or 1), 1) * 7 - 1)).strftime("%Y-%m-%d")
    end_date = anchor.strftime("%Y-%m-%d")
    rows = conn.execute("""
        SELECT title, publish_date, likes, saves, comments, views, impressions,
               cover_click_rate, new_followers
        FROM notes
        WHERE account_id = ? AND COALESCE(is_hidden, 0) = 0
          AND publish_date >= ?
          AND publish_date <= ?
    """, (account_id, cutoff, end_date)).fetchall()
    conn.close()

    if not rows:
        return {}

    items = [dict(r) for r in rows]

    def _avg(key):
        vals = [_to_number_or_none(it.get(key)) for it in items]
        vals = [v for v in vals if v is not None]
        return round(mean(vals), 1) if vals else None

    def _sort_metric(item, key):
        value = _to_number_or_none(item.get(key))
        return value if value is not None else 0

    sorted_items = sorted(
        items,
        key=lambda x: _sort_metric(x, "likes") + _sort_metric(x, "saves") * 2,
        reverse=True,
    )
    top3 = [
        {
            "title": it["title"],
            "likes": it.get("likes"),
            "saves": it.get("saves"),
            "comments": it.get("comments"),
        }
        for it in sorted_items[:3]
    ]

    return {
        "weeks": weeks,
        "start_date": cutoff,
        "end_date": end_date,
        "date_anchor": end_date,
        "note_count": len(items),
        "avg_likes": _avg("likes"),
        "avg_saves": _avg("saves"),
        "avg_comments": _avg("comments"),
        "avg_views": _avg("views"),
        "avg_cover_click_rate": _avg("cover_click_rate"),
        "avg_new_followers": _avg("new_followers"),
        "top3": top3,
    }


def _get_account_name(account_id):
    if not Path(settings.DB_PATH).exists():
        return ""
    conn = _conn()
    row = conn.execute("SELECT name FROM accounts WHERE id = ?", (account_id,)).fetchone()
    conn.close()
    return row["name"] if row else ""


def _load_ai_config():
    """Legacy hook kept for callers while direct config reads stay disabled."""

    return None


def _find_account_style(config, account_name):
    if not config or not account_name:
        return ""
    for acc in config.get("accounts", []):
        if acc.get("name") == account_name:
            return acc.get("style", "")
    return ""


def _image_to_data_url(img_bytes, filename="image.jpg"):
    ext = os.path.splitext(filename)[1].lower().lstrip(".") or "jpeg"
    if ext == "jpg":
        ext = "jpeg"
    b64 = base64.b64encode(img_bytes).decode("ascii")
    return f"data:image/{ext};base64,{b64}"


def _download_images_from_urls(urls, max_count=5):
    result = []
    for i, url in enumerate(urls[:max_count]):
        if not url:
            continue
        try:
            data, meta = fetch_image(url)
            ext = {"image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}.get(meta["content_type"], ".jpg")
            result.append({"name": f"cover{i+1}{ext}", "bytes": data})
        except SafeImageError:
            continue
    return result


def validate_note_cover_urls(account_id, note_id):
    notes = list_notes_for_account(account_id)
    note = next((item for item in notes if item.get("id") == note_id), None)
    if not note:
        return None
    for url in (note.get("cover_url") or "").split("|"):
        if not url.strip():
            continue
        try:
            from safe_image_fetch import validate_url
            validate_url(url.strip())
        except SafeImageError as exc:
            return exc.public_message
    return None


def _build_prompt(
    note_row,
    recent_stats,
    account_name,
    account_style,
    diagnosis_context,
):
    """Build the prompt from the already computed diagnosis context."""

    material = diagnosis_context["material_evidence"]
    partitions = diagnosis_context["reliable_partitions"]
    evidence_payload = {
        "trustRulesVersion": TRUST_RULES_VERSION,
        "noteId": diagnosis_context["note_id"],
        "accountId": diagnosis_context["account_id"],
        "accountName": account_name or "",
        "title": str(note_row.get("title") or ""),
        "publishDate": str(note_row.get("publish_date") or ""),
        "contentType": str(note_row.get("content_type") or ""),
        "metrics": {
            field: _to_number_or_none(note_row.get(field))
            for field in METRIC_LABELS
        },
        "recentStats": {
            key: value
            for key, value in (recent_stats or {}).items()
            if key != "top3"
        },
        "diagnosisMode": diagnosis_context["diagnosis_mode"],
        "materialEvidence": material,
        "allowedCapabilities": material["allowedCapabilities"],
        "blockedCapabilities": material["blockedCapabilities"],
        "missingMaterials": material["missingMaterials"],
        "effectiveBodyText": partitions["effectiveBodyText"],
        "reliableCoverText": partitions["coverText"],
        "reliableBodyImageOcrText": partitions["bodyImageOcrText"],
    }
    if account_style:
        evidence_payload["accountStyle"] = account_style

    output_example = {
        "trustRulesVersion": TRUST_RULES_VERSION,
        "diagnosis_mode": diagnosis_context["diagnosis_mode"],
        "claims": [
            {
                "claimId": "claim-1",
                "claimType": "fact",
                "text": "标题文本已读取",
                "capability": "titleTextObservation",
                "accountId": diagnosis_context["account_id"],
                "noteIds": [diagnosis_context["note_id"]],
                "evidenceQuote": None,
            }
        ],
        "limitations": ["列出材料、数据或样本限制"],
    }

    lines = [
        "你是小红书单篇笔记诊断系统，只能在正式证据边界内输出结论。",
        "",
        "【内置 goal】",
        format_goal_contract("note_deep_diagnosis"),
        "",
        render_trust_prompt_rules(),
        "",
        "【当前单篇正式证据】",
        json.dumps(evidence_payload, ensure_ascii=False, indent=2),
        "",
        "【当前链路补充约束】",
        "1. 当前证据对象已经由后端构建，禁止自行重算材料等级。",
        "2. M0 只允许 dataFacts 和 titleTextObservation。",
        "3. M1、M2、M3、M4 逐项服从 allowedCapabilities，禁止按等级名称自行扩大能力。",
        "4. effectiveBodyText、reliableCoverText、reliableBodyImageOcrText 为空时，禁止猜测对应内容。",
        "5. claims 每项只能包含 claimId、claimType、text、capability、accountId、noteIds、evidenceQuote。",
        "6. 文本材料 fact 和 inference 必须用 evidenceQuote 逐字引用当前笔记可靠原文；数据事实和 verification 填 null。",
        "7. 数据 fact 每条只写一个指标和值。文本 fact 和 inference 只使用共享规则中的固定引用模板，禁止追加其他分析维度。",
        "8. limitations 必须明确写出材料、数据或样本限制，至少一项；后端会按正式证据重新生成最终限制。",
        "",
        "【严格 JSON 输出结构】",
        json.dumps(output_example, ensure_ascii=False, indent=2),
        "",
        "只返回一个完整 JSON 对象。禁止前言、后缀、代码块和额外顶层字段。",
    ]
    return "\n".join(lines)


def _dimension_text(item):
    parts = []
    if isinstance(item, dict):
        for key in ("label", "grade", "data_points", "content_points", "action_points", "examples"):
            value = item.get(key)
            if isinstance(value, list):
                parts.extend(str(v) for v in value)
            else:
                parts.append(str(value or ""))
    return " ".join(parts)


def _validate_note_structured(structured, diagnosis_context):
    if not isinstance(structured, dict):
        return ["structured 类型错误"]

    if isinstance(diagnosis_context, dict):
        context = diagnosis_context
    else:
        context = {"has_body": bool(diagnosis_context), "has_cover": True, "has_traffic": True, "has_interactions": True}

    errors = []
    overall = structured.get("overall")
    if not isinstance(overall, dict):
        errors.append("overall 缺失")
    else:
        for key in ("grade", "label", "summary"):
            if not str(overall.get(key, "")).strip():
                errors.append(f"overall.{key} 为空")

    dimensions = structured.get("dimensions")
    if not isinstance(dimensions, list):
        errors.append("dimensions 缺失")
        dimensions = []

    expected_keys = ["topic", "title", "cover", "structure"]
    by_key = {str(item.get("key", "")): item for item in dimensions if isinstance(item, dict)}
    missing = [key for key in expected_keys if key not in by_key]
    if missing:
        errors.append("dimensions 缺少：" + "、".join(missing))

    valid_grades = {"A", "B", "C", "D", "待补", "待验证"}
    for key in expected_keys:
        item = by_key.get(key)
        if not item:
            continue
        grade = str(item.get("grade", "")).strip()
        if grade not in valid_grades:
            errors.append(f"{key}.grade 不合法")
        for list_key in ("data_points", "content_points", "action_points"):
            value = item.get(list_key)
            if not isinstance(value, list) or not value:
                errors.append(f"{key}.{list_key} 为空")

    if not context.get("has_body", True):
        structure = by_key.get("structure") or {}
        if structure.get("grade") != "待补":
            errors.append("缺正文时 structure.grade 必须为待补")
        structure_text = _dimension_text(structure)
        if not any(term in structure_text for term in ("待补", "无法判断", "需补充正文", "正文待补")):
            errors.append("缺正文时 structure 必须明确无法判断")
        body_overreach_terms = ("结构松散", "开头弱", "承接差", "信息密度低", "转化链路差", "段落混乱", "CTA弱")
        hits = find_terms(structure_text, body_overreach_terms)
        if hits:
            errors.append("缺正文时越界评价正文：" + "、".join(hits))

    if not context.get("has_cover", True):
        cover = by_key.get("cover") or {}
        cover_text = _dimension_text(cover)
        cover_overreach_terms = ("颜色", "排版", "图片吸引力", "主体不突出", "对比度", "视觉风格", "视觉冲击", "封面辨识度高", "信息过载")
        hits = find_terms(cover_text, cover_overreach_terms)
        if hits:
            errors.append("缺封面时越界评价封面：" + "、".join(hits))

    all_text = json.dumps(structured, ensure_ascii=False)
    if not context.get("has_traffic", True):
        traffic_terms = ("点击差", "点击偏低", "点击转化差", "转化差", "阅读偏低", "阅读量低", "流量入口差")
        hits = find_terms(all_text, traffic_terms)
        if hits:
            errors.append("缺曝光或阅读时越界判断点击转化：" + "、".join(hits))

    if not context.get("has_interactions", True):
        interaction_terms = ("互动差", "互动转化不足", "共鸣弱", "点赞为主", "评论较少", "收藏价值", "收藏驱动", "评论活跃")
        hits = find_terms(all_text, interaction_terms)
        if hits:
            errors.append("缺互动数据时越界判断互动共鸣：" + "、".join(hits))

    title_rewrites = structured.get("title_rewrites")
    if not isinstance(title_rewrites, list):
        errors.append("title_rewrites 缺失")
    elif len(title_rewrites) > 3:
        errors.append("title_rewrites 超过 3 条")
    else:
        long_titles = [t for t in title_rewrites if len(str(t).strip()) > 20]
        if long_titles:
            errors.append("title_rewrites 存在超过 20 字的标题")

    banned_hits = find_terms(json.dumps(structured, ensure_ascii=False), ("```", "**", "#"))
    if banned_hits:
        errors.append("包含格式残留：" + "、".join(banned_hits))

    return errors


BODY_OVERREACH_TERMS = (
    "正文围绕", "正文结构", "结构松散", "结构清晰", "开头弱", "开头平缓",
    "痛点铺垫", "方法步骤", "信息密度", "内容承接", "正文承接", "CTA", "cta",
    "卖点", "话术", "用户看完", "看完即走",
)
COVER_OVERREACH_TERMS = (
    "封面导致", "封面主体", "封面颜色", "封面排版", "视觉风格", "视觉冲击",
    "主体不突出", "图片吸引力", "颜色和排版", "对比度", "信息过载",
)


def _contains_any(value, terms):
    text = str(value or "")
    return any(term in text for term in terms)


def _gate_structured_by_material(structured, diagnosis_context):
    """Remove generated claims that exceed the available material capabilities."""
    if not isinstance(structured, dict):
        return structured
    result = copy.deepcopy(structured)
    material = (diagnosis_context or {}).get("material_evidence") or {}
    capabilities = material.get("allowedCapabilities") or {}
    allow_body = bool(capabilities.get("bodyStructure"))
    allow_cover = bool(capabilities.get("coverVisual"))

    blocked_terms = ()
    if not allow_body:
        blocked_terms += BODY_OVERREACH_TERMS
    if not allow_cover:
        blocked_terms += COVER_OVERREACH_TERMS

    overall = result.get("overall")
    if isinstance(overall, dict) and _contains_any(overall.get("summary"), blocked_terms):
        overall["summary"] = "当前仅根据标题、指标和已验证材料生成参考诊断"

    dimensions = result.get("dimensions")
    if not isinstance(dimensions, list):
        return result
    for item in dimensions:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "")
        if key == "structure" and not allow_body:
            item.update({
                "label": "待补正文",
                "grade": "待补",
                "data_points": ["当前材料不支持正文结构判断"],
                "content_points": ["正文结构暂不评价"],
                "action_points": [
                    "完成正文图片 OCR 后再分析" if material.get("materialLevel") == "M3" else "补充可靠正文后再分析"
                ],
                "examples": [],
            })
            continue
        if key == "cover" and not allow_cover:
            item.update({
                "label": "待补可靠封面",
                "grade": "待补",
                "data_points": ["当前缺少可验证的封面角色和来源"],
                "content_points": ["封面视觉暂不评价"],
                "action_points": ["补充并确认可靠封面后再分析"],
                "examples": [],
            })
            continue
        for list_key in ("data_points", "content_points", "action_points", "examples"):
            values = item.get(list_key)
            if not isinstance(values, list):
                continue
            filtered = [value for value in values if not _contains_any(value, blocked_terms)]
            if list_key != "examples" and not filtered:
                filtered = ["当前材料仅支持标题和数据事实"]
            item[list_key] = filtered
    result["diagnosis_mode"] = (diagnosis_context or {}).get("diagnosis_mode", result.get("diagnosis_mode", ""))
    return result


MODEL_OUTPUT_FIELDS = {
    "trustRulesVersion",
    "diagnosis_mode",
    "claims",
    "limitations",
}

CAPABILITY_DIMENSIONS = {
    "dataFacts": "topic",
    "titleTextObservation": "title",
    "bodyTheme": "structure",
    "bodyStructure": "structure",
    "bodyOpening": "structure",
    "bodyEnding": "structure",
    "bodyCta": "structure",
    "coverVisual": "cover",
    "imageText": "structure",
    "jointContentAnalysis": "structure",
}

CLAIM_NUMBER_PATTERN = re.compile(r"\d[\d,]*(?:\.\d+)?")
CLAIM_METRIC_TERMS = {
    "impressions": ("曝光",),
    "views": ("阅读量", "阅读数", "浏览量", "浏览数", "观看量", "观看数"),
    "cover_click_rate": ("封面点击率",),
    "likes": ("点赞",),
    "comments": ("评论",),
    "saves": ("收藏",),
    "new_followers": ("涨粉", "新增粉丝"),
    "shares": ("分享",),
    "avg_view_duration": ("人均观看时长", "平均观看时长"),
}
RECENT_METRIC_FIELDS = {
    "views": "avg_views",
    "cover_click_rate": "avg_cover_click_rate",
    "likes": "avg_likes",
    "comments": "avg_comments",
    "saves": "avg_saves",
    "new_followers": "avg_new_followers",
}
BODY_CAPABILITIES = {
    "bodyTheme",
    "bodyStructure",
    "bodyOpening",
    "bodyEnding",
    "bodyCta",
    "imageText",
    "jointContentAnalysis",
}


def _claim_number_token(value):
    number = _to_number_or_none(value)
    if number is None:
        return ""
    if float(number).is_integer():
        return str(int(number))
    return str(round(float(number), 12)).rstrip("0").rstrip(".")


def _claim_number_tokens(value):
    return {
        token
        for token in (
            _claim_number_token(match.group(0).replace(",", ""))
            for match in CLAIM_NUMBER_PATTERN.finditer(str(value or ""))
        )
        if token
    }


def _claim_source_number_tokens(claim, diagnosis_context):
    capability = claim["capability"]
    if capability == "titleTextObservation":
        title = diagnosis_context["title_text"]
        return _claim_number_tokens(title) | {_claim_number_token(len(title.strip()))}
    if capability in BODY_CAPABILITIES:
        partitions = diagnosis_context["reliable_partitions"]
        if capability == "coverVisual":
            text = partitions["coverText"]
        else:
            text = "\n".join([
                partitions["effectiveBodyText"],
                partitions["bodyImageOcrText"],
            ])
        return _claim_number_tokens(text) | {_claim_number_token(len(text.strip()))}
    if capability == "coverVisual":
        cover_text = diagnosis_context["reliable_partitions"]["coverText"]
        return _claim_number_tokens(cover_text)
    return set()


def _is_recent_metric_claim(text):
    """只有句首的统计范围能选择近期均值，标题或指标名称内的词不算。"""
    prefix = re.match(r"^(?:近\s*(?:\d+\s*)?周(?:平均|均值)|近期(?:平均|均值)|平均|均值)\s*", text.strip())
    if not prefix:
        return False
    metric_text = text.strip()[prefix.end():]
    return any(
        metric_text.startswith(term)
        for field in RECENT_METRIC_FIELDS
        for term in CLAIM_METRIC_TERMS[field]
    )


def _metric_number_tokens_for_claim(text, diagnosis_context):
    matched_fields = [
        field
        for field, terms in CLAIM_METRIC_TERMS.items()
        if any(term in text for term in terms)
    ]
    if not matched_fields:
        return None
    recent_scope = _is_recent_metric_claim(text)
    values = []
    for field in matched_fields:
        if recent_scope:
            recent_field = RECENT_METRIC_FIELDS.get(field)
            value = (
                diagnosis_context["recent_stats"].get(recent_field)
                if recent_field
                else None
            )
        else:
            value = diagnosis_context["metric_values"].get(field)
        if value is None:
            return set()
        values.append(value)
    return {
        token
        for token in (_claim_number_token(value) for value in values)
        if token
    }


def _filter_note_claim_numbers(claims, diagnosis_context, original_claims):
    accepted = []
    dropped = []
    index_by_id = {
        claim.get("claimId"): index
        for index, claim in enumerate(original_claims)
        if isinstance(claim, dict)
    }
    for claim in claims:
        text = claim["text"]
        text_without_period = re.sub(r"近\s*\d+\s*周", "近周", text)
        numbers = _claim_number_tokens(text_without_period)
        if not numbers:
            accepted.append(claim)
            continue

        metric_numbers = _metric_number_tokens_for_claim(
            text_without_period,
            diagnosis_context,
        )
        if metric_numbers is None:
            allowed_numbers = _claim_source_number_tokens(
                claim,
                diagnosis_context,
            )
            if claim["capability"] == "dataFacts":
                if "发布" in text:
                    allowed_numbers.update(
                        _claim_number_tokens(diagnosis_context["publish_date"])
                    )
                if "篇" in text:
                    token = _claim_number_token(
                        diagnosis_context["recent_stats"].get("note_count")
                    )
                    if token:
                        allowed_numbers.add(token)
        else:
            allowed_numbers = metric_numbers

        if numbers - allowed_numbers:
            dropped.append({
                "index": index_by_id.get(claim["claimId"], 0),
                "claimId": claim["claimId"],
                "codes": ["UNSUPPORTED_NUMBER"],
                "messages": ["claim 包含对应指标或材料未提供的数字"],
            })
            continue
        accepted.append(claim)
    return accepted, dropped


def _material_limitations(diagnosis_context):
    material = diagnosis_context["material_evidence"]
    values = []
    recent_stats = diagnosis_context.get("recent_stats") or {}
    try:
        recent_note_count = int(recent_stats.get("note_count") or 0)
    except (TypeError, ValueError):
        recent_note_count = 0
    if recent_note_count < 3:
        values.append("当前样本量不足 3 篇，所有结论仅作待验证方向")
    if not material["hasEffectiveBody"]:
        values.append("当前缺少可靠正文，正文相关维度保持关闭")
    if not material["hasReliableCover"]:
        values.append("当前缺少可靠封面证据，封面视觉维度保持关闭")
    if not material["allowedCapabilities"]["imageText"]:
        values.append("正文图片文字能力未开放，禁止猜测图片内容")
    values.append("确定性因果能力保持关闭")
    return values


def _dedupe_text(values):
    result = []
    seen = set()
    for value in values:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _dimension_placeholder(key, diagnosis_context):
    material = diagnosis_context["material_evidence"]
    allowed = material["allowedCapabilities"]
    if key == "cover" and not allowed["coverVisual"]:
        return {
            "key": "cover",
            "label": "待补可靠封面",
            "grade": "待补",
            "data_points": ["当前缺少可验证的封面角色和来源"],
            "content_points": ["封面视觉暂不评价"],
            "action_points": ["补充并确认可靠封面后再分析"],
            "examples": [],
        }
    if key == "structure" and not allowed["bodyStructure"]:
        action = (
            "完成正文图片 OCR 后再分析"
            if material["materialLevel"] == "M3"
            else "补充可靠正文后再分析"
        )
        return {
            "key": "structure",
            "label": "待补正文",
            "grade": "待补",
            "data_points": ["当前材料不支持正文结构判断"],
            "content_points": ["正文结构暂不评价"],
            "action_points": [action],
            "examples": [],
        }
    labels = {
        "topic": "选题",
        "title": "标题",
        "cover": "封面",
        "structure": "正文观察",
    }
    return {
        "key": key,
        "label": labels[key],
        "grade": "待验证",
        "data_points": ["当前没有通过可信校验的事实"],
        "content_points": ["当前没有通过可信校验的有限推测"],
        "action_points": ["补充材料或通过新内容数据继续验证"],
        "examples": [],
    }


def _render_claims_for_legacy(
    accepted_claims,
    diagnosis_context,
    limitations,
    dropped_claims=None,
):
    dimensions = {
        key: _dimension_placeholder(key, diagnosis_context)
        for key in ("topic", "title", "cover", "structure")
    }
    claim_lists = {
        key: {
            "data_points": [],
            "content_points": [],
            "action_points": [],
        }
        for key in dimensions
    }
    field_by_type = {
        "fact": "data_points",
        "inference": "content_points",
        "verification": "action_points",
    }
    for claim in accepted_claims:
        dimension_key = CAPABILITY_DIMENSIONS.get(claim["capability"])
        if dimension_key not in claim_lists:
            continue
        target = claim_lists[dimension_key][field_by_type[claim["claimType"]]]
        if len(target) < 3:
            target.append(claim["text"])

    for key, fields in claim_lists.items():
        item = dimensions[key]
        if item["grade"] == "待补":
            continue
        for field, values in fields.items():
            if values:
                item[field] = values

    accepted_count = len(accepted_claims)
    if accepted_count:
        summary = f"已保留 {accepted_count} 条通过可信校验的结论"
    else:
        summary = "当前仅保留证据边界与待验证项"
    all_limitations = _dedupe_text(
        list(limitations or []) + _material_limitations(diagnosis_context)
    )
    dropped = list(dropped_claims or [])
    if dropped:
        all_limitations.append("部分 AI 结论因越过证据边界已删除")

    return {
        "trustRulesVersion": TRUST_RULES_VERSION,
        "diagnosis_mode": diagnosis_context["diagnosis_mode"],
        "overall": {
            "grade": "待验证",
            "label": diagnosis_context["diagnosis_mode"],
            "summary": summary,
        },
        "dimensions": [dimensions[key] for key in ("topic", "title", "cover", "structure")],
        "title_rewrites": [],
        "claims": [dict(claim) for claim in accepted_claims],
        "limitations": _dedupe_text(all_limitations),
        "droppedClaims": dropped,
    }


def _validate_limitations(limitations, diagnosis_context):
    if not isinstance(limitations, list) or not limitations:
        raise ValueError("limitations 必须为非空数组")
    if any(not isinstance(item, str) or not item.strip() for item in limitations):
        raise ValueError("limitations 只能包含非空文本")
    if len(limitations) > 8:
        raise ValueError("limitations 超过 8 条")
    return []


def _diagnosis_metric_scope(claim, notes, context):
    """近期均值来自后端账号统计，不接收模型提供的数字作为证据。"""
    text = re.sub(r"近\s*\d+\s*周", "近周", claim["text"])
    if claim["capability"] != "dataFacts" or not _is_recent_metric_claim(text):
        return notes
    metrics = {
        field: context["recent_stats"].get(recent_field)
        for field, recent_field in RECENT_METRIC_FIELDS.items()
    }
    weeks = context["recent_stats"].get("weeks")
    period_tokens = (
        {_claim_number_token(weeks)}
        if weeks is not None and re.search(rf"近\s*{re.escape(str(weeks))}\s*周", claim["text"])
        else set()
    )
    prefixes = ["近期平均", "近期均值", "平均", "均值"]
    if weeks is not None:
        prefixes.extend([f"近{weeks}周平均", f"近{weeks}周均值"])
    return [{**note, "metrics": metrics, "metricScopeNumberTokens": period_tokens,
             "metricScopePrefixes": prefixes} for note in notes]


def _parse_and_validate_note_result(raw_text, diagnosis_context):
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("AI 返回空内容")
    try:
        payload = json.loads(raw_text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("AI JSON 解析失败") from exc
    if not isinstance(payload, dict):
        raise ValueError("AI 顶层输出必须为对象")
    if set(payload) != MODEL_OUTPUT_FIELDS:
        raise ValueError("AI 顶层字段不符合固定协议")
    if payload.get("trustRulesVersion") != TRUST_RULES_VERSION:
        raise ValueError("AI 可信规则版本不一致")
    if payload.get("diagnosis_mode") != diagnosis_context["diagnosis_mode"]:
        raise ValueError("AI 诊断模式与后端证据不一致")

    limitations = _validate_limitations(
        payload.get("limitations"),
        diagnosis_context,
    )
    claim_result = validate_claims(
        payload.get("claims"),
        diagnosis_context["evidence_bundle"],
        known_numbers=diagnosis_context["known_numbers"],
        metric_scope_resolver=lambda claim, notes: _diagnosis_metric_scope(
            claim, notes, diagnosis_context
        ),
    )
    if not isinstance(payload.get("claims"), list):
        raise ValueError("claims 必须为数组")
    structural_codes = {
        "CLAIMS_NOT_LIST",
        "CLAIM_SCHEMA_ERROR",
        "DUPLICATE_CLAIM_ID",
    }
    if any(
        structural_codes.intersection(item.get("codes") or [])
        for item in claim_result["droppedClaims"]
    ):
        raise ValueError("AI claim 字段或内容未通过固定可信协议")
    accepted_claims, numeric_drops = _filter_note_claim_numbers(
        claim_result["acceptedClaims"],
        diagnosis_context,
        payload["claims"],
    )
    structured = _render_claims_for_legacy(
        accepted_claims,
        diagnosis_context,
        limitations,
        claim_result["droppedClaims"] + numeric_drops,
    )
    errors = _validate_note_structured(structured, diagnosis_context)
    if errors:
        raise ValueError("；".join(errors[:3]))
    return structured


def _local_analysis_fallback(note, recent_stats, account_name, note_text, diagnosis_context=None):
    """AI 服务不可用时的本地兜底诊断"""
    context = diagnosis_context or _build_diagnosis_context(note, recent_stats, note_text, 0)
    material = context["material_evidence"]
    parsed = parse_content_sections(note_text)
    title = str(note.get("title") or "").strip()
    lines = [
        "## 数据体检",
        f"账号：{account_name} | 标题：{f'《{title}》' if title else '未记录'}",
        f"诊断模式：{context['diagnosis_mode']} | 材料等级：{material['materialLevel']}",
        "阅读 " + _fmt_metric_for_prompt(note.get("views"))
        + " · 赞 " + _fmt_metric_for_prompt(note.get("likes"))
        + " · 藏 " + _fmt_metric_for_prompt(note.get("saves"))
        + " · 评 " + _fmt_metric_for_prompt(note.get("comments")),
        "",
        "## 已证实事实",
    ]
    if title:
        lines.append(f"- 标题共 {len(title)} 字")
    else:
        lines.append("- 当前没有标题文本，标题维度保持关闭")
    if material["hasEffectiveBody"]:
        lines.append(f"- 已读取可靠正文，共 {len(parsed['effectiveBodyText'])} 字")
    else:
        lines.append("- 当前没有可靠正文，正文维度保持关闭")
    if material["hasReliableCover"]:
        lines.append("- 已确认可靠封面材料")
    else:
        lines.append("- 当前没有可靠封面证据，视觉维度保持关闭")
    if material["materialLevel"] == "M3":
        lines.append("- 正文图片已获得，OCR 尚未完整完成")
    lines.extend(["", "## 待验证方向"])
    if title:
        lines.append("- 可以根据标题文本形成候选方向，并结合后续数据继续验证")
    else:
        lines.append("- 补充标题文本后，再形成标题候选方向")
    if not material["hasEffectiveBody"]:
        lines.append("- 补充可靠正文或完成 OCR 后，再生成正文观察")
    if not material["hasReliableCover"]:
        lines.append("- 明确封面角色、来源和确认状态后，再生成视觉观察")
    lines.extend(["", "（AI 服务暂不可用，本地结果只保留有证据支持的事实和待验证方向）"])
    return "\n".join(lines)


def _local_structured_fallback(note, recent_stats, account_name, note_text, diagnosis_context=None):
    """AI 服务不可用时给前端渲染用的结构化兜底诊断"""
    context = diagnosis_context or _build_diagnosis_context(note, recent_stats, note_text, 0)
    material = context["material_evidence"]
    account_id = context["account_id"]
    note_id = context["note_id"]
    claims = []
    if str(note.get("title") or "").strip():
        claims.extend([
            {
                "claimId": "local-title-fact",
                "claimType": "fact",
                "text": "标题文本已读取",
                "capability": "titleTextObservation",
                "accountId": account_id,
                "noteIds": [note_id],
                "evidenceQuote": None,
            },
            {
                "claimId": "local-title-verification",
                "claimType": "verification",
                "text": "标题调整需要通过新内容数据继续验证",
                "capability": "titleTextObservation",
                "accountId": account_id,
                "noteIds": [note_id],
                "evidenceQuote": None,
            },
        ])
    for field in CORE_METRIC_FIELDS:
        value = _to_number_or_none(note.get(field))
        if value is None:
            continue
        claims.append({
            "claimId": f"local-metric-{field}",
            "claimType": "fact",
            "text": f"{METRIC_LABELS[field]}为 {_fmt_metric_for_prompt(value)}",
            "capability": "dataFacts",
            "accountId": account_id,
            "noteIds": [note_id],
            "evidenceQuote": None,
        })
    if material["hasEffectiveBody"]:
        claims.append({
            "claimId": "local-body-fact",
            "claimType": "fact",
            "text": "可靠正文材料已读取",
            "capability": "bodyTheme",
            "accountId": account_id,
            "noteIds": [note_id],
            "evidenceQuote": None,
        })
    if material["hasReliableCover"]:
        claims.append({
            "claimId": "local-cover-fact",
            "claimType": "fact",
            "text": "可靠封面材料已确认",
            "capability": "coverVisual",
            "accountId": account_id,
            "noteIds": [note_id],
            "evidenceQuote": None,
        })

    checked = validate_claims(
        claims,
        context["evidence_bundle"],
        known_numbers=context["known_numbers"],
    )
    accepted_claims, numeric_drops = _filter_note_claim_numbers(
        checked["acceptedClaims"],
        context,
        claims,
    )
    return _render_claims_for_legacy(
        accepted_claims,
        context,
        _material_limitations(context),
        checked["droppedClaims"] + numeric_drops,
    )


def _analysis_response_snapshot(note, recent_stats, account_name):
    return {
        "note": note,
        "recent_stats": recent_stats,
        "account_name": account_name,
    }


def _fallback_analysis_response(
    note,
    recent_stats,
    account_name,
    analysis_text,
    diagnosis_context,
    error,
    router_result=None,
):
    safe_error = classify_ai_error(error)
    router_result = router_result if isinstance(router_result, dict) else {}
    structured = _local_structured_fallback(
        note,
        recent_stats,
        account_name,
        analysis_text,
        diagnosis_context,
    )
    return {
        "ok": True,
        "text": _local_analysis_fallback(
            note,
            recent_stats,
            account_name,
            analysis_text,
            diagnosis_context,
        ),
        "structured": structured,
        "model": router_result.get("model", ""),
        "ai_meta": {
            "provider": router_result.get("provider", ""),
            "model": router_result.get("model", ""),
            "fallback_used": True,
            "error": safe_error["message"],
            "error_code": safe_error["code"],
            "retryable": safe_error["retryable"],
            "diagnosis_mode": diagnosis_context["diagnosis_mode"],
            "evidence_summary": diagnosis_context["evidence_summary"],
            "material_evidence": diagnosis_context["material_evidence"],
            "trustRulesVersion": TRUST_RULES_VERSION,
            "dropped_claims": len(structured.get("droppedClaims") or []),
        },
        "data_snapshot": _analysis_response_snapshot(
            note,
            recent_stats,
            account_name,
        ),
    }


def analyze_note(account_id, note_id, note_text, images=None):
    if not os.path.exists(settings.DB_PATH):
        return {"ok": False, "error": "找不到数据库，请先在复盘神器里导入笔记数据"}

    conn = _conn()
    note_row = conn.execute(
        "SELECT * FROM notes WHERE id = ? AND account_id = ?",
        (note_id, account_id),
    ).fetchone()
    conn.close()
    if not note_row:
        return {"ok": False, "error": "这条笔记在数据库里找不到了，刷新页面重试"}
    note = dict(note_row)

    account_name = _get_account_name(account_id)
    recent_stats = _get_account_recent_stats(account_id, weeks=4)
    analysis_text = str(note.get("content") or "")
    diagnosis_context = _build_diagnosis_context(
        note,
        recent_stats,
        analysis_text,
        0,
    )
    prompt_text = _build_prompt(
        note,
        recent_stats,
        account_name,
        "",
        diagnosis_context,
    )

    if run_ai_task is None:
        return _fallback_analysis_response(
            note,
            recent_stats,
            account_name,
            analysis_text,
            diagnosis_context,
            "AI router unavailable",
        )

    try:
        result = run_ai_task(
            "note_deep_analysis",
            messages=[{"role": "user", "content": prompt_text}],
            temperature=0.6,
            images=None,
        )
    except Exception as exc:
        return _fallback_analysis_response(
            note,
            recent_stats,
            account_name,
            analysis_text,
            diagnosis_context,
            exc,
        )

    if not isinstance(result, dict) or not result.get("ok"):
        raw_error = (
            result.get("error")
            if isinstance(result, dict)
            else "AI router invalid result"
        )
        return _fallback_analysis_response(
            note,
            recent_stats,
            account_name,
            analysis_text,
            diagnosis_context,
            raw_error or "AI service unavailable",
            result,
        )

    try:
        structured = _parse_and_validate_note_result(
            result.get("content"),
            diagnosis_context,
        )
    except Exception:
        return _fallback_analysis_response(
            note,
            recent_stats,
            account_name,
            analysis_text,
            diagnosis_context,
            "AI output trust validation failed",
            result,
        )

    return {
        "ok": True,
        "text": json.dumps(structured, ensure_ascii=False),
        "structured": structured,
        "model": result.get("model", ""),
        "ai_meta": {
            "provider": result.get("provider", ""),
            "model": result.get("model", ""),
            "fallback_used": False,
            "diagnosis_mode": diagnosis_context["diagnosis_mode"],
            "evidence_summary": diagnosis_context["evidence_summary"],
            "material_evidence": diagnosis_context["material_evidence"],
            "trustRulesVersion": TRUST_RULES_VERSION,
            "dropped_claims": len(structured.get("droppedClaims") or []),
        },
        "data_snapshot": _analysis_response_snapshot(
            note,
            recent_stats,
            account_name,
        ),
    }


def save_to_markdown(result, note_text):
    if not result.get("ok"):
        return None
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    snap = result["data_snapshot"]
    note = snap["note"]
    account_name = snap.get("account_name", "未知账号")

    date_str = datetime.now().strftime("%Y-%m-%d")
    safe_title = (note.get("title", "未命名")[:20]
                  .replace("/", "_")
                  .replace("\\", "_")
                  .replace(":", "_"))
    filename = f"{date_str}-{account_name}-{safe_title}.md"
    path = os.path.join(OUTPUT_DIR, filename)

    md_lines = []
    md_lines.append(f"# 笔记深度分析：{note.get('title', '')}")
    md_lines.append("")
    md_lines.append(f"- **账号**：{account_name}")
    md_lines.append(f"- **发布日期**：{note.get('publish_date', '')}")
    md_lines.append(f"- **分析日期**：{date_str}")
    md_lines.append(f"- **使用模型**：{result.get('model', '')}")
    md_lines.append("")
    md_lines.append("## 📈 数据快照")
    md_lines.append(f"- 曝光：{_fmt_metric_for_prompt(note.get('impressions'))} / 观看：{_fmt_metric_for_prompt(note.get('views'))}")
    md_lines.append(
        f"- 赞 {_fmt_metric_for_prompt(note.get('likes'))}"
        f" · 藏 {_fmt_metric_for_prompt(note.get('saves'))}"
        f" · 评 {_fmt_metric_for_prompt(note.get('comments'))}"
        f" · 粉 {_fmt_metric_for_prompt(note.get('new_followers'))}"
    )
    rs = snap.get("recent_stats") or {}
    if rs:
        md_lines.append(f"- 近 {rs.get('weeks', 4)} 周均值：赞 {rs.get('avg_likes')} · 藏 {rs.get('avg_saves')} · 评 {rs.get('avg_comments')}")
    md_lines.append("")

    if note_text and note_text.strip():
        md_lines.append("## 📝 笔记正文（留档）")
        md_lines.append(note_text.strip())
        md_lines.append("")

    md_lines.append("## 🤖 AI 诊断")
    md_lines.append(result["text"])
    md_lines.append("")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(md_lines))
    return path
