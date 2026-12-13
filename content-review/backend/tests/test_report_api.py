import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import db_governance
import main
from report_api import build_report_router
from report_service import ReportService


class ReportApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "api.db"
        self.backups = Path(self.temp.name) / "backups"
        with sqlite3.connect(self.database) as conn:
            conn.execute("CREATE TABLE seed (id INTEGER PRIMARY KEY)")
        db_governance.apply_migrations(self.database, self.backups)
        self.service = ReportService(self.connect)
        self.service_patch = patch.object(main, "report_service", self.service)
        self.init_patch = patch.object(main.db, "init_db")
        self.service_patch.start()
        self.init_patch.start()
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        self.init_patch.stop()
        self.service_patch.stop()
        self.temp.cleanup()

    def connect(self):
        conn = sqlite3.connect(self.database)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def create_body(self):
        return {
            "reportType": "single",
            "generationMode": "local",
            "title": "账号周报",
            "accountScope": {"accounts": [{"id": 1, "name": "账号快照"}]},
            "period": {
                "dateFrom": "2026-07-01",
                "dateTo": "2026-07-07",
                "timezone": "Asia/Shanghai",
                "preset": "7d",
            },
            "configuration": {"tone": "direct", "modules": {"topNotes": True}},
            "businessRulesVersion": "r6.1",
            "reportSchemaVersion": 1,
            "applicationVersion": "2.0.0+r9",
            "sourceReportId": None,
        }

    def test_create_complete_read_list_archive_restore_contract(self):
        created_response = self.client.post("/api/reports", json=self.create_body())
        self.assertEqual(created_response.status_code, 201)
        created = created_response.json()["report"]
        report_id = created["reportId"]
        self.assertEqual(uuid.UUID(report_id).version, 4)
        self.assertEqual(created["status"], "generating")

        completed_response = self.client.post(
            f"/api/reports/{report_id}/complete",
            json={
                "factsSnapshot": {"metrics": {"views": 100}},
                "contentSnapshot": {"renderer": "single-weekly-v1", "report": {"conclusion": "结论"}, "markdown": "# 结论"},
            },
        )
        self.assertEqual(completed_response.status_code, 200)
        self.assertEqual(completed_response.json()["report"]["status"], "completed")

        detail = self.client.get(f"/api/reports/{report_id}").json()["report"]
        self.assertEqual(detail["contentSnapshot"]["report"]["conclusion"], "结论")
        listing = self.client.get("/api/reports?report_type=single&account_id=1").json()
        self.assertEqual(listing["total"], 1)

        archived = self.client.post(f"/api/reports/{report_id}/archive").json()["report"]
        self.assertEqual(archived["status"], "archived")
        hidden = self.client.get("/api/reports").json()
        self.assertEqual(hidden["total"], 0)
        archived_detail = self.client.get(f"/api/reports/{report_id}?include_archived=true").json()["report"]
        self.assertEqual(archived_detail["status"], "archived")
        restored = self.client.post(f"/api/reports/{report_id}/restore").json()["report"]
        self.assertEqual(restored["status"], "completed")

    def test_created_range_filters_are_accepted_on_list_endpoint(self):
        first = self.client.post("/api/reports", json=self.create_body()).json()["report"]
        second = self.client.post("/api/reports", json=self.create_body()).json()["report"]
        with self.connect() as conn:
            conn.execute("UPDATE reports SET created_at=? WHERE report_id=?", ("2026-07-01T08:00:00+00:00", first["reportId"]))
            conn.execute("UPDATE reports SET created_at=? WHERE report_id=?", ("2026-07-03T08:00:00+00:00", second["reportId"]))

        response = self.client.get(
            "/api/reports",
            params={"created_from": "2026-07-02", "created_to": "2026-07-07"},
        )
        self.assertEqual(response.status_code, 200)
        listing = response.json()
        self.assertEqual(listing["total"], 1)
        self.assertEqual(listing["items"][0]["reportId"], second["reportId"])

    def test_safe_errors_have_code_and_message_without_internal_details(self):
        missing = self.client.get(f"/api/reports/{uuid.uuid4()}")
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()["error"]["code"], "report_not_found")
        invalid = self.client.get("/api/reports/../../private/file")
        self.assertIn(invalid.status_code, (404, 422))
        payload = str(invalid.json())
        self.assertNotIn(str(self.database), payload)
        self.assertNotIn("Traceback", payload)

    def test_report_router_keeps_all_public_paths_and_methods(self):
        router = build_report_router(verify_auth=lambda: None, service_provider=lambda: self.service)
        routes = {(method, route.path) for route in router.routes for method in route.methods}
        expected = {
            ("POST", "/api/reports"),
            ("GET", "/api/reports"),
            ("GET", "/api/reports/{report_id}"),
            ("POST", "/api/reports/{report_id}/complete"),
            ("POST", "/api/reports/{report_id}/fail"),
            ("POST", "/api/reports/{report_id}/archive"),
            ("POST", "/api/reports/{report_id}/restore"),
        }
        self.assertTrue(expected.issubset(routes))


if __name__ == "__main__":
    unittest.main()
