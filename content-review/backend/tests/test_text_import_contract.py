import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import database
import main
import settings


class TextImportContractTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "text-import.db"
        self._patcher = patch.object(settings, "DB_PATH", self.db_path)
        self._patcher.start()
        database.init_db()
        conn = database.get_connection()
        self.account_id = conn.execute("INSERT INTO accounts (name) VALUES (?)", ("账号 A",)).lastrowid
        self.other_account_id = conn.execute("INSERT INTO accounts (name) VALUES (?)", ("账号 B",)).lastrowid
        conn.commit()
        conn.close()
        main.PREVIEW_SESSIONS.clear()
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        main.PREVIEW_SESSIONS.clear()
        self._patcher.stop()
        self.temp_dir.cleanup()

    def block(
        self,
        title="测试笔记",
        publish_date="2026-07-01 10:20",
        content="真实正文",
        content_type="普通图文",
        link=None,
        cover="https://example.com/cover.jpg",
        images=None,
        raw_body=None,
    ):
        if link is None:
            identity_seed = f"{title}|{publish_date}".encode("utf-8").hex()[:32] or "empty"
            link = f"https://www.xiaohongshu.com/explore/{identity_seed}"
        image_lines = "\n".join(
            f"图片{index}: {url}" for index, url in enumerate(images or [], start=2)
        )
        body_lines = raw_body if raw_body is not None else "\n".join([
            "【页面描述】",
            content,
            "【话题标签】",
            "#测试",
            "【封面 OCR】",
            "封面文字",
            "【正文图片 OCR】",
            "图片正文",
            "【采集状态】",
            "内容完整度: 完整",
        ])
        return "\n".join([
            "---笔记START---",
            f"标题: {title}",
            f"链接: {link}",
            f"发布时间: {publish_date}",
            f"内容类型: {content_type}",
            "正文:",
            body_lines,
            f"封面: {cover}",
            image_lines,
            "---笔记END---",
        ])

    def insert_existing(
        self,
        title="已有笔记",
        publish_date="2026-07-01",
        content="",
        cover_url="",
        content_type="",
        account_id=None,
        views=None,
        likes=None,
        saves=None,
        comments=None,
    ):
        conn = database.get_connection()
        note_id = conn.execute(
            """
            INSERT INTO notes (
                account_id, title, publish_date, content, cover_url, content_type,
                views, likes, saves, comments
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                account_id or self.account_id,
                title,
                publish_date,
                content,
                cover_url,
                content_type,
                views,
                likes,
                saves,
                comments,
            ),
        ).lastrowid
        conn.commit()
        conn.close()
        return note_id

    def test_text_update_refreshes_write_time_but_skip_does_not(self):
        for overwrite in (False, True):
            with self.subTest(overwrite=overwrite):
                title = f"更新时间-{overwrite}"
                note_id = self.insert_existing(title=title)
                with database.get_connection() as conn:
                    conn.execute("UPDATE notes SET record_date='2020-01-01 00:00:00' WHERE id=?", (note_id,))
                items, _ = database.parse_notes_from_text(self.account_id, self.block(title=title), overwrite)
                self.assertEqual(items[0]["planned_action"], "update")
                database.commit_import_items(self.account_id, items, "text", overwrite)
                with database.get_connection() as conn:
                    stamp = conn.execute("SELECT record_date FROM notes WHERE id=?", (note_id,)).fetchone()[0]
                self.assertNotEqual(stamp, "2020-01-01 00:00:00")
                items, _ = database.parse_notes_from_text(self.account_id, self.block(title=title), False)
                self.assertEqual(items[0]["planned_action"], "skip")
                stamp = "2021-01-01 00:00:00"
                with database.get_connection() as conn:
                    conn.execute("UPDATE notes SET record_date=? WHERE id=?", (stamp, note_id))
                database.commit_import_items(self.account_id, items, "text")
                with database.get_connection() as conn:
                    self.assertEqual(conn.execute("SELECT record_date FROM notes WHERE id=?", (note_id,)).fetchone()[0], stamp)

    def fetch_notes(self, account_id=None):
        conn = database.get_connection()
        rows = conn.execute(
            "SELECT * FROM notes WHERE account_id = ? ORDER BY id",
            (account_id or self.account_id,),
        ).fetchall()
        conn.close()
        return [dict(row) for row in rows]

    def assert_action_contract(self, item, action):
        self.assertEqual(item["planned_action"], action)
        self.assertEqual(item["row_status"], action)

    def test_new_note_inserts_and_unique_same_title_date_conflict_reviews(self):
        self.insert_existing(title="同一个标题", publish_date="2026-07-01")
        text = self.block(title="全新标题", publish_date="2026-07-02") + "\n" + self.block(
            title="同一个标题",
            publish_date="2026-07-03",
        )

        items, summary = database.parse_notes_from_text(self.account_id, text)

        self.assertEqual(len(items), 2)
        self.assert_action_contract(items[0], "insert")
        self.assert_action_contract(items[1], "review")
        self.assertIn("日期与已有发布时间冲突", items[1]["warnings"][-1])
        self.assertEqual(summary["insert_count"], 1)
        self.assertEqual(summary["review_count"], 1)
        result = database.commit_import_items(self.account_id, items, "text")
        self.assertEqual(result[:3], (1, 0, 0))
        self.assertEqual(len(self.fetch_notes()), 2)

    def test_unique_title_without_date_updates_material_only_and_is_repeat_safe(self):
        target_id = self.insert_existing(
            title="唯一标题材料补充",
            publish_date="2026-07-01",
            views=321,
            likes=9,
            saves=6,
            comments=4,
        )
        text = self.block(
            title="唯一标题材料补充",
            publish_date="",
            content="补充后的可靠正文",
            cover="https://example.com/new-cover.jpg",
            images=[
                "https://example.com/body-2.jpg",
                "https://example.com/body-2.jpg",
            ],
        )

        items, summary = database.parse_notes_from_text(self.account_id, text)

        self.assert_action_contract(items[0], "update")
        self.assertEqual(items[0]["_matched_note_id"], target_id)
        self.assertEqual(items[0]["publish_date"], "2026-07-01")
        self.assertTrue(items[0]["enters_date_statistics"])
        self.assertTrue(any("发布时间沿用已有记录" in warning for warning in items[0]["warnings"]))
        self.assertEqual(summary["review_count"], 0)
        self.assertEqual(summary["missing_date_count"], 0)

        result = database.commit_import_items(self.account_id, items, "text")
        self.assertEqual(result[:3], (0, 1, 0))
        rows = self.fetch_notes()
        self.assertEqual(len(rows), 1)
        stored = rows[0]
        self.assertEqual(stored["id"], target_id)
        self.assertEqual(stored["title"], "唯一标题材料补充")
        self.assertEqual(stored["publish_date"], "2026-07-01")
        self.assertEqual(
            (stored["views"], stored["likes"], stored["saves"], stored["comments"]),
            (321, 9, 6, 4),
        )
        self.assertIn("补充后的可靠正文", stored["content"])
        self.assertEqual(
            stored["cover_url"].split("|"),
            ["https://example.com/new-cover.jpg", "https://example.com/body-2.jpg"],
        )

        repeated_items, _ = database.parse_notes_from_text(self.account_id, text)
        self.assert_action_contract(repeated_items[0], "skip")
        database.commit_import_items(self.account_id, repeated_items, "text")
        self.assertEqual(len(self.fetch_notes()), 1)

    def test_unique_title_matching_never_crosses_accounts(self):
        other_id = self.insert_existing(
            title="账号隔离标题",
            publish_date="2026-07-01",
            account_id=self.other_account_id,
        )

        items, _ = database.parse_notes_from_text(
            self.account_id,
            self.block(title="账号隔离标题", publish_date=""),
        )

        self.assert_action_contract(items[0], "insert")
        self.assertIsNone(items[0]["_matched_note_id"])
        database.commit_import_items(self.account_id, items, "text")
        self.assertEqual(len(self.fetch_notes(self.account_id)), 1)
        self.assertEqual(self.fetch_notes(self.other_account_id)[0]["id"], other_id)

    def test_multiple_same_title_without_date_requires_review(self):
        self.insert_existing(title="多篇同标题无日期", publish_date="2026-07-01")
        self.insert_existing(title="多篇同标题无日期", publish_date="2026-06-01")

        items, summary = database.parse_notes_from_text(
            self.account_id,
            self.block(title="多篇同标题无日期", publish_date=""),
        )

        self.assert_action_contract(items[0], "review")
        self.assertIsNone(items[0]["_matched_note_id"])
        self.assertEqual(summary["review_count"], 1)

    def test_multiple_same_title_with_one_date_match_updates_that_note(self):
        target_id = self.insert_existing(title="多篇同标题有日期", publish_date="2026-07-01")
        other_id = self.insert_existing(title="多篇同标题有日期", publish_date="2026-06-01")

        items, _ = database.parse_notes_from_text(
            self.account_id,
            self.block(title="多篇同标题有日期", publish_date="2026-07-01", content="只补目标"),
        )

        self.assert_action_contract(items[0], "update")
        self.assertEqual(items[0]["_matched_note_id"], target_id)
        database.commit_import_items(self.account_id, items, "text")
        rows = {row["id"]: row for row in self.fetch_notes()}
        self.assertIn("只补目标", rows[target_id]["content"])
        self.assertEqual(rows[other_id]["content"], "")

    def test_safe_title_normalization_matches_full_title_only(self):
        target_id = self.insert_existing(
            title="  Ａ班\n\t完整标题\u200b🙂  ",
            publish_date="2026-07-01",
        )

        items, _ = database.parse_notes_from_text(
            self.account_id,
            self.block(title="A班 完整标题🙂", publish_date="", content="规范化补充"),
        )

        self.assert_action_contract(items[0], "update")
        self.assertEqual(items[0]["_matched_note_id"], target_id)
        self.assertEqual(items[0]["title"], "  Ａ班\n\t完整标题\u200b🙂  ")

    def test_semantically_similar_title_does_not_auto_match(self):
        self.insert_existing(title="本地升学规划完整指南", publish_date="2026-07-01")

        items, _ = database.parse_notes_from_text(
            self.account_id,
            self.block(title="本地升学规划指南", publish_date=""),
        )

        self.assert_action_contract(items[0], "insert")
        self.assertIsNone(items[0]["_matched_note_id"])

    def test_unique_title_empty_material_keeps_existing_content_cover_and_images(self):
        existing_content = "\n".join([
            "【页面描述】",
            "原有可靠正文",
            "【话题标签】",
            "#原标签",
            "【封面 OCR】",
            "[未执行]",
            "【正文图片 OCR】",
            "[未执行]",
            "【采集状态】",
            "封面图: 有",
            "图片数量: 2",
        ])
        target_id = self.insert_existing(
            title="空材料保护",
            publish_date="2026-07-01",
            content=existing_content,
            cover_url="https://example.com/old-cover.jpg|https://example.com/old-body.jpg",
        )
        empty_body = "\n".join([
            "【页面描述】",
            "",
            "【话题标签】",
            "",
            "【封面 OCR】",
            "[未执行]",
            "【正文图片 OCR】",
            "[未执行]",
            "【采集状态】",
            "封面图: 无",
            "图片数量: 0",
        ])

        items, _ = database.parse_notes_from_text(
            self.account_id,
            self.block(
                title="空材料保护",
                publish_date="",
                content_type="",
                cover="",
                raw_body=empty_body,
            ),
        )
        database.commit_import_items(self.account_id, items, "text")

        stored = {row["id"]: row for row in self.fetch_notes()}[target_id]
        self.assertIn("原有可靠正文", stored["content"])
        self.assertIn("封面图: 有", stored["content"])
        self.assertEqual(
            stored["cover_url"],
            "https://example.com/old-cover.jpg|https://example.com/old-body.jpg",
        )

    def test_exact_match_updates_only_concrete_note_id(self):
        target_id = self.insert_existing(title="精确笔记", publish_date="2026-07-01")
        other_id = self.insert_existing(title="精确笔记", publish_date="2026-06-01", content="另一条正文")

        items, _ = database.parse_notes_from_text(
            self.account_id,
            self.block(title="精确笔记", publish_date="2026-07-01", content="补充正文"),
        )

        self.assert_action_contract(items[0], "update")
        self.assertEqual(items[0]["_matched_note_id"], target_id)
        result = database.commit_import_items(self.account_id, items, "text")
        self.assertEqual(result[:3], (0, 1, 0))
        rows = {row["id"]: row for row in self.fetch_notes()}
        self.assertIn("补充正文", rows[target_id]["content"])
        self.assertEqual(rows[other_id]["content"], "另一条正文")

    def test_exact_match_without_effective_change_skips(self):
        content = self.block(title="无变化", publish_date="2026-07-01")
        first_items, _ = database.parse_notes_from_text(self.account_id, content)
        database.commit_import_items(self.account_id, first_items, "text")
        before = self.fetch_notes()[0]

        items, _ = database.parse_notes_from_text(self.account_id, content)

        self.assert_action_contract(items[0], "skip")
        result = database.commit_import_items(self.account_id, items, "text")
        self.assertEqual(result[:3], (0, 0, 1))
        self.assertEqual(self.fetch_notes()[0], before)

    def test_multiple_candidates_review_without_write(self):
        self.insert_existing(title="重复候选", publish_date="2026-07-01")
        self.insert_existing(title="重复候选", publish_date="2026-07-01")
        items, summary = database.parse_notes_from_text(
            self.account_id,
            self.block(title="重复候选", publish_date="2026-07-01"),
        )
        self.assert_action_contract(items[0], "review")
        self.assertEqual(summary["review_count"], 1)
        result = database.commit_import_items(self.account_id, items, "text")
        self.assertEqual(result[:3], (0, 0, 0))
        self.assertEqual(len(self.fetch_notes()), 2)

    def test_missing_date_saves_material_while_missing_title_and_invalid_date_do_not_write(self):
        missing_title = self.block(title="", publish_date="2026-07-01")
        missing_date = self.block(title="缺日期", publish_date="")
        invalid_date = self.block(title="非法日期", publish_date="2026-99-99")

        items, summary = database.parse_notes_from_text(
            self.account_id,
            "\n".join([missing_title, missing_date, invalid_date]),
        )

        self.assertEqual(len(items), 3)
        self.assert_action_contract(items[0], "error")
        self.assert_action_contract(items[1], "insert")
        self.assertFalse(items[1]["enters_date_statistics"])
        self.assertTrue(items[1]["material_importable"])
        self.assert_action_contract(items[2], "error")
        self.assertEqual(summary["error_count"], 2)
        self.assertEqual(summary["review_count"], 0)
        result = database.commit_import_items(self.account_id, items, "text")
        self.assertEqual(result[:3], (1, 0, 0))
        stored = self.fetch_notes()
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["title"], "缺日期")
        self.assertEqual(stored[0]["publish_date"], "")

    def test_structural_errors_and_unknown_fields_are_explicit_errors(self):
        incomplete = self.block(title="缺 END").replace("---笔记END---", "")
        orphan_end = "---笔记END---"
        unknown = self.block(title="未知字段").replace(
            "内容类型: 普通图文",
            "发布平台: 小红书\n内容类型: 普通图文",
        )

        items, summary = database.parse_notes_from_text(
            self.account_id,
            "\n".join([orphan_end, incomplete, unknown]),
        )

        self.assertGreaterEqual(len(items), 3)
        self.assertTrue(all(item["planned_action"] == "error" for item in items))
        self.assertEqual(summary["error_count"], len(items))
        result = database.commit_import_items(self.account_id, items, "text")
        self.assertEqual(result[:3], (0, 0, 0))
        self.assertEqual(self.fetch_notes(), [])

    def test_duplicate_inside_batch_is_skipped_by_stable_evidence(self):
        stable_link = "https://www.xiaohongshu.com/explore/same123?xsec_token=first"
        first = self.block(title="初始标题", publish_date="2026-07-01", link=stable_link)
        second = self.block(
            title="编辑后标题",
            publish_date="2026-07-02",
            link=stable_link.replace("first", "second"),
        )
        items, summary = database.parse_notes_from_text(self.account_id, first + "\n" + second)

        self.assert_action_contract(items[0], "insert")
        self.assert_action_contract(items[1], "skip")
        self.assertEqual(summary["skip_count"], 1)
        result = database.commit_import_items(self.account_id, items, "text")
        self.assertEqual(result[:3], (1, 0, 1))
        self.assertEqual(len(self.fetch_notes()), 1)

    def test_unified_fields_url_identity_content_type_and_image_order(self):
        images = ["https://example.com/body-2.jpg", "https://example.com/body-3.jpg"]
        items, _ = database.parse_notes_from_text(
            self.account_id,
            self.block(
                content_type="混合长文",
                images=images,
                link="https://www.xiaohongshu.com/explore/64abc123?xsec_token=temp&xsec_source=pc_search",
            ),
        )
        item = items[0]
        self.assertEqual(item["_identity"]["platform_note_id"], "64abc123")
        self.assertEqual(item["_identity"]["canonical_url"], "https://www.xiaohongshu.com/explore/64abc123")
        self.assertNotIn("xsec_token", item["_identity"]["canonical_url"])
        self.assertEqual(
            item["_text_data"]["cover_url"].split("|"),
            ["https://example.com/cover.jpg", *images],
        )
        self.assertEqual(item["_text_data"]["content_type"], "混合长文")
        self.assertEqual(item["_text_data"]["content"], "真实正文")
        self.assertIn("【页面描述】", item["_text_data"]["trace_text"])
        self.assertIn("【话题标签】", item["_text_data"]["trace_text"])
        self.assertIn("【封面 OCR】", item["_text_data"]["trace_text"])
        self.assertIn("【正文图片 OCR】", item["_text_data"]["trace_text"])
        self.assertIn("【采集状态】", item["_text_data"]["trace_text"])

        database.commit_import_items(self.account_id, items, "text")
        stored = self.fetch_notes()[0]
        self.assertEqual(stored["content_type"], "混合长文")
        self.assertEqual(stored["content"], "真实正文")
        self.assertEqual(stored["cover_url"].split("|"), ["https://example.com/cover.jpg", *images])

    def test_oilmonkey_1_9_output_without_images_remains_compatible(self):
        text = "\n".join([
            "---笔记START---",
            "标题: 无图片笔记",
            "链接: https://www.xiaohongshu.com/explore/noimage123?xsec_token=temp",
            "发布时间: 2026-07-01 10:20",
            "内容类型: 普通图文",
            "正文:",
            "【页面描述】",
            "页面正文",
            "",
            "【话题标签】",
            "#测试",
            "",
            "【封面 OCR】",
            "[未执行]",
            "",
            "【正文图片 OCR】",
            "[未执行]",
            "",
            "【采集状态】",
            "页面描述: 有",
            "话题标签: 有",
            "封面图: 无",
            "封面 OCR: 未执行",
            "正文图片 OCR: 未执行",
            "图片数量: 0",
            "内容完整度: 完整",
            "---笔记END---",
        ])
        items, summary = database.parse_notes_from_text(self.account_id, text)
        self.assertEqual(summary["error_count"], 0)
        self.assert_action_contract(items[0], "insert")
        database.commit_import_items(self.account_id, items, "text")
        stored = self.fetch_notes()[0]
        self.assertEqual(stored["content_type"], "普通图文")
        self.assertEqual(stored["cover_url"], "")

    def test_unrecognized_content_type_is_preserved_without_mapping(self):
        items, _ = database.parse_notes_from_text(
            self.account_id,
            self.block(content_type="来源自定义类型"),
        )
        self.assertEqual(items[0]["_text_data"]["content_type"], "来源自定义类型")
        database.commit_import_items(self.account_id, items, "text")
        self.assertEqual(self.fetch_notes()[0]["content_type"], "来源自定义类型")

    def test_placeholder_update_does_not_replace_valid_existing_fields(self):
        note_id = self.insert_existing(
            title="保护旧数据",
            publish_date="2026-07-01",
            content="真实旧正文",
            cover_url="https://example.com/old-cover.jpg",
            content_type="普通图文",
        )
        placeholder_content = "\n".join([
            "【页面描述】",
            "[未执行]",
            "【话题标签】",
            "",
            "【封面 OCR】",
            "[未执行]",
            "【正文图片 OCR】",
            "[未执行]",
            "【采集状态】",
            "OCR 未执行",
        ])
        text = self.block(
            title="保护旧数据",
            publish_date="2026-07-01",
            content_type="",
            cover="",
            raw_body=placeholder_content,
        )
        items, _ = database.parse_notes_from_text(self.account_id, text, overwrite=False)
        self.assert_action_contract(items[0], "update")
        database.commit_import_items(self.account_id, items, "text", overwrite=False)
        stored = {row["id"]: row for row in self.fetch_notes()}[note_id]
        self.assertIn("真实旧正文", stored["content"])
        self.assertEqual(stored["cover_url"], "https://example.com/old-cover.jpg")
        self.assertEqual(stored["content_type"], "普通图文")

    def test_overwrite_true_is_fixed_by_preview_session_and_confirmed_explicitly(self):
        note_id = self.insert_existing(
            title="明确覆盖",
            publish_date="2026-07-01",
            content="旧正文",
            cover_url="https://example.com/old.jpg",
            content_type="普通图文",
        )
        preview = self.client.post(
            "/api/import/text/preview",
            data={
                "account_id": self.account_id,
                "text": self.block(
                    title="明确覆盖",
                    publish_date="2026-07-01",
                    content="新正文",
                    content_type="混合长文",
                    cover="https://example.com/new.jpg",
                ),
                "overwrite": "true",
            },
        )
        self.assertEqual(preview.status_code, 200)
        payload = preview.json()
        self.assert_action_contract(payload["items"][0], "update")
        self.assertTrue(main.PREVIEW_SESSIONS[payload["preview_session_id"]]["overwrite"])
        confirmed = self.client.post(
            "/api/import/confirm",
            json={
                "preview_session_id": payload["preview_session_id"],
                "account_id": self.account_id,
                "confirmed": True,
            },
        )
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(confirmed.json()["updated"], 1)
        stored = {row["id"]: row for row in self.fetch_notes()}[note_id]
        self.assertEqual(stored["cover_url"], "https://example.com/new.jpg")
        self.assertEqual(stored["content_type"], "混合长文")
        self.assertIn("新正文", stored["content"])

    def test_unique_title_preview_and_confirm_keep_one_bound_note_id(self):
        target_id = self.insert_existing(
            title="会话绑定唯一标题",
            publish_date="2026-07-01",
            views=456,
            likes=12,
            saves=8,
            comments=3,
        )
        preview = self.client.post(
            "/api/import/text/preview",
            data={
                "account_id": self.account_id,
                "text": self.block(
                    title="会话绑定唯一标题",
                    publish_date="",
                    content="会话绑定补充正文",
                    images=["https://example.com/session-body.jpg"],
                ),
                "overwrite": "false",
            },
        )

        self.assertEqual(preview.status_code, 200)
        payload = preview.json()
        self.assertEqual(payload["summary"]["update_count"], 1)
        self.assertEqual(payload["summary"]["review_count"], 0)
        self.assertEqual(payload["summary"]["missing_date_count"], 0)
        self.assertEqual(payload["items"][0]["planned_action"], "update")
        self.assertEqual(payload["items"][0]["publish_date"], "2026-07-01")
        self.assertTrue(any(
            "已匹配到已有笔记" in warning and "发布时间沿用已有记录" in warning
            for warning in payload["items"][0]["warnings"]
        ))
        preview_id = payload["preview_session_id"]
        session_item = main.PREVIEW_SESSIONS[preview_id]["items"][0]
        self.assertEqual(session_item["_matched_note_id"], target_id)

        confirmed = self.client.post(
            "/api/import/confirm",
            json={
                "preview_session_id": preview_id,
                "account_id": self.account_id,
                "confirmed": True,
            },
        )
        repeated = self.client.post(
            "/api/import/confirm",
            json={
                "preview_session_id": preview_id,
                "account_id": self.account_id,
                "confirmed": True,
            },
        )

        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(confirmed.json()["updated"], 1)
        self.assertEqual(repeated.status_code, 400)
        rows = self.fetch_notes()
        self.assertEqual(len(rows), 1)
        stored = rows[0]
        self.assertEqual(stored["id"], target_id)
        self.assertEqual(stored["publish_date"], "2026-07-01")
        self.assertEqual(
            (stored["views"], stored["likes"], stored["saves"], stored["comments"]),
            (456, 12, 8, 3),
        )

    def test_url_normalization_removes_only_temporary_identity_parameters(self):
        identity = database.normalize_xhs_note_url(
            "https://www.xiaohongshu.com/explore/abc123/?xsec_token=t&xsec_source=s&utm_source=share#section"
        )
        self.assertEqual(identity["platform_note_id"], "abc123")
        self.assertEqual(
            identity["canonical_url"],
            "https://www.xiaohongshu.com/explore/abc123?utm_source=share",
        )
        self.assertEqual(database.normalize_xhs_note_url("not a url")["canonical_url"], "")

    def test_preview_session_account_isolation_and_request_tampering(self):
        preview = self.client.post(
            "/api/import/text/preview",
            data={"account_id": self.account_id, "text": self.block(), "overwrite": "false"},
        )
        self.assertEqual(preview.status_code, 200)
        preview_id = preview.json()["preview_session_id"]

        cross_account = self.client.post(
            "/api/import/confirm",
            json={"preview_session_id": preview_id, "account_id": self.other_account_id, "confirmed": True},
        )
        self.assertEqual(cross_account.status_code, 400)
        self.assertEqual(self.fetch_notes(self.other_account_id), [])

        tamper_attempts = [
            {"planned_action": "update"},
            {"planned_action": "insert"},
            {"_matched_note_id": 999999},
            {"items": [{"planned_action": "insert"}]},
        ]
        for extra_payload in tamper_attempts:
            with self.subTest(extra_payload=extra_payload):
                tampered = self.client.post(
                    "/api/import/confirm",
                    json={
                        "preview_session_id": preview_id,
                        "account_id": self.account_id,
                        "confirmed": True,
                        **extra_payload,
                    },
                )
                self.assertEqual(tampered.status_code, 422)
                self.assertEqual(self.fetch_notes(), [])

        confirmed = self.client.post(
            "/api/import/confirm",
            json={"preview_session_id": preview_id, "account_id": self.account_id, "confirmed": True},
        )
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(confirmed.json()["inserted"], 1)
        self.assertEqual(len(self.fetch_notes()), 1)

    def test_confirm_rejects_corrupted_session_action_and_note_id(self):
        review_preview = self.client.post(
            "/api/import/text/preview",
            data={
                "account_id": self.account_id,
                "text": self.block(title="待确认", publish_date=""),
                "overwrite": "false",
            },
        ).json()
        review_item = main.PREVIEW_SESSIONS[review_preview["preview_session_id"]]["items"][0]
        review_item["planned_action"] = "update"
        rejected_review = self.client.post(
            "/api/import/confirm",
            json={
                "preview_session_id": review_preview["preview_session_id"],
                "account_id": self.account_id,
                "confirmed": True,
            },
        )
        self.assertEqual(rejected_review.status_code, 400)
        self.assertEqual(self.fetch_notes(), [])

        exact_text = self.block(title="跳过项", publish_date="2026-07-01")
        initial_items, _ = database.parse_notes_from_text(self.account_id, exact_text)
        database.commit_import_items(self.account_id, initial_items, "text")
        skip_preview = self.client.post(
            "/api/import/text/preview",
            data={"account_id": self.account_id, "text": exact_text, "overwrite": "false"},
        ).json()
        skip_item = main.PREVIEW_SESSIONS[skip_preview["preview_session_id"]]["items"][0]
        skip_item["planned_action"] = "insert"
        skip_item["row_status"] = "insert"
        rejected_skip = self.client.post(
            "/api/import/confirm",
            json={
                "preview_session_id": skip_preview["preview_session_id"],
                "account_id": self.account_id,
                "confirmed": True,
            },
        )
        self.assertEqual(rejected_skip.status_code, 400)
        self.assertEqual(len(self.fetch_notes()), 1)

        target_id = self.insert_existing(title="更新目标", publish_date="2026-07-02")
        unrelated_id = self.insert_existing(title="无关目标", publish_date="2026-07-03")
        update_preview = self.client.post(
            "/api/import/text/preview",
            data={
                "account_id": self.account_id,
                "text": self.block(title="更新目标", publish_date="2026-07-02", content="补充"),
                "overwrite": "false",
            },
        ).json()
        update_item = main.PREVIEW_SESSIONS[update_preview["preview_session_id"]]["items"][0]
        self.assertEqual(update_item["_matched_note_id"], target_id)
        update_item["_matched_note_id"] = unrelated_id
        rejected_id = self.client.post(
            "/api/import/confirm",
            json={
                "preview_session_id": update_preview["preview_session_id"],
                "account_id": self.account_id,
                "confirmed": True,
            },
        )
        self.assertEqual(rejected_id.status_code, 400)
        rows = {row["id"]: row for row in self.fetch_notes()}
        self.assertEqual(rows[target_id]["content"], "")
        self.assertEqual(rows[unrelated_id]["content"], "")

    def test_all_five_actions_match_commit_results(self):
        update_id = self.insert_existing(title="需要更新", publish_date="2026-07-01")
        no_change_text = self.block(
            title="无需变化",
            publish_date="2026-07-01",
            content="真实正文",
            content_type="",
            cover="",
        )
        no_change_items, _ = database.parse_notes_from_text(self.account_id, no_change_text)
        database.commit_import_items(self.account_id, no_change_items, "text")
        self.insert_existing(title="多候选", publish_date="2026-07-01")
        self.insert_existing(title="多候选", publish_date="2026-07-01")
        text = "\n".join([
            self.block(title="新增", publish_date="2026-07-02"),
            self.block(title="需要更新", publish_date="2026-07-01", content="新增正文"),
            no_change_text,
            self.block(title="多候选", publish_date="2026-07-01"),
            self.block(title="非法", publish_date="bad-date"),
        ])
        items, summary = database.parse_notes_from_text(self.account_id, text)
        self.assertEqual(
            [item["planned_action"] for item in items],
            ["insert", "update", "skip", "review", "error"],
        )
        self.assertTrue(all(item["row_status"] == item["planned_action"] for item in items))
        result = database.commit_import_items(self.account_id, items, "text")
        self.assertEqual(result[:3], (1, 1, 1))
        self.assertEqual(len(result[4]), 1)
        self.assertEqual(summary["review_count"], 1)
        self.assertEqual(items[1]["_matched_note_id"], update_id)

    def test_text_preview_and_confirm_api_keep_all_five_actions_consistent(self):
        update_id = self.insert_existing(title="接口更新", publish_date="2026-07-01")
        skip_text = self.block(title="接口跳过", publish_date="2026-07-01", cover="")
        skip_items, _ = database.parse_notes_from_text(self.account_id, skip_text)
        database.commit_import_items(self.account_id, skip_items, "text")
        self.insert_existing(title="接口多候选", publish_date="2026-07-01")
        self.insert_existing(title="接口多候选", publish_date="2026-07-01")
        text = "\n".join([
            self.block(title="接口新增", publish_date="2026-07-02"),
            self.block(title="接口更新", publish_date="2026-07-01", content="接口补充正文"),
            skip_text,
            self.block(title="接口多候选", publish_date="2026-07-01"),
            self.block(title="接口错误", publish_date="invalid-date"),
        ])

        preview = self.client.post(
            "/api/import/text/preview",
            data={"account_id": self.account_id, "text": text, "overwrite": "false"},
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
        self.assertIn("接口补充正文", rows[update_id]["content"])
        self.assertNotIn("接口错误", {row["title"] for row in rows.values()})

    def test_explicit_zero_likes_stored_as_zero_and_absent_likes_stored_as_null(self):
        zero_likes_lines = self.block(title="显式零点赞", publish_date="2026-07-02").split("\n")
        zero_likes_lines.insert(-1, "点赞: 0")
        text = "\n".join([
            "\n".join(zero_likes_lines),
            self.block(title="无点赞行", publish_date="2026-07-03"),
        ])
        items, _ = database.parse_notes_from_text(self.account_id, text)
        self.assertEqual(
            [item["_text_data"]["likes"] for item in items],
            [0, None],
        )
        database.commit_import_items(self.account_id, items, "text")
        rows = {row["title"]: row for row in self.fetch_notes()}
        self.assertEqual(rows["显式零点赞"]["likes"], 0)
        self.assertIsNone(rows["无点赞行"]["likes"])

    def test_text_preview_invalid_clean_body_payload_rejected_unprocessable(self):
        response = self.client.post(
            "/api/import/text/preview",
            data={
                "account_id": self.account_id,
                "text": self.block(title="脏正文负载"),
                "clean_body_payload": "{not-valid-json",
                "overwrite": "false",
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_text_preview_unknown_account_rejected(self):
        response = self.client.post(
            "/api/import/text/preview",
            data={"account_id": 999999, "text": self.block(title="任意"), "overwrite": "false"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("账号不存在", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
