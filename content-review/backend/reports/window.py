"""Publication windows; never substitute record_date for publish_date."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from report_service import ReportServiceError


def parse_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def resolve_window(notes, period):
    mode = period.get('mode', 'week')
    if mode not in {'week', 'fortnight', 'month', 'custom'} or period.get('timezone') != 'Asia/Shanghai':
        raise ReportServiceError('invalid_report_input', '周期或时区格式无效')
    dates = [d for n in notes if (d := parse_date(n.get('publish_date')))]
    anchor = max(dates) if dates else None
    if mode == 'custom':
        start, end = period.get('dateFrom'), period.get('dateTo')
        for value in (start, end):
            if value and (not parse_date(value) or str(parse_date(value)) != value):
                raise ReportServiceError('invalid_report_input', '自定义日期格式无效')
        start, end = parse_date(start), parse_date(end)
        if start and end and start > end:
            raise ReportServiceError('invalid_report_input', '开始日期不能晚于结束日期')
    else:
        end = anchor
        start = end - timedelta(days={'week': 6, 'fortnight': 13, 'month': 29}[mode]) if end else None
    selected = [n for n in notes if (d := parse_date(n.get('publish_date'))) and
                (start is None or d >= start) and (end is None or d <= end) and
                (mode == 'custom' or anchor is not None)]
    # An open custom range is closed over available publication dates for persistence.
    resolved_start = start or (min(dates) if dates else datetime.now(ZoneInfo('Asia/Shanghai')).date())
    resolved_end = end or (max(dates) if dates else resolved_start)
    if resolved_end < resolved_start:
        if start is not None: resolved_end = resolved_start
        else: resolved_start = resolved_end
    if mode != 'custom' and anchor is None:
        resolved_start = resolved_end = datetime.now(ZoneInfo('Asia/Shanghai')).date()
    label = (f'{start} 至 {end}' if start and end else f'{start} 之后' if start else
             f'{end} 之前' if end else '自定义区间' if mode == 'custom' else
             '数据期近 7 天' if mode == 'week' else '数据期近 30 天')
    return selected, {
        'dateFrom': str(resolved_start), 'dateTo': str(resolved_end),
        'timezone': 'Asia/Shanghai', 'preset': {'week': '7d', 'fortnight': '14d', 'month': '30d', 'custom': 'custom'}[mode],
        'label': label,
    }, {'dateFrom': str(start) if start else '', 'dateTo': str(end) if end else '',
        'anchor': str(anchor) if anchor else ''}
