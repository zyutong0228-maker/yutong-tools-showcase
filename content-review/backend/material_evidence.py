"""Pure material parsing and analysis capability rules for P28E."""

import re


SECTION_NAMES = (
    "页面描述",
    "话题标签",
    "封面 OCR",
    "正文图片 OCR",
    "采集状态",
    "页面正文",
    "图片 OCR 正文",
)
PLACEHOLDER_TERMS = (
    "未执行",
    "识别失败",
    "ocr失败",
    "ocr待处理",
    "未识别正文",
    "纯图片笔记，未识别正文",
    "未校对",
)
TRUSTED_COVER_SOURCES = {"media_container", "official_metadata", "user_confirmed_upload"}
CAPABILITY_KEYS = (
    "dataFacts",
    "titleTextObservation",
    "bodyTheme",
    "bodyStructure",
    "bodyOpening",
    "bodyEnding",
    "bodyCta",
    "coverVisual",
    "imageText",
    "jointContentAnalysis",
    "causalAttribution",
)


def _extract_section(content, name):
    boundary = "|".join(re.escape(f"【{item}】") for item in SECTION_NAMES if item != name)
    match = re.search(
        rf"【{re.escape(name)}】\s*([\s\S]*?)(?=\s*(?:{boundary})|$)",
        content or "",
        re.IGNORECASE,
    )
    return match.group(1).strip() if match else ""


def _has_section(content, name):
    return f"【{name}】" in str(content or "")


def _strip_item_prefix(value):
    return re.sub(r"^\s*(?:图片|第)\s*\d+\s*(?:张|页)?\s*[：:]\s*", "", value or "").strip()


def _is_placeholder(value):
    text = _strip_item_prefix(str(value or "")).strip("[]【】()（） \t\r\n").lower()
    if not text or text == "无":
        return True
    return any(term in text for term in PLACEHOLDER_TERMS)


def _is_hashtag_only(value):
    text = str(value or "").strip()
    if not text:
        return False
    remaining = re.sub(r"[#＃][^\s#＃]+", "", text)
    return not remaining.strip(" \t\r\n,，。；;、")


def _has_natural_text(value):
    text = str(value or "").strip()
    if not text or _is_placeholder(text) or _is_hashtag_only(text):
        return False
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[#＃][^\s#＃]+", "", text)
    text = re.sub(r"[\[\]【】*_`|\-=:：\s]", "", text)
    return bool(re.search(r"[\u4e00-\u9fffA-Za-z0-9]", text))


def _body_ocr_state(raw_value, collection_status):
    if not raw_value.strip():
        return "not_started"
    values = [_strip_item_prefix(line) for line in raw_value.splitlines() if line.strip()]
    valid_count = sum(1 for value in values if _has_natural_text(value))
    pending_count = sum(1 for value in values if _is_placeholder(value))
    status_text = str(collection_status or "").lower()
    status_partial = "部分" in status_text or "失败" in status_text
    if valid_count and (pending_count or status_partial):
        return "partial"
    if valid_count:
        return "complete"
    return "not_started"


def parse_content_sections(content):
    raw = str(content or "")
    structured = any(f"【{name}】" in raw for name in SECTION_NAMES)
    page_description = _extract_section(raw, "页面描述") or _extract_section(raw, "页面正文")
    hashtags = _extract_section(raw, "话题标签")
    cover_ocr = _extract_section(raw, "封面 OCR")
    body_ocr = _extract_section(raw, "正文图片 OCR") or _extract_section(raw, "图片 OCR 正文")
    collection_status = _extract_section(raw, "采集状态")

    if not structured:
        legacy_text = raw.strip()
    else:
        legacy_text = ""

    if not _has_section(raw, "页面描述") and not _has_section(raw, "页面正文"):
        page_state = "missing"
    elif _is_hashtag_only(page_description):
        page_state = "hashtags_only"
    elif _has_natural_text(page_description):
        page_state = "available"
    else:
        page_state = "placeholder"

    if _has_section(raw, "正文图片 OCR") or _has_section(raw, "图片 OCR 正文"):
        body_ocr_state = _body_ocr_state(body_ocr, collection_status)
    else:
        body_ocr_state = "missing"

    legacy_body = legacy_text if _has_natural_text(legacy_text) else ""
    page_body = page_description if page_state == "available" else ""
    ocr_body = body_ocr if body_ocr_state == "complete" else ""
    effective_parts = [part for part in (page_body, ocr_body, legacy_body) if part]

    return {
        "pageDescription": page_description,
        "hashtags": hashtags,
        "coverOcr": cover_ocr,
        "bodyOcr": body_ocr,
        "collectionStatus": collection_status,
        "legacyText": legacy_text,
        "pageDescriptionState": page_state,
        "bodyOcrState": body_ocr_state,
        "effectiveBodyText": "\n\n".join(effective_parts),
        "hasStructuredSections": structured,
    }


def _content_type(note, parsed):
    declared = str((note or {}).get("content_type") or "").strip().lower()
    if "视频" in declared or "video" in declared:
        return "video"
    if parsed["pageDescriptionState"] == "available" and parsed["bodyOcrState"] == "complete":
        return "mixed"
    if parsed["bodyOcrState"] != "missing":
        return "image_text"
    if parsed["pageDescriptionState"] == "available":
        return "page_text"
    if parsed["legacyText"] and parsed["effectiveBodyText"]:
        return "legacy_text"
    if parsed["hashtags"] or _is_hashtag_only(parsed["legacyText"]):
        return "tags_only"
    return "unknown"


def evaluate_material_evidence(note=None, source_evidence=None):
    note = note or {}
    source_evidence = source_evidence or note.get("material_source_evidence") or {}
    from application_evidence import GovernedEvidence
    if isinstance(source_evidence, GovernedEvidence):
        return source_evidence.for_note(note)
    parsed = parse_content_sections(note.get("content"))
    cover_urls = [item.strip() for item in str(note.get("cover_url") or "").split("|") if item.strip()]
    body_image_urls = [str(item).strip() for item in source_evidence.get("body_image_urls", []) if str(item).strip()]
    has_reliable_cover = (
        len(cover_urls) == 1
        and source_evidence.get("cover_role") == "cover"
        and source_evidence.get("cover_source") in TRUSTED_COVER_SOURCES
        and source_evidence.get("cover_confirmed") is True
    )
    cover_state = "reliable" if has_reliable_cover else ("candidate" if cover_urls else "missing")
    image_state = "available" if body_image_urls else ("candidate" if cover_urls else "missing")
    has_effective_body = bool(parsed["effectiveBodyText"])

    page_available = parsed["pageDescriptionState"] == "available"
    ocr_complete = parsed["bodyOcrState"] == "complete"
    if page_available and ocr_complete:
        body_source = "page_description_and_body_ocr"
    elif page_available:
        body_source = "page_description"
    elif ocr_complete:
        body_source = "body_ocr"
    elif parsed["legacyText"] and has_effective_body:
        body_source = "legacy_text"
    else:
        body_source = "none"

    ocr_pending = parsed["bodyOcrState"] in {"not_started", "partial"}
    if has_effective_body and has_reliable_cover and ocr_complete and image_state == "available":
        material_level = "M4"
    elif has_effective_body and has_reliable_cover:
        material_level = "M2"
    elif not has_effective_body and image_state == "available" and ocr_pending:
        material_level = "M3"
    elif has_effective_body:
        material_level = "M1"
    else:
        material_level = "M0"

    allowed = {
        "dataFacts": True,
        "titleTextObservation": True,
        "bodyTheme": has_effective_body,
        "bodyStructure": has_effective_body,
        "bodyOpening": has_effective_body,
        "bodyEnding": has_effective_body,
        "bodyCta": has_effective_body,
        "coverVisual": has_reliable_cover,
        "imageText": ocr_complete,
        "jointContentAnalysis": has_effective_body and has_reliable_cover,
        "causalAttribution": False,
    }
    blocked = [key for key in CAPABILITY_KEYS if not allowed[key]]
    missing = []
    if not has_effective_body:
        missing.append("reliableBody")
    if not has_reliable_cover:
        missing.append("reliableCover")
    if ocr_pending:
        missing.append("completedBodyOcr")
    if cover_urls and not has_reliable_cover:
        missing.append("verifiedCoverRole")

    warnings = []
    if cover_state == "candidate":
        warnings.append("图片存在，但缺少可验证的封面角色、来源或确认状态")
    if parsed["bodyOcrState"] == "not_started":
        warnings.append("正文图片 OCR 尚未完成")
    elif parsed["bodyOcrState"] == "partial":
        warnings.append("正文图片 OCR 仅部分完成")
    if _content_type(note, parsed) == "video":
        warnings.append("当前材料不能代表完整视频内容")

    return {
        "materialLevel": material_level,
        "contentType": _content_type(note, parsed),
        "pageDescriptionState": parsed["pageDescriptionState"],
        "bodyOcrState": parsed["bodyOcrState"],
        "coverState": cover_state,
        "imageState": image_state,
        "hasEffectiveBody": has_effective_body,
        "hasReliableCover": has_reliable_cover,
        "bodySource": body_source,
        "allowedCapabilities": allowed,
        "blockedCapabilities": blocked,
        "missingMaterials": missing,
        "warnings": warnings,
    }
