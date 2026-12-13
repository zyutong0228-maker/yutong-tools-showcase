import unittest

from ai_output_trust import (
    TRUST_RULES_VERSION,
    build_evidence_bundle,
    classify_ai_error,
    render_trust_prompt_rules,
    validate_claims,
)


def make_note(note_id, account_id, **overrides):
    note = {
        "id": note_id,
        "account_id": account_id,
        "account_name": f"账号{account_id}",
        "title": f"笔记{note_id}",
        "content": "",
        "content_type": "图文",
        "cover_url": "",
        "views": None,
        "likes": None,
        "collects": None,
        "comments": None,
    }
    note.update(overrides)
    return note


def make_claim(claim_id, **overrides):
    claim = {
        "claimId": claim_id,
        "claimType": "fact",
        "text": "笔记阅读量为 439",
        "capability": "dataFacts",
        "accountId": "a1",
        "noteIds": ["n1"],
        "evidenceQuote": None,
    }
    claim.update(overrides)
    return claim


class EvidenceBundleTest(unittest.TestCase):
    def test_backend_recomputes_all_material_levels(self):
        notes = [
            make_note(
                "m0",
                "a1",
                materialEvidence={"materialLevel": "M4"},
            ),
            make_note(
                "m1",
                "a1",
                content="这是一段真实的页面正文，包含可以分析的自然语言。",
            ),
            make_note(
                "m2",
                "a1",
                content="这是一段真实正文。",
                cover_url="https://img.example/m2.jpg",
                sourceEvidence={
                    "cover_role": "cover",
                    "cover_source": "official_metadata",
                    "cover_confirmed": True,
                },
            ),
            make_note(
                "m3",
                "a1",
                content="【正文图片 OCR】\n图片1：[未执行]",
                sourceEvidence={"body_image_urls": ["https://img.example/body.jpg"]},
            ),
            make_note(
                "m4",
                "a1",
                content="【正文图片 OCR】\n图片1：先说明问题，再给出三个步骤。",
                cover_url="https://img.example/m4.jpg",
                sourceEvidence={
                    "body_image_urls": ["https://img.example/body.jpg"],
                    "cover_role": "cover",
                    "cover_source": "official_metadata",
                    "cover_confirmed": True,
                },
            ),
        ]

        bundle = build_evidence_bundle(notes)

        self.assertEqual(TRUST_RULES_VERSION, "p28f-v1")
        self.assertEqual(
            [note["materialEvidence"]["materialLevel"] for note in bundle["notes"]],
            ["M0", "M1", "M2", "M3", "M4"],
        )
        self.assertEqual(bundle["materialSummary"]["levelCounts"], {
            "M0": 1,
            "M1": 1,
            "M2": 1,
            "M3": 1,
            "M4": 1,
        })
        self.assertEqual(bundle["notes"][0]["effectiveBodyText"], "")
        self.assertEqual(bundle["evidenceAuthority"], "backend-recomputed-p28e")

    def test_mixed_m0_m4_bundle_keeps_note_boundaries(self):
        bundle = build_evidence_bundle([
            make_note("empty", "a1"),
            make_note(
                "complete",
                "a2",
                content="【正文图片 OCR】\n图片1：完整正文材料。",
                cover_url="https://img.example/cover.jpg",
                sourceEvidence={
                    "body_image_urls": ["https://img.example/body.jpg"],
                    "cover_role": "cover",
                    "cover_source": "user_confirmed_upload",
                    "cover_confirmed": True,
                },
            ),
        ])

        self.assertEqual(bundle["knownNoteIds"], ["empty", "complete"])
        self.assertEqual(bundle["knownAccountIds"], ["a1", "a2"])
        self.assertFalse(
            bundle["notes"][0]["materialEvidence"]["allowedCapabilities"]["bodyStructure"]
        )
        self.assertTrue(
            bundle["notes"][1]["materialEvidence"]["allowedCapabilities"]["bodyStructure"]
        )

    def test_metrics_preserve_null_and_collect_known_numbers(self):
        bundle = build_evidence_bundle([
            make_note("n1", "a1", views=None, likes=18, collects=0, comments=2),
        ])

        self.assertIsNone(bundle["notes"][0]["metrics"]["views"])
        self.assertEqual(bundle["notes"][0]["metrics"]["collects"], 0)
        self.assertIn("18", bundle["knownNumberTokens"])
        self.assertIn("0", bundle["knownNumberTokens"])

    def test_numeric_note_identity_can_be_repeated_in_a_claim(self):
        bundle = build_evidence_bundle([
            make_note(101, "a1", title="无数字标题", views=120),
        ])
        claim = make_claim(
            "note-id",
            text="笔记 101 阅读量为 120",
            noteIds=["101"],
        )

        result = validate_claims([claim], bundle)

        self.assertEqual(result["acceptedClaims"], [claim])

    def test_numeric_note_identity_cannot_replace_a_metric_value(self):
        bundle = build_evidence_bundle([
            make_note(101, "a1", title="无数字标题", views=120),
        ])
        claim = make_claim(
            "identity-as-metric",
            text="阅读量为 101",
            noteIds=["101"],
        )

        result = validate_claims([claim], bundle)

        self.assertEqual(result["acceptedClaims"], [])
        self.assertEqual(
            result["droppedClaims"][0]["codes"],
            ["UNSUPPORTED_NUMBER"],
        )

    def test_reverse_metric_number_cannot_reuse_unrelated_year(self):
        bundle = build_evidence_bundle([
            make_note("year-note", "a1", title="2026 年复盘", views=120),
        ])
        claim = make_claim(
            "year-as-reading",
            text="有 2026 次阅读",
            noteIds=["year-note"],
        )

        result = validate_claims([claim], bundle)

        self.assertEqual(result["acceptedClaims"], [])
        self.assertIn("UNSUPPORTED_NUMBER", result["droppedClaims"][0]["codes"])

    def test_duplicate_and_missing_note_ids_are_reported_and_excluded(self):
        bundle = build_evidence_bundle([
            make_note("", "a1"),
            make_note("n1", "a1"),
            make_note("n1", "a1"),
        ])

        self.assertEqual(bundle["knownNoteIds"], ["n1"])
        self.assertEqual(
            [item["code"] for item in bundle["invalidNotes"]],
            ["MISSING_NOTE_ID", "DUPLICATE_NOTE_ID"],
        )

    def test_frontend_evidence_shape_is_recomputed_from_nested_raw_source(self):
        bundle = build_evidence_bundle([{
            "noteId": 91,
            "accountId": 7,
            "accountName": "账号七",
            "title": "嵌套来源",
            "metrics": {
                "impressions": None,
                "views": 0,
                "cover_click_rate": None,
                "likes": 3,
                "comments": 1,
                "saves": None,
                "new_followers": 0,
                "shares": None,
                "avg_view_duration": None,
            },
            "materialEvidence": {"materialLevel": "M0"},
            "source": {
                "content": "【正文图片 OCR】\n图片1：完整正文材料。",
                "content_type": "长文",
                "cover_url": "https://img.example/cover.jpg",
                "material_source_evidence": {
                    "body_image_urls": ["https://img.example/body.jpg"],
                    "cover_role": "cover",
                    "cover_source": "official_metadata",
                    "cover_confirmed": True,
                },
            },
        }])

        note = bundle["notes"][0]
        self.assertEqual(note["noteId"], "91")
        self.assertEqual(note["accountId"], "7")
        self.assertEqual(note["materialEvidence"]["materialLevel"], "M4")
        self.assertTrue(note["clientEvidenceConflict"])
        self.assertIsNone(note["metrics"]["impressions"])
        self.assertEqual(note["metrics"]["views"], 0)
        self.assertEqual(note["metrics"]["newFollowers"], 0)
        self.assertIn("完整正文材料", note["bodyImageText"])

    def test_spoofed_client_m4_cannot_open_body_or_image_claims_for_raw_m0(self):
        bundle = build_evidence_bundle([
            make_note(
                "spoofed-m4",
                "a1",
                materialEvidence={
                    "materialLevel": "M4",
                    "allowedCapabilities": {
                        "bodyStructure": True,
                        "imageText": True,
                    },
                },
            ),
        ])
        note = bundle["notes"][0]
        self.assertEqual(note["materialEvidence"]["materialLevel"], "M0")
        self.assertTrue(note["clientEvidenceConflict"])

        result = validate_claims([
            make_claim(
                "spoofed-body",
                claimType="inference",
                text="从现有样本看，正文可能采用递进结构",
                capability="bodyStructure",
                noteIds=["spoofed-m4"],
            ),
            make_claim(
                "spoofed-image",
                claimType="inference",
                text="从现有样本看，正文图片文字可能包含检查步骤",
                capability="imageText",
                noteIds=["spoofed-m4"],
            ),
        ], bundle)

        self.assertEqual(result["acceptedClaims"], [])
        self.assertEqual(
            [item["codes"] for item in result["droppedClaims"]],
            [["CAPABILITY_BLOCKED"], ["CAPABILITY_BLOCKED"]],
        )

    def test_unreliable_cover_ocr_never_enters_reliable_prompt_material(self):
        bundle = build_evidence_bundle([make_note(
            "candidate",
            "a1",
            content="【封面 OCR】\n候选封面秘密文字",
            cover_url="https://img.example/candidate.jpg",
        )])

        note = bundle["notes"][0]
        self.assertEqual(note["materialEvidence"]["materialLevel"], "M0")
        self.assertEqual(note["coverText"], "")
        self.assertEqual(note["bodyImageText"], "")


class PromptRulesTest(unittest.TestCase):
    def test_shared_prompt_rules_cover_required_trust_boundaries(self):
        rules = render_trust_prompt_rules()

        self.assertIn("materialEvidence", rules)
        self.assertIn("allowedCapabilities", rules)
        self.assertIn("事实", rules)
        self.assertIn("推断", rules)
        self.assertIn("待验证", rules)
        self.assertIn("TOP", rules)
        self.assertIn("爆款", rules)
        self.assertIn("null", rules)
        self.assertIn("0", rules)
        self.assertIn("账号", rules)
        self.assertIn("笔记", rules)
        self.assertIn("causalAttribution", rules)
        self.assertIn("多余字段", rules)
        self.assertIn("verification 至少指定实际 accountId", rules)


class ClaimValidationTest(unittest.TestCase):
    def setUp(self):
        self.bundle = build_evidence_bundle([
            make_note(
                "n1",
                "a1",
                content="正文围绕计算习惯展开，共列出三个检查步骤。",
                views=439,
                likes=18,
                collects=None,
                comments=2,
                isTop=True,
            ),
            make_note(
                "n2",
                "a2",
                content="另一账号的正文材料。",
                views=120,
                likes=3,
                collects=1,
                comments=0,
            ),
            make_note("n0", "a1"),
        ])

    def test_valid_grounded_claim_is_kept(self):
        result = validate_claims([make_claim("c1")], self.bundle)

        self.assertEqual(result["acceptedClaims"], [make_claim("c1")])
        self.assertEqual(result["droppedClaims"], [])

    def test_unknown_note_and_cross_account_claims_are_dropped(self):
        claims = [
            make_claim("unknown", noteIds=["missing"]),
            make_claim("cross", noteIds=["n2"]),
        ]

        result = validate_claims(claims, self.bundle)

        self.assertEqual(result["acceptedClaims"], [])
        self.assertEqual(
            [item["codes"] for item in result["droppedClaims"]],
            [["UNKNOWN_NOTE"], ["CROSS_ACCOUNT_REFERENCE"]],
        )

    def test_unknown_account_is_dropped(self):
        result = validate_claims([
            make_claim("bad-account", accountId="missing-account"),
        ], self.bundle)

        self.assertEqual(result["droppedClaims"][0]["codes"], ["UNKNOWN_ACCOUNT"])

    def test_note_bound_claim_requires_account_identity(self):
        result = validate_claims([
            make_claim("missing-account", accountId=None),
        ], self.bundle)

        self.assertEqual(
            result["droppedClaims"][0]["codes"],
            ["CLAIM_SCHEMA_ERROR"],
        )

    def test_account_name_in_text_must_match_account_id(self):
        result = validate_claims([
            make_claim("wrong-account-name", text="账号a2笔记阅读量为 439"),
        ], self.bundle)

        self.assertEqual(
            result["droppedClaims"][0]["codes"],
            ["ACCOUNT_NAME_MISMATCH"],
        )

    def test_top_claimed_as_viral_is_dropped(self):
        result = validate_claims([
            make_claim("viral", text="TOP 笔记属于爆款，阅读量为 439"),
        ], self.bundle)

        self.assertEqual(result["droppedClaims"][0]["codes"], ["VIRAL_OVERCLAIM"])

    def test_null_metric_claimed_as_zero_is_dropped(self):
        result = validate_claims([
            make_claim("null-zero", text="笔记收藏量为 0"),
        ], self.bundle)

        self.assertEqual(result["droppedClaims"][0]["codes"], ["NULL_AS_ZERO"])

    def test_invented_number_is_dropped_but_known_number_is_kept(self):
        result = validate_claims([
            make_claim("known"),
            make_claim("invented", text="笔记阅读量为 9999"),
        ], self.bundle)

        self.assertEqual([item["claimId"] for item in result["acceptedClaims"]], ["known"])
        self.assertEqual(result["droppedClaims"][0]["codes"], ["UNSUPPORTED_NUMBER"])

    def test_deterministic_causal_language_is_dropped(self):
        result = validate_claims([
            make_claim(
                "cause",
                claimType="inference",
                text="标题结构直接导致阅读量达到 439",
                capability="titleTextObservation",
            ),
        ], self.bundle)

        self.assertEqual(result["droppedClaims"][0]["codes"], ["DETERMINISTIC_CAUSALITY"])

    def test_hedge_cannot_hide_deterministic_causality(self):
        texts = [
            "从现有样本看，标题就是阅读提升的唯一原因",
            "从现有样本看，这已经证明标题有效",
            "从现有样本看，该表达必然有效",
            "从现有样本看，标题导致阅读提升",
            "从现有样本看，标题是阅读提升的原因",
        ]

        for index, text in enumerate(texts):
            with self.subTest(text=text):
                result = validate_claims([
                    make_claim(
                        f"causal-{index}",
                        claimType="inference",
                        text=text,
                        capability="titleTextObservation",
                    ),
                ], self.bundle)
                self.assertEqual(
                    result["droppedClaims"][0]["codes"],
                    ["DETERMINISTIC_CAUSALITY"],
                )

    def test_text_facts_must_quote_authoritative_source(self):
        safe = make_claim(
            "safe-title",
            text="标题原文为《笔记n1》",
            capability="titleTextObservation",
            evidenceQuote="笔记n1",
        )
        fabricated_title = make_claim(
            "fabricated-title",
            text="标题写明春季招生名额已经开放",
            capability="titleTextObservation",
            evidenceQuote="春季招生名额已经开放",
        )
        fabricated_body = make_claim(
            "fabricated-body",
            text="正文明确说明春季招生名额已经开放",
            capability="bodyTheme",
            evidenceQuote="春季招生名额已经开放",
        )

        result = validate_claims(
            [safe, fabricated_title, fabricated_body],
            self.bundle,
        )

        self.assertEqual(result["acceptedClaims"], [safe])
        self.assertEqual(
            [item["codes"] for item in result["droppedClaims"]],
            [
                ["EVIDENCE_TEXT_UNGROUNDED"],
                ["EVIDENCE_TEXT_UNGROUNDED"],
            ],
        )

    def test_text_quote_punctuation_must_match_authoritative_source(self):
        bundle = build_evidence_bundle([
            make_note(
                "punctuation-note",
                "a1",
                title="不免费，送课程",
                views=120,
            ),
        ])
        claims = [
            make_claim(
                "reordered-text",
                text="标题原文为“不，免费送课程”",
                capability="titleTextObservation",
                noteIds=["punctuation-note"],
                evidenceQuote="不免费，送课程",
            ),
            make_claim(
                "reordered-quote",
                text="标题原文为“不，免费送课程”",
                capability="titleTextObservation",
                noteIds=["punctuation-note"],
                evidenceQuote="不，免费送课程",
            ),
        ]

        result = validate_claims(claims, bundle)

        self.assertEqual(result["acceptedClaims"], [])
        self.assertEqual(
            [item["codes"] for item in result["droppedClaims"]],
            [
                ["EVIDENCE_TEXT_UNGROUNDED"],
                ["EVIDENCE_TEXT_UNGROUNDED"],
            ],
        )

    def test_data_fact_cannot_smuggle_other_dimensions(self):
        suffixes = (
            "正文采用三段式结构",
            "正文包含 CTA",
            "封面颜色偏亮",
            "正文图片包含检查步骤",
            "账号已经被平台限流",
        )

        for index, suffix in enumerate(suffixes):
            with self.subTest(suffix=suffix):
                result = validate_claims([
                    make_claim(
                        f"smuggled-data-{index}",
                        text=f"阅读量为 439，{suffix}",
                    ),
                ], self.bundle)
                self.assertEqual(result["acceptedClaims"], [])
                self.assertIn(
                    "EVIDENCE_TEXT_UNGROUNDED",
                    result["droppedClaims"][0]["codes"],
                )

    def test_inference_template_cannot_smuggle_body_conclusion(self):
        result = validate_claims([
            make_claim(
                "smuggled-inference",
                claimType="inference",
                text=(
                    "从现有样本看，标题原文“笔记n1”可能值得在后续内容中继续测试，"
                    "正文采用三段式结构"
                ),
                capability="titleTextObservation",
                evidenceQuote="笔记n1",
            ),
        ], self.bundle)

        self.assertEqual(result["acceptedClaims"], [])
        self.assertIn(
            "EVIDENCE_TEXT_UNGROUNDED",
            result["droppedClaims"][0]["codes"],
        )

    def test_verification_cannot_smuggle_platform_diagnosis(self):
        result = validate_claims([
            make_claim(
                "smuggled-verification",
                claimType="verification",
                text="账号已经被平台限流，需要下一周期继续核对实际阅读记录",
            ),
        ], self.bundle)

        self.assertEqual(result["acceptedClaims"], [])
        self.assertIn(
            "EVIDENCE_TEXT_UNGROUNDED",
            result["droppedClaims"][0]["codes"],
        )

    def test_fact_label_cannot_carry_inference_or_action_language(self):
        claims = [
            make_claim(
                "fact-hedge",
                text="标题《笔记n1》可能有效",
                capability="titleTextObservation",
            ),
            make_claim(
                "fact-verification",
                text="建议通过后续测试验证标题《笔记n1》",
                capability="titleTextObservation",
            ),
        ]

        result = validate_claims(claims, self.bundle)

        self.assertEqual(result["acceptedClaims"], [])
        self.assertEqual(
            [item["codes"] for item in result["droppedClaims"]],
            [
                ["EPISTEMIC_LABEL_MISMATCH"],
                ["EPISTEMIC_LABEL_MISMATCH"],
            ],
        )

    def test_claim_type_requires_matching_certainty_language(self):
        result = validate_claims([
            make_claim(
                "unsafe-inference",
                claimType="inference",
                text="标题表达与阅读差异有关",
                capability="titleTextObservation",
            ),
            make_claim(
                "safe-inference",
                claimType="inference",
                text="从现有样本看，标题原文“笔记n1”可能值得在后续内容中继续测试",
                capability="titleTextObservation",
                evidenceQuote="笔记n1",
            ),
            make_claim(
                "unsafe-verification",
                claimType="verification",
                text="调整标题表达",
                capability="titleTextObservation",
            ),
            make_claim(
                "safe-verification",
                claimType="verification",
                text="建议通过后续内容测试验证标题表达",
                capability="titleTextObservation",
            ),
        ], self.bundle)

        self.assertEqual(
            [item["claimId"] for item in result["acceptedClaims"]],
            ["safe-inference", "safe-verification"],
        )
        self.assertEqual(
            [item["codes"] for item in result["droppedClaims"]],
            [["EPISTEMIC_LABEL_MISMATCH"], ["EPISTEMIC_LABEL_MISMATCH"]],
        )
        self.assertTrue(result["hasFatalViolations"])

    def test_text_only_chain_rejects_unseen_cover_pixel_details(self):
        bundle = build_evidence_bundle([
            make_note(
                "cover-note",
                "a1",
                content="【页面描述】\n可靠正文。\n\n【封面 OCR】\n五年级检查清单",
                cover_url="https://img.example/cover.jpg",
                sourceEvidence={
                    "cover_role": "cover",
                    "cover_source": "official_metadata",
                    "cover_confirmed": True,
                },
            ),
        ])
        claims = [
            make_claim(
                "pixel",
                claimType="inference",
                text="从现有样本看，封面颜色可能较明亮",
                capability="coverVisual",
                noteIds=["cover-note"],
                evidenceQuote="五年级检查清单",
            ),
            make_claim(
                "cover-text",
                claimType="inference",
                text="从现有样本看，封面文字原文“五年级检查清单”可能与标题主题相关",
                capability="coverVisual",
                noteIds=["cover-note"],
                evidenceQuote="五年级检查清单",
            ),
        ]

        result = validate_claims(claims, bundle)

        self.assertEqual(
            [item["claimId"] for item in result["acceptedClaims"]],
            ["cover-text"],
        )
        self.assertEqual(
            result["droppedClaims"][0]["codes"],
            ["UNSUPPORTED_VISUAL_DETAIL"],
        )

    def test_extra_field_is_dropped(self):
        result = validate_claims([
            make_claim("extra", confidence=0.98),
        ], self.bundle)

        self.assertEqual(result["droppedClaims"][0]["codes"], ["CLAIM_SCHEMA_ERROR"])

    def test_blocked_capability_is_deleted_locally(self):
        result = validate_claims([
            make_claim(
                "blocked",
                text="空材料笔记使用了三段式正文结构",
                capability="bodyStructure",
                noteIds=["n0"],
            ),
            make_claim("safe"),
        ], self.bundle)

        self.assertEqual([item["claimId"] for item in result["acceptedClaims"]], ["safe"])
        self.assertEqual(
            result["droppedClaims"][0]["codes"],
            ["CAPABILITY_BLOCKED"],
        )
        self.assertTrue(result["hasSafeClaims"])

    def test_mixed_note_claim_cannot_borrow_m4_capability_for_m0(self):
        result = validate_claims([
            make_claim(
                "mixed",
                text="两篇笔记都使用了三段式正文结构",
                capability="bodyStructure",
                noteIds=["n0", "n1"],
            ),
        ], self.bundle)

        self.assertEqual(
            result["droppedClaims"][0]["codes"],
            ["MULTI_NOTE_CLAIM_FORBIDDEN"],
        )

    def test_multi_note_aggregate_wording_cannot_bypass_single_note_boundary(self):
        result = validate_claims([
            make_claim(
                "multi-note-total",
                text="两篇笔记总阅读量为 559",
                noteIds=["n1", "n0"],
            ),
        ], self.bundle)

        self.assertEqual(
            result["droppedClaims"][0]["codes"],
            ["MULTI_NOTE_CLAIM_FORBIDDEN"],
        )

    def test_duplicate_claim_id_is_dropped_without_affecting_first_claim(self):
        result = validate_claims([
            make_claim("same"),
            make_claim("same"),
        ], self.bundle)

        self.assertEqual(len(result["acceptedClaims"]), 1)
        self.assertEqual(result["droppedClaims"][0]["codes"], ["DUPLICATE_CLAIM_ID"])
        self.assertTrue(result["hasFatalViolations"])

    def test_only_blocked_capability_is_locally_droppable(self):
        local_result = validate_claims([
            make_claim(
                "blocked",
                text="空材料笔记使用了三段式正文结构",
                capability="bodyStructure",
                noteIds=["n0"],
            ),
            make_claim("safe"),
        ], self.bundle)
        fatal_result = validate_claims([
            make_claim("unknown", noteIds=["missing"]),
            make_claim("safe"),
        ], self.bundle)

        self.assertFalse(local_result["hasFatalViolations"])
        self.assertEqual(local_result["fatalViolations"], [])
        self.assertTrue(fatal_result["hasFatalViolations"])
        self.assertEqual(fatal_result["fatalViolations"][0]["codes"], ["UNKNOWN_NOTE"])

    def test_aggregate_fact_without_note_ids_uses_known_report_numbers(self):
        empty_bundle = build_evidence_bundle([], known_numbers=["发布 1 篇，总阅读 120"])
        claim = make_claim(
            "aggregate",
            text="本周发布 1 篇，总阅读 120",
            capability="dataFacts",
            accountId=None,
            noteIds=[],
        )

        result = validate_claims([claim], empty_bundle)

        self.assertEqual(result["acceptedClaims"], [claim])
        self.assertFalse(result["hasFatalViolations"])

    def test_verification_with_evidence_requires_account_scope(self):
        claim = make_claim(
            "unscoped-verification",
            claimType="verification",
            text="建议通过后续内容测试验证标题表达",
            capability="titleTextObservation",
            accountId=None,
            noteIds=[],
        )

        result = validate_claims([claim], self.bundle)

        self.assertEqual(result["acceptedClaims"], [])
        self.assertEqual(
            result["droppedClaims"][0]["codes"],
            ["UNSCOPED_VERIFICATION"],
        )

    def test_report_date_cannot_be_reused_as_an_aggregate_metric(self):
        bundle = build_evidence_bundle(
            [],
            known_numbers=[
                "报告周期：2026-07-06 至 2026-07-12\n总阅读 120",
            ],
        )
        claim = make_claim(
            "report-year-as-reading",
            text="平均阅读量为 2026",
            capability="dataFacts",
            accountId=None,
            noteIds=[],
        )

        result = validate_claims([claim], bundle)

        self.assertEqual(result["acceptedClaims"], [])
        self.assertIn(
            "UNSUPPORTED_NUMBER",
            result["droppedClaims"][0]["codes"],
        )

    def test_null_metric_written_with_chinese_zero_is_dropped(self):
        texts = ["笔记收藏量为零", "本期零收藏"]
        for index, text in enumerate(texts):
            with self.subTest(text=text):
                result = validate_claims([
                    make_claim(f"null-zero-cn-{index}", text=text),
                ], self.bundle)
                self.assertEqual(
                    result["droppedClaims"][0]["codes"],
                    ["NULL_AS_ZERO"],
                )

    def test_null_metric_written_as_no_result_is_dropped(self):
        texts = ["阅读量没有产生", "没有获得阅读"]
        for index, text in enumerate(texts):
            with self.subTest(text=text):
                result = validate_claims([
                    make_claim(
                        f"null-no-result-{index}",
                        text=text,
                        noteIds=["n0"],
                    ),
                ], self.bundle)
                self.assertEqual(
                    result["droppedClaims"][0]["codes"],
                    ["NULL_AS_ZERO"],
                )


class SafeErrorClassificationTest(unittest.TestCase):
    def test_timeout_is_classified_without_raw_details(self):
        result = classify_ai_error(
            "APITimeoutError: request timeout, Authorization: Bearer sk-secret-value"
        )

        self.assertEqual(result, {
            "code": "AI_TIMEOUT",
            "message": "AI 请求超时，请稍后重试",
            "retryable": True,
        })
        self.assertNotIn("secret", str(result))

    def test_unknown_error_uses_safe_generic_message(self):
        result = classify_ai_error(RuntimeError("database path and private payload"))

        self.assertEqual(result, {
            "code": "AI_INTERNAL_ERROR",
            "message": "AI 处理失败，请稍后重试",
            "retryable": False,
        })
        self.assertNotIn("database", str(result))


if __name__ == "__main__":
    unittest.main()
