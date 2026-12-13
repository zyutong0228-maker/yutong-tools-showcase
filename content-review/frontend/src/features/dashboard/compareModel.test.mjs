import test from 'node:test'
import assert from 'node:assert/strict'
import { buildCompareColumns, buildCompareModel, compareTrendGrain, getCompareHeaders, getVisibleAxisLabels } from './compareModel.js'
import { shouldShowAccountSearch } from '../../components/shell/accountOptions.js'

const note = (id, accountId, date, fields = {}) => ({
  id,
  account_id: accountId,
  week_date: date,
  views: 100,
  total_likes: 10,
  total_saves: 0,
  total_comments: 0,
  impressions: 1000,
  cover_click_rate: 10,
  cover_click_rate_unit: 'percent',
  ...fields,
})
const accounts = [
  { id: 1, name: '当前账号', badge: 1 },
  { id: 2, name: '其他账号', badge: 2 },
  { id: 3, name: '空账号', badge: 3 },
]
const modelFor = (notes, overrides = {}) => buildCompareModel({
  accounts,
  rowsForAccount: id => notes.filter(row => row.account_id === id),
  start: '2026-11-01',
  end: '2026-11-07',
  metric: 'views',
  ...overrides,
})

test('count comparison sorts by total, calculates average and maximum, and puts empty accounts last', () => {
  const notes = [
    note(1, 1, '2026-11-01', { views: 100 }),
    note(2, 1, '2026-11-03', { views: 200 }),
    note(3, 2, '2026-11-02', { views: 600 }),
  ]
  const model = modelFor(notes)
  assert.deepEqual(model.rows.map(row => row.account.id), [2, 1, 3])
  assert.equal(model.rows[0].primary, 600)
  assert.equal(model.rows[0].secondary, 600)
  assert.equal(model.rows[1].secondary, 150)
  assert.equal(model.rows[1].tertiary, 200)
  assert.equal(model.rows[0].barRatio, 1)
  assert.equal(model.rows[1].barRatio, 0.5)
  assert.equal(model.rows[2].hasNotes, false)
  assert.equal(model.rows[2].primary, null)
  assert.deepEqual(model.headers, {
    primary: '合计', secondary: '篇均', tertiary: '单篇最高', trend: '每天走势', tooltip: '这段时间所有笔记的观看量加起来。',
  })
})

test('rate comparison aggregates by real denominators and preserves highest, lowest and missing values', () => {
  const notes = [
    note(1, 1, '2026-11-01', { impressions: 100, cover_click_rate: 10 }),
    note(2, 1, '2026-11-02', { impressions: 900, cover_click_rate: 20 }),
    note(3, 2, '2026-11-03', { impressions: null }),
  ]
  const model = modelFor(notes, { metric: 'cover_click_rate' })
  assert.equal(model.rows[0].primary, 19)
  assert.equal(model.rows[0].secondary, 20)
  assert.equal(model.rows[0].tertiary, 10)
  assert.equal(model.rows[1].hasNotes, true)
  assert.equal(model.rows[1].primary, null)
  assert.equal(model.rows[1].trendCounts[2], 1)
  assert.equal(model.rows[1].trend[2], null)
  assert.equal(model.headers.primary, '封面点击率')
  assert.match(model.headers.tooltip, /总点击 ÷ 总曝光/)
  assert.equal(model.rows.at(-1).account.id, 3)
})

test('twenty calendar days stay daily, longer ranges use week or month, and a drilled range is daily', () => {
  assert.equal(compareTrendGrain('2026-11-01', '2026-11-20'), 'day')
  assert.equal(buildCompareColumns('2026-11-01', '2026-11-20', 'day').length, 20)
  assert.equal(compareTrendGrain('2026-11-01', '2026-11-21'), 'week')
  assert.equal(compareTrendGrain('2026-11-01', '2026-11-21', 'month'), 'month')
  assert.equal(compareTrendGrain('2026-11-01', '2026-11-21', 'week', true), 'day')
})

test('weekly columns share calendar buckets and unpublished cells stay null without zero filling', () => {
  const columns = buildCompareColumns('2026-10-26', '2026-11-15', 'week')
  assert.deepEqual(columns.map(column => column.key), ['2026-10-26', '2026-11-02', '2026-11-09'])
  const model = modelFor([
    note(1, 1, '2026-10-27', { views: 100 }),
    note(2, 1, '2026-11-03', { views: 300 }),
  ], { start: '2026-10-26', end: '2026-11-15', selectedGrain: 'week' })
  assert.equal(model.grain, 'week')
  assert.deepEqual(model.rows[0].trend, [100, 300, null])
  assert.deepEqual(model.rows[0].trendCounts, [1, 1, 0])
  assert.deepEqual(model.rows[1].trend, [null, null, null])
  assert.deepEqual(model.rows[1].trendCounts, [0, 0, 0])
})

test('monthly comparison uses calendar months and the correct trend heading', () => {
  const columns = buildCompareColumns('2026-10-15', '2026-12-02', 'month')
  assert.deepEqual(columns.map(column => column.key), ['2026-10-01', '2026-11-01', '2026-12-01'])
  assert.equal(getCompareHeaders('engagement_rate', 'month').trend, '每月走势')
  assert.match(getCompareHeaders('engagement_rate', 'month').tooltip, /点赞 \+ 收藏 \+ 评论/)
})

test('comparison account search starts at seven accounts', () => {
  assert.equal(shouldShowAccountSearch(6), false)
  assert.equal(shouldShowAccountSearch(7), true)
})

test('zero-exposure or missing cover rates never become per-note minimum and all-skipped rows show missing', () => {
  const model = modelFor([
    note(1, 1, '2026-11-01', { impressions: 0, cover_click_rate: 0 }),
    note(2, 1, '2026-11-02', { impressions: 100, cover_click_rate: 20 }),
    note(3, 2, '2026-11-03', { impressions: 0, cover_click_rate: 0 }),
  ], { metric: 'cover_click_rate' })
  const current = model.rows.find(row => row.account.id === 1)
  const skipped = model.rows.find(row => row.account.id === 2)
  assert.equal(current.primary, 20)
  assert.equal(current.secondary, 20)
  assert.equal(current.tertiary, 20)
  assert.equal(current.trend[0], null)
  assert.equal(current.trend[1], 20)
  assert.equal(skipped.primary, null)
  assert.equal(skipped.secondary, null)
  assert.equal(skipped.tertiary, null)
})

test('axis labels use real width, keep at least 8px gaps and never force the last label', () => {
  const columns = buildCompareColumns('2026-11-01', '2026-11-07', 'day')
  const measure = () => 25
  const visible = getVisibleAxisLabels(columns, 100, measure)
  assert.deepEqual(visible, [1, 4])
  assert.equal(visible.includes(columns.length - 1), false)
  const step = 100 / columns.length
  for (let index = 1; index < visible.length; index++) {
    const previous = visible[index - 1]
    const current = visible[index]
    const gap = (step * (current + 0.5) - 12.5) - (step * (previous + 0.5) + 12.5)
    assert.ok(gap >= 8)
  }
})
