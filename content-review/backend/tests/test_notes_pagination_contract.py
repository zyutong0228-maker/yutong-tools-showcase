import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import database
import main
import settings


class NotesPaginationContractTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "notes-pagination.db"
        self._db_path_patcher = patch.object(settings, "DB_PATH", self.db_path)
        self._db_path_patcher.start()
        database.init_db()
        self.account_id = database.add_account("分页契约账号")
        self.distinct_ids = []
        base = date(2026, 1, 1)
        for i in range(500):
            note_id = database.add_note(
                self.account_id,
                f"note-{i:04d}",
                (base + timedelta(days=i)).isoformat(),
                i + 1,
                1,
                1,
                1,
            )
            self.distinct_ids.append(note_id)
        self.tie_ids = []
        for j in range(10):
            note_id = database.add_note(
                self.account_id,
                f"tie-{j:02d}",
                (date(2026, 6, 1) + timedelta(days=j)).isoformat(),
                500,
                1,
                1,
                1,
            )
            self.tie_ids.append(note_id)
        self.total_notes = 510
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        self._db_path_patcher.stop()
        self.temp_dir.cleanup()

    def get_notes(self, params=None):
        query = {} if params is None else params
        query.setdefault("account_id", self.account_id)
        return self.client.get("/api/notes", params=query)

    def test_date_filter_applies_and_total_matches_filtered_count(self):
        response = self.get_notes({"start_date": "2026-02-01", "end_date": "2026-02-28"})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 28)
        self.assertEqual(len(payload["notes"]), 28)
        for note in payload["notes"]:
            self.assertTrue("2026-02-01" <= note["publish_date"] <= "2026-02-28")

    def test_page_two_page_size_one_returns_exact_second_note(self):
        first = self.get_notes({
            "sort_by": "views", "sort_order": "asc", "page": 1, "page_size": 1,
        })
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["notes"][0]["title"], "note-0000")
        self.assertEqual(first.json()["total"], self.total_notes)

        second = self.get_notes({
            "sort_by": "views", "sort_order": "asc", "page": 2, "page_size": 1,
        })
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["notes"][0]["title"], "note-0001")
        self.assertEqual(second.json()["total"], self.total_notes)

    def test_default_request_keeps_original_shape_and_reports_total(self):
        response = self.get_notes()
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn("notes", payload)
        self.assertIn("total", payload)
        self.assertEqual(payload["total"], self.total_notes)
        self.assertEqual(len(payload["notes"]), 50)

    def test_tie_break_pagination_is_stable_without_dup_or_miss(self):
        tie_group_ids = sorted(self.tie_ids + [self.distinct_ids[-1]], reverse=True)
        collected = []
        page = 1
        while True:
            response = self.get_notes({
                "sort_by": "views", "sort_order": "desc", "page": page, "page_size": 4,
            })
            self.assertEqual(response.status_code, 200)
            notes = response.json()["notes"]
            if not notes:
                break
            collected.extend(note["id"] for note in notes)
            page += 1
        self.assertEqual(len(collected), self.total_notes)
        self.assertEqual(len(set(collected)), len(collected))
        self.assertEqual(collected[:len(tie_group_ids)], tie_group_ids)

    def test_pagination_crosses_tie_boundary(self):
        response = self.get_notes({
            "sort_by": "views", "sort_order": "desc", "page": 3, "page_size": 4,
        })
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual([note["id"] for note in payload["notes"]], [502, 501, 500, 499])
        self.assertEqual(payload["total"], self.total_notes)

    def test_invalid_page_and_page_size_return_400(self):
        for params in (
            {"page": 0, "page_size": 10},
            {"page": -1, "page_size": 10},
            {"page": 1, "page_size": 0},
            {"page": 1, "page_size": 501},
        ):
            response = self.get_notes(params)
            self.assertEqual(response.status_code, 400, params)

    def test_invalid_dates_return_400(self):
        for params in (
            {"start_date": "2026-13-01"},
            {"start_date": "not-a-date"},
            {"start_date": "2026-7-5"},
            {"end_date": "2026/01/01"},
            {"end_date": "2026-02-30"},
        ):
            response = self.get_notes(params)
            self.assertEqual(response.status_code, 400, params)


    def test_hidden_note_excluded_from_list_and_total_but_detail_still_fetches(self):
        hidden_id = self.distinct_ids[0]
        hide_response = self.client.post(f"/api/notes/{hidden_id}/hide")
        self.assertEqual(hide_response.status_code, 200)

        payload = self.get_notes().json()
        self.assertEqual(payload["total"], self.total_notes - 1)
        first_page_ids = {note["id"] for note in payload["notes"]}
        self.assertNotIn(hidden_id, first_page_ids)
        second_page = self.get_notes({"page": 2, "page_size": 50})
        self.assertNotIn(hidden_id, {note["id"] for note in second_page.json()["notes"]})

        # 诊断/洞察依赖 is_hidden 排除语义；详情接口不过滤 is_hidden
        detail = self.client.get(f"/api/notes/{hidden_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["note"]["id"], hidden_id)

    def test_unhide_restores_note_in_list(self):
        hidden_id = self.distinct_ids[0]
        self.client.post(f"/api/notes/{hidden_id}/hide")
        self.assertEqual(self.get_notes().json()["total"], self.total_notes - 1)

        unhide_response = self.client.post(f"/api/notes/{hidden_id}/unhide")
        self.assertEqual(unhide_response.status_code, 200)
        self.assertEqual(self.get_notes().json()["total"], self.total_notes)

    def test_delete_note_removes_row_and_detail_404s(self):
        doomed_id = self.distinct_ids[0]
        delete_response = self.client.delete(f"/api/notes/{doomed_id}")
        self.assertEqual(delete_response.status_code, 200)

        payload = self.get_notes().json()
        self.assertEqual(payload["total"], self.total_notes - 1)
        self.assertNotIn(doomed_id, {note["id"] for note in payload["notes"]})

        detail = self.client.get(f"/api/notes/{doomed_id}")
        self.assertEqual(detail.status_code, 404)

    def test_patch_requires_a_field_and_none_does_not_overwrite(self):
        note_id = self.distinct_ids[0]

        empty_patch = self.client.patch(f"/api/notes/{note_id}", json={})
        self.assertEqual(empty_patch.status_code, 400)

        set_content = self.client.patch(f"/api/notes/{note_id}", json={"content": "原始正文"})
        self.assertEqual(set_content.status_code, 200)

        cover_only = self.client.patch(f"/api/notes/{note_id}", json={"cover_url": "https://example.com/cover.png"})
        self.assertEqual(cover_only.status_code, 200)
        # 空材料不覆盖原则：只传 cover_url 时 content 保持原值
        note = cover_only.json()["note"]
        self.assertEqual(note["content"], "原始正文")
        self.assertEqual(note["cover_url"], "https://example.com/cover.png")

    def test_hide_unhide_on_missing_id_still_returns_ok(self):
        # baseline-pinned: 现状如此，待决——hide/unhide 对不存在的 id 不做存在性校验，
        # 仍返回 ok（与 PATCH/DELETE 的行为不一致，是否应 404 待产品决定）
        missing_id = 999999999
        hide_response = self.client.post(f"/api/notes/{missing_id}/hide")
        self.assertEqual(hide_response.status_code, 200)
        self.assertTrue(hide_response.json()["ok"])

        unhide_response = self.client.post(f"/api/notes/{missing_id}/unhide")
        self.assertEqual(unhide_response.status_code, 200)
        self.assertTrue(unhide_response.json()["ok"])


if __name__ == "__main__":
    unittest.main()
