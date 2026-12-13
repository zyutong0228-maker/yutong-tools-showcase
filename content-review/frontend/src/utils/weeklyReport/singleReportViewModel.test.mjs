import test from 'node:test'
import assert from 'node:assert/strict'
import {
  buildSingleReportViewModel,
  buildSingleReportViewModelFromSnapshot,
} from './singleReportViewModel.js'

const display = {
  accountName: '测试账号',
  periodLabel: '2026-07-13 至 2026-07-19',
  overviewMetrics: {
    primary: [{ label: '可用笔记', value: 2 }],
    secondary: [{ label: '互动率', value: '8.2%' }],
  },
  settings: { includeNotes: true, includeProblemNotes: true, includeActions: true },
}

test('local report keeps the shared module shell and honest empty states', () => {
  const model = buildSingleReportViewModel({
    report: {
      conclusion: '本周期样本较少，暂不作为趋势判断依据。',
      keyData: { summary: '共发布 2 篇笔记。', pills: [{ label: '发布', value: '2 篇' }] },
      topNotes: [{ id: 11, title: '样本 A', views: 120, likes: 8, saves: 4, comments: 1, dataAnalysis: '阅读在本周期排序靠前。', contentAnalysis: '', followUp: '继续记录数据。' }],
      problemNotes: [],
      nextActions: [],
    },
    display,
    generationMode: 'local',
  })
  assert.equal(model.mode, 'local')
  assert.equal(model.topContent.items[0].title, '样本 A')
  assert.match(model.problemContent.empty, /暂无需要关注的问题内容/)
  assert.match(model.reusableStructures.empty, /未形成可确认/)
  assert.equal(model.title, '测试账号 运营周报')
})

test('P28F claims map by claim type capability and note identity', () => {
  const model = buildSingleReportViewModel({
    display,
    generationMode: 'ai',
    structured: {
      nextActions: [{ action: '测试标题变量', priority: 'P1', expectedOutcome: '记录新内容表现' }],
    },
    factsSnapshot: {
      metrics: display.overviewMetrics,
      topContent: [{ id: 11, title: 'TOP 样本', views: 120, likes: 8, saves: 4, comments: 1 }],
      problemContent: [{ id: 12, title: '低表现样本', views: 12, likes: 1, saves: 0, comments: 0 }],
    },
    aiTrust: {
      trustRulesVersion: 'p28f-v1',
      trust: {
        acceptedClaims: [
          { claimId: 'f1', claimType: 'fact', text: 'TOP 样本阅读为 120。', capability: 'dataFacts', accountId: 1, noteIds: [11] },
          { claimId: 'i1', claimType: 'inference', text: '标题表达可能有助于点击。', capability: 'titleText', accountId: 1, noteIds: [11] },
          { claimId: 'i2', claimType: 'inference', text: '低表现样本的正文承接可能偏弱。', capability: 'bodyStructure', accountId: 1, noteIds: [12] },
          { claimId: 'v1', claimType: 'verification', text: '测试标题变量', capability: 'titleText', accountId: 1, noteIds: [11] },
        ],
        limitations: ['封面材料不可用。'],
      },
      evidence: { notes: [{ noteId: 11, accountId: 1, materialLevel: 'M1', allowedCapabilities: ['titleText'] }] },
    },
  })
  assert.equal(model.mode, 'ai')
  assert.equal(model.strengths.items.some(item => item.text === '标题表达可能有助于点击。'), true)
  assert.equal(model.improvements.items.some(item => item.text === '低表现样本的正文承接可能偏弱。'), true)
  assert.deepEqual(model.opportunities.items.map(item => item.text), ['测试标题变量'])
  assert.equal(model.actions.items.some(item => item.description === '测试标题变量'), true)
  assert.match(model.topContent.items[0].dataAnalysis, /TOP 样本阅读为 120/)
  assert.match(model.topContent.items[0].contentAnalysis, /标题表达可能有助于点击/)
  assert.match(model.topContent.items[0].followUp, /测试标题变量/)
  assert.match(model.problemContent.items[0].problemAnalysis, /低表现样本的正文承接可能偏弱/)
  assert.match(model.topContent.items[0].materialHint, /材料等级 M1/)
  assert.deepEqual(model.limitations, ['封面材料不可用。'])
  assert.equal(model.aiIncrementCount, 4)
  assert.match(model.conclusion, /历史事实快照/)
  assert.equal(model.actions.items[0].title, '优先动作 1')
  assert.equal(model.actions.items.length, 3)
})

test('AI report keeps facts and replaces generic judgement and actions with trusted strategy', () => {
  const model = buildSingleReportViewModel({
    report: {
      conclusion: '本地周期结论。',
      keyData: { summary: '本地关键数据。', pills: [{ label: '发布', value: '2 篇' }] },
      topNotes: [{ id: 11, title: 'TOP 样本', views: 120, likes: 8, saves: 4, comments: 1, dataAnalysis: '本地数据判断。', contentAnalysis: '本地内容判断。', followUp: '本地后续动作。' }],
      problemNotes: [{ id: 12, title: '问题样本', views: 12, likes: 1, saves: 0, comments: 0, problemAnalysis: '本地问题判断。', suggestion: '本地修改建议。', rewrite: '本地改写方向。' }],
      nextActions: [{ direction: '本地行动', description: '保留本地行动底座。', example: '记录结果' }],
    },
    display,
    generationMode: 'ai',
    structured: { nextActions: [{ action: '测试标题变量', priority: 'P1', expectedOutcome: '记录新内容表现' }] },
    aiTrust: {
      trustRulesVersion: 'p28f-v1',
      trust: {
        acceptedClaims: [
          { claimId: 'f1', claimType: 'fact', text: 'AI确认阅读为 120。', capability: 'dataFacts', accountId: 1, noteIds: [11] },
          { claimId: 'i1', claimType: 'inference', text: '标题方向可能有效。', capability: 'titleText', accountId: 1, noteIds: [11] },
          { claimId: 'v1', claimType: 'verification', text: '测试标题变量', capability: 'titleText', accountId: 1, noteIds: [11] },
        ],
        limitations: ['正文材料不足。'],
      },
      evidence: { notes: [{ noteId: 11, accountId: 1, materialLevel: 'M0', allowedCapabilities: ['dataFacts', 'titleTextObservation'] }] },
    },
  })

  assert.match(model.conclusion, /本地周期结论/)
  assert.match(model.conclusion, /AI策略判断/)
  assert.doesNotMatch(model.conclusion, /AI确认阅读为 120/)
  assert.match(model.keyDataSummary, /本地关键数据/)
  assert.match(model.keyDataSummary, /AI确认阅读为 120/)
  assert.match(model.topContent.items[0].dataAnalysis, /本地数据判断/)
  assert.match(model.topContent.items[0].dataAnalysis, /AI核验补充/)
  assert.match(model.topContent.items[0].contentAnalysis, /AI合理推测/)
  assert.doesNotMatch(model.topContent.items[0].contentAnalysis, /本地内容判断/)
  assert.match(model.topContent.items[0].followUp, /AI待验证方向/)
  assert.doesNotMatch(model.topContent.items[0].followUp, /本地后续动作/)
  assert.deepEqual(model.actions.items.map(item => item.description), ['测试标题变量', '保留本地行动底座。'])
  assert.deepEqual(model.actions.items.map(item => item.title), ['优先动作 1', '本地行动'])
  assert.equal(model.aiIncrementCount, 3)
})

test('AI report falls back to local judgement and actions when trusted strategy is insufficient', () => {
  const model = buildSingleReportViewModel({
    report: {
      conclusion: '本地事实结论。\n\n本地保守说明。',
      keyData: { summary: '本地关键数据。', pills: [] },
      topNotes: [{ id: 11, title: 'TOP 样本', dataAnalysis: '本地数据判断。', contentAnalysis: '本地内容判断。', followUp: '本地后续动作。' }],
      problemNotes: [],
      nextActions: [{ direction: '本地行动', description: '继续记录数据。', example: '记录阅读和互动' }],
    },
    display,
    generationMode: 'ai',
    aiTrust: {
      trustRulesVersion: 'p28f-v1',
      trust: {
        acceptedClaims: [{ claimId: 'f1', claimType: 'fact', text: '阅读为 120', capability: 'dataFacts', accountId: 1, noteIds: [11] }],
        limitations: ['当前为 M0，只分析数据和标题。'],
      },
      evidence: { notes: [{ noteId: 11, accountId: 1, materialLevel: 'M0', allowedCapabilities: ['dataFacts', 'titleTextObservation'] }] },
    },
  })

  assert.equal(model.topContent.items[0].contentAnalysis, '本地内容判断。')
  assert.equal(model.topContent.items[0].followUp, '本地后续动作。')
  assert.deepEqual(model.actions.items.map(item => item.description), ['继续记录数据。'])
  assert.equal(model.conclusion, '本地事实结论。')
  assert.deepEqual(model.limitations, ['当前为 M0，只分析数据和标题。'])
})

test('history adapter reads only the immutable snapshot payload', () => {
  const report = {
    reportId: '9cc12775-a199-4e69-8c34-6ba7bb324a31',
    generationMode: 'local',
    title: '历史账号 运营周报',
    period: { label: '历史周期' },
    factsSnapshot: { metrics: display.overviewMetrics },
    contentSnapshot: {
      renderer: 'single-weekly-v1',
      display: { ...display, accountName: '历史账号', periodLabel: '历史周期' },
      report: { conclusion: '历史结论', keyData: { summary: '历史数据', pills: [] }, topNotes: [], problemNotes: [], nextActions: [] },
    },
  }
  const model = buildSingleReportViewModelFromSnapshot(report)
  assert.equal(model.reportId, report.reportId)
  assert.equal(model.conclusion, '历史结论')
  assert.equal(model.periodLabel, '历史周期')
})

test('AI history adapter reads its saved local baseline without current data', () => {
  const report = {
    reportId: '8af5f84b-4534-40ba-9094-6ed402003b57',
    generationMode: 'ai',
    title: '历史账号 运营周报',
    period: { label: '历史周期' },
    factsSnapshot: { metrics: display.overviewMetrics, topContent: [{ id: 11, title: '历史 TOP', views: 120, likes: 8, saves: 4, comments: 1 }] },
    contentSnapshot: {
      renderer: 'single-ai-v1',
      display: { ...display, accountName: '历史账号', periodLabel: '历史周期' },
      localReport: {
        conclusion: '历史本地结论',
        keyData: { summary: '历史本地数据', pills: [] },
        topNotes: [{ id: 11, title: '历史 TOP', views: 120, likes: 8, saves: 4, comments: 1, dataAnalysis: '历史本地判断' }],
        problemNotes: [],
        nextActions: [{ direction: '历史本地行动', description: '只读取快照内行动', example: '' }],
      },
      report: { nextActions: [] },
      aiTrust: {
        trustRulesVersion: 'p28f-v1',
        trust: {
          acceptedClaims: [{ claimId: 'f1', claimType: 'fact', text: '历史 AI 事实', capability: 'dataFacts', accountId: 1, noteIds: [11] }],
          droppedClaims: [],
          limitations: [],
        },
        evidence: { notes: [], knownNoteIds: [], knownAccountIds: [] },
      },
    },
  }
  const model = buildSingleReportViewModelFromSnapshot(report)
  assert.match(model.conclusion, /历史本地结论/)
  assert.equal(model.conclusion, '历史本地结论')
  assert.match(model.topContent.items[0].dataAnalysis, /历史本地判断/)
  assert.equal(model.actions.items[0].description, '只读取快照内行动')
  assert.equal(model.aiIncrementCount, 1)
})
