import { aggregateTrendMetrics, buildTrendSeries, trendMetricValue, trendPeriod } from './trendSeries.js'

const DAY_MS = 86400000
const utc = value => new Date(`${value}T00:00:00Z`)
const iso = date => date.toISOString().slice(0, 10)
const addDays = (value, count) => {
  const date = utc(value)
  date.setUTCDate(date.getUTCDate() + count)
  return iso(date)
}

export function isRateCompareMetric(metric) {
  return metric === 'engagement_rate' || metric === 'cover_click_rate'
}

export function compareTrendGrain(start, end, selectedGrain = 'week', drilled = false) {
  if (!start || !end) return 'day'
  const days = Math.round((utc(end) - utc(start)) / DAY_MS) + 1
  if (drilled || days <= 20) return 'day'
  return selectedGrain === 'month' ? 'month' : 'week'
}

export function buildCompareColumns(start, end, grain) {
  if (!start || !end || start > end) return []
  const columns = []
  if (grain === 'day') {
    for (let date = start; date <= end; date = addDays(date, 1)) {
      columns.push({ key: date, start: date, end: date, label: date.slice(5).replace('-', '/'), tooltip: date })
    }
    return columns
  }
  let period = trendPeriod(start, grain)
  while (period.start <= end) {
    const label = grain === 'month'
      ? period.start.slice(0, 7).replace('-', '/')
      : `${period.start.slice(5).replace('-', '/')}–${period.end.slice(5).replace('-', '/')}`
    columns.push({
      key: period.start,
      start: period.start,
      end: period.end,
      label,
      tooltip: grain === 'month' ? `${period.start.slice(0, 4)}年${period.start.slice(5, 7)}月` : `${period.start} 至 ${period.end}`,
    })
    period = trendPeriod(addDays(period.end, 1), grain)
  }
  return columns
}

export function getCompareHeaders(metric, grain) {
  const rate = isRateCompareMetric(metric)
  const primary = rate ? (metric === 'cover_click_rate' ? '封面点击率' : '互动率') : '合计'
  const metricName = metric === 'views' ? '观看量' : metric === 'total_interaction' ? '互动量' : primary
  const tooltip = metric === 'cover_click_rate'
    ? '这段时间所有笔记合起来算：总点击 ÷ 总曝光。不是几篇的平均。'
    : metric === 'engagement_rate'
      ? '这段时间所有笔记合起来算：（点赞 + 收藏 + 评论）÷ 总观看。不是几篇的平均。'
      : `这段时间所有笔记的${metricName}加起来。`
  return {
    primary,
    secondary: rate ? '单篇最高' : '篇均',
    tertiary: rate ? '单篇最低' : '单篇最高',
    trend: `每${grain === 'day' ? '天' : grain === 'week' ? '周' : '月'}走势`,
    tooltip,
  }
}

export function buildCompareModel({ accounts, rowsForAccount, start, end, metric = 'views', selectedGrain = 'week', drilled = false }) {
  const grain = compareTrendGrain(start, end, selectedGrain, drilled)
  const columns = buildCompareColumns(start, end, grain)
  const rate = isRateCompareMetric(metric)
  const rows = accounts.map((account, order) => {
    const notes = rowsForAccount(account.id)
    const hasNotes = notes.length > 0
    const aggregate = hasNotes ? aggregateTrendMetrics(notes) : null
    const primary = hasNotes ? trendMetricValue(aggregate, metric) : null
    const values = notes.map(note => {
      const value = trendMetricValue(note, metric)
      if (value == null || !Number.isFinite(value)) return null
      if (metric === 'cover_click_rate' && !(Number(note.impressions) > 0)) return null
      return value
    }).filter(value => value != null)
    const secondary = !hasNotes ? null : rate ? (values.length ? Math.max(...values) : null) : primary == null ? null : primary / notes.length
    const tertiary = !hasNotes ? null : rate ? (values.length ? Math.min(...values) : null) : values.length ? Math.max(...values) : null
    const series = buildTrendSeries(notes, grain)
    const byPeriod = new Map(series.map(row => [row.periodStart, row]))
    const cells = columns.map(column => byPeriod.get(column.key) || null)
    return {
      account,
      order,
      noteCount: notes.length,
      hasNotes,
      primary,
      secondary,
      tertiary,
      barRatio: 0,
      trend: cells.map(row => row ? trendMetricValue(row, metric) : null),
      trendCounts: cells.map(row => row?.noteCount || 0),
    }
  })
  const maximum = Math.max(0, ...rows.map(row => row.primary).filter(value => value != null && Number.isFinite(value)))
  rows.forEach(row => { row.barRatio = maximum > 0 && row.primary != null ? Math.max(0, row.primary / maximum) : 0 })
  rows.sort((a, b) => {
    if (a.hasNotes !== b.hasNotes) return a.hasNotes ? -1 : 1
    if ((a.primary == null) !== (b.primary == null)) return a.primary == null ? 1 : -1
    return (b.primary ?? 0) - (a.primary ?? 0) || a.order - b.order
  })
  return { grain, columns, rows, headers: getCompareHeaders(metric, grain), hasData: rows.some(row => row.hasNotes) }
}

export function getVisibleAxisLabels(columns, width, measureText) {
  if (!width || width <= 0) return []
  const step = width / Math.max(1, columns.length)
  let previousRight = -Infinity
  return columns.flatMap((column, index) => {
    const center = step * (index + 0.5)
    const left = center - measureText(column.label) / 2
    const right = center + measureText(column.label) / 2
    if (left < 0 || right > width || left < previousRight + 8) return []
    previousRight = right
    return [index]
  })
}
