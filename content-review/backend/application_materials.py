"""Durable, authorized multi-note material preview/confirm transactions."""
import json
import uuid
from datetime import datetime,timezone,timedelta
from fastapi import HTTPException
from application_db import actor_required,transaction,live_actor
from pilot_identity import _note
import pilot_materials as materials
from pilot_imports import _insert,_digest,_json
from auth_service import now


def current_input(conn,note):
    row=conn.execute('SELECT * FROM note_content WHERE note_id=? ORDER BY material_version DESC LIMIT 1',(note['id'],)).fetchone()
    if row:
        loaded=materials._load(conn,row)
        assets=[dict(position=a['position'],page_index=a['page_index'],image_url=a['image_url'],is_cover=bool(a['is_cover']),
            is_body_image=bool(a['is_body_image']),role_source=a['role_source'],role_confirmed=bool(a['role_confirmed']),
            ocr_status=a['ocr_status'],ocr_raw_text=a['ocr_raw_text'],evidence=json.loads(a['source_evidence_json'])) for a in loaded['assets']]
        result=dict(raw_content=note['content'],raw_cover_url=note['cover_url'],raw_content_type=note['content_type'],assets=assets)
        raw=json.loads(loaded['raw_source_json'])['input']
        for key in ('expected_body_pages','page_body_complete'):
            if key in raw:result[key]=raw[key]
        return result,row['material_version']
    return dict(raw_content=note['content'],raw_cover_url=note['cover_url'],raw_content_type=note['content_type']),0


def save_preview(session):
    from material_supplement import _note_digest
    actor=actor_required();batch=str(uuid.uuid4())
    with transaction(write=True) as conn:
        who=live_actor(conn,actor['subject'])
        anchor=_note(conn,actor['subject'],session['note_id'])
        if anchor['account_id']!=session['account_id']:raise HTTPException(404,'目标不可用')
        if _note_digest(dict(anchor))!=session['current_digest']:raise HTTPException(409,'目标材料已变化，请重新预览')
        items=session['items'] if session['operation']=='structured_text' else [dict(planned_action=session['planned_action'],matched_note_id=session['note_id'],current_digest=session['current_digest'],merged_content=session['merged_content'])]
        stored=[]
        for item in items:
            if item['planned_action']!='update':continue
            note=_note(conn,actor['subject'],item['matched_note_id'])
            if note['account_id']!=session['account_id'] or _note_digest(dict(note))!=item['current_digest']:raise HTTPException(409,'目标材料已变化，请重新预览')
            material,version=current_input(conn,note);material['raw_content']=item['merged_content']
            if session['operation']=='body_image_ocr':
                # Keep existing cover evidence; the uploaded body sequence supplies new per-page evidence.
                retained=[a for a in material.get('assets',[]) if not a['is_body_image']]
                for index,ocr in enumerate(session['ocr_items']):
                    retained.append(dict(position=len(retained)+1,page_index=ocr['image_number'],image_url=None,is_cover=False,is_body_image=True,
                        role_source='user_confirmed_upload',role_confirmed=True,ocr_status=ocr['status'],ocr_raw_text=ocr['text'] or None,
                        evidence=dict(role_verified=True,file_sha256=session['file_digests'][index],filename=ocr['filename'])))
                for index,a in enumerate(retained,1):a['position']=index
                material.update(assets=retained,expected_body_pages=len(session['ocr_items']))
            materials._derive(material,'material',actor['subject'],now())
            stored.append(dict(batch_id=batch,note_id=note['id'],expected_version=version,target_sha256=_note_digest(dict(note)),material_json=_json(material)))
        stored.sort(key=lambda i:i['note_id'])
        _insert(conn,'material_confirmation_batches',dict(batch_id=batch,workspace_id=who['workspace_id'],account_id=session['account_id'],created_by=who['user_id'],
            preview_sha256=session['preview_digest'],parser_version='application-material-v1',preview_json=_json(session),payload_sha256=_digest([session,stored]),created_at=now(),expires_at=(datetime.now(timezone.utc)+timedelta(hours=24)).isoformat()))
        for item in stored:_insert(conn,'material_confirmation_items',item)
    return batch,session['preview_digest']


def confirm(request):
    from material_supplement import _validate_session,_note_digest
    actor=actor_required()
    with transaction(write=True) as conn:
        who=live_actor(conn,actor['subject'])
        anchor=_note(conn,actor['subject'],request.note_id)
        row=conn.execute('SELECT * FROM material_confirmation_batches WHERE batch_id=? AND workspace_id=? AND account_id=? AND created_by=?',
            (request.preview_session_id,who['workspace_id'],request.account_id,who['user_id'])).fetchone()
        if row is None or anchor['account_id']!=request.account_id:raise HTTPException(404,'预览不存在或无权访问')
        session=json.loads(row['preview_json']);_validate_session(session,request)
        if not request.confirmed or row['preview_sha256']!=request.preview_digest:raise HTTPException(400,'请确认当前预览')
        items=[dict(i) for i in conn.execute('SELECT * FROM material_confirmation_items WHERE batch_id=? ORDER BY note_id',(row['batch_id'],))]
        if row['parser_version']!='application-material-v1' or _digest([session,items])!=row['payload_sha256']:
            raise HTTPException(409,'材料预览校验失败')
        for item in items:_note(conn,actor['subject'],item['note_id'])
        receipt=conn.execute('SELECT * FROM material_confirmation_receipts WHERE batch_id=?',(row['batch_id'],)).fetchone()
        if receipt:
            result=json.loads(receipt['result_json'])
            if _digest(result)!=receipt['result_sha256']:raise HTTPException(409,'回执校验失败')
            if receipt['committed_by']!=who['user_id'] or result['updated_note_ids']!=[i['note_id'] for i in items]:raise HTTPException(409,'回执校验失败')
            for ref in result['versions']:
                content=conn.execute('SELECT * FROM note_content WHERE id=?',(ref['content_id'],)).fetchone()
                if content is None or content['source_batch_id']!=row['batch_id'] or content['note_id']!=ref['note_id'] or content['material_version']!=ref['material_version']:
                    raise HTTPException(409,'材料回执引用无效')
                materials._load(conn,content)
            return dict(result,idempotent=True)
        if now()>=row['expires_at']:raise HTTPException(410,'预览已过期，请重新预览')
        if not items:raise HTTPException(400,'当前预览没有可确认动作')
        evidence=[];refs=[]
        for item in items:
            note=_note(conn,actor['subject'],item['note_id'])
            if _note_digest(dict(note))!=item['target_sha256']:raise HTTPException(409,'目标材料已变化，请重新预览')
            material=json.loads(item['material_json'])
            saved=materials._write(conn,note,actor['subject'],'material',f"material:{row['batch_id']}:{note['id']}",row['batch_id'],material,item['expected_version'])
            conn.execute('UPDATE notes SET content=? WHERE id=?',(material['raw_content'],note['id']))
            evidence.append(dict(note_id=note['id'],material_evidence=saved['materialEvidence']))
            refs.append(dict(note_id=note['id'],content_id=saved['id'],material_version=saved['material_version']))
        result=dict(ok=True,receipt_id=row['batch_id'],operation=session['operation'],updated_note_ids=[i['note_id'] for i in items],
            material_evidence=next((e['material_evidence'] for e in evidence if e['note_id']==request.note_id),evidence[0]['material_evidence']),
            material_evidence_by_note=evidence,versions=refs,source_persistence=dict(preview_source_confirmed=True,source_metadata_persisted=True,
            ocr_text_persisted=session['operation']=='body_image_ocr',image_files_persisted=False),idempotent=False)
        _insert(conn,'material_confirmation_receipts',dict(batch_id=row['batch_id'],committed_by=who['user_id'],committed_at=now(),result_json=_json(result),result_sha256=_digest(result)))
        return result
