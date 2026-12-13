"""Read-only logical inventory. Hash values with SQLite types, never emit contents."""

from contextlib import closing
import hashlib
import json
import sqlite3
from pathlib import Path

from db_governance import (
    DatabaseGovernanceError, _existing_database, _status_on_connection, _validated_manifest,
)
from db_migrations import MIGRATIONS


def _quote(name):
    return '"' + name.replace('"', '""') + '"'


def _typed(value):
    if value is None:
        return ["null", None]
    if isinstance(value, bytes):
        return ["blob", value.hex()]
    if isinstance(value, int):
        return ["integer", str(value)]
    if isinstance(value, float):
        return ["real", value.hex()]
    return ["text", value]


def _digest(value):
    return hashlib.sha256(json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()


def inventory_database(path, *, migrations=MIGRATIONS, manifest_path=None):
    database = Path(path).expanduser().resolve()
    manifest = _validated_manifest(migrations, manifest_path)
    try:
        with closing(_existing_database(database)) as conn:
            conn.execute("BEGIN")
            status = _status_on_connection(conn, database, migrations, manifest)
            check = [row[0] for row in conn.execute("PRAGMA quick_check")]
            if check != ["ok"]:
                raise DatabaseGovernanceError("清单生成失败：quick_check 未通过")
            schema = [dict(row) for row in conn.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
            )]
            tables = {}
            for obj in schema:
                if obj["type"] != "table":
                    continue
                name = obj["name"]
                columns = [dict(row) for row in conn.execute(f"PRAGMA table_xinfo({_quote(name)})")]
                names = [column["name"] for column in columns if column["hidden"] != 1]
                keys = [column["name"] for column in sorted(columns, key=lambda c: c["pk"]) if column["pk"]]
                stats = {column: {"null": 0, "zero": 0, "negative": 0} for column in names}
                rows = []
                seen = set()
                stable = bool(keys)
                for row in conn.execute(f"SELECT {', '.join(map(_quote, names))} FROM {_quote(name)}"):
                    values = dict(zip(names, row))
                    digest = _digest({key: _typed(value) for key, value in values.items()})
                    key_values = [_typed(values[key]) for key in keys]
                    identity = _digest(key_values) if keys else digest
                    if identity in seen or any(values[key] is None for key in keys):
                        stable = False
                    seen.add(identity)
                    rows.append({"id_sha256": identity, "sha256": digest})
                    for column, value in values.items():
                        stats[column]["null"] += value is None
                        if isinstance(value, (int, float)):
                            stats[column]["zero"] += value == 0
                            stats[column]["negative"] += value < 0
                if not stable:
                    rows = [{"sha256": row["sha256"]} for row in rows]
                rows.sort(key=lambda row: (row.get("id_sha256", ""), row["sha256"]))
                tables[name] = {
                    "columns": columns, "primary_key": keys,
                    "identity_mode": "primary_key_hash" if stable else "row_multiset",
                    "count": len(rows), "fields": stats, "rows": rows,
                    "sha256": _digest(rows),
                }
            payload = {
                "format_version": 1, "schema_version": status.current_version,
                "migration_manifest_sha256": _digest(manifest),
                "schema": schema, "tables": tables,
                "foreign_key_violations": [list(row) for row in conn.execute("PRAGMA foreign_key_check")],
            }
            return {**payload, "semantic_sha256": _digest(payload)}
    except sqlite3.Error as exc:
        raise DatabaseGovernanceError("清单生成失败：SQLite 无法读取一致性快照") from exc
