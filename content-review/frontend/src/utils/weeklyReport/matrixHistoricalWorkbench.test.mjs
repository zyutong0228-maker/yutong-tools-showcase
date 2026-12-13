import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const matrixSource = readFileSync(
  fileURLToPath(new URL('../../components/weekly/MatrixReportView.jsx', import.meta.url)),
  'utf8',
) + '\n' + readFileSync(new URL('../../features/reports/MatrixReportTabs.jsx', import.meta.url), 'utf8')
  + '\n' + readFileSync(new URL('../../components/weekly/MatrixLocalReport.jsx', import.meta.url), 'utf8')
const historicalSource = readFileSync(
  fileURLToPath(new URL('../../components/weekly/MatrixAiHistoricalView.jsx', import.meta.url)),
  'utf8',
)
const weeklySource = readFileSync(
  fileURLToPath(new URL('../../features/weekly/WeeklyReportPage.jsx', import.meta.url)),
  'utf8',
)
const detailSource = readFileSync(
  fileURLToPath(new URL('../../features/reports/ReportDetailPage.jsx', import.meta.url)),
  'utf8',
)
const routingSource = readFileSync(
  fileURLToPath(new URL('../../routing/routingState.js', import.meta.url)),
  'utf8',
)
const cssSource = readFileSync(
  fileURLToPath(new URL('../../features/weekly/WeeklyReportPage.css', import.meta.url)),
  'utf8',
)

test('matrix workbench restores the f0f277f long-form AI result DOM', () => {
  const sections = [
    'weekly-ai-section-hero',
    'weekly-ai-section-chain',
    'weekly-ai-section-resource',
    'weekly-ai-section-structure',
    'weekly-ai-section-experiments',
  ]
  sections.forEach(section => assert.match(historicalSource, new RegExp(section)))
  for (let index = 1; index < sections.length; index += 1) {
    assert.ok(historicalSource.indexOf(sections[index - 1]) < historicalSource.indexOf(sections[index]))
  }
  assert.match(historicalSource, /weekly-ai-final-sidebar/)
  assert.match(historicalSource, /输出审计/)
  assert.match(historicalSource, /和本地周报的差异/)
  assert.match(historicalSource, /AI 可信度/)
  assert.doesNotMatch(historicalSource, /matrix-tab-btn/)
})

test('matrix versions share the approved presentation without changing snapshot wiring', () => {
  assert.match(matrixSource, /buildMatrixReportViewModel/)
  assert.match(matrixSource, /<MatrixLocalReport/)
  assert.match(matrixSource, /data-matrix-renderer="matrix-report-modern"/)
  assert.match(matrixSource, /trustContext: viewModel.trustContext/)
  assert.match(matrixSource, /historyMode/)
  assert.match(matrixSource, /accountScope=\{accountScope\}/)
  for (const tab of ['总览', '内容表现', '下周动作']) {
    assert.match(matrixSource, new RegExp(`'${tab}'`))
  }
})

test('matrix report and task identity restore from URL', async () => {
  assert.match(routingSource, /weeklyMatrix:[^\n]*allowReportId: true/)
  assert.match(weeklySource, /getReport\(routeState.reportId/)
  assert.match(weeklySource, /setScope\(value.reportType\)/)
  assert.match(weeklySource, /setAccountIds\(value.accountScope.accounts.map/)
  assert.match(weeklySource, /loadTask\(routeState.taskId\)/)

})

test('history detail reuses the matrix body in read-only snapshot mode', () => {
  assert.match(detailSource, /report\.reportType === 'matrix'/)
  assert.match(detailSource, /report=\{report\.contentSnapshot\?\.report\}/)
  assert.match(detailSource, /aiTrust=\{report\.contentSnapshot\?\.aiTrust \|\| null\}/)
  assert.match(detailSource, /historyMode/)
})

test('f0f277f visual rules stay active while trust limits remain weak footnotes', () => {
  assert.match(cssSource, /P27-D2-S1-R1 matrix weekly density convergence/)
  assert.match(cssSource, /\.matrix-dashboard/)
  assert.match(cssSource, /\.matrix-tab-nav/)
  assert.match(cssSource, /\.weekly-ai-result-page \.weekly-ai-final-hero/)
  assert.match(cssSource, /\.weekly-ai-result-page \.weekly-ai-orbit-card/)
  assert.match(cssSource, /\.weekly-ai-result-page \.weekly-ai-experiment-card/)
  assert.match(cssSource, /\.matrix-ai-evidence-limit/)
})
