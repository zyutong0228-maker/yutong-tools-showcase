"""Versioned metric history for marked synthetic databases only; no app routes."""

from datetime import datetime, timezone
import hashlib
import json
import math

from pilot_identity import _note, _transaction, application_connection, source_kind

METRICS = ('impressions', 'views', 'cover_click_rate', 'likes', 'comments', 'saves',
           'new_followers', 'shares', 'avg_view_duration', 'danmaku', 'private_messages')
COUNTS = set(METRICS) - {'cover_click_rate', 'avg_view_duration'}


class ObservationConflict(ValueError):
    """A source key already belongs to a different immutable payload."""


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError('时间必须是带时区的 ISO 字符串')
    parsed = datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
    if parsed.tzinfo is None:
        raise ValueError('时间必须带时区')
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('来源键不能为空')
    return value


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False)


def _require_v4(conn):
    if conn.execute('PRAGMA user_version').fetchone()[0] not in ((9, 10) if application_connection(conn) else (4, 5, 6)):
        raise ValueError('请先完成合成库 v4 迁移')


def _scope(scope, start, end, observed=None):
    if scope not in {'cumulative', 'period', 'unknown'}:
        raise ValueError('未知统计范围')
    if scope == 'period':
        start, end = _timestamp(start), _timestamp(end)
        if start > end or (observed is not None and end > observed):
            raise ValueError('周期起止或采集时间不一致')
    elif start is not None or end is not None:
        raise ValueError('非周期指标不能携带周期')
    return start, end


def _insert(conn, payload):
    digest = hashlib.sha256(_json(payload).encode()).hexdigest()
    old = conn.execute('''SELECT * FROM note_metric_observations
        WHERE workspace_id=? AND source_kind=? AND source_record_key=?''',
        (payload['workspace_id'], payload['source_kind'], payload['source_record_key'])).fetchone()
    if old is not None:
        if old['payload_sha256'] != digest:
            raise ObservationConflict('相同来源键的内容发生变化')
        return dict(old)
    row = dict(payload, payload_sha256=digest, imported_at=_utc_now())
    columns = ','.join(row)
    cursor = conn.execute(f'INSERT INTO note_metric_observations ({columns}) VALUES ({",".join("?" for _ in row)})',
                          tuple(row.values()))
    return dict(conn.execute('SELECT * FROM note_metric_observations WHERE id=?', (cursor.lastrowid,)).fetchone())


def record_observation(path, subject, note_id, *, source_record_key, metrics, units_version,
                       observed_at=None, time_confidence='unknown', metric_scope='unknown',
                       period_start=None, period_end=None, source_batch_id=None):
    with _transaction(path, subject, write=True) as conn:
        return _record_observation(conn, subject, note_id, source_record_key=source_record_key,
            metrics=metrics, units_version=units_version, observed_at=observed_at,
            time_confidence=time_confidence, metric_scope=metric_scope,
            period_start=period_start, period_end=period_end, source_batch_id=source_batch_id)


def _record_observation(conn, subject, note_id, *, source_record_key, metrics, units_version,
                       observed_at=None, time_confidence='unknown', metric_scope='unknown',
                       period_start=None, period_end=None, source_batch_id=None, application_kind=None):
    _require_v4(conn)
    if application_kind is not None and (not application_connection(conn) or application_kind not in {'import','manual'}):
        raise ValueError('Invalid application observation source')
    note = _note(conn, subject, note_id)
    _text(source_record_key)
    if source_batch_id is not None:
        _text(source_batch_id)
    values = _observation_values(metrics=metrics, units_version=units_version,
        observed_at=observed_at, time_confidence=time_confidence, metric_scope=metric_scope,
        period_start=period_start, period_end=period_end)
    return _insert(conn, dict(workspace_id=note['workspace_id'], account_id=note['account_id'],
        note_id=note['id'], source_kind=application_kind or source_kind(conn), source_batch_id=source_batch_id,
        source_record_key=source_record_key, contract_version=1, **values))


def _observation_values(*, metrics, units_version, observed_at=None, time_confidence='unknown',
                        metric_scope='unknown', period_start=None, period_end=None):
    if units_version not in {'fraction-v1', 'percent-v1'}:
        raise ValueError('必须明确声明指标单位版本')
    if not isinstance(metrics, dict) or set(metrics) - set(METRICS):
        raise ValueError('未知指标字段')
    values = {key: metrics.get(key) for key in METRICS}
    for key, value in values.items():
        if value is None:
            continue
        if type(value) not in (int, float) or (type(value) is float and not math.isfinite(value)):
            raise ValueError('指标必须为有限数值或空值')
        if type(value) is int and not -(2**63) <= value < 2**63:
            raise ValueError('整数超出 SQLite 范围')
        if key in COUNTS and type(value) is not int:
            raise ValueError('计数必须为整数')
        if key != 'new_followers' and value < 0:
            raise ValueError('该指标不能为负数')
    rate = values['cover_click_rate']
    if rate is not None:
        if rate > (100 if units_version == 'percent-v1' else 1):
            raise ValueError('比率超出单位范围')
        values['cover_click_rate'] = rate / 100 if units_version == 'percent-v1' else rate
    observed = _timestamp(observed_at) if observed_at is not None else None
    if time_confidence not in {'reliable', 'unknown'} or (time_confidence == 'reliable' and observed is None):
        raise ValueError('可靠时间必须有采集时刻')
    start, end = _scope(metric_scope, period_start, period_end, observed)
    if metric_scope == 'period' and observed is None:
        raise ValueError('周期指标必须有采集时刻')
    return dict(observed_at=observed, time_confidence=time_confidence,
        metric_scope=metric_scope, period_start=start, period_end=end, legacy_record_date=None,
        raw_metrics_json=_json({'metrics': metrics, 'units_version': units_version}),
        units_version='fraction-v1', **values)


def capture_legacy(path, subject, note_id):
    """Freeze exactly one original projection; repeat runs never reinterpret later edits."""
    with _transaction(path, subject, write=True) as conn:
        _require_v4(conn)
        note = _note(conn, subject, note_id)
        key = f'note:{note["id"]}'
        old = conn.execute('''SELECT * FROM note_metric_observations
            WHERE workspace_id=? AND source_kind='legacy' AND source_record_key=?''',
            (note['workspace_id'], key)).fetchone()
        if old is not None:
            return dict(old)
        values = {key: note[key] for key in METRICS}
        return _insert(conn, dict(
            workspace_id=note['workspace_id'], account_id=note['account_id'], note_id=note['id'],
            source_kind='legacy', source_batch_id=None, source_record_key=key, contract_version=1,
            observed_at=None, time_confidence='unknown', metric_scope='unknown',
            period_start=None, period_end=None, legacy_record_date=note['record_date'],
            raw_metrics_json=_json({'metrics': values, 'units_version': 'legacy-notes-v1'}),
            units_version='legacy-notes-v1', **values,
        ))


def read_history(path, subject, note_id):
    with _transaction(path, subject) as conn:
        _require_v4(conn)
        note = _note(conn, subject, note_id)
        result = {'contract_version': 1, 'reliable': [], 'unknown': [], 'legacy': []}
        for row in conn.execute('''SELECT * FROM note_metric_observations
                WHERE workspace_id=? AND note_id=? ORDER BY observed_at, id''', (note['workspace_id'], note_id)):
            group = ('legacy' if row['source_kind'] == 'legacy' else
                     'reliable' if row['time_confidence'] == 'reliable' and row['metric_scope'] != 'unknown' else 'unknown')
            result[group].append(dict(row))
        return result


def read_as_of(path, subject, note_id, *, as_of, metric_scope, period_start=None, period_end=None):
    cutoff = _timestamp(as_of)
    if metric_scope not in {'cumulative', 'period'}:
        raise ValueError('截至读取必须指定可比范围')
    start, end = _scope(metric_scope, period_start, period_end)
    with _transaction(path, subject) as conn:
        _require_v4(conn)
        note = _note(conn, subject, note_id)
        row = conn.execute('''SELECT * FROM note_metric_observations
            WHERE workspace_id=? AND note_id=? AND source_kind!='legacy'
              AND time_confidence='reliable' AND metric_scope=?
              AND period_start IS ? AND period_end IS ? AND observed_at<=? AND imported_at<=?
            ORDER BY observed_at DESC, id DESC LIMIT 1''',
            (note['workspace_id'], note_id, metric_scope, start, end, cutoff, cutoff)).fetchone()
        return {'contract_version': 1, 'status': 'available' if row else 'missing',
                'observation': dict(row) if row else None}
