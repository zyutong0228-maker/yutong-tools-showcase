import test from 'node:test'
import assert from 'node:assert/strict'

import {
  buildMatrixHistoricalDecisionViewModel,
  buildMatrixReportViewModel,
} from './matrixReportViewModel.js'

function localReport() {
  return {
    hasData: true,
    conclusion: '本地结论',
    coreMetrics: { totalNotes: 2, totalViews: null },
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
    contentOpportunities: [{ accountName: '账号甲', direction: '本地候选方向', note: null }],
    nextActions: [{ direction: '本地动作', description: '保留本地动作', example: '' }],
  }
}

test('local matrix view model preserves the report and exposes no AI audit blocks', () => {
  const local = localReport()
  const viewModel = buildMatrixReportViewModel({ report: local, activeVersion: 'local' })

  assert.deepEqual(viewModel.report.coreMetrics, local.coreMetrics)
  assert.deepEqual(viewModel.report.topNotes, local.topNotes)
  assert.deepEqual(viewModel.trustContext, { facts: [], inferences: [], verifications: [], limitations: [] })
})

test('trusted matrix claims fill historical opportunities and actions without changing facts', () => {
  const local = localReport()
  const aiTrust = {
    trustRulesVersion: 'p28f-v1',
    trust: {
      acceptedClaims: [
        { claimId: 'fact-1', claimType: 'fact', capability: 'dataFacts', text: '本周期发布 2 篇', accountId: null, noteIds: [] },
        { claimId: 'infer-1', claimType: 'inference', capability: 'titleTextObservation', text: '标题表达可能值得继续验证', accountId: '1', noteIds: ['11'] },
        { claimId: 'verify-1', claimType: 'verification', capability: 'titleTextObservation', text: '下周期做标题对照测试', accountId: '1', noteIds: ['11'] },
      ],
      limitations: ['正文材料不足'],
    },
  }

  const viewModel = buildMatrixReportViewModel({ report: local, aiTrust, aiReport: '# AI', activeVersion: 'ai' })

  assert.equal(viewModel.isTrustedAi, true)
  assert.equal(viewModel.report.conclusion, '标题表达可能值得继续验证')
  assert.deepEqual(viewModel.report.coreMetrics, local.coreMetrics)
  assert.deepEqual(viewModel.report.topNotes, local.topNotes)
  assert.equal(viewModel.report.contentOpportunities[0].direction, '标题表达可能值得继续验证')
  assert.equal(viewModel.report.contentOpportunities[1].direction, '下周期做标题对照测试')
  assert.equal(viewModel.report.nextActions[0].description, '下周期做标题对照测试')
  assert.equal(viewModel.report.nextActions[0].direction, '待验证方向')
  assert.equal(viewModel.trustContext.facts[0].text, '本周期发布 2 篇')
  assert.equal(viewModel.trustContext.inferences[0].accountName, '账号甲')
  assert.deepEqual(viewModel.trustContext.inferences[0].noteTitles, ['真实标题甲'])
  assert.deepEqual(viewModel.trustContext.limitations, ['正文材料不足'])
})

test('compact history trust falls back from missing structured actions to accepted verification claims', () => {
  const local = localReport()
  const aiTrust = {
    trustRulesVersion: 'p28f-v1',
    trust: {
      acceptedClaims: [
        { claimId: 'verify-1', claimType: 'verification', capability: 'dataFacts', text: '下一周期继续核对阅读记录', accountId: '2', noteIds: ['22'] },
      ],
      limitations: ['只覆盖当前快照'],
    },
  }

  const viewModel = buildMatrixReportViewModel({ report: local, aiTrust, activeVersion: 'ai' })

  assert.equal(viewModel.report.nextActions[0].description, '下一周期继续核对阅读记录')
  assert.equal(viewModel.report.nextActions[0].example, '目标账号：账号乙')
  assert.equal(viewModel.report.nextActions[0].priority, undefined)
  assert.equal(viewModel.report.topNotes[1].views, 0)
  assert.equal(viewModel.report.topNotes[0].views, null)
})

test('historical long-form adapter puts P28F claims inside the restored modules', () => {
  const local = localReport()
  const aiTrust = {
    trustRulesVersion: 'p28f-v1',
    structured: {
      nextActions: [
        { action: '下周期做标题对照测试', expectedOutcome: '记录同口径阅读和互动', targetAccount: '账号甲' },
      ],
    },
    trust: {
      acceptedClaims: [
        { claimId: 'fact-1', claimType: 'fact', capability: 'dataFacts', text: '本周期发布 2 篇', accountId: null, noteIds: [] },
        { claimId: 'infer-1', claimType: 'inference', capability: 'titleTextObservation', text: '标题表达可能值得继续验证', accountId: '1', noteIds: ['11'] },
        { claimId: 'verify-1', claimType: 'verification', capability: 'titleTextObservation', text: '下周期做标题对照测试', accountId: '1', noteIds: ['11'] },
      ],
      limitations: ['正文材料不足'],
    },
  }

  const decision = buildMatrixHistoricalDecisionViewModel({ report: local, aiTrust, aiReport: '# AI', activeVersion: 'ai' })

  assert.equal(decision.judgement, '标题表达可能值得继续验证')
  assert.equal(decision.chainCards[0].text, '本周期发布 2 篇')
  assert.equal(decision.chainCards[1].text, '标题表达可能值得继续验证')
  assert.equal(decision.chainCards[3].text, '下周期做标题对照测试')
  assert.equal(decision.experiments[0].action, '下周期做标题对照测试')
  assert.deepEqual(decision.limitations, ['正文材料不足'])
  assert.equal(decision.structureSuggestions[0].text, '当前材料能力不足，暂不生成正文结构建议。')
  assert.equal(decision.metricRows.find(row => row.label === '总阅读').value, '暂无数据')
})

test('local long-form adapter preserves modules without inventing AI scores or causes', () => {
  const decision = buildMatrixHistoricalDecisionViewModel({ report: localReport(), activeVersion: 'local' })

  assert.equal(decision.statusMark, 'L')
  assert.equal(decision.inferences.length, 0)
  assert.equal(decision.chainCards[1].text, '当前证据不足，暂不形成原因判断。')
  assert.equal(decision.confidenceRows[0].value.endsWith('条'), true)
  assert.equal(decision.metricRows.some(row => row.value === 78), false)
})

test('server v2 matrix projection preserves narrative and supplies claim display identities', async () => {
  const { buildServerMatrixViewModel } = await import('./matrixReportViewModel.js')
  const report = { conclusion: '服务器文字', accountTiers: { top: [{ id: 1, name: '虚构账号' }] }, topNotes: [{ id: 2, title: '虚构笔记' }] }
  const document = { acceptedClaims: [{ claimId: 'fact', claimType: 'fact', text: '已核验文字', accountId: '1', noteIds: ['2'] }], limitations: ['证据边界'] }
  const result = buildServerMatrixViewModel(report, document, 'ai')
  assert.equal(result.report.conclusion, report.conclusion)
  assert.deepEqual(result.trustContext.facts[0].noteTitles, ['虚构笔记'])
  assert.equal(result.trustContext.facts[0].accountName, '虚构账号')
  assert.deepEqual(result.report.trustContext, result.trustContext)
})
