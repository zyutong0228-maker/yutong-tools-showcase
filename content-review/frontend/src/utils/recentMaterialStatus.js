import { evaluateMaterialEvidence, parseContentSections } from './materialEvidence.js'

const hasOwn = (value, key) => Object.prototype.hasOwnProperty.call(value || {}, key)

function bodyStatus(note, evidence, parsed) {
  if (!hasOwn(note, 'content')) return { key: 'unknown', label: '状态未知', tone: 'gray' }
  if (evidence.hasEffectiveBody) return { key: 'reliable', label: '有可靠正文', tone: 'green' }
  if (['not_started', 'partial'].includes(parsed.bodyOcrState) && parsed.bodyOcrState !== 'missing') {
    return { key: 'ocr_pending', label: 'OCR 未完成', tone: 'orange' }
  }
  if (evidence.contentType === 'tags_only') return { key: 'tags_only', label: '只有标签', tone: 'orange' }
  if (parsed.collectionStatus && !parsed.pageDescription && !parsed.bodyOcr) {
    return { key: 'collection_only', label: '只有采集状态', tone: 'orange' }
  }
  if (String(note.content || '').trim()) return { key: 'placeholder', label: '只有占位内容', tone: 'orange' }
  return { key: 'missing', label: '无可靠正文', tone: 'gray' }
}

function coverStatus(note, evidence) {
  if (!hasOwn(note, 'cover_url')) return { key: 'unknown', label: '状态未知', tone: 'gray' }
  if (evidence.hasReliableCover) return { key: 'reliable', label: '有可靠封面', tone: 'green' }
  if (evidence.coverState === 'candidate') return { key: 'candidate', label: '只有封面候选', tone: 'orange' }
  return { key: 'missing', label: '无封面', tone: 'gray' }
}

export function buildRecentMaterialStatus(note = {}) {
  const evidence = evaluateMaterialEvidence(note)
  const parsed = parseContentSections(note?.content)
  return {
    evidence,
    body: bodyStatus(note, evidence, parsed),
    cover: coverStatus(note, evidence),
  }
}

