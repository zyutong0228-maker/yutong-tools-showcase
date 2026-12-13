import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

import { buildRecentMaterialStatus } from './recentMaterialStatus.js'

test('recent import body status follows P28E evidence semantics', () => {
  const cases = [
    [{ content: '这是一段可靠正文。', cover_url: '' }, '有可靠正文'],
    [{ content: '', cover_url: '' }, '无可靠正文'],
    [{ content: '[未执行]', cover_url: '' }, '只有占位内容'],
    [{ content: '#数学 #五年级', cover_url: '' }, '只有标签'],
    [{ content: '【采集状态】\n已采集，OCR待处理', cover_url: '' }, '只有采集状态'],
    [{ content: '【正文图片 OCR】\n图片1：[未执行]', cover_url: '' }, 'OCR 未完成'],
    [{ cover_url: '' }, '状态未知'],
  ]

  for (const [note, expected] of cases) {
    assert.equal(buildRecentMaterialStatus(note).body.label, expected)
  }
})

test('recent import cover status separates candidate reliable missing and unknown', () => {
  assert.equal(buildRecentMaterialStatus({ content: '', cover_url: 'https://img.example/candidate.jpg' }).cover.label, '只有封面候选')
  assert.equal(buildRecentMaterialStatus({ content: '', cover_url: '' }).cover.label, '无封面')
  assert.equal(buildRecentMaterialStatus({ content: '' }).cover.label, '状态未知')
  assert.equal(buildRecentMaterialStatus({
    content: '',
    cover_url: 'https://img.example/cover.jpg',
    material_source_evidence: {
      cover_role: 'cover',
      cover_source: 'official_metadata',
      cover_confirmed: true,
    },
  }).cover.label, '有可靠封面')
})

test('recent import table renders the P28E status adapter without field truthiness shortcuts', () => {
  const pagePath = fileURLToPath(new URL('../features/import/ImportPage.jsx', import.meta.url))
  const source = readFileSync(pagePath, 'utf8')
  const table = source.match(/<table className="import-recent-table">[\s\S]*?<\/table>/)?.[0] || ''

  assert.match(table, /buildRecentMaterialStatus\(note\)/)
  assert.doesNotMatch(table, /note\.content\s*\?|note\.cover_url\s*\?/)
})
