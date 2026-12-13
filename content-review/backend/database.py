import sqlite3
import re
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import settings
from data_contract import (
    json_safe_raw_value,
    parse_nonnegative_integer,
    parse_percentage,
    parse_publish_date,
    split_publish_date_text,
    summarize_actions,
)

# 数据库路径统一来自 settings（单一来源），可用 FUPAN_DB_PATH 环境变量覆盖

def _application_mode():
    from application_db import phase3_enabled
    return phase3_enabled()


def get_connection():
    from application_db import phase3_enabled
    if phase3_enabled():
        from access_control import reader
        return reader()
    p = Path(settings.DB_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_connection()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            xhs_id TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now', 'localtime'))
        );

        CREATE TABLE IF NOT EXISTS account_weekly (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            week_date TEXT NOT NULL,
            followers INTEGER DEFAULT 0,
            new_followers INTEGER DEFAULT 0,
            total_likes INTEGER DEFAULT 0,
            total_saves INTEGER DEFAULT 0,
            total_comments INTEGER DEFAULT 0,
            profile_visits INTEGER DEFAULT 0,
            notes_count INTEGER DEFAULT 0,
            impressions INTEGER DEFAULT 0,
            views INTEGER DEFAULT 0,
            cover_click_rate REAL DEFAULT 0,
            FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE,
            UNIQUE(account_id, week_date)
        );

        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            publish_date TEXT NOT NULL,
            publish_at TEXT DEFAULT '',
            content_type TEXT DEFAULT '',
            impressions INTEGER DEFAULT 0,
            views INTEGER DEFAULT 0,
            cover_click_rate REAL DEFAULT 0,
            likes INTEGER DEFAULT 0,
            comments INTEGER DEFAULT 0,
            saves INTEGER DEFAULT 0,
            new_followers INTEGER DEFAULT 0,
            shares INTEGER DEFAULT 0,
            avg_view_duration INTEGER DEFAULT 0,
            danmaku INTEGER DEFAULT 0,
            record_date TEXT DEFAULT (datetime('now', 'localtime')),
            is_hidden INTEGER DEFAULT 0,
            private_messages INTEGER DEFAULT 0,
            content TEXT DEFAULT '',
            topic TEXT DEFAULT '',
            hook TEXT DEFAULT '',
            cover_url TEXT DEFAULT '',
            FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS import_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            account_name_snapshot TEXT DEFAULT '',
            mode TEXT NOT NULL,
            source_name TEXT DEFAULT '',
            total_count INTEGER DEFAULT 0,
            inserted_count INTEGER DEFAULT 0,
            updated_count INTEGER DEFAULT 0,
            skipped_count INTEGER DEFAULT 0,
            failed_count INTEGER DEFAULT 0,
            missing_dates INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now', 'localtime')),
            FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
        );
    """)
    note_columns = {row[1] for row in conn.execute("PRAGMA table_info(notes)").fetchall()}
    if "publish_at" not in note_columns:
        conn.execute("ALTER TABLE notes ADD COLUMN publish_at TEXT DEFAULT ''")
    conn.commit()
    conn.close()


# ── 账号管理 ──

def add_account(name, xhs_id=""):
    if _application_mode():
        from application_service import create_account
        return create_account(name,xhs_id)
    conn = get_connection()
    cursor = conn.execute(
        "INSERT INTO accounts (name, xhs_id) VALUES (?, ?)",
        (name, xhs_id),
    )
    conn.commit()
    account_id = cursor.lastrowid
    conn.close()
    return account_id


def get_accounts():
    conn = get_connection()
    rows = conn.execute("SELECT * FROM accounts ORDER BY id").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_account(account_id, name, xhs_id):
    if _application_mode():
        from application_service import update_account as write
        return write(account_id,name,xhs_id)
    conn = get_connection()
    conn.execute(
        "UPDATE accounts SET name = ?, xhs_id = ? WHERE id = ?",
        (name, xhs_id, account_id),
    )
    conn.commit()
    conn.close()


def delete_account(account_id):
    if _application_mode():
        from application_service import lifecycle
        return lifecycle('account',account_id,True)
    conn = get_connection()
    conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
    conn.commit()
    conn.close()


# ── 账号周数据 ──

def add_weekly_data(account_id, week_date, followers, new_followers,
                    total_likes, total_saves, total_comments,
                    profile_visits, notes_count,
                    impressions=0, views=0, cover_click_rate=0):
    if _application_mode():
        from application_service import weekly_write
        return weekly_write(account_id,week_date,(followers,new_followers,total_likes,total_saves,total_comments,profile_visits,notes_count,impressions,views,cover_click_rate))
    conn = get_connection()
    conn.execute("""
        INSERT OR REPLACE INTO account_weekly
        (account_id, week_date, followers, new_followers, total_likes,
         total_saves, total_comments, profile_visits, notes_count,
         impressions, views, cover_click_rate)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (account_id, week_date, followers, new_followers,
          total_likes, total_saves, total_comments, profile_visits, notes_count,
          impressions, views, cover_click_rate))
    conn.commit()
    conn.close()


def get_weekly_data(account_id=None, start_date=None, end_date=None):
    conn = get_connection()
    query = """
        SELECT w.*, a.name as account_name
        FROM account_weekly w
        JOIN accounts a ON w.account_id = a.id
        WHERE 1=1
    """
    params = []
    if account_id:
        query += " AND w.account_id = ?"
        params.append(account_id)
    if start_date:
        query += " AND w.week_date >= ?"
        params.append(start_date)
    if end_date:
        query += " AND w.week_date <= ?"
        params.append(end_date)
    query += " ORDER BY w.week_date DESC"
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _parse_date_key(value):
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _format_date_key(value):
    if not value:
        return ""
    return value.strftime("%Y-%m-%d")


def _latest_daily_trend_anchor(conn, account_ids=None):
    query = """
        SELECT MAX(n.publish_date) AS max_date
        FROM notes n
        WHERE COALESCE(n.is_hidden, 0) = 0
          AND n.publish_date IS NOT NULL
          AND n.publish_date != ''
    """
    params = []
    if account_ids:
        placeholders = ','.join('?' * len(account_ids))
        query += f" AND n.account_id IN ({placeholders})"
        params.extend(account_ids)
    row = conn.execute(query, params).fetchone()
    return _parse_date_key(row["max_date"] if row else None)


def get_daily_trend(account_ids=None, days=7, start_date=None, end_date=None):
    """按 publish_date 聚合；week_date 仅为兼容别名，不是账号周周期。

    days=0/None 默认 7 天，负值最少 1 天；显式范围优先。
    """
    conn = get_connection()
    safe_days = max(int(days or 7), 1)
    explicit_start = _parse_date_key(start_date)
    explicit_end = _parse_date_key(end_date)
    anchor = _latest_daily_trend_anchor(conn, account_ids)
    if explicit_start or explicit_end:
        start = explicit_start
        end = explicit_end
    elif anchor:
        end = anchor
        start = anchor - timedelta(days=safe_days - 1)
    else:
        conn.close()
        return []

    query = """
        SELECT
            n.publish_date as week_date,
            n.account_id,
            a.name as account_name,
            SUM(n.views) as views,
            SUM(n.likes) as total_likes,
            SUM(n.saves) as total_saves,
            SUM(n.comments) as total_comments,
            SUM(n.new_followers) as new_followers,
            AVG(n.cover_click_rate) as cover_click_rate
        FROM notes n
        JOIN accounts a ON n.account_id = a.id
        WHERE COALESCE(n.is_hidden, 0) = 0
          AND n.publish_date IS NOT NULL
          AND n.publish_date != ''
    """
    params = []
    if start:
        query += " AND n.publish_date >= ?"
        params.append(_format_date_key(start))
    if end:
        query += " AND n.publish_date <= ?"
        params.append(_format_date_key(end))

    if account_ids:
        placeholders = ','.join('?' * len(account_ids))
        query += f" AND n.account_id IN ({placeholders})"
        params.extend(account_ids)

    query += " GROUP BY n.publish_date, n.account_id ORDER BY n.publish_date ASC"

    rows = conn.execute(query, params).fetchall()
    result = []
    for r in rows:
        d = dict(r)
        # 把 new_followers 映射为 followers，让 TrendChart 可以直接用
        d['followers'] = d.get('new_followers', 0) or 0
        # cover_click_rate 可能是 None
        if d.get('cover_click_rate') is None:
            d['cover_click_rate'] = 0
        result.append(d)
    conn.close()
    return result


def delete_weekly_data(record_id):
    if _application_mode():
        from application_service import weekly_remove
        return weekly_remove(record_id)
    conn = get_connection()
    conn.execute("DELETE FROM account_weekly WHERE id = ?", (record_id,))
    conn.commit()
    conn.close()


# ── 笔记数据 ──

def add_note(account_id, title, publish_date, views, likes, saves, comments,
             content_type="", impressions=0, cover_click_rate=0,
             new_followers=0, shares=0, avg_view_duration=0, danmaku=0,
             content="", topic="", hook="", cover_url="", publish_at=""):
    conn = get_connection()
    cursor = conn.execute("""
        INSERT INTO notes (account_id, title, publish_date, publish_at, views, likes, saves, comments,
                           content_type, impressions, cover_click_rate,
                           new_followers, shares, avg_view_duration, danmaku,
                           content, topic, hook, cover_url)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (account_id, title, publish_date, publish_at, views, likes, saves, comments,
          content_type, impressions, cover_click_rate,
          new_followers, shares, avg_view_duration, danmaku,
          content, topic, hook, cover_url))
    conn.commit()
    note_id = cursor.lastrowid
    conn.close()
    return note_id


def get_notes(account_id=None, sort_by="views", limit=50, include_hidden=False, sort_order="desc",
              start_date=None, end_date=None, offset=0):
    conn = get_connection()
    allowed_sorts = {"views", "likes", "saves", "comments", "publish_date", "publish_at",
                      "impressions", "shares", "new_followers", "record_date"}
    if sort_by not in allowed_sorts:
        sort_by = "views"
    direction = "ASC" if str(sort_order).lower() == "asc" else "DESC"
    query = f"""
        SELECT n.*, a.name as account_name
        FROM notes n
        JOIN accounts a ON n.account_id = a.id
        WHERE 1=1
    """
    params = []
    if not include_hidden:
        query += " AND COALESCE(n.is_hidden, 0) = 0"
    if account_id:
        query += " AND n.account_id = ?"
        params.append(account_id)
    if start_date:
        query += " AND n.publish_date >= ?"
        params.append(start_date)
    if end_date:
        query += " AND n.publish_date <= ?"
        params.append(end_date)
    if sort_by == "record_date":
        query += " ORDER BY n.record_date DESC, n.publish_date DESC, n.id DESC LIMIT ? OFFSET ?"
    else:
        query += f" ORDER BY n.{sort_by} {direction}, n.id {direction} LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return [_hydrate_note_material_fields(dict(r)) for r in rows]


def get_notes_count(account_id=None, include_hidden=False, start_date=None, end_date=None):
    conn = get_connection()
    query = """
        SELECT COUNT(*) AS total
        FROM notes n
        WHERE 1=1
    """
    params = []
    if not include_hidden:
        query += " AND COALESCE(n.is_hidden, 0) = 0"
    if account_id:
        query += " AND n.account_id = ?"
        params.append(account_id)
    if start_date:
        query += " AND n.publish_date >= ?"
        params.append(start_date)
    if end_date:
        query += " AND n.publish_date <= ?"
        params.append(end_date)
    row = conn.execute(query, params).fetchone()
    conn.close()
    return row["total"] if row else 0


def get_note_by_id(note_id):
    conn = get_connection()
    row = conn.execute("""
        SELECT n.*, a.name as account_name
        FROM notes n
        JOIN accounts a ON n.account_id = a.id
        WHERE n.id = ?
    """, (note_id,)).fetchone()
    conn.close()
    return _hydrate_note_material_fields(dict(row)) if row else None


def hide_note(note_id):
    if _application_mode():
        from application_service import update_note
        return update_note(note_id,{'is_hidden':1})
    conn = get_connection()
    conn.execute("UPDATE notes SET is_hidden = 1 WHERE id = ?", (note_id,))
    conn.commit()
    conn.close()


def unhide_note(note_id):
    if _application_mode():
        from application_service import update_note
        return update_note(note_id,{'is_hidden':0})
    conn = get_connection()
    conn.execute("UPDATE notes SET is_hidden = 0 WHERE id = ?", (note_id,))
    conn.commit()
    conn.close()


def delete_note(note_id):
    if _application_mode():
        from application_service import lifecycle
        return lifecycle('note',note_id,True)
    conn = get_connection()
    conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
    conn.commit()
    conn.close()


def update_note_content(note_id, content):
    if _application_mode():
        from application_service import update_note
        return update_note(note_id,{'content':content})
    conn = get_connection()
    conn.execute("UPDATE notes SET content = ? WHERE id = ?", (content, note_id))
    conn.commit()
    conn.close()


def update_note_fields(note_id, content=None, cover_url=None):
    if _application_mode():
        from application_service import update_note
        values={k:v for k,v in {'content':content,'cover_url':cover_url}.items() if v is not None}
        if values:update_note(note_id,values)
        return get_note_by_id(note_id)
    fields = []
    values = []
    if content is not None:
        fields.append("content = ?")
        values.append(content)
    if cover_url is not None:
        fields.append("cover_url = ?")
        values.append(cover_url)
    if not fields:
        return get_note_by_id(note_id)

    conn = get_connection()
    values.append(note_id)
    conn.execute(f"UPDATE notes SET {', '.join(fields)} WHERE id = ?", values)
    conn.commit()
    conn.close()
    return get_note_by_id(note_id)


def update_note_topic(note_id, topic, hook):
    if _application_mode():
        from application_service import update_note
        return update_note(note_id,{'topic':topic,'hook':hook})
    conn = get_connection()
    conn.execute("UPDATE notes SET topic = ?, hook = ? WHERE id = ?", (topic, hook, note_id))
    conn.commit()
    conn.close()


def update_note_pm(note_id, pm_count):
    if _application_mode():
        from application_service import update_note
        return update_note(note_id,{'private_messages':pm_count})
    conn = get_connection()
    conn.execute("UPDATE notes SET private_messages = ? WHERE id = ?", (pm_count, note_id))
    conn.commit()
    conn.close()


# ── 导入 ──

def _is_valid_publish_date(value):
    """判断 value 是否是有效日期"""
    if value is None:
        return False
    s = str(value).strip()
    invalid = {'', 'nan', 'NaN', 'NaT', 'null', 'undefined', '-', 'None', 'none'}
    if s.lower() in {v.lower() for v in invalid}:
        return False
    return True


# 发布日期字段优先级：越靠前越优先使用
_PUBLISH_DATE_FIELD_PRIORITY = [
    # 中文高优先级（真实发布日期语义）
    '首次发布时间',
    '发布时间',
    '发布日期',
    '笔记发布时间',
    '发布于',
    '发布时间戳',
    # 通用时间/日期（语义较弱，靠后）
    '时间',
    '日期',
    '笔记日期',
    # 英文字段
    'publish_date',
    'publishDate',
    'publish_time',
    'publish_time_text',
    'publishedAt',
    'published_at',
    'noteDate',
    'note_date',
    'date',
    'time',
]

# 明确禁止用作发布日期的字段
_PUBLISH_DATE_FIELD_DENYLIST = {
    'record_date', 'recorddate',
    'created_at', 'createdat', 'create_time', 'createtime', '创建时间',
    'updated_at', 'updatedat', 'update_time', 'updatetime', '更新时间',
    'import_time', 'importtime', '导入时间',
}


def _normalize_field_key(key):
    """字段名标准化：去空格、下划线、连字符、转小写"""
    return str(key).strip().lower().replace(' ', '').replace('_', '').replace('-', '')


def _find_publish_date_field(row):
    """按优先级从行数据中找到发布日期字段名（仅返回有有效值的字段）"""
    keys = row.index.tolist() if hasattr(row, 'index') else list(row.keys())
    normalized = {}
    for k in keys:
        nk = _normalize_field_key(k)
        if nk not in _PUBLISH_DATE_FIELD_DENYLIST:
            normalized[nk] = k

    for candidate in _PUBLISH_DATE_FIELD_PRIORITY:
        nk = _normalize_field_key(candidate)
        if nk in normalized:
            field = normalized[nk]
            if _is_valid_publish_date(row.get(field, '')):
                return field
    return None


def _excel_date_to_ymd(num):
    """Excel 日期序列号转 YYYY-MM-DD（兼容 1900 闰年 bug）"""
    try:
        # Excel 以 1899-12-30 为 0 天（兼容 Windows Excel）
        base = datetime(1899, 12, 30)
        dt = base + timedelta(days=float(num))
        return dt.strftime("%Y-%m-%d")
    except (ValueError, OverflowError, TypeError):
        return ''


def _excel_datetime_to_iso(num):
    try:
        base = datetime(1899, 12, 30)
        dt = base + timedelta(days=float(num))
        if dt.hour == 0 and dt.minute == 0 and dt.second == 0:
            return ''
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OverflowError, TypeError):
        return ''


def _parse_xhs_date(date_str, reference_year=None):
    """解析多种日期格式为 YYYY-MM-DD；无法可靠解析时返回空字符串"""
    if not _is_valid_publish_date(date_str):
        return ''

    s = str(date_str).strip()

    # 1) Excel 日期序列号（1 ~ 50000）
    if re.match(r'^\d+(\.\d+)?$', s):
        try:
            num = float(s)
            if 1 < num < 50000:
                return _excel_date_to_ymd(num)
        except (ValueError, TypeError):
            pass

    # 2) 年月日 + 可选时间
    ymd_patterns = [
        (r'^(\d{4})[-/](\d{1,2})[-/](\d{1,2})\s+\d{1,2}:\d{2}(?::\d{2})?$', '%Y-%m-%d'),
        (r'^(\d{4})[-.](\d{1,2})[-.](\d{1,2})\s+\d{1,2}:\d{2}(?::\d{2})?$', '%Y-%m-%d'),
        (r'^(\d{4})年(\d{1,2})月(\d{1,2})日\s+\d{1,2}:\d{2}(?::\d{2})?$', '%Y年%m月%d日'),
        (r'^(\d{4})年(\d{1,2})月(\d{1,2})日(\d{1,2})时(\d{1,2})分(?:(\d{1,2})秒)?$', '%Y年%m月%d日'),
        (r'^(\d{4})年(\d{1,2})月(\d{1,2})日$', '%Y年%m月%d日'),
        (r'^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$', '%Y-%m-%d'),
        (r'^(\d{4})[-.](\d{1,2})[-.](\d{1,2})$', '%Y-%m-%d'),
    ]
    for pattern, _ in ymd_patterns:
        m = re.match(pattern, s)
        if m:
            try:
                y, mth, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
                dt = datetime(y, mth, d)
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                continue

    # 3) 纯月-日：只有存在可靠锚点时才允许推断
    md_match = re.match(r'^(\d{1,2})[-/](\d{1,2})$', s)
    if md_match:
        try:
            if reference_year is None:
                return ''
            year = reference_year
            mth, d = int(md_match.group(1)), int(md_match.group(2))
            dt = datetime(year, mth, d)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            pass

    # 4) 兜底：尝试 pandas 自动解析
    try:
        import pandas as pd
        dt = pd.to_datetime(s, errors='coerce')
        if pd.notna(dt):
            return dt.strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        pass

    return ''


def _parse_xhs_publish_at(date_str, reference_year=None):
    if not _is_valid_publish_date(date_str):
        return ''

    s = str(date_str).strip()

    if re.match(r'^\d+(\.\d+)?$', s):
        try:
            num = float(s)
            if 1 < num < 50000:
                return _excel_datetime_to_iso(num)
        except (ValueError, TypeError):
            pass

    ymd_time_match = re.match(
        r'^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})[ T]+(\d{1,2}):(\d{2})(?::(\d{2}))?$',
        s
    )
    if ymd_time_match:
        try:
            y = int(ymd_time_match.group(1))
            mth = int(ymd_time_match.group(2))
            d = int(ymd_time_match.group(3))
            hour = int(ymd_time_match.group(4))
            minute = int(ymd_time_match.group(5))
            second = int(ymd_time_match.group(6) or 0)
            return datetime(y, mth, d, hour, minute, second).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            return ''

    zh_time_match = re.match(
        r'^(\d{4})年(\d{1,2})月(\d{1,2})日\s*(\d{1,2})时(\d{1,2})分?(?:(\d{1,2})秒)?$',
        s
    )
    if zh_time_match:
        try:
            y = int(zh_time_match.group(1))
            mth = int(zh_time_match.group(2))
            d = int(zh_time_match.group(3))
            hour = int(zh_time_match.group(4))
            minute = int(zh_time_match.group(5))
            second = int(zh_time_match.group(6) or 0)
            return datetime(y, mth, d, hour, minute, second).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            return ''

    if ':' not in s and '时' not in s:
        return ''

    try:
        import pandas as pd
        dt = pd.to_datetime(s, errors='coerce')
        if pd.notna(dt) and (dt.hour != 0 or dt.minute != 0 or dt.second != 0):
            return dt.strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        pass

    return ''


def _safe_int(val, default=0):
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return default


def _safe_float(val, default=0.0):
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def _is_missing_metric_value(val):
    if val is None:
        return True
    text = str(val).strip()
    return text.lower() in {'', 'nan', 'nat', 'null', 'undefined', '-', 'none'}


def safe_int_or_none(val):
    if _is_missing_metric_value(val):
        return None
    try:
        return int(float(val))
    except (ValueError, TypeError, OverflowError):
        return None


def safe_float_or_none(val):
    if _is_missing_metric_value(val):
        return None
    try:
        return float(val)
    except (ValueError, TypeError, OverflowError):
        return None


def get_account(account_id):
    conn = get_connection()
    row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def get_cover_status(cover_url):
    if not cover_url or str(cover_url).strip() == '':
        return 'empty'
    url = str(cover_url).strip().lower()
    if not (url.startswith('http://') or url.startswith('https://')):
        return 'invalid_url'
    if 'xhscdn.com' in url or 'xiaohongshu' in url:
        return 'xhs_cdn_warning'
    return 'valid_url'


def add_import_record(account_id, account_name_snapshot, mode, source_name,
                      total_count, inserted_count, updated_count, skipped_count,
                      failed_count, missing_dates, conn=None):
    owns_connection = conn is None
    if owns_connection:
        conn = get_connection()
    cursor = conn.execute("""
        INSERT INTO import_records
        (account_id, account_name_snapshot, mode, source_name, total_count,
         inserted_count, updated_count, skipped_count, failed_count, missing_dates)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (account_id, account_name_snapshot, mode, source_name, total_count,
          inserted_count, updated_count, skipped_count, failed_count, missing_dates))
    record_id = cursor.lastrowid
    if owns_connection:
        conn.commit()
        conn.close()
    return record_id


def parse_notes_from_excel(account_id, file_path_or_buffer, overwrite=False):
    import io
    import pandas as pd

    excel_source = bytes(file_path_or_buffer) if isinstance(file_path_or_buffer, (bytes, bytearray)) else file_path_or_buffer

    def read_excel(**kwargs):
        if isinstance(excel_source, bytes):
            return pd.read_excel(io.BytesIO(excel_source), **kwargs)
        if hasattr(excel_source, "seek"):
            excel_source.seek(0)
        return pd.read_excel(excel_source, **kwargs)

    df = read_excel(header=None)

    header_row = None
    for i in range(min(5, len(df))):
        row_values = [str(v).strip() for v in df.iloc[i].values]
        if "笔记标题" in row_values:
            header_row = i
            break

    if header_row is None:
        return [], {"total_count": 0, "valid_count": 0, "warning_count": 0, "error_count": 0,
                    "missing_date_count": 0, "xhs_cdn_cover_count": 0, "empty_cover_count": 0,
                    "duplicate_count": 0}

    df = read_excel(header=header_row)
    df.columns = [str(c).strip() for c in df.columns]

    conn = get_connection()
    existing_rows = conn.execute(
        "SELECT id, title, publish_date FROM notes WHERE account_id = ?", (account_id,)
    ).fetchall()
    conn.close()

    existing_by_identity = {}
    anchor_dates = []
    for existing_row in existing_rows:
        normalized = normalize_note_title(existing_row[1])
        record = {"id": existing_row[0], "publish_date": existing_row[2] or ""}
        if record["publish_date"]:
            existing_by_identity.setdefault((normalized, record["publish_date"]), []).append(record)
            try:
                anchor_dates.append(datetime.strptime(record["publish_date"], "%Y-%m-%d").date())
            except ValueError:
                pass
    anchor_date = max(anchor_dates) if anchor_dates else None

    items = []
    seen_identities = set()

    for idx, row in df.iterrows():
        title = str(row.get("笔记标题", "")).strip()
        row_number = int(idx) + header_row + 2
        errors = []
        if not title or title == "nan":
            title = "未提供标题"
            errors.append({"row_number": row_number, "field": "笔记标题", "raw_value": json_safe_raw_value(row.get("笔记标题", "")), "reason": "标题为空"})

        publish_date_field = _find_publish_date_field(row)
        raw_publish_date = row.get(publish_date_field, "") if publish_date_field else ""
        date_result = parse_publish_date(raw_publish_date, anchor_date=anchor_date)
        publish_date = date_result.value or ""
        publish_at = _parse_xhs_publish_at(raw_publish_date) if date_result.state in ("valid", "inferred") else ""

        cover_url = ""
        cover_status = get_cover_status(cover_url)

        warnings = []
        if date_result.state in ("missing", "review"):
            warnings.append(date_result.reason)
        elif date_result.state == "invalid":
            errors.append({"row_number": row_number, "field": publish_date_field or "发布日期", "raw_value": json_safe_raw_value(raw_publish_date), "reason": date_result.reason})
        elif date_result.state == "inferred":
            warnings.append(date_result.reason)

        parsed_data = {"content_type": str(row.get("体裁", "")).strip()}
        count_fields = {
            "impressions": ("曝光", row.get("曝光")),
            "views": ("观看量", row.get("观看量", row.get("阅读量"))),
            "likes": ("点赞", row.get("点赞")),
            "comments": ("评论", row.get("评论")),
            "saves": ("收藏", row.get("收藏")),
            "new_followers": ("涨粉", row.get("涨粉")),
            "shares": ("分享", row.get("分享")),
            "avg_view_duration": ("人均观看时长", row.get("人均观看时长")),
            "danmaku": ("弹幕", row.get("弹幕")),
        }
        for key, (field_name, raw_value) in count_fields.items():
            result = parse_nonnegative_integer(raw_value)
            parsed_data[key] = result.value
            if result.state == "invalid":
                errors.append({"row_number": row_number, "field": field_name, "raw_value": json_safe_raw_value(raw_value), "reason": result.reason})
        percentage = parse_percentage(
            row.get("封面点击率"),
            field_contract="note_cover_click_rate_fraction",
        )
        parsed_data["cover_click_rate"] = percentage.value
        if percentage.state == "invalid":
            errors.append({"row_number": row_number, "field": "封面点击率", "raw_value": json_safe_raw_value(row.get("封面点击率")), "reason": percentage.reason})

        normalized_title = normalize_note_title(title)
        identity = (normalized_title, publish_date) if publish_date else None
        matches = existing_by_identity.get(identity, []) if identity else []
        matched_note_id = matches[0]["id"] if len(matches) == 1 else None
        if errors:
            planned_action = "error"
        elif date_result.state in ("missing", "review"):
            planned_action = "review"
        elif len(matches) > 1:
            planned_action = "review"
            warnings.append("存在多个同标题同日期候选记录")
        elif identity in seen_identities:
            planned_action = "skip"
            warnings.append("同一导入文件内重复记录")
        elif matched_note_id:
            planned_action = "update" if overwrite else "skip"
            warnings.append("已精确匹配同标题同日期记录")
        else:
            planned_action = "insert"
        if identity:
            seen_identities.add(identity)

        items.append({
            "title": title,
            "publish_date": publish_date or "",
            "publish_at": publish_at or "",
            "content_excerpt": "",
            "cover_url": cover_url,
            "cover_status": cover_status,
            "row_number": row_number,
            "row_status": planned_action,
            "planned_action": planned_action,
            "warnings": warnings,
            "field_errors": errors,
            "_matched_note_id": matched_note_id,
            "_excel_data": parsed_data,
        })

    summary = summarize_actions(items)
    summary.update({
        "valid_count": summary["insert_count"],
        "warning_count": summary["review_count"],
        "error_count": summary["error_count"],
        "duplicate_count": summary["skip_count"] + summary["update_count"],
        "skipped_count": summary["skip_count"],
        "missing_date_count": sum(1 for item in items if not item.get("publish_date")),
        "xhs_cdn_cover_count": 0,
        "empty_cover_count": sum(1 for item in items if item.get("cover_status") == "empty"),
    })
    return items, summary


def normalize_note_title(title):
    if not title:
        return ""
    normalized = unicodedata.normalize('NFKC', str(title))
    normalized = re.sub(r'[\u200B-\u200D\u2060\uFEFF]', '', normalized)
    return re.sub(r'\s+', ' ', normalized).strip()


def is_placeholder_content(text):
    if not text or not text.strip():
        return True
    placeholders = ['[纯图片笔记，未识别正文]', '[未识别正文]']
    return any(p == text.strip() for p in placeholders)


def is_hashtag_only_content(text):
    if not text or not text.strip():
        return False
    return bool(re.match(r'^\s*([#＃][^\s#＃]+\s*)+\s*$', text.strip()))


def has_image_ocr_content(text):
    if not text:
        return False
    match = re.search(r'【图片\s*OCR\s*正文】\s*\n?\s*(.+)', text, re.DOTALL)
    if not match:
        return False
    return bool(match.group(1).strip())


# ── P1.9-D 新增：新版统一分区格式 helper ──

# 新版分区标记列表
_NEW_PARTITION_MARKERS = [
    '【页面描述】', '【话题标签】', '【封面 OCR】',
    '【正文图片 OCR】', '【采集状态】'
]

# 所有可能的分区标记（含旧格式），用于正则边界
_ALL_PARTITION_MARKERS = _NEW_PARTITION_MARKERS + ['【页面正文】', '【图片 OCR 正文】']

# 占位符集合（视为无效内容）
_PLACEHOLDER_VALUES = {'[未执行]', '未执行', '[识别失败]', '识别失败', 'OCR失败', '无', ''}


def is_new_partition_content(content):
    """检查 content 是否包含新版统一分区标记"""
    if not content:
        return False
    return any(marker in content for marker in _NEW_PARTITION_MARKERS)


def _extract_partition(text, marker):
    """从分区格式文本中提取指定分区的内容（到下一个已知分区标记或文本结尾）"""
    if not text:
        return ''
    escaped = re.escape(marker)
    boundary = '|'.join(re.escape(m) for m in _ALL_PARTITION_MARKERS if m != marker)
    m = re.search(rf'{escaped}\s*\n?\s*([\s\S]*?)(?=\n?(?:{boundary})|$)', text)
    return m.group(1).strip() if m else ''


def _hydrate_note_material_fields(note):
    """把旧存储编码恢复成供页面和证据层使用的封面与正文图片字段。"""
    hydrated = dict(note or {})
    if _application_mode() and hydrated.get('id'):
        from application_evidence import hydrate
        return hydrate(hydrated)
    content = hydrated.get('content', '') or ''
    urls = [item.strip() for item in str(hydrated.get('cover_url') or '').split('|') if item.strip()]
    if not urls:
        return hydrated

    if not is_new_partition_content(content):
        if len(urls) < 2:
            return hydrated
        hydrated['cover_url'] = urls[0]
        hydrated['material_source_evidence'] = {
            'body_image_urls': urls[1:],
            'cover_role': 'cover',
            'cover_source': 'media_container',
            'cover_confirmed': True,
        }
        return hydrated

    collection_status = _extract_partition(content, '【采集状态】')
    cover_declared = bool(re.search(r'(?m)^封面图\s*[:：]\s*有\s*$', collection_status))
    cover_absent = bool(re.search(r'(?m)^封面图\s*[:：]\s*无\s*$', collection_status))
    if not cover_declared and not cover_absent:
        return hydrated

    if cover_declared:
        cover_url = urls[0]
        body_image_urls = urls[1:]
        hydrated['cover_url'] = cover_url
        hydrated['material_source_evidence'] = {
            'body_image_urls': body_image_urls,
            'cover_role': 'cover',
            'cover_source': 'media_container',
            'cover_confirmed': True,
        }
    else:
        hydrated['cover_url'] = ''
        hydrated['material_source_evidence'] = {
            'body_image_urls': urls,
            'cover_role': None,
            'cover_source': None,
            'cover_confirmed': False,
        }
    return hydrated


def extract_effective_content_excerpt(content, max_len=80):
    """从分区格式内容中提取有效摘要，过滤占位符，按优先级选择来源"""
    if not content:
        return ''

    if is_new_partition_content(content):
        # 优先级1: 【正文图片 OCR】有效内容
        text = _extract_partition(content, '【正文图片 OCR】')
        if text and text not in _PLACEHOLDER_VALUES:
            return text[:max_len] + ('...' if len(text) > max_len else '')

        # 优先级2: 【页面描述】有效内容
        text = _extract_partition(content, '【页面描述】')
        if text and text not in _PLACEHOLDER_VALUES:
            return text[:max_len] + ('...' if len(text) > max_len else '')

        # 优先级3: 【封面 OCR】有效内容
        text = _extract_partition(content, '【封面 OCR】')
        if text and text not in _PLACEHOLDER_VALUES:
            return text[:max_len] + ('...' if len(text) > max_len else '')

        # 优先级4: 【话题标签】
        text = _extract_partition(content, '【话题标签】')
        if text and text not in _PLACEHOLDER_VALUES:
            return text[:max_len] + ('...' if len(text) > max_len else '')

        return ''

    # 普通文本直接截取前80字
    text = content.strip()
    if text:
        return text[:max_len] + ('...' if len(text) > max_len else '')
    return ''


def has_effective_body_content(content):
    """检查 content 中是否有真实可分析的正文（非占位符、非空）"""
    if not content or not content.strip():
        return False

    if not is_new_partition_content(content):
        # 旧格式/普通文本
        return bool(content.strip()) and not is_placeholder_content(content)

    # 新版分区：检查各内容分区是否有有效内容
    for marker in ['【页面描述】', '【正文图片 OCR】', '【封面 OCR】']:
        text = _extract_partition(content, marker)
        if text and text not in _PLACEHOLDER_VALUES:
            return True

    return False


def normalize_partition_content(content):
    """保留新版分区原文，清理连续3个以上空行为2个空行"""
    if not content:
        return ''
    lines = content.split('\n')
    result = []
    empty_count = 0
    for line in lines:
        if line.strip() == '':
            empty_count += 1
            if empty_count <= 2:
                result.append(line)
        else:
            empty_count = 0
            result.append(line)
    return '\n'.join(result).strip()


def _merge_partition_content(existing, incoming):
    """合并新版分区格式的内容（至少一方是新版分区）。不对外暴露。"""
    existing_is_new = is_new_partition_content(existing)
    incoming_is_new = is_new_partition_content(incoming)

    def _extract_old_page(text):
        m = re.search(r'【页面正文】\s*\n?\s*([\s\S]*?)(?=\n?【图片\s*OCR\s*正文】|$)', text)
        return m.group(1).strip() if m else text.strip()

    def _extract_old_ocr(text):
        m = re.search(r'【图片\s*OCR\s*正文】\s*\n?\s*([\s\S]*)', text)
        return m.group(1).strip() if m else ''

    # 提取新版分区内容
    ex_parts = {m: _extract_partition(existing, m) for m in _NEW_PARTITION_MARKERS}
    in_parts = {m: _extract_partition(incoming, m) for m in _NEW_PARTITION_MARKERS}

    # existing 是旧格式 → 映射到新版分区
    if not existing_is_new:
        old_page = _extract_old_page(existing)
        old_ocr = _extract_old_ocr(existing)
        if old_page and old_page not in _PLACEHOLDER_VALUES:
            # 旧版正文映射到【页面描述】，保留已有【页面描述】优先
            if not ex_parts['【页面描述】']:
                ex_parts['【页面描述】'] = old_page
        if old_ocr and old_ocr not in _PLACEHOLDER_VALUES:
            # 旧版 OCR 映射到【正文图片 OCR】
            if ex_parts['【正文图片 OCR】']:
                ex_parts['【正文图片 OCR】'] = ex_parts['【正文图片 OCR】'] + '\n\n' + old_ocr
            else:
                ex_parts['【正文图片 OCR】'] = old_ocr

    # incoming 是旧格式 → 映射到新版分区
    if not incoming_is_new:
        old_page = _extract_old_page(incoming)
        old_ocr = _extract_old_ocr(incoming)
        if old_page and old_page not in _PLACEHOLDER_VALUES:
            if not in_parts['【页面描述】']:
                in_parts['【页面描述】'] = old_page
        if old_ocr and old_ocr not in _PLACEHOLDER_VALUES:
            if in_parts['【正文图片 OCR】']:
                in_parts['【正文图片 OCR】'] = in_parts['【正文图片 OCR】'] + '\n\n' + old_ocr
            else:
                in_parts['【正文图片 OCR】'] = old_ocr

    # 合并各分区
    merged_parts = []
    for marker in _NEW_PARTITION_MARKERS:
        old_val = ex_parts.get(marker, '')
        new_val = in_parts.get(marker, '')

        if marker == '【话题标签】':
            all_tags = []
            seen = set()
            for v in [old_val, new_val]:
                if v:
                    tags = re.findall(r'[#＃][a-zA-Z0-9_一-龥]+', v)
                    for t in tags:
                        if t not in seen:
                            seen.add(t)
                            all_tags.append(t)
            merged = ' '.join(all_tags) if all_tags else (new_val or old_val)
        elif marker == '【正文图片 OCR】':
            old_blocks = [b.strip() for b in old_val.split('\n\n') if b.strip() and b.strip() not in _PLACEHOLDER_VALUES]
            new_blocks = [b.strip() for b in new_val.split('\n\n') if b.strip() and b.strip() not in _PLACEHOLDER_VALUES]
            all_blocks = old_blocks[:]
            for b in new_blocks:
                if b not in all_blocks:
                    all_blocks.append(b)
            merged = '\n\n'.join(all_blocks) if all_blocks else (new_val or old_val)
        elif marker == '【采集状态】':
            incoming_body = in_parts.get('【正文图片 OCR】', '')
            incoming_body_is_empty = (
                not incoming_body
                or incoming_body.strip() in _PLACEHOLDER_VALUES
            )
            old_body = ex_parts.get('【正文图片 OCR】', '')
            old_body_is_effective = bool(
                old_body
                and old_body.strip() not in _PLACEHOLDER_VALUES
            )
            incoming_reports_not_started = bool(re.search(
                r'(?mi)^正文图片 OCR\s*[:：]\s*未执行\s*$',
                new_val or '',
            ))
            if incoming_body_is_empty and old_body_is_effective and incoming_reports_not_started:
                merged = old_val or new_val
            else:
                merged = new_val or old_val
        else:
            # 页面描述、封面 OCR：优先保留非占位符内容，incoming 优先
            if new_val and new_val not in _PLACEHOLDER_VALUES:
                merged = new_val
            elif old_val and old_val not in _PLACEHOLDER_VALUES:
                merged = old_val
            else:
                merged = new_val or old_val

        merged_parts.append(f"{marker}\n{merged}")

    return '\n\n'.join(merged_parts)


def merge_existing_and_incoming_content(existing_content, incoming_content):
    existing = (existing_content or "").strip()
    incoming = (incoming_content or "").strip()

    if not incoming:
        return existing

    # === 新版分区格式优先处理 ===
    incoming_is_new = is_new_partition_content(incoming)
    existing_is_new = is_new_partition_content(existing)

    if incoming_is_new or existing_is_new:
        # A. existing 为空/占位/纯话题标签 → 直接返回 incoming（保留完整分区）
        if is_placeholder_content(existing) or not existing or is_hashtag_only_content(existing):
            return incoming
        # B. incoming 纯话题标签 → 不覆盖
        if is_hashtag_only_content(incoming):
            return existing
        return _merge_partition_content(existing, incoming)

    # === 以下为旧格式合并逻辑（保留原有实现不变）===

    # 预先提取 incoming 中的 page_text 和 ocr_text
    incoming_has_page = "【页面正文】" in incoming
    incoming_has_ocr = "【图片 OCR 正文】" in incoming
    incoming_page_text = ""
    incoming_ocr_text = ""
    if incoming_has_page:
        m = re.search(r'【页面正文】\s*\n?\s*([\s\S]*?)(?=\n?【图片\s*OCR\s*正文】|$)', incoming)
        incoming_page_text = m.group(1).strip() if m else ""
    if incoming_has_ocr:
        m = re.search(r'【图片\s*OCR\s*正文】\s*\n?\s*([\s\S]*)', incoming)
        incoming_ocr_text = m.group(1).strip() if m else ""

    # A. existing 为空/占位
    if is_placeholder_content(existing) or not existing:
        if incoming_has_ocr:
            return incoming
        return incoming if incoming else existing

    # B. existing 是纯话题标签 → 保留在【页面正文】下
    if is_hashtag_only_content(existing):
        if incoming_has_ocr:
            return f"【页面正文】\n{existing}\n\n【图片 OCR 正文】\n{incoming_ocr_text}"
        return f"【页面正文】\n{existing}\n\n【图片 OCR 正文】\n{incoming}"

    # C. incoming 只有纯话题标签，没有 OCR 正文 → 不覆盖已有真实正文
    if is_hashtag_only_content(incoming) and not incoming_has_ocr:
        return existing

    existing_has_page = "【页面正文】" in existing
    existing_has_ocr = "【图片 OCR 正文】" in existing

    # D. existing 已有统一格式（页面正文 + 图片 OCR 正文）
    if existing_has_page and existing_has_ocr:
        existing_page_match = re.search(
            r'【页面正文】\s*\n?\s*([\s\S]*?)(?=\n?【图片\s*OCR\s*正文】|$)',
            existing
        )
        existing_ocr_match = re.search(r'【图片\s*OCR\s*正文】\s*\n?\s*([\s\S]*)', existing)
        existing_page = existing_page_match.group(1).strip() if existing_page_match else ""
        existing_ocr = existing_ocr_match.group(1).strip() if existing_ocr_match else ""

        ocr_blocks = [b.strip() for b in existing_ocr.split('\n\n') if b.strip()]
        if incoming_ocr_text and incoming_ocr_text not in ocr_blocks:
            return f"【页面正文】\n{existing_page}\n\n【图片 OCR 正文】\n{existing_ocr}\n\n{incoming_ocr_text}"
        return existing

    # E. existing 只有【图片 OCR 正文】，没有【页面正文】
    if existing_has_ocr and not existing_has_page:
        existing_ocr_match = re.search(r'【图片\s*OCR\s*正文】\s*\n?\s*([\s\S]*)', existing)
        existing_ocr = existing_ocr_match.group(1).strip() if existing_ocr_match else ""
        ocr_blocks = [b.strip() for b in existing_ocr.split('\n\n') if b.strip()]

        if incoming_has_page and incoming_has_ocr:
            if incoming_ocr_text and incoming_ocr_text not in ocr_blocks:
                return f"【页面正文】\n{incoming_page_text}\n\n【图片 OCR 正文】\n{existing_ocr}\n\n{incoming_ocr_text}"
            return f"【页面正文】\n{incoming_page_text}\n\n【图片 OCR 正文】\n{existing_ocr}"
        elif incoming_has_ocr:
            if incoming_ocr_text and incoming_ocr_text not in ocr_blocks:
                return f"【图片 OCR 正文】\n{existing_ocr}\n\n{incoming_ocr_text}"
            return existing
        else:
            return f"【页面正文】\n{incoming}\n\n【图片 OCR 正文】\n{existing_ocr}"

    # F. existing 是真实正文，incoming 有 OCR 标记
    if incoming_has_ocr:
        return f"【页面正文】\n{existing}\n\n【图片 OCR 正文】\n{incoming_ocr_text}"

    # G. 都没有特殊标记，简单合并
    return f"【页面正文】\n{existing}\n\n【图片 OCR 正文】\n{incoming}"


_TEXT_IMPORT_START = '---笔记START---'
_TEXT_IMPORT_END = '---笔记END---'
_TEXT_IMPORT_ACTIONS = {'insert', 'update', 'skip', 'review', 'error'}
_TEMPORARY_IDENTITY_QUERY_KEYS = {'xsec_token', 'xsec_source'}
_TEXT_IMPORT_SINGLE_KEYS = {
    '标题', '链接', '发布时间', '发布日期', '点赞', '收藏', '评论', '封面', '内容类型', '正文'
}


def normalize_xhs_note_url(raw_url):
    """保留可复核的稳定链接证据，并移除临时身份参数。"""
    raw = str(raw_url or '').strip()
    empty = {'raw_url': raw, 'canonical_url': '', 'platform_note_id': ''}
    if not raw:
        return empty
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return empty
    if parsed.scheme.lower() not in {'http', 'https'} or not parsed.netloc:
        return empty

    path = re.sub(r'/+', '/', parsed.path or '/')
    if path != '/':
        path = path.rstrip('/')
    stable_query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in _TEMPORARY_IDENTITY_QUERY_KEYS
    ]
    canonical_url = urlunsplit((
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        path,
        urlencode(stable_query, doseq=True),
        '',
    ))
    host = (parsed.hostname or '').lower()
    note_id = ''
    if host == 'xiaohongshu.com' or host.endswith('.xiaohongshu.com'):
        match = re.search(r'/(?:explore|discovery/item)/([a-zA-Z0-9]+)(?:/|$)', path)
        if match:
            note_id = match.group(1)
    return {
        'raw_url': raw,
        'canonical_url': canonical_url,
        'platform_note_id': note_id,
    }


def _text_import_error(row_number, field, raw_value, reason):
    return {
        'row_number': row_number,
        'field': field,
        'raw_value': raw_value,
        'reason': reason,
    }


def _split_text_import_blocks(text):
    entries = []
    current_lines = None
    current_row = None
    for row_number, raw_line in enumerate(str(text or '').splitlines(), start=1):
        marker = raw_line.strip()
        if marker == _TEXT_IMPORT_START:
            if current_lines is not None:
                entries.append({
                    'block': '\n'.join(current_lines),
                    'row_number': current_row,
                    'structural_errors': [
                        _text_import_error(current_row, '格式', _TEXT_IMPORT_START, '缺少对应的 END 标记')
                    ],
                })
            current_lines = []
            current_row = row_number
        elif marker == _TEXT_IMPORT_END:
            if current_lines is None:
                entries.append({
                    'block': '',
                    'row_number': row_number,
                    'structural_errors': [
                        _text_import_error(row_number, '格式', _TEXT_IMPORT_END, 'END 标记缺少对应的 START 标记')
                    ],
                })
            else:
                entries.append({
                    'block': '\n'.join(current_lines),
                    'row_number': current_row,
                    'structural_errors': [],
                })
                current_lines = None
                current_row = None
        elif current_lines is not None:
            current_lines.append(raw_line)
        elif marker:
            entries.append({
                'block': '',
                'row_number': row_number,
                'structural_errors': [
                    _text_import_error(row_number, '格式', raw_line, 'START 和 END 分区之外存在无法识别的内容')
                ],
            })

    if current_lines is not None:
        entries.append({
            'block': '\n'.join(current_lines),
            'row_number': current_row,
            'structural_errors': [
                _text_import_error(current_row, '格式', _TEXT_IMPORT_START, '缺少对应的 END 标记')
            ],
        })
    if not entries:
        entries.append({
            'block': '',
            'row_number': 1,
            'structural_errors': [
                _text_import_error(1, '格式', '', '未找到完整的 START 和 END 分区')
            ],
        })
    return entries


def _is_text_import_key(key):
    return key in _TEXT_IMPORT_SINGLE_KEYS or (
        key.startswith('图片') and len(key) > 2 and key[2:].isdigit()
    )


def _parse_text_import_block(block, row_number, structural_errors, anchor_date=None):
    note = {}
    field_errors = list(structural_errors)
    seen_keys = set()
    lines = str(block or '').strip().split('\n') if str(block or '').strip() else []
    i = 0
    while i < len(lines):
        line = lines[i]
        if ':' not in line:
            if line.strip():
                field_errors.append(_text_import_error(
                    row_number + i + 1, '格式', line, '字段行缺少冒号分隔符'
                ))
            i += 1
            continue

        key, val = line.split(':', 1)
        key = key.strip()
        val = val.strip()
        if not _is_text_import_key(key):
            field_errors.append(_text_import_error(
                row_number + i + 1, key or '未知字段', val, '无法识别的字段名称'
            ))
            i += 1
            continue
        if key in seen_keys:
            field_errors.append(_text_import_error(
                row_number + i + 1, key, val, '同一分区内字段重复'
            ))
        seen_keys.add(key)

        if key == '正文':
            content_parts = [val] if val else []
            i += 1
            while i < len(lines):
                peek = lines[i]
                if ':' in peek and _is_text_import_key(peek.split(':', 1)[0].strip()):
                    break
                content_parts.append(peek)
                i += 1
            note['content'] = '\n'.join(content_parts).strip()
        elif key == '标题':
            note['title'] = val
            i += 1
        elif key == '链接':
            note['url'] = val
            i += 1
        elif key in ('发布时间', '发布日期'):
            note['publish_date'] = val
            i += 1
        elif key == '内容类型':
            note['content_type'] = val
            i += 1
        elif key == '点赞':
            note['likes'] = val
            i += 1
        elif key == '收藏':
            note['saves'] = val
            i += 1
        elif key == '评论':
            note['comments'] = val
            i += 1
        elif key == '封面':
            note['cover'] = val
            i += 1
        else:
            note.setdefault('extra_images', {})[int(key[2:])] = val
            i += 1

    title = note.get('title', '').strip()
    raw_publish_date = note.get('publish_date', '').strip()
    if not title:
        field_errors.append(_text_import_error(row_number, '标题', title, '标题不能为空'))
    if '正文' not in seen_keys:
        field_errors.append(_text_import_error(row_number, '正文', '', '缺少正文字段'))

    publish_date_text, publish_location = split_publish_date_text(raw_publish_date)
    date_result = parse_publish_date(raw_publish_date, anchor_date=anchor_date)
    publish_date = date_result.value or ''
    publish_at = _parse_xhs_publish_at(publish_date_text) if date_result.state in {'valid', 'inferred'} else ''
    missing_date = not publish_date
    if date_result.state == 'invalid':
        field_errors.append(_text_import_error(row_number, '发布时间', raw_publish_date, date_result.reason))
    if publish_location and is_new_partition_content(note.get('content', '')):
        collection_status = _extract_partition(note['content'], '【采集状态】')
        if not re.search(r'(?m)^发布地区\s*[:：]', collection_status):
            note['content'] = note['content'].rstrip() + f'\n发布地区: {publish_location}'

    cover = note.get('cover', '').strip()
    extra_images = note.get('extra_images', {})
    ordered_images = [url.strip() for _, url in sorted(extra_images.items()) if url.strip()]
    body_image_urls = list(dict.fromkeys(url for url in ordered_images if url != cover))
    all_images = ([cover] if cover else []) + body_image_urls
    combined_cover_url = '|'.join(all_images)
    identity = normalize_xhs_note_url(note.get('url', ''))
    return {
        'note': note,
        'title': title,
        'publish_date': publish_date,
        'publish_at': publish_at,
        'missing_date': missing_date,
        'date_state': date_result.state,
        'date_reason': date_result.reason,
        'publish_date_text': publish_date_text,
        'publish_location': publish_location,
        'content': note.get('content', ''),
        'cover_url': combined_cover_url,
        'body_image_urls': body_image_urls,
        'cover_status': get_cover_status(cover),
        'field_errors': field_errors,
        'identity': identity,
        'row_number': row_number,
    }


def _split_material_url_bundle(content, bundle):
    urls = list(dict.fromkeys(
        item.strip() for item in str(bundle or '').split('|') if item.strip()
    ))
    if not urls:
        return '', []
    if not is_new_partition_content(content) and len(urls) > 1:
        return urls[0], urls[1:]
    collection_status = _extract_partition(content or '', '【采集状态】')
    cover_absent = bool(re.search(r'(?m)^封面图\s*[:：]\s*无\s*$', collection_status))
    if cover_absent:
        return '', urls
    return urls[0], urls[1:]


def _merge_material_url_bundle(existing, parsed, overwrite):
    existing_cover, existing_body = _split_material_url_bundle(
        existing.get('content', ''), existing.get('cover_url', '')
    )
    incoming_cover = parsed['note'].get('cover', '').strip()
    incoming_body = parsed.get('body_image_urls', [])
    if overwrite:
        final_cover = incoming_cover or existing_cover
        final_body = list(dict.fromkeys([
            *existing_body,
            *(url for url in incoming_body if url != final_cover),
        ]))
    else:
        final_cover = existing_cover or incoming_cover
        final_body = list(dict.fromkeys([
            *existing_body,
            *(url for url in incoming_body if url != final_cover),
        ]))
    return '|'.join(([final_cover] if final_cover else []) + final_body), bool(final_cover)


def _align_collection_status_with_materials(content, has_cover, image_count):
    if not is_new_partition_content(content):
        return content
    aligned = content
    if has_cover:
        aligned = re.sub(
            r'(?m)^(封面图\s*[:：]\s*)无\s*$',
            r'\1有',
            aligned,
        )
    aligned = re.sub(
        r'(?m)^(图片数量\s*[:：]\s*)\d+\s*$',
        lambda match: f'{match.group(1)}{image_count}',
        aligned,
    )
    return aligned


_CLEAN_BODY_FORBIDDEN_LINE = re.compile(
    r'(?m)^\s*(?:'
    r'【(?:页面描述|话题标签|封面 OCR|正文图片 OCR|采集状态|图片\d+)】|'
    r'(?:封面 OCR|正文图片 OCR|OCR 成功页数|OCR 失败页数|OCR 未成功页数|'
    r'OCR 跳过页数|失败页|未成功页|跳过页|图片1角色|内容完整度|发布地区)\s*[:：]'
    r')'
)
_ZERO_WIDTH_CHARS = re.compile(r'[\u200B-\u200D\u2060\uFEFF]')


def _normalise_title_for_clean_body(value):
    normalized = unicodedata.normalize('NFKC', str(value or ''))
    normalized = _ZERO_WIDTH_CHARS.sub('', normalized)
    return re.sub(r'\s+', ' ', normalized).strip()


def _strip_leading_duplicate_title(title, body_text):
    expected = _normalise_title_for_clean_body(title)
    raw = str(body_text or '').replace('\r\n', '\n').replace('\r', '\n')
    lines = raw.split('\n')
    if not expected or not lines:
        return raw.strip()
    leading_blanks = 0
    while leading_blanks < len(lines) and not lines[leading_blanks].strip():
        leading_blanks += 1
    candidates = lines[leading_blanks:leading_blanks + 3]
    matched_count = 0
    for count in range(1, len(candidates) + 1):
        candidate = _normalise_title_for_clean_body(''.join(candidates[:count]))
        if candidate == expected:
            matched_count = count
    if not matched_count:
        return raw.strip()
    return '\n'.join(lines[leading_blanks + matched_count:]).strip()


def _parse_body_ocr_pages(content):
    body_partition = _extract_partition(content, '【正文图片 OCR】')
    pages = []
    seen_indexes = set()
    for match in re.finditer(
        r'【图片(\d+)】\s*\n([\s\S]*?)(?=\n\s*【图片\d+】|$)',
        body_partition,
    ):
        raw_text = match.group(2).strip()
        if raw_text and raw_text not in _PLACEHOLDER_VALUES:
            page_index = int(match.group(1))
            if page_index in seen_indexes:
                raise ValueError('正文图片 OCR 包含重复页码')
            seen_indexes.add(page_index)
            pages.append({'page_index': page_index, 'raw_text': raw_text})
    pages.sort(key=lambda item: item['page_index'])
    return pages


def build_clean_body_from_trace(title, content):
    """从受控分区和页级槽位生成正文，技术标签不参与全文替换。"""
    trace = str(content or '')
    pages = _parse_body_ocr_pages(trace) if is_new_partition_content(trace) else []
    if pages:
        body = '\n\n'.join(item['raw_text'] for item in pages)
    elif is_new_partition_content(trace):
        page_description = _extract_partition(trace, '【页面描述】')
        body = page_description if (
            page_description
            and page_description not in _PLACEHOLDER_VALUES
            and not is_hashtag_only_content(page_description)
        ) else ''
    else:
        body = trace.strip()
    clean_body = _strip_leading_duplicate_title(title, body)
    if _CLEAN_BODY_FORBIDDEN_LINE.search(clean_body):
        raise ValueError('清洗后的正文仍包含系统技术标记')
    return {
        'clean_body_text': clean_body,
        'page_items': pages,
        'body_image_page_count': len(pages),
    }


def _trace_page_items(parsed, successful_pages):
    status = _extract_partition(parsed.get('trace_content', ''), '【采集状态】')
    failed_match = re.search(r'(?m)^(?:失败页|未成功页)\s*[:：]\s*(.+)$', status)
    skipped_match = re.search(r'(?m)^跳过页\s*[:：]\s*(.+)$', status)
    failed = {
        int(value) for value in re.findall(r'图片\s*(\d+)', failed_match.group(1) if failed_match else '')
    }
    skipped = {
        int(value) for value in re.findall(r'图片\s*(\d+)', skipped_match.group(1) if skipped_match else '')
    }
    declared_match = re.search(r'(?m)^正文图片 OCR\s*[:：]\s*(.+)$', status)
    declared = declared_match.group(1).strip() if declared_match else ''
    success_by_index = {item['page_index']: item['raw_text'] for item in successful_pages}
    references = {}
    cover = parsed.get('note', {}).get('cover', '').strip()
    if cover:
        references[1] = cover
    for page_index, image_ref in parsed.get('note', {}).get('extra_images', {}).items():
        if str(image_ref).strip():
            references[int(page_index)] = str(image_ref).strip()
    indexes = sorted(set(references) | set(success_by_index) | failed | skipped)
    first_is_body = bool(
        1 in success_by_index
        or re.search(r'(?m)^图片1角色\s*[:：]\s*.*正文第一页', status)
    )
    items = []
    for page_index in indexes:
        if page_index in success_by_index:
            ocr_status = 'success'
        elif page_index in skipped:
            ocr_status = 'skipped'
        elif declared == '未执行':
            ocr_status = 'not_started'
        else:
            ocr_status = 'failed'
        items.append({
            'page_index': page_index,
            'raw_text': success_by_index.get(page_index, ''),
            'image_role': (
                ['cover', 'body_page'] if page_index == 1 and first_is_body
                else (['cover'] if page_index == 1 else ['body_page'])
            ),
            'ocr_status': ocr_status,
            'image_ref': references.get(page_index, ''),
        })
    return items


def _body_ocr_completeness(page_items, trace_content):
    body_pages = [item for item in page_items if 'body_page' in item['image_role']]
    successful = sum(item['ocr_status'] == 'success' for item in body_pages)
    if body_pages and successful == len(body_pages):
        return '完整'
    if successful:
        return '部分完成'
    status = _extract_partition(trace_content, '【采集状态】')
    declared_match = re.search(r'(?m)^正文图片 OCR\s*[:：]\s*(.+)$', status)
    return '失败' if declared_match and declared_match.group(1).strip() == '失败' else '未执行'


def _uses_clean_body_semantics(parsed):
    content = parsed.get('content', '')
    status = _extract_partition(content, '【采集状态】')
    page_description = _extract_partition(content, '【页面描述】')
    image_count = int(bool(parsed.get('note', {}).get('cover', '').strip())) + len(
        parsed.get('note', {}).get('extra_images', {})
    )
    return bool(
        _parse_body_ocr_pages(content)
        or parsed.get('note', {}).get('content_type', '').strip() in {'纯图片长文', '混合长文'}
        or re.search(r'(?m)^图片1角色\s*[:：]\s*.*正文第一页', status)
        or (image_count >= 2 and not has_effective_body_content(page_description))
    )


def _clean_payload_by_note_index(clean_body_items):
    if clean_body_items is None:
        return {}
    if not isinstance(clean_body_items, list):
        raise ValueError('cleanBody payload 必须为数组')
    result = {}
    for item in clean_body_items:
        if not isinstance(item, dict) or isinstance(item.get('noteIndex'), bool):
            raise ValueError('cleanBody payload 条目无效')
        note_index = item.get('noteIndex')
        if not isinstance(note_index, int) or note_index < 0 or note_index in result:
            raise ValueError('cleanBody payload 页级身份无效')
        result[note_index] = item
    return result


def _text_update_has_effective_change(existing, parsed, overwrite):
    incoming_content = parsed['content']
    existing_content = existing.get('content', '') or ''
    if parsed.get('content_semantics') == 'clean_body':
        existing_clean = build_clean_body_from_trace(existing.get('title', ''), existing_content)['clean_body_text']
        merged_content = incoming_content or existing_clean
    else:
        merged_content = merge_existing_and_incoming_content(existing_content, incoming_content)
    if is_new_partition_content(existing_content) and is_new_partition_content(merged_content):
        content_changed = any(
            _extract_partition(existing_content, marker) != _extract_partition(merged_content, marker)
            for marker in _NEW_PARTITION_MARKERS
        )
    else:
        content_changed = merged_content != existing_content
    if content_changed:
        return True

    existing_cover = existing.get('cover_url', '') or ''
    merged_cover, _ = _merge_material_url_bundle(existing, parsed, overwrite)
    if merged_cover != existing_cover:
        return True

    incoming_type = parsed['note'].get('content_type', '').strip()
    existing_type = existing.get('content_type', '') or ''
    if incoming_type and incoming_type != existing_type and (overwrite or not existing_type):
        return True

    incoming_publish_at = parsed['publish_at']
    existing_publish_at = existing.get('publish_at', '') or ''
    if incoming_publish_at and incoming_publish_at != existing_publish_at and (overwrite or not existing_publish_at):
        return True
    return False


def parse_notes_from_text(account_id, text, overwrite=False, clean_body_items=None):
    conn = get_connection()
    existing_rows = conn.execute(
        """
        SELECT id, title, publish_date, publish_at, content, cover_url, content_type
        FROM notes WHERE account_id = ?
        """,
        (account_id,),
    ).fetchall()
    conn.close()

    existing_by_norm = {}
    anchor_dates = []
    for row in existing_rows:
        normalized = normalize_note_title(row['title'])
        existing_by_norm.setdefault(normalized, []).append({
            'id': row['id'],
            'title': row['title'],
            'publish_date': row['publish_date'] or '',
            'publish_at': row['publish_at'] or '',
            'content': row['content'] or '',
            'cover_url': row['cover_url'] or '',
            'content_type': row['content_type'] or '',
        })
        if row['publish_date']:
            try:
                anchor_dates.append(datetime.strptime(row['publish_date'], '%Y-%m-%d').date())
            except ValueError:
                pass
    anchor_date = max(anchor_dates) if anchor_dates else None

    items = []
    seen_batch_identities = set()
    clean_payload = _clean_payload_by_note_index(clean_body_items)
    for note_index, entry in enumerate(_split_text_import_blocks(text)):
        parsed = _parse_text_import_block(
            entry['block'], entry['row_number'], entry['structural_errors'], anchor_date=anchor_date
        )
        parsed['trace_content'] = parsed['content']
        if _uses_clean_body_semantics(parsed):
            clean_result = build_clean_body_from_trace(parsed['title'], parsed['trace_content'])
            source_urls = [url for url in parsed['cover_url'].split('|') if url]
            if any(url in clean_result['clean_body_text'] for url in source_urls):
                parsed['field_errors'].append(_text_import_error(
                    parsed['row_number'], 'cleanBodyText', '', '正文包含来源图片地址'
                ))
            supplied = clean_payload.get(note_index)
            if supplied is not None:
                if supplied.get('title') != parsed['title']:
                    parsed['field_errors'].append(_text_import_error(
                        parsed['row_number'], 'cleanBodyText', '', '标题与追溯文本不一致'
                    ))
                if str(supplied.get('cleanBodyText') or '') != clean_result['clean_body_text']:
                    parsed['field_errors'].append(_text_import_error(
                        parsed['row_number'], 'cleanBodyText', '', '前后端正文清洗结果不一致'
                    ))
            parsed['content'] = clean_result['clean_body_text']
            parsed['content_semantics'] = 'clean_body'
            parsed['page_items'] = _trace_page_items(parsed, clean_result['page_items'])
            parsed['body_image_page_count'] = sum(
                'body_page' in page['image_role'] and page['ocr_status'] == 'success'
                for page in parsed['page_items']
            )
            parsed['body_ocr_completeness'] = _body_ocr_completeness(
                parsed['page_items'], parsed['trace_content']
            )
        else:
            parsed['content_semantics'] = 'trace_or_plain'
            parsed['page_items'] = []
            parsed['body_image_page_count'] = len(parsed['body_image_urls'])
            parsed['body_ocr_completeness'] = ''
        title = parsed['title']
        publish_date = parsed['publish_date']
        normalized_title = normalize_note_title(title)
        title_matches = existing_by_norm.get(normalized_title, [])
        exact_matches = [
            candidate
            for candidate in title_matches
            if publish_date and candidate.get('publish_date') == publish_date
        ]
        matched_note = None
        match_review_reason = ''
        inherited_existing_date = False
        if publish_date:
            if len(exact_matches) == 1:
                matched_note = exact_matches[0]
            elif len(exact_matches) > 1:
                match_review_reason = '存在多个同标题同日期候选记录'
            elif len(title_matches) == 1:
                match_review_reason = '已匹配到唯一同标题笔记，但传入日期与已有发布时间冲突'
            elif len(title_matches) > 1:
                match_review_reason = '存在多篇同标题笔记，传入日期无法唯一匹配'
        elif len(title_matches) == 1:
            matched_note = title_matches[0]
            publish_date = matched_note.get('publish_date', '')
            inherited_existing_date = bool(publish_date)
        elif len(title_matches) > 1:
            match_review_reason = '当前账号内存在多篇同标题笔记，缺少可靠日期时无法唯一匹配'

        if matched_note and not parsed['publish_date']:
            parsed['publish_at'] = matched_note.get('publish_at', '')
            if inherited_existing_date:
                date_state = 'valid'
                date_reason = '发布时间沿用已有记录'
            else:
                date_state = parsed['date_state']
                date_reason = '已匹配到已有笔记，已有记录未保存发布时间'
        else:
            date_state = parsed['date_state']
            date_reason = parsed['date_reason']

        platform_note_id = parsed['identity']['platform_note_id']
        batch_identity = None
        if platform_note_id:
            batch_identity = ('platform_note_id', platform_note_id)
        elif matched_note:
            batch_identity = ('matched_note_id', matched_note['id'])
        elif normalized_title and publish_date:
            batch_identity = ('title_date', normalized_title, publish_date)

        warnings = []
        if inherited_existing_date:
            warnings.append('已匹配到已有笔记；发布时间沿用已有记录')
        elif matched_note and not parsed['publish_date']:
            warnings.append(date_reason)
        elif date_state == 'inferred':
            warnings.append(date_reason)
        elif date_state in {'missing', 'review'}:
            warnings.append(date_reason)
        if parsed['field_errors']:
            planned_action = 'error'
        elif match_review_reason:
            planned_action = 'review'
            warnings.append(match_review_reason)
        elif batch_identity and batch_identity in seen_batch_identities:
            planned_action = 'skip'
            warnings.append('同一导入批次内存在重复身份记录')
        elif matched_note:
            if _text_update_has_effective_change(matched_note, parsed, overwrite):
                planned_action = 'update'
                warnings.append('将按具体笔记 ID 补充已有记录')
            else:
                planned_action = 'skip'
                warnings.append('精确匹配记录没有有效字段变化')
        else:
            planned_action = 'insert'

        if date_state in {'missing', 'review'} and planned_action == 'insert':
            warnings.append('材料可保存，补充真实发布日期前不进入时间范围统计')

        if batch_identity and planned_action in {'insert', 'update', 'skip'}:
            seen_batch_identities.add(batch_identity)
        if is_new_partition_content(parsed['trace_content']) and not has_effective_body_content(parsed['trace_content']):
            content_type = parsed['note'].get('content_type', '')
            if content_type == '纯图片长文':
                warnings.append('正文图片 OCR 未执行，内容不完整')
            else:
                warnings.append('当前分区缺少有效正文')

        cover_url = parsed['cover_url'].split('|')[0] if parsed['cover_url'] else ''
        body_present = has_effective_body_content(parsed['content'])
        image_url_count = len([item for item in parsed['cover_url'].split('|') if item])
        items.append({
            'title': matched_note['title'] if matched_note else title,
            'publish_date': publish_date or '',
            'publish_at': (matched_note.get('publish_at', '') if matched_note else '') or parsed['publish_at'],
            'content_excerpt': extract_effective_content_excerpt(parsed['content']),
            'cover_url': cover_url,
            'cover_status': parsed['cover_status'],
            'date_status': date_state,
            'date_reason': date_reason,
            'publish_location': parsed['publish_location'],
            'enters_date_statistics': bool(publish_date),
            'body_status': 'present' if body_present else 'missing',
            'image_url_count': image_url_count,
            'body_image_url_count': len(parsed['body_image_urls']),
            'body_image_page_count': parsed['body_image_page_count'],
            'body_ocr_completeness': parsed['body_ocr_completeness'],
            'clean_body_length': len(parsed['content']),
            'clean_body_page_indexes': [
                page['page_index'] for page in parsed['page_items'] if page['ocr_status'] == 'success'
            ],
            'material_importable': planned_action in {'insert', 'update'},
            'row_number': parsed['row_number'],
            'row_status': planned_action,
            'planned_action': planned_action,
            'warnings': warnings,
            'field_errors': parsed['field_errors'],
            '_matched_note_id': matched_note['id'] if matched_note else None,
            '_identity': parsed['identity'],
            '_text_data': {
                'likes': safe_int_or_none(parsed['note'].get('likes')),
                'saves': safe_int_or_none(parsed['note'].get('saves')),
                'comments': safe_int_or_none(parsed['note'].get('comments')),
                'content': parsed['content'],
                'content_semantics': parsed['content_semantics'],
                'trace_text': parsed['trace_content'],
                'page_items': parsed['page_items'],
                'cover_url': parsed['cover_url'],
                'cover_url_primary': parsed['note'].get('cover', '').strip(),
                'body_image_urls': parsed['body_image_urls'],
                'content_type': parsed['note'].get('content_type', '').strip(),
            },
        })

    action_summary = summarize_actions(items)
    summary = dict(action_summary)
    summary.update({
        'valid_count': action_summary['insert_count'] + action_summary['update_count'],
        'warning_count': action_summary['review_count'],
        'missing_date_count': sum(1 for item in items if not item.get('publish_date')),
        'xhs_cdn_cover_count': sum(1 for item in items if item.get('cover_status') == 'xhs_cdn_warning'),
        'empty_cover_count': sum(1 for item in items if item.get('cover_status') == 'empty'),
        'duplicate_count': action_summary['skip_count'],
        'skipped_count': action_summary['skip_count'],
    })
    return items, summary


def validate_text_import_items(account_id, items):
    """Excel/text 共用的计划动作与目标身份校验；名称保留兼容。"""
    conn = get_connection()
    try:
        for index, item in enumerate(items, start=1):
            action = item.get('planned_action')
            if action not in _TEXT_IMPORT_ACTIONS:
                raise ValueError(f'第 {index} 条记录包含无效计划动作')
            if item.get('row_status') != action:
                raise ValueError(f'第 {index} 条记录的展示状态与计划动作不一致')
            if action in {'insert', 'update'} and item.get('field_errors'):
                raise ValueError(f'第 {index} 条待写入记录仍包含字段错误')
            matched_note_id = item.get('_matched_note_id')
            if action == 'insert' and matched_note_id is not None:
                raise ValueError(f'第 {index} 条新增记录错误绑定了内部笔记 ID')
            if action == 'update':
                if not matched_note_id:
                    raise ValueError(f'第 {index} 条更新记录缺少内部笔记 ID')
                row = conn.execute(
                    'SELECT title, publish_date FROM notes WHERE id = ? AND account_id = ?',
                    (matched_note_id, account_id),
                ).fetchone()
                if not row:
                    raise ValueError(f'第 {index} 条更新记录绑定的内部笔记 ID 无效')
                if (
                    normalize_note_title(row['title']) != normalize_note_title(item.get('title', ''))
                    or (row['publish_date'] or '') != (item.get('publish_date') or '')
                ):
                    raise ValueError(f'第 {index} 条更新记录的内部笔记 ID 与预览身份不一致')
    finally:
        conn.close()
    return True


def commit_import_items(account_id, items, mode, overwrite=False, source_name="", conn=None):
    inserted = 0
    updated = 0
    skipped = 0
    missing_dates = 0
    errors = []

    if mode in {"text", "excel"}:
        validate_text_import_items(account_id, items)

    owns_connection = conn is None
    if owns_connection:
        conn = get_connection()
    for item in items:
        title = item.get("title", "").strip()

        try:
            if mode == "excel":
                data = item.get("_excel_data", {})
                publish_date = item.get("publish_date", "")
                publish_at = item.get("publish_at", "")
                planned_action = item.get("planned_action", "error")
                matched_note_id = item.get("_matched_note_id")

                if planned_action == "update" and matched_note_id:
                    conn.execute("""
                        UPDATE notes SET
                            publish_date = CASE WHEN ? != '' THEN ? ELSE publish_date END,
                            publish_at = CASE WHEN ? != '' THEN ? ELSE publish_at END,
                            content_type = ?, impressions = ?, views = ?, cover_click_rate = ?,
                            likes = ?, comments = ?, saves = ?,
                            new_followers = ?, shares = ?, avg_view_duration = ?, danmaku = ?,
                            record_date = datetime('now', 'localtime')
                        WHERE id = ? AND account_id = ?
                    """, (publish_date, publish_date, publish_at, publish_at,
                          data.get("content_type", ""), data.get("impressions"),
                          data.get("views"), data.get("cover_click_rate"),
                          data.get("likes"), data.get("comments"), data.get("saves"),
                          data.get("new_followers"), data.get("shares"),
                          data.get("avg_view_duration"), data.get("danmaku"),
                          matched_note_id, account_id))
                    updated += 1
                elif planned_action == "insert":
                    conn.execute("""
                        INSERT INTO notes (account_id, title, publish_date, publish_at, content_type,
                            impressions, views, cover_click_rate, likes, comments, saves,
                            new_followers, shares, avg_view_duration, danmaku)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (account_id, title, publish_date, publish_at,
                          data.get("content_type", ""), data.get("impressions"),
                          data.get("views"), data.get("cover_click_rate"),
                          data.get("likes"), data.get("comments"), data.get("saves"),
                          data.get("new_followers"), data.get("shares"),
                          data.get("avg_view_duration"), data.get("danmaku")))
                    inserted += 1
                elif planned_action == "skip":
                    skipped += 1
                elif planned_action == "error":
                    reasons = "; ".join(error.get("reason", "数据错误") for error in item.get("field_errors", []))
                    errors.append(f"第 {item.get('row_number', '?')} 行「{title[:20]}」未导入：{reasons or '数据错误'}")

            elif mode == "text":
                data = item.get("_text_data", {})
                publish_date = item.get("publish_date", "")
                publish_at = item.get("publish_at", "")
                likes = data.get("likes")
                saves = data.get("saves")
                comments = data.get("comments")
                content = data.get("content", "")
                cover = data.get("cover_url", "")
                content_type = data.get("content_type", "")
                planned_action = item.get("planned_action", "error")
                matched_note_id = item.get("_matched_note_id")

                if planned_action == "update":
                    # 获取已有 content 做智能合并
                    existing_row = conn.execute(
                        "SELECT content, cover_url FROM notes WHERE id = ? AND account_id = ?",
                        (matched_note_id, account_id)
                    ).fetchone()
                    if not existing_row:
                        raise ValueError("更新目标在确认阶段不可用")
                    existing_content = existing_row[0] or ""
                    if data.get('content_semantics') == 'clean_body':
                        existing_clean = build_clean_body_from_trace(title, existing_content)['clean_body_text']
                        merged_content = content or existing_clean
                    else:
                        merged_content = merge_existing_and_incoming_content(existing_content, content)
                    merged_cover, merged_has_cover = _merge_material_url_bundle(
                        {
                            'content': existing_content,
                            'cover_url': existing_row['cover_url'] or '',
                        },
                        {
                            'note': {'cover': data.get('cover_url_primary', '')},
                            'body_image_urls': data.get('body_image_urls', []),
                        },
                        overwrite,
                    )
                    merged_content = _align_collection_status_with_materials(
                        merged_content,
                        merged_has_cover,
                        len([url for url in merged_cover.split('|') if url]),
                    )

                    if overwrite:
                        cursor = conn.execute("""
                            UPDATE notes SET
                                content = ?,
                                cover_url = CASE WHEN ? != '' THEN ? ELSE cover_url END,
                                content_type = CASE WHEN ? != '' THEN ? ELSE content_type END,
                                publish_date = CASE WHEN ? != '' THEN ? ELSE publish_date END,
                                publish_at = CASE WHEN ? != '' THEN ? ELSE publish_at END,
                                record_date = datetime('now', 'localtime')
                            WHERE id = ? AND account_id = ?
                        """, (
                            merged_content,
                            merged_cover, merged_cover,
                            content_type, content_type,
                            publish_date, publish_date,
                            publish_at, publish_at,
                            matched_note_id, account_id,
                        ))
                    else:
                        cursor = conn.execute("""
                            UPDATE notes SET
                                content = ?,
                                cover_url = ?,
                                content_type = CASE
                                    WHEN (content_type = '' OR content_type IS NULL) AND ? != '' THEN ?
                                    ELSE content_type
                                END,
                                publish_date = CASE WHEN (publish_date = '' OR publish_date IS NULL) AND ? != '' THEN ? ELSE publish_date END,
                                publish_at = CASE WHEN (publish_at = '' OR publish_at IS NULL) AND ? != '' THEN ? ELSE publish_at END,
                                record_date = datetime('now', 'localtime')
                            WHERE id = ? AND account_id = ?
                        """, (
                            merged_content,
                            merged_cover,
                            content_type, content_type,
                            publish_date, publish_date,
                            publish_at, publish_at,
                            matched_note_id, account_id,
                        ))
                    if cursor.rowcount != 1:
                        raise ValueError("更新目标在确认阶段发生变化")
                    updated += 1

                elif planned_action == "skip":
                    skipped += 1

                elif planned_action == "insert":
                    conn.execute("""
                        INSERT INTO notes (account_id, title, publish_date, publish_at, views, likes, comments, saves,
                            content, cover_url, content_type, topic, hook)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        account_id, title, publish_date, publish_at, None,
                        likes, comments, saves, content, cover, content_type, '', '',
                    ))
                    inserted += 1

                elif planned_action == "error":
                    reasons = "; ".join(
                        error.get("reason", "数据错误") for error in item.get("field_errors", [])
                    )
                    errors.append(
                        f"第 {item.get('row_number', '?')} 行「{title[:20]}」未导入：{reasons or '数据错误'}"
                    )

                elif planned_action == "review":
                    pass

            if not item.get("publish_date"):
                missing_dates += 1

        except Exception as e:
            if mode == "text":
                if owns_connection:
                    conn.rollback()
                    conn.close()
                raise ValueError(f"文本导入确认失败：{e}") from e
            errors.append(f"「{title[:20]}」导入失败：{e}")

    if owns_connection:
        conn.commit()
        conn.close()
    return inserted, updated, skipped, missing_dates, errors


def import_notes_from_excel(account_id, file_path_or_buffer, overwrite=False):
    """兼容旧接口：解析 + 直接提交"""
    items, summary = parse_notes_from_excel(account_id, file_path_or_buffer, overwrite)
    inserted, updated, skipped, missing_dates, errors = commit_import_items(
        account_id, items, mode="excel", overwrite=overwrite
    )
    return inserted, updated, skipped, missing_dates, errors


def import_notes_from_text(account_id, text, overwrite=False):
    """兼容旧接口：解析 + 直接提交"""
    items, summary = parse_notes_from_text(account_id, text, overwrite)
    inserted, updated, skipped, missing_dates, errors = commit_import_items(
        account_id, items, mode="text", overwrite=overwrite
    )
    return inserted, updated, skipped, missing_dates, errors
