import test from 'node:test'
import assert from 'node:assert/strict'
import { buildOverviewModel } from './overviewModel.js'
const accounts = [{ id: 1, name: 'A' }, { id: 2, name: 'B' }]
const notes = [
  { id: 1, account_id: 1, publish_date: '2026-09-01', views: 100, likes: 10, saves: 0, comments: 0 },
  { id: 2, account_id: 1, publish_date: '2026-08-26', views: 900, likes: 0, saves: 0, comments: 0 },
  { id: 3, account_id: 2, publish_date: '2026-08-25', views: 10000, likes: 0, saves: 0, comments: 0 },
  { id: 4, account_id: 2, publish_date: '', views: 20000 },
]
test('overview uses inclusive selected-note anchor and excludes undated notes', () => {
  const view = buildOverviewModel(notes, [], accounts, 7)
  assert.equal(view.metrics.publishedCount, 2)
  assert.equal(view.metrics.totalViews, 1000)
  assert.equal(view.metrics.avgEngagementRate, 1)
  assert.deepEqual(view.notesNoDate.map(n => n.id), [4])
  assert.equal(view.accountStats[1].statusKey, 'inactive')
  assert.deepEqual(view.topNotes.map(n => n.id), [2, 1])
})
test('overview all range retains dated records and aggregates daily observations separately', () => {
  const view = buildOverviewModel(notes, [{ account_id: 1, week_date: '2026-09-01', views: 3, total_likes: 1 }, { account_id: 2, week_date: '2026-09-01', views: 4, total_likes: 2 }], accounts, 365)
  assert.equal(view.metrics.publishedCount, 3)
  assert.equal(view.trendSummary[0].views, 7)
  assert.equal(view.trendSummary[0].likes, 3)
  assert.equal(view.metrics.totalViews, 11000)
})
