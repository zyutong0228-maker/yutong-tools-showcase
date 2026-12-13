export const REPORT_SCHEMA_VERSION = 1
export const BUSINESS_RULES_VERSION = 'r6-2026-07-14'
export const APPLICATION_VERSION = '2.0.0+r9'
const AI_TRUST_RULES_VERSION = 'p28f-v1'
const REQUIRED_CLAIM_FIELDS = ['claimId', 'claimType', 'text', 'capability', 'accountId', 'noteIds']
const CLAIM_FIELDS = [...REQUIRED_CLAIM_FIELDS, 'evidenceQuote']

function uniqueIds(values) {
  return [...new Set(values.filter(value => Number.isInteger(value) && value > 0))]
}

function safeNote(note) {
  if (!note || typeof note !== 'object') return null
  return {
    id: note.id ?? note.noteId ?? null,
    accountId: note.account_id ?? note.accountId ?? null,
    title: note.title || '无标题',
    views: note.views ?? null,
    likes: note.likes ?? null,
    saves: note.saves ?? null,
    comments: note.comments ?? null,
    engagement: note.engagement ?? null,
  }
}

function safeAccountMetric(account) {
  const topNote = safeNote(account?.topNote)
  return {
    id: account?.id ?? null,
    name: account?.name || '未知账号',
    accountId: account?.accountId ?? String(account?.id ?? ''),
    noteCount: account?.noteCount ?? null,
    totalViews: account?.totalViews ?? null,
    totalEng: account?.totalEng ?? null,
    avgEng: account?.avgEng ?? null,
    avgViews: account?.avgViews ?? null,
    ccr: account?.ccr ?? null,
    engagementScore: account?.engagementScore ?? null,
    performanceRatio: account?.performanceRatio ?? null,
    tier: account?.tier || '',
    topNote,
  }
}

function sampleStatus(value) {
  if (value == null || value === '') return { status: 'unknown', count: null }
  if (typeof value === 'boolean') return { status: 'unknown', count: null }
  if (typeof value === 'string' && !value.trim()) return { status: 'unknown', count: null }
  const count = Number(value)
  if (!Number.isFinite(count)) return { status: 'unknown', count: null }
  return { status: count >= 3 ? 'sufficient' : 'insufficient', count }
}

function trustEvidence(aiTrust) {
  const evidence = aiTrust?.evidence || aiTrust?.trust?.evidenceBundle
  return evidence && typeof evidence === 'object' ? evidence : {}
}

function compactClaim(claim) {
  if (!claim || typeof claim !== 'object') return null
  const compact = Object.fromEntries(
    CLAIM_FIELDS
      .filter(key => Object.hasOwn(claim, key))
      .map(key => [key, key === 'noteIds' && Array.isArray(claim[key]) ? [...claim[key]] : claim[key]]),
  )
  return REQUIRED_CLAIM_FIELDS.every(key => Object.hasOwn(compact, key)) ? compact : null
}

function compactDroppedClaim(item) {
  if (!item || typeof item !== 'object') return null
  return {
    claimId: item.claimId ?? null,
    codes: Array.isArray(item.codes)
      ? item.codes.filter(code => typeof code === 'string' && code.trim())
      : [],
  }
}

function compactEvidenceNote(note) {
  if (!note || typeof note !== 'object') return null
  const material = note.materialEvidence || {}
  const capabilities = material.allowedCapabilities || note.allowedCapabilities || {}
  const allowedCapabilities = Array.isArray(capabilities)
    ? capabilities.filter(item => typeof item === 'string' && item.trim())
    : Object.entries(capabilities)
      .filter(([, allowed]) => allowed === true)
      .map(([key]) => key)
  const noteId = note.noteId ?? note.id ?? null
  const accountId = note.accountId ?? note.account_id ?? null
  if (noteId == null || accountId == null) return null
  return {
    noteId,
    accountId,
    materialLevel: material.materialLevel ?? note.materialLevel ?? null,
    allowedCapabilities,
  }
}

export function sanitizeAiTrustForSnapshot(aiTrust) {
  if (!aiTrust || typeof aiTrust !== 'object') return null
  const trustRulesVersion = aiTrust.trustRulesVersion
    || aiTrust.trust?.trustRulesVersion
    || aiTrust.structured?.trustRulesVersion
  if (trustRulesVersion !== AI_TRUST_RULES_VERSION) return null

  const acceptedSource = Array.isArray(aiTrust.trust?.acceptedClaims)
    ? aiTrust.trust.acceptedClaims
    : []
  const droppedSource = Array.isArray(aiTrust.trust?.droppedClaims)
    ? aiTrust.trust.droppedClaims
    : []
  const limitationSource = Array.isArray(aiTrust.trust?.limitations)
    ? aiTrust.trust.limitations
    : []
  const evidenceSource = Array.isArray(trustEvidence(aiTrust).notes)
    ? trustEvidence(aiTrust).notes
    : []
  const acceptedClaims = acceptedSource
    .map(compactClaim)
    .filter(Boolean)
  const droppedClaims = droppedSource
    .map(compactDroppedClaim)
    .filter(Boolean)
  const limitations = limitationSource
    .filter(item => typeof item === 'string' && item.trim())
  const evidenceNotes = evidenceSource
    .map(compactEvidenceNote)
    .filter(Boolean)

  return {
    trustRulesVersion,
    trust: {
      acceptedClaims,
      droppedClaims,
      limitations,
    },
    evidence: {
      notes: evidenceNotes,
      knownNoteIds: [...new Set(evidenceNotes.map(note => note.noteId))],
      knownAccountIds: [...new Set(evidenceNotes.map(note => note.accountId))],
    },
  }
}

function withAiTrust(contentSnapshot, aiTrust) {
  const compactTrust = sanitizeAiTrustForSnapshot(aiTrust)
  return compactTrust ? { ...contentSnapshot, aiTrust: compactTrust } : contentSnapshot
}

function aiEvidenceFacts(aiTrust) {
  const notes = Array.isArray(trustEvidence(aiTrust).notes)
    ? trustEvidence(aiTrust).notes
    : []
  const objects = notes
    .map(note => {
      const noteId = Number(note?.noteId ?? note?.id)
      if (!Number.isInteger(noteId) || noteId <= 0) return null
      return {
        noteId,
        metric: 'views',
        value: note?.metrics?.views ?? note?.views ?? null,
      }
    })
    .filter(Boolean)
  return {
    ids: uniqueIds(objects.map(item => item.noteId)),
    objects,
  }
}

function mergeEvidenceObjects(baseObjects, aiObjects) {
  const byIdentity = new Map()
  for (const item of [...baseObjects, ...aiObjects]) {
    byIdentity.set(`${item.noteId}:${item.metric}`, item)
  }
  return [...byIdentity.values()]
}

function compareKnownMetricDescending(left, right) {
  const leftValue = left?.totalViews
  const rightValue = right?.totalViews
  if (leftValue == null && rightValue == null) return 0
  if (leftValue == null) return 1
  if (rightValue == null) return -1
  return Number(rightValue) - Number(leftValue)
}

export function buildAccountScope(reportType, accounts, accountIds) {
  const ids = uniqueIds(accountIds.map(Number))
  const selected = ids.map(id => {
    const account = accounts.find(item => Number(item.id) === id)
    return { id, name: account?.name || '未知账号' }
  })
  if (reportType === 'single' && selected.length !== 1) throw new Error('单账号报告范围无效')
  if (reportType === 'matrix' && selected.length < 2) throw new Error('矩阵报告范围无效')
  return { accounts: selected }
}

export function buildPeriodSnapshot({ dateFrom, dateTo, preset, label }) {
  return {
    dateFrom,
    dateTo,
    timezone: 'Asia/Shanghai',
    preset,
    label,
  }
}

export function sanitizeMatrixReport(report) {
  const tiers = report?.accountTiers || {}
  const safeTiers = Object.fromEntries(
    ['top', 'stable', 'needsImprovement', 'risk'].map(key => [
      key,
      (tiers[key] || []).map(safeAccountMetric),
    ]),
  )
  return {
    hasData: report?.hasData === true,
    conclusion: report?.conclusion || '',
    coreMetrics: { ...(report?.coreMetrics || {}) },
    accountTiers: safeTiers,
    topNotes: (report?.topNotes || []).map(safeNote).filter(Boolean).map((note, index) => ({
      ...note,
      accountName: report.topNotes[index]?.accountName || '未知账号',
      interactions: report.topNotes[index]?.interactions ?? null,
      ccr: report.topNotes[index]?.ccr ?? null,
    })),
    contentOpportunities: (report?.contentOpportunities || []).map(item => ({
      accountName: item.accountName || '未知账号',
      direction: item.direction || '',
      note: safeNote(item.note),
    })),
    nextActions: (report?.nextActions || []).map(item => ({
      direction: item.direction || '',
      description: item.description || '',
      example: item.example || '',
    })),
    resourceAllocation: (report?.resourceAllocation || []).map(item => ({
      rank: item.rank,
      name: item.name || '未知账号',
      action: item.action || '',
      reason: item.reason || '',
    })),
  }
}

export function buildSingleReportPersistence({ report, accountScope, period, configuration, display, markdown, aiTrust = null, generationMode = 'local', sourceReportId = null }) {
  const aiEvidence = aiEvidenceFacts(aiTrust)
  const evidenceIds = uniqueIds([
    ...(report?.ruleEvidence?.metrics?.evidence_note_ids || []),
    ...(report?.topNotes || []).map(note => Number(note.id)),
    ...aiEvidence.ids,
  ])
  const reportEvidenceObjects = (report?.topNotes || []).map(note => ({
    noteId: note.id ?? null,
    metric: 'views',
    value: note.views ?? null,
  }))
  const factsSnapshot = {
    metrics: { ...(display?.overviewMetrics || {}), ruleMetrics: report?.ruleEvidence?.metrics || {} },
    topContent: (report?.topNotes || []).map(safeNote).filter(Boolean),
    problemContent: (report?.problemNotes || []).map(safeNote).filter(Boolean),
    accountRankings: [],
    contentPatterns: [],
    sampleStatus: sampleStatus(report?.ruleEvidence?.metrics?.sample_size),
    evidenceObjects: mergeEvidenceObjects(reportEvidenceObjects, aiEvidence.objects),
    evidenceNoteIds: evidenceIds,
    sourcePeriod: { dateFrom: period.dateFrom, dateTo: period.dateTo, timezone: period.timezone },
    businessRulesVersion: BUSINESS_RULES_VERSION,
  }
  return {
    create: {
      reportType: 'single', generationMode,
      title: `${accountScope.accounts[0].name} 运营周报`, accountScope, period, configuration,
      businessRulesVersion: BUSINESS_RULES_VERSION,
      reportSchemaVersion: REPORT_SCHEMA_VERSION,
      applicationVersion: APPLICATION_VERSION,
      sourceReportId,
    },
    complete: {
      factsSnapshot,
      contentSnapshot: withAiTrust(
        { renderer: 'single-weekly-v1', report, display, markdown },
        aiTrust,
      ),
    },
  }
}

export function buildMatrixReportPersistence({ report, accountScope, period, configuration, markdown, aiReport = null, aiTrust = null, generationMode = 'local', sourceReportId = null }) {
  const safeReport = sanitizeMatrixReport(report)
  const tierAccounts = Object.values(safeReport.accountTiers).flat()
  const aiEvidence = aiEvidenceFacts(aiTrust)
  const evidenceIds = uniqueIds([
    ...safeReport.topNotes.map(note => Number(note.id)),
    ...aiEvidence.ids,
  ])
  const reportEvidenceObjects = safeReport.topNotes.map(note => ({
    noteId: note.id,
    metric: 'views',
    value: note.views ?? null,
  }))
  return {
    create: {
      reportType: 'matrix', generationMode, title: '矩阵运营周报', accountScope, period, configuration,
      businessRulesVersion: BUSINESS_RULES_VERSION,
      reportSchemaVersion: REPORT_SCHEMA_VERSION,
      applicationVersion: APPLICATION_VERSION,
      sourceReportId,
    },
    complete: {
      factsSnapshot: {
        metrics: safeReport.coreMetrics,
        topContent: safeReport.topNotes,
        problemContent: (safeReport.accountTiers.risk || []).map(account => ({ accountId: account.id, accountName: account.name, reason: 'risk' })),
        accountRankings: [...tierAccounts].sort(compareKnownMetricDescending),
        contentPatterns: safeReport.contentOpportunities,
        sampleStatus: sampleStatus(safeReport.coreMetrics.totalNotes),
        evidenceObjects: mergeEvidenceObjects(reportEvidenceObjects, aiEvidence.objects),
        evidenceNoteIds: evidenceIds,
        sourcePeriod: { dateFrom: period.dateFrom, dateTo: period.dateTo, timezone: period.timezone },
        businessRulesVersion: BUSINESS_RULES_VERSION,
      },
      contentSnapshot: withAiTrust(
        { renderer: 'matrix-weekly-v1', report: safeReport, aiReport, periodLabel: period.label, markdown },
        aiTrust,
      ),
    },
  }
}
