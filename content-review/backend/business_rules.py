"""跨接口复用的业务规则纯函数。"""

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional


MISSING_VALUES = {"", "nan", "null", "none", "undefined", "-"}


def nullable_number(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, str) and value.strip().lower() in MISSING_VALUES:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _metric_value(record: Dict[str, Any], primary: str, fallback: str) -> Optional[float]:
    value = nullable_number(record.get(primary))
    return value if value is not None else nullable_number(record.get(fallback))


def interaction_count(record: Dict[str, Any]) -> Optional[float]:
    values = (
        _metric_value(record, "likes", "total_likes"),
        _metric_value(record, "saves", "total_saves"),
        _metric_value(record, "comments", "total_comments"),
    )
    if any(value is None for value in values):
        return None
    return sum(values)


def engagement_rate(record: Dict[str, Any], decimals: Optional[int] = None) -> Optional[float]:
    views = _metric_value(record, "views", "total_views")
    interactions = interaction_count(record)
    if views is None or views <= 0 or interactions is None:
        return None
    value = interactions / views * 100
    return value if decimals is None else round(value, decimals)


def aggregate_metrics(records: Iterable[Dict[str, Any]], decimals: Optional[int] = None) -> Dict[str, Any]:
    total_views = 0.0
    total_interactions = 0.0
    evidence_note_ids: List[Any] = []
    sample_size = 0
    for record in records:
        views = _metric_value(record, "views", "total_views")
        interactions = interaction_count(record)
        if views is None or views <= 0 or interactions is None:
            continue
        total_views += views
        total_interactions += interactions
        sample_size += 1
        if record.get("id") is not None:
            evidence_note_ids.append(record["id"])
    rate = total_interactions / total_views * 100 if total_views > 0 else None
    if rate is not None and decimals is not None:
        rate = round(rate, decimals)
    return {
        "total_views": int(total_views) if total_views.is_integer() else total_views,
        "total_interactions": int(total_interactions) if total_interactions.is_integer() else total_interactions,
        "engagement_rate": rate,
        "sample_size": sample_size,
        "evidence_note_ids": evidence_note_ids,
    }


def note_cover_click_rate_percent(value: Any, decimals: Optional[int] = None) -> Optional[float]:
    number = nullable_number(value)
    if number is None:
        return None
    result = number * 100
    return result if decimals is None else round(result, decimals)


def weekly_cover_click_rate_percent(value: Any, decimals: Optional[int] = None) -> Optional[float]:
    number = nullable_number(value)
    if number is None:
        return None
    return number if decimals is None else round(number, decimals)


def has_continuous_weekly_comparison(current_row: Dict[str, Any], previous_row: Dict[str, Any]) -> bool:
    if not current_row or not previous_row:
        return False
    try:
        current = datetime.strptime(str(current_row.get("week_date"))[:10], "%Y-%m-%d")
        previous = datetime.strptime(str(previous_row.get("week_date"))[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return False
    return 5 <= (current - previous).days <= 9


def rank_top_content(records: Iterable[Dict[str, Any]], metric: str = "views", limit: int = 5) -> List[Dict[str, Any]]:
    valid = [record for record in records if nullable_number(record.get(metric)) is not None]
    return sorted(valid, key=lambda record: nullable_number(record.get(metric)), reverse=True)[:limit]
