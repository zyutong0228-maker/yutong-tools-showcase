"""A1/A9: the deep_analysis and insight_engine readers must honour workspace scope.

The notes-for-analysis endpoint that leaked in A1 was removed in A9; its absence is pinned here.

Runs in the formal (phase3) application mode on a fictional, separately owned file.
"""
from contextlib import closing
import sqlite3
from unittest.mock import patch

import deep_analysis
from application_db import ACTOR
from application_test_support import OUTSIDER, OWNER, ApplicationHttpCase
from auth_service import login, resolve


class NotesForAnalysisScopeTests(ApplicationHttpCase):
    def _switch_to_second_user(self):
        self.client = self.create_outsider()

    def test_removed_endpoint_is_gone_for_everyone(self):
        # A9 removed GET /api/accounts/{id}/notes-for-analysis: unused by the frontend, and the A1 leak lived there.
        for client in (self.client, self.create_outsider()):
            self.assertEqual(client.get('/api/accounts/1/notes-for-analysis').status_code, 404)

    def _as_actor(self, username, password, fn):
        token, csrf = login(self.target, username, password, 'scope-test')
        context = ACTOR.set(resolve(self.target, token, csrf=csrf))
        try:
            return fn()
        finally:
            ACTOR.reset(context)

    def test_recent_stats_through_scope_match_direct_read_for_owner(self):
        def direct_conn():
            conn = sqlite3.connect(str(self.target.path))
            conn.row_factory = sqlite3.Row
            return conn
        with patch.object(deep_analysis, '_conn', direct_conn):
            expected = deep_analysis._get_account_recent_stats(1, weeks=4)
        scoped = self._as_actor(*OWNER,
                                lambda: deep_analysis._get_account_recent_stats(1, weeks=4))
        self.assertTrue(expected)
        self.assertEqual(scoped, expected)

    def test_deep_analysis_readers_see_nothing_outside_workspace(self):
        self._switch_to_second_user()
        notes, name = self._as_actor(
            *OUTSIDER,
            lambda: (deep_analysis.list_notes_for_account(1), deep_analysis._get_account_name(1)))
        self.assertEqual(notes, [])
        self.assertEqual(name, '')

    def test_insight_engine_readers_see_nothing_outside_workspace(self):
        import insight_engine
        window = dict(start_date='2026-08-01', end_date='2026-09-30')
        owner_notes = self._as_actor(*OWNER, lambda: insight_engine.fetch_notes(1, **window))
        self.assertEqual([note['title'] for note in owner_notes], ['虚构旧文'])
        self._switch_to_second_user()
        notes = self._as_actor(*OUTSIDER, lambda: insight_engine.fetch_notes(1, **window))
        self.assertEqual(notes, [])


if __name__ == '__main__':
    import unittest
    unittest.main()
