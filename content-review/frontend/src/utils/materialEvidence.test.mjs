import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

import { evaluateMaterialEvidence, parseContentSections } from './materialEvidence.js'

const fixturePath = fileURLToPath(new URL('../../../tests/fixtures/material_evidence_cases.json', import.meta.url))
const fixture = JSON.parse(readFileSync(fixturePath, 'utf8'))

test('shared material cases keep frontend and backend semantics aligned', () => {
  for (const testCase of fixture.cases) {
    const result = evaluateMaterialEvidence(testCase.note, testCase.source_evidence)
    const expected = testCase.expected
    assert.equal(result.materialLevel, expected.materialLevel, testCase.id)
    assert.equal(result.hasEffectiveBody, expected.hasEffectiveBody, testCase.id)
    assert.equal(result.allowedCapabilities.bodyStructure, expected.bodyStructure, testCase.id)
    assert.equal(result.allowedCapabilities.coverVisual, expected.coverVisual, testCase.id)
    assert.equal(['not_started', 'partial'].includes(result.bodyOcrState), expected.ocrPending, testCase.id)
    assert.deepEqual([result.bodySource, result.coverState], [expected.bodySource, expected.coverState], testCase.id)
    assert.equal(result.allowedCapabilities.causalAttribution, false, testCase.id)
  }
})

test('parser keeps tags, cover OCR and collection status outside effective body', () => {
  const parsed = parseContentSections('【话题标签】\n#数学\n\n【封面 OCR】\n提分清单\n\n【采集状态】\n已采集')
  assert.equal(parsed.hashtags, '#数学')
  assert.equal(parsed.coverOcr, '提分清单')
  assert.equal(parsed.collectionStatus, '已采集')
  assert.equal(parsed.effectiveBodyText, '')
})

test('capability object exposes every governed dimension', () => {
  const result = evaluateMaterialEvidence({}, {})
  assert.deepEqual(Object.keys(result.allowedCapabilities).sort(), [
    'bodyCta', 'bodyEnding', 'bodyOpening', 'bodyStructure', 'bodyTheme',
    'causalAttribution', 'coverVisual', 'dataFacts', 'imageText',
    'jointContentAnalysis', 'titleTextObservation',
  ])
})
