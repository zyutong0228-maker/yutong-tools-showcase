import json
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

import db_governance
from report_service import (
    ReportService,
    ReportServiceError,
    SNAPSHOT_LIMITS,
)


class ReportServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.database = self.root / "report-test.db"
        self.backups = self.root / "backups"
        with sqlite3.connect(self.database) as conn:
            conn.execute("CREATE TABLE seed (id INTEGER PRIMARY KEY)")
        db_governance.apply_migrations(self.database, self.backups)
        self.service = ReportService(self.connect)

    def tearDown(self):
        self.temp.cleanup()

    def connect(self):
        conn = sqlite3.connect(self.database)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def create_payload(self, report_type="single", source_report_id=None):
        accounts = [{"id": 1, "name": "账号旧名"}]
        if report_type == "matrix":
            accounts.append({"id": 2, "name": "矩阵账号"})
        return {
            "report_type": report_type,
            "generation_mode": "local",
            "title": "单账号周报" if report_type == "single" else "矩阵周报",
            "account_scope": {"accounts": accounts},
            "period": {
                "dateFrom": "2026-07-01",
                "dateTo": "2026-07-07",
                "timezone": "Asia/Shanghai",
                "preset": "7d",
            },
            "configuration": {
                "modules": {"topNotes": True, "problemNotes": True, "actions": True},
                "tone": "direct",
                "generation": {"mode": "local"},
            },
            "business_rules_version": "r6.1",
            "report_schema_version": 1,
            "application_version": "2.0.0+r9",
            "source_report_id": source_report_id,
        }

    def snapshots(self):
        return {
            "facts_snapshot": {
                "metrics": {"views": 1000, "engagementRate": 8.2},
                "topContent": [{"noteId": 7, "title": "历史标题", "views": 500}],
                "problemContent": [],
                "accountRankings": [],
                "contentPatterns": [],
                "sampleStatus": {"status": "sufficient", "count": 3},
                "evidenceObjects": [{"noteId": 7, "metric": "views", "value": 500}],
                "evidenceNoteIds": [7],
                "sourcePeriod": {"dateFrom": "2026-07-01", "dateTo": "2026-07-07"},
                "businessRulesVersion": "r6.1",
            },
            "content_snapshot": {
                "renderer": "single-weekly-v1",
                "report": {"conclusion": "历史结论", "topNotes": [{"title": "历史标题"}]},
                "markdown": "# 账号旧名周报\n\n历史结论\n",
            },
        }

    def completed_report(self, report_type="single", source_report_id=None):
        created = self.service.create_report(**self.create_payload(report_type, source_report_id))
        return self.service.mark_report_completed(created["reportId"], **self.snapshots())

    def test_single_and_matrix_reports_receive_random_stable_ids(self):
        single = self.service.create_report(**self.create_payload("single"))
        matrix = self.service.create_report(**self.create_payload("matrix"))
        self.assertNotEqual(single["reportId"], matrix["reportId"])
        self.assertEqual(uuid.UUID(single["reportId"]).version, 4)
        self.assertEqual(uuid.UUID(matrix["reportId"]).version, 4)
        self.assertEqual(self.service.get_report(single["reportId"])["reportId"], single["reportId"])

    def test_completed_snapshot_is_immutable_and_source_changes_do_not_affect_it(self):
        report = self.completed_report()
        report_id = report["reportId"]
        before = self.service.get_report(report_id)
        with self.connect() as conn:
            conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, title TEXT)")
            conn.execute("INSERT INTO notes VALUES (7, '新标题')")
            conn.execute("UPDATE notes SET title='又一个标题' WHERE id=7")
            conn.execute("DELETE FROM notes WHERE id=7")
        after = self.service.get_report(report_id)
        self.assertEqual(after["factsSnapshot"], before["factsSnapshot"])
        self.assertEqual(after["contentSnapshot"], before["contentSnapshot"])
        self.assertEqual(after["accountScope"]["accounts"][0]["name"], "账号旧名")
        with self.assertRaisesRegex(ReportServiceError, "不可修改"):
            self.service.mark_report_completed(report_id, **self.snapshots())

    def test_archived_snapshot_rejects_content_replacement(self):
        completed = self.completed_report()
        report_id = completed["reportId"]
        before = self.service.get_report(report_id)
        archived = self.service.archive_report(report_id)
        self.assertEqual(archived["status"], "archived")

        replacement = self.snapshots()
        replacement["facts_snapshot"]["metrics"]["views"] = 9999
        replacement["content_snapshot"]["markdown"] = "# 被拒绝的新内容"
        with self.assertRaises(ReportServiceError):
            self.service.mark_report_completed(report_id, **replacement)

        after = self.service.get_report(report_id, include_archived=True)
        self.assertEqual(after["status"], "archived")
        self.assertEqual(after["factsSnapshot"], before["factsSnapshot"])
        self.assertEqual(after["contentSnapshot"], before["contentSnapshot"])

    def test_rule_version_and_account_name_are_snapshots(self):
        report = self.completed_report()
        loaded = self.service.get_report(report["reportId"])
        self.assertEqual(loaded["businessRulesVersion"], "r6.1")
        self.assertEqual(loaded["accountScope"]["accounts"][0]["name"], "账号旧名")

    def test_regeneration_creates_new_id_and_source_relation(self):
        source = self.completed_report()
        regenerated = self.completed_report(source_report_id=source["reportId"])
        self.assertNotEqual(source["reportId"], regenerated["reportId"])
        self.assertEqual(regenerated["sourceReportId"], source["reportId"])
        self.assertEqual(self.service.get_report(source["reportId"])["contentSnapshot"], source["contentSnapshot"])

    def test_status_transitions_archive_restore_and_safe_failure(self):
        generating = self.service.create_report(**self.create_payload())
        self.assertEqual(generating["status"], "generating")
        failed = self.service.mark_report_failed(
            generating["reportId"],
            {"code": "provider_timeout", "message": "生成超时，请重试", "category": "timeout"},
        )
        self.assertEqual(failed["status"], "failed")
        self.assertNotIn("trace", json.dumps(failed, ensure_ascii=False).lower())
        archived = self.service.archive_report(failed["reportId"])
        self.assertEqual(archived["status"], "archived")
        with self.assertRaisesRegex(ReportServiceError, "已归档"):
            self.service.get_report(failed["reportId"])
        self.assertEqual(self.service.get_report(failed["reportId"], include_archived=True)["status"], "archived")
        restored = self.service.restore_report(failed["reportId"])
        self.assertEqual(restored["status"], "failed")

        unsafe = self.service.create_report(**self.create_payload())
        sanitized = self.service.mark_report_failed(
            unsafe["reportId"],
            {"code": "raw", "message": "Traceback /Users/private/app.py token=secret", "category": "raw"},
        )
        self.assertEqual(sanitized["error"]["code"], "report_generation_failed")
        self.assertNotIn("/Users", json.dumps(sanitized, ensure_ascii=False))

    def test_list_paginates_filters_and_hides_archived_by_default(self):
        first = self.completed_report("single")
        matrix = self.completed_report("matrix")
        self.service.archive_report(first["reportId"])
        normal = self.service.list_reports(page=1, page_size=1)
        self.assertEqual(normal["total"], 1)
        self.assertEqual(normal["items"][0]["reportId"], matrix["reportId"])
        self.assertNotIn("contentSnapshot", normal["items"][0])
        self.assertEqual(self.service.list_reports(report_type="matrix")["total"], 1)
        self.assertEqual(self.service.list_reports(account_id=2)["total"], 1)
        self.assertEqual(self.service.list_reports(status="archived")["total"], 1)

    def test_created_range_filter_hits_and_rejects_invalid_ranges(self):
        early = self.completed_report()
        middle = self.completed_report()
        late = self.completed_report()
        with self.connect() as conn:
            conn.execute("UPDATE reports SET created_at=? WHERE report_id=?", ("2026-07-01T08:00:00+00:00", early["reportId"]))
            conn.execute("UPDATE reports SET created_at=? WHERE report_id=?", ("2026-07-05T09:30:00+00:00", middle["reportId"]))
            conn.execute("UPDATE reports SET created_at=? WHERE report_id=?", ("2026-07-09T10:00:00+00:00", late["reportId"]))

        filtered = self.service.list_reports(created_from="2026-07-02", created_to="2026-07-08")
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["items"][0]["reportId"], middle["reportId"])

        inclusive = self.service.list_reports(created_from="2026-07-01", created_to="2026-07-05")
        self.assertEqual(inclusive["total"], 2)
        self.assertEqual(
            {item["reportId"] for item in inclusive["items"]},
            {early["reportId"], middle["reportId"]},
        )

        with self.assertRaisesRegex(ReportServiceError, "生成日期范围无效"):
            self.service.list_reports(created_from="2026-07-08", created_to="2026-07-02")
        with self.assertRaisesRegex(ReportServiceError, "日期格式无效"):
            self.service.list_reports(created_from="2026-13-01")
        with self.assertRaisesRegex(ReportServiceError, "日期格式无效"):
            self.service.list_reports(created_to="2026-07-32")

    def test_period_reverse_cases_raise_invalid_report_input(self):
        base = {"dateFrom": "2026-07-01", "dateTo": "2026-07-07", "timezone": "Asia/Shanghai", "preset": "7d"}
        invalid_periods = [
            {**base, "dateFrom": "2026-07-08"},
            {"dateFrom": "2026-07-01", "dateTo": "2026-07-07"},
            {**base, "timezone": "UTC"},
        ]
        for period in invalid_periods:
            payload = self.create_payload()
            payload["period"] = period
            with self.assertRaises(ReportServiceError) as ctx:
                self.service.create_report(**payload)
            self.assertEqual(ctx.exception.code, "invalid_report_input", period)

    def test_generating_report_archive_restore_returns_to_generating(self):
        report = self.service.create_report(**self.create_payload())
        archived = self.service.archive_report(report["reportId"])
        self.assertEqual(archived["status"], "archived")
        restored = self.service.restore_report(report["reportId"])
        self.assertEqual(restored["status"], "generating")

    def test_restore_falls_back_to_completed_when_pre_archive_status_is_null(self):
        report = self.completed_report()
        self.service.archive_report(report["reportId"])
        with self.connect() as conn:
            conn.execute("UPDATE reports SET status_before_archive=NULL WHERE report_id=?", (report["reportId"],))
        restored = self.service.restore_report(report["reportId"])
        # baseline-pinned: status_before_archive 为 NULL 时按当前实现兜底恢复为 completed，真实前置状态会丢失
        self.assertEqual(restored["status"], "completed")

    def test_invalid_id_missing_report_and_state_errors_are_safe(self):
        with self.assertRaisesRegex(ReportServiceError, "格式无效"):
            self.service.get_report("../../data/database/xhs_data.db")
        with self.assertRaisesRegex(ReportServiceError, "不存在"):
            self.service.get_report(str(uuid.uuid4()))
        generating = self.service.create_report(**self.create_payload())
        with self.assertRaisesRegex(ReportServiceError, "仍在生成"):
            self.service.require_completed_report(generating["reportId"])
        failed = self.service.mark_report_failed(
            generating["reportId"], {"code": "failed", "message": "生成失败", "category": "generation"}
        )
        with self.assertRaisesRegex(ReportServiceError, "生成失败"):
            self.service.require_completed_report(failed["reportId"])

    def test_corrupt_and_unsupported_snapshots_never_fall_back(self):
        report = self.completed_report()
        with self.connect() as conn:
            conn.execute("DROP TRIGGER reports_completed_snapshot_immutable")
            conn.execute("UPDATE reports SET content_snapshot_json='{' WHERE report_id=?", (report["reportId"],))
        with self.assertRaisesRegex(ReportServiceError, "快照损坏"):
            self.service.get_report(report["reportId"])

        supported = self.completed_report()
        with self.connect() as conn:
            conn.execute("UPDATE reports SET report_schema_version=999 WHERE report_id=?", (supported["reportId"],))
        with self.assertRaisesRegex(ReportServiceError, "版本暂不支持"):
            self.service.get_report(supported["reportId"])

    def test_oversized_sensitive_and_binary_snapshots_are_rejected(self):
        created = self.service.create_report(**self.create_payload())
        oversized = self.snapshots()
        oversized["facts_snapshot"] = {"payload": "x" * (SNAPSHOT_LIMITS["facts_snapshot"] + 1)}
        with self.assertRaisesRegex(ReportServiceError, "大小上限"):
            self.service.mark_report_completed(created["reportId"], **oversized)

        for unsafe in (
            {"api_token": "secret"},
            {"path": "/Users/private/report.xlsx"},
            {"image": "data:image/png;base64,AAA"},
            {"url": "https://example.com/image.png?token=secret"},
        ):
            next_report = self.service.create_report(**self.create_payload())
            snapshots = self.snapshots()
            snapshots["content_snapshot"] = unsafe
            with self.assertRaisesRegex(ReportServiceError, "敏感或不安全"):
                self.service.mark_report_completed(next_report["reportId"], **snapshots)


if __name__ == "__main__":
    unittest.main()
