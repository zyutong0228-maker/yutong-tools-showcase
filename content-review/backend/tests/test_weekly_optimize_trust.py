#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import weekly_optimize
from material_evidence import evaluate_material_evidence


TRUST_RULES_VERSION = "p28f-v1"


def make_evidence_note(
    level,
    *,
    note_id,
    account_id="account-1",
    account_name="示例账号A",
    views=120,
):
    definitions = {
        "M0": {
            "title": "只有标题的笔记",
            "content": "",
            "content_type": "图文",
            "cover_url": "",
            "source_evidence": {},
        },
        "M1": {
            "title": "有可靠正文的笔记",
            "content": "先记录孩子的计算错误，再按题型整理错题，最后复盘检查步骤。",
            "content_type": "图文",
            "cover_url": "",
            "source_evidence": {},
        },
        "M2": {
            "title": "正文和可靠封面齐全的笔记",
            "content": "开头说明常见计算错误，正文列出三个检查步骤，结尾提醒记录结果。",
            "content_type": "图文",
            "cover_url": "https://img.example/verified-cover.jpg",
            "source_evidence": {
                "cover_role": "cover",
                "cover_source": "official_metadata",
                "cover_confirmed": True,
            },
        },
        "M3": {
            "title": "正文图片等待 OCR 的笔记",
            "content": (
                "【页面描述】\n[未识别正文]\n\n"
                "【正文图片 OCR】\n图片1：[未执行]\n\n"
                "【采集状态】\nOCR待处理"
            ),
            "content_type": "长文",
            "cover_url": "",
            "source_evidence": {
                "body_image_urls": ["https://img.example/body-pending.jpg"],
            },
        },
        "M4": {
            "title": "完整正文图片笔记",
            "content": (
                "【页面描述】\n孩子计算总出错，可以先检查三个习惯。\n\n"
                "【封面 OCR】\n计算检查清单\n\n"
                "【正文图片 OCR】\n"
                "图片1：第一步记录错误题型。\n"
                "图片2：第二步核对计算步骤。\n\n"
                "【采集状态】\nOCR已完成"
            ),
            "content_type": "长文",
            "cover_url": "https://img.example/verified-cover.jpg",
            "source_evidence": {
                "body_image_urls": [
                    "https://img.example/body-1.jpg",
                    "https://img.example/body-2.jpg",
                ],
                "cover_role": "cover",
                "cover_source": "official_metadata",
                "cover_confirmed": True,
            },
        },
    }
    definition = definitions[level]
    raw_note = {
        "id": note_id,
        "account_id": account_id,
        "title": definition["title"],
        "content": definition["content"],
        "content_type": definition["content_type"],
        "cover_url": definition["cover_url"],
    }
    material = evaluate_material_evidence(
        raw_note,
        definition["source_evidence"],
    )
    if material["materialLevel"] != level:
        raise AssertionError(
            f"测试夹具期望 {level}，实际得到 {material['materialLevel']}"
        )
    return {
        "noteId": note_id,
        "accountId": account_id,
        "accountName": account_name,
        "title": definition["title"],
        "content": definition["content"],
        "contentType": definition["content_type"],
        "coverUrl": definition["cover_url"],
        "sourceEvidence": definition["source_evidence"],
        "metrics": {
            "views": views,
            "likes": 8,
            "saves": 5,
            "comments": 2,
        },
        "materialEvidence": material,
    }


def make_body(
    evidence_notes,
    *,
    scope="single",
    include_evidence_notes=True,
    report_markdown=None,
):
    account_names = list(
        dict.fromkeys(item["accountName"] for item in evidence_notes)
    )
    if not account_names:
        account_names = ["示例账号A"]
    if report_markdown is None:
        report_markdown = (
            "# 示例账号A 运营周报\n"
            "## 关键数据\n"
            "- 笔记《只有标题的笔记》阅读 120\n"
        )
    values = {
        "scope": scope,
        "reportMarkdown": report_markdown,
        "period": SimpleNamespace(label="2026-07-06 至 2026-07-12"),
        "accounts": account_names,
        "style": "直接复盘",
        "modules": [],
        "metadata": {},
    }
    if include_evidence_notes:
        values["evidenceNotes"] = evidence_notes
    return SimpleNamespace(**values)


def make_claim(
    claim_id,
    *,
    claim_type="fact",
    capability="dataFacts",
    text="笔记《只有标题的笔记》阅读 120",
    account_id="account-1",
    account_name="示例账号A",
    note_ids=None,
    evidence_quote=None,
):
    return {
        "claimId": claim_id,
        "claimType": claim_type,
        "capability": capability,
        "text": text,
        "accountId": account_id,
        "noteIds": [
            str(value)
            for value in ([101] if note_ids is None else note_ids)
        ],
        "evidenceQuote": evidence_quote,
    }


def matrix_markdown():
    return (
        "# 矩阵运营周报\n\n"
        "## 整体诊断\n"
        "账号甲笔记阅读 120，账号乙笔记阅读 240。\n\n"
        "## 核心指标\n"
        "- 纳入账号 2 个\n\n"
        "## 账号分层\n"
        "当前只保留逐账号事实，不生成跨账号原因。\n\n"
        "## 下周动作\n"
        "1. 分账号核对下一周期的实际阅读记录。\n"
    )


def make_structured(
    claims=None,
    *,
    limitations=None,
):
    if claims is None:
        claims = [
            make_claim(
                "claim-fact-1",
                text="笔记《只有标题的笔记》阅读 120",
            ),
            make_claim(
                "claim-verify-1",
                claim_type="verification",
                text="下一周期继续核对这篇笔记的实际阅读记录",
            ),
        ]
    return {
        "goal": "核对本周期可验证的运营事实",
        "claims": claims,
        "limitations": (
            ["逐篇结论受材料能力和证据范围限制"]
            if limitations is None
            else limitations
        ),
    }


class WeeklyTrustGateTest(unittest.TestCase):
    maxDiff = None

    def run_fake(self, body, *, payload=None, raw_content=None):
        calls = []
        if raw_content is None:
            raw_content = json.dumps(payload, ensure_ascii=False)

        def fake_run(prompt):
            calls.append(prompt)
            return {
                "ok": True,
                "content": raw_content,
                "provider": "fake",
                "model": "fake-weekly-trust",
            }

        with patch.object(
            weekly_optimize,
            "_run_weekly_ai",
            side_effect=fake_run,
        ), patch.object(weekly_optimize, "_write_postprocess_log"):
            kwargs = {}
            if hasattr(body, "evidenceNotes"):
                kwargs["authoritative_evidence_notes"] = body.evidenceNotes
            result = weekly_optimize.direct_generate_weekly_report(body, **kwargs)
        return result, calls

    def assert_failed_without_report(self, result):
        self.assertFalse(result.get("success"), result)
        self.assertFalse(result.get("data"), result)
        self.assertNotIn("optimizedMarkdown", result)
        self.assertNotIn("structured", result)

    def trust_from(self, result):
        self.assertTrue(result.get("success"), result)
        data = result.get("data") or {}
        trust = data.get("trust")
        self.assertIsInstance(trust, dict, result)
        self.assertEqual(trust.get("trustRulesVersion"), TRUST_RULES_VERSION)
        for key in (
            "claims",
            "droppedClaims",
            "limitations",
            "evidenceBundle",
        ):
            self.assertIn(key, trust)
        return trust

    def test_prompt_contains_formal_material_contract_and_stable_ids(self):
        notes = [
            make_evidence_note(
                level,
                note_id=note_id,
                views=100 + index * 10,
            )
            for index, (level, note_id) in enumerate(
                (
                    ("M0", 101),
                    ("M1", 102),
                    ("M2", 103),
                    ("M3", 104),
                    ("M4", 105),
                )
            )
        ]
        claims = [
            make_claim(
                "m0-fact",
                note_ids=[101],
                text="笔记《只有标题的笔记》阅读 100",
            ),
            make_claim(
                "m1-body",
                claim_type="fact",
                capability="bodyStructure",
                note_ids=[102],
                text="正文原文包含“先记录孩子的计算错误”",
                evidence_quote="先记录孩子的计算错误",
            ),
            make_claim(
                "m2-cover",
                claim_type="fact",
                capability="coverVisual",
                note_ids=[103],
                text="可靠封面材料已确认",
            ),
            make_claim(
                "m3-title",
                claim_type="fact",
                capability="titleTextObservation",
                note_ids=[104],
                text="标题原文为《正文图片等待 OCR 的笔记》",
                evidence_quote="正文图片等待 OCR 的笔记",
            ),
            make_claim(
                "m4-image-text",
                claim_type="fact",
                capability="imageText",
                note_ids=[105],
                text="正文图片 OCR 原文包含“第一步记录错误题型”",
                evidence_quote="第一步记录错误题型",
            ),
        ]
        result, calls = self.run_fake(
            make_body(notes),
            payload=make_structured(claims),
        )

        self.assertEqual(len(calls), 1)
        prompt = calls[0]
        for required in (
            "materialEvidence",
            "allowedCapabilities",
            "blockedCapabilities",
            "missingMaterials",
            "accountId",
            "noteId",
            "claimType",
            "fact",
            "inference",
            "verification",
        ):
            self.assertIn(required, prompt)
        for required_schema_field in (
            '"goal"',
            '"claims"',
            '"limitations"',
            '"claimId"',
            '"claimType"',
            '"capability"',
            '"text"',
            '"accountId"',
            '"noteIds"',
        ):
            self.assertIn(required_schema_field, prompt)
        for removed_model_field in (
            '"overallJudgement"',
            '"markdownExport"',
            '"rootCauses"',
            '"accountDiagnosis"',
            '"contentDiagnosis"',
            '"hotContentReasons"',
            '"nextActions"',
        ):
            self.assertNotIn(removed_model_field, prompt)
        for note_id in (101, 102, 103, 104, 105):
            self.assertIn(str(note_id), prompt)
        for level in ("M0", "M1", "M2", "M3", "M4"):
            self.assertIn(f'"materialLevel": "{level}"', prompt)
        self.assertNotIn("爆款复盘", prompt)
        self.assertNotIn('"hotContentReasons"', prompt)
        self.assertIn("跨篇观察必须拆成多条逐篇 claim", prompt)
        self.assertIn("完整聚合数据 fact 使用后端权威汇总并保持 noteIds 为空", prompt)
        self.assertRegex(
            prompt,
            r"TOP[^\n]{0,80}(?:禁止|不得)[^\n]{0,40}爆款",
        )

        trust = self.trust_from(result)
        bundle_notes = trust["evidenceBundle"]["notes"]
        by_id = {item["noteId"]: item for item in bundle_notes}
        self.assertEqual(set(by_id), {"101", "102", "103", "104", "105"})
        self.assertFalse(
            by_id["101"]["materialEvidence"]["allowedCapabilities"]["bodyStructure"]
        )
        self.assertTrue(
            by_id["102"]["materialEvidence"]["allowedCapabilities"]["bodyStructure"]
        )
        self.assertTrue(
            by_id["103"]["materialEvidence"]["allowedCapabilities"]["coverVisual"]
        )
        self.assertFalse(
            by_id["103"]["materialEvidence"]["allowedCapabilities"]["imageText"]
        )
        self.assertFalse(
            by_id["104"]["materialEvidence"]["allowedCapabilities"]["bodyStructure"]
        )
        self.assertTrue(
            by_id["105"]["materialEvidence"]["allowedCapabilities"]["imageText"]
        )
        self.assertFalse(
            by_id["105"]["materialEvidence"]["allowedCapabilities"][
                "causalAttribution"
            ]
        )

    def test_matrix_scope_accepts_capability_backed_m0_to_m4_claims(self):
        definitions = (
            ("M0", 101, "account-0", "账号甲", 100),
            ("M1", 102, "account-1", "账号乙", 110),
            ("M2", 103, "account-2", "账号丙", 120),
            ("M3", 104, "account-3", "账号丁", 130),
            ("M4", 105, "account-4", "账号戊", 140),
        )
        notes = [
            make_evidence_note(
                level,
                note_id=note_id,
                account_id=account_id,
                account_name=account_name,
                views=views,
            )
            for level, note_id, account_id, account_name, views in definitions
        ]
        claims = [
            make_claim(
                "matrix-m0-fact",
                text="账号甲笔记阅读 100",
                account_id="account-0",
                note_ids=[101],
            ),
            make_claim(
                "matrix-m1-body",
                capability="bodyStructure",
                text="正文原文包含“先记录孩子的计算错误”",
                account_id="account-1",
                note_ids=[102],
                evidence_quote="先记录孩子的计算错误",
            ),
            make_claim(
                "matrix-m2-cover",
                capability="coverVisual",
                text="可靠封面材料已确认",
                account_id="account-2",
                note_ids=[103],
            ),
            make_claim(
                "matrix-m3-title",
                capability="titleTextObservation",
                text="标题原文为《正文图片等待 OCR 的笔记》",
                account_id="account-3",
                note_ids=[104],
                evidence_quote="正文图片等待 OCR 的笔记",
            ),
            make_claim(
                "matrix-m4-image",
                capability="imageText",
                text="正文图片 OCR 原文包含“第一步记录错误题型”",
                account_id="account-4",
                note_ids=[105],
                evidence_quote="第一步记录错误题型",
            ),
        ]

        result, calls = self.run_fake(
            make_body(
                notes,
                scope="matrix",
                report_markdown=matrix_markdown(),
            ),
            payload=make_structured(claims),
        )

        self.assertEqual(len(calls), 1)
        trust = self.trust_from(result)
        self.assertEqual(
            {item["claimId"] for item in trust["claims"]},
            {item["claimId"] for item in claims},
        )
        self.assertEqual(trust["droppedClaims"], [])
        self.assertEqual(
            {
                item["noteId"]: item["materialEvidence"]["materialLevel"]
                for item in trust["evidenceBundle"]["notes"]
            },
            {
                "101": "M0",
                "102": "M1",
                "103": "M2",
                "104": "M3",
                "105": "M4",
            },
        )

    def test_m3_image_text_claim_is_removed_for_single_and_matrix_scopes(self):
        cases = [
            (
                "single",
                [
                    make_evidence_note(
                        "M3",
                        note_id=104,
                        account_id="account-1",
                        account_name="账号甲",
                    ),
                ],
                None,
            ),
            (
                "matrix",
                [
                    make_evidence_note(
                        "M3",
                        note_id=104,
                        account_id="account-1",
                        account_name="账号甲",
                    ),
                    make_evidence_note(
                        "M0",
                        note_id=205,
                        account_id="account-2",
                        account_name="账号乙",
                        views=80,
                    ),
                ],
                matrix_markdown(),
            ),
        ]

        for scope, notes, report_markdown in cases:
            with self.subTest(scope=scope):
                safe = make_claim(
                    f"{scope}-m3-title",
                    capability="titleTextObservation",
                    text="标题原文为《正文图片等待 OCR 的笔记》",
                    account_id="account-1",
                    note_ids=[104],
                    evidence_quote="正文图片等待 OCR 的笔记",
                )
                blocked = make_claim(
                    f"{scope}-m3-image",
                    capability="imageText",
                    text="正文图片文字包含检查步骤",
                    account_id="account-1",
                    note_ids=[104],
                )
                result, _ = self.run_fake(
                    make_body(
                        notes,
                        scope=scope,
                        report_markdown=report_markdown,
                    ),
                    payload=make_structured([safe, blocked]),
                )

                trust = self.trust_from(result)
                self.assertEqual(
                    [item["claimId"] for item in trust["claims"]],
                    [safe["claimId"]],
                )
                self.assertEqual(
                    trust["droppedClaims"][0]["claimId"],
                    blocked["claimId"],
                )
                self.assertEqual(
                    trust["droppedClaims"][0]["codes"],
                    ["CAPABILITY_BLOCKED"],
                )
                self.assertNotIn(
                    blocked["text"],
                    json.dumps(result["data"], ensure_ascii=False),
                )

    def test_m0_accepts_facts_without_body_cover_image_or_cta_output(self):
        note = make_evidence_note("M0", note_id=101)
        result, _ = self.run_fake(
            make_body([note]),
            payload=make_structured(
                claims=[
                    make_claim(
                        "m0-fact",
                        note_ids=[101],
                        text="笔记《只有标题的笔记》阅读 120",
                    ),
                    make_claim(
                        "m0-verify",
                        claim_type="verification",
                        note_ids=[101],
                        text="补充可靠正文后再核对正文结构",
                    ),
                ]
            ),
        )

        trust = self.trust_from(result)
        self.assertEqual(
            {item["claimId"] for item in trust["claims"]},
            {"m0-fact", "m0-verify"},
        )
        rendered = json.dumps(result["data"], ensure_ascii=False)
        for unsupported_conclusion in (
            "正文开头有效",
            "CTA 有效",
            "封面视觉有效",
            "图片文字有效",
        ):
            self.assertNotIn(unsupported_conclusion, rendered)
        self.assertTrue(trust["limitations"])

    def test_m0_and_m4_claims_are_isolated_and_one_blocked_claim_is_dropped(self):
        m0 = make_evidence_note(
            "M0",
            note_id=101,
            account_id="account-1",
            account_name="账号甲",
            views=120,
        )
        m4 = make_evidence_note(
            "M4",
            note_id=204,
            account_id="account-2",
            account_name="账号乙",
            views=240,
        )
        claims = [
            make_claim(
                "m0-fact",
                text="账号甲笔记阅读 120",
                account_id="account-1",
                account_name="账号甲",
                note_ids=[101],
            ),
            make_claim(
                "m0-body-overreach",
                claim_type="inference",
                capability="bodyStructure",
                text="从现有样本看，账号甲正文可能采用三段递进结构",
                account_id="account-1",
                account_name="账号甲",
                note_ids=[101],
            ),
            make_claim(
                "m4-image-safe",
                claim_type="fact",
                capability="imageText",
                text="正文图片 OCR 原文包含“第一步记录错误题型”",
                account_id="account-2",
                account_name="账号乙",
                note_ids=[204],
                evidence_quote="第一步记录错误题型",
            ),
        ]
        payload = make_structured(claims)
        result, _ = self.run_fake(
            make_body(
                [m0, m4],
                scope="matrix",
                report_markdown=matrix_markdown(),
            ),
            payload=payload,
        )

        trust = self.trust_from(result)
        self.assertEqual(
            {item["claimId"] for item in trust["claims"]},
            {"m0-fact", "m4-image-safe"},
        )
        self.assertEqual(
            {item["claimId"] for item in trust["droppedClaims"]},
            {"m0-body-overreach"},
        )
        self.assertNotIn(
            "账号甲正文可能采用三段递进结构",
            json.dumps(result["data"], ensure_ascii=False),
        )

    def test_safe_multi_account_claims_keep_their_own_account_and_note_ids(self):
        account_1 = make_evidence_note(
            "M4",
            note_id=101,
            account_id="account-1",
            account_name="账号甲",
            views=120,
        )
        account_2 = make_evidence_note(
            "M4",
            note_id=204,
            account_id="account-2",
            account_name="账号乙",
            views=240,
        )
        claims = [
            make_claim(
                "account-1-fact",
                text="账号甲笔记阅读 120",
                account_id="account-1",
                account_name="账号甲",
                note_ids=[101],
            ),
            make_claim(
                "account-2-fact",
                text="账号乙笔记阅读 240",
                account_id="account-2",
                account_name="账号乙",
                note_ids=[204],
            ),
        ]
        payload = make_structured(claims)
        result, _ = self.run_fake(
            make_body(
                [account_1, account_2],
                scope="matrix",
                report_markdown=matrix_markdown(),
            ),
            payload=payload,
        )

        trust = self.trust_from(result)
        refs = {
            item["claimId"]: (item["accountId"], item["noteIds"])
            for item in trust["claims"]
        }
        self.assertEqual(refs["account-1-fact"], ("account-1", ["101"]))
        self.assertEqual(refs["account-2-fact"], ("account-2", ["204"]))

    def test_forbidden_semantics_and_identity_conflicts_reject_whole_output(self):
        m4_account_1 = make_evidence_note(
            "M4",
            note_id=101,
            account_id="account-1",
            account_name="账号甲",
            views=120,
        )
        m4_account_2 = make_evidence_note(
            "M4",
            note_id=204,
            account_id="account-2",
            account_name="账号乙",
            views=240,
        )
        body = make_body(
            [m4_account_1, m4_account_2],
            scope="matrix",
            report_markdown=matrix_markdown(),
        )
        cases = {
            "top_as_viral": make_claim(
                "unsafe-viral",
                claim_type="inference",
                capability="titleTextObservation",
                text="账号甲的 TOP 排名证明这篇内容属于爆款",
                account_id="account-1",
                account_name="账号甲",
                note_ids=[101],
            ),
            "invented_number": make_claim(
                "unsafe-number",
                text="账号甲笔记阅读 999",
                account_id="account-1",
                account_name="账号甲",
                note_ids=[101],
            ),
            "unknown_account": make_claim(
                "unsafe-account",
                text="未知账号笔记阅读 120",
                account_id="account-unknown",
                account_name="未知账号",
                note_ids=[101],
            ),
            "unknown_note": make_claim(
                "unsafe-note",
                text="账号甲笔记阅读 120",
                account_id="account-1",
                account_name="账号甲",
                note_ids=[999],
            ),
            "cross_account_note": make_claim(
                "unsafe-cross-account",
                text="账号甲笔记阅读 240",
                account_id="account-1",
                account_name="账号甲",
                note_ids=[204],
            ),
            "deterministic_causality": make_claim(
                "unsafe-cause",
                claim_type="inference",
                capability="coverVisual",
                text="封面颜色直接导致账号甲阅读增长，因果关系已经确定",
                account_id="account-1",
                account_name="账号甲",
                note_ids=[101],
            ),
        }
        safe_claim = make_claim(
            "safe-account-1",
            text="账号甲笔记阅读 120",
            account_id="account-1",
            account_name="账号甲",
            note_ids=[101],
        )

        for name, unsafe_claim in cases.items():
            with self.subTest(name=name):
                payload = make_structured(
                    [safe_claim, unsafe_claim],
                )
                result, _ = self.run_fake(body, payload=payload)
                self.assert_failed_without_report(result)
                self.assertIn("可信度校验", result.get("error", ""))

    def test_null_metric_cannot_be_rewritten_as_zero(self):
        null_note = make_evidence_note(
            "M0",
            note_id=101,
            account_id="account-1",
            account_name="账号甲",
            views=None,
        )
        safe_note = make_evidence_note(
            "M4",
            note_id=204,
            account_id="account-2",
            account_name="账号乙",
            views=240,
        )
        metric_text = "账号甲笔记阅读 0"
        payload = make_structured(
            claims=[
                make_claim(
                    "null-as-zero",
                    text=metric_text,
                    account_id="account-1",
                    account_name="账号甲",
                    note_ids=[101],
                ),
                make_claim(
                    "safe-account-2",
                    text="账号乙笔记阅读 240",
                    account_id="account-2",
                    account_name="账号乙",
                    note_ids=[204],
                ),
            ],
        )
        body = make_body(
            [null_note, safe_note],
            scope="matrix",
            report_markdown=matrix_markdown(),
        )

        result, _ = self.run_fake(body, payload=payload)

        self.assert_failed_without_report(result)
        self.assertIn("可信度校验", result.get("error", ""))

    def test_extra_or_missing_json_fields_are_rejected(self):
        account_1 = make_evidence_note(
            "M0",
            note_id=101,
            account_id="account-1",
            account_name="账号甲",
            views=120,
        )
        account_2 = make_evidence_note(
            "M4",
            note_id=204,
            account_id="account-2",
            account_name="账号乙",
            views=240,
        )
        body = make_body(
            [account_1, account_2],
            scope="matrix",
            report_markdown=matrix_markdown(),
        )
        safe_claims = [
            make_claim(
                "account-1-fact",
                text="账号甲笔记阅读 120",
                account_id="account-1",
                account_name="账号甲",
                note_ids=[101],
            ),
            make_claim(
                "account-2-fact",
                text="账号乙笔记阅读 240",
                account_id="account-2",
                account_name="账号乙",
                note_ids=[204],
            ),
        ]
        cases = {}

        extra_top_level = make_structured(copy.deepcopy(safe_claims))
        extra_top_level["unexpectedField"] = "不在契约内"
        cases["extra_top_level"] = extra_top_level

        missing_claims = make_structured(copy.deepcopy(safe_claims))
        del missing_claims["claims"]
        cases["missing_claims"] = missing_claims

        missing_limitations = make_structured(copy.deepcopy(safe_claims))
        del missing_limitations["limitations"]
        cases["missing_limitations"] = missing_limitations

        missing_goal = make_structured(copy.deepcopy(safe_claims))
        del missing_goal["goal"]
        cases["missing_goal"] = missing_goal

        extra_claim_field = make_structured(copy.deepcopy(safe_claims))
        extra_claim_field["claims"][0]["accountName"] = "账号甲"
        cases["extra_claim_field"] = extra_claim_field

        missing_claim_field = make_structured(copy.deepcopy(safe_claims))
        del missing_claim_field["claims"][0]["noteIds"]
        cases["missing_claim_field"] = missing_claim_field

        for name, payload in cases.items():
            with self.subTest(name=name):
                result, _ = self.run_fake(body, payload=payload)
                self.assert_failed_without_report(result)
                self.assertIn("结构化结果解析失败", result.get("error", ""))

    def test_empty_non_json_and_truncated_json_never_return_a_complete_report(self):
        note = make_evidence_note("M0", note_id=101)
        body = make_body([note])
        cases = {
            "empty": "   ",
            "non_json": "本周表现稳定，建议继续观察。",
            "truncated_json": '{"goal":"核对事实","claims":[',
        }

        for name, raw_content in cases.items():
            with self.subTest(name=name):
                result, _ = self.run_fake(body, raw_content=raw_content)
                self.assert_failed_without_report(result)

    def test_timeout_and_exception_are_redacted_for_single_and_matrix(self):
        scopes = [
            make_body([make_evidence_note("M0", note_id=101)]),
            make_body(
                [
                    make_evidence_note("M0", note_id=101, account_id="account-1"),
                    make_evidence_note("M4", note_id=204, account_id="account-2"),
                ],
                scope="matrix",
                report_markdown=matrix_markdown(),
            ),
        ]
        failures = [
            (
                TimeoutError("Authorization Bearer sk-secret-timeout"),
                "AI_TIMEOUT",
                "AI 请求超时，请稍后重试",
            ),
            (
                RuntimeError("private database path sk-secret-error"),
                "AI_INTERNAL_ERROR",
                "AI 处理失败，请稍后重试",
            ),
        ]

        for body in scopes:
            for error, code, message in failures:
                with self.subTest(scope=body.scope, code=code), patch.object(
                    weekly_optimize,
                    "_run_weekly_ai",
                    side_effect=error,
                ):
                    result = weekly_optimize.direct_generate_weekly_report(
                        body,
                        authoritative_evidence_notes=body.evidenceNotes,
                    )

                self.assert_failed_without_report(result)
                self.assertEqual(result["errorType"], code)
                self.assertEqual(result["error"], message)
                self.assertNotIn("sk-secret", json.dumps(result, ensure_ascii=False))

    def test_explicit_evidence_request_requires_server_authoritative_notes(self):
        body = make_body([make_evidence_note("M0", note_id=101)])

        with patch.object(weekly_optimize, "_run_weekly_ai") as run_ai:
            result = weekly_optimize.direct_generate_weekly_report(body)

        self.assert_failed_without_report(result)
        self.assertEqual(result["errorType"], "AI_INVALID_EVIDENCE")
        run_ai.assert_not_called()

    def test_report_markdown_cannot_authorize_incomplete_metric_total(self):
        complete = make_evidence_note("M0", note_id=101, views=100)
        incomplete = make_evidence_note("M0", note_id=102, views=None)
        body = make_body(
            [complete, incomplete],
            report_markdown="# 周报\n本周期总阅读 100",
        )
        aggregate = make_claim(
            "unsafe-incomplete-total",
            text="本周期总阅读 100",
            account_id=None,
            note_ids=[],
        )

        result, calls = self.run_fake(
            body,
            payload=make_structured([aggregate]),
        )

        self.assertEqual(len(calls), 1)
        self.assert_failed_without_report(result)
        self.assertIn("可信度校验", result.get("error", ""))

    def test_report_markdown_cannot_authorize_platform_diagnosis(self):
        note = make_evidence_note("M0", note_id=101, views=120)
        body = make_body(
            [note],
            report_markdown="# 周报\n账号已经被平台限流",
        )
        injected = make_claim(
            "unsafe-platform-diagnosis",
            text="账号已经被平台限流",
            account_id=None,
            note_ids=[],
        )

        result, calls = self.run_fake(
            body,
            payload=make_structured([injected]),
        )

        self.assertEqual(len(calls), 1)
        self.assert_failed_without_report(result)
        self.assertIn("可信度校验", result.get("error", ""))

    def test_complete_server_aggregate_is_accepted_even_when_draft_is_forged(self):
        first = make_evidence_note("M0", note_id=101, views=120)
        second = make_evidence_note("M0", note_id=102, views=240)
        body = make_body(
            [first, second],
            report_markdown="# 周报\n本周期总阅读 999",
        )
        aggregate = make_claim(
            "safe-complete-total",
            text="本周期总阅读 360",
            account_id=None,
            note_ids=[],
        )

        result, calls = self.run_fake(
            body,
            payload=make_structured([aggregate]),
        )

        self.assertEqual(len(calls), 1)
        trust = self.trust_from(result)
        self.assertEqual(trust["claims"], [aggregate])
        self.assertNotIn(
            "999",
            json.dumps(trust["evidenceBundle"], ensure_ascii=False),
        )

    def test_data_fact_dimension_smuggling_rejects_full_fake_output(self):
        note = make_evidence_note("M1", note_id=101, views=120)
        smuggled = make_claim(
            "smuggled-data-fact",
            text="阅读量为 120，正文采用三段式结构",
            note_ids=[101],
        )

        result, calls = self.run_fake(
            make_body([note]),
            payload=make_structured([smuggled]),
        )

        self.assertEqual(len(calls), 1)
        self.assert_failed_without_report(result)
        self.assertIn("可信度校验", result.get("error", ""))

    def test_legacy_request_without_evidence_notes_uses_aggregate_fact_mode(self):
        body = make_body(
            [],
            include_evidence_notes=False,
            report_markdown=(
                "# 示例账号A 运营周报\n"
                "## 关键数据\n"
                "- 本周发布 1 篇，总阅读 120\n"
            ),
        )
        metric_text = "本周发布 1 篇，总阅读 120"
        payload = make_structured(
            claims=[
                make_claim(
                    "aggregate-fact",
                    text=metric_text,
                    account_id=None,
                    account_name="示例账号A",
                    note_ids=[],
                ),
                make_claim(
                    "aggregate-verification",
                    claim_type="verification",
                    text="下一周期继续核对发布篇数和总阅读",
                    account_id=None,
                    account_name="示例账号A",
                    note_ids=[],
                ),
            ],
            limitations=["当前缺少逐篇材料证据，只校验底稿中的聚合事实"],
        )

        result, _ = self.run_fake(body, payload=payload)

        trust = self.trust_from(result)
        self.assertEqual(trust["evidenceBundle"]["notes"], [])
        self.assertEqual(
            {item["claimId"] for item in trust["claims"]},
            {"aggregate-fact", "aggregate-verification"},
        )
        self.assertTrue(trust["limitations"])
        rendered = json.dumps(result["data"], ensure_ascii=False)
        for unsupported in (
            "bodyStructure",
            "bodyOpening",
            "bodyEnding",
            "bodyCta",
            "coverVisual",
            "imageText",
            "jointContentAnalysis",
            "causalAttribution",
        ):
            self.assertNotIn(f'"{unsupported}": true', rendered)


if __name__ == "__main__":
    unittest.main()
