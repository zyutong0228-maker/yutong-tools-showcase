"""Authorized business writes. Legacy CRUD is not a parallel application writer."""
import json
import uuid
from application_db import actor_required,current_target,transaction,live_actor
from pilot_identity import _account,_note,ResourceNotFound
import pilot_metrics as metrics
import pilot_materials as materials
from auth_service import now


def create_account(name,xhs_id=''):
    actor=actor_required()
    with transaction(write=True) as conn:
        who=live_actor(conn,actor['subject'])
        cursor=conn.execute('INSERT INTO accounts(name,xhs_id) VALUES(?,?)',(name,xhs_id))
        conn.execute('INSERT INTO account_workspaces VALUES(?,?)',(cursor.lastrowid,who['workspace_id']))
        return cursor.lastrowid


def update_account(account_id,name,xhs_id):
    actor=actor_required()
    with transaction(write=True) as conn:
        _account(conn,actor['subject'],account_id)
        conn.execute('UPDATE accounts SET name=?,xhs_id=? WHERE id=?',(name,xhs_id,account_id))


def lifecycle(kind,entity_id,remove):
    actor=actor_required()
    with transaction(write=True) as conn:
        who=live_actor(conn,actor['subject'])
        # Restoring must see removed rows, but ownership is always checked.
        if kind=='account':
            found=conn.execute('SELECT 1 FROM account_workspaces WHERE account_id=? AND workspace_id=?',(entity_id,who['workspace_id'])).fetchone()
        elif kind=='note':
            found=conn.execute('SELECT 1 FROM notes n JOIN account_workspaces a ON a.account_id=n.account_id WHERE n.id=? AND a.workspace_id=?',(entity_id,who['workspace_id'])).fetchone()
        else:raise ValueError('invalid lifecycle kind')
        if not found:raise ResourceNotFound()
        stamp=now()
        conn.execute('''INSERT INTO resource_lifecycle VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(workspace_id,entity_type,entity_id) DO UPDATE SET
            removed_at=excluded.removed_at,removed_by=COALESCE(excluded.removed_by,resource_lifecycle.removed_by),
            restored_at=excluded.restored_at,restored_by=excluded.restored_by''',
            (who['workspace_id'],kind,entity_id,stamp if remove else None,who['user_id'] if remove else None,None if remove else stamp,None if remove else who['user_id']))


def removed_resources():
    actor=actor_required()
    with transaction() as conn:
        who=live_actor(conn,actor['subject'])
        return [dict(r) for r in conn.execute('''SELECT l.*,CASE l.entity_type WHEN 'account' THEN a.name ELSE n.title END AS label
            FROM resource_lifecycle l LEFT JOIN accounts a ON l.entity_type='account' AND a.id=l.entity_id
            LEFT JOIN notes n ON l.entity_type='note' AND n.id=l.entity_id
            WHERE l.workspace_id=? AND l.removed_at IS NOT NULL ORDER BY l.removed_at DESC''',(who['workspace_id'],))]


def weekly_write(account_id,week_date,values):
    actor=actor_required()
    columns=('followers','new_followers','total_likes','total_saves','total_comments','profile_visits','notes_count','impressions','views','cover_click_rate')
    with transaction(write=True) as conn:
        _account(conn,actor['subject'],account_id)
        conn.execute('INSERT INTO account_weekly(account_id,week_date,'+','.join(columns)+') VALUES('+','.join('?' for _ in range(12))+') ON CONFLICT(account_id,week_date) DO UPDATE SET '+','.join(k+'=excluded.'+k for k in columns),
                     (account_id,week_date,*values))


def weekly_remove(record_id):
    actor=actor_required()
    with transaction(write=True) as conn:
        row=conn.execute('SELECT account_id FROM account_weekly WHERE id=?',(record_id,)).fetchone()
        if not row:raise ResourceNotFound()
        _account(conn,actor['subject'],row[0]);conn.execute('DELETE FROM account_weekly WHERE id=?',(record_id,))


def update_note(note_id,values):
    actor=actor_required()
    allowed={'content','cover_url','topic','hook','private_messages','is_hidden'}
    if not values or set(values)-allowed:raise ValueError('unsupported note edit')
    with transaction(write=True) as conn:
        note=_note(conn,actor['subject'],note_id)
        key='manual:'+str(uuid.uuid4())
        if 'private_messages' in values:
            metrics._record_observation(conn,actor['subject'],note_id,source_record_key=key,
                metrics={'private_messages':values['private_messages']},units_version='fraction-v1',application_kind='manual')
        if {'content','cover_url'} & set(values):
            from application_materials import current_input
            material,version=current_input(conn,note)
            if 'content' in values:material['raw_content']=values['content']
            if 'cover_url' in values:
                material['raw_cover_url']=values['cover_url']
                # Editing a URL does not confirm its image role.
                material['assets']=[a for a in material.get('assets',[]) if not a['is_cover']]
            materials._write(conn,note,actor['subject'],'manual',key,None,material,version)
        conn.execute('UPDATE notes SET '+','.join(k+'=?' for k in values)+' WHERE id=?',(*values.values(),note_id))
        return dict(conn.execute('SELECT * FROM notes WHERE id=?',(note_id,)).fetchone())
