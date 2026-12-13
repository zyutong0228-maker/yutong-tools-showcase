"""A5: every formal-mode API route keeps an outsider out of the owner's space.

The outsider is a second, non-admin user with an empty space. They call every route using the
owner's real IDs. Expected behaviour per route lives in isolation_matrix_spec.ROUTES.
Fictional, separately owned database only; no network, no AI.
"""
import hashlib
import json
import uuid
from unittest.mock import patch

from fastapi.routing import APIRoute

import auth_api
from application_test_support import ApplicationHttpCase, OWNER
from generation_service import GenerationService
from isolation_matrix_spec import DENIED, ROUTES
from test_pilot_imports import excel_source, text_source

PNG = bytes.fromhex('89504e470d0a1a0a0000000d4948445200000001000000010806000000'
                    '1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082')


class WorkspaceIsolationMatrixTests(ApplicationHttpCase):
    def setUp(self):
        super().setUp()
        # Never read the real machine's bootstrap file from a test.
        patch.object(auth_api, 'BOOTSTRAP_FILE', self.root / 'absent-bootstrap.json').start()
        self.ctx = self._seed_owner_resources()
        self.markers = ['虚构账号', '虚构旧文', '虚构原文', '虚构隔离笔记', '虚构隔离正文',
                        self.ctx['job'], self.ctx['report'], self.ctx['batch']]

    def _seed_owner_resources(self):
        o = self.client
        command = lambda: dict(requestId=str(uuid.uuid4()), kind='single', mode='local', accountIds=[1])
        task = o.post('/api/generation/tasks', json=command())
        self.assertEqual(task.status_code, 202, task.text)
        task = task.json()
        GenerationService(self.target, self.subject).execute(task['taskId'])

        source = text_source('虚构隔离笔记', content='【页面描述】\n虚构隔离正文')
        preview = o.post('/api/import/text/preview', data={'account_id': 1, 'text': source}).json()
        confirmed = o.post('/api/import/confirm', json={'account_id': 1, 'confirmed': True,
                           'preview_session_id': preview['preview_session_id'], 'preview_sha256': preview['preview_sha256']})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        batch = o.get('/api/import/batches', params={'account_id': 1}).json()['batches'][0]
        pending = o.post('/api/import/text/preview', data={'account_id': 1, 'text': text_source('虚构隔离笔记二')}).json()

        material = o.post('/api/materials/manual/preview', json={'account_id': 1, 'note_id': 1, 'content': '虚构隔离正文补充，供越权确认测试。'}).json()
        self.assertEqual(o.post('/api/weekly', json={'account_id': 1, 'week_date': '2026-09-01', 'impressions': 5}).status_code, 200)
        weekly = o.get('/api/weekly', params={'account_id': 1}).json()['data'][0]['id']

        return dict(account=1, note=1, job=task['taskId'], report=task['localReportId'], batch=batch['batch_id'],
                    import_session=pending['preview_session_id'], import_digest=pending['preview_sha256'],
                    material_session=material['preview_session_id'], material_digest=material['preview_digest'],
                    weekly=weekly, owner_user=self.proof['owner']['user_id'],
                    text=text_source('外人笔记'), excel=excel_source(), png=PNG, command=command,
                    edit=lambda: dict(requestId=str(uuid.uuid4()), edits={'conclusion': '外人改写'}))

    def _owner_view(self):
        c, o = self.ctx, self.client
        views = [('GET', '/api/accounts', None), ('GET', '/api/notes', {'account_id': 1}), ('GET', '/api/notes/1', None),
                 ('GET', '/api/weekly', {'account_id': 1}), ('GET', '/api/reports', None),
                 ('GET', f"/api/reports/{c['report']}", {'include_archived': 'true'}), ('GET', '/api/generation/tasks', None),
                 ('GET', f"/api/generation/tasks/{c['job']}", None), ('GET', '/api/import/batches', {'account_id': 1}),
                 ('GET', f"/api/import/batches/{c['batch']}", {'account_id': 1}), ('GET', '/api/removed', None),
                 ('GET', '/api/materials/target', {'account_id': 1, 'note_id': 1}), ('GET', '/api/auth/users', None)]
        snapshot = {}
        for method, path, params in views:
            response = o.request(method, path, params=params)
            self.assertEqual(response.status_code, 200, f'{path}: {response.text}')
            snapshot[path] = hashlib.sha256(json.dumps(response.json(), sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        return snapshot

    def _app_routes(self):
        return {(m, r.path) for r in self.app.routes if isinstance(r, APIRoute) for m in r.methods}

    def test_matrix_lists_every_route_exactly(self):
        routes = self._app_routes()
        self.assertEqual(sorted(routes - set(ROUTES)), [], 'New API route: add it to isolation_matrix_spec.ROUTES')
        self.assertEqual(sorted(set(ROUTES) - routes), [], 'Matrix lists a route the app no longer has')

    def test_owner_ids_are_real(self):
        # Positive control: the same IDs work for the owner, so the outsider's 404s mean "not yours".
        self.assertEqual(len(self._owner_view()), 13)

    def test_outsider_cannot_read_or_change_owner_data(self):
        outsider = self.create_outsider()
        before = self._owner_view()  # taken after the outsider exists, so any user they add shows up
        for (method, path), (kind, build) in sorted(ROUTES.items(), key=lambda item: item[0][1]):
            if build is None:
                continue
            with self.subTest(route=f'{method} {path}', kind=kind):
                spec = build(self.ctx)
                response = outsider.request(method, path.format(**spec.get('path', {})), params=spec.get('params'),
                                            json=spec.get('json'), data=spec.get('data'), files=spec.get('files'))
                self.assertLess(response.status_code, 500, response.text)
                leaked = [m for m in self.markers if m in response.text]
                self.assertEqual(leaked, [], response.text[:300])
                if kind in ('denied', 'closed'):
                    self.assertIn(response.status_code, DENIED, response.text[:300])
                elif kind == 'admin':
                    self.assertEqual(response.status_code, 403, response.text[:300])
        self.assertEqual(outsider.post('/api/auth/logout').status_code, 200)
        after = self._owner_view()
        self.assertEqual({k for k in before if before[k] != after.get(k)}, set())
        self.new_client(*OWNER)  # the owner's password survived every attempt

    def test_outsider_cannot_confirm_owner_material_preview(self):
        outsider = self.create_outsider()
        c = self.ctx
        response = outsider.post('/api/materials/confirm', json={'account_id': 1, 'note_id': 1, 'confirmed': True,
                                 'preview_session_id': c['material_session'], 'preview_digest': c['material_digest']})
        self.assertIn(response.status_code, DENIED, response.text)
        owner = self.client.post('/api/materials/confirm', json={'account_id': 1, 'note_id': 1, 'confirmed': True,
                                 'preview_session_id': c['material_session'], 'preview_digest': c['material_digest']})
        self.assertEqual(owner.status_code, 200, owner.text)


if __name__ == '__main__':
    import unittest
    unittest.main()
