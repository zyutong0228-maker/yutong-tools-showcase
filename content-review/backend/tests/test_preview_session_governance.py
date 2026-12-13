import io
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

import pandas as pd
from fastapi.testclient import TestClient

import database
import main
import settings
from preview_session_store import PreviewSessionIssue, PreviewSessionStore


class FakeClock:
    def __init__(self, value=1_000.0):
        self.value = value

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class PreviewSessionStoreTests(unittest.TestCase):
    def test_expired_sessions_are_cleaned_before_capacity_eviction(self):
        clock = FakeClock()
        store = PreviewSessionStore(
            "boot-a",
            session_ttl_seconds=10,
            max_active_sessions=2,
            max_terminal_sessions=4,
            clock=clock,
        )
        expired_id = store.create("import_text", {"account_id": 1})
        clock.advance(1)
        retained_id = store.create("import_text", {"account_id": 1})
        clock.advance(9)
        replacement_id = store.create("import_excel", {"account_id": 1})

        self.assertEqual(store.statistics()["active"], 2)
        self.assertIn(retained_id, store)
        self.assertIn(replacement_id, store)
        with self.assertRaises(PreviewSessionIssue) as raised:
            store.resolve(expired_id, {"import_text"}, account_id=1)
        self.assertEqual(raised.exception.state, "expired")

    def test_oldest_active_session_is_evicted_when_capacity_remains_full(self):
        clock = FakeClock()
        store = PreviewSessionStore(
            "boot-a",
            session_ttl_seconds=60,
            max_active_sessions=2,
            max_terminal_sessions=4,
            clock=clock,
        )
        oldest_id = store.create("import_text", {"account_id": 1})
        clock.advance(1)
        retained_id = store.create("import_text", {"account_id": 1})
        clock.advance(1)
        newest_id = store.create("import_excel", {"account_id": 1})

        with self.assertRaises(PreviewSessionIssue) as raised:
            store.resolve(oldest_id, {"import_text"}, account_id=1)
        self.assertEqual(raised.exception.state, "evicted")
        self.assertIn(retained_id, store)
        self.assertIn(newest_id, store)

    def test_terminal_records_stay_bounded(self):
        clock = FakeClock()
        store = PreviewSessionStore(
            "boot-a",
            max_active_sessions=1,
            max_terminal_sessions=2,
            clock=clock,
        )
        ids = []
        for _ in range(4):
            ids.append(store.create("import_text", {"account_id": 1}))
            clock.advance(1)
        stats = store.statistics()
        self.assertEqual(stats["active"], 1)
        self.assertEqual(stats["terminal"], 2)

    def test_consumed_restart_type_and_account_states_are_distinct(self):
        clock = FakeClock()
        store = PreviewSessionStore("boot-a", clock=clock)
        consumed_id = store.create("import_text", {"account_id": 1})
        with store.consume(consumed_id, {"import_text"}, account_id=1):
            pass
        with self.assertRaises(PreviewSessionIssue) as consumed:
            store.resolve(consumed_id, {"import_text"}, account_id=1)
        self.assertEqual(consumed.exception.state, "consumed")

        material_id = store.create("material_supplement_v1", {"account_id": 1})
        with self.assertRaises(PreviewSessionIssue) as wrong_type:
            store.resolve(material_id, {"import_text"}, account_id=1)
        self.assertEqual(wrong_type.exception.state, "type_mismatch")

        account_id = store.create("import_text", {"account_id": 1})
        with self.assertRaises(PreviewSessionIssue) as wrong_account:
            store.resolve(account_id, {"import_text"}, account_id=2)
        self.assertEqual(wrong_account.exception.state, "account_mismatch")

        restarted = PreviewSessionStore("boot-b", clock=clock)
        with self.assertRaises(PreviewSessionIssue) as old_boot:
            restarted.resolve(account_id, {"import_text"}, account_id=1)
        self.assertEqual(old_boot.exception.state, "restarted")

    def test_consume_exception_keeps_session_active_and_releases_lock(self):
        store = PreviewSessionStore("boot-a")
        preview_id = store.create("import_text", {"account_id": 1})

        with self.assertRaises(RuntimeError):
            with store.consume(preview_id, {"import_text"}, account_id=1):
                raise RuntimeError("simulated write failure")

        self.assertIn(preview_id, store)
        completed = []

        def retry():
            with store.consume(preview_id, {"import_text"}, account_id=1):
                completed.append(True)

        thread = threading.Thread(target=retry)
        thread.start()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(completed, [True])
        with self.assertRaises(PreviewSessionIssue) as consumed:
            store.resolve(preview_id, {"import_text"}, account_id=1)
        self.assertEqual(consumed.exception.state, "consumed")


class ImportPreviewLifecycleApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._db_path_patcher = mock.patch.object(
            settings, "DB_PATH", Path(self.temp_dir.name) / "preview-session.db"
        )
        self._db_path_patcher.start()
        database.init_db()
        conn = database.get_connection()
        self.account_id = conn.execute("INSERT INTO accounts (name) VALUES (?)", ("账号 A",)).lastrowid
        self.other_account_id = conn.execute("INSERT INTO accounts (name) VALUES (?)", ("账号 B",)).lastrowid
        conn.commit()
        conn.close()
        main.PREVIEW_SESSIONS.clear()
        self.client = TestClient(main.app, raise_server_exceptions=False)

    def tearDown(self):
        self.client.close()
        main.PREVIEW_SESSIONS.clear()
        self._db_path_patcher.stop()
        self.temp_dir.cleanup()

    def text_block(self, title="会话治理测试"):
        return "\n".join([
            "---笔记START---",
            f"标题: {title}",
            f"链接: https://www.xiaohongshu.com/explore/{uuid.uuid4().hex}",
            "发布时间: 2026-07-26 10:00",
            "内容类型: 普通图文",
            "正文:",
            "【页面描述】",
            "真实正文",
            "【采集状态】",
            "内容完整度: 完整",
            "---笔记END---",
        ])

    def preview(self, title="会话治理测试", account_id=None):
        return self.client.post(
            "/api/import/text/preview",
            data={
                "account_id": account_id or self.account_id,
                "text": self.text_block(title),
                "overwrite": "false",
            },
        )

    def excel_preview(self, title="Excel 会话治理测试"):
        output = io.BytesIO()
        pd.DataFrame([{
            "笔记标题": title,
            "发布日期": "2026-07-26",
            "观看量": 123,
            "封面点击率": "12.3%",
        }]).to_excel(output, index=False)
        return self.client.post(
            "/api/import/excel/preview",
            data={"account_id": str(self.account_id), "overwrite": "false"},
            files={
                "file": (
                    "preview.xlsx",
                    output.getvalue(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ),
            },
        )

    def confirm(self, preview_id, account_id=None):
        return self.client.post(
            "/api/import/confirm",
            json={
                "preview_session_id": preview_id,
                "account_id": account_id or self.account_id,
                "confirmed": True,
            },
        )

    def database_counts(self):
        conn = database.get_connection()
        note_count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
        import_count = conn.execute("SELECT COUNT(*) FROM import_records").fetchone()[0]
        conn.close()
        return note_count, import_count

    def test_preview_confirms_before_expiration_and_second_confirm_is_rejected(self):
        preview = self.preview().json()
        first = self.confirm(preview["preview_session_id"])
        second = self.confirm(preview["preview_session_id"])

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 400)
        self.assertEqual(second.json()["detail"], "预览已确认，不能重复导入，请重新进行预览")
        self.assertEqual(self.database_counts(), (1, 1))

    def test_expired_missing_restart_type_and_account_errors_are_distinct(self):
        expired_preview = self.preview("过期预览").json()
        main.PREVIEW_SESSIONS[expired_preview["preview_session_id"]]["expires_at"] = time.time() - 1
        expired = self.confirm(expired_preview["preview_session_id"])
        self.assertEqual(expired.json()["detail"], "预览已过期，请重新进行预览")

        missing = self.confirm(str(uuid.uuid4()))
        self.assertEqual(missing.json()["detail"], "预览不存在，请重新进行预览")

        restarted_id = f"previous-boot.import_text.{uuid.uuid4()}"
        restarted = self.confirm(restarted_id)
        self.assertEqual(restarted.json()["detail"], "服务已重启，旧预览已失效，请重新进行预览")

        material_id = main.PREVIEW_SESSIONS.create(
            "material_supplement_v1",
            {"account_id": self.account_id},
        )
        wrong_type = self.confirm(material_id)
        self.assertEqual(
            wrong_type.json()["detail"],
            "预览类型与当前导入方式不匹配，请重新进行预览",
        )

        account_preview = self.preview("账号绑定").json()
        wrong_account = self.confirm(account_preview["preview_session_id"], self.other_account_id)
        self.assertEqual(wrong_account.json()["detail"], "预览与当前账号不匹配，请重新进行预览")
        self.assertEqual(self.database_counts(), (0, 0))

    def test_concurrent_confirmation_writes_at_most_once(self):
        preview_id = self.preview("并发确认").json()["preview_session_id"]
        barrier = threading.Barrier(2)
        responses = []
        response_lock = threading.Lock()

        def worker():
            barrier.wait()
            with TestClient(main.app, raise_server_exceptions=False) as client:
                response = client.post(
                    "/api/import/confirm",
                    json={
                        "preview_session_id": preview_id,
                        "account_id": self.account_id,
                        "confirmed": True,
                    },
                )
            with response_lock:
                responses.append(response)

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)

        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(sorted(response.status_code for response in responses), [200, 400])
        self.assertEqual(self.database_counts(), (1, 1))

    def assert_retry_after_import_record_failure(self, preview_id):
        with mock.patch.object(
            main.db,
            "add_import_record",
            side_effect=RuntimeError("simulated import record failure"),
        ):
            failed = self.confirm(preview_id)

        self.assertEqual(failed.status_code, 500)
        self.assertEqual(failed.json()["detail"], "导入暂未完成，请使用当前预览重试")
        self.assertIn(preview_id, main.PREVIEW_SESSIONS)
        self.assertEqual(self.database_counts(), (0, 0))

        retried = self.confirm(preview_id)
        repeated = self.confirm(preview_id)
        self.assertEqual(retried.status_code, 200)
        self.assertEqual(repeated.status_code, 400)
        self.assertEqual(self.database_counts(), (1, 1))

    def test_text_failure_rolls_back_and_same_preview_retries_once(self):
        preview_id = self.preview("文本失败重试").json()["preview_session_id"]
        self.assert_retry_after_import_record_failure(preview_id)

    def test_excel_failure_rolls_back_and_same_preview_retries_once(self):
        preview_response = self.excel_preview("Excel 失败重试")
        self.assertEqual(preview_response.status_code, 200)
        self.assert_retry_after_import_record_failure(
            preview_response.json()["preview_session_id"]
        )


if __name__ == "__main__":
    unittest.main()
