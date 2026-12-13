import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database
import main
import settings


class DashboardDataPeriodTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._patcher = patch.object(
            settings, "DB_PATH", Path(self.temp_dir.name) / "dashboard-periods.db"
        )
        self._patcher.start()
        database.init_db()
        self.account_id = database.add_account("周期测试账号")

    def tearDown(self):
        self._patcher.stop()
        self.temp_dir.cleanup()

    def add_week(self, week_date, followers=100, views=1000):
        database.add_weekly_data(
            self.account_id,
            week_date,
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

    def add_note(self, title, publish_date, views):
        database.add_note(
            self.account_id,
            title,
            publish_date,
            views,
            1,
            1,
            1,
        )

    def get_dashboard(self):
        with patch.object(main.deep_analysis, "_get_account_recent_stats", return_value={}):
            return main.dashboard_data(self.account_id)

    def test_weekly_and_content_periods_remain_independent(self):
        self.add_week("2026-06-14", followers=90, views=900)
        self.add_week("2026-06-21", followers=100, views=1000)
        self.add_note("范围外高阅读", "2026-07-16", 9999)
        self.add_note("范围内高阅读", "2026-07-17", 500)
        self.add_note("最新导入笔记", "2026-07-23", 100)

        result = self.get_dashboard()

        self.assertEqual(result["report_period"], "2026-06-21")
        self.assertEqual(result["top_content_period"], "2026-07-17 至 2026-07-23")
        self.assertTrue(result["has_weekly_comparison"])
        self.assertEqual(result["weekly_comparison_label"], "")
        self.assertEqual(
            {result["note_title_s"], result["note_title_a"]},
            {"范围内高阅读", "最新导入笔记"},
        )
        self.assertNotIn("范围外高阅读", {result["note_title_s"], result["note_title_a"]})

    def test_noncontinuous_weekly_rows_do_not_create_comparison(self):
        self.add_week("2026-04-24", followers=90, views=900)
        self.add_week("2026-06-21", followers=100, views=1000)
        self.add_note("最新内容", "2026-07-23", 100)

        result = self.get_dashboard()

        self.assertFalse(result["has_weekly_comparison"])
        self.assertEqual(result["weekly_comparison_label"], "缺少连续周数据")


class DailyTrendDirectTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._patcher = patch.object(
            settings, "DB_PATH", Path(self.temp_dir.name) / "daily-trend.db"
        )
        self._patcher.start()
        database.init_db()
        self.account_a = database.add_account("趋势账号A")
        self.account_b = database.add_account("趋势账号B")

    def tearDown(self):
        self._patcher.stop()
        self.temp_dir.cleanup()

    def add_note(self, account_id, title, publish_date, views=100, likes=1,
                 new_followers=0):
        return database.add_note(
            account_id, title, publish_date, views, likes, 1, 1,
            new_followers=new_followers,
        )

    def test_hidden_and_undated_notes_are_excluded(self):
        self.add_note(self.account_a, "正常笔记", "2026-07-01")
        hidden_id = self.add_note(self.account_a, "隐藏笔记", "2026-07-02")
        database.hide_note(hidden_id)
        self.add_note(self.account_a, "空日期笔记", "")

        rows = database.get_daily_trend([self.account_a])

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["week_date"], "2026-07-01")
        self.assertEqual(rows[0]["account_name"], "趋势账号A")

    def test_window_anchors_to_latest_publish_date_with_days_length(self):
        # 窗口外的一天不应进入结果
        self.add_note(self.account_a, "窗口外", "2026-06-30")
        for day in range(1, 8):
            self.add_note(self.account_a, f"D{day}", f"2026-07-{day:02d}")

        rows = database.get_daily_trend([self.account_a], days=7)

        self.assertEqual(len(rows), 7)
        self.assertEqual(rows[0]["week_date"], "2026-07-01")
        self.assertEqual(rows[-1]["week_date"], "2026-07-07")

    def test_explicit_start_end_override_anchor_window(self):
        # 锚点窗口只覆盖 07-04~07-07，但显式范围能取到更早的 07-01
        self.add_note(self.account_a, "早期笔记", "2026-07-01")
        self.add_note(self.account_a, "锚点笔记", "2026-07-07")

        rows = database.get_daily_trend(
            [self.account_a], days=7,
            start_date="2026-07-01", end_date="2026-07-03",
        )

        self.assertEqual([r["week_date"] for r in rows], ["2026-07-01"])

    def test_days_zero_falls_back_to_default_window(self):
        # baseline-pinned: days=0 因 `days or 7` 回退为 7 天，而非保底 1 天，按现状断言待决
        for day in range(1, 8):
            self.add_note(self.account_a, f"D{day}", f"2026-07-{day:02d}")

        rows = database.get_daily_trend([self.account_a], days=0)

        self.assertEqual(len(rows), 7)
        self.assertEqual(rows[0]["week_date"], "2026-07-01")

    def test_negative_days_floors_window_to_single_day(self):
        self.add_note(self.account_a, "前一天", "2026-07-06")
        self.add_note(self.account_a, "锚点日", "2026-07-07")

        rows = database.get_daily_trend([self.account_a], days=-3)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["week_date"], "2026-07-07")

    def test_multi_account_grouping_includes_total_likes_and_mapped_followers(self):
        self.add_note(self.account_a, "A1", "2026-07-05", views=100, likes=3,
                      new_followers=5)
        self.add_note(self.account_a, "A2", "2026-07-05", views=200, likes=4,
                      new_followers=6)
        self.add_note(self.account_b, "B1", "2026-07-05", views=50, likes=10,
                      new_followers=8)

        rows = database.get_daily_trend([self.account_a, self.account_b])

        self.assertEqual(len(rows), 2)
        by_account = {r["account_id"]: r for r in rows}
        row_a = by_account[self.account_a]
        row_b = by_account[self.account_b]
        # 同账号同日期的两条笔记被聚合
        self.assertEqual(row_a["views"], 300)
        self.assertEqual(row_a["total_likes"], 7)
        # new_followers 被映射为 followers
        self.assertEqual(row_a["followers"], 11)
        self.assertEqual(row_a["new_followers"], 11)
        self.assertEqual(row_b["total_likes"], 10)
        self.assertEqual(row_b["followers"], 8)
        self.assertEqual({r["week_date"] for r in rows}, {"2026-07-05"})
        self.assertEqual(row_a["account_name"], "趋势账号A")
        self.assertEqual(row_b["account_name"], "趋势账号B")


class DashboardDataBranchTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._patcher = patch.object(
            settings, "DB_PATH", Path(self.temp_dir.name) / "dashboard-branches.db"
        )
        self._patcher.start()
        database.init_db()

    def tearDown(self):
        self._patcher.stop()
        self.temp_dir.cleanup()

    def get_dashboard(self, account_id=None):
        with patch.object(main.deep_analysis, "_get_account_recent_stats", return_value={}):
            return main.dashboard_data(account_id)

    def add_week(self, account_id, week_date, followers=100, views=1000):
        database.add_weekly_data(
            account_id, week_date, followers, 0, 20, 10, 5, 0, 2,
            views=views, cover_click_rate=8.0,
        )

    def test_no_accounts_returns_error(self):
        result = self.get_dashboard()

        self.assertIn("error", result)
        self.assertEqual(result["error"], "还没有添加账号")

    def test_account_without_weekly_returns_no_data(self):
        account_id = database.add_account("无周数据账号")

        result = self.get_dashboard(account_id)

        self.assertFalse(result["has_data"])
        self.assertEqual(result["report_period"], "暂无数据")

    def test_unknown_account_id_falls_back_to_first_account(self):
        first_id = database.add_account("第一个账号")
        database.add_account("第二个账号")
        self.add_week(first_id, "2026-06-21")

        result = self.get_dashboard(999999)

        self.assertEqual(result["account_name"], "第一个账号")
        self.assertTrue(result["has_data"])

    def test_weekly_present_but_notes_undated_has_no_content_period(self):
        account_id = database.add_account("无日期笔记账号")
        self.add_week(account_id, "2026-06-21")
        database.add_note(account_id, "无日期笔记", "", 100, 1, 1, 1)

        result = self.get_dashboard(account_id)

        self.assertTrue(result["has_data"])
        self.assertEqual(result["top_content_period"], "暂无数据")


class DashboardDisplayValueTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._patcher = patch.object(
            settings, "DB_PATH", Path(self.temp_dir.name) / "dashboard-display.db"
        )
        self._patcher.start()
        database.init_db()
        self.account_id = database.add_account("展示值账号")

    def tearDown(self):
        self._patcher.stop()
        self.temp_dir.cleanup()

    def add_week(self, week_date, followers, views):
        database.add_weekly_data(
            self.account_id, week_date, followers, 0, 20, 10, 5, 0, 2,
            views=views, cover_click_rate=8.0,
        )

    def get_dashboard(self):
        with patch.object(main.deep_analysis, "_get_account_recent_stats", return_value={}):
            return main.dashboard_data(self.account_id)

    def test_week_over_week_change_is_abs_with_three_state_arrow_and_color(self):
        self.add_week("2026-06-14", followers=90, views=1000)
        self.add_week("2026-06-21", followers=100, views=900)
        database.add_note(self.account_id, "占位笔记", "2026-07-23", 100, 1, 1, 1)

        result = self.get_dashboard()

        # followers 90 -> 100：涨
        self.assertEqual(result["followers_change"], 11.1)
        self.assertEqual(result["followers_arrow"], "↑")
        self.assertEqual(result["followers_color"], "#fa5252")
        # views 1000 -> 900：跌，展示为绝对值
        self.assertEqual(result["views_change"], 10.0)
        self.assertEqual(result["views_arrow"], "↓")
        self.assertEqual(result["views_color"], "#2fb344")

    def test_flat_change_maps_to_neutral_arrow_and_color(self):
        self.add_week("2026-06-14", followers=100, views=1000)
        self.add_week("2026-06-21", followers=100, views=1000)
        database.add_note(self.account_id, "占位笔记", "2026-07-23", 100, 1, 1, 1)

        result = self.get_dashboard()

        self.assertEqual(result["followers_change"], 0)
        self.assertEqual(result["followers_arrow"], "→")
        self.assertEqual(result["followers_color"], "#adb5bd")
        self.assertEqual(result["views_change"], 0)
        self.assertEqual(result["views_arrow"], "→")
        self.assertEqual(result["views_color"], "#adb5bd")

    def test_fmt_number_scales_thousands_and_none(self):
        self.assertEqual(main._fmt_number(1234), "1.2K")
        self.assertEqual(main._fmt_number(None), "0")
        self.assertEqual(main._fmt_number(999), "999")


if __name__ == "__main__":
    unittest.main()
