"""Synthetic pilot services. Caller supplies an already authenticated subject.

These functions do not authenticate users and are not mounted in the real app.
All user-facing reads and writes recheck membership inside their own transaction.
"""

from contextlib import contextmanager
import hashlib
import json
import re
from urllib.parse import urlsplit

from pilot_schema import synthetic_connection


class ResourceNotFound(LookupError):
    """Same response for absent and inaccessible objects; do not leak existence."""


def parse_identity(platform_note_id=None, url=None):
    """No network calls; accept only explicit IDs and known full detail paths."""
    ids = []
    for value in (platform_note_id, url):
        if value is not None and not isinstance(value, str):
            return None, 'invalid_identity'
    if platform_note_id:
        if not re.fullmatch(r'[0-9a-fA-F]{24}', platform_note_id):
            return None, 'invalid_identity'
        ids.append(platform_note_id.lower())
    if url:
        try:
            parsed = urlsplit(url)
            if (parsed.scheme != 'https' or parsed.hostname not in {'www.xiaohongshu.com', 'xiaohongshu.com'}
                    or parsed.username is not None or parsed.password is not None or parsed.port not in (None, 443)):
                return None, 'unrecognized_url'
            match = re.fullmatch(r'/(?:explore|discovery/item)/([0-9a-fA-F]{24})/?', parsed.path)
            if not match:
                return None, 'unrecognized_url'
            ids.append(match.group(1).lower())
        except ValueError:
            return None, 'unrecognized_url'
    if len(set(ids)) > 1:
        return None, 'identity_mismatch'
    return (ids[0], None) if ids else (None, None)


@contextmanager
def _transaction(path, subject, *, write=False):
    if not isinstance(subject, str) or not subject.strip():
        raise ResourceNotFound('资源不存在或无权访问')
    from application_db import ApplicationTarget
    application = isinstance(path, ApplicationTarget)
    conn = path.connect() if application else synthetic_connection(path)
    try:
        conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        if application:
            from application_db import live_actor
            live_actor(conn, subject)
        if conn.execute('PRAGMA user_version').fetchone()[0] not in ((9, 10) if application else (3, 4, 5, 6)):
            raise ValueError('请先完成合成库 v3/v4/v5/v6 迁移')
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def application_connection(conn):
    from application_db import ApplicationConnection
    return isinstance(conn, ApplicationConnection)


def source_kind(conn):
    return 'import' if application_connection(conn) else 'synthetic'


def _visible(conn, workspace, kind, entity_id):
    if application_connection(conn) and conn.execute(
        "SELECT 1 FROM resource_lifecycle WHERE workspace_id=? AND entity_type=? AND entity_id=? AND removed_at IS NOT NULL",
        (workspace,kind,entity_id)).fetchone():
        raise ResourceNotFound('资源不存在或无权访问')


def _account(conn, subject, account_id):
    row = conn.execute('''
        SELECT a.*, aw.workspace_id FROM accounts a
        JOIN account_workspaces aw ON aw.account_id=a.id
        JOIN workspace_memberships wm ON wm.workspace_id=aw.workspace_id
        JOIN users u ON u.id=wm.user_id
        WHERE a.id=? AND u.external_subject=?
    ''', (account_id, subject)).fetchone()
    if row is None:
        raise ResourceNotFound('资源不存在或无权访问')
    _visible(conn,row['workspace_id'],'account',row['id'])
    return row


def _note(conn, subject, note_id):
    row = conn.execute('''
        SELECT n.*, aw.workspace_id FROM notes n
        JOIN account_workspaces aw ON aw.account_id=n.account_id
        JOIN workspace_memberships wm ON wm.workspace_id=aw.workspace_id
        JOIN users u ON u.id=wm.user_id
        WHERE n.id=? AND u.external_subject=?
    ''', (note_id, subject)).fetchone()
    if row is None:
        raise ResourceNotFound('资源不存在或无权访问')
    _visible(conn,row['workspace_id'],'account',row['account_id'])
    _visible(conn,row['workspace_id'],'note',row['id'])
    return row


def list_accounts(path, subject):
    with _transaction(path, subject) as conn:
        return [dict(row) for row in conn.execute('''
            SELECT a.*, aw.workspace_id FROM accounts a
            JOIN account_workspaces aw ON aw.account_id=a.id
            JOIN workspace_memberships wm ON wm.workspace_id=aw.workspace_id
            JOIN users u ON u.id=wm.user_id
            WHERE u.external_subject=? ORDER BY a.id
        ''', (subject,))]


def read_note(path, subject, note_id):
    with _transaction(path, subject) as conn:
        return dict(_note(conn, subject, note_id))


def list_reviews(path, subject, account_id):
    with _transaction(path, subject) as conn:
        account = _account(conn, subject, account_id)
        return [dict(row) for row in conn.execute('''
            SELECT r.* FROM migration_review_items r
            JOIN note_identities ni ON ni.note_id=r.entity_id AND ni.workspace_id=r.workspace_id
            WHERE ni.account_id=? AND r.workspace_id=? ORDER BY r.id
        ''', (account_id, account['workspace_id']))]


def _review(conn, note, reason, candidate):
    # No raw URL/query tokens or note content in the review record.
    payload = json.dumps(candidate, sort_keys=True, separators=(',', ':'))
    conn.execute('''
        INSERT INTO migration_review_items
            (workspace_id, entity_type, entity_id, reason_code, candidate_json)
        VALUES (?, 'note', ?, ?, ?)
        ON CONFLICT(workspace_id, entity_type, entity_id, reason_code, candidate_json) DO NOTHING
    ''', (note['workspace_id'], note['id'], reason, payload))
    conn.execute("UPDATE note_identities SET identity_status='review' WHERE note_id=? AND identity_status!='known'",
                 (note['id'],))
    return {'status': 'review', 'note_id': note['id'], 'reason': reason}


def record_identity(path, subject, note_id, *, platform_note_id=None, url=None):
    with _transaction(path, subject, write=True) as conn:
        return _record_identity(conn, subject, note_id, platform_note_id=platform_note_id, url=url)


def _record_identity(conn, subject, note_id, *, platform_note_id=None, url=None):
    note = _note(conn, subject, note_id)
    candidate_id, reason = parse_identity(platform_note_id, url)
    conn.execute('''
        INSERT INTO note_identities (note_id, account_id, workspace_id, platform, identity_status)
        VALUES (?, ?, ?, 'xiaohongshu', 'unknown') ON CONFLICT(note_id) DO NOTHING
    ''', (note_id, note['account_id'], note['workspace_id']))
    current = conn.execute('SELECT * FROM note_identities WHERE note_id=?', (note_id,)).fetchone()
    if reason:
        fingerprint = hashlib.sha256(json.dumps(
            [platform_note_id, url], sort_keys=True, ensure_ascii=True
        ).encode()).hexdigest()
        return _review(conn, note, reason, {'input_sha256': fingerprint})
    if candidate_id is None:
        return {'status': current['identity_status'], 'note_id': note_id}
    if current['platform_note_id'] and current['platform_note_id'] != candidate_id:
        return _review(conn, note, 'existing_identity_mismatch', {'platform_note_id': candidate_id})
    other = conn.execute('''
        SELECT note_id FROM note_identities
        WHERE workspace_id=? AND account_id=? AND platform='xiaohongshu'
            AND platform_note_id=? AND note_id!=?
    ''', (note['workspace_id'], note['account_id'], candidate_id, note_id)).fetchone()
    if other:
        return _review(conn, note, 'duplicate_identity',
                       {'platform_note_id': candidate_id, 'existing_note_id': other['note_id']})
    # Review requires an explicit resolution workflow in a later batch.
    if current['identity_status'] == 'review':
        return {'status': 'review', 'note_id': note_id, 'reason': 'pending_review'}
    conn.execute('''
        UPDATE note_identities SET platform_note_id=?, canonical_url=?, identity_status='known'
        WHERE note_id=?
    ''', (candidate_id, 'https://www.xiaohongshu.com/explore/' + candidate_id, note_id))
    return {'status': 'known', 'note_id': note_id, 'platform_note_id': candidate_id}


def match_note(path, subject, account_id, *, platform_note_id=None, url=None, title=None, publish_date=None):
    """Resolve an import candidate without writing, merging, or choosing ambiguous rows."""
    with _transaction(path, subject) as conn:
        return _match_note(conn, subject, account_id, platform_note_id=platform_note_id, url=url, title=title, publish_date=publish_date)


def _match_note(conn, subject, account_id, *, platform_note_id=None, url=None, title=None, publish_date=None):
    account = _account(conn, subject, account_id)
    candidate_id, reason = parse_identity(platform_note_id, url)
    if reason:
        return {'status': 'review', 'reason': reason, 'note_ids': []}
    if candidate_id:
        match = conn.execute('''
            SELECT note_id FROM note_identities
            WHERE workspace_id=? AND account_id=? AND platform='xiaohongshu' AND platform_note_id=?
        ''', (account['workspace_id'], account_id, candidate_id)).fetchone()
        if match:
            # A duplicate registration creates a pending review for the candidate row.
            conflicts = conn.execute('''
                SELECT 1 FROM migration_review_items r JOIN note_identities ni ON ni.note_id=r.entity_id
                WHERE r.workspace_id=? AND ni.account_id=? AND r.resolution_status='pending'
                    AND json_extract(r.candidate_json, '$.platform_note_id')=?
            ''', (account['workspace_id'], account_id, candidate_id)).fetchone()
            return {'status': 'review' if conflicts else 'identity_match', 'note_ids': [match['note_id']]}
    if not title or not publish_date:
        return {'status': 'unmatched', 'note_ids': []}
    rows = conn.execute('''
        SELECT n.id, ni.platform_note_id, ni.identity_status FROM notes n
        LEFT JOIN note_identities ni ON ni.note_id=n.id
        WHERE n.account_id=? AND n.title=? AND n.publish_date=? ORDER BY n.id
    ''', (account_id, title, publish_date)).fetchall()
    if candidate_id:
        # Never fall back to a different known identity because the title matches.
        rows = [row for row in rows if row['platform_note_id'] is None]
    ids = [row['id'] for row in rows]
    if not ids:
        return {'status': 'unmatched', 'note_ids': []}
    if candidate_id or len(ids) != 1 or rows[0]['identity_status'] == 'review':
        return {'status': 'review', 'note_ids': ids}
    return {'status': 'legacy_match', 'note_ids': ids}
