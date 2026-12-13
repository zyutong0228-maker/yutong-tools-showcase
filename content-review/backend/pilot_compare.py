"""Read-only comparisons of explicitly marked synthetic v6 databases; no app entrypoint.

The test harness owns fixture creation and both import paths. This module never
imports database or opens its default connection. Exceptions match exact typed
values, entity and field; a new difference always starts unexplained.
"""
from contextlib import closing
import hashlib
import json

from db_inventory import inventory_database
import pilot_identity as identity
import pilot_materials as materials
from pilot_metrics import METRICS
from pilot_schema import PILOT_MANIFEST, PILOT_MIGRATIONS, synthetic_connection

CONTRACT_VERSION = 'synthetic-compare-v1'
MISSING = object()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def typed(value):
    if value is MISSING:
        return {'type': 'missing'}
    return {'type': type(value).__name__, 'value': value}


def inventory(path):
    # Guard before inventory (which also supports non-synthetic administration).
    with closing(synthetic_connection(path)):
        pass
    return inventory_database(path, migrations=PILOT_MIGRATIONS, manifest_path=PILOT_MANIFEST)


def read_view(path, subject, account_ids, *, reconstruct=False, note_keys=None):
    """Read all rows, including hidden/undated; no LIMIT and no positional matching.

    note_keys is a fixture-owned internal-id -> stable source identity mapping.
    Unmapped rows remain visible under their original id, never silently dropped.
    Metrics are replayed in write order using only explicitly provided fields.
    Non-metric identity/display fields still live in notes in the v6 model.
    """
    if not isinstance(subject, str) or not subject.strip():
        raise identity.ResourceNotFound('资源不存在或无权访问')
    if not account_ids or any(type(a) is not int for a in account_ids) or len(set(account_ids)) != len(account_ids):
        raise ValueError('必须明确指定不重复的合成账号范围')
    note_keys = note_keys or {}
    before = inventory(path)
    rows, provenance, metadata = {}, {}, {}
    with closing(synthetic_connection(path)) as conn:
        conn.execute('PRAGMA query_only=ON')
        conn.execute('BEGIN')
        if conn.execute('PRAGMA user_version').fetchone()[0] != 6:
            raise ValueError('对照仅支持冻结的合成 v6')
        accounts = {a: dict(identity._account(conn, subject, a)) for a in account_ids}
        for account_id, account in accounts.items():
            for row in conn.execute('SELECT * FROM notes WHERE account_id=? ORDER BY id', (account_id,)):
                note = dict(row)
                note_id = note['id']
                key = f"{account['workspace_id']}/{account_id}/{note_keys.get(note_id, note_id)}"
                if key in rows:
                    raise ValueError('合成源身份映射存在歧义')
                # Only generated id/time leave the business area. Their raw values
                # remain in metadata. No business column is ignored.
                metadata[key] = {k: note.pop(k) for k in ('id', 'record_date')}
                note.update(workspace_id=account['workspace_id'])
                if reconstruct:
                    history = [dict(r) for r in conn.execute(
                        'SELECT * FROM note_metric_observations WHERE note_id=? ORDER BY id', (note_id,))]
                    current = {k: None for k in METRICS}
                    for observation in history:
                        raw = json.loads(observation['raw_metrics_json'])['metrics']
                        for field in raw:
                            current[field] = observation[field]
                    note.update(current)
                    content = materials._load(conn, conn.execute(
                        'SELECT * FROM note_content WHERE note_id=? ORDER BY material_version DESC LIMIT 1',
                        (note_id,)).fetchone())
                    if content:
                        provided_material = json.loads(content['raw_source_json'])['input']
                        for field, column in [('raw_content', 'content'), ('raw_cover_url', 'cover_url'),
                                              ('raw_content_type', 'content_type')]:
                            if field in provided_material:
                                note[column] = content[field]
                    ident = conn.execute('SELECT * FROM note_identities WHERE note_id=?', (note_id,)).fetchone()
                    provenance[key] = dict(identity=dict(ident) if ident else None,
                        observations=history, material=content,
                        metric_coverage='captured' if history else 'missing',
                        material_coverage='captured' if content else 'legacy_projection_only')
                rows[key] = note
        conn.rollback()
    after = inventory(path)
    if before != after:
        raise ValueError('对照期间合成快照发生变化，结果无效')
    return dict(rows=rows, provenance=provenance, metadata=metadata,
                inventory=before, accounts=accounts)


def differences(case_id, old, new, *, entity='view', field=''):
    """Recursive exact comparison: retain whitespace, list order and NULL/zero.

    SQLite integer/REAL same-value normalization is allowed, with raw types
    retained in the original views and each actual difference.
    """
    if isinstance(old, dict) and isinstance(new, dict):
        result = []
        for key in sorted(old.keys() | new.keys()):
            path = field + '/' + str(key).replace('~', '~0').replace('/', '~1')
            result.extend(differences(case_id, old.get(key, MISSING), new.get(key, MISSING),
                                      entity=entity, field=path))
        return result
    if isinstance(old, list) and isinstance(new, list):
        result = []
        for index in range(max(len(old), len(new))):
            result.extend(differences(case_id, old[index] if index < len(old) else MISSING,
                                      new[index] if index < len(new) else MISSING,
                                      entity=entity, field=field + '/' + str(index)))
        return result
    numeric = type(old) in (int, float) and type(new) in (int, float)
    if (numeric or type(old) is type(new)) and old == new:
        return []
    return [dict(case_id=case_id, entity=entity, field=field, old=typed(old), new=typed(new),
                 approval_status='unexplained', reason='', condition='')]


def classify(items, exceptions=()):
    """No wildcard exceptions, no stale approval, no automatic pending acceptance."""
    result, used = [], set()
    for item in items:
        matches = [(i, e) for i, e in enumerate(exceptions) if all(
            item[k] == e[k] for k in ('case_id', 'entity', 'field', 'old', 'new'))]
        if len(matches) > 1:
            raise ValueError('重复的差异处置')
        entry = dict(item)
        if matches:
            index, exception = matches[0]
            if exception['approval_status'] not in {'accepted_synthetic', 'pending_product', 'defect'}:
                raise ValueError('无效处置')
            if not exception['reason'] or not exception['condition']:
                raise ValueError('处置必须说明原因及适用条件')
            entry.update({k: exception[k] for k in ('approval_status', 'reason', 'condition')})
            used.add(index)
        result.append(entry)
    if len(used) != len(exceptions):
        raise ValueError('差异例外已过期或不匹配，须重新审阅')
    return result


def build_report(seed, cases, exceptions=()):
    if not cases or len({c['case_id'] for c in cases}) != len(cases):
        raise ValueError('对照场景不可为空或重复')
    findings = classify([d for c in cases for d in differences(c['case_id'], c['old'], c['new'])], exceptions)
    stats = {state: sum(d['approval_status'] == state for d in findings)
             for state in ('unexplained', 'defect', 'pending_product', 'accepted_synthetic')}
    complete = not stats['unexplained'] and not stats['defect']
    return dict(format_version=1, contract_version=CONTRACT_VERSION, fixture_seed=seed,
        comparison_policy=dict(alignment='workspace/account/stable-source-or-original-id',
            numbers='same-value integer/REAL only; raw types retained', text='exact, including JSON whitespace',
            current='provided-field replay by observation id; never sum cumulative snapshots',
            history='separate reliable cutoff and exact period; unknown/legacy not backfilled'),
        cases=cases, differences=findings, statistics=stats,
        pending_approval=[d for d in findings if d['approval_status'] == 'pending_product'],
        tool_cases_complete=complete, phase36_complete=complete and not stats['pending_product'])


def chinese_summary(report):
    stats = report['statistics']
    return ('3.6 合成读写对照：' + str(len(report['cases'])) + ' 个场景；'
            + '、'.join(f'{label} {stats[key]}' for key, label in [
                ('unexplained', '未解释'), ('defect', '缺陷'),
                ('accepted_synthetic', '合成已批准'), ('pending_product', '待产品确认')])
            + '。' + ('工具/用例完成。' if report['tool_cases_complete'] else '验收未通过。')
            + ('3.6 整项未收官。' if not report['phase36_complete'] else '仅合成范围验收通过。'))
