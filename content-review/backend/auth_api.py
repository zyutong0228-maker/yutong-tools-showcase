"""Application HTTP authentication, local bootstrap, user admin and lifecycle."""
from contextlib import closing
from pathlib import Path
import hmac
import json
import secrets
from fastapi import APIRouter,Request,Response,HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel,StrictBool
import settings
from application_db import ACTOR,current_target,actor_required,transaction,live_actor
import auth_service as auth
from application_service import removed_resources,lifecycle
from security_config import get_allowed_origins

BOOTSTRAP_FILE=settings.DATA_DIR/'backups'/'phase3-bootstrap.json'


class Login(BaseModel):
    username:str='owner'
    password:str


class Setup(Login):
    bootstrap_token:str


class PasswordChange(BaseModel):
    old_password:str
    new_password:str


class Enabled(BaseModel):enabled:StrictBool


class PasswordReset(BaseModel):new_password:str


def create_bootstrap(target):
    """Local admin operation. Returns a file path; never emits the nonce."""
    with closing(target.connect()) as conn:
        if conn.execute('SELECT 1 FROM auth_credentials WHERE is_admin=1 AND password_hash IS NOT NULL').fetchone():
            raise ValueError('Owner already initialized')
    BOOTSTRAP_FILE.parent.mkdir(parents=True,exist_ok=True)
    payload=dict(format_version=1,target=str(target.path.resolve()),bootstrap_token=secrets.token_urlsafe(32))
    import os
    descriptor=os.open(BOOTSTRAP_FILE,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(descriptor,'w') as file:json.dump(payload,file)
    return BOOTSTRAP_FILE


def install(app,boot_id):
    router=APIRouter()
    public={'/api/auth/status','/api/auth/login','/api/auth/setup'}
    messages={'login_failed':'用户名或密码不正确','login_limited':'尝试次数较多，请15分钟后重试',
              'password_length':'密码需为8至512个字符','csrf_failed':'请求校验失败，请刷新后重试','auth_required':'请先登录'}
    @app.exception_handler(auth.AuthError)
    async def auth_error(request,exc):
        return JSONResponse(status_code=exc.status,content={'code':exc.code,'detail':messages.get(exc.code,'登录操作未完成')})

    @app.middleware('http')
    async def session_boundary(request,call_next):
        if not request.url.path.startswith('/api/') or request.method=='OPTIONS':return await call_next(request)
        try:
            write=request.method not in {'GET','HEAD','OPTIONS'}
            if write:
                origin=request.headers.get('origin')
                allowed=set(get_allowed_origins())
                # Same-origin is accepted only on the configured loopback service.
                base=str(request.base_url).rstrip('/')
                if request.url.hostname in {'127.0.0.1','localhost','::1'}:allowed.add(base)
                if not origin or origin not in allowed:raise auth.AuthError('csrf_failed',403)
            token=request.cookies.get(auth.COOKIE)
            actor=None
            if request.url.path not in public:
                actor=auth.resolve(current_target(),token,csrf=request.headers.get('x-csrf-token','') if write else None)
                expected=request.headers.get('x-user-scope')
                if expected and expected!=actor['user_id']:raise auth.AuthError('auth_required')
            elif request.url.path=='/api/auth/status' and token:
                try:actor=auth.resolve(current_target(),token)
                except auth.AuthError:pass
            context=ACTOR.set(actor)
            try:
                response=await call_next(request)
                response.headers['Cache-Control']='no-store'
                return response
            finally:ACTOR.reset(context)
        except auth.AuthError as exc:
            return JSONResponse(status_code=exc.status,content={'code':exc.code,'detail':messages.get(exc.code,'登录操作未完成')})

    @router.get('/api/auth/status')
    def status():
        actor=ACTOR.get()
        with closing(current_target().connect()) as conn:
            setup=not conn.execute('SELECT 1 FROM auth_credentials WHERE is_admin=1 AND password_hash IS NOT NULL').fetchone()
        return dict(auth_enabled=True,phase3=True,server_boot_id=boot_id,authenticated=bool(actor),setup_required=setup,
                    user={k:actor[k] for k in ('login_name','user_id','is_admin')} if actor else None)

    @router.post('/api/auth/login')
    def login(body:Login,request:Request,response:Response):
        token,csrf=auth.login(current_target(),body.username,body.password,request.client.host if request.client else 'unknown')
        secure=request.url.scheme=='https'
        response.set_cookie(auth.COOKIE,token,httponly=True,secure=secure,samesite='strict',max_age=7*86400,path='/')
        response.set_cookie(auth.CSRF_COOKIE,csrf,httponly=False,secure=secure,samesite='strict',max_age=7*86400,path='/')
        return {'ok':True,'phase3':True}

    @router.post('/api/auth/setup')
    def setup(body:Setup,request:Request):
        if not request.client or request.client.host not in {'127.0.0.1','::1'}:raise auth.AuthError('setup_unavailable',403)
        try:proof=json.loads(BOOTSTRAP_FILE.read_text())
        except (OSError,ValueError):raise auth.AuthError('setup_unavailable',403)
        if proof.get('consumed') or proof.get('target')!=str(current_target().path.resolve()) or not hmac.compare_digest(str(proof.get('bootstrap_token','')),body.bootstrap_token):raise auth.AuthError('setup_unavailable',403)
        auth.validate_password(body.password)
        with closing(current_target().connect()) as conn,conn:
            conn.execute('BEGIN IMMEDIATE')
            row=conn.execute('SELECT user_id FROM auth_credentials WHERE is_admin=1 AND password_hash IS NULL AND login_name=?',(body.username,)).fetchone()
            if not row:raise auth.AuthError('setup_unavailable',403)
            conn.execute('UPDATE auth_credentials SET password_hash=?,updated_at=? WHERE user_id=?',(auth.HASHER.hash(body.password),auth.now(),row[0]))
        # No token remains reusable even if this file update fails: DB gate is authoritative.
        BOOTSTRAP_FILE.write_text(json.dumps({'format_version':1,'consumed':True,'target':proof['target']}))
        return {'ok':True}

    @router.post('/api/auth/logout')
    def logout(response:Response):
        auth.revoke(current_target(),actor_required())
        response.delete_cookie(auth.COOKIE);response.delete_cookie(auth.CSRF_COOKIE)
        return {'ok':True}

    @router.post('/api/auth/password')
    def password(body:PasswordChange):
        auth.change_password(current_target(),actor_required(),body.old_password,body.new_password)
        return {'ok':True}

    def admin(conn):
        actor=actor_required();who=live_actor(conn,actor['subject'])
        if not who['is_admin']:raise HTTPException(403,'仅管理员可管理登录账号')
        return who

    @router.get('/api/auth/users')
    def users():
        with transaction() as conn:
            admin(conn)
            return {'users':[dict(r) for r in conn.execute('SELECT user_id,login_name,enabled,is_admin FROM auth_credentials ORDER BY login_name')]}

    @router.post('/api/auth/users')
    def add_user(body:Login):
        with transaction(write=True) as conn:
            admin(conn)
            if conn.execute('SELECT 1 FROM auth_credentials WHERE login_name=?',(body.username,)).fetchone():raise HTTPException(409,'用户名已使用')
            user=auth.create_user(conn,body.username,body.password)
        return {'user_id':user['user_id'],'login_name':user['login_name']}

    @router.patch('/api/auth/users/{user_id}')
    def set_enabled(user_id:str,body:Enabled):
        with transaction(write=True) as conn:
            who=admin(conn)
            if user_id==who['user_id']:raise HTTPException(409,'不能停用当前管理员')
            if not conn.execute('SELECT 1 FROM auth_credentials WHERE user_id=?',(user_id,)).fetchone():raise HTTPException(404,'用户不存在')
            conn.execute('UPDATE auth_credentials SET enabled=?,updated_at=? WHERE user_id=?',(int(body.enabled),auth.now(),user_id))
            conn.execute('UPDATE auth_sessions SET revoked_at=? WHERE user_id=?',(auth.now(),user_id))
        return {'ok':True}

    @router.post('/api/auth/users/{user_id}/password')
    def reset_password(user_id:str,body:PasswordReset):
        auth.validate_password(body.new_password)
        with transaction(write=True) as conn:
            admin(conn)
            if not conn.execute('SELECT 1 FROM auth_credentials WHERE user_id=?',(user_id,)).fetchone():raise HTTPException(404,'用户不存在')
            conn.execute('UPDATE auth_credentials SET password_hash=?,updated_at=? WHERE user_id=?',(auth.HASHER.hash(body.new_password),auth.now(),user_id))
            conn.execute('UPDATE auth_sessions SET revoked_at=? WHERE user_id=?',(auth.now(),user_id))
        return {'ok':True}

    @router.get('/api/import/batches')
    def batches(account_id:int):
        import pilot_imports
        return {'batches':pilot_imports.list_batches(current_target(),actor_required()['subject'],account_id)[-30:][::-1]}

    @router.get('/api/import/batches/{batch_id}')
    def batch(batch_id:str,account_id:int):
        import pilot_imports
        from application_imports import present
        import database
        data=pilot_imports.read_preview(current_target(),actor_required()['subject'],account_id,batch_id)
        return present(database.get_account(account_id),data)

    @router.get('/api/removed')
    def removed():return {'items':removed_resources()}

    @router.post('/api/removed/{kind}/{entity_id}/restore')
    def restore(kind:str,entity_id:int):
        lifecycle(kind,entity_id,False);return {'ok':True}

    app.include_router(router)
