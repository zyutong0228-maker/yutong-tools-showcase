"""Durable imports for explicitly marked synthetic databases; never mounted in main.

All public operations require an authenticated subject supplied by the caller.
Parsing is pure. A single transaction owns matching, writes and the final receipt.
"""
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import math
import sqlite3
import uuid
from zipfile import BadZipFile

import database
from data_contract import is_missing, json_safe_raw_value, parse_publish_date
import pilot_identity as identity
import pilot_materials as materials
import pilot_metrics as metrics

PARSER_VERSION = 'synthetic-import-v2'
ACTIONS = ('insert', 'update', 'skip', 'review', 'error')
FIELDS = {'title', 'publish_date', 'publish_at', 'content_type'}


class ImportIssue(ValueError):
    def __init__(self, code, status=400):
        self.code, self.status = code, status
        super().__init__(code)  # Never include source text, SQL, tokens or exception messages.


def _json(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def _insert(conn, table, values):
    return conn.execute(f'INSERT INTO {table} ({",".join(values)}) VALUES ({",".join("?" for _ in values)})',
                        tuple(values.values())).lastrowid


@contextmanager
def _transaction(path, subject, write=False):
    try:
        with identity._transaction(path, subject, write=write) as conn:
            if conn.execute('PRAGMA user_version').fetchone()[0] not in ((9, 10) if identity.application_connection(conn) else (6,)):
                raise ImportIssue('unsupported_schema')
            yield conn
    except sqlite3.OperationalError as exc:
        raise ImportIssue('retryable', 503) from exc
    except sqlite3.IntegrityError as exc:
        raise ImportIssue('conflict', 409) from exc
    except (materials.MaterialConflict, materials.MaterialIntegrityError, metrics.ObservationConflict) as exc:
        raise ImportIssue('conflict', 409) from exc


def _actor(conn, subject, account_id):
    if type(account_id) is not int or account_id < 1:
        raise ImportIssue('invalid_request')
    account = identity._account(conn, subject, account_id)
    user = conn.execute('SELECT id FROM users WHERE external_subject=?', (subject,)).fetchone()
    return account['workspace_id'], user['id']


def _number(raw, key):
    if is_missing(raw):
        return None
    if isinstance(raw, bool):
        raise ValueError('numeric_type')
    value = str(raw).strip().replace(',', '').replace('，', '')
    percent = value.endswith(('%', '％'))
    multiplier = Decimal('0.01') if percent else Decimal(10000) if value.endswith('万') else Decimal(1)
    if percent or value.endswith('万'):
        value = value[:-1]
    number = Decimal(value) * multiplier
    if not number.is_finite() or (percent and key != 'cover_click_rate'):
        raise ValueError('numeric_type')
    if key in metrics.COUNTS:
        if number != number.to_integral_value():
            raise ValueError('integer_required')
        if not -(2**63) <= number < 2**63:
            raise ValueError('integer_range')
        return int(number)
    return float(number)


def _record(fields, raw, source_row):
    return dict(fields=fields, identity={}, observation=None, material=None,
                raw_input=raw, source_row=source_row, errors=[], review=False)


def _import_date(value):
    result = parse_publish_date(value)
    if result.state == 'review':
        # Validate month/day against a leap year, but never persist an inferred
        # year. The shared parser otherwise treats even 13-40 as year review.
        checked = parse_publish_date(value, anchor_date=datetime(2000, 12, 31))
        if checked.state == 'invalid':
            return checked
    return result


def _parse_excel(source):
    import pandas as pd
    frame = pd.read_excel(io.BytesIO(source), header=None)
    header = next((i for i in range(min(5, len(frame)))
                   if {'笔记标题', '标题'} & {str(v).strip() for v in frame.iloc[i]}), None)
    if header is None:
        return []
    frame = pd.read_excel(io.BytesIO(source), header=header)
    aliases = {
        '阅读数': '观看量', 'views': '观看量',
        '点赞数': '点赞', 'likes': '点赞', '收藏数': '收藏', 'saves': '收藏',
        '评论数': '评论', 'comments': '评论', '曝光数': '曝光', 'impressions': '曝光',
        '内容类型': '体裁', 'content_type': '体裁', '标题': '笔记标题',
        'publish_date': '发布日期',
    }
    frame.columns = [aliases.get(str(v).strip(), str(v).strip()) for v in frame.columns]
    if frame.columns.duplicated().any():
        raise ImportIssue('duplicate_columns')
    columns = {'impressions': '曝光', 'views': '观看量' if '观看量' in frame else '阅读量',
               'likes': '点赞', 'comments': '评论', 'saves': '收藏', 'new_followers': '涨粉',
               'shares': '分享', 'avg_view_duration': '人均观看时长', 'danmaku': '弹幕',
               'private_messages': '私信', 'cover_click_rate': '封面点击率'}
    result = []
    for index, row in frame.iterrows():
        title = '' if is_missing(row.get('笔记标题')) else str(row['笔记标题']).strip()
        fields = {'title': title}
        record = _record(fields, {k: json_safe_raw_value(v) for k, v in row.items()}, int(index)+header+2)
        date_column = database._find_publish_date_field(row)
        if date_column:
            date = _import_date(row[date_column])
            if date.state == 'valid':
                fields['publish_date'] = date.value
                publish_at = database._parse_xhs_publish_at(row[date_column])
                if publish_at:
                    fields['publish_at'] = publish_at
            if date.state == 'invalid': record['errors'].append('invalid_date')
        if '体裁' in row:
            fields['content_type'] = None if is_missing(row['体裁']) else str(row['体裁'])
        if '链接' in row and not is_missing(row['链接']):
            record['identity']['url'] = str(row['链接'])
        values = {}
        for key, column in columns.items():
            if column not in row: continue
            try:
                values[key] = _number(row[column], key)
            except (ValueError, InvalidOperation, OverflowError):
                record['errors'].append('invalid_'+key)
        if values:
            record['observation'] = dict(metrics=values, units_version='fraction-v1')
        result.append(record)
    return result


def _parse_text(source):
    if not source.strip():
        return []
    result = []
    entries = database._split_text_import_blocks(source)
    original_lines = source.splitlines(keepends=True)
    for index, entry in enumerate(entries):
        parsed = database._parse_text_import_block(entry['block'], entry['row_number'], entry['structural_errors'])
        note = parsed['note']
        fields = {'title': parsed['title']}
        if parsed['publish_date']: fields['publish_date'] = parsed['publish_date']
        if parsed['publish_at']: fields['publish_at'] = parsed['publish_at']
        if 'content_type' in note: fields['content_type'] = note['content_type']
        start = entry['row_number']-1 if index else 0
        end = entries[index+1]['row_number']-1 if index+1<len(entries) else len(original_lines)
        # The legacy parser normalizes line endings and trims values. Keep exact source
        # slices separately so the whole input can be recovered, including CRLF and spaces.
        record = _record(fields, ''.join(original_lines[start:end]), entry['row_number'])
        record['errors'] = ['invalid_text_field'] if parsed['field_errors'] else []
        if _import_date(note.get('publish_date')).state == 'invalid':
            record['errors'].append('invalid_date')
        if note.get('url'): record['identity']['url'] = note['url']
        values = {}
        for key in ('likes', 'comments', 'saves'):
            if key in note:
                try: values[key] = _number(note[key], key)
                except (ValueError, InvalidOperation, OverflowError): record['errors'].append('invalid_'+key)
        if values: record['observation'] = dict(metrics=values, units_version='fraction-v1')
        if 'content' in note or 'cover' in note or 'extra_images' in note:
            material = {}
            if 'content' in note: material['raw_content'] = note['content']
            if 'content_type' in note: material['raw_content_type'] = note['content_type']
            # Preserve duplicate URLs and declared positions; declarations do not prove roles.
            urls = ([note['cover']] if note.get('cover') else []) + list(v for _, v in sorted(note.get('extra_images', {}).items()))
            if urls: material['raw_cover_url'] = '|'.join(urls)
            sections, reasons = materials._sections(material.get('raw_content'))
            assets = materials._legacy_assets({'raw_cover_url':None, **material}, sections, reasons)
            converted = [dict(position=a['position'], page_index=a['page_index'], image_url=a['image_url'],
                is_cover=bool(a['is_cover']), is_body_image=bool(a['is_body_image']),
                role_source=a['role_source'], role_confirmed=False, ocr_status=a['ocr_status'],
                ocr_raw_text=a['ocr_raw_text'], evidence=json.loads(a['source_evidence_json'])) for a in assets]
            if converted or 'cover' in note or 'extra_images' in note:
                material['assets'] = converted
            record['material'] = material
        result.append(record)
    return result


def _validate(record, subject):
    if set(record) != {'fields','identity','observation','material','raw_input','source_row','errors','review'}:
        raise ValueError('record_shape')
    fields = record['fields']
    if not isinstance(fields, dict) or set(fields)-FIELDS or not isinstance(fields.get('title'), str) or not fields['title'].strip():
        raise ValueError('invalid_fields')
    if any(v is not None and not isinstance(v, str) for v in fields.values()):
        raise ValueError('invalid_fields')
    if fields.get('publish_date'):
        parsed_date = parse_publish_date(fields['publish_date'])
        if parsed_date.state != 'valid' or parsed_date.value != fields['publish_date']:
            raise ValueError('invalid_date')
    if set(record['identity'])-{'platform_note_id','url'}:
        raise ValueError('invalid_identity')
    if record['observation'] is not None:
        metrics._observation_values(**record['observation'])
    if record['material'] is not None:
        materials._derive(record['material'], 'synthetic', subject, _now())
    _json(record)


def _match(conn, subject, account_id, record):
    fields = record['fields']
    result = identity._match_note(conn, subject, account_id, title=fields.get('title'),
        publish_date=fields.get('publish_date'), **record['identity'])
    if len(result['note_ids']) == 1 and conn.execute(
            "SELECT 1 FROM migration_review_items WHERE entity_id=? AND resolution_status='pending'",
            (result['note_ids'][0],)).fetchone():
        return {'status':'review', 'note_ids':result['note_ids']}
    # Undated legacy inputs must not insert a duplicate next to a same-title note.
    if result['status'] == 'unmatched' and not fields.get('publish_date'):
        candidates = conn.execute('SELECT id FROM notes WHERE account_id=? AND title=?',
                                  (account_id, fields['title'])).fetchall()
        if candidates:
            return {'status': 'review', 'note_ids': [r['id'] for r in candidates]}
    return result


def _target(conn, subject, note_id):
    note = dict(identity._note(conn, subject, note_id))
    # _note adds workspace_id; keep the full legacy row in the fingerprint.
    ident = conn.execute('SELECT * FROM note_identities WHERE note_id=?', (note_id,)).fetchone()
    reviews = [dict(r) for r in conn.execute('SELECT * FROM migration_review_items WHERE entity_id=? ORDER BY id', (note_id,))]
    observation = conn.execute('SELECT MAX(id) FROM note_metric_observations WHERE note_id=?', (note_id,)).fetchone()[0]
    version = conn.execute('SELECT COALESCE(MAX(material_version),0) FROM note_content WHERE note_id=?', (note_id,)).fetchone()[0]
    return note, version, _digest(dict(version=1, note=note, identity=dict(ident) if ident else None,
                                      reviews=reviews, observation=observation, material_version=version))


def _write_plan(conn, subject, record, target, overwrite):
    if target is None:
        write = {key: record[key] for key in ('fields','identity','observation','material')}
        if write['material'] is not None and not any(write['material'].values()):
            write['material'] = None
        return write
    note = dict(identity._note(conn, subject, target))
    fields = {k:v for k,v in record['fields'].items()
              if v != note[k] and (overwrite or note[k] in (None,''))}
    observation = record['observation']
    if observation:
        normalized = metrics._observation_values(**observation)
        # Preserve omitted fields. An explicit null may clear only with overwrite.
        accepted = {k:v for k,v in observation['metrics'].items() if overwrite or note[k] is None}
        latest = conn.execute('SELECT * FROM note_metric_observations WHERE note_id=? ORDER BY id DESC LIMIT 1', (target,)).fetchone()
        context = ('observed_at','time_confidence','metric_scope','period_start','period_end')
        changed = any(normalized[k] != note[k] for k in accepted)
        new_context = latest is None or any(normalized[k] != latest[k] for k in context)
        observation = dict(observation, metrics=accepted) if accepted and (changed or new_context) else None
    material = record['material']
    if material is not None:
        latest = conn.execute('SELECT * FROM note_content WHERE note_id=? ORDER BY material_version DESC LIMIT 1', (target,)).fetchone()
        if latest:
            materials._load(conn, latest)
            old = json.loads(latest['raw_source_json'])['input']
            # Omitted raw fields and image groups inherit the previous snapshot.
            combined = dict(old, **material)
            if not overwrite or combined == old: material = None
            else: material = combined
        elif not overwrite and (note['content'] or note['cover_url']):
            material = None
        elif material:
            material = dict(material)
            for key, column in [('raw_content','content'),('raw_cover_url','cover_url'),('raw_content_type','content_type')]:
                if key not in material: material[key] = note[column]
        if material is not None and 'content_type' in fields:
            material = dict(material, raw_content_type=fields['content_type'])
    return dict(fields=fields, identity=record['identity'], observation=observation, material=material)


def _plan(conn, subject, account_id, record, overwrite):
    diagnostics = {'reason_code': None}
    try:
        _validate(record, subject)
    except (TypeError, ValueError, KeyError, OverflowError):
        return 'error', None, None, None, {}, {'reason_code':'invalid_record'}
    if record['errors']:
        return 'error', None, None, None, {}, {'reason_code':record['errors'][0]}
    match = _match(conn, subject, account_id, record)
    ids = match['note_ids']
    target = ids[0] if len(ids)==1 else None
    if record['review'] or match['status']=='review':
        return 'review', target, None, None, {}, {'reason_code':'identity_or_date_review'}
    write = _write_plan(conn, subject, record, target, overwrite)
    if target is None:
        return 'insert', None, None, 0, write, diagnostics
    if not write['fields'] and write['observation'] is None and write['material'] is None:
        return 'skip', target, None, None, write, {'reason_code':'no_effective_change'}
    _, version, fingerprint = _target(conn, subject, target)
    return 'update', target, fingerprint, version, write, diagnostics


def _batch_digest(batch, items):
    return _digest({'batch': {k:v for k,v in batch.items() if k!='preview_sha256'}, 'items': items})


def preview_import(path, subject, account_id, *, mode, source, overwrite=False):
    # Authorize before spending resources on a parser. Recheck inside the write transaction.
    with _transaction(path, subject) as conn:
        _actor(conn, subject, account_id)
    if mode not in ('excel','text') or type(overwrite) is not bool:
        raise ImportIssue('invalid_request')
    if (mode=='excel' and not isinstance(source, bytes)) or (mode=='text' and not isinstance(source, str)):
        raise ImportIssue('invalid_request')
    try:
        records = _parse_excel(source) if mode=='excel' else _parse_text(source)
    except ImportIssue:
        raise
    except (ValueError, TypeError, KeyError, OSError, BadZipFile, EOFError) as exc:
        raise ImportIssue('invalid_source') from exc
    source_digest = hashlib.sha256(source if isinstance(source, bytes) else source.encode()).hexdigest()
    return _save_preview(path, subject, account_id, mode, source_digest, records, overwrite)


def _save_preview(path, subject, account_id, mode, source_digest, records, overwrite=False):
    """Internal trusted adapter seam, also used with synthetic OCR evidence in tests."""
    if not records: raise ImportIssue('empty_batch')
    with _transaction(path, subject, write=True) as conn:
        workspace, user = _actor(conn, subject, account_id)
        created = _now()
        expires = (datetime.fromisoformat(created)+timedelta(hours=24)).isoformat(timespec='microseconds')
        batch = dict(batch_id=str(uuid.uuid4()), workspace_id=workspace, account_id=account_id, created_by=user,
            mode=mode, contract_version=1, parser_version=('application-import-v1' if identity.application_connection(conn) else PARSER_VERSION), source_sha256=source_digest,
            overwrite=int(overwrite), item_count=len(records), created_at=created, expires_at=expires)
        items = []
        identities = Counter()
        keys = []
        for index, record in enumerate(records, 1):
            action, target, fingerprint, version, write, diagnostics = _plan(conn, subject, account_id, record, overwrite)
            item = dict(batch_id=batch['batch_id'], workspace_id=workspace, account_id=account_id, item_no=index,
                source_row=record['source_row'], planned_action=action, matched_note_id=target,
                expected_target_sha256=fingerprint, expected_material_version=version,
                normalized_json=_json({'input':_safe_error_input(record) if action=='error' else record,'write':write}),
                diagnostics_json=_json(diagnostics))
            items.append(item)
            row_keys = []
            if action in ('insert','update'):
                pid, _ = identity.parse_identity(**record['identity'])
                if target:
                    row_keys.append(('target',target))
                else:
                    if pid: row_keys.append(('identity',pid))
                    row_keys.append(('title_date',database.normalize_note_title(record['fields']['title']),record['fields'].get('publish_date')))
                identities.update(row_keys)
            keys.append(row_keys)
        for item, row_keys in zip(items, keys):
            if any(identities[key]>1 for key in row_keys):
                item.update(planned_action='review', expected_target_sha256=None, expected_material_version=None,
                            diagnostics_json=_json({'reason_code':'duplicate_batch_target'}))
        batch['preview_sha256'] = _batch_digest(batch, items)
        _insert(conn, 'import_batches', batch)
        for item in items: _insert(conn, 'import_items', item)
        return {'batch':batch,'items':items}


def _safe_error_input(value):
    """Retain non-finite invalid input as text, never as JSON NaN/Infinity or zero."""
    if isinstance(value, dict):
        return {k:_safe_error_input(v) for k,v in value.items()}
    if isinstance(value, list):
        return [_safe_error_input(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def _load(conn, subject, account_id, batch_id):
    workspace, user = _actor(conn, subject, account_id)
    row = conn.execute('SELECT * FROM import_batches WHERE batch_id=? AND account_id=? AND workspace_id=? AND created_by=?',
                       (batch_id,account_id,workspace,user)).fetchone()
    if row is None: raise identity.ResourceNotFound('资源不存在或无权访问')
    batch = dict(row)
    items = [dict(r) for r in conn.execute('SELECT * FROM import_items WHERE batch_id=? ORDER BY item_no', (batch_id,))]
    if (len(items)!=batch['item_count'] or [i['item_no'] for i in items]!=list(range(1,len(items)+1))
            or _batch_digest(batch,items)!=batch['preview_sha256']):
        raise ImportIssue('preview_integrity',409)
    return batch, items


def _receipt(conn, batch, items):
    row = conn.execute('SELECT * FROM import_receipts WHERE batch_id=?', (batch['batch_id'],)).fetchone()
    if row is None: return None
    try:
        result = json.loads(row['result_json'])
        if (row['preview_sha256']!=batch['preview_sha256'] or row['confirmed_by']!=batch['created_by']
                or row['result_sha256']!=_digest(result) or row['receipt_version']!=1
                or result['batch_id']!=batch['batch_id'] or result['committed_at']!=row['committed_at']
                or result['preview_sha256']!=batch['preview_sha256'] or len(result['items'])!=len(items)
                or set(result)!={'batch_id','preview_sha256','committed_at','counts','items'}
                or metrics._timestamp(row['committed_at'])!=row['committed_at']):
            raise ValueError()
        for item, final in zip(items, result['items']):
            if set(final)!={'item_no','action','outcome','note_id','observation_id','content_id','material_version','reason_code'}:
                raise ValueError()
            if final['item_no']!=item['item_no'] or final['action']!=item['planned_action']:
                raise ValueError()
            executable = item['planned_action'] in ('insert','update')
            if final['outcome']!=('written' if executable else 'not_written'):
                raise ValueError()
            if executable:
                write = json.loads(item['normalized_json'])['write']
                if ((write['observation'] is None)!=(final['observation_id'] is None)
                        or (write['material'] is None)!=(final['content_id'] is None)
                        or (final['content_id'] is None)!=(final['material_version'] is None)
                        or final['reason_code'] is not None):
                    raise ValueError()
                note = conn.execute('SELECT account_id FROM notes WHERE id=?', (final['note_id'],)).fetchone()
                if note is None or note['account_id']!=batch['account_id']: raise ValueError()
                if item['planned_action']=='update' and final['note_id']!=item['matched_note_id']: raise ValueError()
                for column, table in [('observation_id','note_metric_observations'),('content_id','note_content')]:
                    if final[column] is None: continue
                    ref = conn.execute(f'SELECT * FROM {table} WHERE id=?', (final[column],)).fetchone()
                    suffix = 'metrics' if column=='observation_id' else 'material'
                    key = f"import:{batch['batch_id']}:{item['item_no']}:{suffix}"
                    if (ref is None or ref['note_id']!=final['note_id'] or ref['source_batch_id']!=batch['batch_id']
                            or ref['workspace_id']!=batch['workspace_id'] or ref['account_id']!=batch['account_id']
                            or ref['source_kind']!=identity.source_kind(conn) or ref['source_record_key']!=key):
                        raise ValueError()
                    if column=='content_id':
                        if ref['material_version']!=final['material_version']: raise ValueError()
                        materials._load(conn,ref)
                    else:
                        payload={k:ref[k] for k in ref.keys() if k not in ('id','imported_at','payload_sha256')}
                        # SQLite REAL affinity may store an input integer as 0.0/1.0.
                        # Rebuild the original typed payload from immutable provenance,
                        # while still comparing every derived field with the stored row.
                        raw=json.loads(ref['raw_metrics_json'])
                        expected=metrics._observation_values(metrics=raw['metrics'],units_version=raw['units_version'],
                            **{k:ref[k] for k in ('observed_at','time_confidence','metric_scope','period_start','period_end')})
                        if any(ref[k]!=value for k,value in expected.items()): raise ValueError()
                        payload.update(expected)
                        if _digest(payload)!=ref['payload_sha256']: raise ValueError()
            elif (any(final[k] is not None for k in ('observation_id','content_id','material_version'))
                    or final['note_id']!=item['matched_note_id']
                    or final['reason_code']!=json.loads(item['diagnostics_json'])['reason_code']):
                raise ValueError()
        if result['counts'] != {a:sum(i['action']==a for i in result['items']) for a in ACTIONS}: raise ValueError()
        return result
    except (KeyError,TypeError,ValueError) as exc:
        raise ImportIssue('receipt_integrity',409) from exc


def read_preview(path, subject, account_id, batch_id):
    with _transaction(path, subject) as conn:
        batch, items = _load(conn,subject,account_id,batch_id)
        receipt = _receipt(conn,batch,items)
        return dict(batch=batch,items=items,receipt=receipt,
                    state='committed' if receipt else 'expired' if _now()>=batch['expires_at'] else 'pending')


def list_batches(path, subject, account_id):
    with _transaction(path, subject) as conn:
        workspace, user = _actor(conn,subject,account_id)
        return [dict(r) for r in conn.execute('''SELECT batch_id,created_at,expires_at FROM import_batches
            WHERE workspace_id=? AND account_id=? AND created_by=? ORDER BY created_at,batch_id''', (workspace,account_id,user))]


def _write_item(conn, subject, batch, item):
    write = json.loads(item['normalized_json'])['write']
    note_id = item['matched_note_id']
    fields = dict(write['fields'])
    if note_id is None:
        values = dict(account_id=batch['account_id'], **{k:None for k in metrics.METRICS},
                      **{'publish_date': '', **fields})
        note_id = _insert(conn,'notes',values)
    elif fields:
        conn.execute(f'UPDATE notes SET {",".join(k+"=?" for k in fields)} WHERE id=? AND account_id=?',
                     (*fields.values(),note_id,batch['account_id']))
    identity_result = identity._record_identity(conn,subject,note_id,**write['identity'])
    if identity_result['status']=='review': raise ImportIssue('conflict',409)
    key = f"import:{batch['batch_id']}:{item['item_no']}"
    observation_id = content_id = version = None
    if write['observation'] is not None:
        observation = metrics._record_observation(conn,subject,note_id,source_record_key=key+':metrics',
            source_batch_id=batch['batch_id'],**write['observation'])
        observation_id = observation['id']
        provided = write['observation']['metrics']
        conn.execute(f'UPDATE notes SET {",".join(k+"=?" for k in provided)} WHERE id=?',
                     (*[observation[k] for k in provided],note_id))
    if write['material'] is not None:
        note = identity._note(conn,subject,note_id)
        content = materials._write(conn,note,subject,identity.source_kind(conn),key+':material',batch['batch_id'],
                                   write['material'],item['expected_material_version'])
        content_id, version = content['id'], content['material_version']
        projection = {}
        for source, target in [('raw_content','content'),('raw_cover_url','cover_url'),('raw_content_type','content_type')]:
            if source in write['material']: projection[target] = write['material'][source]
        if projection:
            conn.execute(f'UPDATE notes SET {",".join(k+"=?" for k in projection)} WHERE id=?', (*projection.values(),note_id))
    return dict(item_no=item['item_no'],action=item['planned_action'],outcome='written',note_id=note_id,
                observation_id=observation_id,content_id=content_id,material_version=version,reason_code=None)


def confirm_import(path, subject, account_id, *, batch_id, preview_sha256, confirmed):
    if confirmed is not True or not isinstance(batch_id,str) or not isinstance(preview_sha256,str):
        raise ImportIssue('invalid_request')
    with _transaction(path,subject,write=True) as conn:
        batch,items = _load(conn,subject,account_id,batch_id)
        if preview_sha256!=batch['preview_sha256']: raise ImportIssue('digest_conflict',409)
        receipt = _receipt(conn,batch,items)
        if receipt is not None: return receipt
        if _now()>=batch['expires_at']: raise ImportIssue('expired',410)
        if batch['contract_version']!=1 or batch['parser_version']!=('application-import-v1' if identity.application_connection(conn) else PARSER_VERSION):
            raise ImportIssue('unsupported_contract',409)
        if not any(i['planned_action'] in ('insert','update') for i in items):
            raise ImportIssue('no_executable_items')
        # Validate the whole batch before any business write, using the write transaction snapshot.
        for item in items:
            if item['planned_action'] not in ('insert','update'): continue
            record = json.loads(item['normalized_json'])
            action,target,fingerprint,version,write,_ = _plan(conn,subject,account_id,record['input'],bool(batch['overwrite']))
            if (action!=item['planned_action'] or target!=item['matched_note_id']
                    or fingerprint!=item['expected_target_sha256'] or version!=item['expected_material_version']
                    or write!=record['write']):
                raise ImportIssue('conflict',409)
        results = []
        for item in items:
            if item['planned_action'] in ('insert','update'):
                results.append(_write_item(conn,subject,batch,item))
            else:
                results.append(dict(item_no=item['item_no'],action=item['planned_action'],outcome='not_written',
                    note_id=item['matched_note_id'],observation_id=None,content_id=None,material_version=None,
                    reason_code=json.loads(item['diagnostics_json'])['reason_code']))
        committed = _now()
        result = dict(batch_id=batch_id,preview_sha256=preview_sha256,committed_at=committed,
                      counts={a:sum(i['action']==a for i in results) for a in ACTIONS},items=results)
        if identity.application_connection(conn):
            account=identity._account(conn,subject,account_id)
            counts=result['counts']
            database.add_import_record(account_id,account['name'],batch['mode'],batch_id,len(items),
                counts['insert'],counts['update'],counts['skip']+counts['review'],counts['error'],
                sum(not json.loads(i['normalized_json'])['input']['fields'].get('publish_date') for i in items),conn=conn)
        _insert(conn,'import_receipts',dict(batch_id=batch_id,workspace_id=batch['workspace_id'],account_id=account_id,
            confirmed_by=batch['created_by'],preview_sha256=preview_sha256,receipt_version=1,committed_at=committed,
            result_json=_json(result),result_sha256=_digest(result)))
        return _receipt(conn,batch,items)
