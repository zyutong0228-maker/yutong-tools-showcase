import test from 'node:test'
import assert from 'node:assert/strict'

import { buildMatrixMarkdown, buildMatrixPlainText, buildMatrixReport } from './matrixReport.js'

test('matrix report keeps title and metric hypotheses explicitly unverified', () => {
  const notes = [
    { id: 1, account_id: 1, title: '五年级计算', publish_date: '2026-07-14', views: 100, likes: 5, saves: 2, comments: 1, content: '', cover_url: '' },
    { id: 2, account_id: 2, title: '数学错题', publish_date: '2026-07-14', views: 40, likes: 1, saves: 1, comments: 0, content: '#数学', cover_url: 'https://img.example/candidate.jpg' },
  ]
  const report = buildMatrixReport(notes, [{ id: 1, name: '账号 A' }, { id: 2, name: '账号 B' }])
  const text = JSON.stringify(report)
  assert.match(text, /待验证/)
  assert.doesNotMatch(text, /封面导致点击低|正文承接差|CTA无效|用户被.*劝退/)
  assert.deepEqual(report.contentClassification.viral, [])
  assert.equal(report.topNotes.every(item => !item.title.includes('爆款')), true)
  assert.equal(report.topNotes.every(item => item.materialEvidence.materialLevel === 'M0'), true)
})

test('matrix exports render missing metrics as unavailable while preserving real zero', () => {
  const report = {
    hasData: true,
    conclusion: '仅保留可核对数据',
    coreMetrics: {
      accountCount: 2,
      totalNotes: 2,
      totalViews: null,
      totalEng: 0,
      avgEng: null,
      topNotesCount: 0,
    },
    accountTiers: {
      top: [{ name: '账号 A', totalViews: null, avgEng: null }],
      stable: [],
      needsImprovement: [],
      risk: [],
    },
    nextActions: [],
  }

  const markdown = buildMatrixMarkdown(report, '测试周期')
  const plainText = buildMatrixPlainText(report, '测试周期')

  assert.match(markdown, /总阅读：暂无数据/)
  assert.match(markdown, /总互动：0/)
  assert.match(markdown, /账号 A：阅读 暂无数据，互动率 暂无数据/)
  assert.match(plainText, /总阅读 暂无数据，总互动 0/)
  assert.doesNotMatch(`${markdown}\n${plainText}`, /\bnull\b|\bundefined\b/)
})
