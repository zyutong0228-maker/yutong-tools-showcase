import { engagementRate, interactionCount, nullableNumber } from '../../utils/businessRules.js'

export const TREND_GRAINS = [['note', '逐篇'], ['week', '按周'], ['month', '按月']]
const dateOf = row => row.week_date || row.publish_date || ''
const iso = date => date.toISOString().slice(0, 10)
const utcDate = value => new Date(`${value}T00:00:00Z`)
const addDays = (value, days) => { const date = utcDate(value); date.setUTCDate(date.getUTCDate() + days); return iso(date) }

export function trendPeriod(date, grain) {
  if (grain === 'month') {
    const start = `${date.slice(0, 7)}-01`
    const next = utcDate(start); next.setUTCMonth(next.getUTCMonth() + 1)
    return { start, end: addDays(iso(next), -1) }
  }
  if (grain === 'week') {
    const start = addDays(date, -((utcDate(date).getUTCDay() + 6) % 7))
    return { start, end: addDays(start, 6) }
  }
  return { start: date, end: date }
}

export function chooseTrendGrain(rows, range) {
  if (range === '7days' || range === '14days') return 'note'
  const countByAccount = new Map()
  rows.forEach(row => countByAccount.set(row.account_id, (countByAccount.get(row.account_id) || 0) + 1))
  if (Math.max(0, ...countByAccount.values()) <= 40) return 'note'
  const weeks = new Set(rows.map(row => trendPeriod(dateOf(row), 'week').start))
  return weeks.size > 26 ? 'month' : 'week'
}

export function trendMetricValue(row, key) {
  if (key === 'engagement_rate') return engagementRate(row, 1)
  if (key === 'total_interaction') return interactionCount(row)
  const number = nullableNumber(row?.[key])
  if (number == null) return null
  if (key === 'cover_click_rate' && row.cover_click_rate_unit !== 'percent') return number > 0 && number < 1 ? number * 100 : number
  return number
}

// Recorded cover rates are weighted by actual impressions, never by views.
export function aggregateTrendMetrics(notes) {
  const sum = key => notes.every(row => nullableNumber(row[key]) !== null) ? notes.reduce((total, row) => total + Number(row[key]), 0) : null
  const rateComplete = notes.every(row => trendMetricValue(row, 'cover_click_rate') !== null && nullableNumber(row.impressions) !== null && Number(row.impressions) >= 0 && (Number(row.impressions) > 0 || trendMetricValue(row, 'cover_click_rate') === 0))
  const impressions = sum('impressions')
  const rate = rateComplete && impressions > 0 ? notes.reduce((total, row) => total + trendMetricValue(row, 'cover_click_rate') * Number(row.impressions), 0) / impressions : null
  return {
    views: sum('views'), total_likes: sum('total_likes'), total_saves: sum('total_saves'), total_comments: sum('total_comments'),
    impressions, cover_click_rate: rate, cover_click_rate_unit: 'percent',
    coverRateReason: rate == null ? '缺少有效曝光量或点击率，无法汇总' : '',
  }
}

export function sortTrendNotes(rows) {
  return [...rows].sort((a, b) => {
    const date = dateOf(a).localeCompare(dateOf(b))
    if (date) return date
    if (a.publish_at && !b.publish_at) return -1
    if (!a.publish_at && b.publish_at) return 1
    return (a.publish_at || '').localeCompare(b.publish_at || '') || Number(a.id || 0) - Number(b.id || 0)
  })
}

export function buildTrendSeries(rows, grain = 'note') {
  const sorted = sortTrendNotes(rows)
  if (grain === 'note') return sorted
  const buckets = new Map()
  for (const row of sorted) {
    const period = trendPeriod(dateOf(row), grain)
    const key = `${row.account_id}:${period.start}`
    if (!buckets.has(key)) buckets.set(key, { period, rows: [] })
    buckets.get(key).rows.push(row)
  }
  return [...buckets.values()].map(({ period, rows: notes }) => {
    const first = dateOf(notes[0]); const last = dateOf(notes.at(-1))
    const short = value => value.slice(5).replace('-', '/')
    return {
      id: `${notes[0].account_id}:${period.start}`, account_id: notes[0].account_id,
      week_date: period.start, periodStart: period.start, periodEnd: period.end,
      actualStart: first, actualEnd: last, grain, noteCount: notes.length,
      displayLabel: grain === 'month' ? period.start.slice(0, 7).replace('-', '/') : `${short(first)}–${short(last)}`,
      title: `${grain === 'month' ? period.start.slice(0, 7) : `${first} 至 ${last}`} · ${notes.length} 篇笔记`,
      ...aggregateTrendMetrics(notes),
    }
  })
}

export function getTrendDrillRange(row, start, end) {
  return {
    start: row.periodStart > start ? row.periodStart : start,
    end: row.periodEnd < end ? row.periodEnd : end,
    label: row.grain === 'month' ? row.displayLabel : `${row.periodStart} 至 ${row.periodEnd}`,
  }
}

export function getTrendTooltipPosition({ x, y, width, height, boxWidth, boxHeight, gap = 12, padding = 8 }) {
  const left = x + gap + boxWidth <= width - padding ? x + gap : x - gap - boxWidth
  const top = y - boxHeight - gap >= padding ? y - boxHeight - gap : y + gap
  return {
    left: Math.max(padding, Math.min(left, Math.max(padding, width - boxWidth - padding))),
    top: Math.max(padding, Math.min(top, Math.max(padding, height - boxHeight - padding))),
  }
}
