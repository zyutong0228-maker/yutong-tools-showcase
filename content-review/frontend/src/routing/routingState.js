import { createTimeRange } from '../application/timeRange.js'

const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/
const REPORT_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i
const DEFAULT_TIMEZONE = 'Asia/Shanghai'

const SCHEMAS = Object.freeze({
  dashboard: { defaultPeriod: '7d', periods: ['7d', '14d', '30d', 'all', 'custom'] },
  overview: { defaultPeriod: '7d', periods: ['7d', '14d', '30d', 'all'], tabs: ['all', 'leading', 'optimize'], defaultTab: 'all' },
  content: {
    defaultPeriod: 'all',
    periods: ['7d', '14d', '30d', 'all', 'custom'],
    sorts: ['views', 'views-asc', 'likes', 'likes-asc', 'saves', 'saves-asc', 'comments', 'comments-asc', 'engagement', 'engagement-asc', 'cover_click_rate', 'cover_click_rate-asc', 'publish_date', 'publish_date-asc'],
    defaultSort: 'views',
  },
  import: { defaultPeriod: 'all', periods: ['all'], tabs: ['excel', 'weekly', 'materials', 'content'], defaultTab: 'excel' },
  materialsLegacy: { defaultPeriod: 'all', periods: ['all'] },
  accounts: { defaultPeriod: 'all', periods: ['all'] },
  weekly: { defaultPeriod: '7d', periods: ['7d', '30d', 'custom'] },
  weeklySingle: { defaultPeriod: '7d', periods: ['7d', '30d', 'custom'], allowReportId: true },
  weeklyMatrix: { defaultPeriod: '7d', periods: ['7d', '30d', 'custom'], tabs: ['overview', 'hits', 'opportunities', 'accounts', 'actions'], defaultTab: 'overview', allowReportId: true },
  reportHistory: { defaultPeriod: 'all', periods: ['all'] },
  diagnosis: { defaultPeriod: 'all', periods: ['all'] },
})

const SERIALIZATION_ORDER = ['account', 'note', 'reportId', 'taskId', 'period', 'from', 'to', 'tab', 'sort', 'page', 'q', 'filter', 'accounts']

function schemaFor(routeKey) {
  return SCHEMAS[routeKey] || SCHEMAS.dashboard
}

function parsePositiveInteger(value) {
  if (!/^\d+$/.test(String(value || ''))) return null
  const parsed = Number.parseInt(value, 10)
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null
}

export function isDateKey(value) {
  if (!DATE_PATTERN.test(String(value || ''))) return false
  const [year, month, day] = value.split('-').map(Number)
  const date = new Date(year, month - 1, day)
  return date.getFullYear() === year && date.getMonth() === month - 1 && date.getDate() === day
}

function parseAccountIds(value, invalid) {
  if (!value) return []
  const ids = value.split(',').map(parsePositiveInteger)
  if (ids.some(id => id === null)) {
    invalid.push('accounts')
    return []
  }
  return [...new Set(ids)].sort((a, b) => a - b)
}

export function parseRouteSearch(search, routeKey) {
  const schema = schemaFor(routeKey)
  const params = new URLSearchParams(search)
  const invalid = []
  const hasAccountParam = params.has('account')
  const hasNoteParam = params.has('note')
  const accountId = hasAccountParam ? parsePositiveInteger(params.get('account')) : null
  const noteId = hasNoteParam ? parsePositiveInteger(params.get('note')) : null
  const taskId = REPORT_ID_PATTERN.test(params.get('taskId') || '') ? params.get('taskId').toLowerCase() : ''
  const requestedReportId = params.get('reportId') || ''
  const reportId = schema.allowReportId && REPORT_ID_PATTERN.test(requestedReportId) ? requestedReportId.toLowerCase() : ''
  if (hasAccountParam && accountId === null) invalid.push('account')
  if (hasNoteParam && noteId === null) invalid.push('note')
  if (params.has('reportId') && !reportId) invalid.push('reportId')

  const requestedPeriod = params.get('period') || schema.defaultPeriod
  const from = params.get('from') || ''
  const to = params.get('to') || ''
  let period = schema.periods.includes(requestedPeriod) ? requestedPeriod : schema.defaultPeriod
  if (!schema.periods.includes(requestedPeriod)) invalid.push('period')
  if (period === 'custom' && (!isDateKey(from) || !isDateKey(to) || from > to)) {
    period = schema.defaultPeriod
    invalid.push('period')
  }

  const requestedTab = params.get('tab') || schema.defaultTab || ''
  const tab = !schema.tabs || schema.tabs.includes(requestedTab) ? requestedTab : (schema.defaultTab || '')
  if (params.has('tab') && schema.tabs && !schema.tabs.includes(requestedTab)) invalid.push('tab')

  const requestedSort = params.get('sort') || schema.defaultSort || ''
  const sort = !schema.sorts || schema.sorts.includes(requestedSort) ? requestedSort : (schema.defaultSort || '')
  if (params.has('sort') && schema.sorts && !schema.sorts.includes(requestedSort)) invalid.push('sort')

  const requestedPage = params.has('page') ? parsePositiveInteger(params.get('page')) : 1
  const page = requestedPage || 1
  if (params.has('page') && requestedPage === null) invalid.push('page')

  return {
    accountId,
    noteId,
    reportId,
    taskId,
    hasAccountParam,
    hasNoteParam,
    period,
    from: period === 'custom' ? from : '',
    to: period === 'custom' ? to : '',
    tab,
    sort,
    page,
    query: params.get('q') || '',
    filter: params.get('filter') || '',
    accountIds: parseAccountIds(params.get('accounts'), invalid),
    invalid: [...new Set(invalid)],
  }
}

function setIf(search, key, value, include = true) {
  if (!include || value == null || value === '') return
  search.set(key, String(value))
}

export function serializeRouteSearch(state, routeKey) {
  const schema = schemaFor(routeKey)
  const search = new URLSearchParams()
  setIf(search, 'account', state.accountId)
  setIf(search, 'note', state.noteId)
  setIf(search, 'reportId', state.reportId, schema.allowReportId)
  setIf(search, 'taskId', state.taskId, ['weekly', 'weeklySingle', 'weeklyMatrix', 'dashboard', 'diagnosis'].includes(routeKey))
  setIf(search, 'period', state.period, state.period && state.period !== schema.defaultPeriod)
  setIf(search, 'from', state.from, state.period === 'custom')
  setIf(search, 'to', state.to, state.period === 'custom')
  setIf(search, 'tab', state.tab, state.tab && state.tab !== schema.defaultTab)
  setIf(search, 'sort', state.sort, state.sort && state.sort !== schema.defaultSort)
  setIf(search, 'page', state.page, Number(state.page) > 1)
  setIf(search, 'q', state.query)
  setIf(search, 'filter', state.filter)
  setIf(search, 'accounts', (state.accountIds || []).join(','), (state.accountIds || []).length > 0)
  const canonical = new URLSearchParams()
  SERIALIZATION_ORDER.forEach(key => {
    if (search.has(key)) canonical.set(key, search.get(key))
  })
  const value = canonical.toString()
  return value ? `?${value}` : ''
}

export function normalizeRouteSearch(search, routeKey) {
  return serializeRouteSearch(parseRouteSearch(search, routeKey), routeKey)
}

export function updateRouteSearch(search, patch, routeKey) {
  const current = parseRouteSearch(search, routeKey)
  return serializeRouteSearch({ ...current, ...patch, invalid: [] }, routeKey)
}

export function buildLegacyMaterialsRedirectSearch(search) {
  const legacyState = parseRouteSearch(search, 'materialsLegacy')
  return serializeRouteSearch({ ...legacyState, tab: 'materials', invalid: [] }, 'import')
}

export function resolveAccountSelection({ routeState, accounts, storedAccountId }) {
  const hasAccount = id => accounts.some(account => String(account.id) === String(id))
  if (routeState.hasAccountParam) {
    if (routeState.accountId != null && hasAccount(routeState.accountId)) {
      return { accountId: routeState.accountId, source: 'url', normalize: false }
    }
    return { accountId: null, source: 'invalid-url', normalize: true }
  }
  if (storedAccountId != null && hasAccount(storedAccountId)) {
    return { accountId: Number(storedAccountId), source: 'stored', normalize: true }
  }
  return { accountId: null, source: 'empty', normalize: false }
}

export function toTimeRange(routeState, { anchor = new Date(), timezone = DEFAULT_TIMEZONE } = {}) {
  if (routeState.period === 'all') return createTimeRange('all', { timezone })
  if (routeState.period === 'custom') {
    return createTimeRange('custom', { dateFrom: routeState.from, dateTo: routeState.to, timezone })
  }
  return createTimeRange(`${Number.parseInt(routeState.period, 10)}days`, { anchor, timezone })
}

export function shouldBlockNavigation(isDirty, currentLocation, nextLocation) {
  if (!isDirty) return false
  if (nextLocation.state?.routeStateUpdate === true) return false
  const current = `${currentLocation.pathname}${currentLocation.search || ''}${currentLocation.hash || ''}`
  const next = `${nextLocation.pathname}${nextLocation.search || ''}${nextLocation.hash || ''}`
  return current !== next
}
