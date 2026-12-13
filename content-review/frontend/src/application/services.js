import { apiRequest, apiJsonResponse } from '../api.js'
import { createRequestKey } from './requestKey.js'
import { resourceCache } from './resourceCache.js'
import { CACHE_TAGS, invalidateAfterMutation } from './invalidation.js'

const TTL = Object.freeze({ accounts: 60_000, dashboard: 20_000, notes: 20_000, weekly: 30_000, matrix: 20_000, reportList: 30_000, reportDetail: 300_000, reportPending: 2_000 })

function queryString(params) {
  const search = new URLSearchParams()
  Object.entries(params).sort(([a], [b]) => a.localeCompare(b)).forEach(([key, value]) => {
    if (value == null || value === '') return
    if (Array.isArray(value)) value.forEach(item => search.append(key, item))
    else search.set(key, String(value))
  })
  const value = search.toString()
  return value ? `?${value}` : ''
}

function cached(resource, params, loader, options) {
  const key = createRequestKey(resource, params)
  return resourceCache.load(key, loader, options)
}

export const requestKeys = {
  accounts: () => createRequestKey('accounts'),
  dashboard: accountId => createRequestKey('dashboard', { accountId }),
  notes: params => createRequestKey('notes', params),
  weekly: () => createRequestKey('weekly'),
  matrix: params => createRequestKey('matrix', params),
  dashboardBundle: accountId => createRequestKey('dashboard_bundle', { accountId }),
  weeklySingle: accountId => createRequestKey('weekly_single', { accountId }),
  reportList: filters => createRequestKey('report:list', filters),
  reportDetail: reportId => createRequestKey('report:detail', { reportId }),
}

export function getAccounts({ signal, force = false } = {}) {
  return cached('accounts', {}, ({ signal: sharedSignal }) => apiRequest('/api/accounts', { signal: sharedSignal }).then(data => data.accounts || []), {
    ttl: TTL.accounts, tags: [CACHE_TAGS.ACCOUNTS], signal, force,
  })
}

export const getNote = (id, { signal } = {}) => apiRequest(`/api/notes/${encodeURIComponent(id)}`, { signal }).then(data => data.note)

export function getNotes(params = {}, { signal, force = false } = {}) {
  const apiParams = {
    account_id: params.accountId,
    sort_by: params.sort || params.sortBy,
    sort_order: params.sortOrder,
    limit: params.limit,
    page: params.page,
    page_size: params.pageSize,
    start_date: params.dateFrom,
    end_date: params.dateTo,
  }
  return cached('notes', params, ({ signal: sharedSignal }) => apiRequest(`/api/notes${queryString(apiParams)}`, {
    signal: sharedSignal,
    cache: force ? 'no-store' : 'default',
  }).then(data => data.notes || []), {
    ttl: TTL.notes,
    tags: [CACHE_TAGS.NOTES, ...(params.forDiagnosis ? [CACHE_TAGS.DIAGNOSIS] : [])],
    scope: { accountId: params.accountId }, signal, force,
  })
}

export function getDashboard(accountId, { signal, force = false } = {}) {
  return cached('dashboard', { accountId }, ({ signal: sharedSignal }) => apiRequest(`/api/dashboard${queryString({ account_id: accountId })}`, { signal: sharedSignal }), {
    ttl: TTL.dashboard, tags: [CACHE_TAGS.DASHBOARD], scope: { accountId }, signal, force,
  })
}

export function getWeekly({ signal, force = false } = {}) {
  return cached('weekly', {}, ({ signal: sharedSignal }) => apiRequest('/api/weekly', { signal: sharedSignal }).then(data => data.data || []), {
    ttl: TTL.weekly, tags: [CACHE_TAGS.WEEKLY, CACHE_TAGS.WEEKLY_REPORT], signal, force,
  })
}

export function getDailyTrend(days = 365, { signal, force = false } = {}) {
  return cached('daily_trend', { days }, ({ signal: sharedSignal }) => apiRequest(`/api/daily_trend${queryString({ days })}`, { signal: sharedSignal }).then(data => data.data || []), {
    ttl: TTL.matrix, tags: [CACHE_TAGS.MATRIX], signal, force,
  })
}

export async function getDashboardBundle(accountId, options = {}) {
  const [dashboard, weekly, notes] = await Promise.all([
    getDashboard(accountId, options),
    getWeekly(options),
    getNotes({ sort: 'publish_date', limit: 5000 }, options),
  ])
  return { dashboard, weekly, notes }
}

export async function getMatrixOverview(options = {}) {
  const [notes, dailyTrend] = await Promise.all([
    getNotes({ limit: 5000 }, options),
    getDailyTrend(365, options),
  ])
  return { notes, dailyTrend }
}

export async function getSingleWeeklyData(accountId, options = {}) {
  const [dashboard, weekly, notes] = await Promise.all([
    getDashboard(accountId, options),
    getWeekly(options),
    getNotes({ accountId, sort: 'views', limit: 500 }, options),
  ])
  return { dashboard, weekly, notes }
}

export function getWeeklyInsight(params, { signal } = {}) {
  return apiRequest(`/api/insight${queryString(params)}`, { signal })
}

export function optimizeWeeklyReport(body, { signal } = {}) {
  return apiRequest('/api/weekly/optimize', {
    method: 'POST', signal,
    timeoutMs: 130_000,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export async function mutateJson(path, { method = 'POST', body, mutation, accountId, signal } = {}) {
  try {
    const data = await apiRequest(path, {
      method, signal,
      headers: { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    invalidateAfterMutation(resourceCache, mutation, { accountId, reportId: body?.reportId, success: true })
    return data
  } catch (error) {
    invalidateAfterMutation(resourceCache, mutation, { accountId, reportId: body?.reportId, success: false })
    throw error
  }
}

export function markMutationSuccess(mutation, accountId = null) {
  invalidateAfterMutation(resourceCache, mutation, { accountId, success: true })
}

export function getMaterialTarget(accountId, noteId, { signal } = {}) {
  return apiRequest(`/api/materials/target${queryString({ account_id: accountId, note_id: noteId })}`, {
    signal,
    cache: 'no-store',
  })
}

export function previewManualMaterial(body, { signal } = {}) {
  return apiRequest('/api/materials/manual/preview', {
    method: 'POST',
    signal,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export function previewStructuredMaterial(formData, { signal } = {}) {
  return apiRequest('/api/materials/structured/preview', { method: 'POST', signal, body: formData })
}

export function previewCoverMaterial(formData, { signal } = {}) {
  return apiRequest('/api/materials/cover/preview', { method: 'POST', signal, body: formData })
}

export function previewBodyImageOcr(formData, { signal, timeoutMs = 120_000 } = {}) {
  return apiRequest('/api/materials/body-images/ocr-preview', {
    method: 'POST',
    signal,
    timeoutMs,
    body: formData,
  })
}

export async function confirmMaterialPreview(body, { signal } = {}) {
  const result = await apiRequest('/api/materials/confirm', {
    method: 'POST',
    signal,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  markMutationSuccess('note_content_update', body.account_id)
  return result
}

export function getReports(filters = {}, { signal, force = false } = {}) {
  const apiParams = {
    page: filters.page,
    page_size: filters.pageSize,
    report_type: filters.reportType,
    account_id: filters.accountId,
    status: filters.status,
    created_from: filters.createdFrom,
    created_to: filters.createdTo,
  }
  return cached('report:list', filters, ({ signal: sharedSignal }) => apiRequest(`/api/reports${queryString(apiParams)}`, { signal: sharedSignal }), {
    ttl: TTL.reportList, tags: [CACHE_TAGS.REPORT_LIST], signal, force,
  })
}

export function getReport(reportId, { signal, force = false, includeArchived = true } = {}) {
  return cached('report:detail', { reportId }, ({ signal: sharedSignal }) => apiRequest(`/api/reports/${encodeURIComponent(reportId)}${queryString({ include_archived: includeArchived })}`, { signal: sharedSignal }).then(data => data.report), {
    ttl: report => report?.status === 'completed' || report?.status === 'archived' ? TTL.reportDetail : TTL.reportPending,
    tags: [CACHE_TAGS.REPORT_DETAIL], scope: { reportId }, signal, force,
  })
}

export function createReport(body, options = {}) {
  return mutateJson('/api/reports', { body, mutation: 'report_create', signal: options.signal }).then(data => data.report)
}

export function completeReport(reportId, snapshots, options = {}) {
  return mutateJson(`/api/reports/${encodeURIComponent(reportId)}/complete`, {
    body: { ...snapshots, reportId }, mutation: 'report_complete', signal: options.signal,
  }).then(data => data.report)
}

export function failReport(reportId, error, options = {}) {
  return mutateJson(`/api/reports/${encodeURIComponent(reportId)}/fail`, {
    body: { error, reportId }, mutation: 'report_fail', signal: options.signal,
  }).then(data => data.report)
}

export function archiveReport(reportId, options = {}) {
  return mutateJson(`/api/reports/${encodeURIComponent(reportId)}/archive`, {
    body: { reportId }, mutation: 'report_archive', signal: options.signal,
  }).then(data => data.report)
}

export function restoreReport(reportId, options = {}) {
  return mutateJson(`/api/reports/${encodeURIComponent(reportId)}/restore`, {
    body: { reportId }, mutation: 'report_restore', signal: options.signal,
  }).then(data => data.report)
}

export function getSingleLocalSummary(accountId, period, { signal } = {}) {
  return apiRequest(`/api/reports/single-local/preview-summary${queryString({
    account_id: accountId, period_mode: period.mode,
    custom_start: period.dateFrom, custom_end: period.dateTo,
  })}`, { signal })
}

export async function generateSingleLocalReport(body, { signal } = {}) {
  const result = await apiRequest('/api/reports/single-local/generate', {
    method: 'POST', signal, headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (result.saved) invalidateAfterMutation(resourceCache, 'report_complete', { reportId: result.report.reportId, success: true })
  return result
}

// Import commands intentionally never use the query cache or automatic retry.
// Keep preview validation bodies available to the UI (row-level and expired-receipt errors).
export const uploadImport = (kind, body) => apiJsonResponse({
  metrics: '/api/ocr', textOcr: '/api/ocr/text', excel: '/api/import/excel/preview',
}[kind], { method: 'POST', body })
export const previewTextImport = body => apiJsonResponse('/api/import/text/preview', {
  method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body,
})
export const recognizeImageUrls = body => apiJsonResponse('/api/ocr/url-batch', {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
})
export async function confirmNoteImport(body, mutation) {
  const response = await apiJsonResponse('/api/import/confirm', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
  if (response.ok) markMutationSuccess(mutation, body.account_id)
  return response
}
export async function saveWeeklyImport(body) {
  const response = await apiJsonResponse('/api/weekly', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
  if (response.ok) markMutationSuccess('weekly_import', body.account_id)
  return response
}
export const getImportBatches = accountId => apiRequest(`/api/import/batches${queryString({ account_id: accountId })}`)
export const getImportBatch = (id, accountId) => apiRequest(`/api/import/batches/${encodeURIComponent(id)}${queryString({ account_id: accountId })}`)

export async function getSpaceSettings(isAdmin, { signal } = {}) {
  const [removed, users] = await Promise.all([
    apiRequest('/api/removed', { signal }),
    isAdmin ? apiRequest('/api/auth/users', { signal }) : { users: [] },
  ])
  return { removed: removed.items, users: users.users }
}
export const sendSpaceCommand = (path, method, body) => mutateJson(path, { method, body })
