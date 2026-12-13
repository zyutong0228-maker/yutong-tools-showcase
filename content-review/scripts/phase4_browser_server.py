"""Disposable fictional browser server, fake provider only, port 8001."""
import os,sys,tempfile,json,re,time
from pathlib import Path
from contextlib import closing
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
# Test fixtures live in backend/tests since A6.
sys.path.insert(1,str(Path(__file__).resolve().parents[1]/'backend'/'tests'))
os.environ['FUPAN_RUNTIME_FILE']='/tmp/fupan-phase4-unused-runtime'
from test_application_foundation import application_fixture
root=Path(tempfile.mkdtemp(prefix='fupan-phase4-browser-'))
target,proof=application_fixture(root)
with closing(target.connect()) as conn,conn:
    conn.execute("UPDATE notes SET title='虚构算术练习笔记',views=100,likes=10,saves=5,comments=2,impressions=200 WHERE id=1")
    conn.execute("INSERT INTO accounts(id,name) VALUES(2,'虚构第二账号')")
    conn.execute('INSERT INTO account_workspaces VALUES(?,?)',(2,proof['owner']['workspace_id']))
    conn.execute("INSERT INTO notes(id,account_id,title,publish_date,views,likes,saves,comments) VALUES(2,2,'虚构阅读笔记','2026-09-01',80,8,3,1)")
import settings
settings.DB_PATH=target.path;settings.PHASE3_ENABLED=True;settings.APPLICATION_TARGET_PATH=None
import ai_router
calls=[]
def provider(task,messages,**kwargs):
    calls.append(task)
    (root/'calls.json').write_text(json.dumps(calls))
    time.sleep(1)
    if (root/'fail-provider').exists() and (root/'fail-provider').read_text() == 'timeout':
        return dict(ok=False,error_type='timeout')
    claim=dict(claimId='fixture-title',claimType='fact',text='标题文本已读取',capability='titleTextObservation',accountId='1',noteIds=['1'],evidenceQuote=None)
    payload=dict(goal='核对标题事实',claims=[claim],limitations=['虚构边界替身验收'])
    if task=='note_deep_analysis':
        text=messages[-1]['content']
        mode=re.search(r'"diagnosis_mode":\s*"([^"]+)"',text)
        payload=dict(trustRulesVersion='p28f-v1',diagnosis_mode=mode.group(1) if mode else '轻量诊断',claims=[claim],limitations=['当前材料不支持因果归因'])
    return dict(ok=True,content=json.dumps(payload,ensure_ascii=False),provider='fictional',model='fixture',usage={'total_tokens':12})
ai_router.run_ai_task=provider
Path('/tmp/fupan-phase4-browser-root').write_text(str(root))
from main import create_app
import uvicorn
uvicorn.run(create_app(start_generation_worker=True),host='127.0.0.1',port=8001)
