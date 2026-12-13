import { engagementRate } from '../businessRules.js'
import { evaluateMaterialEvidence, parseContentSections } from '../materialEvidence.js'

function metric(value) {
  return value == null || value === '' ? '暂无数据' : Number(value)
}

function titleObservation(title) {
  const text = String(title || '').trim()
  const features = [`标题共 ${text.length} 字`]
  if (/\d/.test(text)) features.push('包含数字')
  if (/[?？]/.test(text)) features.push('使用问句')
  if (!text) features.push('缺少标题文本')
  return features.join('，')
}

function bodyObservation(note, materialEvidence) {
  if (!materialEvidence.hasEffectiveBody) return ''
  const parsed = parseContentSections(note.content)
  const text = parsed.effectiveBodyText.trim()
  const paragraphCount = text.split(/\n\s*\n|\r?\n/).map(item => item.trim()).filter(Boolean).length
  const ctaDetected = /(评论区|留言|私信|关注|收藏|点赞|你会|你家|告诉我)/i.test(text)
  return `正文观察：已读取可靠正文，共 ${text.length} 字，${paragraphCount} 个非空段落；${ctaDetected ? '检测到行动引导文本' : '未检测到明确行动引导文本'}。`
}

function materialBoundary(materialEvidence) {
  const gaps = []
  if (!materialEvidence.hasEffectiveBody) gaps.push('可靠正文')
  if (!materialEvidence.hasReliableCover) gaps.push('可靠封面')
  if (materialEvidence.materialLevel === 'M3') gaps.push('完整正文图片 OCR')
  if (gaps.length > 0) return `材料不足：当前缺少${gaps.join('、')}。`
  if (materialEvidence.materialLevel === 'M4') {
    return '材料状态：正文、可靠封面和正文图片 OCR 证据完整。'
  }
  return '材料状态：可靠正文和可靠封面证据已确认。'
}

export function buildLocalNoteAnalysis(note, {
  averageViews = 0,
  averageEngagement = null,
  isTop = false,
  isCandidate = true,
  sourceEvidence = {},
} = {}) {
  const materialEvidence = evaluateMaterialEvidence(note, sourceEvidence)
  const views = metric(note.views)
  const likes = metric(note.likes)
  const saves = metric(note.saves)
  const comments = metric(note.comments)
  const engagement = engagementRate(note, 1)
  const rankFact = isTop ? '本篇按阅读数进入当前周期 TOP 内容。' : isCandidate ? '本篇进入当前周期候选问题内容集合。' : '本篇属于当前周期内容。'
  const dataAnalysis = `已证实事实：阅读 ${views}，点赞 ${likes}，收藏 ${saves}，评论 ${comments}，互动率 ${engagement == null ? '暂无数据' : `${engagement.toFixed(1)}%`}。${averageViews > 0 && typeof views === 'number' ? `账号平均阅读 ${Math.round(averageViews)}。` : ''}${averageEngagement != null ? `账号加权互动率 ${Number(averageEngagement).toFixed(1)}%。` : ''}`
  const bodyLine = bodyObservation(note, materialEvidence)
  const visualLine = materialEvidence.hasReliableCover
    ? '封面材料：已确认可靠封面材料；本地规则未读取图片像素，因此不生成颜色、排版和主体结论。'
    : '封面材料：缺少可靠封面，视觉结论保持关闭。'
  let contentAnalysis = `已证实事实：${rankFact}${titleObservation(note.title)}。${materialBoundary(materialEvidence)}`
  if (materialEvidence.materialLevel === 'M3') {
    contentAnalysis += ' OCR 状态：正文图片已经获得，OCR 尚未完整完成，正文结构保持关闭。'
  } else if (bodyLine) {
    contentAnalysis += ` ${bodyLine}`
  }
  contentAnalysis += ` ${visualLine} 待验证假设：标题文本方向可以作为后续测试候选，需通过新内容数据验证。`

  const followUp = materialEvidence.materialLevel === 'M3'
    ? '待验证方向：先完成正文图片 OCR，再基于完整材料生成新分析。'
    : `待验证方向：保留标题文本候选，${materialEvidence.hasEffectiveBody ? '基于原文逐项核对主题、段落和行动引导' : '补充可靠正文'}，${materialEvidence.hasReliableCover ? '另行读取图片像素后检查视觉' : '补充并确认可靠封面'}。`
  const problemAnalysis = `已证实事实：${rankFact}${dataAnalysis.replace(/^已证实事实：/, '')} ${materialBoundary(materialEvidence)} 待验证假设：当前指标差异可能对应多个原因，标题、正文和视觉原因均需独立验证。`
  const suggestion = `待验证方向：先记录标题文本特征和指标差异；${materialEvidence.hasEffectiveBody ? '正文观察只引用已读取原文' : '补充可靠正文后再检查内容维度'}；${materialEvidence.hasReliableCover ? '视觉观察需要实际读取图片像素' : '补充可靠封面证据后再检查视觉维度'}。`
  const rewrite = `标题候选：围绕《${String(note.title || '当前标题')}》保留原主题，只测试一个可识别的文本变量，并用新内容数据验证。`

  return {
    materialEvidence,
    tags: [...(isTop ? ['TOP 内容'] : isCandidate ? ['候选问题内容'] : []), `材料 ${materialEvidence.materialLevel}`],
    dataAnalysis,
    contentAnalysis,
    followUp,
    problemAnalysis,
    suggestion,
    rewrite,
  }
}
