import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import {
  AGGREGATED_ENGAGEMENT_LABEL,
  aggregateMetrics,
  buildEvidenceResult,
  buildTrendResult,
  classifyContent,
  engagementRate,
  interactionCount,
  getAccountPeriodStatus,
  noteCoverClickRatePercent,
  patternSampleStatus,
  rankTopContent,
  weeklyCoverClickRatePercent,
} from './businessRules.js'
import { hasContinuousWeeklyComparison } from './trustMetrics.js'
import { buildMatrixReport } from './weeklyReport/matrixReport.js'

const fixturePath = fileURLToPath(new URL('../../../tests/fixtures/business_rule_cases.json', import.meta.url))
const fixture = JSON.parse(readFileSync(fixturePath, 'utf8'))
const accountPageSource = readFileSync(fileURLToPath(new URL('../features/accounts/AccountPage.jsx', import.meta.url)), 'utf8')
const matrixOverviewSource = readFileSync(fileURLToPath(new URL('../features/overview/MatrixOverviewPage.jsx', import.meta.url)), 'utf8') + '\n' + readFileSync(new URL('../features/overview/overviewModel.js', import.meta.url), 'utf8')

assert.equal(AGGREGATED_ENGAGEMENT_LABEL, '加权互动率')
assert.match(accountPageSource, /AGGREGATED_ENGAGEMENT_LABEL/)
assert.match(matrixOverviewSource, /AGGREGATED_ENGAGEMENT_LABEL/)
assert.match(accountPageSource, /getAccountPeriodStatus/)
assert.match(matrixOverviewSource, /getAccountPeriodStatus/)

assert.deepEqual(getAccountPeriodStatus({ noteCount: 1, views: 100, engagementRate: 1.9 }), {
  key: 'low', label: '本期低互动', className: 'status-low',
})
assert.equal(getAccountPeriodStatus({ noteCount: 1, views: 100, engagementRate: 2.0 }).label, '本期常规')
assert.equal(getAccountPeriodStatus({ noteCount: 1, views: 100, engagementRate: 2.9 }).label, '本期常规')
assert.equal(getAccountPeriodStatus({ noteCount: 1, views: 100, engagementRate: 3.0 }).label, '本期高互动')
assert.equal(getAccountPeriodStatus({ noteCount: 0, views: 0, engagementRate: null }).label, '待激活')
assert.equal(getAccountPeriodStatus({ noteCount: 1, views: 100, engagementRate: null }).label, '待激活')

for (const testCase of fixture.metric_cases) {
  assert.equal(interactionCount(testCase.record), testCase.interaction_count, testCase.id)
  assert.equal(engagementRate(testCase.record), testCase.engagement_rate, testCase.id)
}

const aggregate = aggregateMetrics(fixture.aggregate_case.records)
assert.deepEqual(aggregate, {
  total_views: fixture.aggregate_case.total_views,
  total_interactions: fixture.aggregate_case.total_interactions,
  engagement_rate: fixture.aggregate_case.engagement_rate,
  sample_size: fixture.aggregate_case.sample_size,
  evidence_note_ids: [201, 202],
})

assert.equal(noteCoverClickRatePercent(0.158), 15.8)
assert.equal(weeklyCoverClickRatePercent(0.158), 0.158)
assert.equal(noteCoverClickRatePercent(null), null)
assert.equal(weeklyCoverClickRatePercent(null), null)

assert.equal(hasContinuousWeeklyComparison({ week_date: '2026-07-06' }, { week_date: '2026-07-01' }), true)
assert.equal(hasContinuousWeeklyComparison({ week_date: '2026-07-10' }, { week_date: '2026-07-01' }), true)
assert.equal(hasContinuousWeeklyComparison({ week_date: '2026-08-28' }, { week_date: '2026-07-01' }), false)

const noPreviousTrend = buildTrendResult({ current: 120, previous: null, metricName: '阅读数' })
assert.equal(noPreviousTrend.status, 'insufficient')
assert.equal(noPreviousTrend.label, '当前周期表现')
assert.equal(noPreviousTrend.change_percent, null)

const growthTrend = buildTrendResult({
  current: 120,
  previous: 100,
  metricName: '阅读数',
  currentPeriod: { start: '2026-07-08', end: '2026-07-14' },
  previousPeriod: { start: '2026-07-01', end: '2026-07-07' },
  sampleStatus: 'sufficient',
})
assert.equal(growthTrend.label, '增长')
assert.equal(growthTrend.change_percent, 20)

const ranked = rankTopContent(fixture.ranking_case.records, { metric: 'views', limit: 2 })
assert.deepEqual(ranked.map(item => item.id), fixture.ranking_case.top_ids)
const classified = classifyContent(fixture.ranking_case.records, { topLimit: 2 })
assert.deepEqual(classified.top.map(item => item.id), fixture.ranking_case.top_ids)
assert.deepEqual(classified.viral.map(item => item.id), fixture.ranking_case.viral_ids)
assert.equal(classified.viral_count, classified.viral.length)
assert.equal(classified.high_performance.status, 'insufficient')
assert.equal(classified.problem.status, 'insufficient')

const largerClassification = classifyContent([
  { id: 1, views: 1000, likes: 10, saves: 5, comments: 2 },
  { id: 2, views: 800, likes: 8, saves: 4, comments: 1 },
  { id: 3, views: 500, likes: 5, saves: 2, comments: 1 },
  { id: 4, views: 400, likes: 4, saves: 2, comments: 1 },
  { id: 5, views: 300, likes: 3, saves: 2, comments: 1 },
  { id: 6, views: 50, likes: 1, saves: 1, comments: 0 },
], { topLimit: 2 })
const topIdSet = new Set(largerClassification.top.map(item => item.id))
assert.equal(largerClassification.problem.status, 'limited')
assert.equal(largerClassification.problem_items.some(item => topIdSet.has(item.id)), false)

const matrixReport = buildMatrixReport(
  fixture.aggregate_case.records.map((record, index) => ({ ...record, account_id: index < 2 ? 1 : 2, title: `note-${record.id}` })),
  [{ id: 1, name: '账号 A' }, { id: 2, name: '账号 B' }],
)
assert.equal(matrixReport.coreMetrics.totalEng, fixture.aggregate_case.total_interactions)
assert.equal(matrixReport.coreMetrics.avgEng, fixture.aggregate_case.engagement_rate)
assert.equal(matrixReport.coreMetrics.topNotesCount, matrixReport.topNotes.length)
assert.deepEqual(matrixReport.contentClassification.viral, [])

assert.deepEqual(patternSampleStatus(1), {
  status: 'limited',
  label: '候选高表现模式',
  sample_size: 1,
  reason: '有效样本少于 2 篇，需要继续验证',
})
assert.deepEqual(patternSampleStatus(2), {
  status: 'sufficient',
  label: '本期可复用模式',
  sample_size: 2,
  reason: '至少有 2 篇有效样本',
})
assert.deepEqual(patternSampleStatus(4), {
  status: 'sufficient',
  label: '本期可复用模式',
  sample_size: 4,
  reason: '至少有 2 篇有效样本',
})
assert.deepEqual(patternSampleStatus(0), {
  status: 'insufficient',
  label: '当前证据不足',
  sample_size: 0,
  reason: '当前没有有效样本',
})

const insufficient = buildEvidenceResult({
  ruleId: 'test.insufficient',
  status: 'insufficient',
  label: '精确增长 20%',
  metricName: '阅读数',
  metricValue: 120,
  comparisonBasis: '当前周期',
  sampleSize: 0,
  evidenceNoteIds: [1],
  reason: '证据不足',
})
assert.equal(insufficient.label, '证据不足')
assert.equal(insufficient.metric_value, null)
assert.deepEqual(insufficient.evidence_note_ids, [])
