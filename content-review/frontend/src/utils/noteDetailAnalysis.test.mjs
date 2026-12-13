import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

import { buildNoteDetailAnalysis, buildPerformanceTags } from './noteDetailAnalysis.js'

const baseNote = {
  id: 1,
  title: '五年级计算为什么总出错？',
  views: 1200,
  likes: 80,
  saves: 40,
  comments: 12,
  content: '',
  cover_url: '',
}

test('formal viral performance stays visible without reliable body', () => {
  const tags = buildPerformanceTags(baseNote, { isViral: true, isTop: true, isProblem: false })
  const result = buildNoteDetailAnalysis(baseNote, { performanceTags: tags })

  assert.equal(tags.some(item => item.key === 'viral'), true)
  assert.equal(result.materialEvidence.materialLevel, 'M0')
  assert.match(result.dataJudgement, /正式爆款规则/)
  assert.deepEqual(result.bodyObservations, [])
})

test('TOP stays a ranking label and never becomes viral automatically', () => {
  const tags = buildPerformanceTags(baseNote, { isViral: false, isTop: true, isProblem: false })

  assert.deepEqual(tags.map(item => item.key), ['top'])
  assert.doesNotMatch(JSON.stringify(tags), /爆款/)
})

test('M0 blocks body CTA traffic source reuse and cover conclusions while keeping title facts', () => {
  for (const content of [
    '',
    '[未执行]',
    '#五年级 #数学',
    '【采集状态】\n已获得页面信息，OCR待处理',
  ]) {
    const result = buildNoteDetailAnalysis({ ...baseNote, content }, { performanceTags: [] })
    const generatedClaims = JSON.stringify({
      dataJudgement: result.dataJudgement,
      titleObservations: result.titleObservations,
      bodyObservations: result.bodyObservations,
      actions: result.actions,
    })

    assert.equal(result.materialEvidence.hasEffectiveBody, false, content)
    assert.equal(result.titleObservations.length > 0, true, content)
    assert.deepEqual(result.bodyObservations, [], content)
    assert.doesNotMatch(generatedClaims, /搜索流量|可复用结构|正文节奏有效|CTA有效|封面视觉有效/, content)
    assert.equal(result.blockedAnalysis.includes('正文结构'), true, content)
    assert.equal(result.blockedAnalysis.includes('CTA'), true, content)
    assert.equal(result.blockedAnalysis.includes('封面视觉'), true, content)
  }
})

test('reliable body enables factual body observations while missing cover stays blocked', () => {
  const result = buildNoteDetailAnalysis({
    ...baseNote,
    content: '第一段说明计算错误。\n\n第二段列出三个检查步骤。',
  }, { performanceTags: [] })

  assert.equal(result.materialEvidence.hasEffectiveBody, true)
  assert.equal(result.bodyObservations.length > 0, true)
  assert.equal(result.currentAnalysis.includes('正文文本'), true)
  assert.equal(result.blockedAnalysis.includes('封面视觉'), true)
})

test('content detail page uses governed classification and the material gated generator', () => {
  const pagePath = fileURLToPath(new URL('../features/notes/NotesPage.jsx', import.meta.url))
  const source = readFileSync(pagePath, 'utf8') + '\n' + readFileSync(new URL('../features/notes/NoteDetailPanel.jsx', import.meta.url), 'utf8')

  assert.match(source, /classifyContent\(filtered, \{ topLimit: 5, topMetric: 'views' \}\)/)
  assert.match(source, /buildNoteDetailAnalysis\(note, \{ performanceTags: tags \}\)/)
  assert.doesNotMatch(source, /爆款候选|爆款级内容|top20Threshold/)
})
