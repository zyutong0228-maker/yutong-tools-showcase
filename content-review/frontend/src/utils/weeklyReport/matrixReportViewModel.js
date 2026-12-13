import {
  mergeMatrixReportWithAi,
  mergeMatrixReportWithTrustedAi,
  parseMatrixAiMarkdown,
} from './legacy/matrixAiReport.js'

function asArray(value) {
  return Array.isArray(value) ? value : []
}

function normalizeId(value) {
  if (value === null || value === undefined || value === '') return ''
  return String(value)
}

function accountNameMap(report) {
  const tiers = report?.accountTiers || {}
  const accounts = Object.values(tiers).flatMap(asArray)
  return new Map(accounts.map(account => [
    normalizeId(account?.accountId ?? account?.id),
    account?.name || '未知账号',
  ]))
}

function noteTitleMap(report) {
  return new Map(asArray(report?.topNotes).map(note => [
    normalizeId(note?.id),
    note?.title || '无标题',
  ]))
}

function compactClaim(claim, accounts, notes) {
  const noteIds = asArray(claim?.noteIds).map(normalizeId).filter(Boolean)
  const accountId = normalizeId(claim?.accountId)
  const noteTitles = noteIds.map(noteId => notes.get(noteId)).filter(Boolean)
  return {
    claimId: claim?.claimId || '',
    claimType: claim?.claimType || '',
    text: typeof claim?.text === 'string' ? claim.text.trim() : '',
    capability: claim?.capability || '',
    accountId,
    accountName: accountId ? accounts.get(accountId) || '未知账号' : '',
    noteIds,
    noteTitles,
    evidenceQuote: typeof claim?.evidenceQuote === 'string' ? claim.evidenceQuote.trim() : '',
  }
}

function trustedContext(report, aiTrust) {
  const accounts = accountNameMap(report)
  const notes = noteTitleMap(report)
  const acceptedClaims = asArray(aiTrust?.trust?.acceptedClaims)
    .filter(claim => (
      claim
      && typeof claim.text === 'string'
      && ['fact', 'inference', 'verification'].includes(claim.claimType)
    ))
    .map(claim => compactClaim(claim, accounts, notes))
    .filter(claim => claim.text)
  const limitations = asArray(aiTrust?.trust?.limitations)
    .filter(item => typeof item === 'string' && item.trim())
    .map(item => item.trim())

  return {
    facts: acceptedClaims.filter(claim => claim.claimType === 'fact'),
    inferences: acceptedClaims.filter(claim => claim.claimType === 'inference'),
    verifications: acceptedClaims.filter(claim => claim.claimType === 'verification'),
    limitations,
  }
}

function opportunityFromClaim(claim) {
  return {
    accountName: claim.accountName || '矩阵机会',
    direction: claim.text,
    note: null,
    evidence: claim.claimType === 'inference' ? '服务端保留的合理推测' : '服务端保留的待验证方向',
    claimType: claim.claimType,
  }
}

function actionFromClaim(claim, index) {
  return {
    direction: index === 0 ? '待验证方向' : `待验证方向 ${index + 1}`,
    description: claim.text,
    example: claim.accountName ? `目标账号：${claim.accountName}` : '在下一周期保留同口径数据核对',
    claimType: claim.claimType,
  }
}

function dedupeBy(items, selector) {
  const seen = new Set()
  return items.filter(item => {
    const key = selector(item)
    if (!key || seen.has(key)) return false
    seen.add(key)
    return true
  })
}

function cleanText(value) {
  return typeof value === 'string' ? value.trim() : ''
}

function formatMetric(value, suffix = '') {
  if (value === null || value === undefined || value === '') return '暂无数据'
  const number = Number(value)
  if (!Number.isFinite(number)) return String(value)
  const display = Number.isInteger(number)
    ? number.toLocaleString('zh-CN')
    : number.toLocaleString('zh-CN', { maximumFractionDigits: 1 })
  return `${display}${suffix}`
}

function baselineFactTexts(report) {
  const metrics = report?.coreMetrics || {}
  const facts = []
  const scopeParts = []
  if (metrics.accountCount !== null && metrics.accountCount !== undefined) scopeParts.push(`${formatMetric(metrics.accountCount)} 个账号`)
  if (metrics.totalNotes !== null && metrics.totalNotes !== undefined) scopeParts.push(`${formatMetric(metrics.totalNotes)} 篇内容`)
  if (scopeParts.length) facts.push(`本周期纳入 ${scopeParts.join('、')}。`)
  const performanceParts = []
  if (metrics.totalViews !== null && metrics.totalViews !== undefined) performanceParts.push(`总阅读 ${formatMetric(metrics.totalViews)}`)
  if (metrics.totalEng !== null && metrics.totalEng !== undefined) performanceParts.push(`总互动 ${formatMetric(metrics.totalEng)}`)
  if (metrics.avgEng !== null && metrics.avgEng !== undefined) performanceParts.push(`加权互动率 ${formatMetric(metrics.avgEng, '%')}`)
  if (performanceParts.length) facts.push(`${performanceParts.join('，')}。`)
  asArray(report?.topNotes).slice(0, 2).forEach(note => {
    const title = cleanText(note?.title) || '无标题'
    const noteFacts = []
    if (note?.views !== null && note?.views !== undefined) noteFacts.push(`阅读 ${formatMetric(note.views)}`)
    if (note?.engagement !== null && note?.engagement !== undefined) noteFacts.push(`互动率 ${formatMetric(note.engagement, '%')}`)
    facts.push(`TOP 内容《${title}》${noteFacts.length ? `，${noteFacts.join('，')}` : ''}。`)
  })
  return facts
}

function actionText(item) {
  if (typeof item === 'string') return cleanText(item)
  return cleanText(item?.direction || item?.action)
}

function actionDetail(item) {
  if (typeof item === 'string') return ''
  return cleanText(item?.description || item?.expectedOutcome || item?.example)
}

function emptyDecisionText(kind) {
  const messages = {
    inference: '当前证据不足，暂不形成原因判断。',
    verification: '当前没有通过校验的验证方向。',
    action: '当前没有可执行且有依据的行动建议。',
    structure: '当前材料能力不足，暂不生成正文结构建议。',
    resource: '当前证据不足，暂不调整资源投入。',
  }
  return messages[kind] || '当前证据不足。'
}

function mergeTrustedNarrative(localReport, mergedReport, aiTrust, context) {
  const claimOpportunities = [...context.inferences, ...context.verifications].map(opportunityFromClaim)
  const contentOpportunities = dedupeBy(
    [...claimOpportunities, ...asArray(localReport?.contentOpportunities)],
    item => `${item?.accountName || ''}:${item?.direction || ''}`,
  )

  const acceptedVerification = new Map(context.verifications.map(claim => [claim.text, claim]))
  const structuredActions = asArray(aiTrust?.structured?.nextActions)
    .filter(action => acceptedVerification.has(action?.action))
    .map(action => ({
      priority: action.priority || '',
      direction: action.action,
      description: action.expectedOutcome || '下一周期按同口径记录验证结果',
      example: action.targetAccount ? `目标账号：${action.targetAccount}` : '',
      claimType: 'verification',
    }))
  const trustedActions = structuredActions.length > 0
    ? structuredActions
    : context.verifications.map(actionFromClaim)
  const nextActions = dedupeBy(
    [...trustedActions, ...asArray(localReport?.nextActions)],
    item => `${item?.direction || ''}:${item?.description || ''}`,
  )

  return {
    ...mergedReport,
    conclusion: context.inferences[0]?.text || localReport?.conclusion || mergedReport?.conclusion || '',
    contentOpportunities,
    nextActions,
  }
}

export function buildServerMatrixViewModel(report, document, activeVersion) {
  const accounts = accountNameMap(report)
  const notes = noteTitleMap(report)
  const claims = asArray(document.acceptedClaims).map(claim => compactClaim(claim, accounts, notes))
  const trustContext = {
    facts: claims.filter(claim => claim.claimType === 'fact'),
    inferences: claims.filter(claim => claim.claimType === 'inference'),
    verifications: claims.filter(claim => claim.claimType === 'verification'),
    limitations: asArray(document.limitations),
  }
  return { report: { ...report, trustContext, serverOwned: true, editedBlocks: document.viewEdits || {} }, trustContext, isTrustedAi: activeVersion === 'ai' }
}

export function buildMatrixReportViewModel({ report, aiReport, aiTrust, activeVersion = 'local' }) {
  if (!report) {
    return {
      report: null,
      trustContext: { facts: [], inferences: [], verifications: [], limitations: [] },
      isTrustedAi: false,
    }
  }

  const isTrustedAi = activeVersion === 'ai' && aiTrust?.trustRulesVersion === 'p28f-v1'
  const trustContext = isTrustedAi
    ? trustedContext(report, aiTrust)
    : { facts: [], inferences: [], verifications: [], limitations: [] }

  let mergedReport = report
  if (activeVersion === 'ai' && isTrustedAi) {
    mergedReport = mergeMatrixReportWithTrustedAi(report, aiTrust)
    mergedReport = mergeTrustedNarrative(report, mergedReport, aiTrust, trustContext)
  } else if (activeVersion === 'ai') {
    mergedReport = mergeMatrixReportWithAi(report, parseMatrixAiMarkdown(aiReport))
  }

  return {
    report: { ...mergedReport, trustContext },
    trustContext,
    isTrustedAi,
  }
}

export function buildMatrixHistoricalDecisionViewModel({ report, aiReport, aiTrust, activeVersion = 'local', aiMode = null }) {
  const base = buildMatrixReportViewModel({ report, aiReport, aiTrust, activeVersion })
  const merged = base.report
  if (!merged) {
    return {
      hasData: false,
      facts: [],
      inferences: [],
      verifications: [],
      limitations: [],
    }
  }

  const trust = base.trustContext
  const trustedFacts = trust.facts.map(claim => claim.text)
  const facts = dedupeBy(
    [...trustedFacts, ...baselineFactTexts(merged)],
    text => text,
  )
  const inferences = trust.inferences.map(claim => claim.text)
  const verifications = trust.verifications.map(claim => claim.text)
  const limitations = trust.limitations
  const localActions = asArray(merged.nextActions).map((item, index) => ({
    label: `实验 ${String.fromCharCode(65 + index)}`,
    action: actionText(item),
    expected: actionDetail(item),
    metric: verifications[index] || '',
  })).filter(item => item.action)
  const verifiedActions = asArray(aiTrust?.structured?.nextActions).map((item, index) => ({
    label: `实验 ${String.fromCharCode(65 + index)}`,
    action: cleanText(item?.action),
    expected: cleanText(item?.expectedOutcome),
    metric: verifications[index] || '',
  })).filter(item => item.action && verifications.includes(item.action))
  const experiments = dedupeBy(
    [...verifiedActions, ...localActions],
    item => `${item.action}:${item.expected}`,
  ).slice(0, 3)

  const opportunities = asArray(merged.contentOpportunities).filter(item => cleanText(item?.direction))
  const resourceAllocation = asArray(merged.resourceAllocation)
  const riskAccounts = asArray(merged.accountTiers?.risk)
  const structureInferences = trust.inferences.filter(claim => (
    ['bodyStructure', 'bodyOpening', 'bodyEnding', 'bodyCta'].includes(claim.capability)
  ))
  const structureVerifications = trust.verifications.filter(claim => (
    ['bodyStructure', 'bodyOpening', 'bodyEnding', 'bodyCta'].includes(claim.capability)
  ))
  const metrics = merged.coreMetrics || {}
  const percentValue = value => {
    const number = Number(value)
    if (!Number.isFinite(number)) return null
    return Math.max(0, Math.min(100, number))
  }
  const metricRows = [
    { label: '运营账号', value: formatMetric(metrics.accountCount, metrics.accountCount == null ? '' : ' 个'), percent: null, tone: 'blue' },
    { label: '发布内容', value: formatMetric(metrics.totalNotes, metrics.totalNotes == null ? '' : ' 篇'), percent: null, tone: 'blue' },
    { label: '总阅读', value: formatMetric(metrics.totalViews), percent: null, tone: 'blue' },
    { label: '加权互动率', value: formatMetric(metrics.avgEng, metrics.avgEng == null ? '' : '%'), percent: percentValue(metrics.avgEng), tone: 'green' },
    { label: '封面点击率', value: formatMetric(metrics.ccr, metrics.ccr == null ? '' : '%'), percent: percentValue(metrics.ccr), tone: 'amber' },
  ]

  const factualSummary = facts[0] || cleanText(merged.conclusion) || '本周期矩阵数据已读取。'
  const judgement = activeVersion === 'ai'
    ? inferences[0] || factualSummary
    : cleanText(merged.conclusion) || factualSummary
  const decisionTags = [
    facts[0] || '当前没有可展示的指标事实。',
    inferences[0] || emptyDecisionText('inference'),
    verifications[0] || emptyDecisionText('verification'),
  ]
  const structureSuggestions = [
    { title: '开头 120 字', text: structureInferences.find(claim => claim.capability === 'bodyOpening')?.text || emptyDecisionText('structure') },
    { title: '正文中段', text: structureInferences.find(claim => claim.capability === 'bodyStructure')?.text || emptyDecisionText('structure') },
    { title: '结尾互动', text: structureVerifications.find(claim => ['bodyEnding', 'bodyCta'].includes(claim.capability))?.text || emptyDecisionText('structure') },
  ]
  const firstOpportunity = opportunities[0]
  const firstResource = resourceAllocation[0]
  const riskAccount = riskAccounts[0]
  const resources = [
    {
      tone: 'keep',
      badge: '优先排期',
      title: cleanText(firstOpportunity?.direction) || emptyDecisionText('resource'),
      text: cleanText(firstOpportunity?.evidence || firstResource?.reason) || emptyDecisionText('resource'),
      meta: firstOpportunity ? '进入下周候选排期' : '保持当前投入',
    },
    {
      tone: 'reduce',
      badge: '降低占比',
      title: riskAccount?.name ? `${riskAccount.name}需要复盘` : emptyDecisionText('resource'),
      text: riskAccount
        ? `该账号处于当前规则的风险层级，先核对数据和材料，再决定是否降低投入。`
        : emptyDecisionText('resource'),
      meta: riskAccount ? '先复盘再调整' : '不调整',
    },
    {
      tone: 'pause',
      badge: '小样本验证',
      title: verifications[0] || emptyDecisionText('verification'),
      text: verifications[0] || emptyDecisionText('verification'),
      meta: verifications[0] ? '小样本验证' : '等待证据',
    },
  ]

  return {
    hasData: merged.hasData !== false,
    isTrustedAi: base.isTrustedAi,
    sourceLabel: activeVersion === 'ai'
      ? (['optimize', 'regenerate', 'ai-optimize'].includes(aiMode) ? 'AI 优化版' : 'AI 直接生成')
      : '本地矩阵周报',
    statusMark: activeVersion === 'ai' ? 'AI' : 'L',
    statusLabel: activeVersion === 'ai' ? '已校验' : '本地',
    statusNote: activeVersion === 'ai' ? 'P28F 已完成结构化校验。' : '本地规则已完成计算。',
    goal: `基于本周期矩阵账号和内容数据，输出有证据约束的下周行动。`,
    judgement,
    facts,
    inferences,
    verifications,
    limitations,
    decisionTags,
    signalItems: [
      { value: facts.length, label: '事实进入判断' },
      { value: verifications.length, label: '下周验证指标' },
      { value: experiments.length, label: '执行动作生成' },
    ],
    chainCards: [
      { title: '数据现象', text: facts[0] || '当前没有可展示的数据事实。' },
      { title: '根因判断', text: inferences[0] || emptyDecisionText('inference') },
      { title: '内容问题', text: inferences[1] || emptyDecisionText('inference') },
      { title: '验证方式', text: verifications[0] || emptyDecisionText('verification') },
    ],
    resources,
    structureSuggestions,
    metricRows,
    experiments,
    auditRows: [
      { mark: 'G', title: 'Goal contract', text: '基于矩阵事实和材料能力输出周报。' },
      { mark: 'E', title: 'Evidence check', text: `${facts.length} 条事实进入判断。` },
      { mark: 'L', title: 'Loop status', text: verifications.length ? `${verifications.length} 个方向等待下周期回收。` : '当前没有通过校验的验证方向。' },
      { mark: 'A', title: 'Action output', text: `${experiments.length} 张实验票据生成。` },
    ],
    confidenceRows: [
      { label: '证据覆盖', value: `${facts.length} 条`, tone: 'blue' },
      { label: '验证方向', value: `${verifications.length} 条`, tone: 'green' },
      { label: '证据限制', value: `${limitations.length} 条`, tone: 'amber' },
    ],
  }
}
