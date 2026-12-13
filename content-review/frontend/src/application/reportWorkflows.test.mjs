import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { readFile } from 'node:fs/promises'

import {
  buildReportDetailRoute,
  commitReportConfiguration,
  createAiResultPersistenceCallback,
  createCurrentMarkdownExport,
  createReportConfiguration,
  createReportListFilters,
  createSnapshotMarkdownExport,
  loadReportDetail,
  orchestrateLocalReport,
  runReportArchiveOperation,
  saveFailedReportRecord,
  saveReportSnapshot,
  shouldShowReportSaveError,
  updateReportConfiguration,
} from './reportWorkflows.js'

const persistence = {
  create: { reportType: 'single', title: '周报' },
  complete: { factsSnapshot: { metrics: {} }, contentSnapshot: { markdown: '# 周报' } },
}

test('single report configuration has stable defaults and starts clean', () => {
  const state = createReportConfiguration('single', { accountId: 7 })
  assert.equal(state.scope, 'single')
  assert.equal(state.accountId, 7)
  assert.equal(state.generationMode, 'local')
  assert.equal(state.dirty, false)
})

test('matrix report configuration normalizes account ids without changing order semantics', () => {
  const state = createReportConfiguration('matrix', { accountIds: [3, '1', 3, 2] })
  assert.deepEqual(state.accountIds, [1, 2, 3])
  assert.equal(state.scope, 'matrix')
})

test('configuration becomes dirty after a real change and clears after commit', () => {
  const initial = createReportConfiguration('single', { tone: 'direct' })
  const unchanged = updateReportConfiguration(initial, { tone: 'direct' })
  const changed = updateReportConfiguration(unchanged, { tone: 'professional' })
  assert.equal(unchanged.dirty, false)
  assert.equal(changed.dirty, true)
  assert.equal(commitReportConfiguration(changed).dirty, false)
})

test('local single report orchestration returns the report and persistence without rendering', () => {
  const plan = orchestrateLocalReport({
    scope: 'single',
    buildReport: () => ({ conclusion: 'single' }),
    buildPersistence: report => ({ ...persistence, report }),
  })
  assert.equal(plan.view, 'single')
  assert.equal(plan.report.conclusion, 'single')
  assert.equal(plan.persistence.report, plan.report)
})

test('local matrix report orchestration keeps the matrix view contract', () => {
  const plan = orchestrateLocalReport({
    scope: 'matrix',
    buildReport: () => ({ conclusion: 'matrix' }),
    buildPersistence: report => ({ ...persistence, report }),
  })
  assert.equal(plan.view, 'matrix')
  assert.equal(plan.report.conclusion, 'matrix')
})

test('successful save creates then completes and returns a clean route transition', async () => {
  const calls = []
  const result = await saveReportSnapshot(persistence, {
    createReport: async body => { calls.push(['create', body]); return { reportId: 'report-1' } },
    completeReport: async (id, body) => { calls.push(['complete', id, body]) },
  })
  assert.equal(result.ok, true)
  assert.equal(result.reportId, 'report-1')
  assert.equal(result.pending, null)
  assert.equal(result.dirty, false)
  assert.deepEqual(calls.map(call => call[0]), ['create', 'complete'])
  assert.equal(buildReportDetailRoute(result.reportId), '/reports/report-1')
})

test('save failure keeps the in-memory result and reusable report id', async () => {
  const error = Object.assign(new Error('offline'), { userMessage: '保存失败' })
  const result = await saveReportSnapshot(persistence, {
    createReport: async () => ({ reportId: 'report-2' }),
    completeReport: async () => { throw error },
  })
  assert.equal(result.ok, false)
  assert.equal(result.pending.reportId, 'report-2')
  assert.equal(result.error, '保存失败')
})

test('save retry completes the existing report without creating another record', async () => {
  let created = 0
  const pending = { ...persistence, reportId: 'report-3' }
  const result = await saveReportSnapshot(pending, {
    createReport: async () => { created += 1; return { reportId: 'unexpected' } },
    completeReport: async id => assert.equal(id, 'report-3'),
  })
  assert.equal(created, 0)
  assert.equal(result.ok, true)
})

test('rejected snapshot marks the generating record failed and retries with a fresh id', async () => {
  const invalid = Object.assign(new Error('invalid'), { status: 422 })
  let failedId = null
  const result = await saveReportSnapshot({ ...persistence, reportId: 'report-invalid' }, {
    createReport: async () => { throw new Error('should not create') },
    completeReport: async () => { throw invalid },
    failReport: async id => { failedId = id },
  })
  assert.equal(failedId, 'report-invalid')
  assert.equal(result.pending.reportId, null)
})

test('failed AI report recording uses injected callbacks and never invokes AI', async () => {
  const calls = []
  const ok = await saveFailedReportRecord(persistence.create, { message: 'AI unavailable' }, {
    createReport: async body => { calls.push(['create', body]); return { reportId: 'report-ai-failed' } },
    failReport: async (id, body) => calls.push(['fail', id, body]),
  })
  assert.equal(ok, true)
  assert.deepEqual(calls.map(call => call[0]), ['create', 'fail'])
})

test('AI persistence callback forwards an already built snapshot without invoking AI', async () => {
  let received = null
  const callback = createAiResultPersistenceCallback(async value => { received = value; return true })
  assert.equal(await callback(persistence), true)
  assert.equal(received, persistence)
})

test('report detail loader forwards cancellation and force options', async () => {
  const controller = new AbortController()
  let receivedOptions = null
  const loaded = await loadReportDetail('report-4', {
    signal: controller.signal,
    force: true,
    getReport: async (id, options) => { receivedOptions = options; return { id, options } },
  })
  assert.equal(loaded.id, 'report-4')
  assert.equal(receivedOptions.signal, controller.signal)
  assert.equal(receivedOptions.force, true)
  assert.equal(receivedOptions.includeArchived, true)
})

test('history filters normalize pagination and optional values', () => {
  assert.deepEqual(createReportListFilters({ page: 0, pageSize: 500, accountId: '7', reportType: '', status: 'archived' }), {
    page: 1, pageSize: 100, accountId: 7, reportType: undefined, status: 'archived', createdFrom: undefined, createdTo: undefined,
  })
})

test('archive and restore operations reload the history after the write', async () => {
  const calls = []
  await runReportArchiveOperation({ reportId: 'r1', status: 'completed' }, {
    archiveReport: async id => calls.push(['archive', id]),
    restoreReport: async id => calls.push(['restore', id]),
    reload: async () => calls.push(['reload']),
  })
  await runReportArchiveOperation({ reportId: 'r2', status: 'archived' }, {
    archiveReport: async id => calls.push(['archive', id]),
    restoreReport: async id => calls.push(['restore', id]),
    reload: async () => calls.push(['reload']),
  })
  assert.deepEqual(calls.map(call => call[0]), ['archive', 'reload', 'restore', 'reload'])
})

test('historical export reads the saved snapshot and never asks for current data', () => {
  const workflowsSource = readFileSync(new URL('./reportWorkflows.js', import.meta.url), 'utf8')
  const exportStart = workflowsSource.indexOf('export function createSnapshotMarkdownExport')
  const exportEnd = workflowsSource.indexOf('export function downloadMarkdownExport', exportStart)
  assert.ok(exportStart >= 0 && exportEnd > exportStart)
  const exportSource = workflowsSource.slice(exportStart, exportEnd)
  assert.equal(exportSource.includes('getReport'), false)
  assert.equal(exportSource.includes('fetch'), false)
  assert.equal(exportSource.includes('apiRequest'), false)

  const report = {
    title: '历史报告', period: { dateFrom: '2026-07-01', dateTo: '2026-07-07' },
    contentSnapshot: { markdown: '# 历史快照' },
  }
  const exported = createSnapshotMarkdownExport(report)
  assert.equal(exported.content, report.contentSnapshot.markdown)
  assert.equal(exported.filename.includes('2026-07-01'), true)
})

test('report detail page keeps the archived banner, export guards and snapshot hints', () => {
  const source = readFileSync(new URL('../features/reports/ReportDetailPage.jsx', import.meta.url), 'utf8')
  assert.ok(source.includes('此报告已归档，快照内容仍完整保留'))
  assert.doesNotMatch(source, />导出 Markdown<\/button>|>导出 PDF<\/button>/)
  assert.match(source, /\(report\.status === 'completed' \|\| report\.status === 'archived'\) && report\.reportType === 'single'[\s\S]*?<_SingleReportView[^>]*onExport=/)
  assert.match(source, /\(report\.status === 'completed' \|\| report\.status === 'archived'\) && report\.reportType === 'matrix'[\s\S]*?<_MatrixReportView[^>]*onExport=/)
  assert.ok(source.includes('当前报告没有 Markdown 快照'))
  assert.ok(source.includes('报告不存在或链接已经失效'))
})

test('current and historical Markdown use the same export object contract', () => {
  const current = createCurrentMarkdownExport({ title: '当前报告', dateFrom: '2026-07-01', dateTo: '2026-07-07', markdown: '# 当前' })
  const historical = createSnapshotMarkdownExport({ title: '历史报告', period: { dateFrom: '2026-07-01', dateTo: '2026-07-07' }, contentSnapshot: { markdown: '# 历史' } })
  assert.deepEqual(Object.keys(current).sort(), Object.keys(historical).sort())
  assert.match(current.filename, /\.md$/)
})

test('weekly page delegates requests and keeps saved single reports in the workbench', async () => {
  const source = await readFile(new URL('../features/weekly/WeeklyReportPage.jsx', import.meta.url), 'utf8')
  assert.doesNotMatch(source, /fetch\(|apiFetch\(|buildReportCore|optimizeWeeklyReport/)
  assert.match(source, /useGenerationTask/)
  assert.match(source, /saveReportEdits\(displayed.reportId, edits, saveRequest.current\)/)
  assert.match(source, /setReport\(saved\)/)
  assert.match(source, /getReport\(routeState.reportId/)
  assert.match(source, /reportId: saved.reportId, taskId: ''/)

})

test('single workbench and read-only historical detail share the v3 report surface', async () => {
  const weeklySource = await readFile(new URL('../features/weekly/WeeklyReportPage.jsx', import.meta.url), 'utf8')
  const detailSource = await readFile(new URL('../features/reports/ReportDetailPage.jsx', import.meta.url), 'utf8')
  const sharedSource = await readFile(new URL('../components/weekly/SingleReportView.jsx', import.meta.url), 'utf8')

  assert.match(weeklySource, /<SingleReportView/)
  assert.match(weeklySource, /<SingleReportSettingsPanel/)
  assert.equal((weeklySource.match(/<SingleReportView/g) || []).length, 1)
  assert.equal((weeklySource.match(/<SingleReportSettingsPanel/g) || []).length, 1)
  assert.match(detailSource, /<_SingleReportView/)
  assert.match(sharedSource, /data-single-report-component="SingleReportView"/)
  assert.match(sharedSource, /data-single-report-renderer="single-results-v3"/)
  assert.match(detailSource, /editable=\{false\}/)
  assert.equal(detailSource.includes('<_SingleReportSettingsPanel'), false)
  for (const title of ['本期复盘', '本期内容表现', '本周洞察', '文章目录与逐篇分析', '单篇拆解', '候选问题内容', '数据依据']) {
    assert.ok(sharedSource.includes(title), `v3 module missing: ${title}`)
  }
  assert.match(sharedSource, /sr-print-articles/)
  assert.match(sharedSource, /sr-article-index/)
  assert.match(sharedSource, /onToggleEdit/)
  assert.match(sharedSource, /aria-pressed/)

})

test('weekly unsaved text edits guard navigation and version switches', async () => {
  const source = await readFile(new URL('../features/weekly/WeeklyReportPage.jsx', import.meta.url), 'utf8')
  assert.match(source, /useUnsavedChanges\('weekly-report', dirty \|\| \(configDirty/)
  assert.match(source, /const dirty = Object.keys\(edits\).length > 0/)
  for (const name of ['back', 'showTask', 'switchVersion']) {
    const body = source.slice(source.indexOf(`const ${name} =`))
    assert.match(body.slice(0, 180), /clearDraft\(\)/)
  }

})

test('weekly failures display the durable server local report', async () => {
  const source = await readFile(new URL('../features/weekly/WeeklyReportPage.jsx', import.meta.url), 'utf8')
  assert.match(source, /task\?\.local\?\.document, task\?\.localReportId/)
  assert.match(source, /task.status === 'succeeded' && task.mode === 'ai' \? resultReport : localReport/)
  assert.match(source, /routeState.taskId/)

})

test('weekly save failure visibility follows persistence state across AI outcomes', () => {
  const visibility = ({ aiError = '', pendingReportSave = null, reportSaveError = '' } = {}) => ({
    showAiError: Boolean(aiError),
    showReportSaveError: shouldShowReportSaveError(pendingReportSave, reportSaveError),
  })

  assert.deepEqual(visibility({ aiError: 'single AI failed' }), {
    showAiError: true,
    showReportSaveError: false,
  })
  assert.deepEqual(visibility({
    aiError: 'single AI failed',
    pendingReportSave: { reportId: 'single-pending' },
    reportSaveError: '报告保存失败，请重试',
  }), {
    showAiError: true,
    showReportSaveError: true,
  })
  assert.deepEqual(visibility({
    pendingReportSave: { reportId: 'single-ai-success-pending' },
    reportSaveError: '报告保存失败，请重试',
  }), {
    showAiError: false,
    showReportSaveError: true,
  })
  assert.deepEqual(visibility({ aiError: 'matrix AI failed' }), {
    showAiError: true,
    showReportSaveError: false,
  })
  assert.deepEqual(visibility({
    aiError: 'matrix AI failed',
    pendingReportSave: { reportId: 'matrix-pending' },
    reportSaveError: '报告保存失败，请重试',
  }), {
    showAiError: true,
    showReportSaveError: true,
  })
  assert.deepEqual(visibility({
    pendingReportSave: { reportId: 'ordinary-pending' },
    reportSaveError: '报告保存失败，请重试',
  }), {
    showAiError: false,
    showReportSaveError: true,
  })
  assert.deepEqual(visibility(), {
    showAiError: false,
    showReportSaveError: false,
  })
})

test('weekly workbenches keep AI and save errors in their existing surfaces', async () => {
  const source = await readFile(new URL('../features/weekly/WeeklyReportPage.jsx', import.meta.url), 'utf8')
  const status = await readFile(new URL('../components/GenerationTaskStatus.jsx', import.meta.url), 'utf8')
  assert.match(source, /<GenerationTaskStatus/)
  assert.match(source, /role="status"/)
  assert.match(status, /task.error.userMessage/)
  assert.match(status, /role="alert"/)

})
