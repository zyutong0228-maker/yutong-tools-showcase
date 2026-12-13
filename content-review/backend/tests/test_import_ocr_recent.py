import io
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

import database
import main
import ocr_url_fetch
import safe_image_fetch
import settings


def dns_for(address):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    return lambda *args, **kwargs: [(family, socket.SOCK_STREAM, 6, "", (address, 443))]


def png_bytes():
    output = io.BytesIO()
    Image.new("RGB", (2, 2), "red").save(output, format="PNG")
    return output.getvalue()


class FakeResponse:
    def __init__(self, status=200, headers=None, body=b""):
        self.status = status
        self.headers = headers or {}
        self._body = io.BytesIO(body)

    def read(self, size):
        return self._body.read(size)

    def release_conn(self):
        pass


class FakePool:
    def close(self):
        pass


def opener_for(*responses):
    queue = list(responses)

    def opener(parsed, address, headers):
        return FakePool(), queue.pop(0)

    return opener


class XhsCdnSecurityTests(unittest.TestCase):
    public_dns = staticmethod(dns_for("93.184.216.34"))

    def test_https_xhscdn_and_transform_query_are_allowed(self):
        for url in [
            "https://sns-webpic-qc.xhscdn.com/note.jpg",
            "https://sns-webpic-qc.xhscdn.com/note.jpg?imageView2=2&w=1080",
            "https://sns-webpic-qc.xhscdn.com/202607151234/long!path!segment/image.webp?imageView2=2&w=1080",
        ]:
            with self.subTest(url=url):
                valid, normalized, error = ocr_url_fetch.validate_image_url(url, resolver=self.public_dns)
                self.assertTrue(valid)
                self.assertEqual(normalized, url)
                self.assertEqual(error, "")

    def test_public_ipv4_and_ipv6_are_allowed(self):
        for address in ["43.152.180.110", "2606:4700:4700::1111"]:
            with self.subTest(address=address):
                valid, _, error, error_code = ocr_url_fetch.validate_image_url(
                    "https://sns-webpic-qc.xhscdn.com/long!path/image.webp",
                    resolver=dns_for(address),
                    include_code=True,
                )
                self.assertTrue(valid)
                self.assertEqual(error, "")
                self.assertIsNone(error_code)

    def test_fake_ip_dns_uses_public_doh_fallback(self):
        records = ocr_url_fetch.resolve_image_host(
            "sns-webpic-qc.xhscdn.com",
            443,
            system_resolver=dns_for("198.18.0.95"),
            doh_resolver=dns_for("43.152.180.110"),
        )
        self.assertEqual(records[0][4][0], "43.152.180.110")

    def test_validation_error_codes_are_specific(self):
        cases = [
            ("http://sns-webpic-qc.xhscdn.com/note.jpg", self.public_dns, "invalid_scheme"),
            ("https://evilxhscdn.com/note.jpg", self.public_dns, "domain_not_allowed"),
            ("https://sns-webpic-qc.xhscdn.com/note.jpg", dns_for("10.1.2.3"), "resolved_to_non_public_ip"),
        ]
        for url, resolver, expected_code in cases:
            with self.subTest(url=url):
                valid, _, _, error_code = ocr_url_fetch.validate_image_url(
                    url,
                    resolver=resolver,
                    include_code=True,
                )
                self.assertFalse(valid)
                self.assertEqual(error_code, expected_code)

        def failed_dns(*args, **kwargs):
            raise socket.gaierror("mock dns failure")

        valid, _, error, error_code = ocr_url_fetch.validate_image_url(
            "https://sns-webpic-qc.xhscdn.com/note.jpg",
            resolver=failed_dns,
            include_code=True,
        )
        self.assertFalse(valid)
        self.assertEqual(error, "图片地址解析失败")
        self.assertEqual(error_code, "dns_resolution_failed")

    def test_protocol_credentials_private_hosts_and_suffix_spoofs_are_rejected(self):
        cases = [
            "http://sns-webpic-qc.xhscdn.com/note.jpg",
            "https://user:pass@sns-webpic-qc.xhscdn.com/note.jpg",
            "https://localhost/note.jpg",
            "https://127.0.0.1/note.jpg",
            "https://10.1.2.3/note.jpg",
            "https://evilxhscdn.com/note.jpg",
            "https://xhscdn.com.evil.com/note.jpg",
        ]
        for url in cases:
            with self.subTest(url=url):
                valid, normalized, error = ocr_url_fetch.validate_image_url(url, resolver=self.public_dns)
                self.assertFalse(valid)
                self.assertEqual(normalized, "")
                self.assertTrue(error)

    def test_mock_download_keeps_image_guards(self):
        body = png_bytes()
        data, meta = safe_image_fetch.fetch_image(
            "https://sns-webpic-qc.xhscdn.com/note.jpg?imageView2=2",
            allowed_domains={"xhscdn.com"},
            allowed_schemes={"https"},
            resolver=self.public_dns,
            opener=opener_for(FakeResponse(200, {
                "Content-Type": "image/png",
                "Content-Length": str(len(body)),
            }, body)),
        )
        self.assertEqual(data, body)
        self.assertEqual(meta["content_type"], "image/png")

    def test_redirect_to_private_address_is_rejected(self):
        response = FakeResponse(302, {"Location": "https://127.0.0.1/private.png"})

        def resolver(host, *args, **kwargs):
            return dns_for("127.0.0.1" if host == "127.0.0.1" else "93.184.216.34")(host)

        with self.assertRaises(safe_image_fetch.SafeImageError) as context:
            safe_image_fetch.fetch_image(
                "https://sns-webpic-qc.xhscdn.com/note.jpg",
                allowed_domains={"xhscdn.com"},
                allowed_schemes={"https"},
                resolver=resolver,
                opener=opener_for(response),
            )
        self.assertEqual(context.exception.code, "redirect_to_non_public_ip")

    def test_redirect_to_http_is_rejected(self):
        response = FakeResponse(302, {"Location": "http://sns-webpic-qc.xhscdn.com/plain.png"})
        with self.assertRaises(safe_image_fetch.SafeImageError) as context:
            safe_image_fetch.fetch_image(
                "https://sns-webpic-qc.xhscdn.com/note.jpg",
                allowed_domains={"xhscdn.com"},
                allowed_schemes={"https"},
                resolver=self.public_dns,
                opener=opener_for(response),
            )
        self.assertEqual(context.exception.code, "redirect_invalid_scheme")

    def test_redirect_to_disallowed_domain_is_rejected(self):
        response = FakeResponse(302, {"Location": "https://example.com/image.png"})
        with self.assertRaises(safe_image_fetch.SafeImageError) as context:
            safe_image_fetch.fetch_image(
                "https://sns-webpic-qc.xhscdn.com/note.jpg",
                allowed_domains={"xhscdn.com"},
                allowed_schemes={"https"},
                resolver=self.public_dns,
                opener=opener_for(response),
            )
        self.assertEqual(context.exception.code, "redirect_domain_not_allowed")

    def test_network_error_is_not_reported_as_unsafe_address(self):
        def failed_opener(*args):
            raise OSError("mock network failure")

        with self.assertRaises(safe_image_fetch.SafeImageError) as context:
            safe_image_fetch.fetch_image(
                "https://sns-webpic-qc.xhscdn.com/network.png",
                allowed_domains={"xhscdn.com"},
                allowed_schemes={"https"},
                resolver=self.public_dns,
                opener=failed_opener,
            )
        self.assertEqual(context.exception.code, "network_error")

    def test_size_type_and_timeout_fail_safely(self):
        oversized = FakeResponse(200, {
            "Content-Type": "image/png",
            "Content-Length": str(safe_image_fetch.MAX_IMAGE_BYTES + 1),
        })
        with self.assertRaisesRegex(safe_image_fetch.SafeImageError, "图片过大"):
            safe_image_fetch.fetch_image(
                "https://sns-webpic-qc.xhscdn.com/large.png",
                allowed_domains={"xhscdn.com"},
                allowed_schemes={"https"},
                resolver=self.public_dns,
                opener=opener_for(oversized),
            )

        with self.assertRaisesRegex(safe_image_fetch.SafeImageError, "文件不是有效图片"):
            safe_image_fetch.fetch_image(
                "https://sns-webpic-qc.xhscdn.com/not-image",
                allowed_domains={"xhscdn.com"},
                allowed_schemes={"https"},
                resolver=self.public_dns,
                opener=opener_for(FakeResponse(200, {"Content-Type": "text/html"}, b"html")),
            )

        def timeout_opener(*args):
            raise TimeoutError()

        with self.assertRaisesRegex(safe_image_fetch.SafeImageError, "图片下载超时"):
            safe_image_fetch.fetch_image(
                "https://sns-webpic-qc.xhscdn.com/timeout.png",
                allowed_domains={"xhscdn.com"},
                allowed_schemes={"https"},
                resolver=self.public_dns,
                opener=timeout_opener,
            )


class RecentImportOrderingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._patcher = patch.object(
            settings, "DB_PATH", Path(self.temp_dir.name) / "recent-import.db"
        )
        self._patcher.start()
        database.init_db()
        conn = database.get_connection()
        self.account_a = conn.execute("INSERT INTO accounts (name) VALUES (?)", ("账号 A",)).lastrowid
        self.account_b = conn.execute("INSERT INTO accounts (name) VALUES (?)", ("账号 B",)).lastrowid
        conn.commit()
        conn.close()
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        self._patcher.stop()
        self.temp_dir.cleanup()

    def insert_note(self, account_id, title, publish_date, views, record_date):
        conn = database.get_connection()
        note_id = conn.execute(
            """
            INSERT INTO notes (account_id, title, publish_date, views, record_date)
            VALUES (?, ?, ?, ?, ?)
            """,
            (account_id, title, publish_date, views, record_date),
        ).lastrowid
        conn.commit()
        conn.close()
        return note_id

    def test_recent_order_uses_import_batch_then_publish_date_then_id(self):
        newest_batch = self.insert_note(
            self.account_a, "最新批次低阅读", "2026-01-01", 1, "2026-07-16 09:00:00"
        )
        published_june_30 = self.insert_note(
            self.account_a, "同批次6月30日", "2026-06-30", 400, "2026-07-15 09:00:00"
        )
        published_july_2 = self.insert_note(
            self.account_a, "同批次7月2日", "2026-07-02", 2, "2026-07-15 09:00:00"
        )
        july_1_earlier_id = self.insert_note(
            self.account_a, "同批次7月1日先插入", "2026-07-01", 3, "2026-07-15 09:00:00"
        )
        july_1_later_id = self.insert_note(
            self.account_a, "同批次7月1日后插入", "2026-07-01", 4, "2026-07-15 09:00:00"
        )
        missing_publish_date = self.insert_note(
            self.account_a, "同批次缺发布时间", "", 999999, "2026-07-15 09:00:00"
        )
        older_batch = self.insert_note(
            self.account_a, "旧批次未来发布时间", "2026-12-31", 999999, "2026-07-14 09:00:00"
        )

        notes = database.get_notes(self.account_a, sort_by="record_date", limit=10, sort_order="desc")

        self.assertEqual(
            [note["id"] for note in notes],
            [
                newest_batch,
                published_july_2,
                july_1_later_id,
                july_1_earlier_id,
                published_june_30,
                missing_publish_date,
                older_batch,
            ],
        )
        same_batch_dates = [note["publish_date"] for note in notes if note["record_date"] == "2026-07-15 09:00:00"]
        self.assertEqual(same_batch_dates, ["2026-07-02", "2026-07-01", "2026-07-01", "2026-06-30", ""])
        self.assertEqual(notes[0]["record_date"], "2026-07-16 09:00:00")
        self.assertEqual(notes[-1]["record_date"], "2026-07-14 09:00:00")
        self.assertNotEqual(notes[0]["views"], max(note["views"] for note in notes))

    def test_complete_record_time_outranks_newer_publish_date_on_same_day(self):
        imported_at_18 = self.insert_note(
            self.account_a, "18点导入", "2026-06-20", 1, "2026-07-03 18:00:00"
        )
        imported_at_17 = self.insert_note(
            self.account_a, "17点导入", "2026-07-02", 999999, "2026-07-03 17:00:00"
        )

        notes = database.get_notes(self.account_a, sort_by="record_date", limit=10, sort_order="desc")

        self.assertEqual([note["id"] for note in notes], [imported_at_18, imported_at_17])

    def test_account_isolation_limit_empty_and_api_compatibility(self):
        for index in range(12):
            self.insert_note(
                self.account_a,
                f"账号A-{index}",
                "2026-07-01",
                index,
                f"2026-07-{index + 1:02d} 10:00:00",
            )
        other_id = self.insert_note(self.account_b, "账号B", "2026-07-15", 9999, "2026-07-15 11:00:00")

        notes = database.get_notes(self.account_a, sort_by="record_date", limit=10)
        self.assertEqual(len(notes), 10)
        self.assertTrue(all(note["account_id"] == self.account_a for note in notes))
        self.assertNotIn(other_id, [note["id"] for note in notes])
        self.assertEqual(database.get_notes(999999, sort_by="record_date", limit=10), [])

        response = self.client.get(
            "/api/notes",
            params={"account_id": self.account_a, "sort_by": "record_date", "sort_order": "desc", "limit": 10},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        payload = response.json()
        self.assertEqual(len(payload["notes"]), 10)
        self.assertIn("record_date", payload["notes"][0])
        self.assertIn("publish_date", payload["notes"][0])


if __name__ == "__main__":
    unittest.main()
