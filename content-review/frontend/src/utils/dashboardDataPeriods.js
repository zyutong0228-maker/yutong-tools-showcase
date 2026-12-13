import { toMetricNumber } from './numberFormat.js'

function normalizeDateKey(value) {
  const match = String(value || '').trim().match(/^(\d{4})-(\d{2})-(\d{2})$/)
  if (!match) return null
  const date = new Date(`${match[1]}-${match[2]}-${match[3]}T00:00:00Z`)
  return Number.isNaN(date.getTime()) || date.toISOString().slice(0, 10) !== match[0]
    ? null
    : match[0]
}

function parseContentPeriod(value) {
  const match = String(value || '').trim().match(/^(\d{4}-\d{2}-\d{2})\s+至\s+(\d{4}-\d{2}-\d{2})$/)
  if (!match) return { start: null, end: null, label: null }
  const start = normalizeDateKey(match[1])
  const end = normalizeDateKey(match[2])
  if (!start || !end || start > end) return { start: null, end: null, label: null }
  return { start, end, label: `${start} 至 ${end}` }
}

export function getDashboardPeriodState(reportPeriod, topContentPeriod) {
  const accountDataEnd = normalizeDateKey(reportPeriod)
  const content = parseContentPeriod(topContentPeriod)
  return {
    accountDataEnd,
    contentDataStart: content.start,
    contentDataEnd: content.end,
    accountPeriodText: accountDataEnd
      ? `账号周数据截至 ${accountDataEnd}`
      : '账号周数据暂无日期',
    contentPeriodText: content.label
      ? `内容数据 ${content.label}`
      : '内容数据暂无日期',
    accountWeeklyPending: Boolean(accountDataEnd && content.end && content.end > accountDataEnd),
  }
}

export function calculatePeriodPercentChange(currentValue, previousValue, canCompare) {
  if (!canCompare) return null
  const current = toMetricNumber(currentValue)
  const previous = toMetricNumber(previousValue)
  if (current === null || previous === null || previous === 0) return null
  return (current - previous) / previous * 100
}
