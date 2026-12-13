const DIM_CONFIG = [
  { key: 'topic', label: '选题', color: '#006aff' },
  { key: 'title', label: '标题', color: '#2fb344' },
  { key: 'cover', label: '封面', color: '#f59f00' },
  { key: 'structure', label: '正文结构', color: '#6610f2' },
]

const LOADING_STEPS = ['读取笔记数据', '判断选题方向', '评估标题封面', '生成修改建议']
const AI_TRUST_RULES_VERSION = 'p28f-v1'
const RAW_JSON_KEYS = [
  'overall',
  'dimensions',
  'data_points',
  'content_points',
  'action_points',
  'examples',
  'title_rewrites',
  'data_snapshot',
  'ai_meta',
  'fallback_used',
  'grade',
  'label',
  'summary',
  'key',
]

function normalizeGrade(grade) {
  if (!grade) return '-'
  const text = String(grade).trim()
  if (text.includes('待补')) return '待补'
  if (text.includes('待验证')) return '待验证'
  const match = text.match(/[SABCD]/i)
  if (match) return match[0].toUpperCase()
  return text.slice(0, 2) || '-'
}

function getDisplayGrade(grade) {
  const normalized = normalizeGrade(grade)
  return normalized === '待补' ? '暂不评' : normalized
}

function getGradeClass(grade) {
  const normalized = normalizeGrade(grade)
  if (normalized === '-') return '-'
  return normalized.toLowerCase().replace(/[^a-z0-9\u4e00-\u9fa5]/g, '')
}

function getOverallVerdict(overall) {
  const g = normalizeGrade(overall.grade)
  if (['S', 'A'].includes(g)) return '\u8868\u73b0\u826f\u597d'
  if (g === 'B') return '\u53ef\u4f18\u5316'
  if (['C', 'D'].includes(g)) return '\u5f85\u590d\u76d8'
  return ''
}

function getDiagnosisModeOverview(mode) {
  const text = String(mode || '').trim()
  if (text === '参考诊断') {
    return {
      label: '参考诊断 · 依据有限',
    }
  }
  if (text === '轻量诊断') {
    return {
      label: '轻量诊断 · 仅基于标题和数据',
    }
  }
  if (text === '不建议强诊断') {
    return {
      label: '不建议强诊断 · 关键资料不足',
    }
  }
  if (text === '完整诊断') return { label: '完整诊断 · 仍受证据边界约束' }
  return null
}

function cleanMarkdown(text) {
  if (!text) return ''
  if (isRawJsonLeak(text)) return ''
  return String(text)
    .replace(/```[\s\S]*?```/g, '')
    .replace(/\*\*/g, '')
    .replace(/#{1,6}\s?/g, '')
    .replace(/^[-*•·]\s?/gm, '')
    .replace(/^>\s?/gm, '')
    .replace(/^\d+\.\s?/gm, '')
    .replace(/[\u{1F300}-\u{1F9FF}]/gu, '')
    .replace(/[\u{2600}-\u{26FF}]/gu, '')
    .replace(/[\u{2700}-\u{27BF}]/gu, '')
    .replace(/[`{}[\]]/g, '')
    .replace(/\s+\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

function shouldDropDisplayPoint(text) {
  if (!text || typeof text !== 'string') return true
  const t = text.trim()
  if (!t) return true
  if (/^(数据体检|优势|不足|优化方向|数据判断|内容判断|后续动作|示例)$/.test(t)) return true
  if (/^(账号|阅读|近\s*\d+\s*周均值)[：:\s]/.test(t)) return true
  if (/标题吸引力或封面点击率/.test(t)) return true
  return false
}

function cleanDisplayPoint(text) {
  const cleaned = cleanMarkdown(text)
    .replace(/^(标题|封面|开头|结尾|选题|正文|内容|建议)[：:]\s*/, '')
    .trim()
  return shouldDropDisplayPoint(cleaned) ? '' : cleaned
}

function isRawJsonLeak(text) {
  if (!text || typeof text !== 'string') return false
  const t = text.trim()
  if (!t) return false
  const rawKeyPattern = RAW_JSON_KEYS.join('|')
  const keyWithColon = new RegExp(`["']?(${rawKeyPattern})["']?\\s*:`, 'i')
  const keyInQuotes = new RegExp(`["'](${rawKeyPattern})["']`, 'i')
  if ((t.startsWith('{') || t.startsWith('[')) && (keyWithColon.test(t) || keyInQuotes.test(t))) return true
  if (keyWithColon.test(t)) return true
  if (/^["']?(overall|dimensions|data_points|content_points|action_points|examples|title_rewrites)["']?$/i.test(t)) return true
  if (/^[\s{}[\]",':]+$/.test(t)) return true
  return false
}

function sanitizePoints(points) {
  if (!Array.isArray(points)) return []
  return points
    .filter(p => p && typeof p === 'string' && !isRawJsonLeak(p))
    .map(cleanDisplayPoint)
    .filter(p => p.length > 0 && !isRawJsonLeak(p) && !/```|###|\*\*/.test(p))
}

function emptyDiagnosis() {
  return {
    diagnosis_mode: '',
    overall: { grade: '-', label: '未分析', summary: '' },
    limitations: [],
    dimensions: DIM_CONFIG.map(d => ({
      key: d.key,
      label: d.label,
      grade: '-',
      data_points: [],
      content_points: [],
      action_points: [],
      examples: [],
    })),
  }
}

function normalizeStructured(raw) {
  if (!raw || typeof raw !== 'object') return null
  const dims = []
  for (const cfg of DIM_CONFIG) {
    const dim = (raw.dimensions || []).find(d => d.key === cfg.key)
    if (dim) {
      dims.push({
        key: cfg.key,
        label: cfg.label,
        grade: normalizeGrade(dim.grade),
        data_points: sanitizePoints(dim.data_points),
        content_points: sanitizePoints(dim.content_points),
        action_points: sanitizePoints(dim.action_points),
        examples: sanitizePoints(dim.examples),
      })
    } else {
      dims.push({
        key: cfg.key,
        label: cfg.label,
        grade: '-',
        data_points: [],
        content_points: [],
        action_points: [],
        examples: [],
      })
    }
  }
  return {
    diagnosis_mode: cleanMarkdown(raw.diagnosis_mode) || '',
    overall: {
      grade: normalizeGrade(raw.overall?.grade),
      label: cleanMarkdown(raw.overall?.label) || '未分析',
      summary: cleanMarkdown(raw.overall?.summary) || '',
    },
    limitations: Array.isArray(raw.limitations)
      ? raw.limitations
        .filter(item => typeof item === 'string' && item.trim())
        .map(item => cleanMarkdown(item))
        .filter(Boolean)
      : [],
    dimensions: dims,
    title_rewrites: sanitizeTitleRewrites(raw.title_rewrites),
  }
}

function parseAnalysisResult(result) {
  const structured = result?.structured
  const trusted = result?.ok === true
    && structured
    && typeof structured === 'object'
    && structured.trustRulesVersion === AI_TRUST_RULES_VERSION
    && result.ai_meta?.trustRulesVersion === AI_TRUST_RULES_VERSION
  return trusted ? normalizeStructured(structured) : null
}

function truncateTitle(text, maxChars = 20) {
  if (!text) return ''
  text = cleanMarkdown(String(text))
    .replace(/[「」《》“”"']/g, '')
    .replace(/\s+/g, '')
    .replace(/[，,。！？!?；;：:、]+$/g, '')
    .trim()
  if (text.length === 0) return ''

  return Array.from(text).slice(0, maxChars).join('').trim()
}

function sanitizeTitleRewrite(text) {
  if (!text || typeof text !== 'string') return ''
  if (isRawJsonLeak(text)) return ''
  const cleaned = truncateTitle(text, 20)
  if (!cleaned || cleaned.length < 3) return ''
  if (isRawJsonLeak(cleaned)) return ''
  if (!/[A-Za-z\u4e00-\u9fa5]/.test(cleaned)) return ''
  if (/^(overall|dimensions|data_points|content_points|action_points|examples|title_rewrites)$/i.test(cleaned)) return ''
  if (/[{}[\]`]|```|###|\*\*/.test(cleaned)) return ''
  return cleaned
}

function sanitizeTitleRewrites(items) {
  if (!Array.isArray(items)) return []
  const seen = new Set()
  const result = []
  for (const item of items) {
    const title = sanitizeTitleRewrite(item)
    if (!title || seen.has(title)) continue
    seen.add(title)
    result.push(title)
    if (result.length >= 5) break
  }
  return result
}

function getDiagnosisConfirmationFacts(preview) {
  const material = preview?.materialSummary
  if (!material) return []
  return [
    ['可靠正文', `${material.reliableBody}/${material.total}`],
    ['可靠封面', `${material.reliableCover}/${material.total}`],
    ['AI 最多读取', `${preview.aiMaxNotes ?? material.total} 篇逐篇材料`],
  ]
}

function getDiagnosisConfirmationDetail(preview) {
  if (!preview) return ''
  return `${preview.limited ? '仅分析已具备证据的部分，缺失材料不作结论。建议先补材料或使用本地版。' : '按已确认材料分析。'}事实统计使用完整集合。调用可能产生费用；输出未通过校验时仍可能计费。`
}

export { DIM_CONFIG, LOADING_STEPS, normalizeGrade, getDisplayGrade, getGradeClass, getOverallVerdict, getDiagnosisModeOverview, getDiagnosisConfirmationFacts, getDiagnosisConfirmationDetail, cleanMarkdown, cleanDisplayPoint, isRawJsonLeak, emptyDiagnosis, parseAnalysisResult, sanitizeTitleRewrites }
