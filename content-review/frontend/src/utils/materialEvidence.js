const SECTION_NAMES = [
  '页面描述',
  '话题标签',
  '封面 OCR',
  '正文图片 OCR',
  '采集状态',
  '页面正文',
  '图片 OCR 正文',
]

const PLACEHOLDER_TERMS = [
  '未执行',
  '识别失败',
  'ocr失败',
  'ocr待处理',
  '未识别正文',
  '纯图片笔记，未识别正文',
  '未校对',
]

const TRUSTED_COVER_SOURCES = new Set(['media_container', 'official_metadata', 'user_confirmed_upload'])

const CAPABILITY_KEYS = [
  'dataFacts',
  'titleTextObservation',
  'bodyTheme',
  'bodyStructure',
  'bodyOpening',
  'bodyEnding',
  'bodyCta',
  'coverVisual',
  'imageText',
  'jointContentAnalysis',
  'causalAttribution',
]

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function extractSection(content, name) {
  const boundaries = SECTION_NAMES.filter(item => item !== name).map(item => escapeRegExp(`【${item}】`)).join('|')
  const match = String(content || '').match(new RegExp(`【${escapeRegExp(name)}】\\s*([\\s\\S]*?)(?=\\s*(?:${boundaries})|$)`, 'i'))
  return match ? match[1].trim() : ''
}

function hasSection(content, name) {
  return String(content || '').includes(`【${name}】`)
}

function stripItemPrefix(value) {
  return String(value || '').replace(/^\s*(?:图片|第)\s*\d+\s*(?:张|页)?\s*[：:]\s*/, '').trim()
}

function isPlaceholder(value) {
  const text = stripItemPrefix(value).replace(/^[[【(（\s]+|[\]】)）\s]+$/g, '').toLowerCase()
  if (!text || text === '无') return true
  return PLACEHOLDER_TERMS.some(term => text.includes(term))
}

function isHashtagOnly(value) {
  const text = String(value || '').trim()
  if (!text) return false
  const remaining = text.replace(/[#＃][^\s#＃]+/g, '')
  return remaining.replace(/[\s,，。；;、]/g, '') === ''
}

function hasNaturalText(value) {
  let text = String(value || '').trim()
  if (!text || isPlaceholder(text) || isHashtagOnly(text)) return false
  text = text.replace(/https?:\/\/\S+/g, '').replace(/[#＃][^\s#＃]+/g, '')
  text = text.replace(/[[\]【】*_`|\-=:：\s]/g, '')
  return /[\u4e00-\u9fffA-Za-z0-9]/.test(text)
}

function bodyOcrState(rawValue, collectionStatus) {
  if (!rawValue.trim()) return 'not_started'
  const values = rawValue.split(/\r?\n/).filter(line => line.trim()).map(stripItemPrefix)
  const validCount = values.filter(hasNaturalText).length
  const pendingCount = values.filter(isPlaceholder).length
  const statusText = String(collectionStatus || '').toLowerCase()
  const statusPartial = statusText.includes('部分') || statusText.includes('失败')
  if (validCount > 0 && (pendingCount > 0 || statusPartial)) return 'partial'
  if (validCount > 0) return 'complete'
  return 'not_started'
}

export function parseContentSections(content) {
  const raw = String(content || '')
  const structured = SECTION_NAMES.some(name => raw.includes(`【${name}】`))
  const pageDescription = extractSection(raw, '页面描述') || extractSection(raw, '页面正文')
  const hashtags = extractSection(raw, '话题标签')
  const coverOcr = extractSection(raw, '封面 OCR')
  const bodyOcr = extractSection(raw, '正文图片 OCR') || extractSection(raw, '图片 OCR 正文')
  const collectionStatus = extractSection(raw, '采集状态')
  const legacyText = structured ? '' : raw.trim()

  let pageDescriptionState = 'missing'
  if (hasSection(raw, '页面描述') || hasSection(raw, '页面正文')) {
    if (isHashtagOnly(pageDescription)) pageDescriptionState = 'hashtags_only'
    else if (hasNaturalText(pageDescription)) pageDescriptionState = 'available'
    else pageDescriptionState = 'placeholder'
  }

  const hasBodyOcrSection = hasSection(raw, '正文图片 OCR') || hasSection(raw, '图片 OCR 正文')
  const bodyState = hasBodyOcrSection ? bodyOcrState(bodyOcr, collectionStatus) : 'missing'
  const legacyBody = hasNaturalText(legacyText) ? legacyText : ''
  const pageBody = pageDescriptionState === 'available' ? pageDescription : ''
  const ocrBody = bodyState === 'complete' ? bodyOcr : ''

  return {
    pageDescription,
    hashtags,
    coverOcr,
    bodyOcr,
    collectionStatus,
    legacyText,
    pageDescriptionState,
    bodyOcrState: bodyState,
    effectiveBodyText: [pageBody, ocrBody, legacyBody].filter(Boolean).join('\n\n'),
    hasStructuredSections: structured,
  }
}

function deriveContentType(note, parsed) {
  const declared = String(note?.content_type || '').trim().toLowerCase()
  if (declared.includes('视频') || declared.includes('video')) return 'video'
  if (parsed.pageDescriptionState === 'available' && parsed.bodyOcrState === 'complete') return 'mixed'
  if (parsed.bodyOcrState !== 'missing') return 'image_text'
  if (parsed.pageDescriptionState === 'available') return 'page_text'
  if (parsed.legacyText && parsed.effectiveBodyText) return 'legacy_text'
  if (parsed.hashtags || isHashtagOnly(parsed.legacyText)) return 'tags_only'
  return 'unknown'
}

export function evaluateMaterialEvidence(note = {}, sourceEvidence = {}) {
  if (note.material_source_evidence?.governed === true && note.materialEvidence) return note.materialEvidence
  const effectiveSourceEvidence = Object.keys(sourceEvidence || {}).length > 0
    ? sourceEvidence
    : (note?.material_source_evidence || {})
  const parsed = parseContentSections(note?.content)
  const coverUrls = String(note?.cover_url || '').split('|').map(item => item.trim()).filter(Boolean)
  const bodyImageUrls = Array.isArray(effectiveSourceEvidence.body_image_urls)
    ? effectiveSourceEvidence.body_image_urls.map(item => String(item).trim()).filter(Boolean)
    : []
  const hasReliableCover = coverUrls.length === 1
    && effectiveSourceEvidence.cover_role === 'cover'
    && TRUSTED_COVER_SOURCES.has(effectiveSourceEvidence.cover_source)
    && effectiveSourceEvidence.cover_confirmed === true
  const coverState = hasReliableCover ? 'reliable' : (coverUrls.length > 0 ? 'candidate' : 'missing')
  const imageState = bodyImageUrls.length > 0 ? 'available' : (coverUrls.length > 0 ? 'candidate' : 'missing')
  const hasEffectiveBody = Boolean(parsed.effectiveBodyText)
  const pageAvailable = parsed.pageDescriptionState === 'available'
  const ocrComplete = parsed.bodyOcrState === 'complete'

  let bodySource = 'none'
  if (pageAvailable && ocrComplete) bodySource = 'page_description_and_body_ocr'
  else if (pageAvailable) bodySource = 'page_description'
  else if (ocrComplete) bodySource = 'body_ocr'
  else if (parsed.legacyText && hasEffectiveBody) bodySource = 'legacy_text'

  const ocrPending = ['not_started', 'partial'].includes(parsed.bodyOcrState)
  let materialLevel = 'M0'
  if (hasEffectiveBody && hasReliableCover && ocrComplete && imageState === 'available') materialLevel = 'M4'
  else if (hasEffectiveBody && hasReliableCover) materialLevel = 'M2'
  else if (!hasEffectiveBody && imageState === 'available' && ocrPending) materialLevel = 'M3'
  else if (hasEffectiveBody) materialLevel = 'M1'

  const allowedCapabilities = {
    dataFacts: true,
    titleTextObservation: true,
    bodyTheme: hasEffectiveBody,
    bodyStructure: hasEffectiveBody,
    bodyOpening: hasEffectiveBody,
    bodyEnding: hasEffectiveBody,
    bodyCta: hasEffectiveBody,
    coverVisual: hasReliableCover,
    imageText: ocrComplete,
    jointContentAnalysis: hasEffectiveBody && hasReliableCover,
    causalAttribution: false,
  }
  const blockedCapabilities = CAPABILITY_KEYS.filter(key => !allowedCapabilities[key])
  const missingMaterials = []
  if (!hasEffectiveBody) missingMaterials.push('reliableBody')
  if (!hasReliableCover) missingMaterials.push('reliableCover')
  if (ocrPending) missingMaterials.push('completedBodyOcr')
  if (coverUrls.length > 0 && !hasReliableCover) missingMaterials.push('verifiedCoverRole')

  const warnings = []
  if (coverState === 'candidate') warnings.push('图片存在，但缺少可验证的封面角色、来源或确认状态')
  if (parsed.bodyOcrState === 'not_started') warnings.push('正文图片 OCR 尚未完成')
  else if (parsed.bodyOcrState === 'partial') warnings.push('正文图片 OCR 仅部分完成')
  if (deriveContentType(note, parsed) === 'video') warnings.push('当前材料不能代表完整视频内容')

  return {
    materialLevel,
    contentType: deriveContentType(note, parsed),
    pageDescriptionState: parsed.pageDescriptionState,
    bodyOcrState: parsed.bodyOcrState,
    coverState,
    imageState,
    hasEffectiveBody,
    hasReliableCover,
    bodySource,
    allowedCapabilities,
    blockedCapabilities,
    missingMaterials,
    warnings,
  }
}
