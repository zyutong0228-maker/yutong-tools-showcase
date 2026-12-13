import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import main


class LegacyInsightDisabledTest(unittest.TestCase):
    def test_analyze_endpoint_never_calls_overwrite_markdown_storage(self):
        request = main.AnalyzeRequest(
            account_id=1,
            note_id=2,
            note_text="客户端正文",
            manual=True,
        )
        expected = {"ok": True, "structured": {"claims": []}}

        with patch.object(
            main.deep_analysis,
            "validate_note_cover_urls",
            return_value=None,
        ), patch.object(
            main.deep_analysis,
            "analyze_note",
            return_value=expected,
        ) as analyze_note, patch.object(
            main.deep_analysis,
            "save_to_markdown",
        ) as save_to_markdown:
            result = main.analyze(request, auth="test")

        self.assertEqual(result, expected)
        analyze_note.assert_called_once_with(
            account_id=1,
            note_id=2,
            note_text="客户端正文",
            images=None,
        )
        save_to_markdown.assert_not_called()

    def test_manual_legacy_insight_preserves_existing_delegation(self):
        expected = {"ok": True, "diagnosis": {"source": "fake"}}
        with patch.object(
            main.insight_engine,
            "generate_insight",
            return_value=expected,
        ) as generate:
            result = main.get_insight(
                account_id=1,
                weeks=2,
                manual=True,
                auth="test",
            )

        self.assertEqual(result, expected)
        generate.assert_called_once_with(
            1,
            weeks=2,
            start_date=None,
            end_date=None,
            date_anchor=None,
            date_mode=None,
        )

    def test_weekly_endpoint_rebuilds_client_evidence_from_database(self):
        request = main.WeeklyOptimizeRequest(
            scope="single",
            reportMarkdown="# 周报\n客户端底稿",
            evidenceNotes=[{
                "noteId": 101,
                "accountId": 7,
                "title": "客户端伪造标题",
                "content": "客户端伪造完整正文和图片 OCR",
                "metrics": {"views": 9999},
                "sourceEvidence": {
                    "body_image_urls": ["https://img.example/forged.jpg"],
                },
            }],
        )
        database_note = {
            "id": 101,
            "account_id": 7,
            "account_name": "数据库账号",
            "title": "数据库标题",
            "content": "",
            "content_type": "图文",
            "cover_url": "",
            "views": 120,
            "likes": 8,
            "saves": 5,
            "comments": 2,
        }
        expected = {"success": True, "data": {"source": "fake"}}

        with patch.object(
            main.db,
            "get_note_by_id",
            return_value=database_note,
        ) as get_note, patch.object(
            main.weekly_optimize,
            "optimize_weekly_report",
            return_value=expected,
        ) as optimize:
            result = main.weekly_optimize_endpoint(request, auth="test")

        self.assertEqual(result, expected)
        get_note.assert_called_once_with(101)
        optimize.assert_called_once_with(
            request,
            authoritative_evidence_notes=[database_note],
        )
        forwarded = optimize.call_args.kwargs["authoritative_evidence_notes"][0]
        self.assertNotIn("客户端伪造", str(forwarded))
        self.assertEqual(forwarded["views"], 120)

    def test_weekly_endpoint_rejects_missing_or_mismatched_note_identity(self):
        cases = (
            (
                "missing",
                [{"noteId": 101, "accountId": 7}],
                None,
            ),
            (
                "account-mismatch",
                [{"noteId": 101, "accountId": 8}],
                {
                    "id": 101,
                    "account_id": 7,
                    "account_name": "数据库账号",
                },
            ),
            (
                "duplicate",
                [
                    {"noteId": 101, "accountId": 7},
                    {"noteId": 101, "accountId": 7},
                ],
                {
                    "id": 101,
                    "account_id": 7,
                    "account_name": "数据库账号",
                },
            ),
        )

        for name, evidence_notes, database_note in cases:
            with self.subTest(name=name):
                request = main.WeeklyOptimizeRequest(
                    scope="single",
                    reportMarkdown="# 周报",
                    evidenceNotes=evidence_notes,
                )
                with patch.object(
                    main.db,
                    "get_note_by_id",
                    return_value=database_note,
                ), patch.object(
                    main.weekly_optimize,
                    "optimize_weekly_report",
                ) as optimize:
                    result = main.weekly_optimize_endpoint(request, auth="test")

                self.assertFalse(result["success"])
                self.assertEqual(result["errorType"], "AI_INVALID_EVIDENCE")
                optimize.assert_not_called()

    def test_weekly_endpoint_preserves_legacy_request_without_evidence_notes(self):
        request = main.WeeklyOptimizeRequest(
            scope="single",
            reportMarkdown="# 周报\n账号已经被平台限流",
        )
        expected = {"success": True, "data": {"source": "legacy-safe-mode"}}

        with patch.object(
            main.weekly_optimize,
            "optimize_weekly_report",
            return_value=expected,
        ) as optimize:
            result = main.weekly_optimize_endpoint(request, auth="test")

        self.assertEqual(result, expected)
        optimize.assert_called_once_with(request)

    def test_insight_requires_manual_trigger_and_skips_generation(self):
        with patch.object(
            main.insight_engine,
            "generate_insight",
        ) as generate:
            result = main.get_insight(
                account_id=1,
                weeks=2,
                manual=False,
                auth="test",
            )

        self.assertFalse(result["ok"])
        self.assertIn("手动触发", result["error"])
        generate.assert_not_called()

    def test_analyze_requires_manual_trigger_and_skips_analysis(self):
        request = main.AnalyzeRequest(
            account_id=1,
            note_id=2,
            note_text="客户端正文",
            manual=False,
        )
        with patch.object(
            main.deep_analysis,
            "analyze_note",
        ) as analyze_note:
            result = main.analyze(request, auth="test")

        self.assertFalse(result["ok"])
        self.assertIn("手动触发", result["error"])
        analyze_note.assert_not_called()

    def test_weekly_endpoint_dispatches_direct_generate_mode_with_authoritative_evidence(self):
        database_note = {
            "id": 101,
            "account_id": 7,
            "account_name": "数据库账号",
            "publish_date": "2026-07-10",
            "title": "数据库标题",
            "content": "",
            "views": 120,
        }
        request = main.WeeklyOptimizeRequest(
            scope="single",
            reportMarkdown="# 周报",
            mode="direct_generate",
            evidenceNotes=[{"noteId": 101, "accountId": 7}],
        )
        expected = {"success": True, "data": {"source": "fake-direct"}}

        with patch.object(
            main.db,
            "get_note_by_id",
            return_value=database_note,
        ), patch.object(
            main.weekly_optimize,
            "direct_generate_weekly_report",
            return_value=expected,
        ) as direct, patch.object(
            main.weekly_optimize,
            "optimize_weekly_report",
        ) as optimize:
            result = main.weekly_optimize_endpoint(request, auth="test")

        self.assertEqual(result, expected)
        direct.assert_called_once()
        forwarded = direct.call_args.kwargs["authoritative_evidence_notes"]
        self.assertEqual(forwarded[0]["id"], 101)
        self.assertEqual(forwarded[0]["title"], "数据库标题")
        optimize.assert_not_called()

    def test_weekly_endpoint_defaults_to_optimize_mode_with_authoritative_evidence(self):
        database_note = {
            "id": 101,
            "account_id": 7,
            "account_name": "数据库账号",
            "publish_date": "2026-07-10",
            "title": "数据库标题",
            "content": "",
            "views": 120,
        }
        # baseline-pinned: mode 缺省时模型默认值即 "optimize"，走 optimize_weekly_report
        request = main.WeeklyOptimizeRequest(
            scope="single",
            reportMarkdown="# 周报",
            evidenceNotes=[{"noteId": 101, "accountId": 7}],
        )
        expected = {"success": True, "data": {"source": "fake-optimize"}}

        with patch.object(
            main.db,
            "get_note_by_id",
            return_value=database_note,
        ), patch.object(
            main.weekly_optimize,
            "direct_generate_weekly_report",
        ) as direct, patch.object(
            main.weekly_optimize,
            "optimize_weekly_report",
            return_value=expected,
        ) as optimize:
            result = main.weekly_optimize_endpoint(request, auth="test")

        self.assertEqual(result, expected)
        optimize.assert_called_once()
        forwarded = optimize.call_args.kwargs["authoritative_evidence_notes"]
        self.assertEqual(forwarded[0]["id"], 101)
        direct.assert_not_called()

    def test_insight_endpoint_rejects_unauthenticated_request_when_auth_enabled(self):
        with patch.object(main, "AUTH_ENABLED", True):
            client = TestClient(main.app)
            response = client.get(
                "/api/insight",
                params={"account_id": 1, "manual": "true"},
            )

        self.assertEqual(response.status_code, 401)

    def test_weekly_endpoint_rejects_notes_outside_account_or_period_scope(self):
        notes = {
            101: {
                "id": 101,
                "account_id": 7,
                "account_name": "账号甲",
                "publish_date": "2026-07-10",
            },
            102: {
                "id": 102,
                "account_id": 8,
                "account_name": "账号乙",
                "publish_date": "2026-07-20",
            },
        }
        cases = (
            (
                "single-cross-account",
                main.WeeklyOptimizeRequest(
                    scope="single",
                    reportMarkdown="# 周报",
                    evidenceNotes=[
                        {"noteId": 101, "accountId": 7},
                        {"noteId": 102, "accountId": 8},
                    ],
                ),
            ),
            (
                "matrix-account-range",
                main.WeeklyOptimizeRequest(
                    scope="matrix",
                    reportMarkdown="# 周报",
                    accounts=["账号甲"],
                    evidenceNotes=[{"noteId": 102, "accountId": 8}],
                ),
            ),
            (
                "period-range",
                main.WeeklyOptimizeRequest(
                    scope="single",
                    reportMarkdown="# 周报",
                    period=main.PeriodInfo(
                        start="2026-07-01",
                        end="2026-07-15",
                    ),
                    evidenceNotes=[{"noteId": 102, "accountId": 8}],
                ),
            ),
        )

        for name, request in cases:
            with self.subTest(name=name), patch.object(
                main.db,
                "get_note_by_id",
                side_effect=lambda note_id: notes.get(note_id),
            ), patch.object(
                main.weekly_optimize,
                "optimize_weekly_report",
            ) as optimize:
                result = main.weekly_optimize_endpoint(request, auth="test")

            self.assertFalse(result["success"])
            self.assertEqual(result["errorType"], "AI_INVALID_EVIDENCE")
            optimize.assert_not_called()


if __name__ == "__main__":
    unittest.main()
