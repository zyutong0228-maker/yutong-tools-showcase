import { buildAiDecisionDataFromReport } from './singleAiDecision.js'
import { interactionCount } from '../businessRules.js'
import { getPublishDate, formatDateKey } from '../dateRange.js'
import { applySingleReportEdits } from './singleReportPresentation.js'

const STRUCTURE_CAPABILITIES = new Set(['bodyStructure', 'bodyOpening', 'bodyEnding', 'bodyCta'])
const OPPORTUNITY_CAPABILITIES = new Set(['titleText', 'bodyStructure', 'bodyOpening', 'bodyEnding', 'bodyCta'])

function asArray(value) {
  return Array.isArray(value) ? value : []
}

function cleanText(value) {
  return typeof value === 'string' ? value.trim() : ''
}

function uniqueTexts(values) {
  const seen = new Set()
  return values
    .map(cleanText)
    .filter(value => {
      if (!value || seen.has(value)) return false
      seen.add(value)
      return true
    })
}

function combineText(base, additions, label) {
  const baseText = cleanText(base)
  const visibleAdditions = uniqueTexts(additions).filter(text => {
    if (!baseText) return true
    return !baseText.includes(text) && !text.includes(baseText)
  })
  if (!visibleAdditions.length) return baseText
  const additionText = `${label}：${visibleAdditions.join('；')}`
  return [baseText, additionText].filter(Boolean).join('\n\n')
}

function replaceText(base, additions, label) {
  const visibleAdditions = uniqueTexts(additions)
  if (!visibleAdditions.length) return cleanText(base)
  return `${label}：${visibleAdditions.join('；')}`
}

function firstParagraph(value) {
  return cleanText(value).split(/\n\s*\n|\n/).map(cleanText).find(Boolean) || ''
}

function normalizeId(value) {
  const parsed = Number(value)
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null
}

function claimNoteIds(claim) {
  return asArray(claim?.noteIds).map(normalizeId).filter(Boolean)
}

function hasRelatedNote(claim, noteIds) {
  return claimNoteIds(claim).some(id => noteIds.has(id))
}

function evidenceNotes(aiTrust) {
  const evidence = aiTrust?.evidence || aiTrust?.trust?.evidenceBundle || aiTrust?.evidenceBundle
  return asArray(evidence?.notes)
}

function materialHintFor(noteId, aiTrust) {
  const evidence = evidenceNotes(aiTrust).find(item => normalizeId(item?.noteId ?? item?.id) === normalizeId(noteId))
  if (!evidence) return ''
  const material = evidence.materialEvidence || evidence
  const level = cleanText(material.materialLevel)
  const rawCapabilities = material.allowedCapabilities || evidence.allowedCapabilities || []
  const capabilities = Array.isArray(rawCapabilities)
    ? rawCapabilities
    : Object.entries(rawCapabilities).filter(([, allowed]) => allowed === true).map(([key]) => key)
  const parts = []
  if (level) parts.push(`材料等级 ${level}`)
  const labels = { dataFacts: '数据事实', titleText: '标题文本', titleTextObservation: '标题文本观察', bodyStructure: '正文结构', bodyOpening: '正文开头', bodyEnding: '正文结尾', bodyCta: '行动引导', coverVisual: '封面视觉', bodyVisual: '正文图片' }
  if (capabilities.length) parts.push(`允许分析 ${capabilities.map(item => labels[item] || item).join('、')}`)
  return parts.join('，')
}

function metricText(note, includeComments = true) {
  const value = item => item == null || item === '' ? '暂无数据' : item
  const base = `阅读 ${value(note.views)} · 赞 ${value(note.likes)} · 藏 ${value(note.saves)}`
  return includeComments ? `${base} · 评论 ${value(note.comments)}` : base
}

function claimTexts(claims, claimType) {
  return uniqueTexts(claims.filter(claim => claim?.claimType === claimType).map(claim => claim?.text))
}

function mapNote(note, { aiTrust = null, claims = [] } = {}) {
  const id = normalizeId(note?.id ?? note?.noteId)
  const noteClaims = claims.filter(claim => claimNoteIds(claim).includes(id))
  const factClaims = claimTexts(noteClaims, 'fact')
  const inferenceClaims = claimTexts(noteClaims, 'inference')
  const verificationClaims = claimTexts(noteClaims, 'verification')
  return {
    id,
    title: cleanText(note?.title) || '无标题',
    publishDate: getPublishDate(note) ? formatDateKey(getPublishDate(note)) : '',
    views: parseMetricNumber(note?.views),
    interactions: interactionCount(note || {}),
    metrics: metricText(note || {}),
    localMetrics: metricText(note || {}, false),
    engagement: note?.engagement,
    hasContent: note?.hasContent !== false,
    tags: asArray(note?.tags).filter(Boolean),
    materialHint: materialHintFor(id, aiTrust) || materialHintFor(id, { evidence: { notes: [{ noteId: id, materialEvidence: note?.materialEvidence || {} }] } }),
    dataAnalysis: combineText(note?.dataAnalysis, factClaims, 'AI核验补充'),
    contentAnalysis: replaceText(note?.contentAnalysis, inferenceClaims, 'AI合理推测'),
    followUp: replaceText(note?.followUp, verificationClaims, 'AI待验证方向'),
    problemAnalysis: replaceText(note?.problemAnalysis, inferenceClaims, 'AI合理推测'),
    suggestion: replaceText(note?.suggestion, verificationClaims, 'AI待验证方向'),
    rewrite: cleanText(note?.rewrite),
    claims: noteClaims,
  }
}

function resolveDecision(aiTrust, structured) {
  if (!aiTrust) return null
  if (aiTrust.structured) return buildAiDecisionDataFromReport(null, { aiTrust })
  return buildAiDecisionDataFromReport(null, {
    structured: structured || {},
    trust: aiTrust.trust || {},
    trustRulesVersion: aiTrust.trustRulesVersion,
  })
}

function emptySection(text) {
  return { items: [], empty: text }
}

function actionFromValue(item, index) {
  if (typeof item === 'string') {
    return { id: `action-${index}`, title: '待验证行动', description: cleanText(item), example: '' }
  }
  return {
    id: cleanText(item?.claimId) || `action-${index}`,
    title: cleanText(item?.priority) || cleanText(item?.targetAccount) || '待验证行动',
    description: cleanText(item?.action),
    example: cleanText(item?.expectedOutcome),
  }
}

function actionIdentity(action) {
  return [cleanText(action?.title), cleanText(action?.description), cleanText(action?.example)].join('|')
}

function mergeActions(...groups) {
  const seen = new Set()
  return groups.flat().filter(action => {
    if (!cleanText(action?.description)) return false
    const identity = actionIdentity(action)
    if (seen.has(identity)) return false
    seen.add(identity)
    return true
  })
}

function metricValue(metrics, label) {
  const items = [...asArray(metrics?.primary), ...asArray(metrics?.secondary)]
  return items.find(item => item?.label === label)?.value
}

function parseMetricNumber(value) {
  if (value == null || value === '') return null
  const parsed = Number(String(value).replace(/,/g, '').replace(/%|篇/g, '').trim())
  return Number.isFinite(parsed) ? parsed : null
}

function baselineFactText(note, { isTop, averageViews, averageEngagement }) {
  const value = item => item == null || item === '' ? '暂无数据' : item
  const engagement = parseMetricNumber(note?.engagement)
  const parts = [
    `已证实事实：${isTop ? '本篇按阅读数进入当前周期 TOP 内容' : '本篇进入当前周期候选问题内容集合'}。`,
    `阅读 ${value(note?.views)}，点赞 ${value(note?.likes)}，收藏 ${value(note?.saves)}，评论 ${value(note?.comments)}${engagement == null ? '' : `，互动率 ${engagement.toFixed(1)}%`}。`,
  ]
  if (averageViews != null) parts.push(`账号平均阅读 ${Math.round(averageViews)}。`)
  if (averageEngagement != null) parts.push(`账号加权互动率 ${averageEngagement.toFixed(1)}%。`)
  return parts.join('')
}

function snapshotBaselineNote(note, { isTop, averageViews, averageEngagement }) {
  const title = cleanText(note?.title) || '无标题'
  const dataAnalysis = baselineFactText(note, { isTop, averageViews, averageEngagement })
  const materialDirection = '材料能力以卡片底部提示为准，缺少对应能力时不形成正文或视觉结论。'
  return {
    ...note,
    title,
    tags: [isTop ? 'TOP 内容' : '候选问题内容'],
    hasContent: false,
    dataAnalysis,
    contentAnalysis: `${isTop ? '已证实事实：本篇属于当前周期 TOP 内容。' : '已证实事实：本篇属于当前周期候选问题内容。'}标题原文为“${title}”。${materialDirection}`,
    followUp: '待验证方向：保留当前标题文本和指标作为候选，每次只测试一个变量并记录新内容表现。',
    problemAnalysis: `${dataAnalysis} 待验证假设：指标差异可能对应多个原因，标题、正文和视觉原因需要分别验证。`,
    suggestion: `待验证方向：先记录标题文本特征和指标差异；${materialDirection}`,
    rewrite: `标题候选：围绕《${title}》保留原主题，只测试一个可识别的文本变量。`,
  }
}

function snapshotPills(metrics) {
  const items = [...asArray(metrics?.primary), ...asArray(metrics?.secondary)]
  const seen = new Set()
  return items.filter(item => {
    if (!cleanText(item?.label) || seen.has(item.label)) return false
    seen.add(item.label)
    return true
  }).map(item => ({ label: item.label, value: item.value, isWarning: item.value === '样本不足' }))
}

function buildSnapshotBaselineReport({ factsSnapshot, display }) {
  const metrics = factsSnapshot?.metrics || display?.overviewMetrics || {}
  const noteCount = parseMetricNumber(metrics?.noteCount ?? metricValue(metrics, '发布笔记数') ?? metricValue(metrics, '可用笔记'))
  const totalViews = metricValue(metrics, '累计阅读')
  const totalInteractions = metricValue(metrics, '累计互动')
  const averageViews = parseMetricNumber(metricValue(metrics, '平均阅读数'))
  const averageEngagement = parseMetricNumber(metrics?.avgEng ?? metrics?.ruleMetrics?.engagement_rate ?? metricValue(metrics, '互动率'))
  const coverClickRate = metricValue(metrics, '封面点击率')
  const periodLabel = cleanText(display?.periodLabel) || '当前周期'
  const accountName = cleanText(display?.accountName) || '当前账号'
  const countText = noteCount == null ? '暂无数据' : `${noteCount} 篇`
  const conclusion = `${periodLabel} ${accountName}共发布 ${countText}，累计阅读 ${totalViews ?? '暂无数据'}，平均阅读 ${averageViews ?? '暂无数据'}，互动率 ${averageEngagement == null ? '暂无数据' : `${averageEngagement.toFixed(1)}%`}。当前内容排序和指标来自历史事实快照，原因判断继续受材料能力限制。`
  const keyDataSummary = `${periodLabel} 共发布 ${countText}，累计阅读 ${totalViews ?? '暂无数据'}，累计互动 ${totalInteractions ?? '暂无数据'}，互动率 ${averageEngagement == null ? '暂无数据' : `${averageEngagement.toFixed(1)}%`}。${coverClickRate == null ? '' : `封面点击率 ${coverClickRate}，该值只作为指标事实。`}`
  const topNotes = asArray(factsSnapshot?.topContent).map(note => snapshotBaselineNote(note, { isTop: true, averageViews, averageEngagement }))
  const problemNotes = asArray(factsSnapshot?.problemContent).map(note => snapshotBaselineNote(note, { isTop: false, averageViews, averageEngagement }))
  return {
    conclusion,
    keyData: { summary: keyDataSummary, pills: snapshotPills(metrics) },
    topNotes,
    problemNotes,
    nextActions: [
      { direction: '记录本周期候选方向', description: '保留 TOP 内容和问题内容的标题文本与真实指标，后续使用新内容数据验证。', example: '每次只调整一个文本变量并记录表现' },
      { direction: '补齐材料能力', description: '根据各笔记卡片的材料等级补充正文、封面或 OCR，当前历史快照保持不变。', example: '先处理会直接影响下一步判断的材料缺口' },
      { direction: '逐项验证原因', description: '标题、正文和视觉原因分开验证，缺少对应材料时继续保留为假设。', example: '正文只引用原文，视觉只读取可靠图片' },
    ],
  }
}

function mergeNoteSources(factNotes, baselineNotes) {
  const baselineById = new Map(asArray(baselineNotes).map(note => [normalizeId(note?.id ?? note?.noteId), note]))
  const source = asArray(factNotes).length ? asArray(factNotes) : asArray(baselineNotes)
  const merged = source.map(note => {
    const baseline = baselineById.get(normalizeId(note?.id ?? note?.noteId)) || {}
    return {
      ...baseline,
      ...note,
      tags: asArray(baseline?.tags).length ? baseline.tags : asArray(note?.tags),
      hasContent: baseline?.hasContent ?? note?.hasContent,
      dataAnalysis: baseline?.dataAnalysis,
      contentAnalysis: baseline?.contentAnalysis,
      followUp: baseline?.followUp,
      problemAnalysis: baseline?.problemAnalysis,
      suggestion: baseline?.suggestion,
      rewrite: baseline?.rewrite,
    }
  })
  const usedIds = new Set(merged.map(note => normalizeId(note?.id ?? note?.noteId)).filter(Boolean))
  for (const note of asArray(baselineNotes)) {
    const id = normalizeId(note?.id ?? note?.noteId)
    if (!id || usedIds.has(id)) continue
    merged.push(note)
  }
  return merged
}

function buildLocalSections(report) {
  const topNotes = asArray(report?.topNotes).map(note => mapNote(note))
  const problemNotes = asArray(report?.problemNotes).map(note => mapNote(note))
  const strengths = topNotes.flatMap(note => [note.dataAnalysis, note.contentAnalysis].filter(Boolean).map(text => ({ text, noteId: note.id, title: note.title })))
  const improvements = problemNotes.flatMap(note => [note.problemAnalysis, note.suggestion].filter(Boolean).map(text => ({ text, noteId: note.id, title: note.title })))
  const keyNotes = [...topNotes, ...problemNotes]
  const actions = asArray(report?.nextActions).map((item, index) => ({
    id: `local-action-${index}`,
    title: cleanText(item?.direction) || '下周行动',
    description: cleanText(item?.description),
    example: cleanText(item?.example),
  }))
  return {
    conclusion: cleanText(report?.conclusion),
    keyDataSummary: cleanText(report?.keyData?.summary),
    keyDataPills: asArray(report?.keyData?.pills),
    facts: [],
    topContent: topNotes.length ? { items: topNotes, empty: '', missingCount: topNotes.filter(note => !note.hasContent).length } : emptySection('暂无 TOP 内容数据。'),
    strengths: strengths.length ? { items: strengths, empty: '' } : emptySection('当前材料不足，暂不形成可确认的优势结论。'),
    improvements: improvements.length ? { items: improvements, empty: '' } : emptySection('当前材料不足，暂不形成具体优化判断。'),
    strategyInsights: emptySection('本地版不补充推测性经营判断。'),
    problemContent: problemNotes.length ? { items: problemNotes, empty: '', missingCount: problemNotes.filter(note => !note.hasContent).length } : emptySection('暂无需要关注的问题内容。'),
    keyNotes: keyNotes.length ? { items: keyNotes, empty: '' } : emptySection('当前没有可拆解的重点笔记。'),
    reusableStructures: emptySection('当前材料未形成可确认的复用结构。'),
    opportunities: emptySection('本地版仅呈现事实和保守建议，内容机会留待补充证据后验证。'),
    actions: actions.length ? { items: actions, empty: '' } : emptySection('当前未启用下周行动模块。'),
    limitations: [],
  }
}

function buildAiSections({ report, factsSnapshot, aiTrust, structured, display }) {
  const decision = resolveDecision(aiTrust, structured)
  const facts = asArray(decision?.facts)
  const inferences = asArray(decision?.inferences)
  const verification = asArray(decision?.verificationDirections)
  const baselineReport = report || buildSnapshotBaselineReport({ factsSnapshot, display })
  const baselineSections = buildLocalSections(baselineReport)
  const topSource = mergeNoteSources(factsSnapshot?.topContent, baselineReport?.topNotes)
  const problemSource = mergeNoteSources(factsSnapshot?.problemContent, baselineReport?.problemNotes)
  const topIds = new Set(topSource.map(note => normalizeId(note?.id ?? note?.noteId)).filter(Boolean))
  const problemIds = new Set(problemSource.map(note => normalizeId(note?.id ?? note?.noteId)).filter(Boolean))
  const allClaims = [...facts, ...inferences, ...verification]
  const topNotes = topSource.map(note => mapNote(note, { aiTrust, claims: allClaims }))
  const problemNotes = problemSource.map(note => mapNote(note, { aiTrust, claims: allClaims }))
  const aiStrengths = inferences.filter(claim => hasRelatedNote(claim, topIds)).map(claim => ({ text: claim.text, claim }))
  const aiImprovements = inferences.filter(claim => hasRelatedNote(claim, problemIds)).map(claim => ({ text: claim.text, claim }))
  const strengths = aiStrengths.length ? aiStrengths : baselineSections.strengths.items
  const improvements = aiImprovements.length ? aiImprovements : baselineSections.improvements.items
  const structureItems = [...inferences, ...verification]
    .filter(claim => STRUCTURE_CAPABILITIES.has(claim.capability))
    .map(claim => ({ text: claim.text, claim, status: claim.claimType === 'verification' ? '待验证' : '合理推测' }))
  const strategyItems = inferences
    .filter(claim => !hasRelatedNote(claim, topIds) && !hasRelatedNote(claim, problemIds) && !STRUCTURE_CAPABILITIES.has(claim.capability))
    .map(claim => ({ text: claim.text, claim, status: '合理推测' }))
  const opportunityItems = verification.map(claim => ({
    text: claim.text,
    claim,
    status: OPPORTUNITY_CAPABILITIES.has(claim.capability) ? '选题或内容测试' : '待验证',
  }))
  const actions = asArray(decision?.nextActions).map(actionFromValue)
  const verifiedActions = actions.length ? actions : verification.map((claim, index) => actionFromValue(claim.text, index))
  const prioritizedActions = verifiedActions.length
    ? mergeActions(
        verifiedActions.map((action, index) => ({
          ...action,
          title: `优先动作 ${index + 1}`,
        })),
        baselineSections.actions.items,
      ).slice(0, 3)
    : baselineSections.actions.items
  const keyNoteMap = new Map()
  for (const note of [...topNotes, ...problemNotes]) keyNoteMap.set(note.id || note.title, note)
  return {
    conclusion: combineText(
      combineText(
        firstParagraph(baselineSections.conclusion),
        inferences.map(claim => claim.text),
        'AI策略判断',
      ),
      verification.slice(0, 3).map(claim => claim.text),
      '下周优先验证',
    ),
    keyDataSummary: combineText(baselineSections.keyDataSummary, facts.map(claim => claim.text), 'AI核验补充'),
    keyDataPills: baselineSections.keyDataPills.length ? baselineSections.keyDataPills : snapshotPills(factsSnapshot?.metrics),
    facts,
    topContent: topNotes.length ? { items: topNotes, empty: '' } : emptySection('快照中没有可确认的 TOP 内容事实。'),
    strengths: strengths.length ? { items: strengths, empty: '' } : emptySection('没有与 TOP 内容直接绑定且通过校验的合理推测。'),
    improvements: improvements.length ? { items: improvements, empty: '' } : emptySection('没有与问题内容直接绑定且通过校验的合理推测。'),
    strategyInsights: strategyItems.length ? { items: strategyItems, empty: '' } : emptySection('没有其他通过可信校验的经营推测。'),
    problemContent: problemNotes.length ? { items: problemNotes, empty: '' } : emptySection('快照中没有符合问题内容规则的笔记。'),
    keyNotes: keyNoteMap.size ? { items: [...keyNoteMap.values()], empty: '' } : emptySection('当前没有具备笔记证据绑定的拆解内容。'),
    reusableStructures: structureItems.length ? { items: structureItems, empty: '' } : emptySection('没有通过可信校验的结构线索。'),
    opportunities: opportunityItems.length ? { items: opportunityItems, empty: '' } : emptySection('没有通过可信校验的内容机会或选题方向。'),
    actions: prioritizedActions.length ? { items: prioritizedActions, empty: '' } : emptySection('当前没有可执行的本地行动或通过可信校验的 AI 行动。'),
    limitations: asArray(decision?.limitations),
    aiIncrementCount: facts.length + inferences.length + verification.length,
  }
}

export function buildSingleReportViewModel({
  report = null,
  factsSnapshot = null,
  display = null,
  aiTrust = null,
  structured = null,
  reportMeta = null,
  generationMode = 'local',
} = {}) {
  const isAi = generationMode === 'ai' || Boolean(aiTrust)
  const resolvedDisplay = display || {}
  const overview = resolvedDisplay.overviewMetrics || factsSnapshot?.metrics || {}
  const accountName = cleanText(resolvedDisplay.accountName)
    || cleanText(reportMeta?.accountScope?.accounts?.[0]?.name)
    || cleanText(reportMeta?.title)
    || '未知账号'
  const periodLabel = cleanText(resolvedDisplay.periodLabel) || cleanText(reportMeta?.period?.label) || '周期未记录'
  const sections = isAi
    ? buildAiSections({ report, factsSnapshot, aiTrust, structured, display: resolvedDisplay })
    : buildLocalSections(report)
  const allSource = Array.isArray(report?.allNotes) ? report.allNotes : [...asArray(report?.topNotes || factsSnapshot?.topContent), ...asArray(report?.problemNotes || factsSnapshot?.problemContent)]
  const decision = isAi ? resolveDecision(aiTrust, structured) : null
  const claims = [...asArray(decision?.facts), ...asArray(decision?.inferences), ...asArray(decision?.verificationDirections)]
  const topIds = new Set(sections.topContent.items.map(note => note.id))
  const uniqueNotes = new Map()
  allSource.forEach((note, index) => {
    const mapped = mapNote(note, { aiTrust, claims })
    mapped.id ||= `snapshot-note-${index}`
    mapped.isTop = topIds.has(mapped.id)
    if (!uniqueNotes.has(mapped.id)) uniqueNotes.set(mapped.id, mapped)
  })
  const articles = [...uniqueNotes.values()].sort((a, b) => (a.publishDate || '9999').localeCompare(b.publishDate || '9999'))
  return {
    renderer: 'single-report-workbench-v1',
    mode: isAi ? 'ai' : 'local',
    reportId: cleanText(reportMeta?.reportId),
    title: accountName.endsWith('运营周报') ? accountName : `${accountName} 运营周报`,
    accountName,
    periodLabel,
    generationLabel: isAi ? 'AI 周报' : '本地周报',
    localKept: isAi,
    overview: {
      primary: asArray(overview.primary),
      secondary: asArray(overview.secondary),
    },
    settings: resolvedDisplay.settings || reportMeta?.configuration || {},
    ...sections,
    articles,
    hasCompleteArticleSnapshot: Array.isArray(report?.allNotes),
  }
}

export function buildSingleReportViewModelFromSnapshot(reportMeta) {
  const snapshot = reportMeta?.contentSnapshot || {}
  if (reportMeta?.reportSchemaVersion === 2 && snapshot.viewModel) return snapshot.viewModel
  const isStructuredAiSnapshot = snapshot.renderer === 'single-ai-v1'
  return applySingleReportEdits(buildSingleReportViewModel({
    report: isStructuredAiSnapshot ? snapshot.localReport || null : snapshot.report,
    structured: isStructuredAiSnapshot ? snapshot.report : null,
    factsSnapshot: reportMeta?.factsSnapshot,
    display: snapshot.display,
    aiTrust: snapshot.aiTrust,
    generationMode: reportMeta?.generationMode,
    reportMeta,
  }), snapshot.viewEdits)
}
