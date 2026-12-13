#!/usr/bin/env python3
"""Command line database governance for Fupan v2."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from db_inventory import inventory_database  # noqa: E402

from db_governance import (  # noqa: E402
    DatabaseGovernanceError,
    apply_migrations,
    create_backup,
    discover_databases,
    get_status,
    live_database_path,
    restore_backup,
    verify_backup,
)


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(description="复盘神器 v2 SQLite 迁移、备份与恢复工具")
    command.add_argument("--database", default=None, help="数据库路径，默认取项目当前数据库")
    command.add_argument("--application", action="store_true", help="显式使用正式 v7–v10 注册表（不替代副本转换）")
    command.add_argument("--backup-dir", help="备份目录，也可使用 FUPAN_BACKUP_DIR")
    sub = command.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="查看 schema 版本和迁移计划")
    migrate = sub.add_parser("migrate", help="显式执行迁移")
    migrate.add_argument("--dry-run", action="store_true", help="只显示计划")
    migrate.add_argument("--confirm-live-database", action="store_true", help="允许迁移项目当前数据库")
    sub.add_parser("inventory", help="只读生成非正式库的逐 ID 摘要清单（必须指定 --database）")
    sub.add_parser("backup", help="创建手动备份")
    check = sub.add_parser("check-backup", help="校验备份")
    check.add_argument("backup_file")
    restore = sub.add_parser("restore", help="预检或恢复备份")
    restore.add_argument("backup_file")
    restore.add_argument("--confirm", action="store_true", help="执行恢复，省略时仅预检")
    restore.add_argument("--confirm-live-database", action="store_true", help="允许恢复项目当前数据库")
    scan = sub.add_parser("discover", help="识别候选数据库文件")
    scan.add_argument("--root", default=str(ROOT), help="扫描根目录")
    return command


def ensure_live_confirmation(database: Path, confirmed: bool, action: str) -> None:
    if database.resolve() == live_database_path() and not confirmed:
        raise DatabaseGovernanceError(f"{action}项目当前数据库需要 --confirm-live-database")


def registry_options(application=False):
    if application:
        from application_migrations import MIGRATIONS, MANIFEST
        return dict(migrations=MIGRATIONS,manifest_path=MANIFEST)
    return {}


def status_payload(database: Path, application=False) -> dict:
    state = get_status(database, **registry_options(application))
    return {
        "database": str(state.database),
        "current_version": state.current_version,
        "latest_version": state.latest_version,
        "pending": [{"version": item.version, "name": item.name} for item in state.pending],
        "applied": list(state.applied),
    }


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    database = Path(args.database).expanduser().resolve() if args.database else live_database_path()
    try:
        if args.command == "status":
            result = status_payload(database, args.application)
        elif args.command == "migrate":
            if args.dry_run:
                result = {"dry_run": True, **status_payload(database, args.application)}
            else:
                ensure_live_confirmation(database, args.confirm_live_database, "迁移")
                if args.application and status_payload(database, True)["current_version"] < 9:
                    raise DatabaseGovernanceError("正式模型须使用 phase3_admin.py adopt-copy 完整转换，不能仅升级结构")
                state, backup = apply_migrations(database, args.backup_dir, **registry_options(args.application))
                result = {"dry_run": False, "backup": str(backup) if backup else None, **status_payload(state.database, args.application)}
        elif args.command == "inventory":
            protected = (ROOT / "data" / "database").resolve()
            if not args.database or database == live_database_path() or database.is_relative_to(protected):
                raise DatabaseGovernanceError("清单工具必须显式指定正式库目录以外的副本或合成库")
            result = inventory_database(database, **registry_options(args.application))
        elif args.command == "backup":
            backup, metadata, details = create_backup(database, args.backup_dir)
            result = {"backup": str(backup), "metadata_file": str(metadata), "details": details}
        elif args.command == "check-backup":
            result = verify_backup(args.backup_file)
        elif args.command == "restore":
            if args.confirm:
                ensure_live_confirmation(database, args.confirm_live_database, "恢复")
            if args.application:
                from application_recovery import restore_application
                result = restore_application(args.backup_file, database, args.backup_dir, confirm=args.confirm)
            else:
                result = restore_backup(args.backup_file, database, args.backup_dir, confirm=args.confirm)
        else:
            result = {"active_database": str(database), "candidates": discover_databases(args.root, database)}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (DatabaseGovernanceError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
