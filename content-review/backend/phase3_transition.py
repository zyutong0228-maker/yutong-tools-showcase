"""Audited copy-only adoption. Never migrates or overwrites the original source."""
from contextlib import closing
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import uuid

import db_governance as governance
from db_inventory import inventory_database
from application_migrations import MIGRATIONS,MANIFEST
from application_db import ApplicationTarget
from auth_service import create_user
import pilot_identity as identity
import pilot_metrics as metrics
import pilot_materials as materials


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def adopt_copy(source,target,backup_dir):
    source=Path(source).resolve();target=Path(target).resolve();backup_dir=Path(backup_dir).resolve()
    if source==target or target.exists():raise ValueError('Copy target must be new')
    governance.get_status(source)  # accepts only the original, verified v0-v2 ledger
    before=inventory_database(source)
    if before['schema_version']!=2:raise ValueError('Reviewed adoption requires source v2')
    target.parent.mkdir(parents=True,exist_ok=True)
    # Atomically reserve target name; sqlite opens only our newly reserved file.
    with target.open('xb'):pass
    with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as src,closing(sqlite3.connect(target)) as dst:
        if src.execute('PRAGMA application_id').fetchone()[0]==0x46555053:
            raise ValueError('Synthetic source is not a real copy')
        src.backup(dst)
    governance.apply_migrations(target,backup_dir,migrations=MIGRATIONS,manifest_path=MANIFEST)
    app=ApplicationTarget(target)
    with closing(app.connect()) as conn,conn:
        conn.execute('BEGIN IMMEDIATE')
        owner=create_user(conn,'owner',admin=True)
        stamp=datetime.now(timezone.utc).isoformat()
        conn.executemany('INSERT INTO account_workspaces VALUES(?,?)',[(r[0],owner['workspace_id']) for r in conn.execute('SELECT id FROM accounts')])
        conn.executemany('INSERT INTO report_workspaces VALUES(?,?,?,NULL)',[(r[0],owner['workspace_id'],stamp) for r in conn.execute('SELECT report_id FROM reports')])
        conn.executemany('INSERT INTO material_workspaces VALUES(?,?,?,NULL)',[(r[0],owner['workspace_id'],stamp) for r in conn.execute('SELECT id FROM materials')])
    with closing(app.connect()) as conn:
        ids=[r[0] for r in conn.execute('SELECT id FROM notes ORDER BY id')]
    for note_id in ids:
        identity.record_identity(app,owner['subject'],note_id)
        metrics.capture_legacy(app,owner['subject'],note_id)
        materials.capture_legacy(app,owner['subject'],note_id)
    after=inventory_database(target,migrations=MIGRATIONS,manifest_path=MANIFEST)
    for name,data in before['tables'].items():
        if name!='schema_migrations' and data!=after['tables'].get(name):
            raise ValueError('Preserved source table changed: '+name)
    old_rows=before['tables']['schema_migrations']['rows']
    if not all(row in after['tables']['schema_migrations']['rows'] for row in old_rows):
        raise ValueError('Original migration ledger changed')
    if before!=inventory_database(source):raise ValueError('Source changed during adoption')
    return dict(origin='real-copy',source=str(source),target=str(target),source_semantic_sha256=before['semantic_sha256'],target_semantic_sha256=after['semantic_sha256'],owner=owner,schema_version=MIGRATIONS[-1].version)
