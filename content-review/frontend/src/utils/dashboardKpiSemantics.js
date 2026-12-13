import {
  SAMPLE_STATUS,
  aggregateMetrics,
  buildTrendResult,
  nullableNumber,
  rankTopContent,
} from './businessRules.js'
import {
  formatDateKey,
  getLatestPublishDateAnchor,
  getPublishDate,
  getRecentDateWindow,
  isDateInWindow,
} from './dateRange.js'
import { getDayDistance, hasContinuousWeeklyComparison } from './trustMetrics.js'
import { computeCoverClickRate } from './weeklyReport/matrixReport.js'

function sumCompleteMetric(records, field) {
  if (!records.length) return null
  const values = records.map(record => nullableNumber(record?.[field]))
  if (values.some(value => value === null)) return null
  return values.reduce((sum, value) => sum + value, 0)
}

function getPreviousDateWindow(window, days) {
  if (!window?.start) return null
  const previousEnd = new Date(window.start)
  previousEnd.setDate(previousEnd.getDate() - 1)
  return getRecentDateWindow(previousEnd, days)
}

function buildPeriodMetrics(notes, window, { topLimit = 2 } = {}) {
  const periodNotes = window
    ? notes.filter(note => isDateInWindow(getPublishDate(note), window))
    : []
  const aggregate = aggregateMetrics(periodNotes, 1)
  const coverClick = computeCoverClickRate(periodNotes)
  const start = window ? formatDateKey(window.start) : ''
  const end = window ? formatDateKey(window.end) : ''

  return {
    start: start || null,
    end: end || null,
    periodLabel: start && end ? `${start} 至 ${end}` : null,
    notes: periodNotes,
    noteCount: periodNotes.length,
    views: sumCompleteMetric(periodNotes, 'views'),
    missingViewsCount: periodNotes.filter(note => nullableNumber(note?.views) === null).length,
    engagementRate: aggregate.engagement_rate,
    engagementSampleCount: aggregate.sample_size,
    coverClickRate: coverClick.value,
    coverClickSampleCount: coverClick.count,
    topNotes: rankTopContent(periodNotes, { metric: 'views', limit: topLimit }),
  }
}

function getContentComparisonReason({ current, previous, currentValue, previousValue, metricLabel }) {
  if (!current?.periodLabel) return '当前没有可用内容，暂无对比。'
  if (!previous?.noteCount) return '前一个 7 日周期没有内容，暂无对比。'
  if (currentValue === null || previousValue === null) return `${metricLabel}数据不完整，暂无对比。`
  if (previousValue === 0) return `前一个 7 日周期的${metricLabel}为 0，暂无对比。`
  return '两个 7 日周期暂不具备对比条件。'
}

function buildContentComparison({ current, previous, metricName, metricLabel, currentValue, previousValue }) {
  const trend = buildTrendResult({
    current: currentValue,
    previous: previousValue,
    metricName,
    currentPeriod: current,
    previousPeriod: previous,
    sampleStatus: current?.noteCount > 0 && previous?.noteCount > 0
      ? SAMPLE_STATUS.sufficient
      : SAMPLE_STATUS.insufficient,
    evidenceNoteIds: [...(current?.notes || []), ...(previous?.notes || [])]
      .map(note => note?.id)
      .filter(id => id != null),
  })
  const value = trend.change_percent
  if (value === null) {
    return {
      value: null,
      text: '暂无对比',
      type: 'neutral',
      reason: getContentComparisonReason({ current, previous, currentValue, previousValue, metricLabel }),
    }
  }
  if (value === 0) {
    return {
      value,
      text: '持平',
      type: 'neutral',
      reason: '较前一个 7 日周期持平。',
    }
  }
  const direction = value > 0 ? '上涨' : '下降'
  return {
    value,
    text: `${Math.abs(value).toFixed(1)}%`,
    type: value > 0 ? 'up' : 'down',
    reason: `较前一个 7 日周期${direction} ${Math.abs(value).toFixed(1)}%。`,
  }
}

export function buildDashboardContentMetrics(notes = [], { days = 7, topLimit = 2 } = {}) {
  const anchor = getLatestPublishDateAnchor(notes)
  const window = getRecentDateWindow(anchor, days)
  const previousWindow = getPreviousDateWindow(window, days)
  const current = buildPeriodMetrics(notes, window, { topLimit })
  const previous = buildPeriodMetrics(notes, previousWindow, { topLimit: 0 })

  return {
    ...current,
    anchor: current.end,
    previous,
    comparisons: {
      views: buildContentComparison({
        current,
        previous,
        metricName: 'views',
        metricLabel: '观看量',
        currentValue: current.views,
        previousValue: previous.views,
      }),
      engagementRate: buildContentComparison({
        current,
        previous,
        metricName: 'engagement_rate',
        metricLabel: '互动率',
        currentValue: current.engagementRate,
        previousValue: previous.engagementRate,
      }),
      coverClickRate: buildContentComparison({
        current,
        previous,
        metricName: 'cover_click_rate',
        metricLabel: '封面点击率',
        currentValue: current.coverClickRate,
        previousValue: previous.coverClickRate,
      }),
    },
  }
}

export function formatDashboardDate(value) {
  const date = getPublishDate({ publish_date: value })
  return date ? `${date.getMonth() + 1}月${date.getDate()}日` : ''
}

export function formatDashboardDateRange(start, end) {
  const startText = formatDashboardDate(start)
  const endText = formatDashboardDate(end)
  return startText && endText ? `${startText}至${endText}` : ''
}

export function formatDashboardCompactDateRange(start, end) {
  const startDate = getPublishDate({ publish_date: start })
  const endDate = getPublishDate({ publish_date: end })
  if (!startDate || !endDate) return ''

  const formatDate = (date) => `${date.getFullYear()}-${date.getMonth() + 1}-${date.getDate()}`
  return `${formatDate(startDate)}至${formatDate(endDate)}`
}

export function getWeeklyComparisonReason(currentRow, previousRow) {
  if (!currentRow) return '暂无周数据，暂无对比。'
  if (!previousRow) return '只有一次周数据，暂无对比。'
  const distance = getDayDistance(currentRow.week_date, previousRow.week_date)
  if (distance === null) return '周数据日期不完整，暂无对比。'
  if (!hasContinuousWeeklyComparison(currentRow, previousRow)) {
    return `近两次周数据相隔 ${Math.abs(distance)} 天，暂不计算。`
  }
  return ''
}

export function isElementOverflowing(element) {
  if (!element) return false
  return element.scrollWidth > element.clientWidth + 1 || element.scrollHeight > element.clientHeight + 1
}
