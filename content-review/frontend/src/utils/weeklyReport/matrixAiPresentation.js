import { sortSingleArticles } from './singleReportPresentation.js'
import { judgementParagraphs, matrixOverviewJudgement } from './matrixOverviewJudgement.js'

const array = value => Array.isArray(value) ? value : []
const text = value => typeof value === 'string' ? value.trim() : ''
const id = value => value == null ? '' : String(value)
const metric = value => typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null
const unique = values => [...new Set(values.filter(Boolean))]

export function shortMatrixAccountName(value) {
  const name = text(value) || '未知账号'
  const chars = typeof Intl.Segmenter === 'function'
    ? [...new Intl.Segmenter('zh', { granularity: 'grapheme' }).segment(name)].map(item => item.segment)
    : Array.from(name)
  return chars.length > 6 ? chars.slice(0, 6).join('') + '...' : name
}

export function sortMatrixArticles(articles, order = 'default') {
  const dated = [...articles].sort((a, b) => {
    if (Boolean(a.publishDate) !== Boolean(b.publishDate)) return a.publishDate ? -1 : 1
    return (b.publishDate || '').localeCompare(a.publishDate || '')
  })
  return sortSingleArticles(dated, order)
}

export function matrixReaderPage(articles, selectedId, pageSize = 6) {
  return Math.max(0, Math.floor(articles.findIndex(note => note.id === selectedId) / pageSize))
}

export function buildMatrixAiPresentation({ report = {}, trustContext = {}, factsSnapshot = {}, document = {}, aiTrust = {}, isTrustedAi = false }) {
  const trust = Object.fromEntries(['facts', 'inferences', 'verifications', 'limitations'].map(key => [key, array(trustContext[key])]))
  const accounts = Object.values(report.accountTiers || {}).flatMap(array)
    .filter((account, index, all) => all.findIndex(item => id(item.accountId ?? item.id) === id(account.accountId ?? account.id)) === index)
    .map(account => ({ ...account, id: id(account.accountId ?? account.id), name: text(account.name) || '未知账号' }))
    .sort((a, b) => (metric(b.totalViews) ?? -1) - (metric(a.totalViews) ?? -1))
  const names = new Map(accounts.map(account => [account.id, account.name]))
  const claims = [...trust.facts, ...trust.inferences, ...trust.verifications]
  const rawNotes = new Map()
  const remember = value => {
    const key = id(value.id ?? value.noteId)
    if (!key) return
    rawNotes.set(key, { ...rawNotes.get(key), ...value, id: key })
  }
  // Old reports may only have TOP and account representatives. Never consult today's notes.
  accounts.forEach(account => { if (account.topNote) remember({ accountId: account.id, accountName: account.name, ...account.topNote }) })
  array(report.topNotes).forEach(remember)
  array(report.allNotes).forEach(remember)
  array(factsSnapshot.noteSummaries).forEach(remember)
  const articles = [...rawNotes.values()].map(note => {
    const accountId = id(note.accountId ?? note.account_id)
    const matches = claim => array(claim.noteIds).map(id).includes(note.id) && (!claim.accountId || id(claim.accountId) === accountId)
    const related = claims.filter(matches)
    const publishDate = text(note.publishDate ?? note.publish_date)
    return {
      id: note.id, accountId, accountName: names.get(accountId) || text(note.accountName ?? note.account_name) || '未知账号',
      title: text(note.title) || '未保存标题', views: metric(note.views),
      publishDate: /^\d{4}-\d{2}-\d{2}/.test(publishDate) ? publishDate.slice(0, 10) : '',
      facts: related.filter(claim => claim.claimType === 'fact'),
      inferences: related.filter(claim => claim.claimType === 'inference'),
      verifications: related.filter(claim => claim.claimType === 'verification'),
      quotes: unique(related.map(claim => text(claim.evidenceQuote))),
      materialEvidence: note.materialEvidence || null,
    }
  })
  const structured = array(aiTrust?.structured?.nextActions)
  const actions = trust.verifications.map((claim, index) => {
      const owner = names.get(id(claim.accountId)) || claim.accountName
      const detail = structured.find(action => action.action === claim.text && (!owner || !action.targetAccount || action.targetAccount === owner))
      const priority = /^P[0-3]$/.test(detail?.priority) ? detail.priority : ''
      const noteIds = array(claim.noteIds).map(id).filter(noteId => articles.some(note => note.id === noteId && (!claim.accountId || note.accountId === id(claim.accountId))))
      const changed = field => report.serverOwned && Object.hasOwn(report.editedBlocks || {}, `action:local-action-${index}:${field}`)
      const savedAction = array(report.nextActions)[index]
      return { id: claim.claimId || `verification-${index}`, text: changed('description') && savedAction ? text(savedAction.description) : claim.text, accountName: names.get(id(claim.accountId)) || claim.accountName || '矩阵整体', priority,
        title: changed('title') && savedAction ? text(savedAction.direction) : '',
        outcome: changed('example') && savedAction ? text(savedAction.example) : text(detail?.expectedOutcome), noteIds, index,
        edited: Boolean(changed('title') || changed('description') || changed('example')) }
    }).sort((a, b) => (a.priority ? Number(a.priority.slice(1)) : 9) - (b.priority ? Number(b.priority.slice(1)) : 9) || a.index - b.index)
  const edited = Object.hasOwn(report.editedBlocks || {}, 'conclusion')
  const overall = trust.inferences.find(claim => !claim.accountId)
  const overview = matrixOverviewJudgement(accounts, report.coreMetrics?.totalNotes, factsSnapshot.metricCoverage)
  const judgement = edited ? text(report.conclusion) : overall
    ? `${overall.accountId ? `${names.get(id(overall.accountId)) || overall.accountName || '该账号'}：` : ''}${overall.text}`
    : isTrustedAi ? overview.paragraphs.join('\n\n') : '此历史版本没有可用的结构化校验信息，先核对已保存的数据。'
  return {
    accounts, articles: sortMatrixArticles(articles), actions, judgement, metrics: report.coreMetrics || {},
    localActions: isTrustedAi ? array(report.nextActions).filter((action, index) => report.serverOwned ? index >= trust.verifications.length : !trust.verifications.some(claim => [action.description, action.direction].includes(claim.text))) : [],
    judgementKind: edited ? '编辑后的报告文字' : overall ? 'AI 矩阵判断 · 合理推测' : isTrustedAi ? overview.kind : '历史记录',
    judgementParagraphs: judgementParagraphs(judgement), judgementRows: overview.rows,
    judgementBasis: !edited && !overall && isTrustedAi ? overview.basis : '',
    overallClaims: trust.inferences.filter(claim => !claim.accountId && claim !== overall),
    totalNotes: report.coreMetrics?.totalNotes ?? factsSnapshot.materialSummary?.total ?? articles.length,
    analyzedNotes: articles.filter(note => note.inferences.length || note.verifications.length).length,
    completeDirectory: Array.isArray(factsSnapshot.noteSummaries) || Array.isArray(report.allNotes),
    trust, material: factsSnapshot.materialSummary || report.materialSummary || null,
    evidenceCoverage: factsSnapshot.evidenceCoverage || null,
    metricMeaning: text(factsSnapshot.metricMeaning), asOf: text(factsSnapshot.asOf), readAt: text(factsSnapshot.readAt),
    settings: document.display?.settings || {},
  }
}
