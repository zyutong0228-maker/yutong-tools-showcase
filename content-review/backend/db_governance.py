"""Auditable SQLite migration, backup, restore, and discovery helpers."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence

from db_migrations import MIGRATIONS, Migration
from migration_integrity import validate_manifest, migration_checksum
import settings


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BACKUP_DIR = PROJECT_ROOT / "data" / "backups"
BACKUP_DIR_ENV = "FUPAN_BACKUP_DIR"


def live_database_path() -> Path:
    return Path(settings.DB_PATH).resolve()


class DatabaseGovernanceError(RuntimeError):
    pass


@dataclass(frozen=True)
class DatabaseStatus:
    database: Path
    current_version: int
    latest_version: int
    pending: tuple[Migration, ...]
    applied: tuple[dict, ...]


def _existing_database(path: os.PathLike | str, *, writable: bool = False) -> sqlite3.Connection:
    database = Path(path).expanduser().resolve()
    if not database.is_file():
        raise DatabaseGovernanceError(f"数据库文件不存在：{database}")
    if database.stat().st_size == 0:
        raise DatabaseGovernanceError(f"数据库文件为 0 字节，已拒绝使用：{database}")
    mode = "rw" if writable else "ro"
    try:
        conn = sqlite3.connect(f"{database.as_uri()}?mode={mode}", uri=True, timeout=0)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.Error as exc:
        raise DatabaseGovernanceError(f"无法打开数据库：{exc}") from exc


def quick_check(path: os.PathLike | str) -> str:
    try:
        with closing(_existing_database(path)) as conn:
            rows = conn.execute("PRAGMA quick_check").fetchall()
    except sqlite3.Error as exc:
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            raise DatabaseGovernanceError("目标数据库正在被占用，无法取得安全恢复锁") from exc
        raise DatabaseGovernanceError(f"SQLite quick_check 无法执行：{exc}") from exc
    result = "; ".join(str(row[0]) for row in rows)
    if result.lower() != "ok":
        raise DatabaseGovernanceError(f"SQLite quick_check 未通过：{result}")
    return result


def schema_version(path: os.PathLike | str) -> int:
    with closing(_existing_database(path)) as conn:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _validate_registry(migrations: Sequence[Migration]) -> None:
    versions = [item.version for item in migrations]
    if versions != sorted(set(versions)) or any(version <= 0 for version in versions):
        raise DatabaseGovernanceError("迁移版本号必须为唯一、递增的正整数")
    if versions and versions != list(range(1, versions[-1] + 1)):
        raise DatabaseGovernanceError("迁移版本号必须连续")


def _validated_manifest(migrations=MIGRATIONS, manifest_path=None):
    try:
        # Custom runners are also used for fault injection against the default ledger.
        return validate_manifest(migrations, manifest_path) if manifest_path else validate_manifest()
    except (ValueError, KeyError, TypeError, OSError) as exc:
        raise DatabaseGovernanceError(f"迁移冻结清单校验失败：{exc}") from exc


def _status_on_connection(conn, database, migrations, manifest):
    current = int(conn.execute("PRAGMA user_version").fetchone()[0])
    latest = migrations[-1].version if migrations else 0
    if current < 0 or current > latest:
        raise DatabaseGovernanceError(f"数据库版本 {current} 超出当前工具支持范围 0..{latest}")
    table_exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    try:
        applied = tuple(dict(row) for row in conn.execute(
            "SELECT version, name, applied_at, checksum FROM schema_migrations ORDER BY version"
        )) if table_exists else ()
    except sqlite3.Error as exc:
        raise DatabaseGovernanceError("迁移账本结构无法识别") from exc
    if bool(table_exists) != (current > 0):
        raise DatabaseGovernanceError("迁移账本与 user_version 不一致")
    if [record["version"] for record in applied] != list(range(1, current + 1)):
        raise DatabaseGovernanceError("迁移账本版本缺项或与 user_version 不一致")
    known = {item.version: item for item in migrations}
    for record in applied:
        expected = known[record["version"]]
        if expected.name != record["name"]:
            raise DatabaseGovernanceError("迁移执行记录与当前注册表不一致")
        if record["checksum"] != migration_checksum(expected, manifest):
            raise DatabaseGovernanceError(f"迁移 {expected.version} 账本摘要不一致")
    pending = tuple(item for item in migrations if item.version > current)
    return DatabaseStatus(database, current, latest, pending, applied)


def get_status(
    path: os.PathLike | str, migrations: Sequence[Migration] = MIGRATIONS, *, manifest_path=None,
) -> DatabaseStatus:
    _validate_registry(migrations)
    manifest = _validated_manifest(migrations, manifest_path)
    database = Path(path).expanduser().resolve()
    with closing(_existing_database(database)) as conn:
        conn.execute("BEGIN")
        return _status_on_connection(conn, database, migrations, manifest)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def backup_dir(override: os.PathLike | str | None = None) -> Path:
    configured = override or os.environ.get(BACKUP_DIR_ENV)
    return Path(configured).expanduser().resolve() if configured else DEFAULT_BACKUP_DIR.resolve()


def create_backup(
    source: os.PathLike | str,
    destination_dir: os.PathLike | str | None = None,
    *,
    label: str = "manual",
) -> tuple[Path, Path, dict]:
    source_path = Path(source).expanduser().resolve()
    current_version = schema_version(source_path)
    target_dir = backup_dir(destination_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
    safe_label = "".join(char if char.isalnum() or char in "-_" else "_" for char in label)
    target = target_dir / f"{stamp}_{source_path.stem}_v{current_version}_{safe_label}.db"
    partial = target.with_suffix(".db.partial")
    metadata_path = target.with_suffix(".db.json")
    try:
        with closing(_existing_database(source_path)) as source_conn, closing(sqlite3.connect(partial)) as target_conn:
            source_conn.backup(target_conn)
        check = quick_check(partial)
        # Metadata must describe the copied snapshot, not an earlier source read.
        current_version = schema_version(partial)
        target = target_dir / f"{stamp}_{source_path.stem}_v{current_version}_{safe_label}.db"
        metadata_path = target.with_suffix(".db.json")
        size = partial.stat().st_size
        if size <= 0:
            raise DatabaseGovernanceError("备份文件大小异常")
        digest = _sha256(partial)
        os.replace(partial, target)
        metadata = {
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source_database": str(source_path),
            "schema_version": current_version,
            "file_size": size,
            "sha256": digest,
            "quick_check": check,
            "backup_file": target.name,
            "label": label,
        }
        metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return target, metadata_path, metadata
    except Exception:
        partial.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        metadata_path.unlink(missing_ok=True)
        raise


def verify_backup(path: os.PathLike | str) -> dict:
    backup = Path(path).expanduser().resolve()
    if not backup.is_file():
        raise DatabaseGovernanceError(f"备份文件不存在：{backup}")
    metadata_path = backup.with_suffix(backup.suffix + ".json")
    if not metadata_path.is_file():
        raise DatabaseGovernanceError(f"备份元数据不存在：{metadata_path}")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DatabaseGovernanceError(f"备份元数据无法读取：{exc}") from exc
    if metadata.get("backup_file") != backup.name:
        raise DatabaseGovernanceError("备份元数据中的文件名不匹配")
    if metadata.get("file_size") != backup.stat().st_size:
        raise DatabaseGovernanceError("备份文件大小与元数据不一致")
    if metadata.get("sha256") != _sha256(backup):
        raise DatabaseGovernanceError("备份 SHA-256 校验失败")
    check = quick_check(backup)
    version = schema_version(backup)
    if not isinstance(metadata.get("schema_version"), int) or metadata["schema_version"] != version:
        raise DatabaseGovernanceError("备份 schema 版本无法识别或与元数据不一致")
    result = dict(metadata)
    result["quick_check"] = check
    return result


def apply_migrations(
    path: os.PathLike | str,
    destination_dir: os.PathLike | str | None = None,
    *,
    migrations: Sequence[Migration] = MIGRATIONS,
    manifest_path=None,
) -> tuple[DatabaseStatus, Path | None]:
    status = get_status(path, migrations, manifest_path=manifest_path)
    if not status.pending:
        return status, None
    backup, _, _ = create_backup(status.database, destination_dir, label="pre_migration")
    with closing(_existing_database(status.database, writable=True)) as conn:
        for migration in status.pending:
            try:
                conn.execute("BEGIN IMMEDIATE")
                # Recheck after taking the write lock: another administrator may have
                # migrated since the pre-backup status read.
                locked = _status_on_connection(conn, status.database, migrations, _validated_manifest(migrations, manifest_path))
                if migration.version <= locked.current_version:
                    conn.rollback()
                    continue
                migration.up(conn)
                checksum = migration_checksum(migration, _validated_manifest(migrations, manifest_path))
                conn.execute(
                    "INSERT INTO schema_migrations(version, name, applied_at, checksum) "
                    "VALUES (?, ?, ?, ?)",
                    (migration.version, migration.name, datetime.now(timezone.utc).isoformat(), checksum),
                )
                conn.execute(f"PRAGMA user_version = {migration.version}")
                conn.commit()
            except Exception as exc:
                conn.rollback()
                raise DatabaseGovernanceError(
                    f"迁移 {migration.version} {migration.name} 失败，事务已回滚：{exc}"
                ) from exc
    quick_check(status.database)
    return get_status(status.database, migrations, manifest_path=manifest_path), backup


def restore_backup(
    backup_path: os.PathLike | str,
    target_path: os.PathLike | str,
    destination_dir: os.PathLike | str | None = None,
    *,
    confirm: bool = False,
) -> dict:
    metadata = verify_backup(backup_path)
    target = Path(target_path).expanduser().resolve()
    if not target.is_file():
        raise DatabaseGovernanceError(f"目标数据库不存在，已拒绝恢复：{target}")
    quick_check(target)
    if not confirm:
        return {"dry_run": True, "target": str(target), "backup": str(Path(backup_path).resolve()), "metadata": metadata}
    probe = _existing_database(target, writable=True)
    try:
        try:
            probe.execute("BEGIN EXCLUSIVE")
            probe.rollback()
        except sqlite3.Error as exc:
            raise DatabaseGovernanceError("目标数据库正在被占用，无法取得安全恢复锁") from exc
    finally:
        probe.close()
    safety_backup, _, _ = create_backup(target, destination_dir, label="pre_restore")
    temp_path: Path | None = None
    lock_conn: sqlite3.Connection | None = None
    try:
        lock_conn = _existing_database(target, writable=True)
        try:
            lock_conn.execute("BEGIN EXCLUSIVE")
        except sqlite3.Error as exc:
            raise DatabaseGovernanceError("目标数据库正在被占用，无法取得安全恢复锁") from exc
        descriptor, temp_name = tempfile.mkstemp(prefix=f".{target.name}.restore-", dir=target.parent)
        os.close(descriptor)
        temp_path = Path(temp_name)
        with closing(_existing_database(backup_path)) as source_conn, closing(sqlite3.connect(temp_path)) as temp_conn:
            source_conn.backup(temp_conn)
        quick_check(temp_path)
        if schema_version(temp_path) != metadata["schema_version"]:
            raise DatabaseGovernanceError("恢复临时文件的 schema 版本不一致")
        lock_conn.rollback()
        lock_conn.close()
        lock_conn = None
        os.replace(temp_path, target)
        temp_path = None
        quick_check(target)
        return {"dry_run": False, "target": str(target), "backup": str(Path(backup_path).resolve()), "safety_backup": str(safety_backup)}
    finally:
        if lock_conn is not None:
            lock_conn.rollback()
            lock_conn.close()
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def discover_databases(root: os.PathLike | str, active: os.PathLike | str) -> list[dict]:
    root_path = Path(root).expanduser().resolve()
    active_path = Path(active).expanduser().resolve()
    results = []
    for candidate in sorted({*root_path.rglob("*.db"), *root_path.rglob("*.sqlite"), *root_path.rglob("*.sqlite3")}):
        if any(part in {".git", "node_modules", "venv", ".venv"} for part in candidate.parts):
            continue
        size = candidate.stat().st_size
        if candidate.resolve() == active_path:
            category = "current_active"
        elif size == 0:
            category = "zero_byte_warning"
        elif "backup" in candidate.name.lower() or "before" in candidate.name.lower():
            category = "possible_historical_backup"
        else:
            category = "unknown_warning"
        results.append({"path": str(candidate.resolve()), "size": size, "category": category})
    return results
