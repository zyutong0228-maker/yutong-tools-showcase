"""Authorization matrix: what an outsider gets when calling each API route with the owner's IDs.

Every (method, path) the formal-mode app exposes must appear in ROUTES exactly once; the matrix
test fails when a route is added without deciding its isolation behaviour here.

Kinds:
  public    reachable without the owner's data (login/status/setup); must not leak owner data
  own       acts only inside the caller's own space; may succeed, must not leak or touch owner data
  denied    names an owner resource; must be refused (status in DENIED) and must not leak
  admin     administrator only; a non-admin outsider must get 403
  closed    old entry point closed in formal mode; must be refused
"""

DENIED = {400, 403, 404, 409, 422}

# ctx keys filled by the test: owner IDs (account, note, job, report, batch, import_session, weekly, owner_user) and payload helpers
ROUTES = {
    # auth & account management
    ('POST', '/api/auth/login'): ('public', lambda c: dict(json={'username': 'nobody', 'password': 'wrong-password-123'})),
    ('GET', '/api/auth/status'): ('public', lambda c: {}),
    ('POST', '/api/auth/setup'): ('public', lambda c: dict(json={'username': 'owner', 'password': 'takeover-password-1', 'bootstrap_token': 'forged-token'})),
    ('POST', '/api/auth/logout'): ('own', None),  # exercised last by the test; ends only the caller's session
    ('POST', '/api/auth/password'): ('own', lambda c: dict(json={'old_password': 'wrong-current-1', 'new_password': 'another-password-1'})),
    ('GET', '/api/auth/users'): ('admin', lambda c: {}),
    ('POST', '/api/auth/users'): ('admin', lambda c: dict(json={'username': 'intruder', 'password': 'intruder-password-1'})),
    ('PATCH', '/api/auth/users/{user_id}'): ('admin', lambda c: dict(path={'user_id': c['owner_user']}, json={'enabled': False})),
    ('POST', '/api/auth/users/{user_id}/password'): ('admin', lambda c: dict(path={'user_id': c['owner_user']}, json={'new_password': 'hijacked-password-1'})),

    # accounts
    ('GET', '/api/accounts'): ('own', lambda c: {}),
    ('POST', '/api/accounts'): ('own', lambda c: dict(json={'name': '外人自己的账号'})),
    ('PUT', '/api/accounts/{account_id}'): ('denied', lambda c: dict(path={'account_id': c['account']}, json={'name': '被外人改名'})),
    ('DELETE', '/api/accounts/{account_id}'): ('denied', lambda c: dict(path={'account_id': c['account']})),

    # dashboards and lists (owner account passed as filter)
    ('GET', '/api/dashboard'): ('own', lambda c: dict(params={'account_id': c['account']})),
    ('GET', '/api/daily_trend'): ('own', lambda c: dict(params={'account_id': c['account'], 'account_ids': str(c['account'])})),
    ('GET', '/api/notes'): ('own', lambda c: dict(params={'account_id': c['account']})),
    ('GET', '/api/weekly'): ('own', lambda c: dict(params={'account_id': c['account']})),
    ('GET', '/api/reports'): ('own', lambda c: dict(params={'account_id': c['account']})),
    ('GET', '/api/generation/tasks'): ('own', lambda c: {}),
    ('GET', '/api/removed'): ('own', lambda c: {}),
    ('GET', '/api/import/batches'): ('denied', lambda c: dict(params={'account_id': c['account']})),

    # notes
    ('GET', '/api/notes/{note_id}'): ('denied', lambda c: dict(path={'note_id': c['note']})),
    ('PATCH', '/api/notes/{note_id}'): ('denied', lambda c: dict(path={'note_id': c['note']}, json={'title': '被外人改写'})),
    ('DELETE', '/api/notes/{note_id}'): ('denied', lambda c: dict(path={'note_id': c['note']})),
    ('POST', '/api/notes/{note_id}/hide'): ('denied', lambda c: dict(path={'note_id': c['note']})),
    ('POST', '/api/notes/{note_id}/unhide'): ('denied', lambda c: dict(path={'note_id': c['note']})),
    ('POST', '/api/removed/{kind}/{entity_id}/restore'): ('denied', lambda c: dict(path={'kind': 'note', 'entity_id': c['note']})),

    # imports
    ('POST', '/api/import/excel'): ('closed', lambda c: {}),
    ('POST', '/api/import/text'): ('closed', lambda c: {}),
    ('POST', '/api/import/excel/preview'): ('denied', lambda c: dict(data={'account_id': c['account']}, files={'file': ('x.xlsx', c['excel'], 'application/octet-stream')})),
    ('POST', '/api/import/text/preview'): ('denied', lambda c: dict(data={'account_id': c['account'], 'text': c['text']})),
    ('POST', '/api/import/confirm'): ('denied', lambda c: dict(json={'account_id': c['account'], 'preview_session_id': c['import_session'], 'preview_sha256': c['import_digest'], 'confirmed': True})),
    ('GET', '/api/import/batches/{batch_id}'): ('denied', lambda c: dict(path={'batch_id': c['batch']}, params={'account_id': c['account']})),

    # materials
    ('GET', '/api/materials/target'): ('denied', lambda c: dict(params={'account_id': c['account'], 'note_id': c['note']})),
    ('POST', '/api/materials/manual/preview'): ('denied', lambda c: dict(json={'account_id': c['account'], 'note_id': c['note'], 'content': '外人写入的正文'})),
    ('POST', '/api/materials/confirm'): ('denied', lambda c: dict(json={'account_id': c['account'], 'note_id': c['note'], 'confirmed': True, 'preview_session_id': 'forged', 'preview_digest': 'forged'})),
    ('POST', '/api/materials/cover/preview'): ('denied', lambda c: dict(data={'account_id': c['account'], 'note_id': c['note']}, files={'file': ('c.png', c['png'], 'image/png')})),
    ('POST', '/api/materials/structured/preview'): ('denied', lambda c: dict(data={'account_id': c['account'], 'note_id': c['note']}, files={'file': ('s.png', c['png'], 'image/png')})),
    ('POST', '/api/materials/body-images/ocr-preview'): ('denied', lambda c: dict(data={'account_id': c['account'], 'note_id': c['note']}, files={'files': ('b.png', c['png'], 'image/png')})),

    # screenshot OCR (no owner resource involved)
    ('POST', '/api/ocr'): ('own', lambda c: dict(files={'file': ('o.png', c['png'], 'image/png')})),
    ('POST', '/api/ocr/text'): ('own', lambda c: dict(files={'file': ('o.png', c['png'], 'image/png')})),
    ('POST', '/api/ocr/url-batch'): ('own', lambda c: dict(json={'urls': []})),

    # generation and reports
    ('POST', '/api/generation/preview'): ('denied', lambda c: dict(json=c['command']())),
    ('POST', '/api/generation/tasks'): ('denied', lambda c: dict(json=c['command']())),
    ('GET', '/api/generation/tasks/{job_id}'): ('denied', lambda c: dict(path={'job_id': c['job']})),
    ('POST', '/api/generation/tasks/{job_id}/cancel'): ('denied', lambda c: dict(path={'job_id': c['job']})),
    ('POST', '/api/generation/tasks/{job_id}/retry-save'): ('denied', lambda c: dict(path={'job_id': c['job']})),
    ('POST', '/api/reports'): ('closed', lambda c: dict(json={'reportType': 'single', 'generationMode': 'local', 'title': '外人伪造报告', 'accountScope': {'accountIds': [c['account']]}, 'period': {'mode': 'week'}, 'configuration': {}, 'businessRulesVersion': 'forged', 'reportSchemaVersion': 1, 'applicationVersion': 'forged'})),
    ('GET', '/api/reports/{report_id}'): ('denied', lambda c: dict(path={'report_id': c['report']}, params={'include_archived': 'true'})),
    ('POST', '/api/reports/{report_id}/archive'): ('denied', lambda c: dict(path={'report_id': c['report']})),
    ('POST', '/api/reports/{report_id}/restore'): ('denied', lambda c: dict(path={'report_id': c['report']})),
    ('POST', '/api/reports/{report_id}/complete'): ('denied', lambda c: dict(path={'report_id': c['report']}, json={'factsSnapshot': {}, 'contentSnapshot': {}})),
    ('POST', '/api/reports/{report_id}/fail'): ('denied', lambda c: dict(path={'report_id': c['report']}, json={'error': {'code': 'forged', 'message': 'forged'}})),
    ('POST', '/api/reports/{report_id}/edits'): ('denied', lambda c: dict(path={'report_id': c['report']}, json=c['edit']())),
    ('POST', '/api/reports/{report_id}/edits/preview'): ('denied', lambda c: dict(path={'report_id': c['report']}, json=c['edit']())),
    ('POST', '/api/reports/single-local/generate'): ('closed', lambda c: dict(json={'accountId': c['account'], 'period': {'mode': 'week'}, 'requestId': 'forged-request'})),
    ('GET', '/api/reports/single-local/preview-summary'): ('denied', lambda c: dict(params={'account_id': c['account'], 'period_mode': 'week'})),

    # old AI and weekly entry points
    ('POST', '/api/analyze'): ('closed', lambda c: dict(json={'account_id': c['account'], 'note_id': c['note'], 'manual': True})),
    ('GET', '/api/insight'): ('closed', lambda c: dict(params={'account_id': c['account'], 'manual': 'true'})),
    ('POST', '/api/weekly/optimize'): ('closed', lambda c: dict(json={'scope': 'single', 'reportMarkdown': 'forged'})),
    ('POST', '/api/weekly'): ('denied', lambda c: dict(json={'account_id': c['account'], 'week_date': '2026-09-01', 'impressions': 1})),
    ('DELETE', '/api/weekly/{record_id}'): ('denied', lambda c: dict(path={'record_id': c['weekly']})),
}
