"""HTTP presentation adapter around the one durable import transaction."""
import json
from collections import Counter
from fastapi import HTTPException
import database
import pilot_imports as core
from application_db import current_target,actor_required


def preview(account,mode,source,overwrite=False,clean_body_payload=''):
    # Clean-body values are hints only: validate against server reconstruction.
    if clean_body_payload:
        try:
            hints=database._clean_payload_by_note_index(json.loads(clean_body_payload))
            blocks=database._split_text_import_blocks(source)
            for index,hint in hints.items():
                if index>=len(blocks):raise ValueError('正文索引无效')
                entry=blocks[index]
                parsed=database._parse_text_import_block(entry['block'],entry['row_number'],entry['structural_errors'])
                expected=database.build_clean_body_from_trace(parsed['title'],parsed['content'])['clean_body_text']
                if hint.get('title')!=parsed['title'] or hint.get('cleanBodyText')!=expected:raise ValueError('正文与原始文本不一致')
        except (ValueError,TypeError,KeyError) as exc:
            raise HTTPException(422,'正文校验失败，请重新生成预览') from exc
    result=core.preview_import(current_target(),actor_required()['subject'],account['id'],mode=mode,source=source,overwrite=overwrite)
    return present(account,result)


def present(account,result):
    batch=result['batch'];items=[]
    for item in result['items']:
        record=json.loads(item['normalized_json'])['input'];fields=record['fields'];material=record.get('material') or {}
        reason=json.loads(item['diagnostics_json']).get('reason_code','')
        action=item['planned_action']
        content=material.get('raw_content') or ''
        items.append(dict(title=fields.get('title',''),publish_date=fields.get('publish_date',''),publish_at=fields.get('publish_at',''),
            content_excerpt=content[:200],cover_url=material.get('raw_cover_url',''),matched_note_id=item['matched_note_id'],
            planned_action=action,row_status='valid' if action in ('insert','update','skip') else action,row_number=item['source_row'],
            date_status='valid' if fields.get('publish_date') else 'missing',enters_date_statistics=bool(fields.get('publish_date')),
            warnings=[reason] if reason else [],field_errors=[{'reason':reason}] if action=='error' else [],
            body_status='present' if content else 'missing',material_importable=bool(material)))
    counts=Counter(item['planned_action'] for item in items)
    summary={action+'_count':counts[action] for action in core.ACTIONS}
    summary.update(total_count=len(items),missing_date_count=sum(not i['publish_date'] for i in items))
    return dict(preview_session_id=batch['batch_id'],preview_sha256=batch['preview_sha256'],mode=batch['mode'],
                account={'id':account['id'],'name':account['name']},summary=summary,items=items,receipt=result.get('receipt'),state=result.get('state','pending'))


def confirm(request):
    result=core.confirm_import(current_target(),actor_required()['subject'],request.account_id,batch_id=request.preview_session_id,
        preview_sha256=request.preview_sha256,confirmed=request.confirmed)
    p=core.read_preview(current_target(),actor_required()['subject'],request.account_id,request.preview_session_id)
    missing=sum(not json.loads(i['normalized_json'])['input']['fields'].get('publish_date') for i in p['items'])
    c=result['counts']
    return dict(ok=True,receipt=result,import_id=result['batch_id'],inserted=c['insert'],updated=c['update'],
                skipped=c['skip'],review=c['review'],error=c['error'],errors=[],missing_dates=missing)
