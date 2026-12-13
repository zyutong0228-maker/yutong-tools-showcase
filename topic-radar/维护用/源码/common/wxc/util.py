"""通用小工具：时区、日期范围、原子写入、文件名清洗、输出。"""

import json
import os
import re
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

# 视频号发布时间统一按北京时间换算，不依赖电脑本机时区。
CHINA_TZ = timezone(timedelta(hours=8), "Asia/Shanghai")


class UserError(Exception):
    """可以直接展示给用户的错误。"""


class PageDisconnected(UserError):
    """网页进度连接已断开，搜索可据此保留已经拿到的部分结果。"""


class StructuredUserError(UserError):
    """带结构化字段的大白话错误（如搜索方式失效时附带备用方案）。"""

    def __init__(self, message, payload=None):
        super().__init__(message)
        self.payload = dict(payload or {})
        self.payload.setdefault("错误", message)


def now():
    return datetime.now(CHINA_TZ)


def today():
    return now().date()


def from_timestamp(seconds):
    return datetime.fromtimestamp(int(seconds), CHINA_TZ)


def iso(value):
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def parse_date(value, label="日期"):
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except ValueError as error:
        raise UserError(f"{label}格式要写成 年-月-日，例如 2026-05-10，收到的是：{value}") from error


def resolve_range(days=0, start=None, end=None, all_works=False, required=True):
    """把用户选择的范围变成 (开始日期, 结束日期)，首尾都包含。

    全部作品返回 (None, None)。required=True 时没选范围直接报错，绝不默认全量。
    """
    if all_works:
        if days or start or end:
            raise UserError("“全部作品”不能和日期范围一起用，请二选一")
        return None, None
    if days:
        if int(days) < 1:
            raise UserError("最近天数必须大于 0")
        if start or end:
            raise UserError("“最近 N 天”不能和开始/结束日期一起用，请二选一")
        end_date = today()
        return end_date - timedelta(days=int(days) - 1), end_date
    if start or end:
        if not (start and end):
            raise UserError("开始日期和结束日期要一起给")
        start_date = parse_date(start, "开始日期")
        end_date = parse_date(end, "结束日期")
        if start_date > end_date:
            raise UserError("开始日期不能晚于结束日期")
        return start_date, end_date
    if required:
        raise UserError("还没选日期范围。请选：某一天、最近 N 天、某天到某天，或明确说“全部作品”")
    return None, None


def in_range(day, start, end):
    if start and day < start:
        return False
    if end and day > end:
        return False
    return True


def range_label(start, end):
    if not start and not end:
        return "全部作品"
    if start == end:
        return f"{start.isoformat()}（单日）"
    return f"{start.isoformat()} 至 {end.isoformat()}（首尾都含）"


_BAD_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t\x00-\x1f]')


def safe_name(text, max_len=40):
    """把标题变成可用的文件夹名：去掉系统不允许的字符、话题标签和多余空格。"""
    value = str(text or "")
    value = re.sub(r"#\S+", " ", value)
    value = _BAD_CHARS.sub(" ", value)
    value = re.sub(r"\s+", " ", value).strip().strip(".").strip()
    if len(value) > max_len:
        value = value[:max_len].rstrip()
    return value or "无标题"


def atomic_write_text(path, text):
    """先写临时文件再改名，中途被打断也不会留下半截文件。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=".tmp-", suffix=path.suffix, dir=str(path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path, data):
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2, default=iso) + "\n")


def read_json(path, default=None):
    path = Path(path)
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


_URL = re.compile(r"(?:https?|wss?)://[^\s\"'<>)\]]+|//[a-z0-9.-]+\.[a-z]{2,}/[^\s\"'<>)\]]+", re.IGNORECASE)
_SECRET = re.compile(
    r"(?<![\w-])(?P<quote>[\"']?)"
    r"(?P<key>urltoken|url_token|token|sign|signature|authkey|encfilekey|decodekey|decode_key|svrbypass|basedata|x-wechat-key"
    r"|api[_-]?key|x-api-key|authorization|secret|password|passwd|access[_-]?token|refresh[_-]?token|deepseek[_-]?key)"
    r"(?P=quote)(?P<separator>\s*[=:]\s*)"
    r"(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^&\s,\"'}\]]+)",
    re.IGNORECASE,
)
_BEARER = re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{6,}", re.IGNORECASE)
_API_KEY_LITERAL = re.compile(r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{8,}")


def scrub(text):
    """去掉报错里的网址、密钥和签名参数，避免把敏感信息写进清单、任务记录或展示给用户。"""
    value = _URL.sub("[网址已隐藏]", str(text or ""))
    value = _BEARER.sub(r"\1 [已隐藏]", value)
    value = _API_KEY_LITERAL.sub("[密钥已隐藏]", value)
    return _SECRET.sub(r"\g<key>\g<separator>[已隐藏]", value)[:500]


_CONTACT_MASK = "[已隐藏联系方式]"
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_URL_RE = re.compile(r"https?://[^\s<>\"，。！？；、]+", re.IGNORECASE)
_MOBILE_RE = re.compile(r"(?<!\d)(?:\+?86[-\s]?)?1[3-9]\d(?:[-\s]?\d{4}){2}(?!\d)")
_LANDLINE_RE = re.compile(
    r"(?<!\d)(?:0\d{2,3}[-\s]\d{7,8}|400[-\s]?\d{3}[-\s]?\d{4}|800[-\s]?\d{3}[-\s]?\d{4})(?!\d)"
)
_HANDLE_CUE_RE = re.compile(
    r"(?P<cue>(?:微信号?|vx|v信|威信|wechat|qq号?|扣扣|企鹅号?|联系(?:方式|我|电话|微信)?|加我|私信|手机号|电话|咨询电话)\s*[:：号是+＋]?\s*)"
    r"(?P<val>[A-Za-z0-9_+-]{4,28})",
    re.IGNORECASE,
)



def sanitize_contacts(text):
    """隐藏公开文字中的联系方式、随手附的网址和常见密钥，不截断剩余内容。"""
    cleaned = str(text or "")
    if not cleaned:
        return ""
    cleaned = _EMAIL_RE.sub(_CONTACT_MASK, cleaned)
    cleaned = _URL_RE.sub(_CONTACT_MASK, cleaned)
    cleaned = _MOBILE_RE.sub(_CONTACT_MASK, cleaned)
    cleaned = _LANDLINE_RE.sub(_CONTACT_MASK, cleaned)
    cleaned = _HANDLE_CUE_RE.sub(lambda m: m.group("cue") + _CONTACT_MASK, cleaned)
    cleaned = _BEARER.sub(r"\1 [已隐藏]", cleaned)
    cleaned = _API_KEY_LITERAL.sub("[密钥已隐藏]", cleaned)
    return _SECRET.sub(r"\g<key>\g<separator>[已隐藏]", cleaned)



def emit(data):
    """统一输出 JSON，AI 读取后用中文转述给用户。"""
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2, default=iso) + "\n")
    sys.stdout.flush()


def say(text):
    """进度提示，写到标准错误，避免混进 JSON 结果。"""
    sys.stderr.write(str(text) + "\n")
    sys.stderr.flush()


def human_size(num_bytes):
    if not num_bytes:
        return "未知"
    value = float(num_bytes)
    for unit in ["B", "KB", "MB", "GB"]:
        if value < 1024 or unit == "GB":
            return f"{value:.0f}{unit}" if unit in ("B", "KB") else f"{value:.1f}{unit}"
        value /= 1024
    return f"{value:.1f}GB"
