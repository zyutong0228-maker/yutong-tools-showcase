import importlib
import io
import os
import socket
import sys
import unittest
from unittest.mock import patch

from PIL import Image

import safe_image_fetch as sif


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
        self.read_calls = 0

    def read(self, size):
        self.read_calls += 1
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


class RuntimeSecurityTests(unittest.TestCase):
    def load_config(self, env):
        names = ["APP_LAN_MODE", "APP_HOST", "APP_ALLOWED_ORIGINS", "AUTH_ENABLED"]
        with patch.dict(os.environ, env, clear=False):
            for name in names:
                if name not in env:
                    os.environ.pop(name, None)
            sys.modules.pop("security_config", None)
            return importlib.import_module("security_config")

    def test_default_host_and_origins_are_local(self):
        config = self.load_config({})
        self.assertEqual(config.APP_HOST, "127.0.0.1")
        self.assertEqual(config.get_allowed_origins(), ("http://127.0.0.1:5173", "http://localhost:5173"))

    def test_non_loopback_requires_lan_mode(self):
        config = self.load_config({"APP_HOST": "0.0.0.0"})
        with self.assertRaisesRegex(RuntimeError, "本机模式"):
            config.validate_runtime_security()

    def test_lan_mode_requires_auth_password_and_origins(self):
        config = self.load_config({"APP_LAN_MODE": "true", "APP_ALLOWED_ORIGINS": "http://192.0.2.2:5173"})
        with self.assertRaisesRegex(RuntimeError, "开启认证"):
            config.validate_runtime_security("strong-password")
        config = self.load_config({"APP_LAN_MODE": "true", "AUTH_ENABLED": "true"})
        with self.assertRaisesRegex(RuntimeError, "APP_ALLOWED_ORIGINS"):
            config.get_allowed_origins()
        config = self.load_config({"APP_LAN_MODE": "true", "AUTH_ENABLED": "true", "APP_ALLOWED_ORIGINS": "http://192.0.2.2:5173"})
        self.assertEqual(config.validate_runtime_security("strong-password"), "0.0.0.0")

    def test_cors_allows_localhost_and_rejects_unknown_origin(self):
        from fastapi.testclient import TestClient
        import main
        client = TestClient(main.app)
        allowed = client.options("/api/auth/status", headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        })
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.headers.get("access-control-allow-origin"), "http://localhost:5173")
        rejected = client.options("/api/auth/status", headers={
            "Origin": "https://unknown.example",
            "Access-Control-Request-Method": "GET",
        })
        self.assertEqual(rejected.status_code, 400)
        self.assertIsNone(rejected.headers.get("access-control-allow-origin"))


class UrlValidationTests(unittest.TestCase):
    def test_public_https_is_allowed(self):
        parsed, address = sif.validate_url("https://img.example/a.png", resolver=dns_for("93.184.216.34"))
        self.assertEqual(parsed.scheme, "https")
        self.assertEqual(address, "93.184.216.34")

    def test_unsafe_ipv4_ranges_are_rejected(self):
        for address in ["127.0.0.1", "10.1.2.3", "172.16.0.1", "172.31.255.254", "192.168.1.1", "169.254.1.1", "0.0.0.0"]:
            with self.subTest(address=address), self.assertRaisesRegex(sif.SafeImageError, "图片地址不安全"):
                sif.validate_url("https://img.example/a", resolver=dns_for(address))

    def test_unsafe_ipv6_ranges_are_rejected(self):
        for address in ["::1", "fc00::1", "fe80::1", "ff02::1", "::"]:
            with self.subTest(address=address), self.assertRaises(sif.SafeImageError):
                sif.validate_url("https://img.example/a", resolver=dns_for(address))

    def test_unsupported_protocols_are_rejected(self):
        for url in ["ftp://example.com/a", "file:///tmp/a", "data:image/png;base64,abc", "javascript:alert(1)"]:
            with self.subTest(url=url), self.assertRaisesRegex(sif.SafeImageError, "协议不受支持"):
                sif.validate_url(url)

    def test_localhost_is_rejected_without_dns(self):
        with self.assertRaisesRegex(sif.SafeImageError, "图片地址不安全"):
            sif.validate_url("http://localhost/a")


class FetchTests(unittest.TestCase):
    resolver = staticmethod(dns_for("93.184.216.34"))

    def test_valid_image_streams_and_verifies(self):
        body = png_bytes()
        response = FakeResponse(headers={"Content-Type": "image/png", "Content-Length": str(len(body))}, body=body)
        data, meta = sif.fetch_image("https://img.example/a", resolver=self.resolver, opener=opener_for(response))
        self.assertEqual(data, body)
        self.assertEqual(meta["content_type"], "image/png")

    def test_redirect_to_private_address_is_rejected(self):
        response = FakeResponse(302, {"Location": "http://127.0.0.1/private"})
        def resolver(host, *args, **kwargs):
            return dns_for("127.0.0.1" if host == "127.0.0.1" else "93.184.216.34")(host)
        with self.assertRaisesRegex(sif.SafeImageError, "图片地址不安全"):
            sif.fetch_image("https://img.example/a", resolver=resolver, opener=opener_for(response))

    def test_redirect_limit_is_enforced(self):
        responses = [FakeResponse(302, {"Location": f"https://img.example/{i}"}) for i in range(sif.MAX_REDIRECTS + 1)]
        with self.assertRaisesRegex(sif.SafeImageError, "重定向次数过多"):
            sif.fetch_image("https://img.example/a", resolver=self.resolver, opener=opener_for(*responses))

    def test_content_length_limit_stops_before_read(self):
        response = FakeResponse(headers={"Content-Type": "image/png", "Content-Length": str(sif.MAX_IMAGE_BYTES + 1)})
        with self.assertRaisesRegex(sif.SafeImageError, "图片过大"):
            sif.fetch_image("https://img.example/a", resolver=self.resolver, opener=opener_for(response))
        self.assertEqual(response.read_calls, 0)

    def test_stream_limit_stops_early(self):
        body = b"x" * (sif.MAX_IMAGE_BYTES + 1)
        response = FakeResponse(headers={"Content-Type": "image/png"}, body=body)
        with self.assertRaisesRegex(sif.SafeImageError, "图片过大"):
            sif.fetch_image("https://img.example/a", resolver=self.resolver, opener=opener_for(response))
        self.assertLess(response.read_calls * 64 * 1024, len(body) + 128 * 1024)

    def test_non_image_content_type_and_invalid_content_are_rejected(self):
        with self.assertRaisesRegex(sif.SafeImageError, "文件不是有效图片"):
            sif.fetch_image("https://img.example/a", resolver=self.resolver, opener=opener_for(FakeResponse(headers={"Content-Type": "text/html"}, body=b"html")))
        with self.assertRaisesRegex(sif.SafeImageError, "文件不是有效图片"):
            sif.fetch_image("https://img.example/a", resolver=self.resolver, opener=opener_for(FakeResponse(headers={"Content-Type": "image/png"}, body=b"fake")))

    def test_timeout_is_controlled(self):
        def timeout_opener(*args):
            raise TimeoutError()
        with self.assertRaisesRegex(sif.SafeImageError, "图片下载超时"):
            sif.fetch_image("https://img.example/a", resolver=self.resolver, opener=timeout_opener)

    def test_both_call_paths_share_fetcher(self):
        import deep_analysis
        import ocr_url_fetch
        self.assertIs(deep_analysis.fetch_image, sif.fetch_image)
        self.assertIs(ocr_url_fetch.safe_fetch_image, sif.fetch_image)


if __name__ == "__main__":
    unittest.main()
