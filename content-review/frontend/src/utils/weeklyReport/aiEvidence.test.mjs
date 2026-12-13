import test from 'node:test'
import assert from 'node:assert/strict'

import {
  WEEKLY_EVIDENCE_VERSION,
  buildWeeklyEvidenceBundle,
  buildWeeklyEvidenceNote,
} from './aiEvidence.js'

const accounts = [
  { id: 11, name: '同名账号' },
  { id: 12, name: '同名账号' },
]

function baseNote(overrides = {}) {
  return {
    id: 101,
    account_id: 11,
    title: '同名笔记',
    content: '',
    content_type: '图文',
    cover_url: '',
    views: null,
    likes: 0,
    saves: null,
    comments: 0,
    ...overrides,
  }
}

test('M0 evidence keeps metrics null and zero distinct without reliable material', () => {
  const evidence = buildWeeklyEvidenceNote(baseNote(), { accounts })

  assert.equal(evidence.materialEvidence.materialLevel, 'M0')
  assert.deepEqual(evidence.metrics, {
    impressions: null,
    views: null,
    cover_click_rate: null,
    likes: 0,
    comments: 0,
    saves: null,
    new_followers: null,
    shares: null,
    avg_view_duration: null,
  })
  assert.deepEqual(evidence.materials, {
    effectiveBodyText: null,
    pageDescription: null,
    bodyOcrText: null,
    coverOcrText: null,
    reliableCoverUrl: null,
    bodyImageUrls: [],
  })
})

test('M1 evidence exposes effective body and keeps candidate cover unavailable', () => {
  const evidence = buildWeeklyEvidenceNote(baseNote({
    content: '这是一段可靠的自然语言正文。',
    cover_url: 'https://img.example/candidate.jpg',
  }), { accounts })

  assert.equal(evidence.materialEvidence.materialLevel, 'M1')
  assert.equal(evidence.materials.effectiveBodyText, '这是一段可靠的自然语言正文。')
  assert.equal(evidence.materials.reliableCoverUrl, null)
  assert.equal(evidence.source.cover_url, 'https://img.example/candidate.jpg')
})

test('M2 evidence exposes reliable cover and page body without inventing OCR', () => {
  const evidence = buildWeeklyEvidenceNote(baseNote({
    content: '【页面描述】\n这是一段可靠的页面正文。',
    cover_url: 'https://img.example/cover.jpg',
    material_source_evidence: {
      cover_role: 'cover',
      cover_source: 'official_metadata',
      cover_confirmed: true,
    },
  }), { accounts })

  assert.equal(evidence.materialEvidence.materialLevel, 'M2')
  assert.equal(evidence.materials.pageDescription, '这是一段可靠的页面正文。')
  assert.equal(evidence.materials.bodyOcrText, null)
  assert.equal(evidence.materials.reliableCoverUrl, 'https://img.example/cover.jpg')
})

test('M3 evidence exposes available body image identities while body text stays closed', () => {
  const evidence = buildWeeklyEvidenceNote(baseNote({
    content: '【正文图片 OCR】\n图片1：[未执行]',
    content_type: '长文',
    sourceEvidence: {
      body_image_urls: ['https://img.example/body-1.jpg'],
    },
  }), { accounts })

  assert.equal(evidence.materialEvidence.materialLevel, 'M3')
  assert.equal(evidence.materials.effectiveBodyText, null)
  assert.equal(evidence.materials.bodyOcrText, null)
  assert.deepEqual(evidence.materials.bodyImageUrls, ['https://img.example/body-1.jpg'])
})

test('M4 evidence exposes only capability-backed body cover and OCR partitions', () => {
  const evidence = buildWeeklyEvidenceNote(baseNote({
    content: [
      '【页面描述】',
      '页面正文可用。',
      '',
      '【封面 OCR】',
      '封面文字可用',
      '',
      '【正文图片 OCR】',
      '图片1：正文图片文字可用。',
    ].join('\n'),
    content_type: '长文',
    cover_url: 'https://img.example/cover.jpg',
    sourceEvidence: {
      body_image_urls: ['https://img.example/body-1.jpg'],
      cover_role: 'cover',
      cover_source: 'official_metadata',
      cover_confirmed: true,
    },
  }), { accounts })

  assert.equal(evidence.materialEvidence.materialLevel, 'M4')
  assert.match(evidence.materials.effectiveBodyText, /页面正文可用/)
  assert.match(evidence.materials.effectiveBodyText, /正文图片文字可用/)
  assert.equal(evidence.materials.coverOcrText, '封面文字可用')
  assert.equal(evidence.materials.bodyOcrText, '图片1：正文图片文字可用。')
  assert.equal(evidence.materials.reliableCoverUrl, 'https://img.example/cover.jpg')
  assert.equal(evidence.id, 101)
  assert.equal(evidence.account_id, 11)
  assert.equal(evidence.content_type, '长文')
  assert.equal(evidence.sourceEvidence.cover_confirmed, true)
})

test('import readback keeps account note body cover and image evidence bound together', () => {
  const evidence = buildWeeklyEvidenceNote(baseNote({
    id: 707,
    account_id: 12,
    content: '【页面描述】\n导入后的可靠正文。\n\n【正文图片 OCR】\n[未执行]',
    cover_url: 'https://img.example/import-cover.jpg',
    material_source_evidence: {
      body_image_urls: ['https://img.example/import-body-2.jpg'],
      cover_role: 'cover',
      cover_source: 'media_container',
      cover_confirmed: true,
    },
  }), { accounts })

  assert.equal(evidence.noteId, 707)
  assert.equal(evidence.accountId, 12)
  assert.equal(evidence.materialEvidence.hasEffectiveBody, true)
  assert.equal(evidence.materials.reliableCoverUrl, 'https://img.example/import-cover.jpg')
  assert.deepEqual(evidence.materials.bodyImageUrls, ['https://img.example/import-body-2.jpg'])
})

test('bundle keeps mixed M0 and M4 notes isolated by account and note identity', () => {
  const notes = [
    baseNote({ id: 201, account_id: 11 }),
    baseNote({
      id: 202,
      account_id: 12,
      content: '【正文图片 OCR】\n图片1：完整正文。',
      cover_url: 'https://img.example/cover.jpg',
      sourceEvidence: {
        body_image_urls: ['https://img.example/body.jpg'],
        cover_role: 'cover',
        cover_source: 'user_confirmed_upload',
        cover_confirmed: true,
      },
    }),
  ]
  const bundle = buildWeeklyEvidenceBundle({
    notes,
    accounts,
    period: { dateFrom: '2026-07-01', dateTo: '2026-07-07' },
  })

  assert.equal(bundle.evidenceVersion, WEEKLY_EVIDENCE_VERSION)
  assert.deepEqual(bundle.notes.map(note => note.materialEvidence.materialLevel), ['M0', 'M4'])
  assert.deepEqual(bundle.notes.map(note => [note.accountId, note.noteId, note.accountName, note.title]), [
    [11, 201, '同名账号', '同名笔记'],
    [12, 202, '同名账号', '同名笔记'],
  ])
  assert.deepEqual(bundle.period, { dateFrom: '2026-07-01', dateTo: '2026-07-07' })
})
