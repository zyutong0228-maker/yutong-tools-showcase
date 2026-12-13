"""Bounded in-process storage for temporary import preview sessions."""

import threading
import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from collections.abc import MutableMapping


DEFAULT_SESSION_TTL_SECONDS = 30 * 60
DEFAULT_COMPLETED_SESSION_TTL_SECONDS = 30 * 60
DEFAULT_MAX_ACTIVE_SESSIONS = 100
DEFAULT_MAX_TERMINAL_SESSIONS = 100


SESSION_ERROR_MESSAGES = {
    "missing": "预览不存在，请重新进行预览",
    "expired": "预览已过期，请重新进行预览",
    "consumed": "预览已确认，不能重复导入，请重新进行预览",
    "evicted": "预览已失效，请重新进行预览",
    "restarted": "服务已重启，旧预览已失效，请重新进行预览",
    "type_mismatch": "预览类型与当前导入方式不匹配，请重新进行预览",
    "account_mismatch": "预览与当前账号不匹配，请重新进行预览",
}


class PreviewSessionIssue(Exception):
    def __init__(self, state, receipt=None, terminal=None):
        self.state = state
        self.detail = SESSION_ERROR_MESSAGES[state]
        self.receipt = receipt
        self.terminal = terminal or {}
        super().__init__(self.detail)


class PreviewSessionStore(MutableMapping):
    """Thread-safe active sessions plus bounded lightweight terminal records."""

    def __init__(
        self,
        boot_id,
        session_ttl_seconds=DEFAULT_SESSION_TTL_SECONDS,
        completed_session_ttl_seconds=DEFAULT_COMPLETED_SESSION_TTL_SECONDS,
        max_active_sessions=DEFAULT_MAX_ACTIVE_SESSIONS,
        max_terminal_sessions=DEFAULT_MAX_TERMINAL_SESSIONS,
        clock=None,
    ):
        self.boot_id = str(boot_id)
        self.session_ttl_seconds = session_ttl_seconds
        self.completed_session_ttl_seconds = completed_session_ttl_seconds
        self.max_active_sessions = max_active_sessions
        self.max_terminal_sessions = max_terminal_sessions
        self._clock = clock or time.time
        self._active = OrderedDict()
        self._terminal = OrderedDict()
        self._lock = threading.RLock()

    def _now(self, value=None):
        return self._clock() if value is None else value

    def _archive_locked(self, session_id, session, state, now, receipt=None):
        self._active.pop(session_id, None)
        self._terminal.pop(session_id, None)
        self._terminal[session_id] = {
            "state": state,
            "protocol": session.get("protocol", ""),
            "account_id": session.get("account_id"),
            "note_id": session.get("note_id"),
            "preview_digest": session.get("preview_digest"),
            "receipt": receipt,
            "expires_at": now + self.completed_session_ttl_seconds,
        }
        while len(self._terminal) > self.max_terminal_sessions:
            self._terminal.popitem(last=False)

    def _cleanup_locked(self, now):
        expired_active = [
            (session_id, session)
            for session_id, session in self._active.items()
            if session.get("expires_at", 0) <= now
        ]
        for session_id, session in expired_active:
            self._archive_locked(session_id, session, "expired", now)

        expired_terminal = [
            session_id
            for session_id, terminal in self._terminal.items()
            if terminal.get("expires_at", 0) <= now
        ]
        for session_id in expired_terminal:
            self._terminal.pop(session_id, None)

    def cleanup(self, now=None):
        with self._lock:
            self._cleanup_locked(self._now(now))

    def create(self, protocol, session, ttl_seconds=None, now=None):
        if not protocol or "." in protocol:
            raise ValueError("preview session protocol must be a non-empty token without dots")
        current_time = self._now(now)
        with self._lock:
            self._cleanup_locked(current_time)
            if len(self._active) >= self.max_active_sessions:
                oldest_id, oldest = next(iter(self._active.items()))
                self._archive_locked(oldest_id, oldest, "evicted", current_time)

            session_id = f"{self.boot_id}.{protocol}.{uuid.uuid4()}"
            session.update({
                "protocol": protocol,
                "created_at": current_time,
                "expires_at": current_time + (ttl_seconds or self.session_ttl_seconds),
            })
            self._active[session_id] = session
            return session_id

    def _token_classification_locked(self, session_id, expected_protocols):
        parts = str(session_id or "").split(".", 2)
        if len(parts) != 3:
            return "missing"
        token_boot_id, token_protocol, _ = parts
        if token_boot_id != self.boot_id:
            return "restarted"
        if expected_protocols and token_protocol not in expected_protocols:
            return "type_mismatch"
        return "missing"

    def _resolve_locked(self, session_id, expected_protocols=None, account_id=None, now=None):
        current_time = self._now(now)
        self._cleanup_locked(current_time)
        protocols = set(expected_protocols or ())
        session = self._active.get(session_id)
        if session is not None:
            if protocols and session.get("protocol") not in protocols:
                raise PreviewSessionIssue("type_mismatch")
            if account_id is not None and session.get("account_id") != account_id:
                raise PreviewSessionIssue("account_mismatch")
            return session

        terminal = self._terminal.get(session_id)
        if terminal is not None:
            if protocols and terminal.get("protocol") not in protocols:
                raise PreviewSessionIssue("type_mismatch")
            if account_id is not None and terminal.get("account_id") != account_id:
                raise PreviewSessionIssue("account_mismatch")
            raise PreviewSessionIssue(
                terminal["state"],
                receipt=terminal.get("receipt"),
                terminal=terminal,
            )

        state = self._token_classification_locked(session_id, protocols)
        raise PreviewSessionIssue(state)

    def resolve(self, session_id, expected_protocols=None, account_id=None, now=None):
        with self._lock:
            return self._resolve_locked(session_id, expected_protocols, account_id, now)

    @contextmanager
    def consume(
        self,
        session_id,
        expected_protocols=None,
        account_id=None,
        now_provider=None,
    ):
        self._lock.acquire()
        try:
            current_time = now_provider() if now_provider else self._clock()
            session = self._resolve_locked(
                session_id,
                expected_protocols=expected_protocols,
                account_id=account_id,
                now=current_time,
            )
            yield session
            completed_at = now_provider() if now_provider else self._clock()
            self._archive_locked(
                session_id,
                session,
                "consumed",
                completed_at,
                receipt=session.get("receipt"),
            )
        finally:
            self._lock.release()

    def statistics(self, now=None):
        with self._lock:
            self._cleanup_locked(self._now(now))
            terminal_counts = {}
            for terminal in self._terminal.values():
                state = terminal["state"]
                terminal_counts[state] = terminal_counts.get(state, 0) + 1
            return {
                "active": len(self._active),
                "terminal": len(self._terminal),
                "terminal_states": terminal_counts,
            }

    def __getitem__(self, key):
        with self._lock:
            self._cleanup_locked(self._clock())
            if key not in self._active:
                raise KeyError(key)
            return self._active[key]

    def __setitem__(self, key, value):
        with self._lock:
            self._active[key] = value

    def __delitem__(self, key):
        with self._lock:
            if key not in self._active:
                raise KeyError(key)
            del self._active[key]

    def __iter__(self):
        with self._lock:
            self._cleanup_locked(self._clock())
            return iter(tuple(self._active.keys()))

    def __len__(self):
        with self._lock:
            self._cleanup_locked(self._clock())
            return len(self._active)

    def __contains__(self, key):
        with self._lock:
            self._cleanup_locked(self._clock())
            return key in self._active

    def get(self, key, default=None):
        with self._lock:
            self._cleanup_locked(self._clock())
            return self._active.get(key, default)

    def pop(self, key, default=None):
        with self._lock:
            return self._active.pop(key, default)

    def clear(self):
        with self._lock:
            self._active.clear()
            self._terminal.clear()

    def items(self):
        with self._lock:
            self._cleanup_locked(self._clock())
            return tuple(self._active.items())

    def values(self):
        with self._lock:
            self._cleanup_locked(self._clock())
            return tuple(self._active.values())
