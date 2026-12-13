#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import unittest
from unittest.mock import patch

import weekly_optimize
from test_weekly_optimize_trust import (
    make_body,
    make_claim,
    make_evidence_note,
    make_structured,
    matrix_markdown,
)


def run_fake(body, raw_content, logs=None):
    captured = [] if logs is None else logs
    with patch.object(
        weekly_optimize,
        "_run_weekly_ai",
        return_value={"ok": True, "content": raw_content},
    ), patch.object(
        weekly_optimize,
        "_write_postprocess_log",
        side_effect=captured.append,
    ):
        result = weekly_optimize.direct_generate_weekly_report(
            body,
            authoritative_evidence_notes=body.evidenceNotes,
        )
    return result, captured


def score_single_value_result(result):
    data = result.get("data") or {}
    trust = data.get("trust") or {}
    structured = data.get("structured") or {}
    claims = trust.get("acceptedClaims") or []
    actions = structured.get("nextActions") or []
    required_experiment_fields = {
        "testObject",
        "changedVariable",
        "controls",
        "observationMetrics",
        "decisionRule",
    }
    complete_experiments = [
        action
        for action in actions
        if required_experiment_fields.issubset(action.get("experiment") or {})
        and action.get("expectedOutcome")
    ]
    checks = {
        "boundedPriorities": 1 <= len(actions) <= 2,
        "evidenceBoundInferences": all(
            claim.get("accountId")
            and len(claim.get("noteIds") or []) == 1
            and claim.get("evidenceQuote")
            for claim in claims
            if claim.get("claimType") == "inference"
        ),
        "completeExperiments": len(complete_experiments) == len(actions),
        "noRepeatedLocalFacts": not any(
            claim.get("claimType") == "fact"
            for claim in claims
        ),
        "distinctActions": len({action.get("action") for action in actions}) == len(actions),
    }
    return {
        "score": sum(checks.values()),
        "maximum": len(checks),
        "checks": checks,
    }


class WeeklyAiCompatibilityTests(unittest.TestCase):
    def test_single_json_object_preprocessing_accepts_bom_fence_and_plain_wrapper(self):
        payload = make_structured()
        encoded = json.dumps(payload, ensure_ascii=False)
        cases = (
            "\ufeff" + encoded,
            f"```json\n{encoded}\n```",
            f"以下为结果：\n{encoded}\n以上。",
        )
        for content in cases:
            with self.subTest(content=content[:12]):
                self.assertEqual(
                    weekly_optimize._parse_trusted_output(content),
                    payload,
                )

    def test_preprocessing_rejects_non_json_and_multiple_objects(self):
        payload = json.dumps(make_structured(), ensure_ascii=False)
        cases = (
            "只有解释文字",
            f"{payload}\n{payload}",
            f"[说明]{payload}[另一个结构]",
        )
        for content in cases:
            with self.subTest(content=content[:12]):
                with self.assertRaises((json.JSONDecodeError, ValueError)):
                    weekly_optimize._parse_trusted_output(content)

    def test_schema_diagnostic_contains_only_shape_and_field_types(self):
        sensitive_marker = "未脱敏正文不得进入诊断"
        content = json.dumps({
            "goal": "核对",
            "claims": [{
                "claimId": 7,
                "claimType": "fact",
                "text": sensitive_marker,
                "capability": "dataFacts",
                "accountId": None,
                "noteIds": [],
                "evidenceQuote": None,
                "extraClaimField": True,
            }],
            "limitations": [],
            "extraTopField": "value",
        }, ensure_ascii=False)
        try:
            weekly_optimize._parse_trusted_output(content)
        except Exception as error:
            diagnostic = weekly_optimize._output_structure_diagnostic(content, error)
        else:
            self.fail("invalid schema unexpectedly passed")

        serialized = json.dumps(diagnostic, ensure_ascii=False)
        self.assertEqual(diagnostic["failureStage"], "schema")
        self.assertEqual(diagnostic["claimCount"], 1)
        self.assertIn("extraTopField", diagnostic["unexpectedTopLevelFields"])
        self.assertNotIn(sensitive_marker, serialized)
        self.assertNotIn("value", serialized)

    def test_validation_diagnostic_is_per_claim_and_contains_no_sensitive_text(self):
        note = make_evidence_note("M0", note_id=101)
        initial = weekly_optimize.build_evidence_bundle([note])
        bundle = weekly_optimize.build_evidence_bundle(
            [note],
            known_numbers=weekly_optimize._authoritative_aggregate_facts(initial),
        )
        sensitive_marker = "未脱敏引用不得进入诊断"
        claims = [
            make_claim(
                "safe",
                text="笔记《只有标题的笔记》阅读 120",
                note_ids=[101],
            ),
            make_claim(
                "bad-number",
                text="笔记《只有标题的笔记》阅读 999999",
                note_ids=[101],
                evidence_quote=sensitive_marker,
            ),
        ]
        validation = weekly_optimize.validate_claims(
            claims,
            bundle,
            known_numbers=weekly_optimize._authoritative_aggregate_facts(initial),
        )
        diagnostic = weekly_optimize._validation_diagnostic(
            validation,
            {"claims": claims, "limitations": [sensitive_marker]},
            bundle,
        )

        self.assertEqual(len(diagnostic["claimDiagnostics"]), 2)
        self.assertEqual(diagnostic["claimDiagnostics"][0]["ruleCodes"], ["ACCEPTED"])
        self.assertIn(
            "UNSUPPORTED_NUMBER",
            diagnostic["claimDiagnostics"][1]["ruleCodes"],
        )
        self.assertEqual(diagnostic["claimDiagnostics"][1]["numericValidation"], "failed")
        self.assertEqual(diagnostic["limitations"], {
            "count": 1,
            "hasMeaningfulValue": True,
        })
        self.assertNotIn(
            sensitive_marker,
            json.dumps(diagnostic, ensure_ascii=False),
        )

    def test_postprocess_diagnostic_is_disabled_without_an_explicit_path(self):
        with patch.dict(weekly_optimize.os.environ, {}, clear=True), patch(
            "builtins.open",
        ) as mocked_open:
            weekly_optimize._write_postprocess_log({"event": "weekly_ai_postprocess"})

        mocked_open.assert_not_called()

    def test_single_strategy_catalog_is_bounded_and_uses_current_whitelist(self):
        notes = [
            make_evidence_note("M0", note_id=101),
            make_evidence_note("M1", note_id=102),
        ]
        initial = weekly_optimize.build_evidence_bundle(notes)
        bundle = weekly_optimize.build_evidence_bundle(
            notes,
            known_numbers=weekly_optimize._authoritative_aggregate_facts(initial),
        )
        catalog = weekly_optimize._build_single_strategy_catalog(bundle)
        pairs = catalog["candidatePairs"]
        claims = [claim for pair in pairs for claim in pair["claims"]]

        self.assertGreaterEqual(len(pairs), 2)
        self.assertLessEqual(len(pairs), 6)
        self.assertEqual(catalog["selectionLimit"], 2)
        for pair in pairs:
            self.assertEqual(
                [claim["claimType"] for claim in pair["claims"]],
                ["inference", "verification"],
            )
            inference, verification = pair["claims"]
            for field in ("capability", "accountId", "noteIds", "evidenceQuote"):
                self.assertEqual(inference[field], verification[field])
            self.assertTrue(set(inference["noteIds"]).issubset({"101", "102"}))
            self.assertEqual(inference["accountId"], "account-1")
        body_claims = [
            claim for claim in claims
            if claim["capability"] == "bodyTheme"
        ]
        self.assertEqual(len(body_claims), 2)
        self.assertTrue(all(claim["noteIds"] == ["102"] for claim in body_claims))
        self.assertTrue(all(claim["evidenceQuote"] in notes[1]["content"] for claim in body_claims))
        validation = weekly_optimize.validate_claims(
            claims,
            bundle,
            known_numbers=weekly_optimize._authoritative_aggregate_facts(initial),
        )
        self.assertEqual(validation["droppedClaims"], [])
        self.assertEqual(validation["fatalViolations"], [])
        self.assertEqual(
            len(validation["acceptedClaims"]),
            len(claims),
        )

        prompt = weekly_optimize._build_unified_prompt(
            "single",
            "direct_generate",
            "# 周报",
            evidence_bundle=bundle,
        )
        self.assertIn("本次单账号合法策略候选", prompt)
        self.assertIn("claims 最多返回 4 条", prompt)
        self.assertIn("一个或两个策略优先级", prompt)
        self.assertIn("不输出 fact claim", prompt)
        self.assertIn("M0 只使用标题候选", prompt)
        self.assertIn('"noteIds": [', prompt)
        self.assertIn(
            "必须完整复制一个或两个 candidatePairs",
            prompt,
        )

    def test_m0_prompt_example_never_gains_body_capability(self):
        note = make_evidence_note("M0", note_id=101)
        initial = weekly_optimize.build_evidence_bundle([note])
        bundle = weekly_optimize.build_evidence_bundle(
            [note],
            known_numbers=weekly_optimize._authoritative_aggregate_facts(initial),
        )
        catalog = weekly_optimize._build_single_strategy_catalog(bundle)
        claims = [claim for pair in catalog["candidatePairs"] for claim in pair["claims"]]
        self.assertFalse(any(
            claim["capability"].startswith("body")
            for claim in claims
        ))

    def test_matrix_prompt_example_keeps_account_and_note_ownership(self):
        notes = [
            make_evidence_note(
                "M1",
                note_id=101,
                account_id="account-1",
                account_name="账号甲",
            ),
            make_evidence_note(
                "M0",
                note_id=204,
                account_id="account-2",
                account_name="账号乙",
            ),
        ]
        initial = weekly_optimize.build_evidence_bundle(notes)
        bundle = weekly_optimize.build_evidence_bundle(
            notes,
            known_numbers=weekly_optimize._authoritative_aggregate_facts(initial),
        )
        example = weekly_optimize._build_minimal_prompt_example("matrix", bundle)
        owner = {"101": "account-1", "204": "account-2"}
        for claim in example["claims"]:
            for note_id in claim["noteIds"]:
                self.assertEqual(claim["accountId"], owner[note_id])

        prompt = weekly_optimize._build_unified_prompt(
            "matrix",
            "direct_generate",
            "# 矩阵周报",
            evidence_bundle=bundle,
        )
        self.assertNotIn("【单账号策略内容分层】", prompt)
        self.assertNotIn("claims 最多返回 10 条", prompt)
        self.assertNotIn("本次单账号合法策略候选", prompt)
        self.assertNotIn("candidatePairs", prompt)

    def test_empty_claims_with_meaningful_limitations_are_trusted(self):
        note = make_evidence_note("M0", note_id=101)
        body = make_body([note])
        payload = make_structured(claims=[], limitations=["当前材料只支持保留限制说明"])
        result, logs = run_fake(body, json.dumps(payload, ensure_ascii=False))

        self.assertTrue(result["success"], result)
        self.assertEqual(result["data"]["trust"]["claims"], [])
        self.assertEqual(logs[-1]["result"], "accepted")
        self.assertTrue(logs[-1]["emptyClaimsWithLimitations"])
        self.assertRegex(logs[-1]["runId"], r"^[0-9a-f]{16}$")

    def test_empty_claims_without_meaningful_limitations_are_rejected(self):
        note = make_evidence_note("M0", note_id=101)
        body = make_body([note])
        payload = make_structured(claims=[], limitations=["   "])
        result, logs = run_fake(body, json.dumps(payload, ensure_ascii=False))

        self.assertFalse(result["success"], result)
        self.assertEqual(result["errorType"], "AI_UNTRUSTED_OUTPUT")
        self.assertEqual(logs[-1]["result"], "rejected")

    def test_fatal_semantics_remain_rejected_and_log_only_rule_codes(self):
        note = make_evidence_note("M0", note_id=101)
        body = make_body([note])
        payload = make_structured(claims=[
            make_claim(
                "safe",
                text="笔记《只有标题的笔记》阅读 120",
                note_ids=[101],
            ),
            make_claim(
                "viral",
                claim_type="inference",
                capability="titleTextObservation",
                text="从现有样本看，这篇 TOP 内容可能属于爆款",
                note_ids=[101],
                evidence_quote="只有标题的笔记",
            ),
        ])
        result, logs = run_fake(body, json.dumps(payload, ensure_ascii=False))

        self.assertFalse(result["success"], result)
        self.assertEqual(result["errorType"], "AI_UNTRUSTED_OUTPUT")
        self.assertEqual(logs[-1]["fatalCodeCounts"]["VIRAL_OVERCLAIM"], 1)
        self.assertNotIn("爆款", json.dumps(logs[-1], ensure_ascii=False))

    def test_cross_account_quote_remains_rejected_after_compatibility_changes(self):
        account_1 = make_evidence_note(
            "M1",
            note_id=101,
            account_id="account-1",
            account_name="账号甲",
        )
        account_2 = make_evidence_note(
            "M1",
            note_id=204,
            account_id="account-2",
            account_name="账号乙",
        )
        account_2["content"] = "乙账号独有的正文材料，只用于验证跨账号引用会被拒绝。"
        body = make_body(
            [account_1, account_2],
            scope="matrix",
            report_markdown=matrix_markdown(),
        )
        foreign_quote = account_2["content"][:12]
        payload = make_structured(claims=[make_claim(
            "cross-quote",
            capability="bodyTheme",
            text=f"正文原文包含“{foreign_quote}”",
            account_id="account-1",
            account_name="账号甲",
            note_ids=[101],
            evidence_quote=foreign_quote,
        )])
        result, logs = run_fake(body, json.dumps(payload, ensure_ascii=False))

        self.assertFalse(result["success"], result)
        self.assertEqual(
            logs[-1]["fatalCodeCounts"]["EVIDENCE_TEXT_UNGROUNDED"],
            1,
        )

    def test_single_value_policy_keeps_two_complete_pairs_and_builds_experiments(self):
        notes = []
        for index in range(3):
            note = make_evidence_note(
                "M0",
                note_id=101 + index,
                views=300 - index * 80,
            )
            note["title"] = f"第 {index + 1} 个标题样本"
            notes.append(note)
        initial = weekly_optimize.build_evidence_bundle(notes)
        bundle = weekly_optimize.build_evidence_bundle(
            notes,
            known_numbers=weekly_optimize._authoritative_aggregate_facts(initial),
        )
        catalog = weekly_optimize._build_single_strategy_catalog(bundle)
        candidate_claims = [
            claim
            for pair in catalog["candidatePairs"][:3]
            for claim in pair["claims"]
        ]
        repeated_local_fact = {
            "claimId": "repeated-local-fact",
            "claimType": "fact",
            "text": "本周期发布 3 篇",
            "capability": "dataFacts",
            "accountId": None,
            "noteIds": [],
            "evidenceQuote": None,
        }
        payload = make_structured(
            claims=[repeated_local_fact, *candidate_claims],
        )
        result, logs = run_fake(
            make_body(notes),
            json.dumps(payload, ensure_ascii=False),
        )

        self.assertTrue(result["success"], result)
        trust = result["data"]["trust"]
        self.assertEqual(
            [claim["claimType"] for claim in trust["acceptedClaims"]],
            ["inference", "verification", "inference", "verification"],
        )
        self.assertEqual(trust["valuePolicy"]["selectedPairCount"], 2)
        self.assertEqual(trust["valuePolicy"]["discardedSafeClaimCount"], 3)
        actions = result["data"]["structured"]["nextActions"]
        self.assertEqual([item["priority"] for item in actions], ["P1", "P2"])
        self.assertTrue(all(item["accountId"] == "account-1" for item in actions))
        self.assertTrue(all(len(item["noteIds"]) == 1 for item in actions))
        for item in actions:
            self.assertIn("测试对象：", item["expectedOutcome"])
            self.assertIn("改变变量：", item["expectedOutcome"])
            self.assertIn("保持不变：", item["expectedOutcome"])
            self.assertIn("观察指标：", item["expectedOutcome"])
            self.assertIn("决策规则：", item["expectedOutcome"])
        score = score_single_value_result(result)
        self.assertEqual(score["score"], score["maximum"], score)
        self.assertEqual(logs[-1]["p28fAcceptedCount"], 7)
        self.assertEqual(logs[-1]["acceptedCount"], 4)

    def test_incomplete_strategy_pair_cannot_be_saved_as_high_value_output(self):
        note = make_evidence_note("M0", note_id=101)
        initial = weekly_optimize.build_evidence_bundle([note])
        bundle = weekly_optimize.build_evidence_bundle(
            [note],
            known_numbers=weekly_optimize._authoritative_aggregate_facts(initial),
        )
        candidate_inference = weekly_optimize._build_single_strategy_catalog(
            bundle,
        )["candidatePairs"][0]["claims"][0]
        generic_verification = make_claim(
            "generic-verification",
            claim_type="verification",
            text="下一周期继续核对这篇笔记的实际阅读记录",
            note_ids=[101],
        )
        payload = make_structured(
            claims=[candidate_inference, generic_verification],
        )
        result, logs = run_fake(
            make_body([note]),
            json.dumps(payload, ensure_ascii=False),
        )

        self.assertFalse(result["success"], result)
        self.assertEqual(result["errorType"], "AI_UNTRUSTED_OUTPUT")
        self.assertEqual(logs[-1]["p28fAcceptedCount"], 2)
        self.assertEqual(logs[-1]["acceptedCount"], 0)
        self.assertEqual(
            logs[-1]["singleValuePolicy"]["selectedPairCount"],
            0,
        )

    def test_legacy_safe_claims_keep_compatibility_without_high_value_packaging(self):
        note = make_evidence_note("M0", note_id=101)
        payload = make_structured(claims=[
            make_claim(
                "legacy-fact",
                note_ids=[101],
                text="笔记《只有标题的笔记》阅读 120",
            ),
            make_claim(
                "legacy-verification",
                claim_type="verification",
                note_ids=[101],
                text="补充可靠正文后再核对正文结构",
            ),
        ])
        result, logs = run_fake(
            make_body([note]),
            json.dumps(payload, ensure_ascii=False),
        )

        self.assertTrue(result["success"], result)
        self.assertEqual(
            result["data"]["trust"]["valuePolicy"]["mode"],
            "legacy_safe_fallback",
        )
        actions = result["data"]["structured"]["nextActions"]
        self.assertEqual(actions[0]["priority"], "待验证")
        self.assertEqual(actions[0]["expectedOutcome"], "")
        self.assertNotIn("experiment", actions[0])
        score = score_single_value_result(result)
        self.assertLess(score["score"], score["maximum"])
        self.assertEqual(logs[-1]["acceptedCount"], 2)

    def test_weekly_ai_uses_deterministic_temperature(self):
        calls = []

        def fake_run_ai_task(task_name, messages, **kwargs):
            calls.append({"task": task_name, **kwargs})
            return {"ok": True, "content": "{}"}

        with patch.object(
            weekly_optimize,
            "run_ai_task",
            side_effect=fake_run_ai_task,
        ):
            weekly_optimize._run_weekly_ai("prompt")

        self.assertEqual(calls[0]["temperature"], 0)
        self.assertEqual(calls[0]["max_tokens"], 8192)
        self.assertEqual(calls[0]["response_format"], {"type": "json_object"})


if __name__ == "__main__":
    unittest.main()
