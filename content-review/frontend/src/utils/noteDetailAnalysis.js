import { evaluateMaterialEvidence, parseContentSections } from './materialEvidence.js'

const PERFORMANCE_TAGS = {
  viral: { key: 'viral', label: '爆款', color: 'blue' },
  top: { key: 'top', label: 'TOP 内容', color: 'blue' },
  problem: { key: 'problem', label: '候选问题内容', color: 'purple' },
}

export function buildPerformanceTags(_note, { isViral = false, isTop = false, isProblem = false } = {}) {
  return [
    isViral ? PERFORMANCE_TAGS.viral : null,
    isTop ? PERFORMANCE_TAGS.top : null,
    isProblem ? PERFORMANCE_TAGS.problem : null,
  ].filter(Boolean)
}

function buildDataJudgement(performanceTags) {
  if (performanceTags.some(item => item.key === 'viral')) {
    return '该笔记来自项目正式爆款规则。材料完整度不会改变这项数据表现判定。'
  }
  if (performanceTags.some(item => item.key === 'top')) {
    return '该笔记按阅读数进入本期 TOP 内容。TOP 仅表示当前范围内的排序结果。'
  }
  if (performanceTags.some(item => item.key === 'problem')) {
    return '该笔记符合项目已有的候选问题内容规则，当前结论仅限数据表现。'
  }
  return '当前展示真实数据指标，未命中项目已确认的内容分类规则。'
}

function buildTitleObservations(title) {
  const text = String(title || '').trim()
  if (!text) return ['当前没有可观察的标题文本。']
  const observations = [`标题文本共 ${Array.from(text).length} 个字符。`]
  if (/[?？]/.test(text)) observations.push('标题文本采用疑问句式。')
  else observations.push('标题文本采用陈述句式。')
  return observations
}

function buildBodyObservations(note, materialEvidence) {
  if (!materialEvidence.hasEffectiveBody) return []
  const bodyText = parseContentSections(note?.content).effectiveBodyText
  const paragraphCount = bodyText.split(/\n\s*\n/).map(item => item.trim()).filter(Boolean).length
  return [
    `已读取可靠正文，共 ${Math.max(paragraphCount, 1)} 个文本段落。`,
    '正文结构、开头、节奏和 CTA 可在当前材料范围内继续观察。',
  ]
}

function buildMaterialLabel(materialEvidence) {
  if (materialEvidence.materialLevel === 'M4') return 'M4，正文、封面和正文图片 OCR 基本完整'
  if (materialEvidence.materialLevel === 'M3') return 'M3，长文图片已获得，OCR 尚未完成'
  if (materialEvidence.materialLevel === 'M2') return 'M2，有可靠正文和可靠封面'
  if (materialEvidence.materialLevel === 'M1') return 'M1，有可靠正文'
  return 'M0，只有标题和数据'
}

export function buildNoteDetailAnalysis(note = {}, { performanceTags = [] } = {}) {
  const materialEvidence = evaluateMaterialEvidence(note)
  const currentAnalysis = ['数据表现', '标题文本']
  const blockedAnalysis = []

  if (materialEvidence.hasEffectiveBody) currentAnalysis.push('正文文本')
  else blockedAnalysis.push('正文结构', 'CTA', '内容节奏', '搜索流量来源', '正文复用结构')

  if (materialEvidence.hasReliableCover) currentAnalysis.push('封面视觉')
  else blockedAnalysis.push('封面视觉')

  const actions = ['标题表达可单独测试，并用新内容数据验证结果。']
  if (!materialEvidence.hasEffectiveBody) actions.push('补充可靠正文后，再分析结构、节奏和 CTA。')
  if (!materialEvidence.hasReliableCover) actions.push('确认图片的封面角色和来源后，再分析封面视觉。')

  return {
    performanceTags,
    dataJudgement: buildDataJudgement(performanceTags),
    materialEvidence,
    materialLabel: buildMaterialLabel(materialEvidence),
    titleObservations: buildTitleObservations(note?.title),
    bodyObservations: buildBodyObservations(note, materialEvidence),
    currentAnalysis,
    blockedAnalysis,
    actions,
  }
}

