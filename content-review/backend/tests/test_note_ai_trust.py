import json
import unittest
from unittest.mock import MagicMock, patch

import deep_analysis


def _note(content="", **overrides):
    value = {
        "id": 101,
        "account_id": 7,
        "title": "五年级计算检查清单",
        "publish_date": "2026-07-01",
        "content_type": "图文",
        "content": content,
        "cover_url": "",
        "impressions": 120,
        "views": None,
        "cover_click_rate": None,
        "likes": 8,
        "comments": None,
        "saves": 3,
        "new_followers": None,
        "shares": None,
        "avg_view_duration": None,
    }
    value.update(overrides)
    return value


def _claim(
    claim_id,
    text,
    capability="titleTextObservation",
    claim_type="fact",
    note_ids=None,
    evidence_quote=None,
):
    return {
        "claimId": claim_id,
        "claimType": claim_type,
        "text": text,
        "capability": capability,
        "accountId": "7",
        "noteIds": ["101"] if note_ids is None else note_ids,
        "evidenceQuote": evidence_quote,
    }


def _model_payload(claims=None, limitations=None, **overrides):
    value = {
        "trustRulesVersion": "p28f-v1",
        "diagnosis_mode": "轻量诊断",
        "claims": claims if claims is not None else [
            _claim("title-fact", "标题文本已读取"),
        ],
        "limitations": limitations if limitations is not None else [
            "当前材料不支持确定性因果结论",
        ],
    }
    value.update(overrides)
    return value


def _context(note=None, source_evidence=None, recent_stats=None):
    current = note or _note()
    return deep_analysis._build_diagnosis_context(
        current,
        recent_stats or {"weeks": 4, "note_count": 1},
        current["content"],
        0,
        source_evidence,
    )


class NotePromptTrustTest(unittest.TestCase):
    def test_prompt_uses_one_context_and_only_reliable_material_partitions(self):
        cases = [
            (
                "M0",
                _note(
                    "【话题标签】\n#数学\n\n【封面 OCR】\n候选封面秘密\n\n"
                    "【采集状态】\nOCR 待处理",
                    cover_url="https://img.example/candidate.jpg",
                ),
                {},
                (),
                ("#数学", "候选封面秘密", "OCR 待处理"),
            ),
            (
                "M1",
                _note(
                    "【页面描述】\n可靠页面正文\n\n【话题标签】\n#数学\n\n"
                    "【封面 OCR】\n候选封面秘密",
                    cover_url="https://img.example/candidate.jpg",
                ),
                {},
                ("可靠页面正文",),
                ("#数学", "候选封面秘密"),
            ),
            (
                "M2",
                _note(
                    "【页面描述】\n可靠页面正文\n\n【封面 OCR】\n可靠封面文案",
                    cover_url="https://img.example/cover.jpg",
                ),
                {
                    "cover_role": "cover",
                    "cover_source": "official_metadata",
                    "cover_confirmed": True,
                },
                ("可靠页面正文", "可靠封面文案"),
                (),
            ),
            (
                "M3",
                _note(
                    "【正文图片 OCR】\n图片1：部分识别秘密\n图片2：[识别失败]",
                    content_type="长文",
                ),
                {
                    "body_image_urls": [
                        "https://img.example/body-1.jpg",
                        "https://img.example/body-2.jpg",
                    ],
                },
                (),
                ("部分识别秘密",),
            ),
            (
                "M4",
                _note(
                    "【页面描述】\n可靠页面正文\n\n【封面 OCR】\n可靠封面文案\n\n"
                    "【正文图片 OCR】\n图片1：可靠图片正文",
                    content_type="长文",
                    cover_url="https://img.example/cover.jpg",
                ),
                {
                    "body_image_urls": ["https://img.example/body-1.jpg"],
                    "cover_role": "cover",
                    "cover_source": "official_metadata",
                    "cover_confirmed": True,
                },
                ("可靠页面正文", "可靠封面文案", "可靠图片正文"),
                (),
            ),
        ]

        for expected_level, note, source_evidence, included, excluded in cases:
            with self.subTest(level=expected_level):
                context = _context(note, source_evidence)
                prompt = deep_analysis._build_prompt(
                    note,
                    {"weeks": 4, "note_count": 1},
                    "测试账号",
                    "",
                    context,
                )
                self.assertEqual(
                    context["material_evidence"]["materialLevel"],
                    expected_level,
                )
                self.assertIn('"materialEvidence"', prompt)
                self.assertIn('"allowedCapabilities"', prompt)
                self.assertIn('"blockedCapabilities"', prompt)
                self.assertIn('"missingMaterials"', prompt)
                self.assertIn("P28F AI 输出可信规则", prompt)
                self.assertNotIn("Top3 爆款标题", prompt)
                self.assertNotIn("S=爆款", prompt)
                for text in included:
                    self.assertIn(text, prompt)
                for text in excluded:
                    self.assertNotIn(text, prompt)


class NoteOutputTrustTest(unittest.TestCase):
    def test_strict_json_rejects_prefix_suffix_and_extra_top_level_fields(self):
        context = _context()
        valid = json.dumps(_model_payload(), ensure_ascii=False)
        samples = [
            "前言" + valid,
            valid + "解释",
            json.dumps(_model_payload(extra="forbidden"), ensure_ascii=False),
        ]

        for raw in samples:
            with self.subTest(raw=raw[:20]):
                with self.assertRaises(ValueError):
                    deep_analysis._parse_and_validate_note_result(raw, context)

    def test_empty_non_json_truncated_and_schema_errors_are_rejected(self):
        context = _context()
        valid_payload = _model_payload()
        samples = {
            "empty": "",
            "blank": "   ",
            "non_json": "当前标题值得继续观察",
            "truncated_json": '{"trustRulesVersion":"p28f-v1","claims":[',
            "markdown_fence": (
                "```json\n"
                + json.dumps(valid_payload, ensure_ascii=False)
                + "\n```"
            ),
            "top_level_array": json.dumps([], ensure_ascii=False),
            "missing_limitations": json.dumps(
                {
                    key: value
                    for key, value in valid_payload.items()
                    if key != "limitations"
                },
                ensure_ascii=False,
            ),
            "claims_wrong_type": json.dumps(
                _model_payload(claims={"claimId": "invalid"}),
                ensure_ascii=False,
            ),
            "limitations_wrong_type": json.dumps(
                _model_payload(limitations="材料不足"),
                ensure_ascii=False,
            ),
            "claim_extra_field": json.dumps(
                _model_payload(
                    claims=[
                        {
                            **_claim("extra", "标题文本已读取"),
                            "confidence": 0.9,
                        },
                    ],
                ),
                ensure_ascii=False,
            ),
            "claim_missing_field": json.dumps(
                _model_payload(
                    claims=[
                        {
                            key: value
                            for key, value in _claim(
                                "missing",
                                "标题文本已读取",
                            ).items()
                            if key != "noteIds"
                        },
                    ],
                ),
                ensure_ascii=False,
            ),
            "wrong_rules_version": json.dumps(
                _model_payload(trustRulesVersion="legacy-v1"),
                ensure_ascii=False,
            ),
            "wrong_diagnosis_mode": json.dumps(
                _model_payload(diagnosis_mode="完整诊断"),
                ensure_ascii=False,
            ),
        }

        for name, raw in samples.items():
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    deep_analysis._parse_and_validate_note_result(raw, context)

    def test_m3_image_text_claim_is_removed_before_legacy_rendering(self):
        note = _note(
            "【正文图片 OCR】\n图片1：[未执行]",
            content_type="长文",
        )
        context = _context(
            note,
            {
                "body_image_urls": [
                    "https://img.example/body-1.jpg",
                ],
            },
        )
        safe = _claim(
            "m3-title",
            "标题文本已读取",
            "titleTextObservation",
        )
        blocked = _claim(
            "m3-image",
            "正文图片文字包含检查步骤",
            "imageText",
        )

        result = deep_analysis._parse_and_validate_note_result(
            json.dumps(
                _model_payload(claims=[safe, blocked]),
                ensure_ascii=False,
            ),
            context,
        )

        self.assertEqual(context["material_evidence"]["materialLevel"], "M3")
        self.assertEqual(
            [item["claimId"] for item in result["claims"]],
            ["m3-title"],
        )
        self.assertEqual(
            result["droppedClaims"][0]["claimId"],
            "m3-image",
        )
        self.assertEqual(
            result["droppedClaims"][0]["codes"],
            ["CAPABILITY_BLOCKED"],
        )
        self.assertNotIn(
            blocked["text"],
            json.dumps(result, ensure_ascii=False),
        )

    def test_forbidden_claims_are_deleted_and_blocked_dimensions_are_server_added(self):
        context = _context()
        claims = [
            _claim("safe", "标题文本已读取"),
            _claim("body", "正文结构清晰", "bodyStructure", "inference"),
            _claim("viral", "这篇内容属于爆款", "dataFacts", "inference"),
            _claim("causal", "标题直接导致阅读提升", "titleTextObservation", "inference"),
            _claim("null-zero", "阅读量为 0", "dataFacts"),
            _claim("invented", "阅读量为 999", "dataFacts"),
            _claim("identity-number", "阅读量为 101", "dataFacts"),
        ]

        result = deep_analysis._parse_and_validate_note_result(
            json.dumps(_model_payload(claims=claims), ensure_ascii=False),
            context,
        )

        self.assertEqual([item["claimId"] for item in result["claims"]], ["safe"])
        dropped_codes = {
            code
            for item in result["droppedClaims"]
            for code in item["codes"]
        }
        self.assertTrue({
            "CAPABILITY_BLOCKED",
            "VIRAL_OVERCLAIM",
            "DETERMINISTIC_CAUSALITY",
            "NULL_AS_ZERO",
            "UNSUPPORTED_NUMBER",
        }.issubset(dropped_codes))
        self.assertNotIn(
            "identity-number",
            [item["claimId"] for item in result["claims"]],
        )
        dimensions = {item["key"]: item for item in result["dimensions"]}
        self.assertEqual(dimensions["cover"]["grade"], "待补")
        self.assertEqual(dimensions["structure"]["grade"], "待补")
        self.assertNotIn("正文结构清晰", json.dumps(result, ensure_ascii=False))

    def test_model_limitation_is_replaced_by_server_limitations(self):
        context = _context()
        payload = _model_payload(limitations=["账号已经被平台限流"])
        result = deep_analysis._parse_and_validate_note_result(
            json.dumps(payload, ensure_ascii=False),
            context,
        )

        self.assertNotIn(
            "账号已经被平台限流",
            json.dumps(result, ensure_ascii=False),
        )
        self.assertIn(
            "当前样本量不足 3 篇，所有结论仅作待验证方向",
            result["limitations"],
        )
        self.assertIn("确定性因果能力保持关闭", result["limitations"])

    def test_local_fallback_does_not_claim_an_absent_title_or_metric(self):
        note = _note(
            title="",
            impressions=None,
            views=None,
            likes=None,
            comments=None,
            saves=None,
            new_followers=None,
            shares=None,
            avg_view_duration=None,
        )
        context = _context(note)

        result = deep_analysis._local_structured_fallback(
            note,
            {},
            "测试账号",
            note["content"],
            context,
        )

        self.assertEqual(result["claims"], [])
        self.assertNotIn("标题文本已读取", json.dumps(result, ensure_ascii=False))
        text = deep_analysis._local_analysis_fallback(
            note,
            {},
            "测试账号",
            note["content"],
            context,
        )
        self.assertNotIn("标题共 0 字", text)
        self.assertNotIn("根据标题文本形成候选方向", text)
        self.assertIn("当前没有标题文本", text)

    def test_note_identity_number_cannot_be_reused_as_a_metric(self):
        context = _context(_note(views=20))
        payload = _model_payload(claims=[
            _claim("safe", "标题文本已读取"),
            _claim("identity-number", "阅读量为 101", "dataFacts"),
        ])

        result = deep_analysis._parse_and_validate_note_result(
            json.dumps(payload, ensure_ascii=False),
            context,
        )

        self.assertEqual([item["claimId"] for item in result["claims"]], ["safe"])
        identity_drop = next(
            item
            for item in result["droppedClaims"]
            if item["claimId"] == "identity-number"
        )
        self.assertIn("UNSUPPORTED_NUMBER", identity_drop["codes"])


class AnalyzeNoteTrustTest(unittest.TestCase):
    def _mock_connection(self, note):
        connection = MagicMock()
        connection.execute.return_value.fetchone.return_value = note
        return connection

    @patch.object(deep_analysis, "_load_ai_config")
    @patch.object(deep_analysis, "_get_account_recent_stats", return_value={"weeks": 4, "note_count": 1})
    @patch.object(deep_analysis, "_get_account_name", return_value="测试账号")
    @patch.object(deep_analysis.os.path, "exists", return_value=True)
    @patch.object(deep_analysis, "_conn")
    @patch.object(deep_analysis, "run_ai_task")
    def test_database_body_is_authoritative_and_public_shape_stays_compatible(
        self,
        run_ai_task,
        mock_conn,
        _exists,
        _account_name,
        _recent,
        load_config,
    ):
        note = _note("数据库正文唯一文本")
        mock_conn.return_value = self._mock_connection(note)
        run_ai_task.return_value = {
            "ok": True,
            "content": json.dumps(
                _model_payload(diagnosis_mode="参考诊断"),
                ensure_ascii=False,
            ),
            "provider": "fake",
            "model": "fake-model",
        }

        result = deep_analysis.analyze_note(
            7,
            101,
            "客户端冲突正文，不得进入 Prompt",
            images=None,
        )

        self.assertTrue(result["ok"])
        self.assertFalse(result["ai_meta"]["fallback_used"])
        self.assertTrue({
            "text",
            "structured",
            "model",
            "ai_meta",
            "data_snapshot",
        }.issubset(result))
        prompt = run_ai_task.call_args.kwargs["messages"][0]["content"]
        self.assertIn("数据库正文唯一文本", prompt)
        self.assertNotIn("客户端冲突正文", prompt)
        load_config.assert_not_called()

    @patch.object(deep_analysis, "_load_ai_config")
    @patch.object(deep_analysis, "_get_account_recent_stats", return_value={"weeks": 4, "note_count": 1})
    @patch.object(deep_analysis, "_get_account_name", return_value="测试账号")
    @patch.object(deep_analysis.os.path, "exists", return_value=True)
    @patch.object(deep_analysis, "_conn")
    def test_missing_router_uses_safe_local_fallback_without_config_or_grades(
        self,
        mock_conn,
        _exists,
        _account_name,
        _recent,
        load_config,
    ):
        note = _note("数据库正文唯一文本")
        mock_conn.return_value = self._mock_connection(note)

        with patch.object(deep_analysis, "run_ai_task", None):
            result = deep_analysis.analyze_note(7, 101, "客户端冲突正文")

        self.assertTrue(result["ok"])
        self.assertTrue(result["ai_meta"]["fallback_used"])
        self.assertEqual(result["ai_meta"]["error_code"], "AI_UNAVAILABLE")
        self.assertEqual(result["structured"]["overall"]["grade"], "待验证")
        grades = {item["grade"] for item in result["structured"]["dimensions"]}
        self.assertTrue(grades.issubset({"待验证", "待补"}))
        load_config.assert_not_called()

    @patch.object(deep_analysis, "_load_ai_config")
    @patch.object(deep_analysis, "_get_account_recent_stats", return_value={"weeks": 4, "note_count": 1})
    @patch.object(deep_analysis, "_get_account_name", return_value="测试账号")
    @patch.object(deep_analysis.os.path, "exists", return_value=True)
    @patch.object(deep_analysis, "_conn")
    @patch.object(deep_analysis, "run_ai_task")
    def test_raw_router_error_is_redacted(
        self,
        run_ai_task,
        mock_conn,
        _exists,
        _account_name,
        _recent,
        load_config,
    ):
        note = _note("数据库正文唯一文本")
        mock_conn.return_value = self._mock_connection(note)
        run_ai_task.return_value = {
            "ok": False,
            "error": "APITimeoutError api_key=sk-secret-value",
            "provider": "fake",
            "model": "fake-model",
        }

        result = deep_analysis.analyze_note(7, 101, "客户端冲突正文")

        rendered = json.dumps(result["ai_meta"], ensure_ascii=False)
        self.assertEqual(result["ai_meta"]["error_code"], "AI_TIMEOUT")
        self.assertNotIn("sk-secret-value", rendered)
        load_config.assert_not_called()

    @patch.object(deep_analysis, "_load_ai_config")
    @patch.object(deep_analysis, "_get_account_recent_stats", return_value={"weeks": 4, "note_count": 1})
    @patch.object(deep_analysis, "_get_account_name", return_value="测试账号")
    @patch.object(deep_analysis.os.path, "exists", return_value=True)
    @patch.object(deep_analysis, "_conn")
    @patch.object(deep_analysis, "run_ai_task")
    def test_router_timeout_exception_uses_redacted_local_fallback(
        self,
        run_ai_task,
        mock_conn,
        _exists,
        _account_name,
        _recent,
        load_config,
    ):
        note = _note("数据库正文唯一文本")
        mock_conn.return_value = self._mock_connection(note)
        run_ai_task.side_effect = TimeoutError(
            "Authorization Bearer sk-secret-timeout"
        )

        result = deep_analysis.analyze_note(7, 101, "客户端冲突正文")

        self.assertTrue(result["ok"])
        self.assertTrue(result["ai_meta"]["fallback_used"])
        self.assertEqual(result["ai_meta"]["error_code"], "AI_TIMEOUT")
        self.assertEqual(result["ai_meta"]["error"], "AI 请求超时，请稍后重试")
        self.assertNotIn("sk-secret-timeout", json.dumps(result, ensure_ascii=False))
        load_config.assert_not_called()


class NoteNumberScopeTest(unittest.TestCase):
    def _scoped_context(self):
        note = _note(views=300)
        recent_stats = {
            "weeks": 4,
            "note_count": 5,
            "avg_views": 260.0,
            "avg_likes": None,
            "avg_saves": None,
            "avg_comments": None,
            "avg_cover_click_rate": None,
            "avg_new_followers": None,
            "top3": [],
        }
        return deep_analysis._build_diagnosis_context(
            note,
            recent_stats,
            note["content"],
            0,
        )

    def _scope_claims(self):
        return [
            _claim("recent-wrong", "近4周平均阅读量 300", "dataFacts"),
            _claim("recent-right", "近4周平均阅读量 260", "dataFacts"),
            _claim("plain-wrong", "阅读量为 260", "dataFacts"),
            _claim("plain-right", "阅读量为 300", "dataFacts"),
        ]

    def test_recent_scope_filter_matches_recent_average_not_current_note(self):
        context = self._scoped_context()
        claims = self._scope_claims()

        accepted, dropped = deep_analysis._filter_note_claim_numbers(
            claims,
            context,
            claims,
        )

        self.assertEqual(
            [item["claimId"] for item in accepted],
            ["recent-right", "plain-right"],
        )
        drop_codes = {
            item["claimId"]: item["codes"]
            for item in dropped
        }
        self.assertIn("UNSUPPORTED_NUMBER", drop_codes["recent-wrong"])
        self.assertIn("UNSUPPORTED_NUMBER", drop_codes["plain-wrong"])

    def test_recent_scope_matching_requires_full_metric_term(self):
        context = self._scoped_context()
        # baseline-pinned: 现状 CLAIM_METRIC_TERMS 只认「阅读量/阅读数」等完整词，
        # 裸「阅读」不命中指标分流，含数字时按来源数字校验；待决是否补裸词。
        claims = [_claim("bare-term", "近4周平均阅读 260", "dataFacts")]

        accepted, dropped = deep_analysis._filter_note_claim_numbers(
            claims,
            context,
            claims,
        )

        self.assertEqual(accepted, [])
        self.assertIn("UNSUPPORTED_NUMBER", dropped[0]["codes"])

    def test_recent_scope_rejects_unknown_period_null_zero_and_extra_claims(self):
        context = self._scoped_context()
        claims = [
            _claim("wrong-period", "近8周平均阅读量 260", "dataFacts"),
            _claim("null-zero", "近4周平均点赞为 0", "dataFacts"),
            _claim("extra-cause", "近4周平均阅读量 260，说明内容更受欢迎", "dataFacts"),
        ]
        result = deep_analysis._parse_and_validate_note_result(
            json.dumps(_model_payload(claims=claims), ensure_ascii=False), context,
        )
        self.assertEqual(result["claims"], [])
        self.assertEqual({item["claimId"] for item in result["droppedClaims"]},
                         {item["claimId"] for item in claims})

    def test_title_words_do_not_change_the_metric_scope(self):
        for title in ("近期学习计划", "平均分怎么算", "近4周复盘"):
            with self.subTest(title=title):
                note = _note(title=title, views=300)
                context = _context(note, recent_stats={
                    "weeks": 4, "note_count": 5, "avg_views": 260,
                })
                claims = [
                    _claim("current-right", f"笔记《{title}》阅读量为300", "dataFacts"),
                    _claim("current-wrong", f"笔记《{title}》阅读量为260", "dataFacts"),
                    _claim("recent-right", "近4周平均阅读量260", "dataFacts"),
                ]
                result = deep_analysis._parse_and_validate_note_result(
                    json.dumps(_model_payload(claims=claims), ensure_ascii=False), context,
                )
                self.assertEqual([item["claimId"] for item in result["claims"]],
                                 ["current-right", "recent-right"])
                self.assertEqual([item["claimId"] for item in result["droppedClaims"]],
                                 ["current-wrong"])

    def test_shared_trust_layer_preserves_recent_scope_end_to_end(self):
        context = self._scoped_context()
        claims = self._scope_claims()

        result = deep_analysis._parse_and_validate_note_result(
            json.dumps(_model_payload(claims=claims), ensure_ascii=False),
            context,
        )

        # D15：2026-09-30 共享层按后端近期均值校验，错误范围仍拒绝。
        self.assertEqual(
            [item["claimId"] for item in result["claims"]],
            ["recent-right", "plain-right"],
        )
        dropped_codes = {
            item["claimId"]: item["codes"]
            for item in result["droppedClaims"]
        }
        for claim_id in ("recent-wrong", "plain-wrong"):
            self.assertIn("UNSUPPORTED_NUMBER", dropped_codes[claim_id])


if __name__ == "__main__":
    unittest.main()
