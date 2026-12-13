"""Shared formal-mode (phase3) HTTP fixture for tests. Fictional, separately owned files only.

Use ApplicationHttpCase for any new test that calls the HTTP API: it starts the app in the
formal application mode, logs in the fictional owner, and can add an outsider in its own space.
"""
from unittest.mock import patch

import settings
from auth_service import CSRF_COOKIE
from test_application_foundation import ApplicationCase

ORIGIN = 'http://127.0.0.1:8000'
OWNER = ('owner', 'fictional-owner-password')
OUTSIDER = ('outsider', 'fictional-outsider-password')


class ApplicationHttpCase(ApplicationCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(patch.stopall)
        patch.object(settings, 'DB_PATH', self.target.path).start()
        patch.object(settings, 'PHASE3_ENABLED', True).start()
        patch.object(settings, 'APPLICATION_TARGET_PATH', None).start()
        from main import create_app
        self.app = create_app()
        self.client = self.new_client(*OWNER)

    def new_client(self, username=None, password=None):
        from fastapi.testclient import TestClient
        client = TestClient(self.app, base_url=ORIGIN)
        self.addCleanup(client.close)
        client.headers['Origin'] = ORIGIN
        if username:
            self.login(client, username, password)
        return client

    def login(self, client, username, password):
        response = client.post('/api/auth/login', json={'username': username, 'password': password})
        self.assertEqual(response.status_code, 200, response.text)
        client.headers['X-CSRF-Token'] = client.cookies[CSRF_COOKIE]

    def create_outsider(self):
        """A second, non-admin user with an empty space of their own; returns a logged-in client."""
        response = self.client.post('/api/auth/users', json={'username': OUTSIDER[0], 'password': OUTSIDER[1]})
        self.assertEqual(response.status_code, 200, response.text)
        return self.new_client(*OUTSIDER)
