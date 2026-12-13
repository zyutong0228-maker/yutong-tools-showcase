import math
import re
from dataclasses import dataclass
from datetime import date, datetime


MISSING_MARKERS = {"", "nan", "nat", "null", "undefined", "-", "none"}


@dataclass(frozen=True)
class ParseResult:
    value: object = None
    state: str = "valid"
    reason: str = ""


def is_missing(value):
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return str(value).strip().lower() in MISSING_MARKERS


def json_safe_raw_value(value):
    """把表格原始值转换成稳定且严格 JSON 可序列化的值。"""
    if is_missing(value):
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        if math.isfinite(value):
            return float(value)
        return "Infinity" if value > 0 else "-Infinity"
    if isinstance(value, str):
        return value

    item = getattr(value, "item", None)
    if callable(item):
        try:
            scalar = item()
        except (TypeError, ValueError, OverflowError):
            scalar = value
        if scalar is not value:
            return json_safe_raw_value(scalar)
    return str(value)


def parse_nonnegative_integer(value):
    if is_missing(value):
        return ParseResult(state="missing")
    raw = str(value).strip().replace(",", "").replace("，", "")
    multiplier = 10000 if raw.endswith("万") else 1
    if multiplier != 1:
        raw = raw[:-1].strip()
    try:
        number = float(raw) * multiplier
    except (TypeError, ValueError, OverflowError):
        return ParseResult(state="invalid", reason="无法解析为数字")
    if not math.isfinite(number) or number < 0:
        return ParseResult(state="invalid", reason="必须为非负整数")
    rounded = round(number)
    if abs(number - rounded) > 1e-9:
        return ParseResult(state="invalid", reason="必须为非负整数")
    return ParseResult(value=int(rounded))


def parse_percentage(value, *, field_contract="percent_points"):
    """按字段来源契约解析百分比，避免各页面自行猜测口径。"""
    if is_missing(value):
        return ParseResult(state="missing")
    raw = str(value).strip().replace(",", "").replace("，", "")
    explicit_percent = raw.endswith("%") or raw.endswith("％")
    if explicit_percent:
        raw = raw[:-1].strip()
    try:
        number = float(raw)
    except (TypeError, ValueError, OverflowError):
        return ParseResult(state="invalid", reason="无法解析为百分比")
    if not math.isfinite(number) or number < 0:
        return ParseResult(state="invalid", reason="百分比不得为负数")
    if field_contract == "note_cover_click_rate_fraction":
        if explicit_percent:
            number /= 100
        elif number > 1:
            number /= 100
        if number > 1:
            return ParseResult(state="invalid", reason="笔记封面点击率必须在 0% 到 100% 之间")
        return ParseResult(value=number)
    if field_contract == "percent_points":
        if not explicit_percent and 0 <= number <= 1:
            number *= 100
        return ParseResult(value=number)
    return ParseResult(state="invalid", reason="未知百分比字段契约")


def split_publish_date_text(value):
    """从平台时间文案中拆出日期片段与尾随地区或说明。"""
    if is_missing(value):
        return "", ""
    text = re.sub(r"\s+", " ", str(value).strip())
    text = re.sub(r"^发布于\s*", "", text)
    match = re.match(
        r"^(?P<date>"
        r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"
        r"(?:[ T]\d{1,2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:?\d{2})?)?"
        r"|\d{4}年\d{1,2}月\d{1,2}日"
        r"(?:\s*\d{1,2}时\d{1,2}分?(?:\d{1,2}秒)?)?"
        r"|\d{1,2}[-/]\d{1,2}"
        r")",
        text,
    )
    if not match:
        return "", text
    date_text = match.group("date").strip()
    trailing_text = text[match.end():].strip()
    trailing_text = re.sub(r"^发布于\s*", "", trailing_text).strip()
    return date_text, trailing_text


def parse_publish_date(value, anchor_date=None):
    if is_missing(value):
        return ParseResult(state="missing", reason="未提供发布日期")
    if isinstance(value, (datetime, date)):
        return ParseResult(value=value.strftime("%Y-%m-%d"))
    text, _ = split_publish_date_text(value)
    if not text:
        return ParseResult(state="invalid", reason="无法识别日期格式")
    for pattern in (
        r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T].*)?$",
        r"^(\d{4})年(\d{1,2})月(\d{1,2})日(?:\s*.*)?$",
    ):
        match = re.match(pattern, text)
        if match:
            try:
                parsed = date(*(int(part) for part in match.groups()))
                return ParseResult(value=parsed.isoformat())
            except ValueError:
                return ParseResult(state="invalid", reason="日期无效")
    match = re.match(r"^(\d{1,2})[-/](\d{1,2})$", text)
    if match:
        if not anchor_date:
            return ParseResult(state="review", reason="日期缺少年份且没有可靠时间锚点")
        anchor = anchor_date.date() if isinstance(anchor_date, datetime) else anchor_date
        try:
            inferred = date(anchor.year, int(match.group(1)), int(match.group(2)))
            if inferred > anchor:
                inferred = date(anchor.year - 1, inferred.month, inferred.day)
            if (anchor - inferred).days > 90:
                return ParseResult(state="review", reason="日期缺少年份，现有时间锚点不足以可靠推断")
            return ParseResult(value=inferred.isoformat(), state="inferred", reason=f"根据 {anchor.isoformat()} 推断年份")
        except ValueError:
            return ParseResult(state="invalid", reason="日期无效")
    return ParseResult(state="invalid", reason="无法识别日期格式")


def summarize_actions(items):
    summary = {f"{action}_count": 0 for action in ("insert", "update", "skip", "error", "review")}
    for item in items:
        key = f"{item.get('planned_action', 'error')}_count"
        if key in summary:
            summary[key] += 1
    summary["total_count"] = len(items)
    return summary
