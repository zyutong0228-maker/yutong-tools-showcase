"""口径语义契约：record_date 与周数据覆盖的当前行为基线。

契约要点（阶段 0 钉住现状）：
- notes.record_date 是「写入时间」，不是「观测时间」：
  导入落库时取 datetime('now', 'localtime')；二次导入更新指标时
  该字段被刷新为新的写入时间。record_date 不代表笔记数据实际
  被平台观测到的日期，只能代表数据被写入本系统的时刻。
- account_weekly 表对同一 (account_id, week_date) 再次写入时，
  INSERT OR REPLACE 直接覆盖旧行，旧指标值不可再查。这意味着
  对历史周期的周报「重新生成」读到的是覆盖后的当前指标值，
  而不是该周期当时的快照。

本文件使用临时数据库，不触碰 data/database/ 真实数据。
"""

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import database
import settings


def _parse_record_date(value):
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")


class RecordDateContractTests(unittest.TestCase):
    """record_date = 写入时间（导入/更新时间），不是观测时间。"""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._patcher = patch.object(
            settings, "DB_PATH", Path(self.temp_dir.name) / "metric-contract.db"
        )
        self._patcher.start()
        database.init_db()
        self.account_id = database.add_account("口径契约账号")

    def tearDown(self):
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _get_note(self, note_id):
        notes = database.get_notes(self.account_id, sort_by="record_date", limit=50)
        for note in notes:
            if note["id"] == note_id:
                return note
        self.fail(f"未找到笔记 id={note_id}")

    def test_record_date_is_write_time_at_first_import(self):
        note_id = database.add_note(
            self.account_id, "首发笔记", "2026-06-01", 100, 1, 1, 1,
        )

        record_date = _parse_record_date(self._get_note(note_id)["record_date"])

        # publish_date（观测/发布日期）与 record_date（写入时间）是两个口径；
        # record_date 必须接近当前时间，即使笔记发布于很久以前。
        self.assertNotEqual(record_date.date().isoformat(), "2026-06-01")
        self.assertLess(abs(datetime.now() - record_date), timedelta(seconds=60))

    def test_record_date_refreshed_on_metric_reimport(self):
        note_id = database.add_note(
            self.account_id, "二次导入笔记", "2026-06-01", 100, 1, 1, 1,
        )
        conn = database.get_connection()
        conn.execute(
            "UPDATE notes SET record_date = ? WHERE id = ?",
            ("2020-01-01 00:00:00", note_id),
        )
        conn.commit()
        conn.close()

        stale_record_date = _parse_record_date(self._get_note(note_id)["record_date"])
        self.assertEqual(stale_record_date.year, 2020)

        item = {
            "title": "二次导入笔记",
            "publish_date": "2026-06-01",
            "publish_at": "",
            "planned_action": "update",
            "row_status": "update",
            "_matched_note_id": note_id,
            "_excel_data": {
                "content_type": "",
                "impressions": 0,
                "views": 999,
                "cover_click_rate": 0,
                "likes": 5,
                "comments": 2,
                "saves": 3,
                "new_followers": 0,
                "shares": 0,
                "avg_view_duration": 0,
                "danmaku": 0,
            },
        }
        inserted, updated, skipped, missing_dates, errors = database.commit_import_items(
            self.account_id, [item], mode="excel",
        )

        self.assertEqual((inserted, updated, skipped, missing_dates, errors), (0, 1, 0, 0, []))
        note = self._get_note(note_id)
        self.assertEqual(note["views"], 999)
        # 契约：更新指标后 record_date 被刷新为本次写入时间。
        record_date = _parse_record_date(note["record_date"])
        self.assertLess(abs(datetime.now() - record_date), timedelta(seconds=60))


class WeeklyOverwriteContractTests(unittest.TestCase):
    """account_weekly 同 (account_id, week_date) 二次写入直接覆盖。"""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._patcher = patch.object(
            settings, "DB_PATH", Path(self.temp_dir.name) / "weekly-overwrite.db"
        )
        self._patcher.start()
        database.init_db()
        self.account_id = database.add_account("周数据覆盖账号")

    def tearDown(self):
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _add_week(self, followers, views):
        database.add_weekly_data(
            self.account_id,
            "2026-06-21",
            followers,
            0,
            20,
            10,
            5,
            0,
            2,
            views=views,
            cover_click_rate=8.0,
        )

    def test_second_write_overwrites_first_and_old_values_unqueryable(self):
        self._add_week(followers=90, views=900)

        self._add_week(followers=100, views=1000)

        rows = database.get_weekly_data(self.account_id)
        week_rows = [row for row in rows if row["week_date"] == "2026-06-21"]
        # baseline-pinned: 现状如此，待决 —— INSERT OR REPLACE 静默覆盖，
        # 历史指标值不可再查（历史周期重新生成读到的是覆盖后的当前值）。
        # 是否改为保留历史快照/拒绝覆盖，留待阶段 1 决策。
        self.assertEqual(len(week_rows), 1)
        self.assertEqual(week_rows[0]["followers"], 100)
        self.assertEqual(week_rows[0]["views"], 1000)


if __name__ == "__main__":
    unittest.main()
