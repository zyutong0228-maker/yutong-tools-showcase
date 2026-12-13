import test from 'node:test'
import assert from 'node:assert/strict'
import { aggregateTrendMetrics, buildTrendSeries, getTrendDrillRange, chooseTrendGrain, sortTrendNotes, getTrendTooltipPosition, trendMetricValue, trendPeriod } from './trendSeries.js'

const note = (id, date, fields = {}) => ({ id, account_id: 1, week_date: date, views: 100, total_likes: 10, total_saves: 0, total_comments: 0, impressions: 1000, cover_click_rate: 10, cover_click_rate_unit: 'percent', ...fields })

test('weekly and monthly buckets respect Monday, year and leap-month boundaries', () => {
  assert.deepEqual(trendPeriod('2027-01-01', 'week'), { start: '2026-12-28', end: '2027-01-03' })
  assert.deepEqual(trendPeriod('2028-02-29', 'month'), { start: '2028-02-01', end: '2028-02-29' })
})
test('group totals retain every note, isolate accounts, and weight rates by real denominators', () => {
  const input = [note(1, '2026-10-26'), note(2, '2026-10-27', { views: 900, total_likes: 0, impressions: 9000, cover_click_rate: 20 }), note(3, '2026-10-26', { account_id: 2, views: 700 })]
  const snapshot = JSON.stringify(input)
  const output = buildTrendSeries(input, 'week')
  const first = output.find(row => row.account_id === 1)
  assert.equal(output.length, 2)
  assert.equal(first.noteCount, 2)
  assert.equal(first.views, 1000)
  assert.equal(trendMetricValue(first, 'engagement_rate'), 1)
  assert.equal(first.cover_click_rate, 19)
  assert.equal(JSON.stringify(input), snapshot)
})
test('missing exposure does not produce a fabricated average cover rate', () => {
  const row = buildTrendSeries([note(1, '2026-10-26'), note(2, '2026-10-27', { impressions: null })], 'month')[0]
  assert.equal(row.cover_click_rate, null)
  assert.match(row.coverRateReason, /无法汇总/)
  assert.equal(row.views, 200)
})
test('missing counts and rates remain missing; valid zero and low percentage stay exact', () => {
  const rows = [note(1, '2026-10-26', { views: 0, total_likes: 0, cover_click_rate: 0 }), note(2, '2026-10-27', { total_saves: null })]
  const grouped = buildTrendSeries(rows, 'week')[0]
  assert.equal(grouped.total_saves, null)
  assert.equal(trendMetricValue(grouped, 'engagement_rate'), null)
  assert.equal(trendMetricValue(rows[0], 'engagement_rate'), null)
  assert.equal(trendMetricValue(rows[0], 'total_interaction'), 0)
  assert.equal(trendMetricValue(note(3, '2026-10-28', { cover_click_rate: 0.2 }), 'cover_click_rate'), 0.2)
})
test('full history has no clipping and every raw note can be recovered by bucket range', () => {
  const rows = Array.from({ length: 100 }, (_, id) => note(id, new Date(Date.UTC(2026, 0, id + 1)).toISOString().slice(0, 10)))
  const grouped = buildTrendSeries(rows, 'week')
  assert.equal(grouped.reduce((sum, row) => sum + row.noteCount, 0), 100)
  assert.equal(buildTrendSeries(rows).length, 100)
  for (const bucket of grouped) assert.equal(rows.filter(row => row.week_date >= bucket.periodStart && row.week_date <= bucket.periodEnd).length, bucket.noteCount)
})
test('density selects an explicit grain without discarding notes; short ranges stay per-note', () => {
  const rows = Array.from({ length: 220 }, (_, id) => note(id, new Date(Date.UTC(2026, 0, id + 1)).toISOString().slice(0, 10)))
  assert.equal(chooseTrendGrain(rows.slice(0, 30), 'all'), 'note')
  assert.equal(chooseTrendGrain(rows.slice(0, 80), 'all'), 'week')
  assert.equal(chooseTrendGrain(rows, 'all'), 'month')
  assert.equal(chooseTrendGrain(rows, '14days'), 'note')
})
test('floating tooltip stays near its anchor and flips at each edge without escaping', () => {
  const place = (x, y) => getTrendTooltipPosition({ x, y, width: 600, height: 320, boxWidth: 260, boxHeight: 140 })
  assert.deepEqual(place(100, 200), { left: 112, top: 48 })
  const right = place(590, 300)
  assert.ok(right.left + 260 < 590)
  for (const [x, y] of [[0, 0], [600, 0], [0, 320], [600, 320]]) {
    const position = place(x, y)
    assert.ok(position.left >= 8 && position.left + 260 <= 592)
    assert.ok(position.top >= 8 && position.top + 140 <= 312)
  }
})

test('range summary recalculates weighted ratios across already-grouped periods', () => {
  const periods = [note(1, '2026-10-05'), note(2, '2026-10-26', { views: 900, total_likes: 0, impressions: 9000, cover_click_rate: 20 })]
  const summary = aggregateTrendMetrics(buildTrendSeries(periods, 'week'))
  assert.equal(trendMetricValue(summary, 'engagement_rate'), 1)
  assert.equal(trendMetricValue(summary, 'cover_click_rate'), 19)
})

test('drill uses the whole calendar bucket across accounts, clipped to the chosen range', () => {
  const bucket = buildTrendSeries([note(1, '2026-05-21')], 'month')[0]
  assert.deepEqual(getTrendDrillRange(bucket, '2026-04-09', '2026-07-23'), { start: '2026-05-01', end: '2026-05-31', label: '2026/05' })
  const range = getTrendDrillRange(bucket, '2026-05-20', '2026-05-24')
  assert.equal(range.start, '2026-05-20')
  assert.equal(range.end, '2026-05-24')
})

test('chart and detail sort same-day known timestamps first and preserve every note', () => {
  const rows = [note(1, '2026-10-26'), note(2, '2026-10-26', { publish_at: '2026-10-26 20:30' }), note(3, '2026-10-26', { publish_at: '2026-10-26 09:00' })]
  assert.deepEqual(sortTrendNotes(rows).map(row => row.id), [3, 2, 1])
  assert.deepEqual(buildTrendSeries(rows, 'note').map(row => row.id), [3, 2, 1])
})
