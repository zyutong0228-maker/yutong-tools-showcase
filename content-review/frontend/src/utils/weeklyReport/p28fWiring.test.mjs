import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const weeklyReportSource = readFileSync(
  fileURLToPath(new URL('../../features/weekly/WeeklyReportPage.jsx', import.meta.url)),
  'utf8',
)
const analysisSource = readFileSync(
  fileURLToPath(new URL('../../features/analysis/AnalysisPage.jsx', import.meta.url)),
  'utf8',
) + '\n' + readFileSync(new URL('../../features/analysis/diagnosisPresentation.js', import.meta.url), 'utf8')
const dashboardSource = readFileSync(
  fileURLToPath(new URL('../../features/dashboard/Dashboard.jsx', import.meta.url)),
  'utf8',
)
const reportDetailSource = readFileSync(
  fileURLToPath(new URL('../../features/reports/ReportDetailPage.jsx', import.meta.url)),
  'utf8',
)
const matrixViewSource = readFileSync(
  fileURLToPath(new URL('../../components/weekly/MatrixReportView.jsx', import.meta.url)),
  'utf8',
) + '\n' + readFileSync(new URL('../../features/reports/MatrixReportTabs.jsx', import.meta.url), 'utf8')
const singleViewSource = readFileSync(
  fileURLToPath(new URL('../../components/weekly/SingleReportView.jsx', import.meta.url)),
  'utf8',
)
const servicesSource = readFileSync(
  fileURLToPath(new URL('../../application/services.js', import.meta.url)),
  'utf8',
)
const apiSource = readFileSync(
  fileURLToPath(new URL('../../api.js', import.meta.url)),
  'utf8',
)
const snapshotSource = readFileSync(
  fileURLToPath(new URL('../reportSnapshots.js', import.meta.url)),
  'utf8',
)
const reportEntrySource = readFileSync(
  fileURLToPath(new URL('../../components/weekly/ReportEntry.jsx', import.meta.url)),
  'utf8',
)

test('weekly commands submit scope and preflight without client trust', async () => {
  assert.match(weeklyReportSource, /previewGeneration\(next\)/)
  assert.match(weeklyReportSource, /preflightDigest: fresh.digest/)
  assert.doesNotMatch(weeklyReportSource, /evidenceNotes:|factsSnapshot:|acceptedClaims:|optimizeWeeklyReport\(/)

})

test('weekly AI transport timeout exceeds the backend 120 second model budget', () => {
  const timeoutMatch = servicesSource.match(
    /function optimizeWeeklyReport[\s\S]*?timeoutMs:\s*([\d_]+)/,
  )

  assert.ok(timeoutMatch)
  assert.ok(Number(timeoutMatch[1].replaceAll('_', '')) > 120_000)
  assert.match(apiSource, /const \{ timeoutMs = 30_000, signal/)
})

test('API base uses same-origin proxy and allows an explicit development override', () => {
  const developmentAddress = `localhost:${8000 + 1}`

  assert.match(apiSource, /import\.meta\.env\?\.VITE_API_BASE/)
  assert.match(apiSource, /\|\| ''/)
  assert.equal(apiSource.includes(developmentAddress), false)
})

test('server snapshots own new reports while old snapshot adapters remain readable', async () => {
  assert.doesNotMatch(weeklyReportSource, /\/api\/insight|saveReportPersistence|buildSingleReportPersistence/)
  assert.match(weeklyReportSource, /displayed\?\.contentSnapshot\.markdown/)
  assert.match(weeklyReportSource, /saveReportEdits/)
  assert.match(snapshotSource, /sanitizeAiTrustForSnapshot/)

})

test('single AI success renders through the shared legacy workbench adapter', async () => {
  assert.match(weeklyReportSource, /buildSingleReportViewModelFromSnapshot\(displayed\)/)
  assert.match(singleViewSource, /data-single-report-component="SingleReportView"/)
  assert.match(weeklyReportSource, /<SingleReportSettingsPanel/)
  assert.doesNotMatch(weeklyReportSource, /SingleAiDecisionView/)

})

test('single-note analysis only accepts the versioned structured receipt and renders explicit claim groups', () => {
  assert.match(
    analysisSource,
    /structured\.trustRulesVersion === AI_TRUST_RULES_VERSION/,
  )
  assert.match(
    analysisSource,
    /result\.ai_meta\?\.trustRulesVersion === AI_TRUST_RULES_VERSION/,
  )
  assert.doesNotMatch(analysisSource, /\bextractJsonFromText\b/)
  assert.doesNotMatch(analysisSource, /overallGrade\s*=\s*['"]B['"]/)
  assert.match(analysisSource, /renderSection\('已证实事实', dim\.data_points\)/)
  assert.match(analysisSource, /renderSection\('合理推测', dim\.content_points\)/)
  assert.match(analysisSource, /renderSection\('待验证方向', dim\.action_points\)/)
  assert.match(analysisSource, /limitations:\s*Array\.isArray\(raw\.limitations\)/)
  assert.match(analysisSource, /服务端证据限制：<_MaterialLevelHelp>\{diagnosis\.limitations\.join\('；'\)\}<\/_MaterialLevelHelp>/)
  assert.doesNotMatch(analysisSource, /label:\s*['"]核心问题['"]/)
  assert.doesNotMatch(analysisSource, /label:\s*['"]复用价值['"]/)
})

test('dashboard uses confirmed recoverable insight commands', async () => {
  assert.doesNotMatch(dashboardSource, /\/api\/insight/)
  assert.match(dashboardSource, /useGenerationTask\('insight'/)
  assert.match(dashboardSource, /preflightDigest: aiPreflight.preview.digest/)

})

test('single AI history renders compact trusted claims while legacy snapshots keep raw Markdown', () => {
  assert.match(
    reportDetailSource,
    /import \{ buildAiDecisionDataFromReport \} from '\.\.\/\.\.\/utils\/weeklyReport\/singleAiDecision\.js'/,
  )
  assert.match(
    reportDetailSource,
    /snapshot\.aiTrust\?\.trustRulesVersion === 'p28f-v1'/,
  )
  assert.match(reportDetailSource, /title: '已证实事实'/)
  assert.match(reportDetailSource, /title: '合理推测'/)
  assert.match(reportDetailSource, /title: '待验证方向'/)
  assert.match(reportDetailSource, /snapshot\.markdown \|\| '暂无 AI 内容快照'/)
})

test('matrix live metrics render missing values without fake zero or dash placeholders', () => {
  assert.match(matrixViewSource, /function formatNumber\(n\) \{[\s\S]*?return '暂无数据'/)
  assert.match(matrixViewSource, /function formatPercentOne\(value\) \{[\s\S]*?return '暂无数据'/)
  assert.doesNotMatch(matrixViewSource, /avgEng[^\n]*:\s*'-'/)
  assert.doesNotMatch(matrixViewSource, /metrics\.ccr[^\n]*:\s*'-'/)
})

test('report entry generate button stays disabled until a single account or two matrix accounts are selected', () => {
  assert.match(reportEntrySource, /const missing = single && !selectedAccount/)
  assert.match(reportEntrySource, /const insufficient = !single && matrixIncludedAccountIds\.length < 2/)
  assert.match(reportEntrySource, /disabled=\{generating \|\| missing \|\| insufficient\}/)
  assert.match(reportEntrySource, /missing\s*\?\s*'先选择账号'/)
})

test('D6 matrix failure renders the persisted local fallback', async () => {
  assert.match(weeklyReportSource, /task\?\.local\?\.document/)
  assert.match(weeklyReportSource, /task.status === 'succeeded'/)
  assert.match(weeklyReportSource, /<GenerationTaskStatus/)
  assert.doesNotMatch(weeklyReportSource, /aiError=\{task\?\.error\?\.userMessage/)

})

test('edit commands send only source id and whitelisted text edits', async () => {
  assert.match(weeklyReportSource, /saveRequest.current \|\|= crypto.randomUUID\(\)/)
  assert.match(weeklyReportSource, /saveReportEdits\(displayed.reportId, edits, saveRequest.current\)/)
  assert.doesNotMatch(weeklyReportSource, /factsSnapshot:|contentSnapshot:/)

})
