"""Explicit application targets; a pathname alone never enters pilot services."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
import json
import sqlite3
import settings

ACTOR = ContextVar('application_actor', default=None)


class ApplicationConnection(sqlite3.Connection):
    """Created only by the explicit application target adapter."""


@dataclass(frozen=True)
class ApplicationTarget:
    path: Path

    def connect(self):
        path = Path(self.path).resolve()
        # mode=rw never creates/relabels an unknown file.
        conn = sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,timeout=5,factory=ApplicationConnection)
        conn.row_factory=sqlite3.Row
        try:
            if conn.execute('PRAGMA user_version').fetchone()[0] not in (9, 10):
                raise ValueError('Application database must be explicitly migrated to v9 or v10')
            if conn.execute('PRAGMA application_id').fetchone()[0] == 0x46555053:
                raise ValueError('Synthetic database cannot become an application target')
            from db_governance import _status_on_connection
            from application_migrations import MIGRATIONS
            # The database ledger is still compared on every connection; only the code-side manifest is cached.
            _status_on_connection(conn,path,MIGRATIONS,_application_manifest())
            conn.execute('PRAGMA foreign_keys=ON');conn.execute('PRAGMA recursive_triggers=ON')
            return conn
        except Exception:
            conn.close();raise


_MANIFEST_CACHE = {}


def _application_manifest():
    """Validate the frozen migration manifest once per process.

    It describes migration code shipped with this process, which cannot change while the
    process runs; re-validating it on every connection cost ~2.7 ms each time (A10).
    Failures are never cached, so a bad manifest keeps failing loudly.
    """
    from db_governance import _validated_manifest
    from application_migrations import MIGRATIONS, MANIFEST
    key = (str(MANIFEST), id(MIGRATIONS))
    if key not in _MANIFEST_CACHE:
        _MANIFEST_CACHE[key] = _validated_manifest(MIGRATIONS, MANIFEST)
    return _MANIFEST_CACHE[key]


def current_target():
    return ApplicationTarget(Path(settings.DB_PATH))


def phase3_enabled():
    configured=getattr(settings,'APPLICATION_TARGET_PATH',None)
    return bool(getattr(settings,'PHASE3_ENABLED',False)) and (configured is None or Path(settings.DB_PATH).resolve()==Path(configured).resolve())


def actor_required():
    actor=ACTOR.get()
    if not actor:
        from fastapi import HTTPException
        raise HTTPException(401,detail='请先登录')
    return actor


def live_actor(conn, subject):
    from pilot_identity import ResourceNotFound
    row=conn.execute('''SELECT u.id AS user_id,u.external_subject AS subject,wm.workspace_id,c.is_admin
        FROM users u JOIN auth_credentials c ON c.user_id=u.id
        JOIN workspace_memberships wm ON wm.user_id=u.id
        WHERE u.external_subject=? AND c.enabled=1''',(subject,)).fetchone()
    if row is None:raise ResourceNotFound('资源不存在或无权访问')
    actor=ACTOR.get()
    if actor and actor.get('subject')==subject and actor.get('session_digest'):
        from datetime import datetime,timezone,timedelta
        stamp=datetime.now(timezone.utc)
        if not conn.execute('SELECT 1 FROM auth_sessions WHERE token_digest=? AND user_id=? AND revoked_at IS NULL AND expires_at>? AND last_seen_at>?',
                (actor['session_digest'],row['user_id'],stamp.isoformat(),(stamp-timedelta(hours=24)).isoformat())).fetchone():
            raise ResourceNotFound('资源不存在或无权访问')
    return dict(row)


@contextmanager
def transaction(target=None,subject=None,write=False):
    target=target or current_target()
    subject=subject or actor_required()['subject']
    conn=target.connect()
    try:
        conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        live_actor(conn,subject)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback();raise
    finally:conn.close()
