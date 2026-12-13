"""Complete, authorized, single-transaction input snapshots for all generators."""
import json
from datetime import datetime, timezone, timedelta

from application_evidence import GovernedEvidence
from pilot_identity import _account, _note
from pilot_materials import _load
from pilot_metrics import METRICS, _timestamp
from zoneinfo import ZoneInfo
from reports.window import resolve_window, parse_date
from reports.facts import material_summary
from material_evidence import evaluate_material_evidence
from report_service import ReportServiceError, _utc_now
from generation_store import digest

NOTE_FIELDS = ('id', 'account_id', 'title', 'publish_date', 'content', 'content_type', 'cover_url',
               'topic', 'hook', *METRICS)


def material(conn, note, cutoff=None, content_id=None):
    params = [note['id']]
    sql = 'SELECT * FROM note_content WHERE note_id=?'
    if content_id is not None:
        sql += ' AND id=?'
        params.append(content_id)
    elif cutoff:
        sql += ' AND imported_at<=?'
        params.append(cutoff)
    row = conn.execute(sql + ' ORDER BY material_version DESC LIMIT 1', params).fetchone()
    snapshot = _load(conn, row)
    if snapshot:
        note.update(content=snapshot['raw_content'], cover_url=snapshot['raw_cover_url'],
                    content_type=snapshot['raw_content_type'], materialContentId=snapshot['id'],
                    materialVersion=snapshot['material_version'], materialEvidence=snapshot['materialEvidence'],
                    material_source_evidence=GovernedEvidence(snapshot))
    else:
        note.update(content='', cover_url='', materialContentId=None, materialVersion=None)
    return note


def restore_notes(conn, subject, frozen):
    notes = []
    for value in frozen:
        _note(conn, subject, value['id'])
        note = dict(value)
        if note.get('materialContentId'):
            material(conn, note, content_id=note['materialContentId'])
        notes.append(note)
    return notes


def snapshot(conn, who, command, subject):
    accounts = [dict(_account(conn, subject, account_id)) for account_id in command['accountIds']]
    names = {a['id']: a['name'] for a in accounts}
    marks = ','.join('?' for _ in accounts)
    rows = conn.execute(f'''SELECT * FROM notes n WHERE n.account_id IN ({marks})
        AND COALESCE(n.is_hidden,0)=0 AND NOT EXISTS(SELECT 1 FROM resource_lifecycle l
        WHERE l.workspace_id=? AND l.entity_type='note' AND l.entity_id=n.id AND l.removed_at IS NOT NULL)
        ORDER BY n.views DESC,n.id DESC''', (*command['accountIds'], who['workspace_id'])).fetchall()
    notes = [{k: dict(r).get(k) for k in NOTE_FIELDS} for r in rows]
    missing = sum(parse_date(n.get('publish_date')) is None for n in notes)
    selected, period, window = resolve_window(notes, command['period'])
    if command['kind'] == 'note':
        selected = [n for n in notes if n['id'] == command['noteId']]
        if not selected:
            raise ReportServiceError('note_not_found', '笔记不存在或已移除', 404)
    cutoff = command.get('asOf')
    if cutoff:
        try:
            parsed = datetime.fromisoformat(cutoff.replace('Z', '+00:00'))
            if parsed.tzinfo is None:
                raise ValueError()
            cutoff = _timestamp(cutoff)
        except ValueError as exc:
            raise ReportServiceError('invalid_as_of', '截至时间必须包含时区') from exc
    period_bounds = [_timestamp(datetime.fromisoformat(period[key]).replace(tzinfo=ZoneInfo('Asia/Shanghai')).isoformat()) for key in ('dateFrom', 'dateTo')]
    sources = []
    for note in selected:
        note['account_name'] = names[note['account_id']]
        material(conn, note, cutoff)
        observations = conn.execute('SELECT * FROM note_metric_observations WHERE note_id=? ORDER BY id', (note['id'],)).fetchall()
        ids = [r['id'] for r in observations]
        state, scope = 'current', 'cumulative'
        if cutoff:
            scope = command.get('metricScope', 'cumulative')
            usable = [r for r in observations if r['source_kind'] != 'legacy'
                      and r['time_confidence'] == 'reliable' and r['metric_scope'] == scope
                      and r['observed_at'] and r['observed_at'] <= cutoff and r['imported_at'] <= cutoff
                      and (scope != 'period' or (r['period_start'] == period_bounds[0] and r['period_end'] == period_bounds[1]))]
            chosen = max(usable, key=lambda r: (r['observed_at'], r['id'])) if usable else None
            note.update({k: chosen[k] if chosen else None for k in METRICS})
            ids, state = ([chosen['id']], 'available') if chosen else ([], 'missing')
        sources.append(dict(noteId=note['id'], observationIds=ids, status=state, metricScope=scope,
                            legacyUnknown=any(r['source_kind'] == 'legacy' for r in observations),
                            materialContentId=note['materialContentId'], materialVersion=note['materialVersion']))
    recent_stats = {}
    if command['kind'] == 'note' and not cutoff:
        dates = [parse_date(n['publish_date']) for n in notes if parse_date(n['publish_date'])]
        if dates:
            end = max(dates)
            start = end - timedelta(days=27)
            recent = [n for n in notes if parse_date(n['publish_date']) and start <= parse_date(n['publish_date']) <= end]
            recent_stats = dict(weeks=4, start_date=str(start), end_date=str(end), date_anchor=str(end), note_count=len(recent))
            for key in ('likes', 'saves', 'comments', 'views', 'cover_click_rate', 'new_followers'):
                values = [n[key] for n in recent if n.get(key) is not None]
                recent_stats['avg_'+key] = round(sum(values)/len(values), 1) if values else None
            recent_stats['top3'] = [{k: n.get(k) for k in ('title','likes','saves','comments')} for n in sorted(recent, key=lambda n: (n.get('likes') or 0)+2*(n.get('saves') or 0), reverse=True)[:3]]
    summary = material_summary(selected)
    # Digest excludes wall-clock read time, but includes every input value and immutable version.
    clean = [{k: v for k, v in n.items() if k != 'material_source_evidence'} for n in selected]
    weekly = [dict(r) for r in conn.execute(f'SELECT * FROM account_weekly WHERE account_id IN ({marks}) ORDER BY week_date DESC,id DESC', command['accountIds'])]
    weekly = [r for r in weekly if period['dateFrom'] <= str(r['week_date'])[:10] <= period['dateTo']]
    if cutoff:
        weekly = []  # No historical observation contract for mutable account-week rows.
    frozen = dict(notes=clean, accounts=[dict(id=a['id'], name=a['name']) for a in accounts],
                  period=period, window=window, materialSummary=summary, sources=sources,
                  missingPublishDateCount=missing, weekly=weekly, recentStats=recent_stats, asOf=cutoff)
    preflight = dict(digest=digest(frozen), noteCount=len(selected), materialSummary=summary,
                     missingPublishDateCount=missing, period=period, window=window,
                     aiAllowed=bool(selected), limited=summary['reliableBody'] < len(selected)
                     or summary['reliableCover'] < len(selected))
    capabilities = [evaluate_material_evidence(n)['allowedCapabilities'] for n in selected]
    preview_capabilities = {key: sum(bool(c.get(key)) for c in capabilities) for key in {key for c in capabilities for key in c}}
    preflight.update(capabilityCounts=preview_capabilities, aiMaxNotes=min(len(selected), 40), aiMaxCharacters=60000)
    preflight['aiAllowed'] = any(str(n.get('title') or '').strip() or any(n.get(k) is not None for k in METRICS)
                                 or evaluate_material_evidence(n)['hasEffectiveBody'] for n in selected)
    frozen['readAt'] = _utc_now()
    return frozen, selected, preflight
