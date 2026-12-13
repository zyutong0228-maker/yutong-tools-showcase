"""Synthetic-only immutable material snapshots. No routes, network, OCR or live DB."""

from collections import Counter
import hashlib
import json
import re

from material_evidence import (
    SECTION_NAMES, TRUSTED_COVER_SOURCES, _has_natural_text,
    evaluate_material_evidence, parse_content_sections,
)
from pilot_identity import ResourceNotFound, _note, _transaction, application_connection, source_kind
from pilot_metrics import _utc_now


class MaterialConflict(ValueError):
    """Retry key or expected version conflicts with persisted state."""


class MaterialIntegrityError(ValueError):
    """A persisted snapshot no longer matches its input and asset set."""


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _integer(value, minimum=0):
    if type(value) is not int or not minimum <= value < 2**63:
        raise ValueError('版本或序号必须为有效整数')
    return value


def _text(value, nullable=False):
    if value is None and nullable:
        return value
    if not isinstance(value, str):
        raise ValueError('材料文本类型无效')
    return value


def _sections(raw):
    pattern = '|'.join(re.escape(f'【{name}】') for name in SECTION_NAMES)
    matches = list(re.finditer(pattern, raw or ''))
    result = {}
    for index, match in enumerate(matches):
        name = match.group()[1:-1]
        result.setdefault(name, []).append((raw or '')[match.end():matches[index + 1].start() if index + 1 < len(matches) else None].strip())
    reasons = ['duplicate_section'] if any(len(v) > 1 for v in result.values()) else []
    for current, old in [('页面描述', '页面正文'), ('正文图片 OCR', '图片 OCR 正文')]:
        if current in result and old in result:
            reasons.append('ambiguous_section_alias')
    return result, reasons


def _section(sections, *names):
    values = [value for name in names for value in sections.get(name, [])]
    return '\n\n'.join(values) if values else None


def _legacy_input(note):
    return {key: note[key.replace('raw_', '')] for key in ('raw_content', 'raw_cover_url', 'raw_content_type')}


def _legacy_assets(material, sections, reasons):
    status = _section(sections, '采集状态') or ''
    declared = bool(re.search(r'(?m)^封面图\s*[:：]\s*有\s*$', status))
    absent = bool(re.search(r'(?m)^封面图\s*[:：]\s*无\s*$', status))
    contradictory = declared and absent
    if contradictory:
        reasons.append('contradictory_cover_declaration')
    first_body = bool(re.search(r'(?m)^图片1角色\s*[:：].*正文第一页', status))
    assets = []
    for position, url in enumerate((material['raw_cover_url'] or '').split('|'), 1):
        if not url.strip():
            continue
        known = (declared or absent) and not contradictory
        assets.append(dict(position=position, page_index=None, image_url=url,
                           is_cover=int(known and declared and position == 1),
                           is_body_image=int(known and (absent or position > 1 or first_body)),
                           role_source='legacy_declaration' if known else 'unknown', role_confirmed=0,
                           ocr_status='unknown', ocr_raw_text=None,
                           source_evidence_json=_json({'url_slot': position, 'declaration': status})))
    body = _section(sections, '正文图片 OCR', '图片 OCR 正文') or ''
    pages = list(re.finditer(r'【图片(\d+)】\s*\n([\s\S]*?)(?=【图片\d+】|$)', body))
    counts = Counter(int(p.group(1)) for p in pages)
    failed = {int(n) for text in re.findall(r'(?m)^(?:失败页|未成功页)\s*[:：](.*)$', status) for n in re.findall(r'图片\s*(\d+)', text)}
    skipped = {int(n) for text in re.findall(r'(?m)^跳过页\s*[:：](.*)$', status) for n in re.findall(r'图片\s*(\d+)', text)}
    if any(n > 1 for n in counts.values()):
        reasons.append('duplicate_page_index')
    # No proof maps a legacy bundled URL to an OCR page. Keep separate evidence rows.
    next_position = max([a['position'] for a in assets], default=0) + 1
    entries = [(int(p.group(1)), p.group(2)) for p in pages]
    entries += [(i, None) for i in sorted((failed | skipped) - counts.keys())]
    for index, text in entries:
        success = _has_natural_text(text)
        if (success and index in failed | skipped) or index in failed & skipped:
            reasons.append('contradictory_page_status')
        valid_index = 1 <= index < 2**63 and counts[index] <= 1
        if not valid_index:
            reasons.append('ambiguous_page_index')
        ocr_status = 'skipped' if index in skipped else 'failed' if index in failed else 'success' if success else 'not_started'
        assets.append(dict(position=next_position, page_index=index if valid_index else None, image_url=None,
                           is_cover=0, is_body_image=1, role_source='legacy_declaration', role_confirmed=0,
                           ocr_status=ocr_status, ocr_raw_text=text,
                           source_evidence_json=_json({'declared_page_index': index, 'unmapped_ocr': True})))
        next_position += 1
    if pages:
        reasons.append('unmapped_legacy_ocr')
    return assets


def _new_assets(material):
    assets = material.get('assets', [])
    if not isinstance(assets, list):
        raise ValueError('图片必须为数组')
    result, positions, pages = [], set(), set()
    keys = {'position', 'page_index', 'image_url', 'is_cover', 'is_body_image', 'role_source',
            'role_confirmed', 'ocr_status', 'ocr_raw_text', 'evidence'}
    for asset in assets:
        if not isinstance(asset, dict) or set(asset) - keys:
            raise ValueError('图片来源字段无效')
        position = _integer(asset.get('position'), 1)
        page = asset.get('page_index')
        if page is not None:
            _integer(page, 1)
        if position in positions or (page is not None and page in pages):
            raise ValueError('重复图片位置或页码')
        positions.add(position)
        pages.add(page)
        flags = [asset.get(key, False) for key in ('is_cover', 'is_body_image', 'role_confirmed')]
        if any(type(flag) is not bool for flag in flags):
            raise ValueError('角色和确认必须为布尔值')
        cover, body, confirmed = flags
        source = asset.get('role_source', 'unknown')
        evidence = asset.get('evidence', {})
        if source not in TRUSTED_COVER_SOURCES | {'unknown', 'legacy_declaration'} or not isinstance(evidence, dict):
            raise ValueError('图片来源无效')
        # Only explicit synthetic evidence, supplied by the test adapter, can confirm a role.
        if confirmed and (not (cover or body) or source not in TRUSTED_COVER_SOURCES or evidence.get('role_verified') is not True):
            raise ValueError('缺少明确角色证据')
        ocr = asset.get('ocr_status', 'unknown')
        text = _text(asset.get('ocr_raw_text'), nullable=True)
        if ocr not in {'unknown', 'not_started', 'success', 'failed', 'skipped'}:
            raise ValueError('OCR 状态无效')
        if ocr == 'success' and not _has_natural_text(text):
            raise ValueError('成功 OCR 缺少有效原文')
        result.append(dict(position=position, page_index=page, image_url=_text(asset.get('image_url'), nullable=True),
                           is_cover=int(cover), is_body_image=int(body), role_source=source, role_confirmed=int(confirmed),
                           ocr_status=ocr, ocr_raw_text=text, source_evidence_json=_json(evidence)))
    return sorted(result, key=lambda a: a['position'])


def _incomplete_ocr_trace(status, successful_count):
    # Zero failed pages and a failed cover OCR do not imply incomplete body OCR.
    for label, value in re.findall(r'(?m)^([^：:\n]+)\s*[:：]\s*(.*)$', status):
        label, value = label.strip(), value.strip()
        if label == '正文图片 OCR' and re.search(r'部分|失败|跳过|未执行|未成功', value):
            return True
        if label in {'OCR 失败页数', 'OCR 未成功页数', 'OCR 跳过页数'}:
            if not value.isdigit() or int(value) > 0:
                return True
        if label == 'OCR 成功页数' and (not value.isdigit() or int(value) != successful_count):
            return True
        if label in {'失败页', '未成功页', '跳过页'} and value not in {'', '0', '无', '[]'}:
            return True
    return False


def _derive(material, kind, subject, now):
    allowed = {'raw_content', 'raw_cover_url', 'raw_content_type'}
    if kind != 'legacy':
        allowed |= {'assets', 'expected_body_pages', 'page_body_complete'}
    if not isinstance(material, dict) or set(material) - allowed:
        raise ValueError('材料字段无效，不接受客户端派生结果')
    material = dict(material)
    for key in ('raw_content', 'raw_cover_url', 'raw_content_type'):
        material.setdefault(key, None)
        _text(material[key], nullable=True)
    expected = material.get('expected_body_pages')
    if expected is not None:
        _integer(expected)
    if type(material.get('page_body_complete', False)) is not bool:
        raise ValueError('正文完整声明必须为布尔值')
    sections, reasons = _sections(material['raw_content'])
    page = _section(sections, '页面描述', '页面正文')
    body_ocr = _section(sections, '正文图片 OCR', '图片 OCR 正文')
    status = _section(sections, '采集状态') or ''
    assets = _legacy_assets(material, sections, reasons) if kind == 'legacy' else _new_assets(material)
    for asset in assets:
        user_confirmation = asset['role_source'] == 'user_confirmed_upload' and asset['role_confirmed']
        asset['confirmed_by'] = subject if user_confirmation else None
        asset['confirmed_at'] = now if user_confirmation else None
    # A trace is retained verbatim but cannot overrule conflicting page evidence.
    ocr_conflicts = set()
    if kind != 'legacy' and body_ocr is not None:
        trace_pages = list(re.finditer(r'【图片(\d+)】\s*\n([\s\S]*?)(?=【图片\d+】|$)', body_ocr))
        trace_counts = Counter(int(p.group(1)) for p in trace_pages)
        by_page = {a['page_index']: a for a in assets if a['is_body_image'] and a['page_index'] is not None}
        if any(n > 1 for n in trace_counts.values()):
            ocr_conflicts.add('duplicate_page_index')
        for match in trace_pages:
            item = by_page.get(int(match.group(1)))
            text = match.group(2).strip()
            if item is None or (item['ocr_raw_text'] or '').strip() != text:
                ocr_conflicts.add('trace_page_mismatch')
            elif _has_natural_text(text) and item['ocr_status'] != 'success':
                ocr_conflicts.add('contradictory_page_status')
        if not trace_pages and body_ocr.strip():
            ordered = sorted((a for a in assets if a['is_body_image']), key=lambda a: a['page_index'] or 0)
            joined = '\n\n'.join(a['ocr_raw_text'] or '' for a in ordered)
            if body_ocr.strip() != joined.strip():
                ocr_conflicts.add('unmapped_ocr_trace')
    reasons.extend(sorted(ocr_conflicts))
    if any(not (a['is_cover'] or a['is_body_image']) for a in assets):
        reasons.append('role_unknown')
    if any(a['is_cover'] and not a['role_confirmed'] for a in assets):
        reasons.append('cover_unconfirmed')
    body_assets = [a for a in assets if a['is_body_image']]
    success = [a for a in body_assets if a['ocr_status'] == 'success']
    page_set = {a['page_index'] for a in body_assets}
    # Compare count/max instead of allocating a range controlled by an input integer.
    full_set = (expected is not None and expected > 0 and len(body_assets) == expected
                and None not in page_set and len(page_set) == expected
                and min(page_set, default=0) == 1 and max(page_set, default=0) == expected)
    trace_partial = _incomplete_ocr_trace(status, len(success))
    if expected is not None and (len(body_assets) != expected or (expected > 0 and not full_set)):
        reasons.append('page_count_mismatch')
    if trace_partial and success:
        reasons.append('incomplete_ocr_declaration')
    if kind != 'legacy' and full_set and len(success) == expected and not trace_partial and not ocr_conflicts and not ({'duplicate_section', 'ambiguous_section_alias', 'page_count_mismatch'} & set(reasons)):
        ocr_state = 'complete'
    elif success:
        ocr_state = 'unknown' if len(success) == len(body_assets) else 'partial'
    elif body_assets:
        ocr_state = ('failed' if any(a['ocr_status'] == 'failed' for a in body_assets) else
                     'unknown' if all(a['ocr_status'] == 'unknown' for a in body_assets) else 'not_started')
    elif body_ocr is not None:
        parsed_state = parse_content_sections(material['raw_content'])['bodyOcrState']
        ocr_state = 'unknown' if parsed_state == 'complete' else parsed_state
    else:
        ocr_state = 'missing'
    if not success and re.search(r'(?m)^正文图片 OCR\s*[:：]\s*失败\s*$', status):
        ocr_state = 'failed'
    if ocr_state == 'complete' and any(a['role_source'] == 'unknown' for a in body_assets):
        ocr_state = 'unknown'
        reasons.append('body_role_unverified')
    if ocr_state == 'unknown':
        reasons.append('ocr_completeness_unknown')
    ambiguous = bool({'duplicate_section', 'ambiguous_section_alias'} & set(reasons))
    page_body = page if _has_natural_text(page) and not ambiguous else ''
    legacy_body = material['raw_content'] if not sections and _has_natural_text(material['raw_content']) else ''
    complete_ocr = '\n\n'.join(a['ocr_raw_text'] for a in sorted(success, key=lambda a: a['page_index'])) if ocr_state == 'complete' else ''
    effective = '\n\n'.join(v for v in (page_body, complete_ocr, legacy_body) if v)
    source = ('page_description_and_body_ocr' if page_body and complete_ocr else 'page_description' if page_body
              else 'body_ocr' if complete_ocr else 'legacy_text' if legacy_body else 'none')
    if ocr_state in {'partial', 'failed', 'not_started'}:
        completeness = 'partial' if effective or success else 'missing'
    elif ocr_state == 'unknown' or ambiguous:
        completeness = 'unknown'
    elif complete_ocr or (page_body and material.get('page_body_complete') is True):
        completeness = 'complete'
    else:
        completeness = 'unknown' if effective else 'missing'
    values = {key: material[key] for key in ('raw_content', 'raw_cover_url', 'raw_content_type')}
    values.update(page_description=page, hashtags=_section(sections, '话题标签'),
                  cover_ocr_text=_section(sections, '封面 OCR'), body_ocr_text=body_ocr,
                  effective_body=effective, body_source=source, body_completeness=completeness,
                  body_ocr_state=ocr_state, expected_body_pages=expected, asset_count=len(assets),
                  review_reasons_json=_json(sorted(set(reasons))))
    return values, assets


def _payload(note, kind, key, batch, raw):
    return dict(workspace_id=note['workspace_id'], account_id=note['account_id'], note_id=note['id'],
                source_kind=kind, source_record_key=key, source_batch_id=batch, raw_source=raw)


def _capabilities(row, assets):
    # Use existing capability names/rules, then explicitly project proven evidence.
    evidence = evaluate_material_evidence({'content': row['raw_content'], 'content_type': row['raw_content_type']})
    reliable = [a for a in assets if a['is_cover'] and a['role_confirmed'] and a['image_url'] and a['image_url'].strip()]
    cover = len(reliable) == 1
    body = bool(row['effective_body'])
    ocr = row['body_ocr_state'] == 'complete'
    images = any(a['is_body_image'] and a['image_url'] and a['image_url'].strip() for a in assets)
    evidence.update(hasEffectiveBody=body, hasReliableCover=cover, bodySource=row['body_source'], bodyOcrState=row['body_ocr_state'],
                    coverState='reliable' if cover else 'candidate' if any(a['image_url'] for a in assets) else 'missing',
                    imageState='available' if images else 'candidate' if assets else 'missing')
    evidence['materialLevel'] = 'M4' if body and cover and ocr and images else 'M2' if body and cover else 'M3' if not body and images and row['body_ocr_state'] in {'not_started', 'partial', 'failed', 'unknown'} else 'M1' if body else 'M0'
    allowed = evidence['allowedCapabilities']
    for name in ('bodyTheme', 'bodyStructure', 'bodyOpening', 'bodyEnding', 'bodyCta'):
        allowed[name] = body
    allowed.update(coverVisual=cover, imageText=ocr, jointContentAnalysis=body and cover, causalAttribution=False)
    evidence['blockedCapabilities'] = [key for key, value in allowed.items() if not value]
    evidence['missingMaterials'] = ([] if body else ['reliableBody']) + ([] if cover else ['reliableCover'])
    if row['body_ocr_state'] not in {'complete', 'missing'}:
        evidence['missingMaterials'].append('completedBodyOcr')
    if evidence['coverState'] == 'candidate':
        evidence['missingMaterials'].append('verifiedCoverRole')
    video_warning = ['当前材料不能代表完整视频内容'] if evidence['contentType'] == 'video' else []
    evidence['warnings'] = json.loads(row['review_reasons_json']) + video_warning
    return evidence


def _load(conn, row):
    if row is None:
        return None
    row = dict(row)
    assets = [dict(a) for a in conn.execute('SELECT * FROM note_assets WHERE content_id=? AND workspace_id=? ORDER BY position', (row['id'], row['workspace_id']))]
    try:
        raw = json.loads(row['raw_source_json'])
        note = {'id': row['note_id'], 'account_id': row['account_id'], 'workspace_id': row['workspace_id']}
        payload = _payload(note, row['source_kind'], row['source_record_key'], row['source_batch_id'], raw)
        # User confirmation subject is frozen in raw provenance, not taken from a later reader.
        values, expected_assets = _derive(raw['input'], row['source_kind'], raw['actor'], row['imported_at'])
        actual_assets = [{k: v for k, v in a.items() if k not in {'id', 'content_id', 'workspace_id'}} for a in assets]
        if (_digest(payload) != row['payload_sha256'] or len(assets) != row['asset_count']
                or actual_assets != expected_assets or any(row[k] != v for k, v in values.items())):
            raise MaterialIntegrityError('材料快照校验失败')
    except (KeyError, TypeError, ValueError) as exc:
        raise MaterialIntegrityError('材料快照校验失败') from exc
    return dict(row, assets=assets, materialEvidence=_capabilities(row, assets))


def _require_v5(conn):
    if conn.execute('PRAGMA user_version').fetchone()[0] not in ((9, 10) if application_connection(conn) else (5, 6)):
        raise ValueError('请先完成合成库 v5 迁移')


def _insert_row(conn, table, values):
    return conn.execute(f'INSERT INTO {table} ({",".join(values)}) VALUES ({",".join("?" for _ in values)})', tuple(values.values())).lastrowid


def _write(conn, note, subject, kind, key, batch, material, expected_version):
    if not _text(key).strip() or (batch is not None and not _text(batch).strip()):
        raise ValueError('来源键或批次不能为空')
    _integer(expected_version)
    raw = {'input': material, 'expected_material_version': expected_version, 'actor': subject}
    payload = _payload(note, kind, key, batch, raw)
    digest = _digest(payload)
    previous = conn.execute('SELECT * FROM note_content WHERE workspace_id=? AND source_kind=? AND source_record_key=?', (note['workspace_id'], kind, key)).fetchone()
    if previous is not None:
        if previous['payload_sha256'] != digest:
            raise MaterialConflict('来源键已用于不同材料')
        return _load(conn, previous)
    version = conn.execute('SELECT COALESCE(MAX(material_version),0) FROM note_content WHERE workspace_id=? AND note_id=?', (note['workspace_id'], note['id'])).fetchone()[0]
    if version != expected_version:
        raise MaterialConflict('材料版本已变化，请重新预览')
    now = _utc_now()
    values, assets = _derive(material, kind, subject, now)
    row = dict(workspace_id=note['workspace_id'], account_id=note['account_id'], note_id=note['id'], material_version=version+1,
               source_kind=kind, source_record_key=key, source_batch_id=batch, payload_sha256=digest,
               contract_version=1, parser_version='material-v1', imported_at=now, raw_source_json=_json(raw), **values)
    content_id = _insert_row(conn, 'note_content', row)
    for asset in assets:
        _insert_row(conn, 'note_assets', dict(content_id=content_id, workspace_id=note['workspace_id'], **asset))
    return _load(conn, conn.execute('SELECT * FROM note_content WHERE id=?', (content_id,)).fetchone())


def record_material(path, subject, note_id, *, source_record_key, expected_material_version, material, source_batch_id=None):
    with _transaction(path, subject, write=True) as conn:
        _require_v5(conn)
        note = _note(conn, subject, note_id)
        return _write(conn, note, subject, source_kind(conn), source_record_key, source_batch_id, material, expected_material_version)


def capture_legacy(path, subject, note_id):
    with _transaction(path, subject, write=True) as conn:
        _require_v5(conn)
        note = _note(conn, subject, note_id)
        old = conn.execute("SELECT * FROM note_content WHERE workspace_id=? AND note_id=? AND source_kind='legacy'", (note['workspace_id'], note_id)).fetchone()
        if old is not None:
            return _load(conn, old)
        version = conn.execute('SELECT COALESCE(MAX(material_version),0) FROM note_content WHERE workspace_id=? AND note_id=?', (note['workspace_id'], note_id)).fetchone()[0]
        if version:
            raise MaterialConflict('已有新材料版本，不能用旧投影替代当前材料')
        return _write(conn, note, subject, 'legacy', f'note:{note_id}', None, _legacy_input(note), version)


def read_material(path, subject, note_id, *, material_version=None):
    with _transaction(path, subject) as conn:
        _require_v5(conn)
        note = _note(conn, subject, note_id)
        params = [note['workspace_id'], note_id]
        sql = 'SELECT * FROM note_content WHERE workspace_id=? AND note_id=?'
        if material_version is not None:
            params.append(_integer(material_version, 1))
            sql += ' AND material_version=?'
        row = conn.execute(sql + ' ORDER BY material_version DESC LIMIT 1', params).fetchone()
        return _load(conn, row)


def read_content(path, subject, content_id):
    with _transaction(path, subject) as conn:
        _require_v5(conn)
        row = conn.execute('SELECT * FROM note_content WHERE id=?', (content_id,)).fetchone()
        if row is None:
            raise ResourceNotFound('资源不存在或无权访问')
        _note(conn, subject, row['note_id'])
        return _load(conn, row)
