import { evaluateMaterialEvidence, parseContentSections } from './materialEvidence.js'

const BODY_TERMS = /正文围绕|正文结构|结构松散|结构清晰|开头弱|痛点铺垫|方法步骤|信息密度|内容承接|正文承接|CTA|cta|卖点|话术|看完即走/
const COVER_TERMS = /封面导致|封面主体|封面颜色|封面排版|视觉风格|视觉冲击|主体不突出|图片吸引力|颜色不好|颜色和排版|对比度|信息过载/

function metric(value) {
  if (value == null || value === '') return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

function blockedDimension(key, materialEvidence) {
  if (key === 'structure') {
    return {
      key,
      label: '待补正文',
      grade: '待补',
      data_points: ['当前材料不支持正文结构判断'],
      content_points: ['正文结构暂不评价'],
      action_points: [materialEvidence.materialLevel === 'M3' ? '完成正文图片 OCR 后再分析' : '补充可靠正文后再分析'],
      examples: [],
    }
  }
  return {
    key,
    label: '待补可靠封面',
    grade: '待补',
    data_points: ['当前缺少可验证的封面角色和来源'],
    content_points: ['封面视觉暂不评价'],
    action_points: ['补充并确认可靠封面后再分析'],
    examples: [],
  }
}

export function gateDiagnosisByMaterial(diagnosis, materialEvidence) {
  const result = structuredClone(diagnosis)
  const allowBody = materialEvidence.allowedCapabilities.bodyStructure
  const allowCover = materialEvidence.allowedCapabilities.coverVisual
  const blockedTerms = value => (!allowBody && BODY_TERMS.test(String(value || ''))) || (!allowCover && COVER_TERMS.test(String(value || '')))
  if (blockedTerms(result.overall?.summary)) {
    result.overall.summary = '当前仅根据标题、指标和已验证材料生成参考诊断'
  }
  result.dimensions = (result.dimensions || []).map(item => {
    if (item.key === 'structure' && !allowBody) return blockedDimension('structure', materialEvidence)
    if (item.key === 'cover' && !allowCover) return blockedDimension('cover', materialEvidence)
    const next = { ...item }
    for (const key of ['data_points', 'content_points', 'action_points', 'examples']) {
      const values = Array.isArray(next[key]) ? next[key].filter(value => !blockedTerms(value)) : []
      next[key] = values
    }
    return next
  })
  return result
}

export function buildMaterialGatedDiagnosis(note, recentStats = {}, options = {}) {
  const materialNote = { ...note, content: options.noteText ?? note?.content ?? '' }
  const materialEvidence = options.materialEvidence || evaluateMaterialEvidence(materialNote, options.sourceEvidence || {})
  const parsed = parseContentSections(materialNote.content)
  const title = String(note?.title || '').trim()
  const views = metric(note?.views)
  const avgViews = metric(recentStats?.avg_views)
  const bodyText = parsed.effectiveBodyText.trim()
  const paragraphs = bodyText ? bodyText.split(/\n\s*\n|\r?\n/).map(item => item.trim()).filter(Boolean).length : 0
  const ctaDetected = /(评论区|留言|私信|关注|收藏|点赞|你会|你家|告诉我)/i.test(bodyText)
  const diagnosisMode = materialEvidence.hasEffectiveBody || materialEvidence.hasReliableCover
    ? '参考诊断'
    : '轻量诊断'
  const topicFacts = []
  if (views !== null) topicFacts.push(`阅读量为 ${views}`)
  if (avgViews !== null) topicFacts.push(`账号近期平均阅读量为 ${avgViews}`)
  if (topicFacts.length === 0) topicFacts.push('阅读量与近期平均阅读量均未导入')
  const titleFacts = title
    ? [`标题共 ${title.length} 字${/\d/.test(title) ? '，包含数字' : ''}${/[?？]/.test(title) ? '，使用问句' : ''}`]
    : ['当前缺少标题文本']

  const diagnosis = {
    diagnosis_mode: diagnosisMode,
    overall: {
      grade: '待验证',
      label: diagnosisMode,
      summary: `材料等级 ${materialEvidence.materialLevel}，本地降级结果仅保留可核对事实与待验证方向`,
    },
    dimensions: [
      {
        key: 'topic', label: '选题', grade: '待验证',
        data_points: topicFacts,
        content_points: [],
        action_points: ['把该方向作为候选假设，用新内容数据验证'],
        examples: [],
      },
      {
        key: 'title', label: '标题', grade: '待验证',
        data_points: titleFacts,
        content_points: [],
        action_points: ['每次只测试一个标题文本变量，并记录新内容数据'],
        examples: [],
      },
      materialEvidence.hasReliableCover ? {
        key: 'cover', label: '封面', grade: '待验证',
        data_points: ['已确认可靠封面材料'],
        content_points: [],
        action_points: ['视觉判断需要结合受治理的图像分析继续验证'],
        examples: [],
      } : blockedDimension('cover', materialEvidence),
      materialEvidence.hasEffectiveBody ? {
        key: 'structure', label: '正文观察', grade: '待验证',
        data_points: [`已读取可靠正文，共 ${bodyText.length} 字，${paragraphs} 个非空段落`],
        content_points: [ctaDetected ? '检测到行动引导文本' : '未检测到明确行动引导文本'],
        action_points: ['正文效果判断需要通过后续内容数据继续验证'],
        examples: [],
      } : blockedDimension('structure', materialEvidence),
    ],
  }
  return { ...gateDiagnosisByMaterial(diagnosis, materialEvidence), materialEvidence }
}
