"""Immutable report snapshots and report history persistence."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional
from urllib.parse import parse_qsl, urlsplit


REPORT_TYPES = {"single", "matrix"}
GENERATION_MODES = {"local", "ai"}
REPORT_STATUSES = {"generating", "completed", "failed", "archived"}
SUPPORTED_REPORT_SCHEMA_VERSIONS = {1, 2}
SNAPSHOT_LIMITS = {
    "account_scope": 64 * 1024,
    "period": 16 * 1024,
    "configuration": 64 * 1024,
    "facts_snapshot": 2 * 1024 * 1024,
    "content_snapshot": 2 * 1024 * 1024,
    "error": 8 * 1024,
}

_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ABSOLUTE_PATH_PATTERN = re.compile(r"(?:^|\s)(?:/Users/|/home/|/var/|/private/|[A-Za-z]:[\\/])")
_URL_PATTERN = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_SENSITIVE_KEY_PARTS = {
    "token", "secret", "password", "cookie", "authorization", "auth_header",
    "api_key", "apikey", "access_key", "refresh_token", "database_path",
}
_SENSITIVE_QUERY_PARTS = {"token", "secret", "key", "auth", "signature", "password"}


class ReportServiceError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code

    def payload(self) -> dict:
        return {"code": self.code, "message": self.message}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _default_connect() -> sqlite3.Connection:
    from application_db import phase3_enabled
    if phase3_enabled():
        from access_control import report_connection
        return report_connection()
    import database

    return database.get_connection()


def _validate_enum(value: str, allowed: set, field: str) -> str:
    if value not in allowed:
        raise ReportServiceError("invalid_report_input", f"{field} 格式无效")
    return value


def _validate_report_id(report_id: str, *, field: str = "report_id") -> str:
    try:
        parsed = uuid.UUID(str(report_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ReportServiceError("invalid_report_id", f"{field} 格式无效") from exc
    if parsed.version != 4 or str(parsed) != str(report_id).lower():
        raise ReportServiceError("invalid_report_id", f"{field} 格式无效")
    return str(parsed)


def _validate_date(value: Optional[str], field: str) -> Optional[str]:
    if value is None or value == "":
        return None
    if not _DATE_PATTERN.fullmatch(str(value)):
        raise ReportServiceError("invalid_report_input", f"{field} 日期格式无效")
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise ReportServiceError("invalid_report_input", f"{field} 日期格式无效") from exc
    return value


def _key_is_sensitive(key: str) -> bool:
    normalized = str(key).strip().lower().replace("-", "_")
    return normalized in _SENSITIVE_KEY_PARTS or any(
        normalized.endswith(f"_{part}") for part in _SENSITIVE_KEY_PARTS
    )


def _string_is_unsafe(value: str) -> bool:
    stripped = value.strip()
    lowered = stripped.lower()
    if lowered.startswith("data:") or "base64," in lowered:
        return True
    if _ABSOLUTE_PATH_PATTERN.search(stripped):
        return True
    for url in _URL_PATTERN.findall(stripped):
        try:
            query_keys = {key.lower() for key, _ in parse_qsl(urlsplit(url).query, keep_blank_values=True)}
        except ValueError:
            return True
        if any(any(part in key for part in _SENSITIVE_QUERY_PARTS) for key in query_keys):
            return True
    return False


def _assert_safe_json(value: Any, path: str = "snapshot") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if _key_is_sensitive(key):
                raise ReportServiceError("unsafe_report_snapshot", f"{path} 包含敏感或不安全字段")
            _assert_safe_json(child, f"{path}.{key}")
        return
    if isinstance(value, list):
        for index, child in enumerate(value):
            _assert_safe_json(child, f"{path}[{index}]")
        return
    if isinstance(value, str) and _string_is_unsafe(value):
        raise ReportServiceError("unsafe_report_snapshot", f"{path} 包含敏感或不安全内容")
    if value is not None and not isinstance(value, (str, int, float, bool)):
        raise ReportServiceError("invalid_report_snapshot", f"{path} 数据格式异常")


def _serialize_json(name: str, value: Any, expected_type: type, *, max_bytes: Optional[int] = None) -> str:
    if not isinstance(value, expected_type):
        raise ReportServiceError("invalid_report_snapshot", f"{name} 数据格式异常")
    _assert_safe_json(value, name)
    try:
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ReportServiceError("invalid_report_snapshot", f"{name} 数据格式异常") from exc
    if len(encoded.encode("utf-8")) > (max_bytes if max_bytes is not None else SNAPSHOT_LIMITS[name]):
        raise ReportServiceError("report_snapshot_too_large", f"{name} 超出大小上限")
    return encoded


def _deserialize_json(raw: Optional[str], name: str, expected_type: type, *, nullable: bool = False):
    if raw is None and nullable:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ReportServiceError("report_snapshot_corrupt", "报告快照损坏，已停止加载", 422) from exc
    if not isinstance(value, expected_type):
        raise ReportServiceError("invalid_report_snapshot", "报告数据格式异常", 422)
    return value


class ReportService:
    def __init__(self, connect: Callable[[], sqlite3.Connection] = _default_connect):
        self.connect = connect

    @contextmanager
    def _connection(self):
        conn = self.connect()
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            conn.execute("SELECT 1 FROM reports LIMIT 0")
        except sqlite3.OperationalError as exc:
            conn.close()
            raise ReportServiceError(
                "report_migration_required",
                "报告历史尚未启用，请先按文档执行数据库迁移",
                503,
            ) from exc
        try:
            yield conn
        finally:
            conn.close()

    def create_report(
        self,
        *,
        report_type: str,
        generation_mode: str,
        title: str,
        account_scope: dict,
        period: dict,
        configuration: dict,
        business_rules_version: str,
        report_schema_version: int,
        application_version: str,
        source_report_id: Optional[str] = None,
    ) -> dict:
        _validate_enum(report_type, REPORT_TYPES, "report_type")
        _validate_enum(generation_mode, GENERATION_MODES, "generation_mode")
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200:
            raise ReportServiceError("invalid_report_input", "title 格式无效")
        if report_schema_version not in SUPPORTED_REPORT_SCHEMA_VERSIONS:
            raise ReportServiceError("unsupported_report_version", "报告版本暂不支持", 422)
        for value, field in (
            (business_rules_version, "business_rules_version"),
            (application_version, "application_version"),
        ):
            if not isinstance(value, str) or not value.strip() or len(value) > 100:
                raise ReportServiceError("invalid_report_input", f"{field} 格式无效")

        accounts = account_scope.get("accounts") if isinstance(account_scope, dict) else None
        minimum = 1 if report_type == "single" else 2
        if not isinstance(accounts, list) or len(accounts) < minimum:
            raise ReportServiceError("invalid_report_input", "账号范围格式无效")
        normalized_accounts = []
        seen_ids = set()
        for account in accounts:
            account_id = account.get("id") if isinstance(account, dict) else None
            name = account.get("name") if isinstance(account, dict) else None
            if not isinstance(account_id, int) or isinstance(account_id, bool) or account_id <= 0:
                raise ReportServiceError("invalid_report_input", "账号范围格式无效")
            if account_id in seen_ids or not isinstance(name, str) or not name.strip() or len(name) > 200:
                raise ReportServiceError("invalid_report_input", "账号范围格式无效")
            seen_ids.add(account_id)
            normalized_accounts.append({"id": account_id, "name": name.strip()})
        if report_type == "single" and len(normalized_accounts) != 1:
            raise ReportServiceError("invalid_report_input", "单账号报告只能包含一个账号")
        normalized_scope = dict(account_scope)
        normalized_scope["accounts"] = normalized_accounts

        if not isinstance(period, dict):
            raise ReportServiceError("invalid_report_input", "period 格式无效")
        date_from = _validate_date(period.get("dateFrom"), "dateFrom")
        date_to = _validate_date(period.get("dateTo"), "dateTo")
        if not date_from or not date_to or date_from > date_to:
            raise ReportServiceError("invalid_report_input", "报告时间范围无效")
        if period.get("timezone") != "Asia/Shanghai":
            raise ReportServiceError("invalid_report_input", "timezone 格式无效")

        scope_json = _serialize_json("account_scope", normalized_scope, dict)
        period_json = _serialize_json("period", period, dict)
        configuration_json = _serialize_json("configuration", configuration, dict)
        source_id = _validate_report_id(source_report_id, field="source_report_id") if source_report_id else None
        report_id = str(uuid.uuid4())
        created_at = _utc_now()

        with self._connection() as conn:
            if source_id and not conn.execute(
                "SELECT 1 FROM reports WHERE report_id=?", (source_id,)
            ).fetchone():
                raise ReportServiceError("source_report_not_found", "来源报告不存在", 404)
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    INSERT INTO reports (
                        report_id, report_type, generation_mode, status, title,
                        account_scope_json, period_json, configuration_json,
                        business_rules_version, report_schema_version,
                        application_version, source_report_id, created_at
                    ) VALUES (?, ?, ?, 'generating', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        report_id, report_type, generation_mode, title.strip(), scope_json,
                        period_json, configuration_json, business_rules_version,
                        report_schema_version, application_version, source_id, created_at,
                    ),
                )
                conn.executemany(
                    "INSERT INTO report_accounts(report_id, account_id, account_name_snapshot) VALUES (?, ?, ?)",
                    [(report_id, item["id"], item["name"]) for item in normalized_accounts],
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return self.get_report(report_id)

    def save_completed_local(self, report_id: str, document: dict, request_hash: str) -> dict:
        """Insert a complete local snapshot in one transaction; retry the same identity."""
        report_id = _validate_report_id(report_id)
        created, completed = document["create"], document["complete"]
        configuration = {**created["configuration"], "localRequest": {"digest": request_hash}}
        serialized = {
            "account_scope": _serialize_json("account_scope", created["accountScope"], dict),
            "period": _serialize_json("period", created["period"], dict),
            "configuration": _serialize_json("configuration", configuration, dict),
            "facts_snapshot": _serialize_json("facts_snapshot", completed["factsSnapshot"], dict),
            "content_snapshot": _serialize_json("content_snapshot", completed["contentSnapshot"], dict),
        }
        now = _utc_now()
        with self._connection() as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute("SELECT configuration_json FROM reports WHERE report_id=?", (report_id,)).fetchone()
                if existing:
                    digest = json.loads(existing["configuration_json"]).get("localRequest", {}).get("digest")
                    if digest != request_hash:
                        raise ReportServiceError("report_request_conflict", "同一生成请求不能更换账号或配置", 409)
                else:
                    conn.execute("""
                        INSERT INTO reports (report_id, report_type, generation_mode, status, title,
                            account_scope_json, period_json, configuration_json, facts_snapshot_json,
                            content_snapshot_json, business_rules_version, report_schema_version,
                            application_version, created_at, completed_at)
                        VALUES (?, 'single', 'local', 'completed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (report_id, created["title"], serialized["account_scope"], serialized["period"],
                          serialized["configuration"], serialized["facts_snapshot"], serialized["content_snapshot"],
                          created["businessRulesVersion"], created["reportSchemaVersion"], created["applicationVersion"], now, now))
                    conn.executemany("INSERT INTO report_accounts (report_id, account_id, account_name_snapshot) VALUES (?, ?, ?)",
                                     [(report_id, a["id"], a["name"]) for a in created["accountScope"]["accounts"]])
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return self.get_report(report_id, include_archived=True)

    def mark_report_completed(self, report_id: str, *, facts_snapshot: dict, content_snapshot: dict) -> dict:
        report_id = _validate_report_id(report_id)
        facts_json = _serialize_json("facts_snapshot", facts_snapshot, dict)
        content_json = _serialize_json("content_snapshot", content_snapshot, dict)
        completed_at = _utc_now()
        with self._connection() as conn:
            row = conn.execute("SELECT status FROM reports WHERE report_id=?", (report_id,)).fetchone()
            if not row:
                raise ReportServiceError("report_not_found", "报告不存在", 404)
            if row["status"] != "generating":
                raise ReportServiceError("report_immutable", "已完成或终止的报告不可修改", 409)
            conn.execute(
                """
                UPDATE reports
                SET status='completed', facts_snapshot_json=?, content_snapshot_json=?,
                    error_json=NULL, completed_at=?
                WHERE report_id=?
                """,
                (facts_json, content_json, completed_at, report_id),
            )
            conn.commit()
        return self.get_report(report_id)

    def mark_report_failed(self, report_id: str, safe_error: dict) -> dict:
        report_id = _validate_report_id(report_id)
        if not isinstance(safe_error, dict):
            raise ReportServiceError("invalid_report_input", "失败信息格式无效")
        error = {
            "code": str(safe_error.get("code") or "report_generation_failed")[:100],
            "message": str(safe_error.get("message") or "报告生成失败，请稍后重试")[:300],
            "category": str(safe_error.get("category") or "generation")[:100],
        }
        if any(_string_is_unsafe(value) for value in error.values()):
            error = {
                "code": "report_generation_failed",
                "message": "报告生成失败，请稍后重试",
                "category": "generation",
            }
        error_json = _serialize_json("error", error, dict)
        with self._connection() as conn:
            row = conn.execute("SELECT status FROM reports WHERE report_id=?", (report_id,)).fetchone()
            if not row:
                raise ReportServiceError("report_not_found", "报告不存在", 404)
            if row["status"] != "generating":
                raise ReportServiceError("invalid_report_state", "当前报告状态不允许标记失败", 409)
            conn.execute(
                "UPDATE reports SET status='failed', error_json=? WHERE report_id=?",
                (error_json, report_id),
            )
            conn.commit()
        return self.get_report(report_id)

    def get_report(self, report_id: str, *, include_archived: bool = False) -> dict:
        report_id = _validate_report_id(report_id)
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM reports WHERE report_id=?", (report_id,)).fetchone()
        if not row:
            raise ReportServiceError("report_not_found", "报告不存在", 404)
        if row["status"] == "archived" and not include_archived:
            raise ReportServiceError("report_archived", "报告已归档", 409)
        return self._row_to_report(row)

    def require_completed_report(self, report_id: str) -> dict:
        report = self.get_report(report_id)
        if report["status"] == "generating":
            raise ReportServiceError("report_generating", "报告仍在生成", 409)
        if report["status"] == "failed":
            raise ReportServiceError("report_failed", "报告生成失败", 409)
        if report["status"] != "completed":
            raise ReportServiceError("invalid_report_state", "报告状态异常", 409)
        return report

    def list_reports(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        report_type: Optional[str] = None,
        account_id: Optional[int] = None,
        status: Optional[str] = None,
        created_from: Optional[str] = None,
        created_to: Optional[str] = None,
    ) -> dict:
        if not isinstance(page, int) or page < 1 or not isinstance(page_size, int) or not 1 <= page_size <= 100:
            raise ReportServiceError("invalid_report_input", "分页参数格式无效")
        if report_type is not None:
            _validate_enum(report_type, REPORT_TYPES, "report_type")
        if status is not None:
            _validate_enum(status, REPORT_STATUSES, "status")
        if account_id is not None and (not isinstance(account_id, int) or account_id <= 0):
            raise ReportServiceError("invalid_report_input", "account_id 格式无效")
        created_from = _validate_date(created_from, "created_from")
        created_to = _validate_date(created_to, "created_to")
        if created_from and created_to and created_from > created_to:
            raise ReportServiceError("invalid_report_input", "生成日期范围无效")

        where = []
        params = []
        if status:
            where.append("r.status = ?")
            params.append(status)
        else:
            where.append("r.status != 'archived'")
        if report_type:
            where.append("r.report_type = ?")
            params.append(report_type)
        if account_id:
            where.append("EXISTS (SELECT 1 FROM report_accounts ra WHERE ra.report_id=r.report_id AND ra.account_id=?)")
            params.append(account_id)
        if created_from:
            where.append("substr(r.created_at, 1, 10) >= ?")
            params.append(created_from)
        if created_to:
            where.append("substr(r.created_at, 1, 10) <= ?")
            params.append(created_to)
        where_sql = " AND ".join(where)

        with self._connection() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM reports r WHERE {where_sql}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT r.* FROM reports r WHERE {where_sql} ORDER BY r.created_at DESC, r.report_id DESC LIMIT ? OFFSET ?",
                (*params, page_size, (page - 1) * page_size),
            ).fetchall()
        return {
            "items": [self._row_to_summary(row) for row in rows],
            "page": page,
            "pageSize": page_size,
            "total": total,
            "totalPages": (total + page_size - 1) // page_size,
        }

    def archive_report(self, report_id: str) -> dict:
        report_id = _validate_report_id(report_id)
        with self._connection() as conn:
            row = conn.execute("SELECT status FROM reports WHERE report_id=?", (report_id,)).fetchone()
            if not row:
                raise ReportServiceError("report_not_found", "报告不存在", 404)
            if row["status"] == "archived":
                return self.get_report(report_id, include_archived=True)
            conn.execute(
                "UPDATE reports SET status_before_archive=status, status='archived', archived_at=? WHERE report_id=?",
                (_utc_now(), report_id),
            )
            conn.commit()
        return self.get_report(report_id, include_archived=True)

    def restore_report(self, report_id: str) -> dict:
        report_id = _validate_report_id(report_id)
        with self._connection() as conn:
            row = conn.execute(
                "SELECT status, status_before_archive FROM reports WHERE report_id=?", (report_id,)
            ).fetchone()
            if not row:
                raise ReportServiceError("report_not_found", "报告不存在", 404)
            if row["status"] != "archived":
                raise ReportServiceError("invalid_report_state", "报告当前未归档", 409)
            restored_status = row["status_before_archive"] or "completed"
            conn.execute(
                "UPDATE reports SET status=?, status_before_archive=NULL, archived_at=NULL WHERE report_id=?",
                (restored_status, report_id),
            )
            conn.commit()
        return self.get_report(report_id)

    def _row_to_report(self, row: sqlite3.Row) -> dict:
        schema_version = int(row["report_schema_version"])
        if schema_version not in SUPPORTED_REPORT_SCHEMA_VERSIONS:
            raise ReportServiceError("unsupported_report_version", "报告版本暂不支持", 422)
        return {
            "reportId": row["report_id"],
            "reportType": row["report_type"],
            "generationMode": row["generation_mode"],
            "status": row["status"],
            "title": row["title"],
            "accountScope": _deserialize_json(row["account_scope_json"], "account_scope", dict),
            "period": _deserialize_json(row["period_json"], "period", dict),
            "configuration": _deserialize_json(row["configuration_json"], "configuration", dict),
            "factsSnapshot": _deserialize_json(row["facts_snapshot_json"], "facts_snapshot", dict, nullable=True),
            "contentSnapshot": _deserialize_json(row["content_snapshot_json"], "content_snapshot", dict, nullable=True),
            "error": _deserialize_json(row["error_json"], "error", dict, nullable=True),
            "businessRulesVersion": row["business_rules_version"],
            "reportSchemaVersion": schema_version,
            "applicationVersion": row["application_version"],
            "createdAt": row["created_at"],
            "completedAt": row["completed_at"],
            "archivedAt": row["archived_at"],
            "sourceReportId": row["source_report_id"],
        }

    def _row_to_summary(self, row: sqlite3.Row) -> dict:
        return {
            "reportId": row["report_id"],
            "reportType": row["report_type"],
            "generationMode": row["generation_mode"],
            "status": row["status"],
            "title": row["title"],
            "accountScope": _deserialize_json(row["account_scope_json"], "account_scope", dict),
            "period": _deserialize_json(row["period_json"], "period", dict),
            "businessRulesVersion": row["business_rules_version"],
            "reportSchemaVersion": int(row["report_schema_version"]),
            "applicationVersion": row["application_version"],
            "createdAt": row["created_at"],
            "completedAt": row["completed_at"],
            "archivedAt": row["archived_at"],
            "sourceReportId": row["source_report_id"],
        }
