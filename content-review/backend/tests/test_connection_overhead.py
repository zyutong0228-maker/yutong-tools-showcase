"""A10: per-request overhead stays low without weakening the database ledger check (fictional data)."""
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import application_db
import db_governance
from test_application_foundation import ApplicationCase


class ManifestCacheTests(ApplicationCase):
    def setUp(self):
        super().setUp()
        application_db._MANIFEST_CACHE.clear()
        self.addCleanup(application_db._MANIFEST_CACHE.clear)

    def test_manifest_is_validated_once_for_many_connections(self):
        real = db_governance._validated_manifest
        with patch.object(db_governance, '_validated_manifest', side_effect=real) as spy:
            for _ in range(5):
                with closing(self.target.connect()):
                    pass
        self.assertEqual(spy.call_count, 1)

    def test_tampered_database_ledger_is_still_caught_on_the_next_connection(self):
        with closing(self.target.connect()):
            pass  # warms the manifest cache
        with closing(sqlite3.connect(self.target.path)) as raw, raw:
            raw.execute("UPDATE schema_migrations SET checksum='tampered' WHERE version=1")
        with self.assertRaises(db_governance.DatabaseGovernanceError):
            self.target.connect()

    def test_a_failed_manifest_check_is_not_cached(self):
        real = db_governance._validated_manifest
        calls = []
        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise db_governance.DatabaseGovernanceError('迁移冻结清单校验失败：injected')
            return real(*args, **kwargs)
        with patch.object(db_governance, '_validated_manifest', side_effect=flaky):
            with self.assertRaises(db_governance.DatabaseGovernanceError):
                self.target.connect()
            with closing(self.target.connect()):
                pass
        self.assertEqual(len(calls), 2)



class LastSeenThrottleTests(ApplicationCase):
    def setUp(self):
        super().setUp()
        import auth_service
        self.auth = auth_service
        self.token, self.csrf = auth_service.login(self.target, 'owner', 'fictional-owner-password', 'throttle-test')
        self.base = datetime(2026, 11, 7, 8, 0, tzinfo=timezone.utc)

    def _last_seen(self):
        with closing(sqlite3.connect(self.target.path)) as raw:
            return raw.execute('SELECT last_seen_at FROM auth_sessions WHERE token_digest=?', (self.auth.digest(self.token),)).fetchone()[0]

    def _set_last_seen(self, when):
        with closing(sqlite3.connect(self.target.path)) as raw, raw:
            raw.execute('UPDATE auth_sessions SET last_seen_at=? WHERE token_digest=?',
                        (when.isoformat(timespec='microseconds'), self.auth.digest(self.token)))

    def _resolve_at(self, when):
        with patch.object(self.auth, 'now', return_value=when.isoformat(timespec='microseconds')):
            return self.auth.resolve(self.target, self.token, csrf=self.csrf)

    def test_requests_within_five_minutes_do_not_write(self):
        self._set_last_seen(self.base)
        self._resolve_at(self.base + timedelta(minutes=4, seconds=59))
        self.assertEqual(self._last_seen(), self.base.isoformat(timespec='microseconds'))

    def test_request_after_five_minutes_refreshes_last_seen(self):
        self._set_last_seen(self.base)
        later = self.base + timedelta(minutes=5, seconds=1)
        self._resolve_at(later)
        self.assertEqual(self._last_seen(), later.isoformat(timespec='microseconds'))

    def test_idle_logout_after_24_hours_still_applies(self):
        self._set_last_seen(self.base)
        with self.assertRaises(self.auth.AuthError):
            self._resolve_at(self.base + timedelta(hours=24, seconds=1))

if __name__ == '__main__':
    import unittest
    unittest.main()
