import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import deep_analysis
import settings


SCHEMA = """
CREATE TABLE accounts (
    id INTEGER PRIMARY KEY,
    name TEXT
);
CREATE TABLE notes (
    id INTEGER PRIMARY KEY,
    account_id INTEGER,
    title TEXT,
    publish_date TEXT,
    content_type TEXT,
    content TEXT,
    cover_url TEXT,
    impressions INTEGER,
    views INTEGER,
    cover_click_rate REAL,
    likes INTEGER,
    comments INTEGER,
    saves INTEGER,
    new_followers INTEGER,
    shares INTEGER,
    avg_view_duration REAL,
    is_hidden INTEGER
);
"""


def _insert_note(conn, note_id, account_id, publish_date, views=None, **overrides):
    row = {
        "id": note_id,
        "account_id": account_id,
        "title": f"笔记{note_id}",
        "publish_date": publish_date,
        "content_type": "图文",
        "content": "",
        "cover_url": "",
        "impressions": None,
        "views": views,
        "cover_click_rate": None,
        "likes": None,
        "comments": None,
        "saves": None,
        "new_followers": None,
        "shares": None,
        "avg_view_duration": None,
        "is_hidden": 0,
    }
    row.update(overrides)
    conn.execute(
        """
        INSERT INTO notes (
            id, account_id, title, publish_date, content_type, content, cover_url,
            impressions, views, cover_click_rate, likes, comments, saves,
            new_followers, shares, avg_view_duration, is_hidden
        ) VALUES (
            :id, :account_id, :title, :publish_date, :content_type, :content, :cover_url,
            :impressions, :views, :cover_click_rate, :likes, :comments, :saves,
            :new_followers, :shares, :avg_view_duration, :is_hidden
        )
        """,
        row,
    )


class NoteIdentityContractTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "test_notes.db")
        conn = sqlite3.connect(self.db_path)
        conn.executescript(SCHEMA)
        conn.execute("INSERT INTO accounts (id, name) VALUES (1, '账号A')")
        conn.execute("INSERT INTO accounts (id, name) VALUES (2, '账号B')")
        conn.commit()
        conn.close()
        self._patcher = patch.object(settings, "DB_PATH", Path(self.db_path))
        self._patcher.start()
        self.addCleanup(self._patcher.stop)
        self.addCleanup(self._tmp.cleanup)

    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def test_list_notes_for_account_scoped_and_hides_hidden(self):
        conn = self._conn()
        _insert_note(conn, 11, 1, "2026-08-20", views=100)
        _insert_note(conn, 12, 1, "2026-08-21", views=200, is_hidden=1)
        _insert_note(conn, 13, 2, "2026-08-22", views=300)
        conn.commit()
        conn.close()

        notes = deep_analysis.list_notes_for_account(1)

        self.assertEqual([n["id"] for n in notes], [11])
        # baseline-pinned: 现状 SELECT 投影不含 account_id，返回值不带账号字段；待决是否补上。
        self.assertNotIn("account_id", notes[0])
        self.assertEqual(notes[0]["views"], 100)

    def test_analyze_note_rejects_cross_account_note_id(self):
        conn = self._conn()
        _insert_note(conn, 21, 2, "2026-08-20", views=100, content="账号B的正文")
        conn.commit()
        conn.close()

        result = deep_analysis.analyze_note(1, 21, "任意正文")

        self.assertFalse(result["ok"])
        self.assertIn("找不到", result["error"])

    def test_get_account_recent_stats_scoped_window_hidden_and_none_avg(self):
        conn = self._conn()
        # 窗口内（锚点 2026-08-30，4 周窗口 = 2026-08-04 ~ 2026-08-30）
        _insert_note(conn, 31, 1, "2026-08-10", views=100)
        _insert_note(conn, 32, 1, "2026-08-20", views=None)
        _insert_note(conn, 33, 1, "2026-08-25", views=300)
        # 窗口外：不能进统计
        _insert_note(conn, 34, 1, "2026-07-01", views=999)
        # 隐藏：不能进统计
        _insert_note(conn, 35, 1, "2026-08-15", views=555, is_hidden=1)
        # 其他账号：不能进统计（且日期比账号A的锚点更新）
        _insert_note(conn, 36, 2, "2026-08-29", views=888)
        conn.commit()
        conn.close()

        stats = deep_analysis._get_account_recent_stats(1, weeks=4)

        self.assertEqual(stats["note_count"], 3)
        self.assertEqual(stats["avg_views"], 200.0)
        # baseline-pinned: 锚点取当前账号可见笔记的最大 publish_date（2026-08-25），
        # 而非今天；其他账号更新的笔记不影响窗口。
        self.assertEqual(stats["start_date"], "2026-07-29")
        self.assertEqual(stats["end_date"], "2026-08-25")
        # baseline-pinned: 现状 note_count 统计窗口内全部行（含 views 为 None 的行），
        # None 只被排除在平均之外，不排除在 note_count 之外；待决是否应排除。
        top3_ids = {item["title"] for item in stats["top3"]}
        self.assertTrue(top3_ids.issubset({"笔记31", "笔记32", "笔记33"}))


if __name__ == "__main__":
    unittest.main()
