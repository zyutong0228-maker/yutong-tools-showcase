import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import database
import main
import settings


class AuthSwitchTests(unittest.TestCase):
    """auth 开关行为基线：AUTH_ENABLED=True 时全套 401/放行路径，False 时免登录。"""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "auth-switch.db"
        self.db_patch = patch.object(settings, "DB_PATH", self.db_path)
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        database.init_db()
        # AUTH_ENABLED 是 main 模块的导入期常量，必须 patch main 上的绑定
        self.auth_patch = patch.object(main, "AUTH_ENABLED", True)
        self.auth_patch.start()
        self.addCleanup(self.auth_patch.stop)
        # 固定密码，避免依赖环境变量/开发默认密码
        self.password_patch = patch.object(main, "APP_PASSWORD", "test-auth-password")
        self.password_patch.start()
        self.addCleanup(self.password_patch.stop)
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def tearDown(self):
        self.temp_dir.cleanup()

    def expected_token(self):
        return main.generate_auth_token(main.get_expected_password())

    def test_status_reports_auth_enabled_true(self):
        response = self.client.get("/api/auth/status")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["auth_enabled"])
        self.assertEqual(payload["server_boot_id"], main.SERVER_BOOT_ID)

    def test_login_wrong_password_returns_401_with_message(self):
        response = self.client.post("/api/auth/login", json={"password": "wrong-password"})
        self.assertEqual(response.status_code, 401)
        self.assertIn("密码错误", response.json()["detail"])

    def test_login_correct_password_returns_token(self):
        response = self.client.post("/api/auth/login", json={"password": "test-auth-password"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["token"], self.expected_token())

    def test_protected_endpoint_rejects_missing_token(self):
        response = self.client.get("/api/accounts")
        self.assertEqual(response.status_code, 401)
        self.assertIn("未登录或登录已过期", response.json()["detail"])

    def test_protected_endpoint_rejects_wrong_token(self):
        response = self.client.get(
            "/api/accounts", headers={"Authorization": "Bearer not-a-real-token"}
        )
        self.assertEqual(response.status_code, 401)

    def test_protected_endpoint_accepts_valid_bearer_token(self):
        token = self.expected_token()
        response = self.client.get(
            "/api/accounts", headers={"Authorization": f"Bearer {token}"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("accounts", response.json())

    def test_auth_disabled_allows_access_without_token(self):
        # baseline-pinned: 现网默认 AUTH_ENABLED=False，无 token 直接放行
        with patch.object(main, "AUTH_ENABLED", False):
            response = self.client.get("/api/auth/status")
            self.assertFalse(response.json()["auth_enabled"])
            response = self.client.get("/api/accounts")
            self.assertEqual(response.status_code, 200)

    def test_startup_event_creates_accounts_table(self):
        # 删掉 setUp 建好的库文件，进入 TestClient context manager 触发 startup 事件
        os.remove(self.db_path)
        with TestClient(main.app) as client:
            conn = sqlite3.connect(self.db_path)
            table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='accounts'"
            ).fetchone()
            conn.close()
            self.assertIsNotNone(table)
            response = client.get(
                "/api/accounts", headers={"Authorization": f"Bearer {self.expected_token()}"}
            )
            self.assertEqual(response.status_code, 200)


if __name__ == "__main__":
    unittest.main()
