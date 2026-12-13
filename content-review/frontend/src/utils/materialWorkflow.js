import { evaluateMaterialEvidence, parseContentSections } from './materialEvidence.js'

export const MATERIAL_MODES = Object.freeze([
  { key: 'manual', label: '手动补正文' },
  { key: 'structured', label: '导入文本文件' },
  { key: 'ocr', label: '正文图片 OCR' },
])

const MATERIAL_LEVEL_DESCRIPTIONS = Object.freeze({
  M0: '仅有标题和数据',
  M1: '已有可靠正文',
  M2: '已有正文和可靠封面',
  M3: '已有正文图片，文字待识别',
  M4: '正文、封面和图片文字较完整',
})

const ANALYSIS_GROUPS = Object.freeze([
  { label: '数据表现', keys: ['dataFacts'] },
  { label: '标题内容', keys: ['titleTextObservation'] },
  { label: '正文主题', keys: ['bodyTheme'] },
  { label: '正文结构与节奏', keys: ['bodyStructure', 'bodyOpening', 'bodyEnding'] },
  { label: '行动引导', keys: ['bodyCta'] },
  { label: '封面画面', keys: ['coverVisual'] },
  { label: '图片文字', keys: ['imageText'] },
  { label: '图文整体', keys: ['jointContentAnalysis'] },
])

export function createMaterialOperationState(mode = 'manual') {
  return {
    accountId: null,
    noteId: null,
    mode,
    manualBody: '',
    structuredFile: null,
    coverFile: null,
    bodyImages: [],
    ocrOwnershipConfirmed: false,
    preview: null,
    confirmOpen: false,
    receipt: null,
    error: '',
    busy: '',
  }
}

function clearedOperation(mode) {
  return createMaterialOperationState(mode || 'manual')
}

export function resetForAccountChange(current, accountId) {
  return {
    ...clearedOperation(current?.mode),
    accountId: accountId == null ? null : Number(accountId),
    noteId: null,
  }
}

export function resetForNoteChange(current, accountId, noteId) {
  return {
    ...clearedOperation(current?.mode),
    accountId: accountId == null ? null : Number(accountId),
    noteId: noteId == null ? null : Number(noteId),
  }
}

export function canStartMaterialPreview(state) {
  if (!state?.accountId || !state?.noteId || state?.busy) return false
  if (state.mode === 'manual') return Boolean(String(state.manualBody || '').trim())
  if (state.mode === 'structured') return Boolean(state.structuredFile)
  if (state.mode === 'ocr') {
    return Boolean(state.ocrOwnershipConfirmed && state.bodyImages?.length)
  }
  return false
}

export function canConfirmMaterialPreview(state) {
  return Boolean(state?.preview?.confirmable && !state?.busy)
}

export function focusMaterialNotePicker(element) {
  if (!element) return false
  element.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
  element.focus?.({ preventScroll: true })
  return true
}

export function formatMaterialPublishTime(publishAt, publishDate) {
  const timestampMatch = String(publishAt || '').trim().match(/^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})/)
  if (timestampMatch) return `${timestampMatch[1]} ${timestampMatch[2]}`

  const dateMatch = String(publishDate || '').trim().match(/^(\d{4}-\d{2}-\d{2})/)
  return dateMatch?.[1] || '未记录具体时间'
}

export function materialLevelLabel(level) {
  const normalized = String(level || '').trim().toUpperCase()
  const description = MATERIAL_LEVEL_DESCRIPTIONS[normalized]
  return description ? `${normalized} · ${description}` : '材料状态待确认'
}

export function reorderBodyImages(images, index, movement) {
  const list = Array.isArray(images) ? images : []
  const targetIndex = index + movement
  if (index < 0 || index >= list.length || targetIndex < 0 || targetIndex >= list.length) return list
  const next = [...list]
  const [item] = next.splice(index, 1)
  next.splice(targetIndex, 0, item)
  return next
}

export function materialStatusLabel(dimension, value) {
  const labels = {
    pageDescriptionState: {
      available: '已有可靠正文',
      missing: '暂无可靠正文',
      placeholder: '正文内容待补充',
      hashtags_only: '只有标签',
      unknown: '未知',
    },
    coverState: {
      reliable: '已有可靠封面',
      candidate: '只有封面候选',
      missing: '暂无封面',
      unknown: '未知',
    },
    bodyOcrState: {
      missing: '图片文字尚未识别',
      not_started: '图片文字尚未识别',
      partial: '部分图片文字已识别',
      complete: '图片文字已基本识别',
      unknown: '未知',
    },
    imageState: {
      missing: '暂无图片',
      candidate: '已有图片，文字尚未识别',
      available: '已有图片',
      unknown: '未知',
    },
  }
  return labels[dimension]?.[value] || '未知'
}

export function materialGapLabel(value) {
  const labels = {
    reliableBody: '可靠正文',
    reliableCover: '封面待补充',
    completedBodyOcr: '已识别的图片文字',
    verifiedCoverRole: '明确的封面图片',
  }
  return labels[value] || value
}

export function materialContentSummary(content, providedEvidence = null) {
  const raw = String(content || '')
  const parsed = parseContentSections(raw)
  const evidence = providedEvidence || evaluateMaterialEvidence({ content: raw })
  const summary = [{
    label: '当前正文',
    value: evidence.hasEffectiveBody ? '已有可靠正文' : '暂无可靠正文',
  }]
  const hashtags = parsed.hashtags
    || (evidence.contentType === 'tags_only' ? parsed.legacyText : '')
  const hasHashtagSection = raw.includes('【话题标签】')
  const hasCoverOcrSection = raw.includes('【封面 OCR】')
  const hasBodyOcrSection = raw.includes('【正文图片 OCR】') || raw.includes('【图片 OCR 正文】')

  if (hashtags || hasHashtagSection) {
    summary.push({ label: '话题标签', value: hashtags || '暂无' })
  }

  if (hasCoverOcrSection || evidence.coverState !== 'missing') {
    const coverTextRecognized = Boolean(
      parsed.coverOcr
      && evaluateMaterialEvidence({ content: parsed.coverOcr }).hasEffectiveBody,
    )
    summary.push({
      label: '封面文字',
      value: coverTextRecognized ? '已识别' : '尚未识别',
    })
  }

  if (hasBodyOcrSection || evidence.imageState === 'available') {
    const bodyOcrLabels = {
      complete: '已基本识别',
      partial: '部分识别',
      not_started: '尚未识别',
      missing: evidence.imageState === 'available' ? '尚未识别' : '暂无正文图片',
    }
    summary.push({
      label: '正文图片文字',
      value: bodyOcrLabels[parsed.bodyOcrState] || '尚未识别',
    })
  }

  return summary
}

export function materialAnalysisSummary(allowedCapabilities = {}) {
  const current = []
  const afterSupplement = []
  ANALYSIS_GROUPS.forEach(group => {
    const available = group.keys.every(key => Boolean(allowedCapabilities[key]))
    ;(available ? current : afterSupplement).push(group.label)
  })
  return { current, afterSupplement }
}

export function materialPreviewMessage(value) {
  const raw = String(value || '').trim()
  if (!raw) return ''
  if (/account ID 和内部 note ID|精确目标|具体笔记 ID/.test(raw)) return '将补充到这篇已有笔记'
  if (/目标身份|匹配已有笔记/.test(raw)) return '标题、日期或对应笔记需要人工核对'
  if (/P28B 契约|文件分区或字段格式/.test(raw)) return '文件内容或格式需要检查'
  if (/图片地址.*封面字段/.test(raw)) return '图片链接不会在本次补充中保存'
  if (/(schema|服务端对象|SHA-?256|session|contract|internal note ID|database error|validation exception|证据对象)/i.test(raw)) {
    return '请核对这项材料后再继续'
  }
  return raw
}

export function materialUserErrorMessage(error) {
  const raw = [
    error?.technicalMessage,
    error?.userMessage,
    error?.message,
  ].filter(Boolean).join(' ')
  if (/预览.*(?:不存在|过期|失效)|会话.*(?:不存在|过期|失效)/i.test(raw)) {
    return '预览已失效，请重新生成预览'
  }
  if (/绑定的账号或笔记.*不一致|account.*note.*mismatch|当前笔记已经切换/i.test(raw)) {
    return '当前笔记已经切换，请重新选择材料'
  }
  if (/摘要.*(?:校验|不一致|失败)|preview_digest|SHA-?256|文件内容与预览/i.test(raw)) {
    return '文件内容与预览不一致，请重新上传'
  }
  if (/目标材料已变化|当前正文已变化|该笔记已发生变化|当前材料版本/i.test(raw)) {
    return '该笔记已发生变化，请重新核对后再保存'
  }
  if (Number(error?.status) === 429 || /待确认的预览较多|容量上限/i.test(raw)) {
    return '当前待确认的预览较多，请稍后再试'
  }
  if (/(schema|服务端对象|session|contract|internal note ID mismatch|database error|validation exception|数据库错误|异常堆栈)/i.test(raw)) {
    return '保存失败，原有内容没有被修改'
  }
  const technical = String(error?.technicalMessage || '').trim()
  if (technical && !/(schema|服务端|对象|SHA-?256|session|contract|internal|database|exception)/i.test(technical)) {
    return technical
  }
  return error?.userMessage || '保存失败，原有内容没有被修改'
}
