import { getPublishDate } from '../dateRange.js'
import { formatWholeNumber } from '../numberFormat.js'
import { evaluateMaterialEvidence } from '../materialEvidence.js'
import {
  AGGREGATED_ENGAGEMENT_LABEL,
  aggregateMetrics,
  classifyContent,
  engagementRate,
  interactionCount,
  noteCoverClickRatePercent,
} from '../businessRules.js'

export function normalizeCoverClickRate(value) {
  return noteCoverClickRatePercent(value)
}

export function computeCoverClickRate(noteList) {
  const valid = noteList
    .filter(n => (n.views || 0) >= 5 && n.cover_click_rate != null && n.cover_click_rate !== '')
    .map(n => normalizeCoverClickRate(n.cover_click_rate))
    .filter(v => v !== null && v >= 0 && v <= 100)
  if (valid.length === 0) return { value: null, count: 0 }
  const avg = valid.reduce((s, v) => s + v, 0) / valid.length
  return { value: Number(avg.toFixed(1)), count: valid.length }
}

export function getAccountName(accountId, accounts) {
  const account = accounts.find(a => String(a.id) === String(accountId))
  return account?.name || '未知账号'
}

export function getNotesInWindow(noteList, activeWindow) {
  if (!activeWindow) return []
  return noteList.filter(n => {
    const publishDate = getPublishDate(n)
    if (!publishDate) return false
    if (activeWindow.mode === 'custom') {
      if (activeWindow.start && publishDate < activeWindow.start) return false
      if (activeWindow.end && publishDate > activeWindow.end) return false
      return true
    }
    return publishDate >= activeWindow.window.start && publishDate <= activeWindow.window.end
  })
}

export function getActiveAccounts(filteredNotes, accounts) {
  const accountIds = new Set(filteredNotes.map(n => n.account_id).filter(Boolean))
  return Array.from(accountIds).map(id => {
    const idStr = String(id)
    const account = accounts.find(a => String(a.id) === idStr)
    return {
      id,
      name: account?.name || '未知账号',
      accountId: idStr,
    }
  })
}

export function computeAccountMetrics(filteredNotes, account, allFilteredNotes) {
  const accountNotes = filteredNotes.filter(n => String(n.account_id) === String(account.id))
  const noteCount = accountNotes.length
  const totalViews = accountNotes.reduce((s, n) => s + (n.views || 0), 0)
  const aggregate = aggregateMetrics(accountNotes)
  const totalEng = aggregate.total_interactions
  const avgEng = aggregate.engagement_rate
  const avgViews = noteCount > 0 ? totalViews / noteCount : 0
  const topNote = [...accountNotes].sort((a, b) => (b.views || 0) - (a.views || 0))[0]
  const { value: ccr } = computeCoverClickRate(accountNotes)
  const overallAvgViews = allFilteredNotes.length > 0
    ? allFilteredNotes.reduce((s, n) => s + (n.views || 0), 0) / allFilteredNotes.length
    : 0

  return {
    ...account,
    noteCount,
    totalViews,
    totalEng,
    avgEng,
    avgViews,
    topNote,
    ccr,
    engagementScore: avgEng === null ? null : avgEng * Math.log1p(totalViews),
    performanceRatio: overallAvgViews > 0 ? avgViews / overallAvgViews : 1,
  }
}

function classifyAccount(metrics, allMetrics) {
  const comparableMetrics = allMetrics.filter(item => item.avgEng !== null)
  const avgEng = comparableMetrics.reduce((s, m) => s + m.avgEng, 0) / (comparableMetrics.length || 1)
  const avgViews = allMetrics.reduce((s, m) => s + m.avgViews, 0) / (allMetrics.length || 1)
  const { avgEng: eng, avgViews: views, noteCount } = metrics

  if (noteCount === 0 || eng === null) return 'risk'
  const highEng = eng >= avgEng * 1.15
  const highViews = views >= avgViews * 1.15
  const lowEng = eng < avgEng * 0.7
  const lowViews = views < avgViews * 0.7

  if (highEng && highViews) return 'top'
  if (lowEng && lowViews) return 'risk'
  if (lowViews || lowEng) return 'needsImprovement'
  return 'stable'
}

export function buildMatrixReport(filteredNotes, accounts) {
  const activeAccounts = getActiveAccounts(filteredNotes, accounts)
  if (activeAccounts.length === 0) {
    return {
      hasData: false,
      conclusion: '本周期暂无有数据账号，请调整时间范围或先导入数据。',
      coreMetrics: {},
      accountTiers: [],
      topNotes: [],
      contentOpportunities: [],
      nextActions: [],
    }
  }

  const allMetrics = activeAccounts.map(acc => computeAccountMetrics(filteredNotes, acc, filteredNotes))
  allMetrics.forEach(m => {
    m.tier = classifyAccount(m, allMetrics)
  })

  const totalNotes = filteredNotes.length
  const totalViews = filteredNotes.reduce((s, n) => s + (n.views || 0), 0)
  const aggregate = aggregateMetrics(filteredNotes)
  const totalEng = aggregate.total_interactions
  const avgEng = aggregate.engagement_rate
  const { value: ccr } = computeCoverClickRate(filteredNotes)
  const contentClassification = classifyContent(filteredNotes, { topLimit: 5, topMetric: 'views' })

  const topAccounts = allMetrics.filter(m => m.tier === 'top').sort((a, b) => b.engagementScore - a.engagementScore)
  const stableAccounts = allMetrics.filter(m => m.tier === 'stable').sort((a, b) => b.engagementScore - a.engagementScore)
  const needsImprovementAccounts = allMetrics.filter(m => m.tier === 'needsImprovement').sort((a, b) => b.engagementScore - a.engagementScore)
  const riskAccounts = allMetrics.filter(m => m.tier === 'risk').sort((a, b) => b.totalViews - a.totalViews)

  const topNotes = contentClassification.top
    .map(n => ({
      id: n.id,
      accountId: n.account_id ?? null,
      title: n.title || '无标题',
      accountName: getAccountName(n.account_id, accounts),
      views: n.views ?? null,
      likes: n.likes ?? null,
      saves: n.saves ?? null,
      comments: n.comments ?? null,
      interactions: interactionCount(n),
      engagement: engagementRate(n, 1),
      ccr: normalizeCoverClickRate(n.cover_click_rate),
      materialEvidence: evaluateMaterialEvidence(n),
    }))

  const contentOpportunities = topAccounts.slice(0, 3).map(m => ({
    accountName: m.name,
    direction: m.topNote?.title ? `待验证方向：「${m.topNote.title}」为本期阅读领先标题，可用新内容数据小范围验证` : '当前周期表现待继续观察',
    note: m.topNote,
  }))
  const materialStates = filteredNotes.map(note => evaluateMaterialEvidence(note))
  const materialSummary = {
    total: materialStates.length,
    reliableBody: materialStates.filter(item => item.hasEffectiveBody).length,
    reliableCover: materialStates.filter(item => item.hasReliableCover).length,
    pendingOcr: materialStates.filter(item => item.materialLevel === 'M3').length,
  }

  const sortedByViews = [...allMetrics].sort((a, b) => b.totalViews - a.totalViews)
  const hasResourceEvidence = totalViews > 0 && sortedByViews.some(m => m.totalViews > 0)
  const actionByTier = {
    top: '加码测试',
    stable: '保持观察',
    needsImprovement: '优先诊断',
    risk: '优先诊断',
  }
  const resourceAllocation = sortedByViews.map((m, idx) => ({
    rank: idx + 1,
    name: m.name,
    action: hasResourceEvidence ? (actionByTier[m.tier] || '保持观察') : '保持观察',
    reason: `${m.name} 本周发布 ${formatWholeNumber(m.noteCount || 0)} 篇，阅读 ${formatWholeNumber(m.totalViews || 0)}，互动率 ${m.avgEng != null ? `${m.avgEng.toFixed(1)}%` : '暂无数据'}`,
  }))

  let conclusion = ''
  const topCount = topAccounts.length
  const riskCount = riskAccounts.length
  if (topCount > 0 && riskCount === 0) {
    conclusion = `本周矩阵整体表现较好，${topAccounts.map(a => a.name).join('、')} 等账号本期阅读与互动表现靠前。建议继续放大头部账号优势，同时保持内容供给稳定性。`
  } else if (topCount > 0 && riskCount > 0) {
    conclusion = `本周矩阵呈现分化态势，${topAccounts.map(a => a.name).join('、')} 表现亮眼，但部分低活跃账号需要调整发布节奏。建议头部账号加码测试，同时优先诊断尾部账号内容方向。`
  } else if (riskCount > 0) {
    conclusion = '本周矩阵整体活跃度不足，多数账号发布量或阅读表现偏低。建议优先检查发布节奏和内容方向，先稳住基本盘。'
  } else {
    conclusion = '本周矩阵整体表现平稳，各账号数据波动不大。建议保持现有节奏，重点挖掘互动率提升空间。'
  }

  const nextActions = [
    {
      direction: '账号动作建议',
      description: hasResourceEvidence
        ? resourceAllocation.slice(0, 5).map(r => `${r.name}：${r.action}，${r.reason}`).join('；')
        : '当前证据不足，保持观察。',
      example: hasResourceEvidence ? '按真实阅读、发布量和互动率判断下周动作' : '先补充有效阅读数据',
    },
    {
      direction: '重点优化方向',
      description: needsImprovementAccounts.length > 0
        ? `${needsImprovementAccounts.map(a => a.name).join('、')} 互动率或阅读量低于当前矩阵均值。标题和指标只形成待验证方向，补充正文与可靠封面后再检查内容原因。`
        : '当前指标可继续观察。内容方向只作为待验证候选，不推断正文和视觉原因。',
      example: '一次只验证一个标题或内容变量',
    },
    {
      direction: '需要复盘的账号',
      description: riskAccounts.length > 0
        ? `${riskAccounts.map(a => a.name).join('、')} 当前周期数据偏低，需单独核对指标和材料覆盖。`
        : '本周无明显风险账号，保持监测即可。',
      example: `可靠正文 ${materialSummary.reliableBody}/${materialSummary.total}，可靠封面 ${materialSummary.reliableCover}/${materialSummary.total}`,
    },
  ]

  return {
    hasData: true,
    conclusion,
    coreMetrics: {
      accountCount: activeAccounts.length,
      totalNotes,
      totalViews,
      totalEng,
      avgEng: avgEng === null ? null : Number(avgEng.toFixed(1)),
      ccr,
      topNotesCount: topNotes.length,
    },
    accountTiers: {
      top: topAccounts,
      stable: stableAccounts,
      needsImprovement: needsImprovementAccounts,
      risk: riskAccounts,
    },
    topNotes,
    contentClassification,
    contentOpportunities,
    nextActions,
    resourceAllocation,
    materialSummary,
  }
}

export function buildMatrixMarkdown(report, periodLabel) {
  if (!report.hasData) {
    return `# 矩阵运营周报\n\n周期：${periodLabel}\n\n${report.conclusion}\n`
  }
  const m = report.coreMetrics
  let md = `# 矩阵运营周报\n\n周期：${periodLabel}\n\n## 整体诊断\n\n${report.conclusion}\n\n## 核心指标\n\n`
  md += `- 有数据账号：${m.accountCount} 个\n`
  md += `- 总发布数：${m.totalNotes} 篇\n`
  md += `- 总阅读：${formatWholeNumber(m.totalViews)}\n`
  md += `- 总互动：${formatWholeNumber(m.totalEng)}\n`
  md += `- ${AGGREGATED_ENGAGEMENT_LABEL}：${m.avgEng == null ? '暂无数据' : `${m.avgEng}%`}\n`
  md += `- TOP 内容数：${m.topNotesCount} 篇\n\n`

  md += '## 账号表现分层\n\n'
  if (report.accountTiers.top.length > 0) {
    md += `### 头部账号\n\n${report.accountTiers.top.map(a => `- ${a.name}：阅读 ${formatWholeNumber(a.totalViews)}，互动率 ${a.avgEng == null ? '暂无数据' : `${a.avgEng.toFixed(1)}%`}`).join('\n')}\n\n`
  }
  if (report.accountTiers.needsImprovement.length > 0) {
    md += `### 待提升账号\n\n${report.accountTiers.needsImprovement.map(a => `- ${a.name}：阅读 ${formatWholeNumber(a.totalViews)}，互动率 ${a.avgEng == null ? '暂无数据' : `${a.avgEng.toFixed(1)}%`}`).join('\n')}\n\n`
  }

  md += '## 下周动作\n\n'
  report.nextActions.forEach(a => {
    md += `**${a.direction}**\n\n${a.description}\n\n`
  })
  return md.trim() + '\n'
}

export function buildMatrixPlainText(report, periodLabel) {
  if (!report.hasData) {
    return `矩阵运营周报\n${periodLabel}\n${report.conclusion}`
  }
  const m = report.coreMetrics
  let text = `矩阵运营周报｜${periodLabel}\n\n`
  text += `有数据账号 ${m.accountCount} 个，总发布 ${m.totalNotes} 篇\n`
  text += `总阅读 ${formatWholeNumber(m.totalViews)}，总互动 ${formatWholeNumber(m.totalEng)}，${AGGREGATED_ENGAGEMENT_LABEL} ${m.avgEng == null ? '暂无数据' : `${m.avgEng}%`}\n\n`
  text += `整体判断：${report.conclusion}\n\n`
  text += '下周重点：\n'
  report.nextActions.forEach(a => {
    text += `• ${a.direction}：${a.description}\n`
  })
  return text.trim()
}

// 兼容旧命名：避免外部旧引用断掉
export const buildMatrixWechatText = buildMatrixPlainText
