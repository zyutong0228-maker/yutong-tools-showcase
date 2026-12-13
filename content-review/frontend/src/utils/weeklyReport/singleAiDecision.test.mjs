import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

import { buildAiDecisionDataFromReport } from './singleAiDecision.js'

const verifiedClaims = [
  {
    claimId: 'fact-1',
    claimType: 'fact',
    text: '笔记 A 的阅读量为 800。',
    capability: 'dataFacts',
    accountId: '1',
    noteIds: ['11'],
  },
  {
    claimId: 'inference-1',
    claimType: 'inference',
    text: '标题表达可能与当前样本的阅读差异有关。',
    capability: 'titleTextObservation',
    accountId: '1',
    noteIds: ['11'],
  },
  {
    claimId: 'verify-1',
    claimType: 'verification',
    text: '下周用同题材标题对照测试继续验证。',
    capability: 'titleTextObservation',
    accountId: '1',
    noteIds: ['11'],
  },
]

function buildVerifiedAiTrust(overrides = {}) {
  return {
    trustRulesVersion: 'p28f-v1',
    structured: {
      claims: verifiedClaims,
      limitations: ['样本量有限，当前只形成待验证推断。'],
      nextActions: [
        {
          priority: '高',
          targetAccount: '测试账号',
          action: '下周用同题材标题对照测试继续验证。',
        },
      ],
    },
    trust: {
      acceptedClaims: verifiedClaims,
      droppedClaims: [],
      limitations: ['样本量有限，当前只形成待验证推断。'],
      hasSafeClaims: true,
    },
    ...overrides,
  }
}

test('legacy local report cannot be presented as an AI decision', () => {
  const result = buildAiDecisionDataFromReport({
    conclusion: '本周数据已完成复盘。',
    keyData: { summary: '发布 3 篇，阅读 1200。', pills: [{ label: '发布', value: '3 篇' }] },
    topNotes: [{ title: '计算检查清单', views: 800, engagement: 6.2, dataAnalysis: '阅读排名第一。' }],
    problemNotes: [{ title: '错题整理', views: 80, engagement: 0.8, problemAnalysis: '阅读低于本期基准。' }],
    nextActions: [{ direction: '测试标题表达', description: '记录下一篇数据。' }],
  }, { accountName: '测试账号' })

  assert.equal(result, null)
})

test('verified report AI trust is classified without generated defaults', () => {
  const result = buildAiDecisionDataFromReport({
    aiTrust: buildVerifiedAiTrust(),
    topNotes: [{ title: 'TOP 内容', views: null }],
    nextActions: [{ direction: '本地补造动作', expectedOutcome: '固定结果' }],
  }, { accountName: '不会进入结果' })

  assert.deepEqual(result, {
    trustRulesVersion: 'p28f-v1',
    facts: [verifiedClaims[0]],
    inferences: [verifiedClaims[1]],
    verificationDirections: [verifiedClaims[2]],
    limitations: ['样本量有限，当前只形成待验证推断。'],
    nextActions: [{
      priority: '高',
      targetAccount: '测试账号',
      action: '下周用同题材标题对照测试继续验证。',
    }],
  })
  assert.equal(JSON.stringify(result).includes('爆款'), false)
  assert.equal(JSON.stringify(result).includes('固定结果'), false)
  assert.equal(Object.hasOwn(result, 'overallJudgement'), false)
  assert.equal(Object.hasOwn(result, 'validationMetrics'), false)
  assert.equal(Object.hasOwn(result, 'resourceAllocation'), false)
})

test('explicit P28F structured and trust payloads use accepted claims only', () => {
  const unsafeRawClaim = {
    claimId: 'raw-only',
    claimType: 'inference',
    text: 'TOP 内容已经成为爆款。',
    capability: 'titleTextObservation',
    accountId: '1',
    noteIds: ['11'],
  }
  const aiTrust = buildVerifiedAiTrust()
  const result = buildAiDecisionDataFromReport(null, {
    trustRulesVersion: 'p28f-v1',
    structured: {
      ...aiTrust.structured,
      claims: [...verifiedClaims, unsafeRawClaim],
      nextActions: [{ action: '只保留后端实际动作', expectedOutcome: null }],
    },
    trust: aiTrust.trust,
  })

  assert.deepEqual(result.facts, [verifiedClaims[0]])
  assert.deepEqual(result.inferences, [verifiedClaims[1]])
  assert.deepEqual(result.verificationDirections, [verifiedClaims[2]])
  assert.deepEqual(result.nextActions, [])
  assert.equal(JSON.stringify(result).includes('raw-only'), false)
})

test('compact historical P28F trust renders accepted claims without duplicated structured output', () => {
  const result = buildAiDecisionDataFromReport(null, {
    aiTrust: {
      trustRulesVersion: 'p28f-v1',
      trust: {
        acceptedClaims: verifiedClaims,
        droppedClaims: [],
        limitations: ['历史快照只保留最小可信回执。'],
      },
      evidence: {
        notes: [],
        knownNoteIds: ['11'],
        knownAccountIds: ['1'],
      },
    },
  })

  assert.deepEqual(result.facts, [verifiedClaims[0]])
  assert.deepEqual(result.inferences, [verifiedClaims[1]])
  assert.deepEqual(result.verificationDirections, [verifiedClaims[2]])
  assert.deepEqual(result.limitations, ['历史快照只保留最小可信回执。'])
  assert.deepEqual(result.nextActions, [])
})

test('missing or unverified trust output returns null', () => {
  assert.equal(buildAiDecisionDataFromReport(null), null)
  assert.equal(buildAiDecisionDataFromReport({ conclusion: '只有本地结论' }), null)
  assert.equal(buildAiDecisionDataFromReport({
    aiTrust: buildVerifiedAiTrust({
      trustRulesVersion: 'legacy-v1',
    }),
  }), null)
  assert.equal(buildAiDecisionDataFromReport({
    aiTrust: buildVerifiedAiTrust({
      trust: { acceptedClaims: [], limitations: [], hasSafeClaims: false },
    }),
  }), null)
})

test('weekly result source uses the shared view model and excludes the audit result component', async () => {
  const source = readFileSync(fileURLToPath(new URL('../../features/weekly/WeeklyReportPage.jsx', import.meta.url)), 'utf8')
  assert.match(source, /buildSingleReportViewModelFromSnapshot\(displayed\)/)
  assert.doesNotMatch(source, /SingleAiDecisionView|buildAiDecisionDataFromReport/)

})
