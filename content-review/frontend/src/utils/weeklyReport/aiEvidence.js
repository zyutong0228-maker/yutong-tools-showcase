import { evaluateMaterialEvidence, parseContentSections } from '../materialEvidence.js'

export const WEEKLY_EVIDENCE_VERSION = 'p28f-v1'

const METRIC_KEYS = [
  'impressions',
  'views',
  'cover_click_rate',
  'likes',
  'comments',
  'saves',
  'new_followers',
  'shares',
  'avg_view_duration',
]

function normalizeId(value) {
  if (value == null || value === '') return null
  if (typeof value === 'boolean') return null
  if (typeof value === 'string' && !value.trim()) return null
  const numeric = Number(value)
  return Number.isInteger(numeric) && numeric > 0 ? numeric : value
}

function normalizeMetric(value) {
  if (value == null || value === '') return null
  if (typeof value === 'boolean') return null
  if (typeof value === 'string' && !value.trim()) return null
  const numeric = Number(value)
  return Number.isFinite(numeric) ? numeric : null
}

function normalizeSourceEvidence(value) {
  const source = value && typeof value === 'object' ? value : {}
  return {
    body_image_urls: Array.isArray(source.body_image_urls)
      ? source.body_image_urls.map(item => String(item).trim()).filter(Boolean)
      : [],
    cover_role: source.cover_role == null ? null : String(source.cover_role),
    cover_source: source.cover_source == null ? null : String(source.cover_source),
    cover_confirmed: source.cover_confirmed === true,
  }
}

function sourceEvidenceFor(note, explicitSourceEvidence) {
  if (explicitSourceEvidence !== undefined) return normalizeSourceEvidence(explicitSourceEvidence)
  return normalizeSourceEvidence(
    note?.sourceEvidence
    ?? note?.source_evidence
    ?? note?.material_source_evidence
    ?? {},
  )
}

function accountNameFor(accountId, note, accounts) {
  const account = accounts.find(item => String(item?.id) === String(accountId))
  const value = account?.name ?? note?.account_name ?? note?.accountName
  return value == null ? null : String(value)
}

function meaningfulCoverOcr(value) {
  const text = String(value || '').trim()
  if (!text) return null
  if (/(未执行|识别失败|ocr失败|ocr待处理|未识别正文|未校对)/i.test(text)) return null
  return text
}

export function buildWeeklyEvidenceNote(note = {}, {
  accounts = [],
  sourceEvidence: explicitSourceEvidence,
} = {}) {
  const sourceEvidence = sourceEvidenceFor(note, explicitSourceEvidence)
  const sourceNote = {
    content: String(note?.content || ''),
    content_type: String(note?.content_type ?? note?.contentType ?? ''),
    cover_url: String(note?.cover_url ?? note?.coverUrl ?? ''),
    material_source_evidence: sourceEvidence,
  }
  const materialNote = {
    content: sourceNote.content,
    content_type: sourceNote.content_type,
    cover_url: sourceNote.cover_url,
    material_source_evidence: sourceEvidence,
  }
  const parsed = parseContentSections(sourceNote.content)
  const materialEvidence = evaluateMaterialEvidence(materialNote, sourceEvidence)
  const coverUrls = sourceNote.cover_url.split('|').map(item => item.trim()).filter(Boolean)
  const metrics = Object.fromEntries(METRIC_KEYS.map(key => [key, normalizeMetric(note?.[key])]))
  const accountId = normalizeId(note?.account_id ?? note?.accountId)
  const noteId = normalizeId(note?.id ?? note?.noteId)
  const accountName = accountNameFor(accountId, note, accounts)

  return {
    id: noteId,
    account_id: accountId,
    account_name: accountName,
    content: sourceNote.content,
    content_type: sourceNote.content_type,
    cover_url: sourceNote.cover_url,
    sourceEvidence,
    ...metrics,
    accountId,
    noteId,
    accountName,
    title: String(note?.title ?? '').trim(),
    publishDate: note?.publish_date ?? note?.publishDate ?? null,
    metrics,
    materialEvidence,
    materials: {
      effectiveBodyText: materialEvidence.hasEffectiveBody ? parsed.effectiveBodyText : null,
      pageDescription: materialEvidence.hasEffectiveBody && parsed.pageDescriptionState === 'available'
        ? parsed.pageDescription
        : null,
      bodyOcrText: materialEvidence.allowedCapabilities.imageText ? parsed.bodyOcr : null,
      coverOcrText: materialEvidence.hasReliableCover ? meaningfulCoverOcr(parsed.coverOcr) : null,
      reliableCoverUrl: materialEvidence.hasReliableCover ? (coverUrls[0] || null) : null,
      bodyImageUrls: materialEvidence.imageState === 'available'
        ? [...sourceEvidence.body_image_urls]
        : [],
    },
    source: sourceNote,
  }
}

export function buildWeeklyEvidenceBundle({
  notes = [],
  accounts = [],
  period,
} = {}) {
  return {
    evidenceVersion: WEEKLY_EVIDENCE_VERSION,
    ...(period === undefined ? {} : { period: period && typeof period === 'object' ? { ...period } : period }),
    notes: notes.map(note => buildWeeklyEvidenceNote(note, { accounts })),
  }
}
