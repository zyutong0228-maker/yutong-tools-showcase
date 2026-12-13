import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { materialConfirmation } from '../../application/generation.js'
import { getDiagnosisConfirmationDetail, getDiagnosisConfirmationFacts } from './diagnosisPresentation.js'

const analysisPageSource = readFileSync(
  fileURLToPath(new URL('./AnalysisPage.jsx', import.meta.url)),
  'utf8',
)
const analysisPageCssSource = readFileSync(
  fileURLToPath(new URL('./AnalysisPage.css', import.meta.url)),
  'utf8',
)

function rebuildMaterialConfirmation(preview) {
  const facts = getDiagnosisConfirmationFacts(preview)
  const detail = getDiagnosisConfirmationDetail(preview)
  assert.equal(facts.length, 3)
  return `可靠正文 ${facts[0][1]}，可靠封面 ${facts[1][1]}。${detail.replace(
    '事实统计使用完整集合。',
    `AI最多读取 ${facts[2][1]}，事实统计使用完整集合。`,
  )}`
}

test('diagnosis AI confirmation keeps every fact and sentence for limited materials', () => {
  const preview = {
    limited: true,
    aiMaxNotes: 1,
    materialSummary: { reliableBody: 0, reliableCover: 1, total: 2 },
  }
  assert.equal(rebuildMaterialConfirmation(preview), materialConfirmation(preview))
})

test('diagnosis AI confirmation keeps every fact and sentence for complete materials', () => {
  const preview = {
    limited: false,
    materialSummary: { reliableBody: 3, reliableCover: 2, total: 3 },
  }
  assert.equal(rebuildMaterialConfirmation(preview), materialConfirmation(preview))
})

test('diagnosis content preview cannot nest the material help button in another button', () => {
  assert.doesNotMatch(analysisPageSource, /<button\s+type="button"\s+className="analysis-content-summary"/)
  assert.match(analysisPageSource, /<div className="analysis-content-summary">/)
})

test('diagnosis uses B1 Dialog and adds a reloadable page error state', () => {
  assert.doesNotMatch(analysisPageSource, /import ConfirmModal from/)
  assert.match(analysisPageSource, /<Dialog[\s\S]*title="确认调用 AI"[\s\S]*busy=\{analyzing\}/)
  assert.match(analysisPageSource, /diagnosisNotesResource\.status === 'error'[\s\S]*diagnosisNotesResource\.reload\(\)/)
})

test('diagnosis expands wide desktop columns at 1440px and preserves base columns', () => {
  assert.match(
    analysisPageCssSource,
    /\.analysis-page-v2 \.analysis-layout-v2,\s*\.analysis-page-v2 \.analysis-skeleton-layout \{\s*display: grid;\s*grid-template-columns: 260px minmax\(380px, 1fr\) 260px;/,
  )
  assert.match(
    analysisPageCssSource,
    /@media \(min-width: 1440px\) \{\s*\.analysis-page-v2 \.analysis-layout-v2,\s*\.analysis-page-v2 \.analysis-skeleton-layout \{\s*grid-template-columns: minmax\(260px, 320px\) minmax\(380px, 1fr\) minmax\(260px, 340px\);\s*\}\s*\}/,
  )
})
