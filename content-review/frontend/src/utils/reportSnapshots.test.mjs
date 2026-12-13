import test from 'node:test'
import assert from 'node:assert/strict'

import {
  BUSINESS_RULES_VERSION,
  buildAccountScope,
  buildMatrixReportPersistence,
  buildPeriodSnapshot,
  buildSingleReportPersistence,
  sanitizeAiTrustForSnapshot,
} from './reportSnapshots.js'

const period = buildPeriodSnapshot({ dateFrom: '2026-07-01', dateTo: '2026-07-07', preset: '7d', label: '2026-07-01 至 2026-07-07' })

test('single report persistence keeps structured facts content and version snapshots', () => {
  const report = {
    conclusion: '历史结论', keyData: { summary: '摘要', pills: [] }, nextActions: [], problemNotes: [],
    topNotes: [{ id: 7, title: '历史标题', views: 500, content: '不应进入事实快照' }],
    ruleEvidence: { metrics: { sample_size: 3, evidence_note_ids: [7] } },
  }
  const accountScope = buildAccountScope('single', [{ id: 1, name: '账号旧名' }], [1])
  const persisted = buildSingleReportPersistence({
    report, accountScope, period, configuration: { tone: 'direct' },
    display: { accountName: '账号旧名', overviewMetrics: { noteCount: 3 } }, markdown: '# 历史周报',
  })
  assert.equal(persisted.create.businessRulesVersion, BUSINESS_RULES_VERSION)
  assert.deepEqual(persisted.complete.factsSnapshot.evidenceNoteIds, [7])
  assert.equal(persisted.complete.factsSnapshot.topContent[0].content, undefined)
  assert.equal(persisted.complete.contentSnapshot.report.conclusion, '历史结论')
  assert.equal(persisted.complete.contentSnapshot.markdown, '# 历史周报')
})

test('single persistence create payload carries sourceReportId and passthrough configuration with generation mode', () => {
  const accountScope = buildAccountScope('single', [{ id: 1, name: 'A' }], [1])
  const configuration = { tone: 'direct', generation: { mode: 'ai-direct' } }
  const persisted = buildSingleReportPersistence({
    report: { topNotes: [], problemNotes: [] },
    accountScope,
    period,
    configuration,
    display: { overviewMetrics: {} },
    markdown: '# 周报',
    generationMode: 'ai',
    sourceReportId: 42,
  })
  assert.equal(persisted.create.reportType, 'single')
  assert.equal(persisted.create.generationMode, 'ai')
  assert.equal(persisted.create.sourceReportId, 42)
  assert.equal(persisted.create.configuration, configuration)
  assert.equal(persisted.create.configuration.generation.mode, 'ai-direct')
})

test('single persistence defaults sourceReportId to null and leaves viewEdits attachment to the caller', () => {
  const accountScope = buildAccountScope('single', [{ id: 1, name: 'A' }], [1])
  const persisted = buildSingleReportPersistence({
    report: { topNotes: [], problemNotes: [] },
    accountScope,
    period,
    configuration: {},
    display: { overviewMetrics: {} },
    markdown: '# 周报',
  })
  assert.equal(persisted.create.sourceReportId, null)
  // viewEdits 不在 buildSingleReportPersistence 内生成，由 WeeklyReportPage.finishSingleEdit
  // 直接写入 persistence.complete.contentSnapshot.viewEdits（见 p28fWiring 源码断言）
  assert.equal(typeof persisted.complete.contentSnapshot, 'object')
  assert.equal(persisted.complete.contentSnapshot.renderer, 'single-weekly-v1')
  assert.equal(Object.hasOwn(persisted.complete.contentSnapshot, 'viewEdits'), false)
})

test('matrix persistence removes raw content urls and keeps renderable ranking data', () => {
  const accountScope = buildAccountScope('matrix', [{ id: 1, name: 'A' }, { id: 2, name: 'B' }], [1, 2])
  const report = {
    hasData: true, conclusion: '矩阵结论', coreMetrics: { totalNotes: 4, totalViews: 1000 },
    accountTiers: { top: [{ id: 1, name: 'A', totalViews: 800, topNote: { id: 7, title: '领先', cover_url: 'https://example.com?a=1', content: '正文' } }], stable: [], needsImprovement: [], risk: [] },
    topNotes: [{ id: 7, accountName: 'A', title: '领先', views: 800, cover_url: 'https://example.com?a=1', content: '正文' }],
    contentOpportunities: [], nextActions: [], resourceAllocation: [],
  }
  const persisted = buildMatrixReportPersistence({ report, accountScope, period, configuration: {}, markdown: '# 矩阵周报' })
  const serialized = JSON.stringify(persisted)
  assert.equal(serialized.includes('cover_url'), false)
  assert.equal(serialized.includes('正文'), false)
  assert.equal(persisted.complete.contentSnapshot.report.accountTiers.top[0].totalViews, 800)
  assert.deepEqual(persisted.complete.factsSnapshot.evidenceNoteIds, [7])
})

test('new single snapshots preserve missing metrics and optional verified AI trust fields', () => {
  const accountScope = buildAccountScope('single', [{ id: 1, name: 'A' }], [1])
  const report = {
    topNotes: [
      { id: 7, title: '缺失数据', views: null, likes: 0, saves: undefined, comments: 0 },
      { id: 8, title: '真实零值', views: 0, likes: null, saves: 0, comments: null },
    ],
    problemNotes: [],
    ruleEvidence: { metrics: { evidence_note_ids: [7, 8] } },
  }
  const acceptedClaim = {
    claimId: 'c1',
    claimType: 'fact',
    text: '笔记 7 的阅读数据缺失',
    capability: 'dataFacts',
    accountId: '1',
    noteIds: ['7'],
    evidenceQuote: '笔记 7 的阅读字段为空',
  }
  const evidenceNotes = [
    {
      noteId: '7',
      accountId: '1',
      metrics: { views: null },
      materialEvidence: {
        materialLevel: 'M0',
        allowedCapabilities: { dataFacts: true, titleTextObservation: true, bodyStructure: false },
      },
      effectiveBodyText: '不应进入历史快照',
    },
    {
      noteId: '9',
      accountId: '1',
      metrics: { views: 25 },
      materialEvidence: {
        materialLevel: 'M1',
        allowedCapabilities: { dataFacts: true, titleTextObservation: true, bodyStructure: true },
      },
      effectiveBodyText: '同样不应进入历史快照',
    },
  ]
  const aiTrust = {
    trustRulesVersion: 'p28f-v1',
    structured: { claims: [acceptedClaim], rawModelField: '不应保存' },
    trust: {
      acceptedClaims: [acceptedClaim],
      droppedClaims: [{
        claimId: 'drop-1',
        codes: ['CAPABILITY_BLOCKED'],
        messages: ['完整错误详情不应保存'],
      }],
      limitations: ['材料有限'],
      evidenceBundle: { notes: evidenceNotes },
    },
    evidence: { notes: evidenceNotes },
    rawOutput: '未经验证的原始输出',
  }
  const persisted = buildSingleReportPersistence({
    report,
    accountScope,
    period,
    configuration: {},
    display: { overviewMetrics: {} },
    markdown: '# 单账号周报',
    aiTrust,
  })

  assert.deepEqual(persisted.complete.factsSnapshot.topContent.map(note => ({
    views: note.views,
    likes: note.likes,
    saves: note.saves,
    comments: note.comments,
  })), [
    { views: null, likes: 0, saves: null, comments: 0 },
    { views: 0, likes: null, saves: 0, comments: null },
  ])
  assert.equal(persisted.complete.factsSnapshot.sampleStatus.count, null)
  assert.equal(persisted.complete.factsSnapshot.sampleStatus.status, 'unknown')
  assert.deepEqual(persisted.complete.factsSnapshot.evidenceNoteIds, [7, 8, 9])
  assert.deepEqual(persisted.complete.factsSnapshot.evidenceObjects.map(item => item.value), [null, 0, 25])
  assert.deepEqual(persisted.complete.contentSnapshot.aiTrust, {
    trustRulesVersion: 'p28f-v1',
    trust: {
      acceptedClaims: [acceptedClaim],
      droppedClaims: [{ claimId: 'drop-1', codes: ['CAPABILITY_BLOCKED'] }],
      limitations: ['材料有限'],
    },
    evidence: {
      notes: [
        {
          noteId: '7',
          accountId: '1',
          materialLevel: 'M0',
          allowedCapabilities: ['dataFacts', 'titleTextObservation'],
        },
        {
          noteId: '9',
          accountId: '1',
          materialLevel: 'M1',
          allowedCapabilities: ['dataFacts', 'titleTextObservation', 'bodyStructure'],
        },
      ],
      knownNoteIds: ['7', '9'],
      knownAccountIds: ['1'],
    },
  })
  assert.equal(JSON.stringify(persisted).includes('未经验证的原始输出'), false)
  assert.equal(JSON.stringify(persisted).includes('不应进入历史快照'), false)
  assert.equal(JSON.stringify(persisted).includes('完整错误详情不应保存'), false)
})

test('P28F trust snapshots preserve evidenceQuote while accepting legacy claims without it', () => {
  const legacyClaim = {
    claimId: 'legacy-claim',
    claimType: 'verification',
    text: '补充正文后再验证',
    capability: 'bodyStructure',
    accountId: '1',
    noteIds: ['7'],
  }
  const quotedClaim = {
    claimId: 'quoted-claim',
    claimType: 'inference',
    text: '标题表达可能值得继续验证',
    capability: 'titleTextObservation',
    accountId: '1',
    noteIds: ['7'],
    evidenceQuote: '五年级计算总出错',
    transientDebugField: '不得进入快照',
  }
  const compact = sanitizeAiTrustForSnapshot({
    trustRulesVersion: 'p28f-v1',
    trust: {
      acceptedClaims: [legacyClaim, quotedClaim],
      droppedClaims: [],
      limitations: [],
    },
    evidence: { notes: [] },
  })

  assert.deepEqual(compact.trust.acceptedClaims, [
    legacyClaim,
    {
      claimId: 'quoted-claim',
      claimType: 'inference',
      text: '标题表达可能值得继续验证',
      capability: 'titleTextObservation',
      accountId: '1',
      noteIds: ['7'],
      evidenceQuote: '五年级计算总出错',
    },
  ])
  assert.equal(Object.hasOwn(compact.trust.acceptedClaims[0], 'evidenceQuote'), false)
  assert.equal(JSON.stringify(compact).includes('不得进入快照'), false)
})

test('new matrix snapshots keep null metrics while legacy calls keep optional trust fields absent', () => {
  const accountScope = buildAccountScope('matrix', [{ id: 1, name: 'A' }, { id: 2, name: 'B' }], [1, 2])
  const report = {
    hasData: true,
    coreMetrics: {},
    accountTiers: {
      top: [{ id: 1, name: 'A', totalViews: null, topNote: { id: 7, title: '同名', views: null } }],
      stable: [{ id: 2, name: 'B', totalViews: 0, topNote: { id: 8, title: '同名', views: 0 } }],
      needsImprovement: [],
      risk: [],
    },
    topNotes: [
      { id: 7, accountId: 1, accountName: 'A', title: '同名', views: null, likes: 0 },
      { id: 8, accountId: 2, accountName: 'B', title: '同名', views: 0, likes: null },
    ],
  }
  const legacy = buildMatrixReportPersistence({
    report,
    accountScope,
    period,
    configuration: {},
    markdown: '# 旧调用',
  })

  assert.equal(Object.hasOwn(legacy.complete.contentSnapshot, 'aiTrust'), false)
  assert.equal(legacy.complete.factsSnapshot.sampleStatus.count, null)
  assert.equal(legacy.complete.factsSnapshot.sampleStatus.status, 'unknown')
  assert.deepEqual(legacy.complete.factsSnapshot.topContent.map(note => note.views), [null, 0])
  assert.deepEqual(legacy.complete.factsSnapshot.evidenceObjects.map(item => item.value), [null, 0])
  assert.deepEqual(legacy.complete.factsSnapshot.accountRankings.map(item => item.totalViews), [0, null])
})

test('matrix AI snapshots include non-TOP evidence identities without storing full source material', () => {
  const accountScope = buildAccountScope('matrix', [{ id: 1, name: 'A' }, { id: 2, name: 'B' }], [1, 2])
  const report = {
    hasData: true,
    coreMetrics: { totalNotes: 2 },
    accountTiers: { top: [], stable: [], needsImprovement: [], risk: [] },
    topNotes: [{ id: 7, accountId: 1, accountName: 'A', title: 'TOP', views: null }],
    contentOpportunities: [],
    nextActions: [],
    resourceAllocation: [],
  }
  const evidenceNotes = [
    {
      noteId: '7',
      accountId: '1',
      metrics: { views: null },
      materialEvidence: { materialLevel: 'M0', allowedCapabilities: { dataFacts: true } },
    },
    {
      noteId: '22',
      accountId: '2',
      metrics: { views: 0 },
      materialEvidence: { materialLevel: 'M3', allowedCapabilities: { dataFacts: true, imageText: false } },
      bodyImageText: '不应保存',
    },
  ]
  const aiTrust = {
    trustRulesVersion: 'p28f-v1',
    trust: {
      acceptedClaims: [],
      droppedClaims: [],
      limitations: ['正文图片 OCR 待完成'],
      evidenceBundle: { notes: evidenceNotes },
    },
    evidence: { notes: evidenceNotes },
  }
  const persisted = buildMatrixReportPersistence({
    report,
    accountScope,
    period,
    configuration: {},
    markdown: '# AI 矩阵周报',
    aiReport: '# 可信输出',
    aiTrust,
    generationMode: 'ai',
  })

  assert.deepEqual(persisted.complete.factsSnapshot.evidenceNoteIds, [7, 22])
  assert.deepEqual(persisted.complete.factsSnapshot.evidenceObjects.map(item => item.value), [null, 0])
  assert.deepEqual(persisted.complete.contentSnapshot.aiTrust.evidence.knownAccountIds, ['1', '2'])
  assert.equal(JSON.stringify(persisted).includes('不应保存'), false)
})

test('500-note AI trust snapshot stays compact and omits duplicated evidence bodies', () => {
  const marker = 'FULL_EVIDENCE_BODY_SHOULD_NOT_PERSIST'
  const notes = Array.from({ length: 500 }, (_, index) => ({
    noteId: String(index + 1),
    accountId: String((index % 5) + 1),
    metrics: { views: index },
    materialEvidence: {
      materialLevel: index % 2 === 0 ? 'M0' : 'M4',
      allowedCapabilities: {
        dataFacts: true,
        titleTextObservation: true,
        bodyStructure: index % 2 === 1,
        coverVisual: index % 2 === 1,
      },
    },
    effectiveBodyText: `${marker}${'正文'.repeat(2000)}`,
    coverText: `${marker}封面`,
    bodyImageText: `${marker}图片`,
  }))
  const fullTrust = {
    trustRulesVersion: 'p28f-v1',
    structured: { raw: `${marker}${'原始'.repeat(2000)}` },
    trust: {
      acceptedClaims: [],
      droppedClaims: [],
      limitations: ['500 篇证据容量测试'],
      evidenceBundle: { notes },
    },
    evidence: { notes },
  }

  const compact = sanitizeAiTrustForSnapshot(fullTrust)
  const serialized = JSON.stringify(compact)

  assert.equal(compact.evidence.notes.length, 500)
  assert.equal(serialized.includes(marker), false)
  assert.equal(serialized.includes('evidenceBundle'), false)
  assert.equal(Object.hasOwn(compact, 'structured'), false)
  assert.ok(Buffer.byteLength(serialized, 'utf8') < 2 * 1024 * 1024)
})
