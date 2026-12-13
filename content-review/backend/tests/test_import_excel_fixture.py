import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

import openpyxl

import database
import settings


FIXTURE_PATH = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "import_weekly_sample.xlsx"

HEADERS = ["笔记标题", "首次发布时间", "体裁", "曝光", "观看量", "封面点击率", "点赞", "评论",
           "收藏", "涨粉", "分享", "人均观看时长", "弹幕"]


class ExcelFixtureImportTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._patcher = patch.object(settings, "DB_PATH", Path(self.temp_dir.name) / "test.db")
        self._patcher.start()
        database.init_db()
        conn = database.get_connection()
        self.account_id = conn.execute("INSERT INTO accounts (name) VALUES (?)", ("测试账号A",)).lastrowid
        conn.commit()
        conn.close()

    def tearDown(self):
        self._patcher.stop()
        self.temp_dir.cleanup()

    def parse(self, overwrite=False):
        return database.parse_notes_from_excel(self.account_id, FIXTURE_PATH, overwrite=overwrite)

    def items_by_title(self, items, title):
        return [item for item in items if item["title"] == title]

    def test_fixture_structure_matches_real_xhs_export_layout(self):
        wb = openpyxl.load_workbook(FIXTURE_PATH)
        self.assertEqual(wb.sheetnames, ["Sheet1"])
        ws = wb["Sheet1"]
        self.assertEqual(str(list(ws.merged_cells.ranges)[0]), "A1:M1")
        self.assertEqual(ws.cell(1, 1).value, "最多导出排序后前1000条笔记")
        self.assertEqual([ws.cell(2, c).value for c in range(1, 14)], HEADERS)
        self.assertEqual(ws.max_column, 13)
        self.assertEqual(ws.max_row - 2, 18)

    def test_parse_planned_actions_and_summary_counts(self):
        items, summary = self.parse()
        self.assertEqual(summary["total_count"], 18)
        self.assertEqual(summary["insert_count"], 15)
        self.assertEqual(summary["skip_count"], 1)
        self.assertEqual(summary["error_count"], 1)
        self.assertEqual(summary["review_count"], 1)
        self.assertEqual(
            summary["total_count"],
            sum(summary[f"{action}_count"] for action in ("insert", "update", "skip", "error", "review")),
        )

        normal = self.items_by_title(items, "测试笔记02")[0]
        self.assertEqual(normal["planned_action"], "insert")
        self.assertEqual(normal["field_errors"], [])
        self.assertEqual(normal["_excel_data"]["impressions"], 301)
        self.assertEqual(normal["publish_date"], "2026-09-23")
        self.assertEqual(normal["publish_at"], "2026-09-23 21:17:30")

    def test_in_file_duplicate_title_goes_to_skip_branch(self):
        items, _ = self.parse()
        duplicates = self.items_by_title(items, "测试笔记01")
        self.assertEqual(len(duplicates), 2)
        self.assertEqual(duplicates[0]["planned_action"], "insert")
        self.assertEqual(duplicates[1]["planned_action"], "skip")
        self.assertIn("同一导入文件内重复记录", duplicates[1]["warnings"])

    def test_bad_number_row_is_error_and_keeps_raw_value(self):
        items, summary = self.parse()
        bad = self.items_by_title(items, "测试笔记05")[0]
        self.assertEqual(bad["planned_action"], "error")
        exposure_errors = [e for e in bad["field_errors"] if e["field"] == "曝光"]
        self.assertEqual(len(exposure_errors), 1)
        self.assertEqual(exposure_errors[0]["raw_value"], "abc")
        self.assertEqual(exposure_errors[0]["reason"], "无法解析为数字")

    def test_missing_date_row_is_review_and_not_counted_as_insert(self):
        items, summary = self.parse()
        missing = self.items_by_title(items, "测试笔记10")[0]
        self.assertEqual(missing["planned_action"], "review")
        self.assertEqual(missing["publish_date"], "")
        self.assertIn("未提供发布日期", missing["warnings"])
        self.assertEqual(summary["missing_date_count"], 1)

    def test_zero_impressions_boundary_row_is_valid_insert(self):
        items, _ = self.parse()
        zero = self.items_by_title(items, "测试笔记06")[0]
        self.assertEqual(zero["planned_action"], "insert")
        self.assertEqual(zero["field_errors"], [])
        self.assertEqual(zero["_excel_data"]["impressions"], 0)

    def test_commit_first_import_writes_only_insert_rows(self):
        items, summary = self.parse()
        inserted, updated, skipped, missing_dates, errors = database.commit_import_items(
            self.account_id, items, "excel"
        )
        self.assertEqual((inserted, updated, skipped), (15, 0, 1))
        self.assertEqual(len(errors), 1)
        self.assertIn("测试笔记05", errors[0])

        conn = database.get_connection()
        rows = conn.execute(
            "SELECT title, impressions FROM notes WHERE account_id = ?", (self.account_id,)
        ).fetchall()
        conn.close()
        self.assertEqual(len(rows), 15)
        titles = [row[0] for row in rows]
        self.assertEqual(titles.count("测试笔记01"), 1)
        self.assertNotIn("测试笔记05", titles)
        self.assertNotIn("测试笔记10", titles)
        zero_row = [row for row in rows if row[0] == "测试笔记06"][0]
        self.assertEqual(zero_row[1], 0)

    def test_reimport_existing_titles_skip_or_update_by_overwrite_flag(self):
        items, _ = self.parse()
        database.commit_import_items(self.account_id, items, "excel")

        items_off, summary_off = self.parse(overwrite=False)
        self.assertEqual(summary_off["skip_count"], 16)
        self.assertEqual(summary_off["error_count"], 1)
        self.assertEqual(summary_off["review_count"], 1)
        matched = [item for item in items_off if item["planned_action"] == "skip"
                   and "已精确匹配同标题同日期记录" in item["warnings"]]
        self.assertEqual(len(matched), 15)
        self.assertTrue(all(item["_matched_note_id"] for item in matched))

        items_on, summary_on = self.parse(overwrite=True)
        self.assertEqual(summary_on["update_count"], 15)
        self.assertEqual(summary_on["skip_count"], 1)
        updates = [item for item in items_on if item["planned_action"] == "update"]
        self.assertTrue(all(item["_matched_note_id"] for item in updates))
        inserted, updated, skipped, _, errors = database.commit_import_items(
            self.account_id, items_on, "excel", overwrite=True
        )
        self.assertEqual((inserted, updated, skipped), (0, 15, 1))
        self.assertEqual(len(errors), 1)

        conn = database.get_connection()
        count = conn.execute(
            "SELECT COUNT(*) FROM notes WHERE account_id = ?", (self.account_id,)
        ).fetchone()[0]
        conn.close()
        self.assertEqual(count, 15)


if __name__ == "__main__":
    unittest.main()
