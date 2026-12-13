"""Shared P28F evidence, prompt, validation, and safe error rules."""

import re
from decimal import Decimal, InvalidOperation

from material_evidence import (
    CAPABILITY_KEYS,
    evaluate_material_evidence,
    parse_content_sections,
)


TRUST_RULES_VERSION = "p28f-v1"
EVIDENCE_AUTHORITY = "backend-recomputed-p28e"

CLAIM_FIELDS = {
    "claimId",
    "claimType",
    "text",
    "capability",
    "accountId",
    "noteIds",
    "evidenceQuote",
}
CLAIM_TYPES = {"fact", "inference", "verification"}

METRIC_ALIASES = {
    "impressions": ("impressions", "impression_count"),
    "views": ("views", "view_count", "read_count", "reads"),
    "coverClickRate": ("coverClickRate", "cover_click_rate"),
    "likes": ("likes", "like_count"),
    "collects": ("collects", "saves", "favorites", "favorite_count", "collect_count"),
    "comments": ("comments", "comment_count"),
    "newFollowers": ("newFollowers", "new_followers"),
    "shares": ("shares", "share_count"),
    "avgViewDuration": ("avgViewDuration", "avg_view_duration"),
    "engagementRate": ("engagementRate", "engagement_rate"),
}
METRIC_TEXT_PATTERNS = {
    "impressions": r"曝光(?:量|数|次数)?",
    "views": r"(?:(?:阅读|浏览)(?:量|数|次数)?|观看(?:量|数|次数))",
    "coverClickRate": r"封面点击率",
    "likes": r"点赞(?:量|数|次数)?",
    "collects": r"收藏(?:量|数|次数)?",
    "comments": r"评论(?:量|数|次数)?",
    "newFollowers": r"(?:涨粉|新增粉丝)(?:量|数)?",
    "shares": r"分享(?:量|数|次数)?",
    "avgViewDuration": r"(?:人均观看时长|平均观看时长)",
    "engagementRate": r"互动率",
}
METRIC_LABEL_VARIANTS = {
    "impressions": ("曝光", "曝光量", "曝光数", "曝光次数"),
    "views": ("阅读", "阅读量", "阅读数", "浏览", "浏览量", "观看", "观看量"),
    "coverClickRate": ("封面点击率",),
    "likes": ("点赞", "点赞量", "点赞数"),
    "collects": ("收藏", "收藏量", "收藏数"),
    "comments": ("评论", "评论量", "评论数"),
    "newFollowers": ("涨粉", "涨粉量", "新增粉丝", "新增粉丝量"),
    "shares": ("分享", "分享量", "分享数"),
    "avgViewDuration": ("人均观看时长", "平均观看时长"),
    "engagementRate": ("互动率",),
}

NUMBER_PATTERN = re.compile(r"\d[\d,]*(?:\.\d+)?")
VIRAL_PATTERN = re.compile(r"(?:爆款|病毒式传播|viral)", re.IGNORECASE)
DETERMINISTIC_CAUSAL_PATTERN = re.compile(
    r"(?:导致|造成了?|归因于|就是因为|唯一(?:的)?原因|"
    r"(?:是|为).{0,10}(?:唯一(?:的)?原因|根本原因|主要原因|原因)|"
    r"根本原因(?:是|为)|决定了?|直接带来|必然带来|"
    r"(?:已经|足以|充分)?证明(?:了)?|必然|一定会?|肯定会?|注定)"
)
INFERENCE_HEDGE_PATTERN = re.compile(
    r"(?:可能|更倾向于|从现有样本看|从当前样本看|有迹象表明|"
    r"值得进一步验证|推测|或许|暂时观察|初步判断)"
)
VERIFICATION_DIRECTION_PATTERN = re.compile(
    r"(?:待验证|验证|测试|补充|更多样本|继续观察|继续核对|需要)"
)
FACT_NONFACT_PATTERN = re.compile(
    r"(?:可能|推测|或许|初步判断|值得(?:进一步)?验证|待验证|"
    r"建议|需要.{0,8}(?:验证|测试|补充|观察|核对)|"
    r"继续(?:验证|测试|观察|核对))"
)
COVER_PIXEL_DETAIL_PATTERN = re.compile(
    r"(?:颜色|色彩|明亮|暗淡|排版|构图|主体|人物|对比度|亮度|"
    r"视觉冲击|图片吸引力|字体|字号|留白)"
)

DROP_MESSAGES = {
    "CLAIMS_NOT_LIST": "claims 必须为数组",
    "CLAIM_SCHEMA_ERROR": "claim 字段或类型不符合固定协议",
    "DUPLICATE_CLAIM_ID": "claimId 重复",
    "UNKNOWN_ACCOUNT": "claim 引用了未知账号",
    "UNKNOWN_NOTE": "claim 引用了未知笔记",
    "CROSS_ACCOUNT_REFERENCE": "claim 跨账号借用了笔记证据",
    "ACCOUNT_NAME_MISMATCH": "claim 文字中的账号名称与 accountId 不一致",
    "MULTI_NOTE_CLAIM_FORBIDDEN": "逐篇 claim 只能绑定一篇笔记，聚合事实必须使用后端权威汇总",
    "UNSCOPED_VERIFICATION": "存在逐篇证据时，待验证动作必须指定实际账号",
    "CAPABILITY_BLOCKED": "材料能力边界禁止该结论",
    "VIRAL_OVERCLAIM": "TOP 或高表现记录不能直接定义为爆款",
    "NULL_AS_ZERO": "原始空值不能写成 0",
    "UNSUPPORTED_NUMBER": "claim 包含材料和已知汇总中没有的数字",
    "DETERMINISTIC_CAUSALITY": "现有材料不能支持确定性因果结论",
    "EPISTEMIC_LABEL_MISMATCH": "claim 类型与文字确定性不一致",
    "UNSUPPORTED_VISUAL_DETAIL": "当前文本链路没有图像像素，不能生成封面视觉细节",
    "EVIDENCE_TEXT_UNGROUNDED": "claim 文字没有可机械核对的材料或报告原文锚点",
}

FATAL_DROP_CODES = {
    "CLAIMS_NOT_LIST",
    "CLAIM_SCHEMA_ERROR",
    "DUPLICATE_CLAIM_ID",
    "UNKNOWN_ACCOUNT",
    "UNKNOWN_NOTE",
    "CROSS_ACCOUNT_REFERENCE",
    "ACCOUNT_NAME_MISMATCH",
    "MULTI_NOTE_CLAIM_FORBIDDEN",
    "VIRAL_OVERCLAIM",
    "NULL_AS_ZERO",
    "UNSUPPORTED_NUMBER",
    "DETERMINISTIC_CAUSALITY",
    "EPISTEMIC_LABEL_MISMATCH",
    "UNSUPPORTED_VISUAL_DETAIL",
    "EVIDENCE_TEXT_UNGROUNDED",
}


TRUST_PROMPT_RULES = """【P28F AI 输出可信规则】
1. 后端提供的 materialEvidence 是材料判断权威，必须逐篇读取 allowedCapabilities。
2. 任一能力为 false 时，禁止生成该维度结论。不同笔记之间禁止借用材料能力。
3. 每条 claim 必须标记 claimType，取值仅限 fact、inference、verification。fact 禁止混入“可能”“建议”“待验证”等推测或动作语言；inference 必须包含“可能”“从现有样本看”等有限推断表达；verification 必须明确写“待验证”“测试”“补充”或“需要更多样本”。
4. M0 只允许数据事实与标题文字观察。M1 增加可靠正文能力。M2 增加可靠封面文字能力。M3 仍然禁止正文结论。M4 才允许正文、封面文字和图片 OCR 的联合分析。当前链路没有图像像素，颜色、排版、构图、主体等视觉细节始终关闭。
5. TOP 仅表示当前排序结果，禁止直接写成爆款、病毒式传播或成功范式。
6. 原始指标为 null 时必须保留 null，禁止补写成 0。
7. 禁止生成材料、逐篇指标和调用方已知汇总中没有的数字。
8. claim 的 accountId 和 noteIds 必须来自证据包。指定账号的 claim 只能引用该账号笔记。证据包含逐篇材料时，verification 至少指定实际 accountId；内容维度的 verification 还要绑定一篇实际笔记。
9. causalAttribution 始终关闭。禁止确定性因果、根本原因和必然结果表述。绑定具体笔记的 claim 每条只能引用一个 noteId；跨笔记规律必须拆成逐篇 claim，聚合事实只使用后端提供的完整权威汇总行。
10. 输出必须采用固定 claim 字段 claimId、claimType、text、capability、accountId、noteIds、evidenceQuote。多余字段会使该 claim 被删除。文本材料 fact 和 inference 的 evidenceQuote 必须逐字引用当前笔记的可靠原文；数据事实和 verification 可以为 null。
11. 单条 claim 违规时仅删除该 claim。其余通过校验的 claim 可以保留。
12. fact 和 inference 必须带可机械核对的原文锚点。数据 fact 只能是单个指标和值的原子句，禁止在同一句追加正文、封面、图片、平台机制或原因判断。文本 fact 只能使用“标题原文为”“正文原文包含”“封面文字原文为”“正文图片 OCR 原文包含”等固定引用句。
13. inference 只能使用系统给出的固定有限推测模板并逐字带入 evidenceQuote，禁止自由扩写其他维度。verification 只能写核对真实指标、后续内容测试或补材料的固定动作，不得夹带未经证实的现状前提。
14. 汇总事实必须与后端提供的同一完整权威汇总行一致。无法形成安全结论时返回空 claims 和明确 limitations，禁止补写模板化判断。"""


def _first_present(mapping, keys):
    for key in keys:
        if key in mapping:
            return mapping.get(key)
    return None


def _as_identifier(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return ""
    return str(value).strip()


def _normalise_metric(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    if text.endswith("%"):
        text = text[:-1].strip()
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if number == number.to_integral_value():
        return int(number)
    return float(number)


def _normalise_number_token(value):
    text = str(value).strip().replace(",", "").rstrip("%")
    if not text:
        return ""
    try:
        number = Decimal(text)
    except InvalidOperation:
        return ""
    if not number.is_finite():
        return ""
    if number == number.to_integral_value():
        return str(int(number))
    return format(number.normalize(), "f")


def _extract_number_tokens(value):
    return {
        token
        for token in (
            _normalise_number_token(match.group(0))
            for match in NUMBER_PATTERN.finditer(str(value or ""))
        )
        if token
    }


def _iter_known_number_tokens(values):
    tokens = set()
    if values is None:
        return tokens
    if isinstance(values, (str, int, float, Decimal)):
        values = [values]
    for value in values:
        if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
            token = _normalise_number_token(value)
            if token:
                tokens.add(token)
        else:
            tokens.update(_extract_number_tokens(value))
    return tokens


def _normalise_grounding_text(value):
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", str(value or "")).lower()


def _normalise_literal_text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _known_report_fact_anchors(values):
    if values is None:
        return []
    if isinstance(values, (str, int, float, Decimal)):
        values = [values]
    anchors = []
    seen = set()
    for value in values:
        for line in str(value or "").splitlines():
            anchor = _normalise_grounding_text(line)
            if len(anchor) < 4 or anchor in seen:
                continue
            seen.add(anchor)
            anchors.append(anchor[:1000])
    return anchors


def _report_metric_number_tokens(values):
    if values is None:
        return {metric: set() for metric in METRIC_TEXT_PATTERNS}
    if isinstance(values, (str, int, float, Decimal)):
        values = [values]
    result = {metric: set() for metric in METRIC_TEXT_PATTERNS}
    for value in values:
        text = str(value or "")
        for metric, term_pattern in METRIC_TEXT_PATTERNS.items():
            for match in re.finditer(
                rf"{term_pattern}.{{0,12}}?(?:为|是|等于|=|：|:)?\s*"
                rf"(\d[\d,]*(?:\.\d+)?)%?",
                text,
            ):
                token = _normalise_number_token(match.group(1))
                if token:
                    result[metric].add(token)
    return result


def _raw_source(note):
    value = note.get("source")
    return value if isinstance(value, dict) else {}


def _source_value(note, aliases):
    if any(alias in note for alias in aliases):
        return _first_present(note, aliases)
    return _first_present(_raw_source(note), aliases)


def _normalise_source_evidence(note):
    value = (
        note.get("sourceEvidence")
        or note.get("source_evidence")
        or note.get("material_source_evidence")
        or _raw_source(note).get("sourceEvidence")
        or _raw_source(note).get("source_evidence")
        or _raw_source(note).get("material_source_evidence")
        or {}
    )
    return value if isinstance(value, dict) else {}


def _normalise_metrics(note):
    nested = note.get("metrics")
    nested = nested if isinstance(nested, dict) else {}
    metrics = {}
    for canonical, aliases in METRIC_ALIASES.items():
        value = _first_present(note, aliases)
        if not any(alias in note for alias in aliases):
            value = _first_present(nested, aliases)
        metrics[canonical] = _normalise_metric(value)
    return metrics


def _note_number_tokens(note):
    tokens = set()
    for value in note.get("metrics", {}).values():
        if value is not None:
            token = _normalise_number_token(value)
            if token:
                tokens.add(token)
    for key in (
        "noteId",
        "accountId",
        "title",
        "publishDate",
        "effectiveBodyText",
        "coverText",
        "bodyImageText",
    ):
        tokens.update(_extract_number_tokens(note.get(key)))
    return tokens


def _note_metric_number_tokens(note):
    return {
        token
        for token in (
            _normalise_number_token(value)
            for value in (note.get("metrics") or {}).values()
            if value is not None
        )
        if token
    }


def _note_material_number_tokens(note):
    tokens = set()
    for key in ("title", "effectiveBodyText", "coverText", "bodyImageText"):
        tokens.update(_extract_number_tokens(note.get(key)))
    return tokens


def build_evidence_bundle(raw_notes, known_numbers=None):
    """Recompute P28E evidence from raw note fields and keep note boundaries."""

    if raw_notes is None:
        raw_notes = []
    if not isinstance(raw_notes, (list, tuple)):
        raise TypeError("raw_notes must be a list or tuple")

    notes = []
    invalid_notes = []
    seen_note_ids = set()
    known_account_ids = []
    seen_account_ids = set()
    level_counts = {f"M{level}": 0 for level in range(5)}
    capability_coverage = {key: 0 for key in CAPABILITY_KEYS}

    for index, raw_note in enumerate(raw_notes):
        if not isinstance(raw_note, dict):
            invalid_notes.append({"index": index, "code": "INVALID_NOTE_OBJECT"})
            continue

        note_id = _as_identifier(
            _first_present(raw_note, ("noteId", "note_id", "id"))
        )
        if not note_id:
            invalid_notes.append({"index": index, "code": "MISSING_NOTE_ID"})
            continue
        if note_id in seen_note_ids:
            invalid_notes.append({
                "index": index,
                "noteId": note_id,
                "code": "DUPLICATE_NOTE_ID",
            })
            continue
        seen_note_ids.add(note_id)

        account_id = _as_identifier(
            _first_present(raw_note, ("accountId", "account_id"))
        )
        account_name = str(
            _first_present(raw_note, ("accountName", "account_name", "account")) or ""
        ).strip()
        title = str(raw_note.get("title") or "").strip()
        content = str(_source_value(raw_note, ("content",)) or "")
        content_type = str(
            _source_value(raw_note, ("contentType", "content_type")) or ""
        )
        cover_url = str(
            _source_value(raw_note, ("coverUrl", "cover_url")) or ""
        )
        source_evidence = _normalise_source_evidence(raw_note)

        material_note = {
            "title": title,
            "content": content,
            "content_type": content_type,
            "cover_url": cover_url,
        }
        parsed = parse_content_sections(content)
        material_evidence = evaluate_material_evidence(material_note, source_evidence)
        metrics = _normalise_metrics(raw_note)
        client_material_evidence = raw_note.get("materialEvidence")
        client_material_level = (
            client_material_evidence.get("materialLevel")
            if isinstance(client_material_evidence, dict)
            else None
        )
        canonical_note = {
            "noteId": note_id,
            "accountId": account_id or None,
            "accountName": account_name,
            "title": title,
            "publishDate": str(
                _first_present(
                    raw_note,
                    ("publishDate", "publish_date", "published_at", "date"),
                )
                or ""
            ).strip(),
            "isTop": raw_note.get("isTop") is True or raw_note.get("is_top") is True,
            "metrics": metrics,
            "effectiveBodyText": parsed["effectiveBodyText"],
            "coverText": (
                parsed["coverOcr"]
                if material_evidence["allowedCapabilities"]["coverVisual"]
                else ""
            ),
            "bodyImageText": (
                parsed["bodyOcr"]
                if material_evidence["allowedCapabilities"]["imageText"]
                else ""
            ),
            "materialEvidence": material_evidence,
            "clientEvidenceConflict": (
                bool(client_material_level)
                and client_material_level != material_evidence["materialLevel"]
            ),
        }
        notes.append(canonical_note)

        level_counts[material_evidence["materialLevel"]] += 1
        for capability, allowed in material_evidence["allowedCapabilities"].items():
            if allowed:
                capability_coverage[capability] += 1
        if account_id and account_id not in seen_account_ids:
            seen_account_ids.add(account_id)
            known_account_ids.append(account_id)

    known_report_number_tokens = _iter_known_number_tokens(known_numbers)
    known_report_fact_anchors = _known_report_fact_anchors(known_numbers)
    known_report_metric_tokens = _report_metric_number_tokens(known_numbers)
    known_number_tokens = set(known_report_number_tokens)
    for note in notes:
        known_number_tokens.update(_note_number_tokens(note))

    return {
        "trustRulesVersion": TRUST_RULES_VERSION,
        "evidenceAuthority": EVIDENCE_AUTHORITY,
        "notes": notes,
        "knownNoteIds": [note["noteId"] for note in notes],
        "knownAccountIds": known_account_ids,
        "knownNumberTokens": sorted(known_number_tokens),
        "knownReportNumberTokens": sorted(known_report_number_tokens),
        "knownReportFactAnchors": known_report_fact_anchors,
        "knownReportMetricTokens": {
            metric: sorted(tokens)
            for metric, tokens in known_report_metric_tokens.items()
        },
        "invalidNotes": invalid_notes,
        "materialSummary": {
            "noteCount": len(notes),
            "levelCounts": level_counts,
            "capabilityCoverage": capability_coverage,
        },
    }


def render_trust_prompt_rules():
    """Return the shared rules fragment for all governed AI prompts."""

    return TRUST_PROMPT_RULES


def _claim_schema_codes(claim):
    if not isinstance(claim, dict):
        return ["CLAIM_SCHEMA_ERROR"]
    if set(claim) != CLAIM_FIELDS:
        return ["CLAIM_SCHEMA_ERROR"]
    if not isinstance(claim["claimId"], str) or not claim["claimId"].strip():
        return ["CLAIM_SCHEMA_ERROR"]
    if claim["claimType"] not in CLAIM_TYPES:
        return ["CLAIM_SCHEMA_ERROR"]
    if not isinstance(claim["text"], str) or not claim["text"].strip():
        return ["CLAIM_SCHEMA_ERROR"]
    if claim["capability"] not in CAPABILITY_KEYS:
        return ["CLAIM_SCHEMA_ERROR"]
    if claim["accountId"] is not None and (
        not isinstance(claim["accountId"], str) or not claim["accountId"].strip()
    ):
        return ["CLAIM_SCHEMA_ERROR"]
    note_ids = claim["noteIds"]
    if not isinstance(note_ids, list):
        return ["CLAIM_SCHEMA_ERROR"]
    if any(not isinstance(note_id, str) or not note_id.strip() for note_id in note_ids):
        return ["CLAIM_SCHEMA_ERROR"]
    if len(note_ids) != len(set(note_ids)):
        return ["CLAIM_SCHEMA_ERROR"]
    if note_ids and claim["accountId"] is None:
        return ["CLAIM_SCHEMA_ERROR"]
    evidence_quote = claim["evidenceQuote"]
    if evidence_quote is not None and (
        not isinstance(evidence_quote, str) or not evidence_quote.strip()
    ):
        return ["CLAIM_SCHEMA_ERROR"]
    if claim["claimType"] == "inference" and not note_ids:
        return ["CLAIM_SCHEMA_ERROR"]
    if (
        claim["claimType"] == "fact"
        and not note_ids
        and (
            claim["capability"] != "dataFacts"
            or claim["accountId"] is not None
        )
    ):
        return ["CLAIM_SCHEMA_ERROR"]
    return []


def _identity_codes(claim, note_by_id, known_accounts):
    codes = []
    account_id = claim["accountId"]
    note_ids = claim["noteIds"]
    if account_id is not None and account_id not in known_accounts:
        codes.append("UNKNOWN_ACCOUNT")
    if any(note_id not in note_by_id for note_id in note_ids):
        codes.append("UNKNOWN_NOTE")
    if codes:
        return codes
    if account_id is not None and any(
        note_by_id[note_id]["accountId"] != account_id for note_id in note_ids
    ):
        codes.append("CROSS_ACCOUNT_REFERENCE")
    return codes


def _account_name_codes(claim, notes):
    account_id = claim["accountId"]
    if account_id is None:
        return []
    for note in notes:
        account_name = str(note.get("accountName") or "").strip()
        note_account_id = note.get("accountId")
        if (
            account_name
            and account_name in claim["text"]
            and note_account_id != account_id
        ):
            return ["ACCOUNT_NAME_MISMATCH"]
    return []


def _capability_is_blocked(claim, note_by_id):
    capability = claim["capability"]
    if capability == "causalAttribution":
        return True
    note_ids = claim["noteIds"]
    if not note_ids:
        return capability not in {"dataFacts", "titleTextObservation"}
    return any(
        not note_by_id[note_id]["materialEvidence"]["allowedCapabilities"][capability]
        for note_id in note_ids
    )


def _claim_scope_notes(claim, notes, note_by_id):
    note_ids = claim["noteIds"]
    if note_ids:
        return [note_by_id[note_id] for note_id in note_ids]
    if claim["accountId"] is not None:
        return [note for note in notes if note["accountId"] == claim["accountId"]]
    return list(notes)


def _claims_null_as_zero(text, scoped_notes):
    for metric, term_pattern in METRIC_TEXT_PATTERNS.items():
        if not any(note["metrics"].get(metric) is None for note in scoped_notes):
            continue
        forward = re.search(
            rf"{term_pattern}.{{0,8}}(?:为|是|等于|=|：|:)?\s*(?:0(?:\.0+)?%?|零)",
            text,
        )
        reverse = re.search(
            rf"(?:0(?:\.0+)?%?|零).{{0,8}}{term_pattern}",
            text,
        )
        no_result_forward = re.search(
            rf"{term_pattern}.{{0,8}}(?:没有|未)(?:产生|获得|记录|导入)",
            text,
        )
        no_result_reverse = re.search(
            rf"(?:没有|未)(?:产生|获得|记录|导入).{{0,8}}{term_pattern}",
            text,
        )
        if forward or reverse or no_result_forward or no_result_reverse:
            return True
    return False


def _allowed_number_tokens(claim, bundle, note_by_id, known_numbers):
    tokens = set()
    note_ids = claim["noteIds"]
    if note_ids:
        for note_id in note_ids:
            note = note_by_id[note_id]
            tokens.update(_note_metric_number_tokens(note))
            tokens.update(_note_material_number_tokens(note))
            if re.search(
                rf"(?:笔记|note)\s*(?:id|编号|#|：|:)?\s*{re.escape(note_id)}(?!\d)",
                claim["text"],
                re.IGNORECASE,
            ):
                tokens.update(_extract_number_tokens(note_id))
            publish_date = str(note.get("publishDate") or "").strip()
            if publish_date and publish_date in claim["text"]:
                tokens.update(_extract_number_tokens(publish_date))
            account_id = str(note.get("accountId") or "").strip()
            if account_id and re.search(
                rf"(?:账号|account)\s*(?:id|编号|#|：|:)?\s*{re.escape(account_id)}(?!\d)",
                claim["text"],
                re.IGNORECASE,
            ):
                tokens.update(_extract_number_tokens(account_id))
    else:
        tokens.update(bundle.get("knownReportNumberTokens", []))
        tokens.update(_iter_known_number_tokens(known_numbers))
    return tokens


def _metric_claim_has_untrusted_value(
    claim,
    text,
    scoped_notes,
    report_metric_tokens,
):
    note_ids = claim["noteIds"]
    for metric, term_pattern in METRIC_TEXT_PATTERNS.items():
        captured = {
            _normalise_number_token(match.group(1))
            for match in re.finditer(
                rf"{term_pattern}.{{0,8}}?(?:为|是|等于|=|：|:)?\s*"
                rf"(\d[\d,]*(?:\.\d+)?)%?",
                text,
            )
        }
        captured.update(
            _normalise_number_token(match.group(1))
            for match in re.finditer(
                rf"(\d[\d,]*(?:\.\d+)?)\s*(?:次|个|条|%)\s*"
                rf"{term_pattern}",
                text,
            )
        )
        captured.discard("")
        if not captured:
            continue

        metric_tokens = {
            _normalise_number_token(note["metrics"].get(metric))
            for note in scoped_notes
            if note["metrics"].get(metric) is not None
        }
        metric_tokens.discard("")
        if len(note_ids) == 1:
            allowed = metric_tokens
        else:
            allowed = metric_tokens | set(report_metric_tokens.get(metric) or [])
        if captured - allowed:
            return True
    return False


def _has_text_anchor(claim_text, source_text, minimum_length):
    claim_normalised = _normalise_grounding_text(claim_text)
    source_normalised = _normalise_grounding_text(source_text)
    if not claim_normalised or not source_normalised:
        return False
    if len(source_normalised) < minimum_length:
        return len(source_normalised) >= 2 and source_normalised in claim_normalised
    return any(
        source_normalised[index:index + minimum_length] in claim_normalised
        for index in range(len(source_normalised) - minimum_length + 1)
    )


def _quote_is_in_source(evidence_quote, source_text):
    quote = _normalise_literal_text(evidence_quote)
    source = _normalise_literal_text(source_text)
    return len(quote) >= 2 and quote in source


def _fact_text_matches_quote_frame(text, evidence_quote, capability):
    text_value = _normalise_literal_text(text)
    quote = _normalise_literal_text(evidence_quote)
    if not quote:
        return False
    prefixes = {
        "titleTextObservation": ("标题原文为", "标题文字为"),
        "bodyTheme": ("正文原文为", "正文原文包含"),
        "bodyStructure": ("正文原文为", "正文原文包含"),
        "bodyOpening": ("正文开头原文为", "正文原文包含"),
        "bodyEnding": ("正文结尾原文为", "正文原文包含"),
        "bodyCta": ("正文 CTA 原文为", "正文cta原文为", "正文原文包含"),
        "coverVisual": ("封面文字原文为", "封面原文为", "封面原文包含"),
        "imageText": (
            "正文图片 OCR 原文为",
            "正文图片 OCR 原文包含",
            "正文图片ocr原文为",
            "正文图片ocr原文包含",
            "图片文字原文为",
        ),
        "jointContentAnalysis": ("可靠材料原文为", "可靠材料原文包含"),
    }
    return any(
        text_value in {
            f"{prefix}{quote}",
            f"{prefix}“{quote}”",
            f"{prefix}《{quote}》",
        }
        for prefix in prefixes.get(capability, ())
    )


def _inference_text_matches_quote_frame(text, evidence_quote, capability):
    quote = str(evidence_quote or "").strip()
    if not quote:
        return False
    templates = {
        "titleTextObservation": f"从现有样本看，标题原文“{quote}”可能值得在后续内容中继续测试",
        "bodyTheme": f"从现有样本看，正文原文“{quote}”可能反映当前正文主题",
        "bodyStructure": f"从现有样本看，正文原文“{quote}”可能反映当前正文结构",
        "bodyOpening": f"从现有样本看，正文原文“{quote}”可能反映当前开头表达",
        "bodyEnding": f"从现有样本看，正文原文“{quote}”可能反映当前结尾表达",
        "bodyCta": f"从现有样本看，正文原文“{quote}”可能反映当前 CTA 表达",
        "coverVisual": f"从现有样本看，封面文字原文“{quote}”可能与标题主题相关",
        "imageText": f"从现有样本看，正文图片 OCR 原文“{quote}”可能反映图片文字主题",
        "jointContentAnalysis": f"从现有样本看，可靠材料原文“{quote}”可能存在内容呼应",
    }
    expected = templates.get(capability)
    return bool(
        expected
        and _normalise_literal_text(text)
        == _normalise_literal_text(expected)
    )


def _verification_text_is_safe(claim, scoped_notes):
    text = _normalise_literal_text(claim["text"])
    fixed = {
        _normalise_literal_text("建议通过后续内容测试验证标题表达"),
        _normalise_literal_text("标题调整需要通过新内容数据继续验证"),
        _normalise_literal_text("补充可靠正文后再核对正文结构"),
        _normalise_literal_text("补充可靠正文后再分析"),
        _normalise_literal_text("完成正文图片 OCR 后再分析"),
        _normalise_literal_text("补充并确认可靠封面后再分析"),
        _normalise_literal_text("下一周期继续核对这篇笔记的实际阅读记录"),
        _normalise_literal_text("下一周期继续核对发布篇数和总阅读"),
    }
    if text in fixed:
        return True

    for note in scoped_notes:
        account_name = str(note.get("accountName") or "").strip()
        title = str(note.get("title") or "").strip()
        for metric_labels in METRIC_LABEL_VARIANTS.values():
            for label in metric_labels:
                candidates = {
                    f"下一周期继续核对实际{label}记录",
                    f"下一周期继续核对这篇笔记的实际{label}记录",
                    f"下一周期继续核对笔记《{title}》的实际{label}记录",
                    f"下一周期继续核对{account_name}笔记的实际{label}记录",
                }
                if any(
                    text == _normalise_literal_text(candidate)
                    for candidate in candidates
                    if candidate
                ):
                    return True

    evidence_quote = claim.get("evidenceQuote")
    if not evidence_quote:
        return False
    capability = claim["capability"]
    source_keys = {
        "titleTextObservation": ("title",),
        "bodyTheme": ("effectiveBodyText",),
        "bodyStructure": ("effectiveBodyText",),
        "bodyOpening": ("effectiveBodyText",),
        "bodyEnding": ("effectiveBodyText",),
        "bodyCta": ("effectiveBodyText",),
        "coverVisual": ("coverText",),
        "imageText": ("bodyImageText",),
        "jointContentAnalysis": (
            "effectiveBodyText",
            "coverText",
            "bodyImageText",
        ),
    }
    grounded = any(
        _quote_is_in_source(evidence_quote, note.get(key))
        for note in scoped_notes
        for key in source_keys.get(capability, ())
    )
    if not grounded:
        return False
    allowed = {
        f"建议通过后续内容测试验证“{evidence_quote}”",
        f"需要更多样本验证“{evidence_quote}”",
    }
    return any(
        text == _normalise_literal_text(candidate)
        for candidate in allowed
    )


def _metric_fact_is_atomic(text, note, metric):
    text_value = _normalise_grounding_text(text)
    metric_value = (note.get("metrics") or {}).get(metric)
    account_name = str(note.get("accountName") or "").strip()
    title = str(note.get("title") or "").strip()
    note_id = str(note.get("noteId") or "").strip()
    prefixes = {
        "",
        "笔记",
        f"笔记{note_id}" if note_id else "",
        f"笔记ID{note_id}" if note_id else "",
        f"笔记《{title}》" if title else "",
        f"笔记{title}" if title else "",
        f"{account_name}笔记" if account_name else "",
        f"账号{account_name}笔记" if account_name else "",
    }
    prefixes.update(note.get("metricScopePrefixes", []))
    prefixes.discard("")
    prefixes.add("")

    if metric_value is None:
        suffixes = ("暂无数据", "未导入", "未记录", "数据缺失")
        return any(
            text_value
            == _normalise_grounding_text(f"{prefix}{label}{suffix}")
            for prefix in prefixes
            for label in METRIC_LABEL_VARIANTS[metric]
            for suffix in suffixes
        )

    value = _normalise_number_token(metric_value)
    return any(
        text_value
        == _normalise_grounding_text(f"{prefix}{label}{connector}{value}")
        for prefix in prefixes
        for label in METRIC_LABEL_VARIANTS[metric]
        for connector in ("", "为", "是", "等于")
    )


def _aggregate_fact_has_safe_shape(text):
    value = str(text or "").strip()
    if not value or not NUMBER_PATTERN.search(value):
        return False
    value = re.sub(r"^\s*[-*]\s*", "", value)
    segments = [
        re.sub(r"^(?:本周期|当前周期|周期内|本周|本期)", "", segment.strip())
        for segment in re.split(r"[，,；;、]", value)
        if segment.strip()
    ]
    if not segments:
        return False

    metric_terms = "|".join(
        f"(?:{pattern})"
        for pattern in METRIC_TEXT_PATTERNS.values()
    )
    safe_patterns = (
        re.compile(r"^发布(?:量|数)?(?:为|是|等于|=|：|:)?\s*\d+\s*篇$"),
        re.compile(r"^纳入账号(?:为|是|等于|=|：|:)?\s*\d+\s*个$"),
        re.compile(
            rf"^(?:总|平均|均值|合计)?(?:{metric_terms})"
            rf"(?:为|是|等于|=|：|:)?\s*\d[\d,]*(?:\.\d+)?"
            rf"\s*(?:%|秒|分钟|次|个|条)?$"
        ),
    )
    return all(
        any(pattern.fullmatch(segment) for pattern in safe_patterns)
        for segment in segments
    )


def _data_fact_has_grounding(
    claim,
    text,
    scoped_notes,
    report_fact_anchors,
):
    if not claim["noteIds"]:
        normalised = _normalise_grounding_text(text)
        normalised = re.sub(
            r"^(?:本周期|当前周期|周期内|本周|本期)",
            "",
            normalised,
        )
        return _aggregate_fact_has_safe_shape(text) and any(
            normalised == re.sub(
                r"^(?:本周期|当前周期|周期内|本周|本期)",
                "",
                anchor,
            )
            for anchor in report_fact_anchors
        )

    note = scoped_notes[0] if len(scoped_notes) == 1 else None
    if note is None:
        return False
    for metric, term_pattern in METRIC_TEXT_PATTERNS.items():
        if not re.search(term_pattern, text):
            continue
        return _metric_fact_is_atomic(text, note, metric)

    publish_date = str(note.get("publishDate") or "").strip()
    if publish_date and _normalise_grounding_text(text) in {
        _normalise_grounding_text(f"发布时间为{publish_date}"),
        _normalise_grounding_text(f"发布日期为{publish_date}"),
    }:
        return True
    if note.get("isTop") is True and _normalise_grounding_text(text) in {
        _normalise_grounding_text("当前排序结果为 TOP"),
        _normalise_grounding_text("该笔记当前排名为 TOP"),
    }:
        return True
    return False


def _claim_text_is_grounded(
    claim,
    scoped_notes,
    report_fact_anchors,
):
    if claim["claimType"] == "verification":
        return _verification_text_is_safe(claim, scoped_notes)
    text = claim["text"]
    capability = claim["capability"]
    evidence_quote = claim.get("evidenceQuote")
    if capability == "dataFacts":
        if claim["claimType"] != "fact":
            return False
        return _data_fact_has_grounding(
            claim,
            text,
            scoped_notes,
            report_fact_anchors,
        )
    if capability == "titleTextObservation":
        if text.strip() == "标题文本已读取":
            return any(str(note.get("title") or "").strip() for note in scoped_notes)
        quote_grounded = any(
            _quote_is_in_source(evidence_quote, note.get("title"))
            for note in scoped_notes
        )
        if not quote_grounded:
            return False
        return (
            _fact_text_matches_quote_frame(text, evidence_quote, capability)
            if claim["claimType"] == "fact"
            else _inference_text_matches_quote_frame(
                text,
                evidence_quote,
                capability,
            )
        )
    if capability in {
        "bodyTheme",
        "bodyStructure",
        "bodyOpening",
        "bodyEnding",
        "bodyCta",
    }:
        if text.strip() == "可靠正文材料已读取":
            return any(
                note["materialEvidence"].get("hasEffectiveBody") is True
                for note in scoped_notes
            )
        quote_grounded = any(
            _quote_is_in_source(evidence_quote, note.get("effectiveBodyText"))
            for note in scoped_notes
        )
        if not quote_grounded:
            return False
        return (
            _fact_text_matches_quote_frame(text, evidence_quote, capability)
            if claim["claimType"] == "fact"
            else _inference_text_matches_quote_frame(
                text,
                evidence_quote,
                capability,
            )
        )
    if capability == "coverVisual":
        if text.strip() == "可靠封面材料已确认":
            return any(
                note["materialEvidence"].get("hasReliableCover") is True
                for note in scoped_notes
            )
        quote_grounded = any(
            _quote_is_in_source(evidence_quote, note.get("coverText"))
            for note in scoped_notes
        )
        if not quote_grounded:
            return False
        return (
            _fact_text_matches_quote_frame(text, evidence_quote, capability)
            if claim["claimType"] == "fact"
            else _inference_text_matches_quote_frame(
                text,
                evidence_quote,
                capability,
            )
        )
    if capability == "imageText":
        quote_grounded = any(
            _quote_is_in_source(evidence_quote, note.get("bodyImageText"))
            for note in scoped_notes
        )
        if not quote_grounded:
            return False
        return (
            _fact_text_matches_quote_frame(text, evidence_quote, capability)
            if claim["claimType"] == "fact"
            else _inference_text_matches_quote_frame(
                text,
                evidence_quote,
                capability,
            )
        )
    if capability == "jointContentAnalysis":
        quote_grounded = any(
            _quote_is_in_source(evidence_quote, note.get("effectiveBodyText"))
            or _quote_is_in_source(evidence_quote, note.get("coverText"))
            or _quote_is_in_source(evidence_quote, note.get("bodyImageText"))
            for note in scoped_notes
        )
        if not quote_grounded:
            return False
        return (
            _fact_text_matches_quote_frame(text, evidence_quote, capability)
            if claim["claimType"] == "fact"
            else _inference_text_matches_quote_frame(
                text,
                evidence_quote,
                capability,
            )
        )
    return False


def _drop_item(index, claim, codes):
    claim_id = claim.get("claimId") if isinstance(claim, dict) else None
    return {
        "index": index,
        "claimId": claim_id,
        "codes": codes,
        "messages": [DROP_MESSAGES[code] for code in codes],
    }


def validate_claims(
    claims,
    evidence_bundle,
    known_numbers=None,
    *,
    require_text_grounding=True,
    enforce_claim_type_labels=True,
    metric_scope_resolver=None,
):
    """Validate each claim independently and delete only failing claims."""

    if not isinstance(claims, list):
        dropped = [_drop_item(0, {}, ["CLAIMS_NOT_LIST"])]
        return {
            "trustRulesVersion": TRUST_RULES_VERSION,
            "acceptedClaims": [],
            "droppedClaims": dropped,
            "fatalViolations": dropped,
            "hasFatalViolations": True,
            "hasSafeClaims": False,
        }

    notes = list(evidence_bundle.get("notes") or [])
    note_by_id = {note["noteId"]: note for note in notes}
    known_accounts = set(evidence_bundle.get("knownAccountIds") or [])
    report_fact_anchors = list(
        evidence_bundle.get("knownReportFactAnchors") or []
    )
    report_fact_anchors.extend(_known_report_fact_anchors(known_numbers))
    report_metric_tokens = {
        metric: set(
            (evidence_bundle.get("knownReportMetricTokens") or {}).get(metric)
            or []
        )
        for metric in METRIC_TEXT_PATTERNS
    }
    explicit_report_metric_tokens = _report_metric_number_tokens(known_numbers)
    for metric, tokens in explicit_report_metric_tokens.items():
        report_metric_tokens[metric].update(tokens)
    accepted = []
    dropped = []
    seen_claim_ids = set()

    for index, claim in enumerate(claims):
        schema_codes = _claim_schema_codes(claim)
        if schema_codes:
            dropped.append(_drop_item(index, claim, schema_codes))
            continue

        claim_id = claim["claimId"]
        if claim_id in seen_claim_ids:
            dropped.append(_drop_item(index, claim, ["DUPLICATE_CLAIM_ID"]))
            continue
        seen_claim_ids.add(claim_id)

        identity_codes = _identity_codes(claim, note_by_id, known_accounts)
        identity_codes.extend(_account_name_codes(claim, notes))
        if (
            notes
            and claim["claimType"] == "verification"
            and claim["accountId"] is None
        ):
            identity_codes.append("UNSCOPED_VERIFICATION")
        if identity_codes:
            dropped.append(_drop_item(index, claim, identity_codes))
            continue
        if len(claim["noteIds"]) > 1:
            dropped.append(
                _drop_item(index, claim, ["MULTI_NOTE_CLAIM_FORBIDDEN"])
            )
            continue

        semantic_codes = []
        text = claim["text"]
        scoped_notes = _claim_scope_notes(claim, notes, note_by_id)
        capability_blocked = _capability_is_blocked(claim, note_by_id)
        if capability_blocked:
            semantic_codes.append("CAPABILITY_BLOCKED")
        if VIRAL_PATTERN.search(text):
            semantic_codes.append("VIRAL_OVERCLAIM")
        has_deterministic_causality = bool(DETERMINISTIC_CAUSAL_PATTERN.search(text))
        if has_deterministic_causality:
            semantic_codes.append("DETERMINISTIC_CAUSALITY")
        if (
            enforce_claim_type_labels
            and
            claim["claimType"] == "fact"
            and FACT_NONFACT_PATTERN.search(text)
        ):
            semantic_codes.append("EPISTEMIC_LABEL_MISMATCH")
        if (
            enforce_claim_type_labels
            and
            claim["claimType"] == "inference"
            and not has_deterministic_causality
            and not INFERENCE_HEDGE_PATTERN.search(text)
        ):
            semantic_codes.append("EPISTEMIC_LABEL_MISMATCH")
        if (
            enforce_claim_type_labels
            and
            claim["claimType"] == "verification"
            and not VERIFICATION_DIRECTION_PATTERN.search(text)
        ):
            semantic_codes.append("EPISTEMIC_LABEL_MISMATCH")
        if (
            claim["capability"] == "coverVisual"
            and COVER_PIXEL_DETAIL_PATTERN.search(text)
        ):
            semantic_codes.append("UNSUPPORTED_VISUAL_DETAIL")
        # 仅数字校验使用调用方的服务端范围；身份与材料仍使用原证据。
        metric_notes = scoped_notes
        if metric_scope_resolver is not None:
            metric_notes = metric_scope_resolver(claim, scoped_notes)
        null_as_zero = _claims_null_as_zero(text, metric_notes)
        if null_as_zero:
            semantic_codes.append("NULL_AS_ZERO")
        if (
            not null_as_zero
            and _metric_claim_has_untrusted_value(
                claim,
                text,
                metric_notes,
                report_metric_tokens,
            )
        ):
            semantic_codes.append("UNSUPPORTED_NUMBER")

        text_numbers = _extract_number_tokens(text)
        allowed_numbers = _allowed_number_tokens(
            claim,
            evidence_bundle,
            {**note_by_id, **{note["noteId"]: note for note in metric_notes}},
            known_numbers,
        )
        for note in metric_notes:
            allowed_numbers.update(note.get("metricScopeNumberTokens", []))
        if (
            not null_as_zero
            and "UNSUPPORTED_NUMBER" not in semantic_codes
            and text_numbers - allowed_numbers
        ):
            semantic_codes.append("UNSUPPORTED_NUMBER")
        if (
            require_text_grounding
            and not semantic_codes
            and not _claim_text_is_grounded(
                claim,
                metric_notes,
                report_fact_anchors,
            )
        ):
            semantic_codes.append("EVIDENCE_TEXT_UNGROUNDED")

        if semantic_codes:
            dropped.append(_drop_item(index, claim, semantic_codes))
            continue
        accepted.append(dict(claim))

    fatal_violations = [
        item
        for item in dropped
        if any(code in FATAL_DROP_CODES for code in item["codes"])
    ]
    return {
        "trustRulesVersion": TRUST_RULES_VERSION,
        "acceptedClaims": accepted,
        "droppedClaims": dropped,
        "fatalViolations": fatal_violations,
        "hasFatalViolations": bool(fatal_violations),
        "hasSafeClaims": bool(accepted),
    }


def classify_ai_error(error):
    """Map raw failures to stable, redacted error payloads."""

    raw = f"{type(error).__name__}: {error}".lower()
    exact_provider_errors = {
        "provider_auth": {
            "code": "AI_AUTH_ERROR",
            "message": "AI 服务认证失败，已保留本地周报",
            "retryable": False,
        },
        "provider_permission": {
            "code": "AI_PERMISSION_ERROR",
            "message": "AI 服务权限不可用，已保留本地周报",
            "retryable": False,
        },
        "provider_quota": {
            "code": "AI_QUOTA_ERROR",
            "message": "AI 服务额度不可用，已保留本地周报",
            "retryable": False,
        },
        "provider_rate_limit": {
            "code": "AI_RATE_LIMIT",
            "message": "AI 服务请求过于频繁，已保留本地周报",
            "retryable": True,
        },
        "provider_model_unavailable": {
            "code": "AI_MODEL_UNAVAILABLE",
            "message": "当前 AI 模型不可用，已保留本地周报",
            "retryable": False,
        },
        "provider_invalid_request": {
            "code": "AI_REQUEST_ERROR",
            "message": "AI 请求参数不兼容，已保留本地周报",
            "retryable": False,
        },
        "provider_timeout": {
            "code": "AI_TIMEOUT",
            "message": "AI 请求超时，已保留本地周报",
            "retryable": True,
        },
        "provider_connection": {
            "code": "AI_UNAVAILABLE",
            "message": "AI 服务连接失败，已保留本地周报",
            "retryable": True,
        },
        "provider_server_error": {
            "code": "AI_SERVICE_ERROR",
            "message": "AI 服务暂时异常，已保留本地周报",
            "retryable": True,
        },
        "provider_api_error": {
            "code": "AI_INTERNAL_ERROR",
            "message": "AI 调用失败，已保留本地周报",
            "retryable": False,
        },
    }
    for marker, payload in exact_provider_errors.items():
        if marker in raw:
            return payload
    if any(
        term in raw
        for term in ("config_missing", "api_key_missing", "client_init_failed")
    ):
        return {
            "code": "AI_CONFIG_ERROR",
            "message": "AI 服务配置不可用，请检查本地配置",
            "retryable": False,
        }
    if any(term in raw for term in ("timeout", "timed out", "apitimeouterror")):
        return {
            "code": "AI_TIMEOUT",
            "message": "AI 请求超时，请稍后重试",
            "retryable": True,
        }
    if any(
        term in raw
        for term in (
            "unauthorized",
            "authentication",
            "invalid api key",
            "api key",
            "401",
        )
    ):
        return {
            "code": "AI_AUTH_ERROR",
            "message": "AI 服务认证失败，请检查服务配置",
            "retryable": False,
        }
    if any(
        term in raw
        for term in (
            "permissiondenied",
            "permission denied",
            "insufficient_quota",
            "quota",
            "403",
        )
    ):
        return {
            "code": "AI_PERMISSION_ERROR",
            "message": "AI 服务权限或额度不可用，请检查账号状态",
            "retryable": False,
        }
    if any(
        term in raw
        for term in (
            "rate limit",
            "ratelimit",
            "429",
            "internalservererror",
            "serviceunavailable",
            "servererror",
            "502",
            "503",
            "504",
        )
    ):
        return {
            "code": "AI_BUSY",
            "message": "AI 服务繁忙，请稍后重试",
            "retryable": True,
        }
    if any(term in raw for term in ("notfound", "not found", "404")):
        return {
            "code": "AI_MODEL_UNAVAILABLE",
            "message": "AI 模型暂不可用，请稍后重试",
            "retryable": False,
        }
    if any(term in raw for term in ("empty output", "empty content", "空内容")):
        return {
            "code": "AI_EMPTY_OUTPUT",
            "message": "AI 返回空内容，未生成可用结果",
            "retryable": False,
        }
    if any(term in raw for term in ("json", "decode", "parse", "解析")):
        return {
            "code": "AI_INVALID_OUTPUT",
            "message": "AI 返回格式无效，结果未保存",
            "retryable": False,
        }
    if any(term in raw for term in ("validation", "untrusted", "quality", "可信")):
        return {
            "code": "AI_UNTRUSTED_OUTPUT",
            "message": "AI 输出未通过可信度校验，结果未保存",
            "retryable": False,
        }
    if any(
        term in raw
        for term in ("network", "connection", "connect", "unavailable")
    ):
        return {
            "code": "AI_UNAVAILABLE",
            "message": "AI 服务连接失败，请检查网络后重试",
            "retryable": True,
        }
    return {
        "code": "AI_INTERNAL_ERROR",
        "message": "AI 处理失败，请稍后重试",
        "retryable": False,
    }
