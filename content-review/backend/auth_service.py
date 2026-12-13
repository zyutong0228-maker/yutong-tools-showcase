"""Per-user credentials, revocable server sessions and persisted login throttles."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import re
import secrets
import uuid
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError

from application_db import live_actor

HASHER=PasswordHasher(time_cost=3,memory_cost=65536,parallelism=2)
DUMMY_HASH=HASHER.hash('not-a-user-password-placeholder')
COOKIE='fupan_session'
CSRF_COOKIE='fupan_csrf'


class AuthError(ValueError):
    def __init__(self,code='login_failed',status=401):
        self.code,self.status=code,status
        super().__init__(code)


def now():return datetime.now(timezone.utc).isoformat(timespec='microseconds')
def digest(value):return hashlib.sha256(value.encode()).hexdigest()


def validate_password(password):
    if not isinstance(password,str) or not 8<=len(password)<=512:
        raise AuthError('password_length',422)


def create_user(conn,login_name,password=None,*,admin=False,user_id=None,workspace_id=None):
    if not isinstance(login_name,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{3,64}',login_name):
        raise AuthError('invalid_login_name',422)
    if password is not None:validate_password(password)
    user_id=user_id or str(uuid.uuid4());workspace_id=workspace_id or str(uuid.uuid4())
    stamp=now();subject='local:'+user_id
    conn.execute('INSERT INTO users VALUES(?,?,?)',(user_id,subject,stamp))
    conn.execute('INSERT INTO workspaces VALUES(?,?,?)',(workspace_id,login_name+'的空间',stamp))
    conn.execute('INSERT INTO workspace_memberships VALUES(?,?,?)',(workspace_id,user_id,'owner'))
    conn.execute('INSERT INTO auth_credentials VALUES(?,?,?,?,?,?,?)',
        (user_id,login_name,HASHER.hash(password) if password is not None else None,1,int(admin),stamp,stamp))
    return dict(user_id=user_id,subject=subject,workspace_id=workspace_id,is_admin=int(admin),login_name=login_name)


def login(target,login_name,password,source):
    if not isinstance(password,str) or len(password)>512:raise AuthError()
    stamp=now();dt=datetime.fromisoformat(stamp)
    keys=[digest('login:'+str(login_name).casefold()),digest('source:'+source)]
    with closing(target.connect()) as conn:
        conn.execute('BEGIN IMMEDIATE')
        for key in keys:
            row=conn.execute('SELECT * FROM auth_throttles WHERE key_digest=?',(key,)).fetchone()
            if row and row['blocked_until'] and row['blocked_until']>stamp:
                conn.rollback();raise AuthError('login_limited',429)
        user=conn.execute('SELECT * FROM auth_credentials WHERE login_name=?',(str(login_name),)).fetchone()
        valid=False
        try:
            valid=HASHER.verify(user['password_hash'] if user and user['password_hash'] else DUMMY_HASH,password)
        except (VerificationError,InvalidHashError):pass
        valid=bool(valid and user and user['enabled'] and user['password_hash'])
        if not valid:
            for key in keys:
                row=conn.execute('SELECT * FROM auth_throttles WHERE key_digest=?',(key,)).fetchone()
                recent=row and datetime.fromisoformat(row['window_start'])>dt-timedelta(minutes=15)
                failures=row['failures']+1 if recent else 1
                blocked=(dt+timedelta(minutes=15)).isoformat(timespec='microseconds') if failures>=8 else None
                conn.execute('INSERT INTO auth_throttles VALUES(?,?,?,?) ON CONFLICT(key_digest) DO UPDATE SET failures=excluded.failures,window_start=excluded.window_start,blocked_until=excluded.blocked_until',
                             (key,failures,row['window_start'] if recent else stamp,blocked))
            conn.commit();raise AuthError()
        for key in keys:conn.execute('DELETE FROM auth_throttles WHERE key_digest=?',(key,))
        if HASHER.check_needs_rehash(user['password_hash']):
            conn.execute('UPDATE auth_credentials SET password_hash=?,updated_at=? WHERE user_id=?',(HASHER.hash(password),stamp,user['user_id']))
        token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(32)
        conn.execute('INSERT INTO auth_sessions VALUES(?,?,?,?,?,?,NULL)',(digest(token),user['user_id'],digest(csrf),stamp,stamp,(dt+timedelta(days=7)).isoformat(timespec='microseconds')))
        conn.commit()
        return token,csrf


# last_seen_at drives the 24 h idle logout; refreshing it at most every 5 minutes keeps reads write-free (A10).
LAST_SEEN_REFRESH=timedelta(minutes=5)


def resolve(target,token,*,csrf=None):
    if not token or not isinstance(token,str) or len(token)>256:raise AuthError('auth_required')
    stamp=now();idle=(datetime.fromisoformat(stamp)-timedelta(hours=24)).isoformat(timespec='microseconds')
    refresh_before=(datetime.fromisoformat(stamp)-LAST_SEEN_REFRESH).isoformat(timespec='microseconds')
    with closing(target.connect()) as conn:
        # Read without taking the write lock; only refresh last_seen_at when it is older than LAST_SEEN_REFRESH.
        row=conn.execute('''SELECT s.*,u.external_subject,c.login_name,c.is_admin FROM auth_sessions s
            JOIN users u ON u.id=s.user_id JOIN auth_credentials c ON c.user_id=u.id
            WHERE token_digest=? AND s.revoked_at IS NULL AND s.expires_at>? AND s.last_seen_at>? AND c.enabled=1''',
            (digest(token),stamp,idle)).fetchone()
        if row is None:raise AuthError('auth_required')
        if csrf is not None and not hmac.compare_digest(digest(csrf),row['csrf_digest']):raise AuthError('csrf_failed',403)
        actor=live_actor(conn,row['external_subject'])
        actor.update(login_name=row['login_name'],session_digest=row['token_digest'])
        if row['last_seen_at']<refresh_before:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('UPDATE auth_sessions SET last_seen_at=? WHERE token_digest=? AND revoked_at IS NULL',(stamp,row['token_digest']))
            conn.commit()
        return actor


def revoke(target,actor):
    with closing(target.connect()) as conn,conn:
        conn.execute('UPDATE auth_sessions SET revoked_at=? WHERE token_digest=?',(now(),actor['session_digest']))


def change_password(target,actor,old_password,new_password):
    validate_password(new_password)
    with closing(target.connect()) as conn,conn:
        conn.execute('BEGIN IMMEDIATE');live_actor(conn,actor['subject'])
        row=conn.execute('SELECT password_hash FROM auth_credentials WHERE user_id=?',(actor['user_id'],)).fetchone()
        try:HASHER.verify(row[0],old_password)
        except (VerificationError,InvalidHashError):raise AuthError()
        stamp=now()
        conn.execute('UPDATE auth_credentials SET password_hash=?,updated_at=? WHERE user_id=?',(HASHER.hash(new_password),stamp,actor['user_id']))
        conn.execute('UPDATE auth_sessions SET revoked_at=? WHERE user_id=?',(stamp,actor['user_id']))
