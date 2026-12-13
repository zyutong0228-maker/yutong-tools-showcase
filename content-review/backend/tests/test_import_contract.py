import io
import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient
from unittest.mock import patch

import database
import main
import settings


class ImportContractTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._patcher = patch.object(settings, "DB_PATH", Path(self.temp_dir.name) / "test.db")
        self._patcher.start()
        database.init_db()
        conn = database.get_connection()
        self.account_id = conn.execute("INSERT INTO accounts (name) VALUES (?)", ("测试账号",)).lastrowid
        conn.commit()
        conn.close()
        main.PREVIEW_SESSIONS.clear()
        self.client = TestClient(main.app, raise_server_exceptions=False)

    def tearDown(self):
        main.PREVIEW_SESSIONS.clear()
        self._patcher.stop()
        self.temp_dir.cleanup()

    def make_excel(self, rows):
        output = io.BytesIO()
        pd.DataFrame(rows).to_excel(output, index=False)
        return output.getvalue()

    def test_same_title_different_dates_insert_and_exact_duplicate(self):
        content = self.make_excel([
            {"笔记标题": "同一个标题", "发布日期": "2026-07-01", "观看量": "1,234", "封面点击率": "15.8%"},
            {"笔记标题": "同一个标题", "发布日期": "2026-07-02", "观看量": "1.2万", "封面点击率": 0.158},
        ])
        items, summary = database.parse_notes_from_excel(self.account_id, content)
        self.assertEqual([item["planned_action"] for item in items], ["insert", "insert"])
        self.assertEqual(summary["insert_count"], 2)
        self.assertAlmostEqual(items[0]["_excel_data"]["cover_click_rate"], 0.158)
        self.assertAlmostEqual(items[1]["_excel_data"]["cover_click_rate"], 0.158)
        result = database.commit_import_items(self.account_id, items, "excel")
        self.assertEqual(result[:3], (2, 0, 0))
        conn = database.get_connection()
        stored_rates = [row[0] for row in conn.execute(
            "SELECT cover_click_rate FROM notes WHERE account_id = ? ORDER BY publish_date",
            (self.account_id,),
        ).fetchall()]
        conn.close()
        self.assertEqual(stored_rates, [0.158, 0.158])

        items, summary = database.parse_notes_from_excel(self.account_id, content, overwrite=False)
        self.assertEqual([item["planned_action"] for item in items], ["skip", "skip"])
        self.assertEqual(summary["skip_count"], 2)

        items, summary = database.parse_notes_from_excel(self.account_id, content, overwrite=True)
        self.assertEqual([item["planned_action"] for item in items], ["update", "update"])
        self.assertTrue(all(item["_matched_note_id"] for item in items))
        result = database.commit_import_items(self.account_id, items, "excel", overwrite=True)
        self.assertEqual(result[:3], (0, 2, 0))

    def test_empty_cell_and_invalid_text_return_serializable_preview_errors(self):
        content = self.make_excel([
            {"笔记标题": None, "发布日期": "2026-07-20", "观看量": 1, "封面点击率": "15.8%"},
            {"笔记标题": "空指标", "发布日期": "2026-07-21", "观看量": None, "封面点击率": None},
            {"笔记标题": "非法文本", "发布日期": "2026-07-22", "观看量": "abc", "封面点击率": "oops"},
            {"笔记标题": "正常数据", "发布日期": "2026-07-23", "观看量": 0, "封面点击率": 0},
        ])

        response = self.client.post(
            "/api/import/excel/preview",
            data={"account_id": str(self.account_id), "overwrite": "false"},
            files={"file": ("preview.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            headers={"Origin": "http://localhost:5173"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("access-control-allow-origin"), "http://localhost:5173")
        payload = response.json()
        json.dumps(payload, allow_nan=False)
        self.assertEqual(payload["summary"]["total_count"], 4)

        items = payload["items"]
        self.assertEqual(items[0]["planned_action"], "error")
        self.assertIsNone(items[0]["field_errors"][0]["raw_value"])
        self.assertEqual(items[0]["field_errors"][0]["reason"], "标题为空")
        self.assertEqual(items[1]["planned_action"], "insert")
        self.assertEqual(items[1]["field_errors"], [])
        self.assertEqual(
            [(error["field"], error["raw_value"]) for error in items[2]["field_errors"]],
            [("观看量", "abc"), ("封面点击率", "oops")],
        )
        self.assertEqual(items[3]["planned_action"], "insert")
        self.assertEqual(items[3]["field_errors"], [])

        session = main.PREVIEW_SESSIONS[payload["preview_session_id"]]
        self.assertIsNone(session["items"][1]["_excel_data"]["views"])
        self.assertIsNone(session["items"][1]["_excel_data"]["cover_click_rate"])
        self.assertEqual(session["items"][3]["_excel_data"]["views"], 0)
        self.assertEqual(session["items"][3]["_excel_data"]["cover_click_rate"], 0)

    def test_duplicate_inside_file_and_missing_date_are_not_written(self):
        content = self.make_excel([
            {"笔记标题": "文件内重复", "发布日期": "2026-07-01", "点赞": 0},
            {"笔记标题": "文件内重复", "发布日期": "2026-07-01", "点赞": 0},
            {"笔记标题": "缺年份", "发布日期": "12-31", "点赞": "非法"},
        ])
        items, summary = database.parse_notes_from_excel(self.account_id, content)
        self.assertEqual([item["planned_action"] for item in items], ["insert", "skip", "error"])
        self.assertEqual(summary["total_count"], sum(summary[f"{action}_count"] for action in ("insert", "update", "skip", "error", "review")))
        result = database.commit_import_items(self.account_id, items, "excel")
        self.assertEqual(result[0], summary["insert_count"])
        self.assertEqual(result[2], summary["skip_count"])
        self.assertEqual(len(result[4]), summary["error_count"])

    def test_full_preview_and_confirm_contract(self):
        conn = database.get_connection()
        matched_id = conn.execute(
            "INSERT INTO notes (account_id, title, publish_date, views, cover_click_rate) VALUES (?, ?, ?, ?, ?)",
            (self.account_id, "精确记录", "2026-07-01", 10, 0.1),
        ).lastrowid
        different_date_id = conn.execute(
            "INSERT INTO notes (account_id, title, publish_date, views, cover_click_rate) VALUES (?, ?, ?, ?, ?)",
            (self.account_id, "精确记录", "2026-06-01", 99, 0.2),
        ).lastrowid
        conn.commit()
        conn.close()

        content = self.make_excel([
            {"笔记标题": "正常新增", "发布日期": "2026-07-02", "观看量": "1,234", "封面点击率": "15.8%"},
            {"笔记标题": "精确记录", "发布日期": "2026-07-01", "观看量": "1.2万", "封面点击率": 0.158},
            {"笔记标题": "精确记录", "发布日期": "2026-07-03", "观看量": 15, "封面点击率": 15.8},
            {"笔记标题": "正常新增", "发布日期": "2026-07-02", "观看量": "1,234", "封面点击率": "15.8%"},
            {"笔记标题": "非法数字", "发布日期": "2026-07-04", "观看量": "abc", "封面点击率": "0.158%"},
            {"笔记标题": "模糊日期", "发布日期": "12-31", "观看量": 0, "封面点击率": 0},
            {"笔记标题": "精确记录", "发布日期": "", "观看量": 1, "封面点击率": 1},
        ])
        items, summary = database.parse_notes_from_excel(self.account_id, content, overwrite=True)
        actions = [item["planned_action"] for item in items]
        self.assertEqual(actions, ["insert", "update", "insert", "skip", "error", "review", "review"])
        self.assertEqual(
            summary["total_count"],
            sum(summary[f"{action}_count"] for action in ("insert", "update", "skip", "error", "review")),
        )

        inserted, updated, skipped, _, errors = database.commit_import_items(
            self.account_id, items, "excel", overwrite=True,
        )
        self.assertEqual((inserted, updated, skipped, len(errors)), (2, 1, 1, 1))
        conn = database.get_connection()
        matched = conn.execute("SELECT views, cover_click_rate FROM notes WHERE id = ?", (matched_id,)).fetchone()
        different = conn.execute("SELECT views, cover_click_rate FROM notes WHERE id = ?", (different_date_id,)).fetchone()
        titles = {row[0] for row in conn.execute("SELECT title FROM notes WHERE account_id = ?", (self.account_id,)).fetchall()}
        empty_metrics = conn.execute(
            "SELECT likes FROM notes WHERE account_id = ? AND title = ? AND publish_date = ?",
            (self.account_id, "正常新增", "2026-07-02"),
        ).fetchone()
        conn.close()
        self.assertEqual(tuple(matched), (12000, 0.158))
        self.assertEqual(tuple(different), (99, 0.2))
        self.assertNotIn("非法数字", titles)
        self.assertNotIn("模糊日期", titles)
        self.assertIsNone(empty_metrics[0])

        off_items, _ = database.parse_notes_from_excel(self.account_id, content, overwrite=False)
        self.assertEqual(off_items[1]["planned_action"], "skip")

    def test_excel_preview_and_confirm_api_keep_all_five_actions_consistent(self):
        conn = database.get_connection()
        update_id = conn.execute(
            "INSERT INTO notes (account_id, title, publish_date, views, cover_click_rate) VALUES (?, ?, ?, ?, ?)",
            (self.account_id, "接口更新", "2026-07-01", 10, 0.1),
        ).lastrowid
        conn.commit()
        conn.close()
        content = self.make_excel([
            {"笔记标题": "接口新增", "发布日期": "2026-07-02", "观看量": 1234, "封面点击率": "15.8%"},
            {"笔记标题": "接口更新", "发布日期": "2026-07-01", "观看量": 999, "封面点击率": "20%"},
            {"笔记标题": "接口新增", "发布日期": "2026-07-02", "观看量": 555, "封面点击率": "10%"},
            {"笔记标题": "接口待审", "发布日期": "", "观看量": 1, "封面点击率": 1},
            {"笔记标题": "接口错误", "发布日期": "2026-07-04", "观看量": "abc", "封面点击率": 0},
        ])

        preview = self.client.post(
            "/api/import/excel/preview",
            data={"account_id": str(self.account_id), "overwrite": "true"},
            files={"file": ("preview.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(preview.status_code, 200)
        payload = preview.json()
        self.assertEqual(
            [item["planned_action"] for item in payload["items"]],
            ["insert", "update", "skip", "review", "error"],
        )
        self.assertTrue(
            all(item["row_status"] == item["planned_action"] for item in payload["items"])
        )
        session_items = main.PREVIEW_SESSIONS[payload["preview_session_id"]]["items"]
        self.assertEqual(session_items[1]["_matched_note_id"], update_id)

        confirmed = self.client.post(
            "/api/import/confirm",
            json={
                "preview_session_id": payload["preview_session_id"],
                "account_id": self.account_id,
                "confirmed": True,
            },
        )
        self.assertEqual(confirmed.status_code, 200)
        result = confirmed.json()
        self.assertEqual(
            {key: result[key] for key in ("inserted", "updated", "skipped", "review", "error")},
            {"inserted": 1, "updated": 1, "skipped": 1, "review": 1, "error": 1},
        )
        rows = {row["id"]: row for row in self.fetch_notes()}
        self.assertEqual(rows[update_id]["views"], 999)
        titles = [row["title"] for row in rows.values()]
        self.assertEqual(titles.count("接口新增"), 1)
        self.assertNotIn("接口错误", set(titles))

    def test_excel_confirm_rejects_tampered_planned_action(self):
        content = self.make_excel([
            {"笔记标题": "正常行", "发布日期": "2026-07-02", "观看量": 1},
            {"笔记标题": "篡改目标", "发布日期": "2026-07-03", "观看量": "abc"},
        ])
        preview = self.client.post(
            "/api/import/excel/preview",
            data={"account_id": str(self.account_id), "overwrite": "false"},
            files={"file": ("preview.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(preview.status_code, 200)
        payload = preview.json()
        self.assertEqual(payload["items"][1]["planned_action"], "error")
        session = main.PREVIEW_SESSIONS[payload["preview_session_id"]]
        session["items"][1]["planned_action"] = "insert"

        # D5：2026-09-30 对齐文本确认，拒绝篡改且整批不写入。
        confirmed = self.client.post(
            "/api/import/confirm",
            json={
                "preview_session_id": payload["preview_session_id"],
                "account_id": self.account_id,
                "confirmed": True,
            },
        )
        self.assertEqual(confirmed.status_code, 400)
        self.assertEqual(self.fetch_notes(), [])

    def test_excel_confirm_rejects_foreign_or_mismatched_target(self):
        other_id = database.add_account("其他账号")
        with database.get_connection() as conn:
            foreign = conn.execute("INSERT INTO notes(account_id,title,publish_date,views) VALUES(?,?,?,?)",
                                   (other_id, "目标", "2026-07-01", 7)).lastrowid
            wrong = conn.execute("INSERT INTO notes(account_id,title,publish_date,views) VALUES(?,?,?,?)",
                                 (self.account_id, "另一个标题", "2026-07-01", 9)).lastrowid
        for target in (foreign, wrong):
            preview = self.client.post(
                "/api/import/excel/preview",
                data={"account_id": str(self.account_id), "overwrite": "true"},
                files={"file": ("preview.xlsx", self.make_excel([
                    {"笔记标题": "目标", "发布日期": "2026-07-01", "观看量": 100},
                ]), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            )
            self.assertEqual(preview.status_code, 200)
            session_id = preview.json()["preview_session_id"]
            item = main.PREVIEW_SESSIONS[session_id]["items"][0]
            item.update(planned_action="update", row_status="update", _matched_note_id=target)
            response = self.client.post("/api/import/confirm", json={
                "preview_session_id": session_id, "account_id": self.account_id, "confirmed": True,
            })
            self.assertEqual(response.status_code, 400)
        with database.get_connection() as conn:
            self.assertEqual([row[0] for row in conn.execute("SELECT views FROM notes ORDER BY id")], [7, 9])

    def test_legacy_direct_import_endpoints_rejected_with_preview_first_guidance(self):
        for path in ("/api/import/excel", "/api/import/text"):
            response = self.client.post(path)
            self.assertEqual(response.status_code, 400)
            self.assertIn("先预览再确认", response.json()["detail"])

    def test_confirm_without_confirmed_flag_rejected(self):
        response = self.client.post(
            "/api/import/confirm",
            json={
                "preview_session_id": "no-such-session",
                "account_id": self.account_id,
                "confirmed": False,
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("请先确认", response.json()["detail"])

    def test_excel_preview_unknown_account_rejected(self):
        content = self.make_excel([
            {"笔记标题": "任意", "发布日期": "2026-07-01", "观看量": 1},
        ])
        response = self.client.post(
            "/api/import/excel/preview",
            data={"account_id": "999999", "overwrite": "false"},
            files={"file": ("preview.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("账号不存在", response.json()["detail"])

    def fetch_notes(self):
        conn = database.get_connection()
        rows = conn.execute(
            "SELECT * FROM notes WHERE account_id = ? ORDER BY id",
            (self.account_id,),
        ).fetchall()
        conn.close()
        return [dict(row) for row in rows]


if __name__ == "__main__":
    unittest.main()
