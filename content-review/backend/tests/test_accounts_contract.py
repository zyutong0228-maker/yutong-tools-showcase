import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import database
import db_governance
import main
import settings


class AccountsContractTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "accounts-contract.db"
        self._db_patcher = patch.object(settings, "DB_PATH", self.db_path)
        self._db_patcher.start()
        database.init_db()
        db_governance.apply_migrations(
            self.db_path,
            os.path.join(self.temp_dir.name, "backups"),
        )
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        self._db_patcher.stop()
        self.temp_dir.cleanup()

    def count_rows(self, table, account_id):
        # 统一走 get_connection() 查询：该入口强制 PRAGMA foreign_keys=ON，
        # 级联断言必须建立在开启外键的连接上才有意义。
        conn = database.get_connection()
        try:
            fk_enabled = conn.execute("PRAGMA foreign_keys").fetchone()[0]
            self.assertEqual(fk_enabled, 1)
            row = conn.execute(
                f"SELECT COUNT(*) AS total FROM {table} WHERE account_id = ?",
                (account_id,),
            ).fetchone()
            return row["total"]
        finally:
            conn.close()

    def test_weekly_unknown_account_returns_400_without_writing(self):
        response = self.client.post("/api/weekly", json={
            "account_id": 987654, "week_date": "2026-09-27",
        })
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"], "账号不存在")
        self.assertEqual(database.get_weekly_data(), [])

    def test_weekly_omitted_values_keep_zero_compatibility(self):
        account_id = database.add_account("周数据缺省兼容")
        response = self.client.post("/api/weekly", json={
            "account_id": account_id, "week_date": "2026-09-27",
        })
        self.assertEqual(response.status_code, 200)
        row = database.get_weekly_data(account_id)[0]
        for field in ("followers", "total_likes", "total_saves", "total_comments", "views"):
            self.assertEqual(row[field], 0)

    def test_create_list_update_roundtrip(self):
        created = self.client.post(
            "/api/accounts", json={"name": "契约账号甲", "xhs_id": "xhs_001"}
        )
        self.assertEqual(created.status_code, 200)
        account_id = created.json()["id"]

        listed = self.client.get("/api/accounts")
        self.assertEqual(listed.status_code, 200)
        names = {item["id"]: item["name"] for item in listed.json()["accounts"]}
        self.assertEqual(names[account_id], "契约账号甲")

        updated = self.client.put(
            f"/api/accounts/{account_id}", json={"name": "契约账号甲改", "xhs_id": "xhs_002"}
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json(), {"ok": True})

        relisted = self.client.get("/api/accounts")
        after = {item["id"]: item for item in relisted.json()["accounts"]}
        self.assertEqual(after[account_id]["name"], "契约账号甲改")
        self.assertEqual(after[account_id]["xhs_id"], "xhs_002")

    def test_delete_account_cascades_notes_weekly_and_import_records(self):
        account_id = database.add_account("级联删除账号")
        database.add_weekly_data(
            account_id, "2026-09-21", 100, 5, 10, 8, 2, 0, 3, 1000, 500, 8.0
        )
        database.add_note(account_id, "级联笔记", "2026-09-21", 100, 1, 1, 1)
        database.add_import_record(
            account_id, "级联删除账号", "text", "text",
            total_count=1, inserted_count=1, updated_count=0,
            skipped_count=0, failed_count=0, missing_dates=0,
        )

        self.assertEqual(self.count_rows("notes", account_id), 1)
        self.assertEqual(self.count_rows("account_weekly", account_id), 1)
        self.assertEqual(self.count_rows("import_records", account_id), 1)

        response = self.client.delete(f"/api/accounts/{account_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})

        self.assertEqual(self.count_rows("notes", account_id), 0)
        self.assertEqual(self.count_rows("account_weekly", account_id), 0)
        self.assertEqual(self.count_rows("import_records", account_id), 0)

    def test_completed_report_survives_account_deletion_with_name_snapshot(self):
        account_id = database.add_account("快照旧名")
        created = main.report_service.create_report(
            report_type="single",
            generation_mode="local",
            title="账号快照周报",
            account_scope={"accounts": [{"id": account_id, "name": "快照旧名"}]},
            period={
                "dateFrom": "2026-09-01",
                "dateTo": "2026-09-07",
                "timezone": "Asia/Shanghai",
            },
            configuration={"modules": {}},
            business_rules_version="r6.1",
            report_schema_version=1,
            application_version="2.0.0",
        )
        main.report_service.mark_report_completed(
            created["reportId"],
            facts_snapshot={"metrics": {"views": 100}},
            content_snapshot={"markdown": "# 快照旧名周报\n"},
        )

        # 报告完成后再改名并删除账号，快照名不应随账号变化
        database.update_account(account_id, "快照新名", "")
        deleted = self.client.delete(f"/api/accounts/{account_id}")
        self.assertEqual(deleted.status_code, 200)

        response = self.client.get(f"/api/reports/{created['reportId']}")
        self.assertEqual(response.status_code, 200)
        report = response.json()["report"]
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["accountScope"]["accounts"][0]["name"], "快照旧名")
        self.assertEqual(
            report["contentSnapshot"]["markdown"],
            "# 快照旧名周报\n",
        )

    def test_post_weekly_twice_same_account_same_week_keeps_one_row_with_second_value(self):
        account_id = database.add_account("周数据覆盖账号")
        first = {
            "account_id": account_id,
            "week_date": "2026-09-21",
            "followers": 100,
            "new_followers": 5,
            "total_likes": 10,
            "total_saves": 8,
            "total_comments": 2,
            "profile_visits": 0,
            "notes_count": 3,
            "impressions": 1000,
            "views": 500,
            "cover_click_rate": 8.0,
        }
        response = self.client.post("/api/weekly", json=first)
        self.assertEqual(response.status_code, 200)

        second = dict(first, followers=250, views=999, impressions=2000)
        response = self.client.post("/api/weekly", json=second)
        self.assertEqual(response.status_code, 200)

        fetched = self.client.get("/api/weekly", params={"account_id": account_id})
        self.assertEqual(fetched.status_code, 200)
        data = fetched.json()["data"]
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["week_date"], "2026-09-21")
        self.assertEqual(data[0]["followers"], 250)
        self.assertEqual(data[0]["views"], 999)
        self.assertEqual(data[0]["impressions"], 2000)

    def test_delete_weekly_record_removes_row(self):
        # baseline-pinned: DELETE /api/weekly/{id} 当前没有前端入口，接口是否保留为待决项；
        # 此处按现状断言接口本身生效（删除后列表不再返回该行）。
        account_id = database.add_account("周数据删除账号")
        database.add_weekly_data(
            account_id, "2026-09-14", 90, 4, 9, 7, 1, 0, 2, 900, 400, 7.5
        )
        database.add_weekly_data(
            account_id, "2026-09-21", 100, 5, 10, 8, 2, 0, 3, 1000, 500, 8.0
        )
        rows = database.get_weekly_data(account_id)
        self.assertEqual(len(rows), 2)
        target = next(r for r in rows if r["week_date"] == "2026-09-14")

        response = self.client.delete(f"/api/weekly/{target['id']}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})

        remaining = self.client.get("/api/weekly", params={"account_id": account_id})
        self.assertEqual(remaining.status_code, 200)
        data = remaining.json()["data"]
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["week_date"], "2026-09-21")


if __name__ == "__main__":
    unittest.main()
