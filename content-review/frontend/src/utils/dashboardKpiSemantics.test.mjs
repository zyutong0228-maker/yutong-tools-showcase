import assert from 'node:assert/strict'

import {
  buildDashboardContentMetrics,
  formatDashboardCompactDateRange,
  formatDashboardDate,
  formatDashboardDateRange,
  getWeeklyComparisonReason,
  isElementOverflowing,
} from './dashboardKpiSemantics.js'
import { hasContinuousWeeklyComparison } from './trustMetrics.js'

const notes = [
  { id: 1, publish_date: '2026-07-09', views: 9999, likes: 100, saves: 50, comments: 25, cover_click_rate: 0.5 },
  { id: 2, publish_date: '2026-07-10', views: 500, likes: 5, saves: 0, comments: 0, cover_click_rate: 0.1 },
  { id: 3, publish_date: '2026-07-17', views: 100, likes: 10, saves: 0, comments: 0, cover_click_rate: 0.1 },
  { id: 4, publish_date: '2026-07-23', views: 900, likes: 0, saves: 0, comments: 0, cover_click_rate: 0.2 },
]

const current = buildDashboardContentMetrics(notes)
assert.equal(current.periodLabel, '2026-07-17 至 2026-07-23')
assert.deepEqual(current.notes.map(note => note.id), [3, 4])
assert.equal(current.views, 1000)
assert.equal(current.engagementRate, 1)
assert.notEqual(current.engagementRate, 5)
assert.equal(current.engagementSampleCount, 2)
assert.equal(current.coverClickRate, 15)
assert.equal(current.coverClickSampleCount, 2)
assert.deepEqual(current.topNotes.map(note => note.id), [4, 3])
assert.equal(current.previous.periodLabel, '2026-07-10 至 2026-07-16')
assert.deepEqual(current.previous.notes.map(note => note.id), [2])
assert.equal(current.comparisons.views.value, 100)
assert.deepEqual(current.comparisons.views, {
  value: 100,
  text: '100.0%',
  type: 'up',
  reason: '较前一个 7 日周期上涨 100.0%。',
})
assert.equal(current.comparisons.engagementRate.value, 0)
assert.equal(current.comparisons.engagementRate.text, '持平')
assert.equal(current.comparisons.coverClickRate.value, 50)
assert.equal(formatDashboardDate('2026-07-23'), '7月23日')
assert.equal(formatDashboardDateRange(current.start, current.end), '7月17日至7月23日')
assert.equal(formatDashboardCompactDateRange(current.start, current.end), '2026-7-17至2026-7-23')
assert.equal(formatDashboardCompactDateRange(null, current.end), '')

const noWeeklyButFreshNotes = buildDashboardContentMetrics([
  { id: 4, publish_date: '2026-07-23', views: 88, likes: 2, saves: 1, comments: 0, cover_click_rate: 0.12 },
])
assert.equal(noWeeklyButFreshNotes.views, 88)
assert.equal(noWeeklyButFreshNotes.periodLabel, '2026-07-17 至 2026-07-23')
assert.equal(noWeeklyButFreshNotes.comparisons.views.text, '暂无对比')
assert.equal(noWeeklyButFreshNotes.comparisons.views.reason, '前一个 7 日周期没有内容，暂无对比。')

const empty = buildDashboardContentMetrics([])
assert.equal(empty.periodLabel, null)
assert.equal(empty.views, null)
assert.equal(empty.engagementRate, null)
assert.equal(empty.coverClickRate, null)
assert.deepEqual(empty.topNotes, [])
assert.equal(empty.comparisons.views.text, '暂无对比')
assert.equal(empty.comparisons.views.reason, '当前没有可用内容，暂无对比。')

const missingViews = buildDashboardContentMetrics([
  { id: 5, publish_date: '2026-07-23', views: null, likes: 1, saves: 1, comments: 1, cover_click_rate: null },
  { id: 6, publish_date: '2026-07-22', views: 10, likes: 0, saves: 0, comments: 0, cover_click_rate: null },
  { id: 15, publish_date: '2026-07-16', views: 10, likes: 0, saves: 0, comments: 0, cover_click_rate: 0.1 },
])
assert.equal(missingViews.views, null)
assert.equal(missingViews.missingViewsCount, 1)
assert.equal(missingViews.coverClickRate, null)
assert.equal(missingViews.comparisons.views.value, null)
assert.equal(missingViews.comparisons.views.reason, '观看量数据不完整，暂无对比。')

const realZeros = buildDashboardContentMetrics([
  { id: 7, publish_date: '2026-07-23', views: 0, likes: 0, saves: 0, comments: 0, cover_click_rate: 0 },
  { id: 16, publish_date: '2026-07-16', views: 10, likes: 0, saves: 0, comments: 0, cover_click_rate: 0.1 },
])
assert.equal(realZeros.views, 0)
assert.equal(realZeros.engagementRate, null)
assert.equal(realZeros.coverClickRate, null)
assert.equal(realZeros.comparisons.views.value, -100)
assert.equal(realZeros.comparisons.views.type, 'down')

const zeroCoverClick = buildDashboardContentMetrics([
  { id: 8, publish_date: '2026-07-23', views: 10, likes: 0, saves: 0, comments: 0, cover_click_rate: 0 },
  { id: 17, publish_date: '2026-07-16', views: 10, likes: 0, saves: 0, comments: 0, cover_click_rate: 0.1 },
])
assert.equal(zeroCoverClick.views, 10)
assert.equal(zeroCoverClick.engagementRate, 0)
assert.equal(zeroCoverClick.coverClickRate, 0)
assert.equal(zeroCoverClick.comparisons.coverClickRate.value, -100)
assert.equal(zeroCoverClick.comparisons.engagementRate.value, null)
assert.equal(zeroCoverClick.comparisons.engagementRate.reason, '前一个 7 日周期的互动率为 0，暂无对比。')

const continuousCurrent = { week_date: '2026-07-23' }
const continuousPrevious = { week_date: '2026-07-16' }
assert.equal(hasContinuousWeeklyComparison(continuousCurrent, continuousPrevious), true)
assert.equal(getWeeklyComparisonReason(continuousCurrent, continuousPrevious), '')

const staleCurrent = { week_date: '2026-06-21' }
const stalePrevious = { week_date: '2026-04-24' }
assert.equal(hasContinuousWeeklyComparison(staleCurrent, stalePrevious), false)
assert.equal(
  getWeeklyComparisonReason(staleCurrent, stalePrevious),
  '近两次周数据相隔 58 天，暂不计算。',
)
assert.equal(getWeeklyComparisonReason(staleCurrent, null), '只有一次周数据，暂无对比。')
assert.equal(getWeeklyComparisonReason(null, null), '暂无周数据，暂无对比。')

assert.equal(isElementOverflowing({ scrollWidth: 101, clientWidth: 99, scrollHeight: 20, clientHeight: 20 }), true)
assert.equal(isElementOverflowing({ scrollWidth: 100, clientWidth: 100, scrollHeight: 42, clientHeight: 40 }), true)
assert.equal(isElementOverflowing({ scrollWidth: 100, clientWidth: 100, scrollHeight: 40, clientHeight: 40 }), false)
assert.equal(isElementOverflowing(null), false)
