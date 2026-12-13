"""Request-scoped read views and a narrow adapter for immutable report persistence.

Views constrain aggregate queries too. Business writes use explicit services;
only the report service's fixed SQL forms are admitted by ReportConnection.
"""
import re
from application_db import actor_required,current_target,live_actor
from pilot_identity import ResourceNotFound
from auth_service import now


class ScopedConnection:
    def __init__(self,*,reports=False):
        self.conn=current_target().connect()
        self.actor=actor_required();self.reports=reports
        self.conn.execute('BEGIN IMMEDIATE' if reports else 'BEGIN')
        try:
            actor=live_actor(self.conn,self.actor['subject'])
            self.workspace=actor['workspace_id']
            self.conn.create_function('app_workspace',0,lambda:self.workspace)
            predicates={
                'accounts':"id IN (SELECT account_id FROM main.account_workspaces WHERE workspace_id=app_workspace()) AND NOT EXISTS (SELECT 1 FROM main.resource_lifecycle l WHERE l.workspace_id=app_workspace() AND l.entity_type='account' AND l.entity_id=accounts.id AND l.removed_at IS NOT NULL)",
                'notes':"account_id IN (SELECT id FROM temp.accounts) AND NOT EXISTS (SELECT 1 FROM main.resource_lifecycle l WHERE l.workspace_id=app_workspace() AND l.entity_type='note' AND l.entity_id=notes.id AND l.removed_at IS NOT NULL)",
                'account_weekly':"account_id IN (SELECT id FROM temp.accounts)",
                'import_records':"account_id IN (SELECT id FROM temp.accounts)",
                'reports':"report_id IN (SELECT report_id FROM main.report_workspaces WHERE workspace_id=app_workspace())",
                'report_accounts':"report_id IN (SELECT report_id FROM temp.reports)",
                'materials':"id IN (SELECT material_id FROM main.material_workspaces WHERE workspace_id=app_workspace())",
            }
            for table,predicate in predicates.items():
                self.conn.execute(f'CREATE TEMP VIEW {table} AS SELECT * FROM main.{table} WHERE {predicate}')
        except Exception:
            self.conn.close();raise

    @property
    def row_factory(self):return self.conn.row_factory
    @row_factory.setter
    def row_factory(self,value):self.conn.row_factory=value
    @property
    def in_transaction(self):return self.conn.in_transaction
    def commit(self):return self.conn.commit()
    def rollback(self):return self.conn.rollback()
    def close(self):return self.conn.close()
    def __enter__(self):return self
    def __exit__(self,*args):return self.conn.__exit__(*args)

    def execute(self,sql,params=()):
        normalized=' '.join(sql.split())
        upper=normalized.upper()
        if upper.startswith('PRAGMA '):
            if upper in ('PRAGMA FOREIGN_KEYS = ON','PRAGMA FOREIGN_KEYS=ON','PRAGMA DATABASE_LIST'):
                return self.conn.execute(sql,params)
            raise PermissionError('Unapproved scoped pragma')
        if upper.startswith('BEGIN'):
            if self.conn.in_transaction:return self.conn.execute('SELECT 1')
            result=self.conn.execute(sql,params);live_actor(self.conn,self.actor['subject']);return result
        if not self.conn.in_transaction:self.conn.execute('BEGIN IMMEDIATE' if self.reports else 'BEGIN')
        live_actor(self.conn,self.actor['subject'])
        if upper.startswith('SELECT '):
            if re.search(r'\bMAIN\s*\.',upper):raise PermissionError('Scoped reads cannot bypass views')
            return self.conn.execute(sql,params)
        if self.reports:
            insert=re.match(r'INSERT INTO (reports|report_accounts)\s*\(',normalized,re.I)
            if insert:
                table=insert.group(1).lower()
                if table=='report_accounts':
                    report_id,account_id=params[:2]
                    if not self.conn.execute('SELECT 1 FROM temp.reports WHERE report_id=?',(report_id,)).fetchone():raise ResourceNotFound()
                    if not self.conn.execute('SELECT 1 FROM temp.accounts WHERE id=?',(account_id,)).fetchone():raise ResourceNotFound()
                else:
                    # Explicit allowlist: service SQL always starts with report_id.
                    columns=normalized.split('(',1)[1].split(')',1)[0].replace(' ','').split(',')
                    if columns[0]!='report_id':raise PermissionError('Unrecognized report insert')
                    # Source report is in the same scoped workspace, when supplied.
                    if 'source_report_id' in columns:
                        # Existing create_report binds this as the penultimate value.
                        source_id=params[-2]
                        if source_id and not self.conn.execute('SELECT 1 FROM temp.reports WHERE report_id=?',(source_id,)).fetchone():raise ResourceNotFound()
                rewritten=re.sub(r'INSERT\s+INTO\s+'+table,r'INSERT INTO main.'+table,sql,count=1,flags=re.I)
                cursor=self.conn.execute(rewritten,params)
                if table=='reports':
                    self.conn.execute('INSERT INTO report_workspaces VALUES(?,?,?,?)',(params[0],self.workspace,now(),self.actor['user_id']))
                return cursor
            if re.match(r'UPDATE reports SET ',normalized,re.I) and re.search(r'WHERE report_id\s*=\s*\?$',normalized,re.I):
                if not self.conn.execute('SELECT 1 FROM temp.reports WHERE report_id=?',(params[-1],)).fetchone():raise ResourceNotFound()
                return self.conn.execute(re.sub(r'UPDATE\s+reports',r'UPDATE main.reports',sql,count=1,flags=re.I),params)
        raise PermissionError('Business writes require the application transaction service')

    def executemany(self,sql,values):
        cursor=None
        for value in values:cursor=self.execute(sql,value)
        return cursor


def reader():return ScopedConnection()
def report_connection():return ScopedConnection(reports=True)
