const REPORT_DEFAULTS = Object.freeze({
  timeRange: 'week',
  customStart: '',
  customEnd: '',
  includeNotes: true,
  includeProblemNotes: true,
  includeDetail: true,
  includeActions: true,
  tone: 'direct',
  generationMode: 'local',
})

function normalizeAccountIds(accountIds = []) {
  return [...new Set(accountIds.map(Number).filter(Number.isFinite))].sort((a, b) => a - b)
}

function comparableConfiguration(value) {
  const { dirty: _dirty, ...configuration } = value
  return JSON.stringify(configuration)
}

export function createReportConfiguration(scope = 'single', overrides = {}) {
  return {
    ...REPORT_DEFAULTS,
    ...overrides,
    scope: scope === 'matrix' ? 'matrix' : 'single',
    accountId: overrides.accountId ?? null,
    accountIds: normalizeAccountIds(overrides.accountIds),
    dirty: false,
  }
}

export function updateReportConfiguration(current, patch) {
  const next = {
    ...current,
    ...patch,
    accountIds: patch.accountIds ? normalizeAccountIds(patch.accountIds) : current.accountIds,
  }
  return {
    ...next,
    dirty: current.dirty || comparableConfiguration(current) !== comparableConfiguration(next),
  }
}

export function commitReportConfiguration(configuration) {
  return { ...configuration, dirty: false }
}

export function toReportConfigurationSnapshot(configuration) {
  return {
    modules: {
      keyData: true,
      topNotes: configuration.includeNotes,
      problemNotes: configuration.includeProblemNotes,
      detail: configuration.includeDetail,
      actions: configuration.includeActions,
    },
    tone: configuration.tone,
    generation: { mode: configuration.generationMode },
  }
}

export function orchestrateLocalReport({ scope, buildReport, buildPersistence }) {
  const report = buildReport()
  return {
    scope: scope === 'matrix' ? 'matrix' : 'single',
    view: scope === 'matrix' ? 'matrix' : 'single',
    report,
    persistence: buildPersistence(report),
  }
}

function isRejectedSnapshot(error) {
  return error?.status === 400 || error?.status === 422
}

export async function saveReportSnapshot(persistence, {
  createReport,
  completeReport,
  failReport,
  onReportId,
} = {}) {
  let reportId = persistence.reportId || null
  try {
    if (!reportId) {
      const created = await createReport(persistence.create)
      reportId = created.reportId
      onReportId?.(reportId)
    }
    await completeReport(reportId, persistence.complete)
    return {
      ok: true,
      status: 'saved',
      reportId,
      pending: null,
      error: '',
      dirty: false,
    }
  } catch (error) {
    if (reportId && isRejectedSnapshot(error) && failReport) {
      try {
        await failReport(reportId, {
          code: 'snapshot_save_failed',
          message: '报告快照未通过安全或大小校验',
          category: 'persistence',
        })
        reportId = null
      } catch {
        // Keep the generating id so a network retry can complete the same record.
      }
    }
    return {
      ok: false,
      status: 'error',
      reportId,
      pending: { ...persistence, reportId },
      error: error?.userMessage || '报告保存失败，请重试',
      dirty: true,
    }
  }
}

export async function saveFailedReportRecord(createPayload, errorState, {
  createReport,
  failReport,
} = {}) {
  try {
    const created = await createReport(createPayload)
    await failReport(created.reportId, {
      code: 'ai_generation_failed',
      message: errorState?.message || 'AI 报告生成失败，请稍后重试',
      category: 'ai_generation',
    })
    return true
  } catch {
    return false
  }
}

export function createAiResultPersistenceCallback(saveReport) {
  return persistence => saveReport(persistence)
}

export function shouldShowReportSaveError(pendingReportSave, reportSaveError) {
  return Boolean(pendingReportSave && reportSaveError)
}

export function buildReportDetailRoute(reportId) {
  return `/reports/${encodeURIComponent(reportId)}`
}

export function loadReportDetail(reportId, { getReport, signal, force = false } = {}) {
  return getReport(reportId, { signal, force, includeArchived: true })
}

export function createReportListFilters({
  page = 1,
  pageSize = 10,
  reportType,
  accountId,
  status,
  createdFrom,
  createdTo,
} = {}) {
  return {
    page: Math.max(1, Number(page) || 1),
    pageSize: Math.min(100, Math.max(1, Number(pageSize) || 10)),
    accountId: accountId === '' || accountId == null ? undefined : Number(accountId),
    reportType: reportType || undefined,
    status: status || undefined,
    createdFrom: createdFrom || undefined,
    createdTo: createdTo || undefined,
  }
}

export async function runReportArchiveOperation(report, {
  archiveReport,
  restoreReport,
  reload,
} = {}) {
  if (report.status === 'archived') await restoreReport(report.reportId)
  else await archiveReport(report.reportId)
  await reload?.()
}

function safeFilenamePart(value, fallback = '报告') {
  return String(value || '').replace(/[\\/?%*:|"<>#]/g, '').trim() || fallback
}

export function createCurrentMarkdownExport({ title, dateFrom = '', dateTo = '', markdown = '', filename = '' }) {
  return {
    format: 'markdown',
    content: markdown,
    filename: filename || `${safeFilenamePart(title)}_${dateFrom}_${dateTo}.md`,
    mimeType: 'text/markdown;charset=utf-8',
  }
}

export function createSnapshotMarkdownExport(report) {
  return createCurrentMarkdownExport({
    title: report?.title,
    dateFrom: report?.period?.dateFrom,
    dateTo: report?.period?.dateTo,
    markdown: report?.contentSnapshot?.markdown || '',
  })
}

export function downloadMarkdownExport(exported, browser = globalThis) {
  if (!exported?.content || !exported?.filename) return false
  const blob = new browser.Blob([exported.content], { type: exported.mimeType })
  const url = browser.URL.createObjectURL(blob)
  const anchor = browser.document.createElement('a')
  anchor.href = url
  anchor.download = exported.filename
  browser.document.body.appendChild(anchor)
  anchor.click()
  browser.document.body.removeChild(anchor)
  browser.URL.revokeObjectURL(url)
  return true
}
