import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import database
import settings
from ai_output_trust import build_evidence_bundle
from data_contract import parse_publish_date, split_publish_date_text


class ImportMaterialPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._patcher = patch.object(settings, "DB_PATH", Path(self.temp_dir.name) / "import-material.db")
        self._patcher.start()
        database.init_db()
        conn = database.get_connection()
        self.account_id = conn.execute("INSERT INTO accounts (name) VALUES (?)", ("测试账号",)).lastrowid
        self.anchor_note_id = conn.execute(
            "INSERT INTO notes (account_id, title, publish_date) VALUES (?, ?, ?)",
            (self.account_id, "时间锚点", "2026-07-23"),
        ).lastrowid
        conn.commit()
        conn.close()

    def tearDown(self):
        self._patcher.stop()
        self.temp_dir.cleanup()

    def fixture_text(self):
        fixture = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "import_text_with_location.txt"
        return fixture.read_text(encoding="utf-8")

    def block(self, *, title="待确认日期样本", publish_date="07-21", body="真实正文", cover="https://img.example/cover.jpg"):
        return "\n".join([
            "---笔记START---",
            f"标题: {title}",
            "链接: https://www.xiaohongshu.com/explore/pipelinefixture",
            f"发布时间: {publish_date}",
            "内容类型: 普通图文",
            "正文:",
            "【页面描述】",
            body,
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
            f"页面描述: {'有' if body else '无'}",
            "话题标签: 有",
            f"封面图: {'有' if cover else '无'}",
            "封面 OCR: 未执行",
            "正文图片 OCR: 未执行",
            f"图片数量: {2 if cover else 1}",
            "内容完整度: 部分完整",
            "",
            f"封面: {cover}",
            "图片2: https://img.example/body-2.jpg",
            "---笔记END---",
        ])

    def ocr_block(self, *, title="图片长文持久化样本", body_ocr=None, status="完整", failed_pages="无", content_type="纯图片长文"):
        page_one = "路线选择记录\n" + "完整原文段落。" * 220
        body_ocr = body_ocr if body_ocr is not None else "\n\n".join([
            f"【图片1】\n{page_one}",
            "【图片2】\n第二页正文。",
            "【图片3】\n第三页正文。",
            "【图片4】\n第四页正文。",
            "【图片5】\n第五页正文。",
        ])
        failed_count = 0 if failed_pages == "无" else len(failed_pages.split("、"))
        return "\n".join([
            "---笔记START---",
            f"标题: {title}",
            "链接: https://www.xiaohongshu.com/explore/imagelongformfixture",
            "发布时间: 07-15",
            f"内容类型: {content_type}",
            "正文:",
            "【页面描述】",
            "",
            "【话题标签】",
            "#学习规划 #路线选择",
            "",
            "【封面 OCR】",
            page_one,
            "",
            "【正文图片 OCR】",
            body_ocr,
            "",
            "【采集状态】",
            "页面描述: 只有话题标签",
            "话题标签: 有",
            "封面图: 有",
            "封面 OCR: 完成",
            f"正文图片 OCR: {status}",
            f"OCR 成功页数: {5 - failed_count}",
            f"{'OCR 失败页数' if failed_count else 'OCR 未成功页数'}: {failed_count}",
            "OCR 跳过页数: 0",
            f"{'失败页' if failed_count else '未成功页'}: {failed_pages}",
            "跳过页: 无",
            "图片1角色: 封面, 正文第一页",
            f"内容完整度: {'完整' if status == '完整' else '部分完整'}",
            "图片数量: 5",
            "",
            "封面: https://sns-webpic-qc.xhscdn.com/fixture/cover.webp",
            "图片2: https://sns-webpic-qc.xhscdn.com/fixture/page2.webp",
            "图片3: https://sns-webpic-qc.xhscdn.com/fixture/page3.webp",
            "图片4: https://sns-webpic-qc.xhscdn.com/fixture/page4.webp",
            "图片5: https://sns-webpic-qc.xhscdn.com/fixture/page5.webp",
            "---笔记END---",
        ])

    def test_supported_date_text_is_split_before_year_inference(self):
        for raw in (
            "2026-07-21",
            "2026/07/21",
            "07-21",
            "07/21",
            "07-21 广东",
            "07-21 发布于广东",
            "发布于 07-21 广东",
            "  发布于\n07-21   广东  ",
        ):
            with self.subTest(raw=raw):
                result = parse_publish_date(raw, anchor_date=date(2026, 7, 23))
                self.assertEqual(result.value, "2026-07-21")
                self.assertIn(result.state, {"valid", "inferred"})
        self.assertEqual(split_publish_date_text("07-21 发布于广东"), ("07-21", "广东"))

    def test_cross_year_inference_stays_bounded(self):
        previous_year = parse_publish_date("12-31 广东", anchor_date=date(2026, 1, 2))
        self.assertEqual(previous_year.value, "2025-12-31")
        self.assertEqual(previous_year.state, "inferred")
        unsafe_future = parse_publish_date("01-05 广东", anchor_date=date(2026, 1, 2))
        self.assertEqual(unsafe_future.value, None)
        self.assertEqual(unsafe_future.state, "review")

    def test_fixture_preview_separates_date_body_cover_and_images(self):
        items, summary = database.parse_notes_from_text(self.account_id, self.fixture_text())
        item = items[0]
        self.assertEqual(item["planned_action"], "insert")
        self.assertEqual(item["publish_date"], "2026-07-21")
        self.assertEqual(item["date_status"], "inferred")
        self.assertEqual(item["publish_location"], "广东")
        self.assertEqual(item["body_status"], "present")
        self.assertEqual(item["cover_status"], "valid_url")
        self.assertEqual(item["image_url_count"], 3)
        self.assertEqual(item["body_image_url_count"], 2)
        self.assertEqual(summary["error_count"], 0)

    def test_confirmed_insert_reads_back_distinct_cover_and_body_image_roles(self):
        items, _ = database.parse_notes_from_text(self.account_id, self.fixture_text())
        result = database.commit_import_items(self.account_id, items, "text")
        self.assertEqual(result[:3], (1, 0, 0))
        conn = database.get_connection()
        row = conn.execute("SELECT id FROM notes WHERE title = ?", ("日期地区拆分样本",)).fetchone()
        conn.close()
        stored = database.get_note_by_id(row["id"])
        self.assertIn("脱敏 fixture 正文", stored["content"])
        self.assertIn("发布地区: 广东", stored["content"])
        self.assertEqual(stored["cover_url"], "https://img.example/cover.jpg")
        self.assertEqual(stored["material_source_evidence"]["body_image_urls"], [
            "https://img.example/body-2.jpg",
            "https://img.example/body-3.jpg",
        ])
        self.assertTrue(stored["material_source_evidence"]["cover_confirmed"])

    def test_existing_note_receives_material_without_duplicate_or_metric_overwrite(self):
        conn = database.get_connection()
        target_id = conn.execute(
            """
            INSERT INTO notes (account_id, title, publish_date, views, likes, saves, comments)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (self.account_id, "日期地区拆分样本", "2026-07-21", 321, 9, 6, 4),
        ).lastrowid
        conn.commit()
        conn.close()
        items, _ = database.parse_notes_from_text(self.account_id, self.fixture_text())
        self.assertEqual(items[0]["planned_action"], "update")
        self.assertEqual(items[0]["_matched_note_id"], target_id)
        database.commit_import_items(self.account_id, items, "text")
        conn = database.get_connection()
        rows = conn.execute("SELECT * FROM notes WHERE title = ?", ("日期地区拆分样本",)).fetchall()
        conn.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["views"], 321)
        self.assertIn("脱敏 fixture 正文", rows[0]["content"])
        self.assertTrue(rows[0]["cover_url"].startswith("https://img.example/cover.jpg"))

    def test_unanchored_month_day_saves_material_without_entering_date_statistics(self):
        conn = database.get_connection()
        account_id = conn.execute("INSERT INTO accounts (name) VALUES (?)", ("无日期锚点账号",)).lastrowid
        conn.commit()
        conn.close()
        items, summary = database.parse_notes_from_text(account_id, self.block())
        item = items[0]
        self.assertEqual(item["date_status"], "review")
        self.assertEqual(item["planned_action"], "insert")
        self.assertFalse(item["enters_date_statistics"])
        self.assertTrue(item["material_importable"])
        self.assertEqual(summary["missing_date_count"], 1)
        database.commit_import_items(account_id, items, "text")
        stored = database.get_notes(account_id=account_id, limit=10)[0]
        self.assertEqual(stored["publish_date"], "")
        self.assertIn("真实正文", stored["content"])

    def test_invalid_date_remains_an_error(self):
        items, summary = database.parse_notes_from_text(
            self.account_id,
            self.block(title="非法日期样本", publish_date="2026-99-99"),
        )
        self.assertEqual(items[0]["date_status"], "invalid")
        self.assertEqual(items[0]["planned_action"], "error")
        self.assertEqual(summary["error_count"], 1)

    def test_empty_body_and_cover_preserve_existing_while_new_body_image_supplements(self):
        conn = database.get_connection()
        note_id = conn.execute(
            """
            INSERT INTO notes (account_id, title, publish_date, content, cover_url)
            VALUES (?, ?, ?, ?, ?)
            """,
            (self.account_id, "保护已有材料", "2026-07-21", "真实旧正文", "https://img.example/old-cover.jpg"),
        ).lastrowid
        conn.commit()
        conn.close()
        items, _ = database.parse_notes_from_text(
            self.account_id,
            self.block(title="保护已有材料", publish_date="2026-07-21", body="", cover=""),
        )
        database.commit_import_items(self.account_id, items, "text")
        conn = database.get_connection()
        stored = conn.execute("SELECT content, cover_url FROM notes WHERE id = ?", (note_id,)).fetchone()
        conn.close()
        self.assertIn("真实旧正文", stored["content"])
        self.assertEqual(
            stored["cover_url"],
            "https://img.example/old-cover.jpg|https://img.example/body-2.jpg",
        )

    def test_image_longform_update_preserves_metrics_date_and_full_ocr_text(self):
        conn = database.get_connection()
        note_id = conn.execute(
            """
            INSERT INTO notes (
                account_id, title, publish_date, views, likes, saves, comments, content_type
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (self.account_id, "图片长文持久化样本", "2026-07-15", 2048, 11, 16, 34, "图文"),
        ).lastrowid
        conn.commit()
        conn.close()

        items, summary = database.parse_notes_from_text(self.account_id, self.ocr_block())
        self.assertEqual(summary["update_count"], 1)
        self.assertEqual(items[0]["planned_action"], "update")
        self.assertEqual(items[0]["_matched_note_id"], note_id)
        database.commit_import_items(self.account_id, items, "text")

        conn = database.get_connection()
        rows = conn.execute(
            "SELECT * FROM notes WHERE account_id = ? AND title = ?",
            (self.account_id, "图片长文持久化样本"),
        ).fetchall()
        conn.close()
        self.assertEqual(len(rows), 1)
        stored = database.get_note_by_id(note_id)
        self.assertEqual(stored["publish_date"], "2026-07-15")
        self.assertEqual((stored["views"], stored["likes"], stored["saves"], stored["comments"]), (2048, 11, 16, 34))
        self.assertGreater(len(stored["content"]), 1000)
        self.assertEqual(stored["content"].count("完整原文段落。"), 220)
        self.assertTrue(stored["content"].startswith("路线选择记录"))
        self.assertLess(stored["content"].index("第二页正文。"), stored["content"].index("第五页正文。"))
        for forbidden in (
            "【封面 OCR】", "【正文图片 OCR】", "【图片1】", "【图片2】",
            "正文图片 OCR: 完整", "采集状态", "内容完整度", "https://",
        ):
            self.assertNotIn(forbidden, stored["content"])
        self.assertEqual(stored["material_source_evidence"]["body_image_urls"], [
            "https://sns-webpic-qc.xhscdn.com/fixture/page2.webp",
            "https://sns-webpic-qc.xhscdn.com/fixture/page3.webp",
            "https://sns-webpic-qc.xhscdn.com/fixture/page4.webp",
            "https://sns-webpic-qc.xhscdn.com/fixture/page5.webp",
        ])

    def test_weekly_evidence_bundle_reads_complete_ocr_with_bound_identity(self):
        items, _ = database.parse_notes_from_text(self.account_id, self.ocr_block())
        database.commit_import_items(self.account_id, items, "text")
        conn = database.get_connection()
        note_id = conn.execute(
            "SELECT id FROM notes WHERE account_id = ? AND title = ?",
            (self.account_id, "图片长文持久化样本"),
        ).fetchone()["id"]
        conn.close()
        stored = database.get_note_by_id(note_id)
        bundle = build_evidence_bundle([stored])
        self.assertEqual(bundle["invalidNotes"], [])
        self.assertEqual(len(bundle["notes"]), 1)
        evidence_note = bundle["notes"][0]
        self.assertEqual(evidence_note["noteId"], str(stored["id"]))
        self.assertEqual(evidence_note["accountId"], str(self.account_id))
        self.assertEqual(evidence_note["materialEvidence"]["bodyOcrState"], "missing")
        self.assertGreater(len(evidence_note["effectiveBodyText"]), 1000)
        self.assertEqual(evidence_note["effectiveBodyText"], stored["content"])
        self.assertEqual(evidence_note["bodyImageText"], "")

    def test_partial_ocr_evidence_never_claims_complete_body(self):
        partial_body = "\n\n".join([
            "【图片1】\n第一页正文。",
            "【图片2】\n第二页正文。",
            "【图片4】\n第四页正文。",
            "【图片5】\n第五页正文。",
        ])
        items, _ = database.parse_notes_from_text(
            self.account_id,
            self.ocr_block(title="图片长文部分完成样本", body_ocr=partial_body, status="部分完成", failed_pages="图片3"),
        )
        database.commit_import_items(self.account_id, items, "text")
        conn = database.get_connection()
        note_id = conn.execute(
            "SELECT id FROM notes WHERE account_id = ? AND title = ?",
            (self.account_id, "图片长文部分完成样本"),
        ).fetchone()["id"]
        conn.close()
        stored = database.get_note_by_id(note_id)
        bundle = build_evidence_bundle([stored])
        evidence_note = bundle["notes"][0]
        self.assertEqual(items[0]["body_ocr_completeness"], "部分完成")
        self.assertEqual(items[0]["clean_body_page_indexes"], [1, 2, 4, 5])
        self.assertEqual(evidence_note["materialEvidence"]["bodyOcrState"], "missing")
        self.assertTrue(evidence_note["materialEvidence"]["hasEffectiveBody"])
        self.assertEqual(evidence_note["effectiveBodyText"], stored["content"])
        self.assertNotIn("图片3", stored["content"])
        self.assertNotIn("失败", stored["content"])
        self.assertEqual(evidence_note["bodyImageText"], "")

    def test_empty_ocr_import_does_not_replace_existing_complete_ocr_or_status(self):
        items, _ = database.parse_notes_from_text(self.account_id, self.ocr_block())
        database.commit_import_items(self.account_id, items, "text")
        conn = database.get_connection()
        note_id = conn.execute(
            "SELECT id FROM notes WHERE account_id = ? AND title = ?",
            (self.account_id, "图片长文持久化样本"),
        ).fetchone()["id"]
        conn.close()
        stored = database.get_note_by_id(note_id)
        empty = self.ocr_block(
            body_ocr="[未执行]",
            status="未执行",
        ).replace("封面 OCR: 完成", "封面 OCR: 未执行")
        incoming, _ = database.parse_notes_from_text(self.account_id, empty)
        if incoming[0]["planned_action"] == "update":
            database.commit_import_items(self.account_id, incoming, "text")
        reloaded = database.get_note_by_id(stored["id"])
        self.assertIn("完整原文段落。", reloaded["content"])
        self.assertEqual(reloaded["content"], stored["content"])
        self.assertNotIn("正文图片 OCR", reloaded["content"])

    def test_ordinary_image_type_with_empty_ocr_does_not_overwrite_clean_body(self):
        complete, _ = database.parse_notes_from_text(
            self.account_id,
            self.ocr_block(content_type="普通图文"),
        )
        database.commit_import_items(self.account_id, complete, "text")
        stored = database.get_notes(account_id=self.account_id, limit=20)
        original = next(row for row in stored if row["title"] == "图片长文持久化样本")
        empty = self.ocr_block(
            body_ocr="[未执行]",
            status="未执行",
            content_type="普通图文",
        ).replace("封面 OCR: 完成", "封面 OCR: 未执行")
        incoming, summary = database.parse_notes_from_text(self.account_id, empty)
        self.assertEqual(summary["skip_count"], 1)
        database.commit_import_items(self.account_id, incoming, "text")
        reloaded = database.get_note_by_id(original["id"])
        self.assertEqual(reloaded["content"], original["content"])

    def test_clean_body_payload_matches_backend_and_keeps_page_trace_internal(self):
        trace = self.ocr_block()
        clean = database.build_clean_body_from_trace("图片长文持久化样本", database._parse_text_import_block(
            database._split_text_import_blocks(trace)[0]["block"], 1, []
        )["content"])
        payload = [{
            "noteIndex": 0,
            "title": "图片长文持久化样本",
            "cleanBodyText": clean["clean_body_text"],
        }]
        items, summary = database.parse_notes_from_text(
            self.account_id, trace, clean_body_items=payload
        )
        self.assertEqual(summary["error_count"], 0)
        self.assertEqual(items[0]["body_image_page_count"], 5)
        self.assertEqual(items[0]["body_ocr_completeness"], "完整")
        self.assertEqual(items[0]["clean_body_page_indexes"], [1, 2, 3, 4, 5])
        self.assertIn("【图片1】", items[0]["_text_data"]["trace_text"])
        self.assertNotIn("【图片1】", items[0]["_text_data"]["content"])

    def test_clean_body_payload_mismatch_is_rejected_before_confirm(self):
        items, summary = database.parse_notes_from_text(
            self.account_id,
            self.ocr_block(),
            clean_body_items=[{
                "noteIndex": 0,
                "title": "图片长文持久化样本",
                "cleanBodyText": "被篡改的正文",
            }],
        )
        self.assertEqual(summary["error_count"], 1)
        self.assertEqual(items[0]["planned_action"], "error")
        self.assertTrue(any(error["field"] == "cleanBodyText" for error in items[0]["field_errors"]))

    def test_leading_multiline_title_is_removed_without_global_deletion(self):
        body = "\n\n".join([
            "【图片1】\n图片长文\n持久化样本\n开场正文。",
            "【图片2】\n图片长文持久化样本在正文中再次出现。用户自然写出图片1。",
        ])
        items, _ = database.parse_notes_from_text(
            self.account_id,
            self.ocr_block(body_ocr=body),
        )
        clean = items[0]["_text_data"]["content"]
        self.assertTrue(clean.startswith("开场正文。"))
        self.assertIn("图片长文持久化样本在正文中再次出现。", clean)
        self.assertIn("用户自然写出图片1。", clean)

    def test_repeated_clean_import_skips_without_duplicate_body_or_note(self):
        first, _ = database.parse_notes_from_text(self.account_id, self.ocr_block())
        database.commit_import_items(self.account_id, first, "text")
        stored = database.get_notes(account_id=self.account_id, limit=20)
        note = next(row for row in stored if row["title"] == "图片长文持久化样本")
        second, summary = database.parse_notes_from_text(self.account_id, self.ocr_block())
        self.assertEqual(summary["skip_count"], 1)
        database.commit_import_items(self.account_id, second, "text")
        reloaded = database.get_notes(account_id=self.account_id, limit=20)
        matches = [row for row in reloaded if row["title"] == "图片长文持久化样本"]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["content"], note["content"])


if __name__ == "__main__":
    unittest.main()
