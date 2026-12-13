#!/usr/bin/env python3
"""Explicit local adoption/bootstrap/password recovery; never emits credentials."""
import argparse
from contextlib import closing
import getpass
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT/'backend'))


def main():
    parser=argparse.ArgumentParser(description='阶段3本机副本与登录管理；密码仅交互输入')
    sub=parser.add_subparsers(dest='command',required=True)
    adoption=sub.add_parser('adopt-copy')
    adoption.add_argument('--source',required=True);adoption.add_argument('--target',required=True)
    adoption.add_argument('--backup-dir',required=True);adoption.add_argument('--proof',required=True)
    bootstrap=sub.add_parser('bootstrap');bootstrap.add_argument('--database',required=True)
    reset=sub.add_parser('reset-password');reset.add_argument('--database',required=True);reset.add_argument('--username',required=True)
    args=parser.parse_args()
    from application_db import ApplicationTarget
    if args.command=='adopt-copy':
        from phase3_transition import adopt_copy
        proof=Path(args.proof).resolve()
        if proof.exists():raise ValueError('来源记录已存在，拒绝覆盖')
        result=adopt_copy(args.source,args.target,args.backup_dir)
        with proof.open('x',encoding='utf-8') as out:json.dump(result,out,ensure_ascii=False,indent=2)
        print('副本转换完成；证明保存在指定文件。')
    elif args.command=='bootstrap':
        from auth_api import create_bootstrap
        print('本机初始化文件：',create_bootstrap(ApplicationTarget(Path(args.database))))
    else:
        if not sys.stdin.isatty():raise ValueError('密码恢复必须由本人在本机交互终端执行')
        from auth_service import HASHER,validate_password,now
        target=ApplicationTarget(Path(args.database))
        with closing(target.connect()) as conn:
            if not conn.execute('SELECT 1 FROM auth_credentials WHERE login_name=?',(args.username,)).fetchone():raise ValueError('用户不存在')
        password=getpass.getpass('新密码（至少8字符）：');validate_password(password)
        if password!=getpass.getpass('再次输入新密码：'):raise ValueError('两次密码不一致')
        with closing(target.connect()) as conn,conn:
            conn.execute('BEGIN IMMEDIATE')
            row=conn.execute('SELECT user_id FROM auth_credentials WHERE login_name=?',(args.username,)).fetchone()
            if row is None:raise ValueError('用户不存在')
            stamp=now();conn.execute('UPDATE auth_credentials SET password_hash=?,updated_at=? WHERE user_id=?',(HASHER.hash(password),stamp,row[0]))
            conn.execute('UPDATE auth_sessions SET revoked_at=? WHERE user_id=?',(stamp,row[0]))
        print('密码已重置，旧登录已撤销。')


if __name__=='__main__':
    try:main()
    except (ValueError,OSError) as exc:
        print(str(exc),file=sys.stderr);sys.exit(1)
