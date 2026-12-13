import test from 'node:test'
import assert from 'node:assert/strict'

import {
  mergeMatrixReportWithAi,
  mergeMatrixReportWithTrustedAi,
  parseMatrixAiMarkdown,
} from './legacy/matrixAiReport.js'

test('matrix AI parser extracts conclusion and actions without recalculating metrics', () => {
  const parsed = parseMatrixAiMarkdown('## 整体结论\n新的结论\n\n## 下周动作\n**动作一**\n执行描述\n')
  assert.equal(parsed.conclusion, '新的结论')
  assert.equal(parsed.nextActions[0].direction, '动作一')
  assert.deepEqual(parsed.coreMetrics, {})
})

test('matrix AI merge preserves local metrics and only overlays narrative fields', () => {
  const local = {
    conclusion: '本地结论', coreMetrics: { totalViews: 100 },
    nextActions: [{ direction: '本地动作', description: '本地描述' }],
    contentOpportunities: [], topNotes: [],
  }
  const merged = mergeMatrixReportWithAi(local, { conclusion: 'AI结论', coreMetrics: { totalViews: 999 }, nextActions: [] })
  assert.equal(merged.conclusion, 'AI结论')
  assert.equal(merged.coreMetrics.totalViews, 100)
  assert.equal(merged.nextActions[0].direction, '本地动作')
})

test('legacy matrix AI keeps snapshot note identity and preserves null metrics', () => {
  const localTopNotes = [
    {
      id: 11,
      accountId: 1,
      accountName: '同名账号',
      title: '同名笔记',
      views: null,
      likes: 0,
      saves: null,
      comments: 0,
    },
    {
      id: 22,
      accountId: 2,
      accountName: '同名账号',
      title: '同名笔记',
      views: 0,
      likes: null,
      saves: 0,
      comments: null,
    },
  ]
  const local = {
    conclusion: '本地结论',
    coreMetrics: { totalViews: null },
    nextActions: [],
    contentOpportunities: [],
    topNotes: localTopNotes,
  }
  const parsed = parseMatrixAiMarkdown([
    '## TOP 内容',
    '- 《同名笔记》 来自 另一个账号',
  ].join('\n'))
  const merged = mergeMatrixReportWithAi(local, parsed)

  assert.equal(parsed.topNotes[0].views, null)
  assert.deepEqual(merged.topNotes, localTopNotes)
})

test('P28F matrix merge consumes accepted claims and never position-merges note identity or metrics', () => {
  const local = {
    conclusion: '本地结论',
    coreMetrics: { totalViews: null, totalNotes: 2 },
    accountTiers: {
      top: [{ id: 1, accountId: '1', name: '账号甲' }],
      stable: [{ id: 2, accountId: '2', name: '账号乙' }],
      needsImprovement: [],
      risk: [],
    },
    topNotes: [
      { id: 11, accountId: 1, accountName: '账号甲', title: '真实标题甲', views: null },
      { id: 22, accountId: 2, accountName: '账号乙', title: '真实标题乙', views: 0 },
    ],
    contentOpportunities: [],
    nextActions: [],
  }
  const acceptedClaims = [
    {
      claimId: 'fact-1', claimType: 'fact', capability: 'dataFacts',
      text: '账号乙笔记阅读为 0', accountId: '2', noteIds: ['22'],
    },
    {
      claimId: 'infer-1', claimType: 'inference', capability: 'titleTextObservation',
      text: '从现有样本看，标题表达可能值得继续验证', accountId: '1', noteIds: ['11'],
    },
    {
      claimId: 'verify-1', claimType: 'verification', capability: 'titleTextObservation',
      text: '下周进行标题对照测试', accountId: '1', noteIds: ['11'],
    },
  ]
  const aiTrust = {
    trustRulesVersion: 'p28f-v1',
    structured: {
      overallJudgement: acceptedClaims[1].text,
      nextActions: [{
        priority: '待验证',
        targetAccount: '账号甲',
        accountId: '1',
        noteIds: ['11'],
        action: acceptedClaims[2].text,
        expectedOutcome: '',
      }],
    },
    trust: { acceptedClaims },
  }

  const merged = mergeMatrixReportWithTrustedAi(local, aiTrust)

  assert.equal(merged.conclusion, acceptedClaims[1].text)
  assert.deepEqual(merged.coreMetrics, local.coreMetrics)
  assert.deepEqual(merged.topNotes, local.topNotes)
  assert.deepEqual(merged.nextActions, [{
    direction: '待验证',
    description: '下周进行标题对照测试',
    example: '',
  }])
  assert.deepEqual(merged.contentOpportunities, [{
    accountName: '账号甲',
    direction: '下周进行标题对照测试',
    note: null,
  }])
  assert.equal(JSON.stringify(merged).includes('爆款'), false)
})

test('P28F matrix merge rejects missing verification envelope without inventing fields', () => {
  const local = {
    conclusion: '本地结论',
    coreMetrics: { totalViews: null },
    topNotes: [{ id: 11, title: '真实标题', views: null }],
    contentOpportunities: [],
    nextActions: [],
  }

  assert.equal(mergeMatrixReportWithTrustedAi(local, null), local)
  assert.equal(mergeMatrixReportWithTrustedAi(local, {
    trustRulesVersion: 'legacy-v1',
    structured: {},
    trust: { acceptedClaims: [] },
  }), local)
})
