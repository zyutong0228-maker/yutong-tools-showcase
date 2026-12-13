import base64
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import database
import main
import material_supplement
import settings


PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class FakeClock:
    def __init__(self, value=None):
        self.value = time.time() if value is None else value

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class MaterialSupplementApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._db_patcher = mock.patch.object(
            settings, "DB_PATH", Path(self.temp_dir.name) / "materials.db"
        )
        self._db_patcher.start()
        database.init_db()
        conn = database.get_connection()
        self.account_id = conn.execute("INSERT INTO accounts (name) VALUES (?)", ("账号 A",)).lastrowid
        self.other_account_id = conn.execute("INSERT INTO accounts (name) VALUES (?)", ("账号 B",)).lastrowid
        self.note_id = conn.execute(
            """
            INSERT INTO notes (account_id, title, publish_date, content, cover_url, content_type)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (self.account_id, "同标题笔记", "2026-07-01", "原有可靠正文", "", "普通图文"),
        ).lastrowid
        self.same_title_other_date_id = conn.execute(
            """
            INSERT INTO notes (account_id, title, publish_date, content, cover_url, content_type)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (self.account_id, "同标题笔记", "2026-07-02", "另一篇原文", "", "普通图文"),
        ).lastrowid
        self.other_note_id = conn.execute(
            """
            INSERT INTO notes (account_id, title, publish_date, content, cover_url, content_type)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (self.other_account_id, "其他账号笔记", "2026-07-01", "其他账号正文", "", "普通图文"),
        ).lastrowid
        conn.execute("CREATE TABLE history_guard (token TEXT NOT NULL)")
        conn.execute("INSERT INTO history_guard(token) VALUES ('snapshot-unchanged')")
        conn.commit()
        conn.close()
        main.PREVIEW_SESSIONS.clear()
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        main.PREVIEW_SESSIONS.clear()
        self._db_patcher.stop()
        self.temp_dir.cleanup()

    def fetch_note(self, note_id=None):
        return database.get_note_by_id(note_id or self.note_id)

    def manual_preview(self, content="新的可靠正文", account_id=None, note_id=None):
        return self.client.post(
            "/api/materials/manual/preview",
            json={
                "account_id": account_id or self.account_id,
                "note_id": note_id or self.note_id,
                "content": content,
            },
        )

    def confirm(self, preview, **overrides):
        payload = {
            "preview_session_id": preview["preview_session_id"],
            "preview_digest": preview["preview_digest"],
            "account_id": preview["target"]["account_id"],
            "note_id": preview["target"]["note_id"],
            "confirmed": True,
        }
        payload.update(overrides)
        return self.client.post("/api/materials/confirm", json=payload)

    def structured_block(self, title, publish_date, content):
        return "\n".join([
            "---笔记START---",
            f"标题: {title}",
            f"发布时间: {publish_date}",
            "内容类型: 普通图文",
            "正文:",
            "【页面描述】",
            content,
            "【话题标签】",
            "#测试",
            "【封面 OCR】",
            "[未执行]",
            "【正文图片 OCR】",
            "[未执行]",
            "【采集状态】",
            "页面描述: 有",
            "---笔记END---",
        ])

    def test_target_returns_bound_identity_and_p28e_evidence(self):
        response = self.client.get(
            "/api/materials/target",
            params={"account_id": self.account_id, "note_id": self.note_id},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["target"]["account_id"], self.account_id)
        self.assertEqual(payload["target"]["note_id"], self.note_id)
        self.assertEqual(payload["target"]["publish_date"], "2026-07-01")
        self.assertEqual(payload["material_evidence"]["materialLevel"], "M1")
        self.assertIn("reliableCover", payload["material_evidence"]["missingMaterials"])

        cross_account = self.client.get(
            "/api/materials/target",
            params={"account_id": self.other_account_id, "note_id": self.note_id},
        )
        self.assertEqual(cross_account.status_code, 404)

    def test_manual_preview_confirm_and_material_recalculation(self):
        response = self.manual_preview("更新后的正文内容，包含清楚的完整表达。")
        self.assertEqual(response.status_code, 200)
        preview = response.json()
        self.assertEqual(preview["operation"], "manual_body")
        self.assertEqual(preview["planned_action"], "update")
        self.assertTrue(preview["confirmable"])
        self.assertEqual(preview["target"]["note_id"], self.note_id)
        self.assertEqual(preview["source"]["preview"], "manual_input")
        self.assertFalse(preview["source"]["persisted"])
        self.assertNotEqual(preview["current_material_digest"], preview["new_material_digest"])

        confirmed = self.confirm(preview)
        self.assertEqual(confirmed.status_code, 200)
        receipt = confirmed.json()
        self.assertTrue(receipt["ok"])
        self.assertEqual(receipt["updated_note_ids"], [self.note_id])
        self.assertEqual(receipt["material_evidence"]["materialLevel"], "M1")
        self.assertEqual(
            receipt["source_persistence"],
            {
                "preview_source_confirmed": True,
                "source_metadata_persisted": False,
                "ocr_text_persisted": False,
                "image_files_persisted": False,
            },
        )
        self.assertIn("更新后的正文内容", self.fetch_note()["content"])
        self.assertNotIn("原有可靠正文", self.fetch_note()["content"])

        conn = database.get_connection()
        guard = conn.execute("SELECT token FROM history_guard").fetchone()[0]
        conn.close()
        self.assertEqual(guard, "snapshot-unchanged")

    def test_invalid_manual_bodies_never_overwrite_existing_content(self):
        before = self.fetch_note()["content"]
        invalid_values = [
            "",
            "   \n\t",
            "[未执行]",
            "#数学 #提分",
            "【话题标签】\n#数学",
            "【采集状态】\n已采集，OCR 待处理",
            "【正文图片 OCR】\n图片1：[未识别]",
        ]
        for value in invalid_values:
            with self.subTest(value=value):
                response = self.manual_preview(value)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(self.fetch_note()["content"], before)

    def test_manual_confirm_rejects_identity_digest_and_body_tampering(self):
        preview = self.manual_preview().json()
        attempts = [
            {"account_id": self.other_account_id},
            {"note_id": self.same_title_other_date_id},
            {"preview_digest": "0" * 64},
        ]
        for override in attempts:
            with self.subTest(override=override):
                response = self.confirm(preview, **override)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(self.fetch_note()["content"], "原有可靠正文")

        forbidden_fields = [
            {"planned_action": "skip"},
            {"content": "客户端替换正文"},
            {"file_digest": "伪造摘要"},
            {"items": []},
        ]
        for extra in forbidden_fields:
            with self.subTest(extra=extra):
                response = self.confirm(preview, **extra)
                self.assertEqual(response.status_code, 422)
                self.assertEqual(self.fetch_note()["content"], "原有可靠正文")

    def test_completed_session_is_idempotent_and_never_writes_twice(self):
        preview = self.manual_preview("幂等正文内容").json()
        first = self.confirm(preview)
        second = self.confirm(preview)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertFalse(first.json()["idempotent"])
        self.assertTrue(second.json()["idempotent"])
        self.assertEqual(first.json()["receipt_id"], second.json()["receipt_id"])
        self.assertEqual(self.fetch_note()["content"].count("幂等正文内容"), 1)

        wrong_note = self.confirm(preview, note_id=self.same_title_other_date_id)
        wrong_digest = self.confirm(preview, preview_digest="0" * 64)
        self.assertEqual(wrong_note.status_code, 400)
        self.assertEqual(wrong_digest.status_code, 400)

    def test_failed_write_keeps_preview_retryable_without_receipt(self):
        preview = self.manual_preview("失败后重试的正文").json()
        preview_id = preview["preview_session_id"]
        before = self.fetch_note()["content"]

        with mock.patch.object(
            material_supplement,
            "_single_content_update",
            side_effect=RuntimeError("simulated material write failure"),
        ):
            with self.assertRaises(RuntimeError):
                self.confirm(preview)

        self.assertIn(preview_id, main.PREVIEW_SESSIONS)
        self.assertIsNone(main.PREVIEW_SESSIONS[preview_id].get("receipt"))
        self.assertEqual(self.fetch_note()["content"], before)

        retried = self.confirm(preview)
        repeated = self.confirm(preview)
        self.assertEqual(retried.status_code, 200)
        self.assertEqual(repeated.status_code, 200)
        self.assertFalse(retried.json()["idempotent"])
        self.assertTrue(repeated.json()["idempotent"])
        self.assertEqual(retried.json()["receipt_id"], repeated.json()["receipt_id"])
        self.assertEqual(self.fetch_note()["content"].count("失败后重试的正文"), 1)

    def test_unexpired_session_confirms_within_thirty_minutes(self):
        clock = FakeClock()
        with mock.patch.object(material_supplement, "_now", side_effect=clock):
            preview = self.manual_preview("有效期内确认的正文").json()
            clock.advance(material_supplement.SESSION_TTL_SECONDS - 1)
            confirmed = self.confirm(preview)
        self.assertEqual(confirmed.status_code, 200)
        self.assertIn("有效期内确认的正文", self.fetch_note()["content"])

    def test_expired_session_is_cleaned_and_never_writes(self):
        before = self.fetch_note()["content"]
        clock = FakeClock()
        with mock.patch.object(material_supplement, "_now", side_effect=clock):
            preview = self.manual_preview("过期后不得写入的正文").json()
            session_id = preview["preview_session_id"]
            self.assertIn(session_id, main.PREVIEW_SESSIONS)
            clock.advance(material_supplement.SESSION_TTL_SECONDS)
            rejected = self.confirm(preview)
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(rejected.json()["detail"], "预览已过期，请重新进行预览")
        self.assertNotIn(session_id, main.PREVIEW_SESSIONS)
        self.assertEqual(self.fetch_note()["content"], before)

    def test_completed_receipt_expires_from_confirmation_time(self):
        clock = FakeClock()
        with mock.patch.object(material_supplement, "_now", side_effect=clock):
            preview = self.manual_preview("回执保留期正文").json()
            clock.advance(20)
            first = self.confirm(preview)
            clock.advance(material_supplement.COMPLETED_SESSION_TTL_SECONDS - 1)
            repeated = self.confirm(preview)
            clock.advance(2)
            expired = self.confirm(preview)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(repeated.status_code, 200)
        self.assertTrue(repeated.json()["idempotent"])
        self.assertEqual(first.json()["receipt_id"], repeated.json()["receipt_id"])
        self.assertEqual(expired.status_code, 400)
        self.assertEqual(expired.json()["detail"], "预览不存在，请重新进行预览")
        self.assertEqual(self.fetch_note()["content"].count("回执保留期正文"), 1)

    def test_capacity_limit_evicts_oldest_active_preview(self):
        clock = FakeClock()
        with mock.patch.object(material_supplement, "_now", side_effect=clock):
            with mock.patch.object(main.PREVIEW_SESSIONS, "max_active_sessions", 2):
                first = self.manual_preview("容量测试正文一")
                second = self.manual_preview("容量测试正文二")
                third = self.manual_preview("容量测试正文三")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(third.status_code, 200)
        evicted = self.confirm(first.json())
        self.assertEqual(evicted.status_code, 400)
        self.assertEqual(evicted.json()["detail"], "预览已失效，请重新进行预览")
        material_sessions = [
            session for session in main.PREVIEW_SESSIONS.values()
            if session.get("protocol") == material_supplement.SESSION_PROTOCOL
        ]
        self.assertEqual(len(material_sessions), 2)

    def test_expired_sessions_are_removed_before_capacity_check(self):
        clock = FakeClock()
        with mock.patch.object(material_supplement, "_now", side_effect=clock):
            with mock.patch.object(main.PREVIEW_SESSIONS, "max_active_sessions", 1):
                expired_preview = self.manual_preview("即将过期的正文").json()
                clock.advance(material_supplement.SESSION_TTL_SECONDS)
                replacement = self.manual_preview("清理后新建的正文")
        self.assertEqual(replacement.status_code, 200)
        self.assertNotIn(expired_preview["preview_session_id"], main.PREVIEW_SESSIONS)
        self.assertEqual(len(main.PREVIEW_SESSIONS), 1)

    def test_restart_loses_memory_session_without_writing(self):
        before = self.fetch_note()["content"]
        preview = self.manual_preview("重启后不得写入的正文").json()
        original_boot_id = main.PREVIEW_SESSIONS.boot_id
        main.PREVIEW_SESSIONS.clear()
        main.PREVIEW_SESSIONS.boot_id = str(uuid.uuid4())
        try:
            rejected = self.confirm(preview)
        finally:
            main.PREVIEW_SESSIONS.boot_id = original_boot_id
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(rejected.json()["detail"], "服务已重启，旧预览已失效，请重新进行预览")
        self.assertEqual(self.fetch_note()["content"], before)

    def test_preview_rejects_confirmation_after_target_changes(self):
        preview = self.manual_preview("预览中的正文").json()
        database.update_note_content(self.note_id, "并发修改后的正文")
        response = self.confirm(preview)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.fetch_note()["content"], "并发修改后的正文")

    def test_structured_file_updates_exact_existing_notes_and_never_inserts(self):
        text = "\n".join([
            self.structured_block("同标题笔记", "2026-07-01", "第一篇更新正文"),
            self.structured_block("同标题笔记", "2026-07-02", "第二篇更新正文"),
            self.structured_block("不存在的笔记", "2026-07-03", "不得创建"),
        ])
        response = self.client.post(
            "/api/materials/structured/preview",
            data={"account_id": self.account_id, "note_id": self.note_id},
            files={"file": ("materials.txt", text.encode("utf-8"), "text/plain")},
        )
        self.assertEqual(response.status_code, 200)
        preview = response.json()
        self.assertEqual(preview["source"]["preview"], "structured_text_file")
        self.assertEqual(
            [item["planned_action"] for item in preview["items"]],
            ["update", "update", "review"],
        )
        self.assertEqual(
            [item["matched_note_id"] for item in preview["items"][:2]],
            [self.note_id, self.same_title_other_date_id],
        )
        self.assertIsNone(preview["items"][2]["matched_note_id"])
        self.assertEqual(preview["summary"]["update_count"], 2)
        self.assertEqual(preview["summary"]["review_count"], 1)

        confirmed = self.confirm(preview)
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(confirmed.json()["updated_note_ids"], [self.note_id, self.same_title_other_date_id])
        self.assertIn("第一篇更新正文", self.fetch_note(self.note_id)["content"])
        self.assertIn("第二篇更新正文", self.fetch_note(self.same_title_other_date_id)["content"])
        conn = database.get_connection()
        created = conn.execute("SELECT COUNT(*) FROM notes WHERE title = '不存在的笔记'").fetchone()[0]
        conn.close()
        self.assertEqual(created, 0)

    def test_structured_review_skip_and_error_items_do_not_write(self):
        no_change = self.structured_block("同标题笔记", "2026-07-01", "原有可靠正文")
        parsed, _ = database.parse_notes_from_text(self.account_id, no_change)
        database.update_note_content(self.note_id, parsed[0]["_text_data"]["content"])
        before = self.fetch_note()["content"]
        missing_date = self.structured_block("缺日期", "", "有效正文")
        bad_date = self.structured_block("坏日期", "2026-99-99", "有效正文")
        text = "\n".join([no_change, missing_date, bad_date])
        response = self.client.post(
            "/api/materials/structured/preview",
            data={"account_id": self.account_id, "note_id": self.note_id},
            files={"file": ("materials.txt", text.encode("utf-8"), "text/plain")},
        )
        self.assertEqual(response.status_code, 200)
        preview = response.json()
        self.assertEqual(
            [item["planned_action"] for item in preview["items"]],
            ["skip", "review", "error"],
        )
        self.assertFalse(preview["confirmable"])
        self.assertEqual(self.fetch_note()["content"], before)

    def test_structured_file_and_session_tampering_are_rejected(self):
        text = self.structured_block("同标题笔记", "2026-07-01", "文件更新正文")
        preview = self.client.post(
            "/api/materials/structured/preview",
            data={"account_id": self.account_id, "note_id": self.note_id},
            files={"file": ("materials.txt", text.encode("utf-8"), "text/plain")},
        ).json()
        session = main.PREVIEW_SESSIONS[preview["preview_session_id"]]
        session["source_text"] = session["source_text"].replace("文件更新正文", "服务端会话被替换")
        rejected = self.confirm(preview)
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(self.fetch_note()["content"], "原有可靠正文")

    def test_cover_preview_validates_format_mime_size_and_never_overwrites(self):
        valid = self.client.post(
            "/api/materials/cover/preview",
            data={"account_id": self.account_id, "note_id": self.note_id},
            files={"file": ("cover.png", PNG_BYTES, "image/png")},
        )
        self.assertEqual(valid.status_code, 200)
        payload = valid.json()
        self.assertEqual(payload["source"]["preview"], "manual_upload")
        self.assertEqual(payload["actual_format"], "PNG")
        self.assertEqual(payload["target"]["note_id"], self.note_id)
        self.assertTrue(payload["schema_blocked"])
        self.assertFalse(payload["confirmable"])
        self.assertEqual(self.fetch_note()["cover_url"], "")

        mime_mismatch = self.client.post(
            "/api/materials/cover/preview",
            data={"account_id": self.account_id, "note_id": self.note_id},
            files={"file": ("cover.png", PNG_BYTES, "image/jpeg")},
        )
        self.assertEqual(mime_mismatch.status_code, 400)

        invalid_image = self.client.post(
            "/api/materials/cover/preview",
            data={"account_id": self.account_id, "note_id": self.note_id},
            files={"file": ("cover.png", b"not-an-image", "image/png")},
        )
        self.assertEqual(invalid_image.status_code, 400)

        with mock.patch.object(material_supplement, "MAX_IMAGE_BYTES", len(PNG_BYTES) - 1):
            too_large = self.client.post(
                "/api/materials/cover/preview",
                data={"account_id": self.account_id, "note_id": self.note_id},
                files={"file": ("cover.png", PNG_BYTES, "image/png")},
            )
        self.assertEqual(too_large.status_code, 400)
        self.assertEqual(self.fetch_note()["cover_url"], "")

    def test_body_image_ocr_keeps_order_partial_failure_and_existing_body(self):
        with mock.patch(
            "material_supplement.ocr_extract.extract_text_from_image",
            side_effect=[(["第一张识别正文"], None), ([], "OCR 识别失败")],
        ):
            response = self.client.post(
                "/api/materials/body-images/ocr-preview",
                data={"account_id": self.account_id, "note_id": self.note_id},
                files=[
                    ("files", ("body-1.png", PNG_BYTES, "image/png")),
                    ("files", ("body-2.png", PNG_BYTES + b"second", "image/png")),
                ],
            )
        self.assertEqual(response.status_code, 200)
        preview = response.json()
        self.assertEqual(preview["source"]["preview"], "local_body_image_upload")
        self.assertEqual([item["image_number"] for item in preview["ocr_items"]], [1, 2])
        self.assertEqual([item["status"] for item in preview["ocr_items"]], ["success", "failed"])
        self.assertEqual(preview["partial_success"], True)
        self.assertTrue(preview["confirmable"])
        self.assertEqual(preview["target"]["note_id"], self.note_id)

        confirmed = self.confirm(preview)
        self.assertEqual(confirmed.status_code, 200)
        stored = self.fetch_note()["content"]
        self.assertIn("原有可靠正文", stored)
        self.assertIn("第一张识别正文", stored)
        self.assertNotIn("OCR 识别失败", stored)
        self.assertNotIn("[未识别]", stored)
        self.assertEqual(confirmed.json()["material_evidence"]["bodyOcrState"], "partial")
        self.assertIs(confirmed.json()["source_persistence"]["ocr_text_persisted"], True)

    def test_body_image_ocr_account_binding_and_all_failure_protection(self):
        with mock.patch(
            "material_supplement.ocr_extract.extract_text_from_image",
            return_value=([], "无法识别图片"),
        ):
            response = self.client.post(
                "/api/materials/body-images/ocr-preview",
                data={"account_id": self.account_id, "note_id": self.note_id},
                files={"files": ("body.png", PNG_BYTES, "image/png")},
            )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["confirmable"])
        self.assertEqual(self.fetch_note()["content"], "原有可靠正文")

        cross_account = self.client.post(
            "/api/materials/body-images/ocr-preview",
            data={"account_id": self.other_account_id, "note_id": self.note_id},
            files={"files": ("body.png", PNG_BYTES, "image/png")},
        )
        self.assertEqual(cross_account.status_code, 404)


if __name__ == "__main__":
    unittest.main()
