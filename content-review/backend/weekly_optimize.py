#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
周报 AI 内核服务

基于本地周报底稿调用 AI，输出结构化运营决策结果。
所有模型调用统一走 ai_router.run_ai_task，本模块不直接读取或暴露 API key。
"""

import hashlib
import json
import os
import re
import uuid
from collections import Counter
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, ValidationError

from ai_goals import format_goal_contract
from ai_output_trust import (
    TRUST_RULES_VERSION,
    build_evidence_bundle,
    classify_ai_error,
    render_trust_prompt_rules,
    validate_claims,
)
from ai_router import run_ai_task

_AUTHORITATIVE_EVIDENCE_UNSET = object()
_SINGLE_CLAIM_LIMIT = 4
_SINGLE_PRIORITY_LIMIT = 2
_SINGLE_CANDIDATE_NOTE_LIMIT = 4
_SINGLE_CANDIDATE_PAIR_LIMIT = 6


class WeeklyTrustClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claimId: str
    claimType: Literal["fact", "inference", "verification"]
    text: str
    capability: Literal[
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
    ]
    accountId: Optional[str]
    noteIds: List[str]
    evidenceQuote: Optional[str]


class WeeklyTrustedAiOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: str
    claims: List[WeeklyTrustClaim]
    limitations: List[str]


def _write_postprocess_log(entry: dict):
    """Write an opt-in structural audit without raw model text or prompt data."""

    path = str(os.environ.get("P28F_WEEKLY_DIAGNOSTIC_PATH") or "").strip()
    if not path:
        return None
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        return None
    return None


def _weekly_goal_id(scope: str, mode: str) -> str:
    if scope == "single":
        return "weekly_single_local_optimize" if mode == "optimize" else "weekly_single_data_review"
    return "weekly_matrix_local_optimize" if mode == "optimize" else "weekly_matrix_data_review"


def _prompt_quote(value: str, limit: int = 32) -> str:
    for line in str(value or "").splitlines():
        text = line.strip()
        if len(text) >= 2:
            return text[:limit]
    return ""


def _single_candidate_notes(evidence_bundle: dict) -> List[dict]:
    """Cover both stronger and weaker observed notes without inventing a label."""

    eligible = [
        note
        for note in evidence_bundle.get("notes") or []
        if note.get("accountId") and _prompt_quote(note.get("title"))
    ]
    indexed = list(enumerate(eligible))

    def view_sort_key(item):
        index, note = item
        views = (note.get("metrics") or {}).get("views")
        return (
            0 if isinstance(views, (int, float)) else 1,
            -(views if isinstance(views, (int, float)) else 0),
            index,
        )

    ranked = [note for _, note in sorted(indexed, key=view_sort_key)]
    selected = []
    for note in ranked[:2] + list(reversed(ranked)):
        if note in selected:
            continue
        selected.append(note)
        if len(selected) >= _SINGLE_CANDIDATE_NOTE_LIMIT:
            break
    return selected


def _single_inference_text(capability: str, quote: str) -> str:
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
    return templates.get(capability, "")


def _single_candidate_specs(note: dict) -> List[tuple]:
    allowed = (note.get("materialEvidence") or {}).get("allowedCapabilities") or {}
    specs = []
    title_quote = _prompt_quote(note.get("title"))
    if title_quote and allowed.get("titleTextObservation"):
        specs.append(("titleTextObservation", title_quote))

    richer_sources = (
        ("bodyTheme", note.get("effectiveBodyText")),
        ("coverVisual", note.get("coverText")),
        ("imageText", note.get("bodyImageText")),
    )
    for capability, source in richer_sources:
        quote = _prompt_quote(source)
        if quote and allowed.get(capability):
            specs.append((capability, quote))
    return specs


def _build_single_strategy_catalog(evidence_bundle: dict) -> dict:
    """Build bounded, P28F-valid strategy pairs from the current evidence only."""

    pairs = []
    for note in _single_candidate_notes(evidence_bundle):
        for capability, quote in _single_candidate_specs(note):
            inference_text = _single_inference_text(capability, quote)
            if not inference_text:
                continue
            pair_index = len(pairs) + 1
            shared = {
                "capability": capability,
                "accountId": note.get("accountId"),
                "noteIds": [note["noteId"]],
                "evidenceQuote": quote,
            }
            pairs.append({
                "candidateId": f"candidate-{pair_index}",
                "claims": [
                    {
                        "claimId": f"candidate-{pair_index}-inference",
                        "claimType": "inference",
                        "text": inference_text,
                        **shared,
                    },
                    {
                        "claimId": f"candidate-{pair_index}-verification",
                        "claimType": "verification",
                        "text": f"建议通过后续内容测试验证“{quote}”",
                        **shared,
                    },
                ],
            })
            if len(pairs) >= _SINGLE_CANDIDATE_PAIR_LIMIT:
                break
        if len(pairs) >= _SINGLE_CANDIDATE_PAIR_LIMIT:
            break
    return {
        "candidatePairs": pairs,
        "selectionLimit": _SINGLE_PRIORITY_LIMIT,
    }


def _claim_value_signature(claim: dict) -> tuple:
    return (
        claim.get("claimType"),
        claim.get("text"),
        claim.get("capability"),
        claim.get("accountId"),
        tuple(claim.get("noteIds") or []),
        claim.get("evidenceQuote"),
    )


def _claim_pair_key(claim: dict) -> tuple:
    return (
        claim.get("capability"),
        claim.get("accountId"),
        tuple(claim.get("noteIds") or []),
        claim.get("evidenceQuote"),
    )


def _apply_single_value_policy(validation: dict, evidence_bundle: dict) -> dict:
    """Keep only complete, evidence-bound candidate pairs selected by the model."""

    catalog = _build_single_strategy_catalog(evidence_bundle)
    candidate_claims = [
        claim
        for pair in catalog["candidatePairs"]
        for claim in pair["claims"]
    ]
    allowed_signatures = {
        _claim_value_signature(claim)
        for claim in candidate_claims
    }
    allowed = [
        claim
        for claim in validation.get("acceptedClaims") or []
        if _claim_value_signature(claim) in allowed_signatures
    ]
    if not allowed:
        result = dict(validation)
        result["valuePolicy"] = {
            "mode": "legacy_safe_fallback",
            "candidatePairCount": len(catalog["candidatePairs"]),
            "p28fAcceptedCount": len(validation.get("acceptedClaims") or []),
            "selectedPairCount": 0,
            "selectedClaimCount": len(validation.get("acceptedClaims") or []),
            "discardedSafeClaimCount": 0,
        }
        return result
    by_pair = {}
    pair_order = []
    for claim in allowed:
        key = _claim_pair_key(claim)
        if key not in by_pair:
            by_pair[key] = {}
            pair_order.append(key)
        by_pair[key].setdefault(claim["claimType"], claim)

    selected = []
    selected_pair_count = 0
    for key in pair_order:
        claims = by_pair[key]
        if "inference" not in claims or "verification" not in claims:
            continue
        selected.extend((claims["inference"], claims["verification"]))
        selected_pair_count += 1
        if selected_pair_count >= _SINGLE_PRIORITY_LIMIT:
            break

    result = dict(validation)
    result["acceptedClaims"] = selected
    result["hasSafeClaims"] = bool(selected)
    result["valuePolicy"] = {
        "mode": "strategy_pairs",
        "candidatePairCount": len(catalog["candidatePairs"]),
        "p28fAcceptedCount": len(validation.get("acceptedClaims") or []),
        "selectedPairCount": selected_pair_count,
        "selectedClaimCount": len(selected),
        "discardedSafeClaimCount": max(
            0,
            len(validation.get("acceptedClaims") or []) - len(selected),
        ),
    }
    return result


def _build_minimal_prompt_example(scope: str, evidence_bundle: dict) -> dict:
    """Build a small, copy-safe example from the current identity whitelist."""

    if scope == "single":
        return {
            "goal": "选择一个或两个证据绑定的下周策略优先级",
            "claims": [],
            "limitations": ["证据不足时减少优先级，不使用本地 KPI 填充 AI 结论"],
        }

    claims = []
    aggregate_facts = _authoritative_aggregate_facts(evidence_bundle)
    if aggregate_facts:
        claims.append({
            "claimId": "aggregate-fact-1",
            "claimType": "fact",
            "text": aggregate_facts[0],
            "capability": "dataFacts",
            "accountId": None,
            "noteIds": [],
            "evidenceQuote": None,
        })

    notes = list(evidence_bundle.get("notes") or [])
    first_note_by_account = {}
    first_body_note = None
    for note in notes:
        account_id = note.get("accountId")
        if account_id and account_id not in first_note_by_account:
            first_note_by_account[account_id] = note
        allowed = (note.get("materialEvidence") or {}).get("allowedCapabilities") or {}
        if (
            first_body_note is None
            and allowed.get("bodyTheme")
            and _prompt_quote(note.get("effectiveBodyText"))
        ):
            first_body_note = note

    for account_id, note in first_note_by_account.items():
        if len(claims) >= 5:
            break
        title_quote = _prompt_quote(note.get("title"))
        if title_quote:
            claims.append({
                "claimId": f"title-fact-{len(claims) + 1}",
                "claimType": "fact",
                "text": f"标题原文为“{title_quote}”",
                "capability": "titleTextObservation",
                "accountId": account_id,
                "noteIds": [note["noteId"]],
                "evidenceQuote": title_quote,
            })

    if first_body_note is not None and len(claims) < 5:
        body_quote = _prompt_quote(first_body_note.get("effectiveBodyText"))
        claims.append({
            "claimId": f"body-fact-{len(claims) + 1}",
            "claimType": "fact",
            "text": f"正文原文包含“{body_quote}”",
            "capability": "bodyTheme",
            "accountId": first_body_note.get("accountId"),
            "noteIds": [first_body_note["noteId"]],
            "evidenceQuote": body_quote,
        })

    for account_id, note in first_note_by_account.items():
        if len(claims) >= 6:
            break
        claims.append({
            "claimId": f"verification-{len(claims) + 1}",
            "claimType": "verification",
            "text": "下一周期继续核对这篇笔记的实际阅读记录",
            "capability": "dataFacts",
            "accountId": account_id,
            "noteIds": [note["noteId"]],
            "evidenceQuote": None,
        })

    return {
        "goal": (
            "核对单账号周期事实并形成待验证动作"
            if scope == "single"
            else "核对矩阵周期事实并形成逐账号待验证动作"
        ),
        "claims": claims,
        "limitations": ["只保留证据包中可机械核对的事实和待验证动作"],
    }


def _build_p28f_prompt(
    scope: str,
    mode: str,
    report_markdown: str,
    metadata: Optional[dict],
    evidence_bundle: dict,
) -> str:
    scope_label = "单账号" if scope == "single" else "矩阵"
    mode_label = "优化已有底稿" if mode == "optimize" else "生成可信周报"
    goal_contract = format_goal_contract(_weekly_goal_id(scope, mode))
    evidence_json = json.dumps(evidence_bundle, ensure_ascii=False, indent=2)
    metadata_json = json.dumps(metadata or {}, ensure_ascii=False, indent=2)
    minimal_example = _build_minimal_prompt_example(scope, evidence_bundle)
    minimal_example_json = json.dumps(minimal_example, ensure_ascii=False, indent=2)
    single_catalog_section = ""
    claim_limit = (
        _SINGLE_CLAIM_LIMIT
        if scope == "single"
        else max(1, len(minimal_example["claims"]))
    )
    single_content_contract = ""
    selection_rules = (
        "13. 优先原样采用下方“本次请求最小合法样例”中的 claim。"
        "无法确认的 claim 直接删除整条，禁止自由扩写。\n"
        "14. 单账号请求的 claims 只能选择并完整复制下方最小合法样例中的 claim 对象，"
        "字段和值都不得改写，也不得新增样例之外的 claim。需要补充的判断只能写入 limitations。"
    )
    example_intro = (
        "该样例已经使用本次证据包中的真实 accountId、noteIds、原文引用和后端汇总。"
        "可以删减，禁止增加样例之外的数字、身份或自由推断。"
        "若删除全部 claims，limitations 必须保留至少一条明确限制。"
    )
    if scope == "single":
        single_catalog_json = json.dumps(
            _build_single_strategy_catalog(evidence_bundle),
            ensure_ascii=False,
            indent=2,
        )
        single_content_contract = f"""
【单账号策略内容分层】
1. AI 只增加一个或两个策略优先级，每个优先级必须完整包含同一候选中的 inference 和 verification 两条 claim。
2. claims 总数最多 {_SINGLE_CLAIM_LIMIT} 条。输出顺序代表优先级，第一对为 P1，第二对为 P2。
3. 单账号 AI 不重复本地周报已经呈现的发布量、总阅读、TOP 排序和标题事实，不输出 fact claim。
4. inference 与 verification 必须绑定同一 accountId、noteId、capability 和 evidenceQuote，禁止拆散候选或平均罗列。
5. 只能从“本次单账号合法策略候选”中完整复制一对或两对 claim，字段和值均不得改写，也不得新增候选外文案。
6. M0 只使用标题候选；正文、封面和 OCR 候选严格服从 allowedCapabilities。
7. 材料或样本不足时保留 limitations，允许只选一对或返回空 claims，禁止用重复事实和泛化建议填满配额。
"""
        selection_rules = (
            "13. 矩阵请求优先原样采用下方“本次请求最小合法样例”中的 claim。"
            "无法确认的 claim 直接删除整条，禁止自由扩写。\n"
            "14. 单账号请求执行上方策略内容分层，并从下方合法策略候选中成对选择。"
            "需要补充的限制只能写入 limitations。"
        )
        example_intro = (
            "矩阵请求可使用该样例。单账号请求以紧随其后的合法策略候选为唯一 claim 白名单。"
            "若删除全部 claims，limitations 必须保留至少一条明确限制。"
        )
        single_catalog_section = f"""

【本次单账号合法策略候选】
单账号请求必须完整复制一个或两个 candidatePairs，并将选中 pair 内的 claim 按原顺序放入顶层 claims 数组。每个 pair 内两条 claim 都要保留，禁止输出 candidateId 或 candidatePairs 字段。候选顺序只保证证据覆盖，最终输出顺序才表示 P1、P2。
{single_catalog_json}"""
    legacy_limit = ""
    if not evidence_bundle.get("notes"):
        legacy_limit = """
【旧调用兼容边界】
本次没有逐篇 evidenceNotes。只允许输出底稿中可以逐字核对的聚合数据事实，以及明确标注的待验证方向。
所有正文、封面、正文图片和跨篇内容能力保持关闭。
聚合事实 claim 使用 accountId:null、noteIds:[]、capability:"dataFacts"。
"""

    return f"""你是复盘神器 v2 的{scope_label}周报可信生成器。

【任务】
{mode_label}。只输出系统证据支持的事实、有限推测和待验证方向。

【内置 goal】
{goal_contract}

{render_trust_prompt_rules()}

{single_content_contract}

【本链路附加硬规则】
1. evidence bundle 中每篇笔记的 materialEvidence、allowedCapabilities、blockedCapabilities、missingMaterials 都必须逐篇执行。
2. M0 不生成正文结构、CTA、节奏、封面视觉或图片内容 claim。
3. M1 只增加已开放的正文能力。
4. M2 只在 coverVisual 开放时生成有限封面推测。
5. M3 只说明图片 OCR 待完成，不猜测图片文字。
6. M4 仍需区分 fact、inference、verification，仍禁止确定性因果。
7. 逐篇内容 claim 每条只绑定一个 noteId。跨篇观察必须拆成多条逐篇 claim；完整聚合数据 fact 使用后端权威汇总并保持 noteIds 为空。一个账号的 noteId 不能进入另一个账号的 claim。
8. 不要求被关闭的模块，不返回静态填充内容。
9. limitations 只描述材料不足、样本不足或需要补充的验证条件。
10. JSON 顶层和 claim 都采用固定字段。任何多余字段都会使整个响应无效。
11. 数据 fact 每条只写一个指标和值。文本 fact 使用固定原文引用句，inference 使用共享规则给出的固定模板，禁止把其他维度内容追加到同一句。
12. claims 最多返回 {claim_limit} 条，每条 text 最多 80 个汉字；limitations 最多 4 条，每条最多 60 个汉字。
{selection_rules}

【严格 JSON 契约】
只输出合法 JSON，并且只输出一个 JSON 对象。
不要输出 Markdown 代码围栏，不要输出解释文字，不要输出 JSON 外的任何前后缀。
所有换行、引号和特殊字符都必须作为 JSON 字符串合法转义。
markdownExport 由后端从验证后的 claims 生成，模型不得返回该字段。
顶层字段严格为：
{{
  "goal": "本次复盘目标",
  "claims": [
    {{
      "claimId": "本次响应内唯一字符串",
      "claimType": "fact|inference|verification",
      "text": "结论文字",
      "capability": "正式 allowedCapabilities 键",
      "accountId": "证据包中的账号 ID，矩阵级聚合事实可为 null",
      "noteIds": ["证据包中的笔记 ID"],
      "evidenceQuote": "文本材料 fact 或 inference 逐字引用的可靠原文；数据事实和 verification 为 null"
    }}
  ],
  "limitations": ["材料或样本限制"]
}}

【本次请求最小合法样例】
{example_intro}
{minimal_example_json}{single_catalog_section}

【请求 metadata】
{metadata_json}

【后端重算后的 P28E evidence bundle】
{evidence_json}
{legacy_limit}

【本地周报底稿】
底稿只承担呈现参考。存在逐篇 evidenceNotes 时，底稿不进入事实权威范围；逐篇结论和聚合数字只能回到 evidence bundle 核对。

{report_markdown}

请直接输出严格 JSON："""


def _build_unified_prompt(
    scope: str,
    mode: str,
    report_markdown: str,
    metadata: Optional[dict] = None,
    evidence_notes: Optional[List[dict]] = None,
    evidence_bundle: Optional[dict] = None,
) -> str:
    """
    构建统一的结构化周报 AI prompt。

    scope: "single" | "matrix"
    mode: "optimize" | "direct_generate"
    """
    trusted_bundle = evidence_bundle or build_evidence_bundle(
        evidence_notes or [],
        known_numbers=[report_markdown],
    )
    return _build_p28f_prompt(
        scope,
        mode,
        report_markdown,
        metadata,
        trusted_bundle,
    )

def _run_weekly_ai(prompt: str) -> dict:
    """统一调用 AI 并返回原始结果字典。"""
    return run_ai_task(
        "weekly_optimize",
        messages=[
            {"role": "system", "content": "你是小红书运营复盘专家，只输出合法 JSON，不输出额外说明。"},
            {"role": "user", "content": prompt},
        ],
        temperature=0,
        max_tokens=8192,
        response_format={"type": "json_object"},
    )


def _clean_ai_markdown_export(text: str) -> str:
    """清理 AI 周报正文中的常见格式残留，保证页面和导出可读。"""
    if not text:
        return ""

    cleaned = str(text).strip()
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"^\s*[*+]\s+", "- ", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\*\*([^*\n]+?)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"__([^_\n]+?)__", r"\1", cleaned)
    cleaned = re.sub(r"(?<=[:：])\s*\*\*", " ", cleaned)
    cleaned = cleaned.replace("**", "").replace("__", "")
    cleaned = re.sub(r"(?<!\*)\*([^*\n]+?)\*(?!\*)", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _extract_single_json_object(content: str) -> dict:
    text = str(content or "").lstrip("\ufeff").strip()
    if not text:
        raise ValueError("empty output")

    fence_match = re.fullmatch(
        r"```(?:json)?\s*(.*?)\s*```",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if fence_match:
        text = fence_match.group(1).strip()

    object_start = text.find("{")
    if object_start < 0:
        raise ValueError("JSON 对象不存在")
    decoder = json.JSONDecoder()
    data, object_end = decoder.raw_decode(text, object_start)
    prefix = text[:object_start].strip()
    suffix = text[object_end:].strip()
    outside = prefix + suffix
    if any(character in outside for character in "{}[]"):
        raise ValueError("响应包含多个或冲突的 JSON 结构")
    if not isinstance(data, dict):
        raise ValueError("JSON 顶层必须为对象")
    return data


def _parse_trusted_output(content: str) -> dict:
    data = _extract_single_json_object(content)
    validated = WeeklyTrustedAiOutput.model_validate(data)
    return validated.model_dump()


def _type_name(value) -> str:
    if value is None:
        return "null"
    return type(value).__name__


def _output_structure_diagnostic(content: str, error=None) -> dict:
    text = str(content or "")
    stripped = text.lstrip("\ufeff").strip()
    entry = {
        "event": "weekly_ai_postprocess",
        "responseHash": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
        "responseChars": len(text),
        "hasBom": text.startswith("\ufeff"),
        "hasCodeFence": stripped.startswith("```") and stripped.endswith("```"),
        "errorType": type(error).__name__ if error is not None else None,
    }
    try:
        data = _extract_single_json_object(content)
    except json.JSONDecodeError:
        entry["failureStage"] = "json_decode"
        return entry
    except (TypeError, ValueError):
        entry["failureStage"] = "response_extraction"
        return entry

    entry["topLevelType"] = _type_name(data)
    if isinstance(data, dict):
        expected_top = {"goal", "claims", "limitations"}
        entry["topLevelFields"] = sorted(data)
        entry["missingTopLevelFields"] = sorted(expected_top - set(data))
        entry["unexpectedTopLevelFields"] = sorted(set(data) - expected_top)
        claims = data.get("claims")
        entry["claimsType"] = _type_name(claims)
        entry["claimCount"] = len(claims) if isinstance(claims, list) else None
        entry["claimShapes"] = [
            {
                "index": index,
                "type": _type_name(claim),
                "fields": sorted(claim) if isinstance(claim, dict) else [],
                "fieldTypes": {
                    key: _type_name(value)
                    for key, value in claim.items()
                } if isinstance(claim, dict) else {},
            }
            for index, claim in enumerate(claims[:20])
        ] if isinstance(claims, list) else []
    entry["failureStage"] = "schema" if error is not None else "parsed"
    if isinstance(error, ValidationError):
        entry["schemaErrors"] = [
            {
                "location": [str(part) for part in item.get("loc") or ()],
                "type": str(item.get("type") or ""),
            }
            for item in error.errors(include_url=False, include_context=False)
        ]
    return entry


def _diagnostic_identifier(value) -> str:
    if value is None or isinstance(value, bool):
        return ""
    return str(value).strip()


def _claim_validation_diagnostics(
    claims: List[dict],
    validation: dict,
    evidence_bundle: dict,
) -> List[dict]:
    """Describe claim validation without recording claim text, IDs, or quotes."""

    notes = list(evidence_bundle.get("notes") or [])
    note_by_id = {
        _diagnostic_identifier(note.get("noteId")): note
        for note in notes
        if _diagnostic_identifier(note.get("noteId"))
    }
    known_accounts = {
        _diagnostic_identifier(value)
        for value in evidence_bundle.get("knownAccountIds") or []
        if _diagnostic_identifier(value)
    }
    dropped_by_index = {
        item.get("index"): list(item.get("codes") or [])
        for item in validation.get("droppedClaims") or []
    }
    diagnostics = []
    for index, claim in enumerate(claims):
        claim = claim if isinstance(claim, dict) else {}
        codes = dropped_by_index.get(index, [])
        account_id = _diagnostic_identifier(claim.get("accountId"))
        note_ids = claim.get("noteIds")
        note_ids = note_ids if isinstance(note_ids, list) else []
        scoped_notes = [
            note_by_id.get(_diagnostic_identifier(note_id))
            for note_id in note_ids
        ]
        note_binding_matches = bool(note_ids) and all(scoped_notes)
        if note_binding_matches and account_id:
            note_binding_matches = all(
                _diagnostic_identifier(note.get("accountId")) == account_id
                for note in scoped_notes
            )
        if not note_ids:
            note_binding_matches = True
        material_levels = sorted({
            str((note.get("materialEvidence") or {}).get("materialLevel") or "")
            for note in scoped_notes
            if note
        } - {""})
        quote_present = bool(str(claim.get("evidenceQuote") or "").strip())
        if not quote_present:
            quote_validation = "not_required"
        elif "EVIDENCE_TEXT_UNGROUNDED" in codes:
            quote_validation = "failed"
        elif codes:
            quote_validation = "not_reached"
        else:
            quote_validation = "passed"
        numeric_codes = {"NULL_AS_ZERO", "UNSUPPORTED_NUMBER"}.intersection(codes)
        diagnostics.append({
            "index": index,
            "claimType": str(claim.get("claimType") or ""),
            "accountBindingMatched": not account_id or account_id in known_accounts,
            "noteBindingMatched": note_binding_matches,
            "materialLevels": material_levels,
            "capabilityGate": "blocked" if "CAPABILITY_BLOCKED" in codes else "passed",
            "evidenceQuoteValidation": quote_validation,
            "numericValidation": "failed" if numeric_codes else "passed",
            "result": "rejected" if codes else "accepted",
            "ruleCodes": codes or ["ACCEPTED"],
        })
    return diagnostics


def _validation_diagnostic(
    validation: dict,
    parsed: Optional[dict] = None,
    evidence_bundle: Optional[dict] = None,
) -> dict:
    drop_codes = Counter(
        code
        for item in validation.get("droppedClaims") or []
        for code in item.get("codes") or []
    )
    fatal_codes = Counter(
        code
        for item in validation.get("fatalViolations") or []
        for code in item.get("codes") or []
    )
    entry = {
        "event": "weekly_ai_postprocess",
        "failureStage": "trusted_validation",
        "acceptedCount": len(validation.get("acceptedClaims") or []),
        "droppedCount": len(validation.get("droppedClaims") or []),
        "fatalCount": len(validation.get("fatalViolations") or []),
        "dropCodeCounts": dict(sorted(drop_codes.items())),
        "fatalCodeCounts": dict(sorted(fatal_codes.items())),
        "hasSafeClaims": bool(validation.get("hasSafeClaims")),
    }
    if parsed is not None and evidence_bundle is not None:
        claims = parsed.get("claims")
        claims = claims if isinstance(claims, list) else []
        limitations = parsed.get("limitations")
        limitations = limitations if isinstance(limitations, list) else []
        entry["claimDiagnostics"] = _claim_validation_diagnostics(
            claims,
            validation,
            evidence_bundle,
        )
        entry["limitations"] = {
            "count": len(limitations),
            "hasMeaningfulValue": any(
                str(item or "").strip()
                for item in limitations
            ),
        }
    return entry


def _server_limitations(evidence_bundle: dict, dropped_claims: List[dict]) -> List[str]:
    notes = evidence_bundle.get("notes") or []
    limitations = []
    if not notes:
        limitations.append("未收到逐篇材料证据，本次只保留可核对的底稿聚合事实")
    else:
        summary = evidence_bundle.get("materialSummary") or {}
        level_counts = summary.get("levelCounts") or {}
        note_count = len(notes)
        if note_count < 3:
            limitations.append(f"当前只有 {note_count} 篇有效样本，聚合规律需要更多样本验证")
        if level_counts.get("M0"):
            limitations.append(
                f"有 {level_counts['M0']} 篇处于 M0，正文、封面和图片内容能力保持关闭"
            )
        if level_counts.get("M3"):
            limitations.append(
                f"有 {level_counts['M3']} 篇处于 M3，正文图片文字需要完成 OCR 后再判断"
            )
        capability_coverage = summary.get("capabilityCoverage") or {}
        if capability_coverage.get("bodyStructure", 0) < note_count:
            limitations.append("正文类结论只覆盖拥有可靠正文且能力开放的笔记")
        if capability_coverage.get("coverVisual", 0) < note_count:
            limitations.append("封面类结论只覆盖拥有可靠封面且能力开放的笔记")
        if capability_coverage.get("imageText", 0) < note_count:
            limitations.append("正文图片文字结论只覆盖 OCR 完整且能力开放的笔记")
    if dropped_claims:
        limitations.append(f"解析层删除了 {len(dropped_claims)} 条越过材料能力的局部结论")
    return list(dict.fromkeys(limitations))


def _account_name_map(evidence_bundle: dict) -> dict:
    result = {}
    for note in evidence_bundle.get("notes") or []:
        account_id = note.get("accountId")
        account_name = str(note.get("accountName") or "").strip()
        if account_id and account_name and account_id not in result:
            result[account_id] = account_name
    return result


def _single_experiment_plan(claim: dict, evidence_bundle: dict) -> Optional[dict]:
    note_ids = list(claim.get("noteIds") or [])
    if len(note_ids) != 1:
        return None
    note = next(
        (
            item
            for item in evidence_bundle.get("notes") or []
            if item.get("noteId") == note_ids[0]
        ),
        None,
    )
    if note is None:
        return None

    capability = claim.get("capability")
    experiment_rules = {
        "titleTextObservation": (
            "标题表达",
            "内容主题、正文结构和发布时段",
            ("coverClickRate", "views", "engagementRate"),
        ),
        "bodyTheme": (
            "正文主题表达",
            "标题、内容形式和发布时段",
            ("views", "collects", "comments"),
        ),
        "bodyStructure": (
            "正文结构",
            "标题、内容主题和发布时段",
            ("views", "collects", "comments"),
        ),
        "bodyOpening": (
            "正文开头表达",
            "标题、内容主题和发布时段",
            ("views", "engagementRate", "comments"),
        ),
        "bodyEnding": (
            "正文结尾表达",
            "标题、内容主题和发布时段",
            ("collects", "comments", "shares"),
        ),
        "bodyCta": (
            "正文 CTA 表达",
            "标题、内容主题和发布时段",
            ("comments", "collects", "shares"),
        ),
        "coverVisual": (
            "封面文字表达",
            "标题、正文和发布时段",
            ("coverClickRate", "views", "engagementRate"),
        ),
        "imageText": (
            "正文图片文字表达",
            "标题、正文主题和发布时段",
            ("views", "collects", "shares"),
        ),
        "jointContentAnalysis": (
            "标题与正文的呼应方式",
            "内容主题、发布时段和其他表达变量",
            ("views", "engagementRate", "collects"),
        ),
    }
    rule = experiment_rules.get(capability)
    if rule is None:
        return None
    changed_variable, controls, preferred_metrics = rule
    metric_labels = {
        "coverClickRate": "封面点击率",
        "views": "阅读",
        "engagementRate": "互动率",
        "collects": "收藏",
        "comments": "评论",
        "shares": "分享",
    }
    note_metrics = note.get("metrics") or {}
    observation_metrics = [
        metric_labels[key]
        for key in preferred_metrics
        if note_metrics.get(key) is not None
    ][:2]
    if not observation_metrics:
        observation_metrics = ["新内容实际阅读与互动记录"]

    title = _prompt_quote(note.get("title"), limit=28) or f"笔记 {note_ids[0]}"
    test_object = f"围绕笔记《{title}》制作的同主题新内容"
    decision_rule = (
        "若测试内容在主要观察指标上高于同周期对照内容，则下一周期保留该变量；"
        "否则停止叠加改动并更换单一变量"
    )
    summary = (
        f"测试对象：{test_object}；改变变量：{changed_variable}；"
        f"保持不变：{controls}；观察指标：{'、'.join(observation_metrics)}；"
        f"决策规则：{decision_rule}。"
    )
    return {
        "testObject": test_object,
        "changedVariable": changed_variable,
        "controls": controls,
        "observationMetrics": observation_metrics,
        "decisionRule": decision_rule,
        "summary": summary,
    }


def _trusted_markdown(
    scope: str,
    claims: List[dict],
    limitations: List[str],
    evidence_bundle: dict,
) -> str:
    title = "单账号运营周报" if scope == "single" else "矩阵运营周报"
    account_names = list(dict.fromkeys(
        str(note.get("accountName") or "").strip()
        for note in evidence_bundle.get("notes") or []
        if str(note.get("accountName") or "").strip()
    ))
    if scope == "single" and account_names:
        title = f"{account_names[0]} 运营周报"

    grouped = {
        "fact": [claim["text"] for claim in claims if claim["claimType"] == "fact"],
        "inference": [claim["text"] for claim in claims if claim["claimType"] == "inference"],
        "verification": [claim["text"] for claim in claims if claim["claimType"] == "verification"],
    }
    sections = [
        ("已证实事实", grouped["fact"], "当前没有可核对的数据事实"),
        ("合理推测", grouped["inference"], "当前材料没有形成可保留的推测"),
        ("待验证方向", grouped["verification"], "当前没有通过校验的待验证方向"),
        ("证据限制", limitations, "当前未记录额外限制"),
    ]
    lines = [f"# {title}", ""]
    for section_title, items, empty_text in sections:
        lines.extend([f"## {section_title}", ""])
        if items:
            lines.extend(f"- {item}" for item in items)
        else:
            lines.append(f"- {empty_text}")
        lines.append("")
    return _clean_ai_markdown_export("\n".join(lines))


def _build_trusted_result_data(
    scope: str,
    validation: dict,
    evidence_bundle: dict,
) -> dict:
    claims = validation["acceptedClaims"]
    limitations = _server_limitations(
        evidence_bundle,
        validation["droppedClaims"],
    )
    facts = [claim["text"] for claim in claims if claim["claimType"] == "fact"]
    inferences = [claim["text"] for claim in claims if claim["claimType"] == "inference"]
    verifications = [
        claim["text"]
        for claim in claims
        if claim["claimType"] == "verification"
    ]
    account_names = _account_name_map(evidence_bundle)
    account_diagnosis = []
    for account_id, account_name in account_names.items():
        account_claims = [
            claim
            for claim in claims
            if claim.get("accountId") == account_id
        ]
        if not account_claims:
            continue
        account_diagnosis.append({
            "accountId": account_id,
            "account": account_name,
            "status": "证据边界已执行",
            "strengths": [],
            "problems": [],
            "evidence": "；".join(
                claim["text"]
                for claim in account_claims
                if claim["claimType"] == "fact"
            ),
        })

    single_value_mode = (validation.get("valuePolicy") or {}).get("mode")
    has_strategy_pairs = (
        scope == "single"
        and single_value_mode == "strategy_pairs"
    )
    next_actions = []
    for claim in claims:
        if claim["claimType"] != "verification":
            continue
        target = account_names.get(claim.get("accountId")) or "报告范围"
        experiment = (
            _single_experiment_plan(claim, evidence_bundle)
            if has_strategy_pairs
            else None
        )
        action = {
            "priority": (
                f"P{len(next_actions) + 1}"
                if has_strategy_pairs
                else "待验证"
            ),
            "targetAccount": target,
            "accountId": claim.get("accountId"),
            "noteIds": list(claim.get("noteIds") or []),
            "action": claim["text"],
            "expectedOutcome": experiment["summary"] if experiment else "",
        }
        if experiment:
            action["experiment"] = {
                key: value
                for key, value in experiment.items()
                if key != "summary"
            }
        next_actions.append(action)

    validation_metrics = [
        {
            "priority": action["priority"],
            "accountId": action["accountId"],
            "noteIds": list(action["noteIds"]),
            "metrics": list(action["experiment"]["observationMetrics"]),
            "decisionRule": action["experiment"]["decisionRule"],
        }
        for action in next_actions
        if action.get("experiment")
    ]
    resource_allocation = [
        {
            "priority": action["priority"],
            "accountId": action["accountId"],
            "noteIds": list(action["noteIds"]),
            "allocation": "先完成该单变量测试，其他候选变量保持不变",
        }
        for action in next_actions
        if action.get("experiment")
    ]

    markdown_export = _trusted_markdown(
        scope,
        claims,
        limitations,
        evidence_bundle,
    )
    public_structured = {
        "trustRulesVersion": TRUST_RULES_VERSION,
        "goal": (
            "核对单账号周期事实并形成待验证动作"
            if scope == "single"
            else "核对矩阵周期事实并形成逐账号待验证动作"
        ),
        "overallJudgement": inferences[0] if inferences else (facts[0] if facts else ""),
        "evidence": facts,
        "rootCauses": [],
        "accountDiagnosis": account_diagnosis,
        "contentDiagnosis": inferences,
        "hotContentReasons": [],
        "topicOpportunities": verifications,
        "riskAccounts": [],
        "nextActions": next_actions,
        "resourceAllocation": resource_allocation,
        "validationMetrics": validation_metrics,
        "facts": facts,
        "inferences": inferences,
        "verificationDirections": verifications,
        "limitations": limitations,
        "claims": claims,
        "markdownExport": markdown_export,
    }
    trust = {
        "trustRulesVersion": TRUST_RULES_VERSION,
        "claims": claims,
        "acceptedClaims": claims,
        "droppedClaims": validation["droppedClaims"],
        "limitations": limitations,
        "evidenceBundle": evidence_bundle,
    }
    if validation.get("valuePolicy"):
        trust["valuePolicy"] = validation["valuePolicy"]
    return {
        "optimizedMarkdown": markdown_export,
        "structured": public_structured,
        "trust": trust,
        "version": "ai",
    }


def _trusted_failure(error_payload: dict) -> dict:
    return {
        "success": False,
        "error": error_payload["message"],
        "errorType": error_payload["code"],
        "retryable": bool(error_payload.get("retryable")),
    }


def _trusted_weekly_metadata(body) -> dict:
    period_label = body.period.label if getattr(body, "period", None) else ""
    metadata = {
        "period": period_label or "",
        "accounts": getattr(body, "accounts", None) or [],
        "style": getattr(body, "style", None) or "",
        "modules": getattr(body, "modules", None) or [],
    }
    metadata.update(getattr(body, "metadata", None) or {})
    return metadata


def _request_has_explicit_evidence_notes(body) -> bool:
    fields_set = getattr(body, "model_fields_set", None)
    if fields_set is None:
        fields_set = getattr(body, "__fields_set__", None)
    if fields_set is not None:
        return "evidenceNotes" in fields_set
    return hasattr(body, "evidenceNotes")


def _format_aggregate_number(value) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _authoritative_aggregate_facts(evidence_bundle: dict) -> List[str]:
    notes = list(evidence_bundle.get("notes") or [])
    if not notes:
        return []
    facts = [f"本周期发布 {len(notes)} 篇"]
    labels = {
        "impressions": "总曝光",
        "views": "总阅读",
        "likes": "总点赞",
        "collects": "总收藏",
        "comments": "总评论",
        "newFollowers": "总涨粉",
        "shares": "总分享",
    }
    for metric, label in labels.items():
        values = [
            (note.get("metrics") or {}).get(metric)
            for note in notes
        ]
        if any(value is None for value in values):
            continue
        facts.append(
            f"本周期{label} {_format_aggregate_number(sum(values))}"
        )
    return facts


def _generate_trusted_weekly(
    body,
    mode: str,
    authoritative_evidence_notes=_AUTHORITATIVE_EVIDENCE_UNSET,
    runner=None,
) -> dict:
    run_id = uuid.uuid4().hex[:16]
    scope = str(getattr(body, "scope", "") or "").strip()
    if scope not in {"single", "matrix"}:
        return _trusted_failure({
            "code": "AI_INVALID_REQUEST",
            "message": "周报范围无效",
            "retryable": False,
        })
    report_markdown = str(getattr(body, "reportMarkdown", "") or "")
    if not report_markdown.strip():
        return _trusted_failure({
            "code": "AI_INVALID_REQUEST",
            "message": "周报底稿为空，无法生成",
            "retryable": False,
        })

    has_evidence_field = _request_has_explicit_evidence_notes(body)
    if (
        has_evidence_field
        and authoritative_evidence_notes is _AUTHORITATIVE_EVIDENCE_UNSET
    ):
        return _trusted_failure({
            "code": "AI_INVALID_EVIDENCE",
            "message": "逐篇材料证据未通过后端身份核对，未发起 AI 请求",
            "retryable": False,
        })
    raw_evidence_notes = (
        authoritative_evidence_notes
        if has_evidence_field
        else []
    )
    if has_evidence_field and raw_evidence_notes == []:
        return _trusted_failure({
            "code": "AI_NO_EVIDENCE",
            "message": "当前没有可用笔记，未发起 AI 请求",
            "retryable": False,
        })
    if has_evidence_field and not isinstance(raw_evidence_notes, (list, tuple)):
        return _trusted_failure({
            "code": "AI_INVALID_EVIDENCE",
            "message": "逐篇材料证据格式无效，未发起 AI 请求",
            "retryable": False,
        })
    try:
        if has_evidence_field:
            initial_bundle = build_evidence_bundle(raw_evidence_notes)
            authoritative_facts = _authoritative_aggregate_facts(initial_bundle)
            evidence_bundle = build_evidence_bundle(
                raw_evidence_notes,
                known_numbers=authoritative_facts,
            )
            validation_known_numbers = authoritative_facts
        else:
            validation_known_numbers = [report_markdown]
            evidence_bundle = build_evidence_bundle(
                [],
                known_numbers=validation_known_numbers,
            )
    except (TypeError, ValueError):
        return _trusted_failure({
            "code": "AI_INVALID_EVIDENCE",
            "message": "逐篇材料证据格式无效，未发起 AI 请求",
            "retryable": False,
        })
    if has_evidence_field and evidence_bundle["invalidNotes"]:
        return _trusted_failure({
            "code": "AI_INVALID_EVIDENCE",
            "message": "逐篇材料证据缺少稳定身份，未发起 AI 请求",
            "retryable": False,
        })

    prompt = _build_unified_prompt(
        scope,
        mode,
        report_markdown,
        _trusted_weekly_metadata(body),
        evidence_bundle=evidence_bundle,
    )
    try:
        result = (runner or _run_weekly_ai)(prompt)
    except Exception as exc:
        if runner is not None:
            raise  # Durable runner owns persistence; storage failures must survive for recovery.
        return _trusted_failure(classify_ai_error(exc))
    if not result.get("ok"):
        return _trusted_failure(classify_ai_error(
            result.get("error_type")
            or result.get("error")
            or "AI unavailable"
        ))
    content = str(result.get("content") or "")
    if not content.strip():
        return _trusted_failure({
            "code": "AI_EMPTY_OUTPUT",
            "message": "AI 返回空内容，未能生成结构化周报",
            "retryable": False,
        })

    try:
        parsed = _parse_trusted_output(content)
    except (json.JSONDecodeError, ValidationError, ValueError, TypeError) as exc:
        diagnostic = _output_structure_diagnostic(content, exc)
        diagnostic.update({
            "runId": run_id,
            "scope": scope,
            "mode": mode,
            "result": "rejected",
        })
        _write_postprocess_log(diagnostic)
        return _trusted_failure({
            "code": "AI_INVALID_OUTPUT",
            "message": "AI 返回的结构化结果解析失败；AI 周报未通过质量检查，结果未保存",
            "retryable": False,
        })

    p28f_validation = validate_claims(
        parsed["claims"],
        evidence_bundle,
        known_numbers=validation_known_numbers,
    )
    validation = (
        _apply_single_value_policy(p28f_validation, evidence_bundle)
        if scope == "single"
        else p28f_validation
    )
    empty_claims_with_limitations = bool(
        not parsed["claims"]
        and any(str(item or "").strip() for item in parsed["limitations"])
    )
    diagnostic = _validation_diagnostic(
        p28f_validation,
        parsed,
        evidence_bundle,
    )
    if scope == "single":
        diagnostic["p28fAcceptedCount"] = diagnostic["acceptedCount"]
        diagnostic["acceptedCount"] = len(validation["acceptedClaims"])
        diagnostic["singleValuePolicy"] = validation.get("valuePolicy") or {}
    diagnostic.update({
        "runId": run_id,
        "scope": scope,
        "mode": mode,
        "result": "accepted",
        "emptyClaimsWithLimitations": empty_claims_with_limitations,
    })
    if (
        validation["hasFatalViolations"]
        or (not validation["hasSafeClaims"] and not empty_claims_with_limitations)
    ):
        diagnostic["result"] = "rejected"
        _write_postprocess_log(diagnostic)
        return _trusted_failure(classify_ai_error("untrusted validation output"))

    _write_postprocess_log(diagnostic)

    return {
        "success": True,
        "data": _build_trusted_result_data(
            scope,
            validation,
            evidence_bundle,
        ),
    }


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 对外接口
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def optimize_weekly_report(
    body,
    authoritative_evidence_notes=_AUTHORITATIVE_EVIDENCE_UNSET,
):
    """
    对本地周报 markdown 进行 AI 优化，返回结构化决策结果。

    body 字段：
      scope: str
      reportMarkdown: str
      period: dict
      accounts: list
      style: str
      modules: list
      metadata: dict
    """
    return _generate_trusted_weekly(
        body,
        "optimize",
        authoritative_evidence_notes=authoritative_evidence_notes,
    )

def direct_generate_weekly_report(
    body,
    authoritative_evidence_notes=_AUTHORITATIVE_EVIDENCE_UNSET,
):
    """
    基于本地周报底稿/数据摘要，直接 AI 生成结构化决策结果。

    body 字段与 optimize_weekly_report 相同。
    """
    return _generate_trusted_weekly(
        body,
        "direct_generate",
        authoritative_evidence_notes=authoritative_evidence_notes,
    )
