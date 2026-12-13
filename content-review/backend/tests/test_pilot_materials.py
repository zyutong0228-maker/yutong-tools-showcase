"""Material provenance counterexamples, transactions, isolation and frozen upgrades."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import db_governance as governance
from db_inventory import inventory_database
from material_evidence import evaluate_material_evidence
from migration_integrity import validate_manifest
import pilot_materials as materials
from pilot_identity import ResourceNotFound
from pilot_schema import PILOT_MANIFEST, PILOT_MIGRATIONS, migrate_synthetic, synthetic_connection
from test_pilot_identity import initialize_synthetic, seed_ownership, snapshot

A, B = 'issuer:user-a', 'issuer:user-b'
URL = 'https://example.invalid/image.png'


def asset(position=1, *, body=True, cover=False, text='虚构的逐页原文', status='success', source='media_container', confirmed=True):
    return dict(position=position, page_index=position if body else None, image_url=URL,
                is_cover=cover, is_body_image=body, role_source=source, role_confirmed=confirmed,
                ocr_status=status, ocr_raw_text=text, evidence={'role_verified': confirmed})


def complete_material():
    return dict(raw_content='【页面描述】\n虚构页面正文\n【话题标签】\n#虚构',
                expected_body_pages=2, assets=[asset(1, cover=True), asset(2)])


def seed_historical_sentinels(path):
    # A synthetic legacy table, not a reconstruction of the unread real schema.
    with closing(synthetic_connection(path)) as conn, conn:
        conn.execute('CREATE TABLE materials(id INTEGER PRIMARY KEY, original_text TEXT, extra_json TEXT)')
        conn.execute('INSERT INTO materials VALUES (1, ?, ?)', ('虚构旧资产\r\n原样留存', '{ "unknown": null }'))
        conn.execute("INSERT INTO import_records(account_id,mode,source_name) VALUES (1,'text','虚构旧导入')")
        conn.execute("""INSERT INTO reports
            (report_id, report_type, generation_mode, status, title,
             account_scope_json, period_json, configuration_json, facts_snapshot_json,
             content_snapshot_json, business_rules_version, report_schema_version,
             application_version, created_at)
            VALUES ('fixture-report','single','local','completed','虚构旧报告',
                    '[1]', '{ "label": "旧周期" }','{}','{ "views": null }',
                    '{ "markdown": "旧正文" }','legacy',1,'test','2026-09-01')""")
        conn.execute("INSERT INTO report_accounts VALUES ('fixture-report',1,'虚构旧账号名')")


class MaterialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'synthetic.db'
        self.backups = self.root / 'backups'
        initialize_synthetic(self.path)
        migrate_synthetic(self.path, self.backups)
        seed_ownership(self.path)

    def write(self, key='first', version=0, material=None, subject=A, note_id=11, **kwargs):
        return materials.record_material(self.path, subject, note_id, source_record_key=key,
                                         expected_material_version=version,
                                         material=complete_material() if material is None else material, **kwargs)

    def legacy(self, content, urls=None, content_type=None):
        with closing(synthetic_connection(self.path)) as conn, conn:
            conn.execute('UPDATE notes SET content=?,cover_url=?,content_type=? WHERE id=11', (content, urls, content_type))
        return materials.capture_legacy(self.path, A, 11)

    def test_complete_versions_keep_originals_and_dual_role_duplicate_urls(self):
        seed_historical_sentinels(self.path)
        before = snapshot(self.path)
        first = self.write()
        second = self.write('next', 1, {'raw_content': '新增正文'})
        self.assertEqual((first['material_version'], second['material_version']), (1, 2))
        self.assertEqual(first, materials.read_material(self.path, A, 11, material_version=1))
        self.assertEqual(second, materials.read_material(self.path, A, 11))
        self.assertEqual(first['materialEvidence']['materialLevel'], 'M4')
        self.assertEqual(first['body_completeness'], 'complete')
        self.assertEqual([(a['is_cover'], a['is_body_image']) for a in first['assets']], [(1, 1), (0, 1)])
        self.assertEqual([a['image_url'] for a in first['assets']], [URL, URL])
        for name, value in before['tables'].items():
            if name not in {'note_content', 'note_assets'}:
                self.assertEqual(value, snapshot(self.path)['tables'][name], name)

    def test_m0_through_m4_match_existing_capabilities_for_proven_samples(self):
        page = '【页面描述】\n虚构页面正文'
        cases = [({}, {'content': ''}, {}, 'M0'),
                 ({'raw_content': page}, {'content': page}, {}, 'M1'),
                 ({'raw_content': page, 'assets': [asset(body=False, cover=True)]}, {'content': page, 'cover_url': URL},
                  {'cover_role': 'cover', 'cover_source': 'media_container', 'cover_confirmed': True}, 'M2'),
                 ({'assets': [asset(status='not_started', text=None)], 'expected_body_pages': 1},
                  {'content': '【正文图片 OCR】\n未执行'}, {'body_image_urls': [URL]}, 'M3'),
                 (complete_material(), {'content': page+'\n【正文图片 OCR】\n虚构的逐页原文', 'cover_url': URL},
                  {'cover_role': 'cover', 'cover_source': 'media_container', 'cover_confirmed': True, 'body_image_urls': [URL]}, 'M4')]
        for i, (material, old, evidence, level) in enumerate(cases):
            with self.subTest(level=level):
                row = self.write(str(i), i, material)
                baseline = evaluate_material_evidence(old, evidence)
                self.assertEqual(row['materialEvidence']['materialLevel'], level)
                self.assertEqual(row['materialEvidence']['allowedCapabilities'], baseline['allowedCapabilities'])

    def test_partial_failed_skipped_and_unknown_ocr_never_become_complete(self):
        for i, state in enumerate(['failed', 'skipped', 'not_started', 'unknown']):
            payload = complete_material()
            payload['assets'][1].update(ocr_status=state, ocr_raw_text='[识别失败]')
            row = self.write(str(i), i, payload)
            self.assertEqual(row['body_ocr_state'], 'partial')
            self.assertFalse(row['materialEvidence']['allowedCapabilities']['imageText'])
            self.assertEqual(row['effective_body'], '虚构页面正文')
            self.assertNotEqual(row['body_completeness'], 'complete')

    def test_missing_page_count_gap_and_trace_failure_downgrade_ocr(self):
        payloads = []
        p = complete_material(); p.pop('expected_body_pages'); payloads.append(p)
        p = complete_material(); p['assets'][1]['page_index'] = 3; payloads.append(p)
        p = complete_material(); p['expected_body_pages'] = 3; payloads.append(p)
        p = complete_material(); p['raw_content'] += '\n【采集状态】\n正文图片 OCR：部分失败'; payloads.append(p)
        for i, payload in enumerate(payloads):
            row = self.write(str(i), i, payload)
            self.assertNotEqual(row['body_ocr_state'], 'complete')
            self.assertFalse(row['materialEvidence']['allowedCapabilities']['imageText'])

    def test_unknown_cover_does_not_block_independently_complete_body_ocr(self):
        p = complete_material()
        p['assets'].append(dict(position=3, image_url=URL, is_cover=False, is_body_image=False))
        row = self.write(material=p)
        self.assertEqual(row['body_ocr_state'], 'complete')
        self.assertIn('role_unknown', row['review_reasons_json'])

    def test_no_url_ocr_and_cover_ocr_remain_separate(self):
        p = complete_material()
        p['assets'][1]['image_url'] = None
        p['raw_content'] += '\n【封面 OCR】\n封面独有文字'
        row = self.write(material=p)
        self.assertEqual(row['cover_ocr_text'], '封面独有文字')
        self.assertNotIn('封面独有文字', row['effective_body'])
        self.assertIsNone(row['assets'][1]['image_url'])

    def test_legacy_raw_roundtrip_and_repeated_capture_is_frozen(self):
        raw = '  【页面描述】\r\n中文正文  \r\n【话题标签】\r\n#标签  '
        urls = f' {URL} ||{URL}|'
        row = self.legacy(raw, urls, None)
        self.assertEqual((row['raw_content'], row['raw_cover_url'], row['raw_content_type']), (raw, urls, None))
        self.assertEqual([a['position'] for a in row['assets']], [1, 3])
        self.assertEqual([a['image_url'] for a in row['assets']], [f' {URL} ', URL])
        self.assertTrue(all(a['role_confirmed'] == 0 for a in row['assets']))
        self.assertEqual(row['materialEvidence']['materialLevel'], 'M1')
        self.assertEqual(row, self.legacy('随后变化的投影', URL, '图文'))

    def test_legacy_null_empty_hashtags_placeholders_and_plain_clean_body(self):
        for value in [None, '', ' \r\n', '#话题', '[未识别正文]']:
            with self.subTest(value=value):
                # Independent note/version for each raw source; no overwriting frozen legacy.
                derived, assets = materials._derive({'raw_content': value}, 'legacy', A, 'now')
                self.assertEqual(derived['raw_content'], value)
                self.assertEqual(derived['effective_body'], '')
                self.assertEqual(derived['body_completeness'], 'missing')
        row = self.legacy('已清洗正文')
        self.assertEqual(row['body_source'], 'legacy_text')
        self.assertEqual(row['body_completeness'], 'unknown')
        self.assertIsNone(row['body_ocr_text'])
        self.assertEqual(row['assets'], [])

    def test_legacy_declarations_do_not_forge_confirmation(self):
        row = self.legacy('【页面描述】\n正文\n【采集状态】\n封面图：有\n图片1角色：正文第一页', URL+'|'+URL)
        self.assertEqual([(a['is_cover'], a['is_body_image']) for a in row['assets']], [(1, 1), (0, 1)])
        self.assertTrue(all(a['role_source'] == 'legacy_declaration' and not a['role_confirmed'] for a in row['assets']))
        self.assertFalse(row['materialEvidence']['allowedCapabilities']['coverVisual'])
        values, assets = materials._derive({'raw_content': '【采集状态】\n封面图：无', 'raw_cover_url': URL}, 'legacy', A, 'now')
        self.assertEqual((assets[0]['is_cover'], assets[0]['is_body_image']), (0, 1))

    def test_legacy_ambiguous_sections_and_duplicate_pages_are_preserved(self):
        raw = '【页面描述】\n第一段\n【页面描述】\n第二段\n【正文图片 OCR】\n【图片1】\n甲\n【图片1】\n乙\n【采集状态】\n失败页：图片1\n跳过页：图片3'
        row = self.legacy(raw, URL)
        self.assertEqual(row['raw_content'], raw)
        self.assertIn('第二段', row['page_description'])
        self.assertIn('duplicate_section', row['review_reasons_json'])
        self.assertIn('duplicate_page_index', row['review_reasons_json'])
        self.assertIn('contradictory_page_status', row['review_reasons_json'])
        self.assertEqual([a['page_index'] for a in row['assets']], [None, None, None, 3])
        self.assertFalse(row['materialEvidence']['allowedCapabilities']['imageText'])
        self.assertEqual(row['effective_body'], '')

    def test_legacy_unmapped_old_ocr_never_invents_page_text_or_complete(self):
        row = self.legacy('【页面正文】\n有效正文\n【图片 OCR 正文】\n合并 OCR 原文', URL+'|'+URL)
        self.assertEqual(row['body_ocr_text'], '合并 OCR 原文')
        self.assertEqual(row['body_ocr_state'], 'unknown')
        self.assertTrue(all(a['ocr_raw_text'] is None for a in row['assets']))
        self.assertFalse(row['materialEvidence']['allowedCapabilities']['imageText'])

    def test_user_confirmation_uses_authenticated_actor_and_actual_write_time(self):
        p = complete_material()
        p['assets'][0]['role_source'] = 'user_confirmed_upload'
        row = self.write(material=p)
        self.assertEqual(row['assets'][0]['confirmed_by'], A)
        self.assertEqual(row['assets'][0]['confirmed_at'], row['imported_at'])
        self.assertIsNone(row['assets'][1]['confirmed_by'])
        with closing(synthetic_connection(self.path)) as conn, conn:
            conn.execute("INSERT INTO workspace_memberships VALUES ('w-a','u-b','member')")
        self.assertEqual(row, materials.read_content(self.path, B, row['id']))

    def test_invalid_input_types_forged_fields_and_evidence_roll_back(self):
        payloads = [{'effective_body': '伪造'}, {'workspace_id': 'w-b'}, {'raw_content': 3}, {'expected_body_pages': True}, {'expected_body_pages': 2**63}, {'page_body_complete': 'true'}]
        for key, value in [('position', True), ('position', 0), ('page_index', -1), ('confirmed_by', B), ('role_confirmed', 1), ('evidence', {}), ('ocr_raw_text', ''), ('ocr_status', 'complete')]:
            p = complete_material(); p['assets'][0][key] = value; payloads.append(p)
        p = complete_material(); p['assets'][1]['page_index'] = 1; payloads.append(p)
        p = complete_material(); p['assets'][1]['position'] = 1; payloads.append(p)
        before = snapshot(self.path)
        for payload in payloads:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.write(material=payload)
        self.assertEqual(before, snapshot(self.path))

    def test_retry_key_conflict_response_loss_restart_and_version_conflict(self):
        first = self.write()
        self.write('next', 1, {'raw_content': '另一版'})
        self.assertEqual(first, self.write())
        for call in [lambda: self.write(material={'raw_content': '篡改'}), lambda: self.write(note_id=12),
                     lambda: self.write('third', 0), lambda: self.write(source_batch_id='changed')]:
            with self.assertRaises(materials.MaterialConflict):
                call()
        code = 'import sys; from pilot_materials import record_material; from test_pilot_materials import complete_material; print(record_material(sys.argv[1], "issuer:user-a", 11, source_record_key="first", expected_material_version=0, material=complete_material())["id"])'
        result = subprocess.run([sys.executable, '-c', code, str(self.path)], capture_output=True, timeout=10,
                                env=dict(os.environ, PYTHONPATH=os.pathsep.join([str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)])))
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(int(result.stdout), first['id'])

    def test_concurrent_retry_and_conflicting_versions(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(lambda _: self.write(), range(2)))
        self.assertEqual(rows[0], rows[1])
        def change(key):
            try:
                return self.write(key, 1)['material_version']
            except materials.MaterialConflict:
                return 'conflict'
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(change, ['a', 'b']))
        self.assertCountEqual(results, [2, 'conflict'])

    def test_authorization_id_forgery_and_revocation_before_retry(self):
        row = self.write()
        self.write(subject=B, note_id=21)
        for subject, note in [(B, 11), (A, 21), (A, 31), (A, 999), ('absent', 11), ('', 11)]:
            for call in [lambda: self.write(subject=subject, note_id=note), lambda: materials.capture_legacy(self.path, subject, note),
                         lambda: materials.read_material(self.path, subject, note)]:
                with self.subTest(subject=subject, note=note), self.assertRaises(ResourceNotFound):
                    call()
        for identifier in [row['id'], 999]:
            with self.assertRaises(ResourceNotFound):
                materials.read_content(self.path, B, identifier)
        with closing(synthetic_connection(self.path)) as conn, conn:
            conn.execute("DELETE FROM workspace_memberships WHERE user_id='u-a'")
        for call in [self.write, lambda: materials.capture_legacy(self.path, A, 11), lambda: materials.read_content(self.path, A, row['id'])]:
            with self.assertRaises(ResourceNotFound):
                call()

    def test_each_snapshot_write_failure_rolls_back_entire_group(self):
        original = materials._insert_row
        before = snapshot(self.path)
        for step in range(1, 4):
            count = [0]
            def fail(*args):
                result = original(*args)
                count[0] += 1
                if count[0] == step:
                    raise sqlite3.OperationalError('simulated disk write failure')
                return result
            with patch.object(materials, '_insert_row', side_effect=fail), self.assertRaises(sqlite3.OperationalError):
                self.write()
            self.assertEqual(before, snapshot(self.path))
        self.write()

    def test_process_exit_mid_snapshot_rolls_back(self):
        before = snapshot(self.path)
        code = '''
import os, sys
import pilot_materials as m
from test_pilot_materials import complete_material
original=m._insert_row
def interrupted(*args):
    result=original(*args)
    if args[1]=='note_assets': os._exit(73)
    return result
m._insert_row=interrupted
m.record_material(sys.argv[1], 'issuer:user-a', 11, source_record_key='first', expected_material_version=0, material=complete_material())
'''
        result = subprocess.run([sys.executable, '-c', code, str(self.path)], capture_output=True, timeout=10,
                                env=dict(os.environ, PYTHONPATH=os.pathsep.join([str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)])))
        self.assertEqual(result.returncode, 73, result.stderr.decode())
        self.assertEqual(before, snapshot(self.path))
        self.write()

    def test_immutable_tables_and_composite_foreign_keys(self):
        row = self.write()
        before = snapshot(self.path)
        with closing(synthetic_connection(self.path)) as conn:
            for table in ['note_content', 'note_assets']:
                original = dict(conn.execute(f'SELECT * FROM {table} LIMIT 1').fetchone())
                for sql, params in [(f'UPDATE {table} SET id=id', ()), (f'DELETE FROM {table}', ()),
                                    (f'INSERT OR REPLACE INTO {table} ({",".join(original)}) VALUES ({",".join("?" for _ in original)})', tuple(original.values()))]:
                    with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                        conn.execute(sql, params)
                    conn.rollback()
                bad = dict(original, id=99, workspace_id='w-b')
                if table == 'note_content':
                    bad.update(source_record_key='bad', material_version=2)
                else:
                    bad.update(position=99, page_index=99)
                with self.assertRaises(sqlite3.IntegrityError):
                    materials._insert_row(conn, table, bad)
                conn.rollback()
        self.assertEqual(before, snapshot(self.path))
        self.assertEqual(row, materials.read_material(self.path, A, 11))

    def test_late_external_asset_insert_detected_on_read(self):
        row = self.write()
        with closing(synthetic_connection(self.path)) as conn, conn:
            extra = dict(conn.execute('SELECT * FROM note_assets LIMIT 1').fetchone())
            extra.update(id=99, position=99, page_index=99)
            materials._insert_row(conn, 'note_assets', extra)
        for call in [lambda: materials.read_material(self.path, A, 11), self.write]:
            with self.assertRaises(materials.MaterialIntegrityError):
                call()

    def test_backup_restore_preserves_read_model_and_all_old_tables(self):
        first = self.write()
        materials.capture_legacy(self.path, A, 12)
        before = snapshot(self.path)
        backup, _, _ = governance.create_backup(self.path, self.backups)
        self.write('next', 1)
        governance.restore_backup(backup, self.path, self.backups, confirm=True)
        self.assertEqual(before, snapshot(self.path))
        self.assertEqual(first, materials.read_material(self.path, A, 11))

    def test_conflicting_new_trace_never_opens_image_capability(self):
        traces = ['【图片1】\n不同的文字\n【图片2】\n虚构的逐页原文',
                  '【图片1】\n虚构的逐页原文\n【图片1】\n虚构的逐页原文',
                  '【图片3】\n虚构的逐页原文', '无对应页的合并原文']
        for i, trace in enumerate(traces):
            p = complete_material()
            p['raw_content'] += '\n【正文图片 OCR】\n' + trace
            row = self.write(str(i), i, p)
            self.assertFalse(row['materialEvidence']['allowedCapabilities']['imageText'])
            self.assertNotEqual(row['body_completeness'], 'complete')
            self.assertEqual(row['body_ocr_text'], trace)

    def test_unknown_and_failed_legacy_ocr_states_are_not_rewritten_as_unstarted(self):
        cases = [('【采集状态】\n封面图：无', 'unknown'),
                 ('【正文图片 OCR】\n识别失败\n【采集状态】\n封面图：无\n正文图片 OCR：失败', 'failed')]
        for raw, expected in cases:
            derived, assets = materials._derive({'raw_content': raw, 'raw_cover_url': URL}, 'legacy', A, 'now')
            self.assertEqual(derived['body_ocr_state'], expected)
            self.assertEqual(assets[0]['ocr_status'], 'unknown')
            self.assertEqual(derived['effective_body'], '')

    def test_zero_failure_counts_and_cover_failure_do_not_block_complete_body(self):
        p = complete_material()
        p['raw_content'] += '\n【采集状态】\n封面 OCR：失败\n正文图片 OCR：完整\nOCR 成功页数：2\nOCR 失败页数：0\nOCR 跳过页数：0\n失败页：无'
        row = self.write(material=p)
        self.assertEqual(row['body_ocr_state'], 'complete')
        self.assertTrue(row['materialEvidence']['allowedCapabilities']['imageText'])
        p['raw_content'] = p['raw_content'].replace('成功页数：2', '成功页数：1')
        self.assertNotEqual(self.write('conflicting-count', 1, p)['body_ocr_state'], 'complete')

    def test_fully_failed_or_skipped_images_stay_pending(self):
        for i, status in enumerate(['failed', 'skipped']):
            row = self.write(str(i), i, {'assets': [asset(status=status, text=None)], 'expected_body_pages': 1})
            self.assertEqual(row['effective_body'], '')
            self.assertEqual(row['materialEvidence']['materialLevel'], 'M3')
            self.assertFalse(row['materialEvidence']['allowedCapabilities']['imageText'])

    def test_legacy_cannot_displace_new_material(self):
        row = self.write()
        with self.assertRaises(materials.MaterialConflict):
            materials.capture_legacy(self.path, A, 11)
        self.assertEqual(row, materials.read_material(self.path, A, 11))

    def test_database_constraints_reject_bad_content_and_asset_rows(self):
        self.write()
        before = snapshot(self.path)
        with closing(synthetic_connection(self.path)) as conn:
            for table, cases in [
                ('note_content', [('material_version', 0), ('contract_version', 2), ('parser_version', 'other'),
                                  ('raw_source_json', '[]'), ('review_reasons_json', '{}'), ('payload_sha256', 'z'*64),
                                  ('asset_count', -1), ('expected_body_pages', -1), ('body_source', 'none'),
                                  ('source_kind', 'guess'), ('source_record_key', ' ')]),
                ('note_assets', [('position', 0), ('page_index', 0), ('is_cover', 3), ('role_confirmed', 2),
                                 ('role_source', 'unknown'), ('ocr_status', 'complete'), ('source_evidence_json', '[]'),
                                 ('confirmed_by', 'forged'), ('content_id', 999)])]:
                original = dict(conn.execute(f'SELECT * FROM {table} LIMIT 1').fetchone())
                for key, value in cases:
                    changed = dict(original, id=99)
                    if table == 'note_content':
                        changed.update(source_record_key='new', material_version=2)
                    else:
                        changed.update(position=99, page_index=99)
                    changed[key] = value
                    with self.subTest(table=table, key=key), self.assertRaises(sqlite3.IntegrityError):
                        materials._insert_row(conn, table, changed)
                    conn.rollback()
        self.assertEqual(before, snapshot(self.path))

    def test_integrity_detects_corruption_without_changing_asset_count(self):
        self.write()
        # Deliberate external-file tampering is outside service permissions; reads still detect it.
        with closing(synthetic_connection(self.path)) as conn, conn:
            conn.execute('DROP TRIGGER assets_no_update')
            conn.execute("UPDATE note_assets SET ocr_raw_text='被篡改的原文' WHERE position=1")
        with self.assertRaises(materials.MaterialIntegrityError):
            materials.read_material(self.path, A, 11)

    def test_version_query_uses_unique_index(self):
        with closing(synthetic_connection(self.path)) as conn:
            plan = conn.execute('EXPLAIN QUERY PLAN SELECT * FROM note_content WHERE workspace_id=? AND note_id=? ORDER BY material_version DESC LIMIT 1', ('w-a', 11)).fetchall()
        self.assertIn('USING INDEX', str([tuple(row) for row in plan]))


class MaterialMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'synthetic.db'
        self.backups = self.root / 'backups'
        initialize_synthetic(self.path)
        manifest = json.loads(PILOT_MANIFEST.read_text())
        manifest['migrations'] = manifest['migrations'][:4]
        self.v4_manifest = self.root / 'v4.json'
        self.v4_manifest.write_text(json.dumps(manifest))
        governance.apply_migrations(self.path, self.backups, migrations=PILOT_MIGRATIONS[:4], manifest_path=self.v4_manifest)
        seed_ownership(self.path)

    def old_snapshot(self):
        return inventory_database(self.path, migrations=PILOT_MIGRATIONS[:4], manifest_path=self.v4_manifest)

    def test_upgrade_preserves_old_rows_ledger_and_frozen_versions_and_repeats(self):
        seed_historical_sentinels(self.path)
        before = self.old_snapshot()
        migrate_synthetic(self.path, self.backups)
        after = snapshot(self.path)
        for name in before['tables']:
            if name != 'schema_migrations':
                self.assertEqual(before['tables'][name], after['tables'][name], name)
        old_rows = before['tables']['schema_migrations']['rows']
        self.assertEqual(old_rows, [r for r in after['tables']['schema_migrations']['rows'] if r['id_sha256'] in {v['id_sha256'] for v in old_rows}])
        self.assertEqual(validate_manifest(PILOT_MIGRATIONS, PILOT_MANIFEST)[:4], validate_manifest(PILOT_MIGRATIONS[:4], self.v4_manifest))
        content = self.path.read_bytes()
        self.assertIsNone(migrate_synthetic(self.path, self.backups)[1])
        self.assertEqual(content, self.path.read_bytes())

    def test_all_nine_v5_write_positions_roll_back_schema_ledger_and_version(self):
        before = self.old_snapshot()
        opener = governance._existing_database
        class Fault:
            def __init__(self, conn, step):
                self.conn, self.step, self.count = conn, step, 0
            def __getattr__(self, name): return getattr(self.conn, name)
            def __enter__(self): return self
            def __exit__(self, *args):
                try: return self.conn.__exit__(*args)
                finally: self.conn.close()
            def execute(self, sql, *args):
                result = self.conn.execute(sql, *args)
                if sql.lstrip().upper().startswith(('CREATE ', 'INSERT INTO SCHEMA_MIGRATIONS', 'PRAGMA USER_VERSION =')):
                    self.count += 1
                    if self.count == self.step: raise OSError('simulated migration failure')
                return result
        for step in range(1, 10):
            def open_fault(path, *, writable=False):
                conn = opener(path, writable=writable)
                return Fault(conn, step) if writable else conn
            with self.subTest(step=step), patch.object(governance, '_existing_database', side_effect=open_fault), self.assertRaises(governance.DatabaseGovernanceError):
                migrate_synthetic(self.path, self.backups)
            self.assertEqual(before, self.old_snapshot())

    def test_process_exit_v5_ddl_recovers_v4(self):
        before = self.old_snapshot()
        code = '''
import os, sqlite3, sys
from pilot_schema import create_material_versions
conn=sqlite3.connect(sys.argv[1]); conn.execute('BEGIN IMMEDIATE')
class Interrupted:
    def execute(self, sql):
        conn.execute(sql)
        if 'CREATE TABLE note_assets' in sql: os._exit(73)
create_material_versions(Interrupted())
'''
        result = subprocess.run([sys.executable, '-c', code, str(self.path)], capture_output=True, timeout=10,
                                env=dict(os.environ, PYTHONPATH=os.pathsep.join([str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)])))
        self.assertEqual(result.returncode, 73, result.stderr.decode())
        self.assertEqual(before, self.old_snapshot())
        migrate_synthetic(self.path, self.backups)
        self.assertEqual(snapshot(self.path)['schema_version'], PILOT_MIGRATIONS[-1].version)

    def test_fresh_install_and_incremental_upgrade_have_same_schema(self):
        fresh = self.root / 'fresh.db'
        initialize_synthetic(fresh)
        migrate_synthetic(fresh, self.root / 'fresh-backups')
        migrate_synthetic(self.path, self.backups)
        def schema(path):
            with closing(synthetic_connection(path)) as conn:
                return [tuple(r) for r in conn.execute("SELECT type,name,sql FROM sqlite_master ORDER BY type,name")]
        self.assertEqual(schema(fresh), schema(self.path))


if __name__ == '__main__':
    unittest.main()
