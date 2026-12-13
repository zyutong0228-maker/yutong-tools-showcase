const MISSING_VALUES = new Set(['', 'nan', 'null', 'none', 'undefined', '-'])

export const SAMPLE_STATUS = Object.freeze({
  sufficient: 'sufficient',
  limited: 'limited',
  insufficient: 'insufficient',
})

export const AGGREGATED_ENGAGEMENT_LABEL = '加权互动率'

export function getAccountPeriodStatus({ noteCount, views, engagementRate: rate }) {
  const validNoteCount = nullableNumber(noteCount)
  const validViews = nullableNumber(views)
  const validRate = nullableNumber(rate)
  if (validNoteCount === null || validNoteCount <= 0 || validViews === null || validViews <= 0 || validRate === null) {
    return { key: 'inactive', label: '待激活', className: 'status-inactive' }
  }
  if (validRate < 2) return { key: 'low', label: '本期低互动', className: 'status-low' }
  if (validRate < 3) return { key: 'regular', label: '本期常规', className: 'status-normal' }
  return { key: 'high', label: '本期高互动', className: 'status-active' }
}

export function nullableNumber(value) {
  if (value == null) return null
  if (typeof value === 'string' && MISSING_VALUES.has(value.trim().toLowerCase())) return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

function metricValue(record, primaryField, fallbackField) {
  const primary = nullableNumber(record?.[primaryField])
  if (primary !== null) return primary
  return nullableNumber(record?.[fallbackField])
}

export function interactionCount(record) {
  const likes = metricValue(record, 'likes', 'total_likes')
  const saves = metricValue(record, 'saves', 'total_saves')
  const comments = metricValue(record, 'comments', 'total_comments')
  if ([likes, saves, comments].some(value => value === null)) return null
  return likes + saves + comments
}

export function engagementRate(record, decimals = null) {
  const views = metricValue(record, 'views', 'total_views')
  const interactions = interactionCount(record)
  if (views === null || views <= 0 || interactions === null) return null
  const value = interactions / views * 100
  return decimals === null ? value : Number(value.toFixed(decimals))
}

export function aggregateMetrics(records = [], decimals = null) {
  let totalViews = 0
  let totalInteractions = 0
  let sampleSize = 0
  const evidenceNoteIds = []

  for (const record of records) {
    const views = metricValue(record, 'views', 'total_views')
    const interactions = interactionCount(record)
    if (views === null || views <= 0 || interactions === null) continue
    totalViews += views
    totalInteractions += interactions
    sampleSize += 1
    if (record?.id != null) evidenceNoteIds.push(record.id)
  }

  const rate = totalViews > 0 ? totalInteractions / totalViews * 100 : null
  return {
    total_views: totalViews,
    total_interactions: totalInteractions,
    engagement_rate: rate === null || decimals === null ? rate : Number(rate.toFixed(decimals)),
    sample_size: sampleSize,
    evidence_note_ids: evidenceNoteIds,
  }
}

export function noteCoverClickRatePercent(value, decimals = null) {
  const number = nullableNumber(value)
  if (number === null) return null
  const percent = number * 100
  return decimals === null ? percent : Number(percent.toFixed(decimals))
}

export function weeklyCoverClickRatePercent(value, decimals = null) {
  const number = nullableNumber(value)
  if (number === null) return null
  return decimals === null ? number : Number(number.toFixed(decimals))
}

function periodLength(period) {
  if (!period?.start || !period?.end) return null
  const start = new Date(`${period.start}T00:00:00`)
  const end = new Date(`${period.end}T00:00:00`)
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()) || end < start) return null
  return Math.round((end - start) / 86400000) + 1
}

export function buildEvidenceResult({
  ruleId,
  status,
  label,
  metricName,
  metricValue,
  comparisonBasis,
  sampleSize,
  evidenceNoteIds = [],
  reason,
}) {
  const insufficient = status === SAMPLE_STATUS.insufficient
  return {
    rule_id: ruleId,
    status,
    label: insufficient ? '证据不足' : label,
    metric_name: metricName,
    metric_value: insufficient ? null : metricValue,
    comparison_basis: comparisonBasis,
    sample_size: sampleSize,
    evidence_note_ids: insufficient ? [] : evidenceNoteIds.filter(id => id != null),
    reason,
  }
}

export function buildTrendResult({
  current,
  previous,
  metricName,
  currentPeriod,
  previousPeriod,
  sampleStatus = SAMPLE_STATUS.insufficient,
  evidenceNoteIds = [],
}) {
  const currentValue = nullableNumber(current)
  const previousValue = nullableNumber(previous)
  const currentDays = periodLength(currentPeriod)
  const previousDays = periodLength(previousPeriod)
  const comparable = currentValue !== null && previousValue !== null && previousValue !== 0
    && currentDays !== null && currentDays === previousDays
    && sampleStatus === SAMPLE_STATUS.sufficient

  if (!comparable) {
    return {
      ...buildEvidenceResult({
        ruleId: 'trend.equal_period',
        status: SAMPLE_STATUS.insufficient,
        label: '当前周期表现',
        metricName,
        metricValue: null,
        comparisonBasis: '缺少等长上一周期',
        sampleSize: evidenceNoteIds.length,
        evidenceNoteIds,
        reason: '缺少等长上一周期、有效基准或足够样本',
      }),
      label: '当前周期表现',
      change_percent: null,
    }
  }

  const change = (currentValue - previousValue) / previousValue * 100
  const label = change > 0 ? '增长' : change < 0 ? '下降' : '持平'
  return {
    ...buildEvidenceResult({
      ruleId: 'trend.equal_period',
      status: SAMPLE_STATUS.sufficient,
      label,
      metricName,
      metricValue: currentValue,
      comparisonBasis: `${previousPeriod.start} 至 ${previousPeriod.end} 对比 ${currentPeriod.start} 至 ${currentPeriod.end}`,
      sampleSize: evidenceNoteIds.length,
      evidenceNoteIds,
      reason: '两个周期长度一致且指标口径相同',
    }),
    change_percent: Number(change.toFixed(1)),
  }
}

export function rankTopContent(records = [], { metric = 'views', limit = 5 } = {}) {
  return records
    .filter(record => nullableNumber(record?.[metric]) !== null)
    .slice()
    .sort((a, b) => nullableNumber(b?.[metric]) - nullableNumber(a?.[metric]))
    .slice(0, limit)
}

export function classifyContent(records = [], { topLimit = 5, topMetric = 'views' } = {}) {
  const top = rankTopContent(records, { metric: topMetric, limit: topLimit })
  const topEvidenceIds = top.map(item => item?.id).filter(id => id != null)
  const topKeys = new Set(top.map(item => item?.id != null ? `id:${item.id}` : `title:${item?.title || ''}`))
  const validViews = records.map(item => nullableNumber(item?.views)).filter(value => value !== null && value > 0)
  const averageViews = validViews.length > 0 ? validViews.reduce((sum, value) => sum + value, 0) / validViews.length : null
  const problemItems = records.length >= 5 && averageViews !== null
    ? records.filter(item => {
      const key = item?.id != null ? `id:${item.id}` : `title:${item?.title || ''}`
      const views = nullableNumber(item?.views)
      return !topKeys.has(key) && views !== null && views > 0 && views < averageViews * 0.5
    })
    : []
  const problemStatus = problemItems.length > 0 ? SAMPLE_STATUS.limited : SAMPLE_STATUS.insufficient
  const noThresholdReason = '当前缺少经过确认的统一阈值'
  return {
    top,
    top_result: buildEvidenceResult({
      ruleId: `content.top.${topMetric}`,
      status: top.length > 0 ? SAMPLE_STATUS.sufficient : SAMPLE_STATUS.insufficient,
      label: top.length > 0 ? `按${topMetric === 'views' ? '阅读数' : topMetric}排序的 TOP 内容` : '证据不足',
      metricName: topMetric,
      metricValue: top.length > 0 ? nullableNumber(top[0]?.[topMetric]) : null,
      comparisonBasis: '当前选择周期内的同一内容集合',
      sampleSize: records.length,
      evidenceNoteIds: topEvidenceIds,
      reason: 'TOP 仅表示排序结果',
    }),
    high_performance: buildEvidenceResult({
      ruleId: 'content.high_performance',
      status: SAMPLE_STATUS.insufficient,
      label: '当前缺少统一高表现阈值',
      metricName: topMetric,
      metricValue: null,
      comparisonBasis: '当前选择周期',
      sampleSize: records.length,
      reason: noThresholdReason,
    }),
    high_performance_items: [],
    problem: buildEvidenceResult({
      ruleId: 'content.problem',
      status: problemStatus,
      label: problemItems.length > 0 ? '候选问题内容' : '当前缺少可输出的问题内容',
      metricName: 'views',
      metricValue: problemItems.length > 0 ? nullableNumber(problemItems[0]?.views) : null,
      comparisonBasis: '当前选择周期内阅读数低于平均值 50%，且排除 TOP 内容',
      sampleSize: records.length,
      evidenceNoteIds: problemItems.map(item => item?.id),
      reason: records.length < 5 ? '有效样本少于 5 篇，暂不筛选问题内容' : '沿用现有低阅读规则并降级为候选结论',
    }),
    problem_items: problemItems,
    viral: [],
    viral_count: 0,
    viral_status: SAMPLE_STATUS.insufficient,
    viral_reason: '爆款阈值待产品负责人确认，TOP 排名不自动视为爆款',
  }
}

export function patternSampleStatus(sampleSize) {
  if (sampleSize >= 2) {
    return {
      status: SAMPLE_STATUS.sufficient,
      label: '本期可复用模式',
      sample_size: sampleSize,
      reason: '至少有 2 篇有效样本',
    }
  }
  return {
    status: sampleSize > 0 ? SAMPLE_STATUS.limited : SAMPLE_STATUS.insufficient,
    label: sampleSize > 0 ? '候选高表现模式' : '当前证据不足',
    sample_size: sampleSize,
    reason: sampleSize > 0 ? '有效样本少于 2 篇，需要继续验证' : '当前没有有效样本',
  }
}
