"""Frozen migration content manifest; legacy ledger values remain unchanged."""

import hashlib
import json
import inspect
from pathlib import Path

from db_migrations import MIGRATIONS

MANIFEST_PATH = Path(__file__).with_name("migration_manifest.json")


def validate_manifest(migrations=MIGRATIONS, manifest_path=None):
    manifest_path = Path(manifest_path) if manifest_path else MANIFEST_PATH
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("format_version") != 1:
        raise ValueError("迁移冻结清单格式不支持")
    entries = manifest["migrations"]
    if [(entry["version"], entry["name"]) for entry in entries] != [
        (migration.version, migration.name) for migration in migrations
    ]:
        raise ValueError("迁移冻结清单与注册表不一致")
    root = manifest_path.parent
    for entry, migration in zip(entries, migrations):
        implementation = entry["implementation"]
        if (implementation["module"], implementation["function"]) != (
            migration.up.__module__, migration.up.__qualname__
        ):
            raise ValueError(f"迁移 {migration.version} 实现入口不一致")
        actual = hashlib.sha256(inspect.getsource(migration.up).encode("utf-8")).hexdigest()
        if actual != implementation["sha256"]:
            raise ValueError(f"迁移 {migration.version} 内容摘要不一致：实现正文")
        dependencies = entry["dependencies"]
        if not isinstance(dependencies, dict):
            raise ValueError("迁移依赖清单必须为对象")
        for filename, expected in dependencies.items():
            path = (root / filename).resolve()
            if not path.is_relative_to(root.resolve()):
                raise ValueError("迁移依赖路径越界")
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            if actual != expected:
                raise ValueError(f"迁移 {migration.version} 内容摘要不一致：{filename}")
        expected_algorithm = "legacy-name-v1" if migration.version <= 2 else "content-v1"
        if entry["ledger_algorithm"] != expected_algorithm:
            raise ValueError(f"迁移 {migration.version} 账本算法不一致")
    return entries


def migration_checksum(migration, entries):
    if migration.version <= 2:
        return hashlib.sha256(f"{migration.version}:{migration.name}".encode()).hexdigest()
    entry = next((item for item in entries if item["version"] == migration.version), None)
    if entry is None:
        raise ValueError(f"迁移 {migration.version} 未纳入冻结清单")
    payload = json.dumps(entry, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode()).hexdigest()
