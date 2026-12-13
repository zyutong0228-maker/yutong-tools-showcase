import test from 'node:test'
import assert from 'node:assert/strict'
import {
  APP_ROUTES,
  DEFAULT_ROUTE_PATH,
  getPathForPage,
  getRouteByPath,
} from './routes.js'
import {
  buildLegacyMaterialsRedirectSearch,
  normalizeRouteSearch,
  parseRouteSearch,
  resolveAccountSelection,
  serializeRouteSearch,
  shouldBlockNavigation,
  toTimeRange,
  updateRouteSearch,
} from './routingState.js'
import { isBackendOwnedPath } from './spaFallback.js'

test('root redirects canonically and every major path has one page mapping', () => {
  assert.equal(DEFAULT_ROUTE_PATH, '/dashboard')
  assert.deepEqual(
    APP_ROUTES.map(route => route.path),
    ['/dashboard', '/overview', '/content', '/import', '/materials', '/accounts', '/weekly', '/weekly/single', '/weekly/matrix', '/reports', '/diagnosis'],
  )
  assert.equal(getRouteByPath('/content')?.page, 'content')
  assert.equal(getRouteByPath('/missing'), null)
  assert.equal(getPathForPage('matrixOverview'), '/overview')
  assert.equal(getPathForPage('notes'), '/content')
  assert.equal(getPathForPage('materials'), '/import')
  assert.equal(getPathForPage('contentCompletion'), '/import')
  assert.equal(getRouteByPath('/materials')?.page, 'materialsLegacy')
  assert.equal(getRouteByPath('/materials')?.navKey, 'import')
  assert.equal(getPathForPage('reportHistory'), '/reports')
})

test('route search parsing and serialization are stable and canonical', () => {
  const parsed = parseRouteSearch('?sort=views&page=3&account=9&period=14d', 'content')
  assert.equal(parsed.accountId, 9)
  assert.equal(parsed.period, '14d')
  assert.equal(parsed.sort, 'views')
  assert.equal(parsed.page, 3)
  assert.equal(serializeRouteSearch(parsed, 'content'), '?account=9&period=14d&page=3')
  assert.equal(
    normalizeRouteSearch('?page=3&period=14d&sort=views&account=9', 'content'),
    '?account=9&period=14d&page=3',
  )
})

test('invalid parameters are removed or safely downgraded', () => {
  const parsed = parseRouteSearch('?account=name&note=-2&period=custom&from=2026-07-01&page=0&sort=unknown', 'content')
  assert.equal(parsed.accountId, null)
  assert.equal(parsed.noteId, null)
  assert.equal(parsed.period, 'all')
  assert.equal(parsed.page, 1)
  assert.equal(parsed.sort, 'views')
  assert.deepEqual(parsed.invalid, ['account', 'note', 'period', 'sort', 'page'])
  assert.equal(serializeRouteSearch(parsed, 'content'), '')
})

test('preset and custom periods restore the unified time range shape', () => {
  const anchor = new Date(2026, 6, 12)
  assert.deepEqual(toTimeRange(parseRouteSearch('?period=7d', 'dashboard'), { anchor }), {
    preset: '7days', dateFrom: '2026-07-06', dateTo: '2026-07-12', timezone: 'Asia/Shanghai', label: '近7天', inclusive: true,
  })
  assert.deepEqual(toTimeRange(parseRouteSearch('?period=custom&from=2026-07-02&to=2026-07-09', 'dashboard'), { anchor }), {
    preset: 'custom', dateFrom: '2026-07-02', dateTo: '2026-07-09', timezone: 'Asia/Shanghai', label: '自定义', inclusive: true,
  })
  assert.equal(parseRouteSearch('?period=custom&from=2026-07-02', 'dashboard').period, '7d')
  assert.equal(parseRouteSearch('?period=custom&from=2026-07-12&to=2026-07-02', 'dashboard').period, '7d')
})

test('account selection uses valid stable IDs and rejects stale links', () => {
  const accounts = [{ id: 1, name: 'A' }, { id: 2, name: 'B' }]
  assert.deepEqual(resolveAccountSelection({ routeState: parseRouteSearch('?account=2', 'dashboard'), accounts, storedAccountId: 1 }), {
    accountId: 2, source: 'url', normalize: false,
  })
  assert.deepEqual(resolveAccountSelection({ routeState: parseRouteSearch('?account=99', 'dashboard'), accounts, storedAccountId: 1 }), {
    accountId: null, source: 'invalid-url', normalize: true,
  })
  assert.deepEqual(resolveAccountSelection({ routeState: parseRouteSearch('', 'dashboard'), accounts, storedAccountId: 1 }), {
    accountId: 1, source: 'stored', normalize: true,
  })
})

test('note links, tabs, arrays and updates have deterministic rules', () => {
  const parsed = parseRouteSearch('?note=42&tab=hits&accounts=9,2,9,4', 'weeklyMatrix')
  assert.equal(parsed.noteId, 42)
  assert.equal(parsed.tab, 'hits')
  assert.deepEqual(parsed.accountIds, [2, 4, 9])
  assert.equal(serializeRouteSearch(parsed, 'weeklyMatrix'), '?note=42&tab=hits&accounts=2%2C4%2C9')
  assert.equal(updateRouteSearch('?account=1&page=2', { accountId: 2 }, 'content'), '?account=2&page=2')
  assert.equal(updateRouteSearch('?account=1&page=2', { page: 1 }, 'content'), '?account=1')
  assert.equal(
    updateRouteSearch('?account=1&note=42&tab=materials', { accountId: 2, noteId: null }, 'import'),
    '?account=2&tab=materials',
  )
})

test('matrix weekly route preserves the historical opportunity tab and report snapshot identity', () => {
  const reportId = '78898f53-4a76-4c60-a3a6-54545e4eb4f6'
  const parsed = parseRouteSearch(`?reportId=${reportId}&tab=opportunities&accounts=3,2`, 'weeklyMatrix')

  assert.equal(parsed.reportId, reportId)
  assert.equal(parsed.tab, 'opportunities')
  assert.equal(serializeRouteSearch(parsed, 'weeklyMatrix'), `?reportId=${reportId}&tab=opportunities&accounts=2%2C3`)
})

test('single weekly report ids survive refresh without creating a new route', () => {
  const reportId = '9cc12775-a199-4e69-8c34-6ba7bb324a31'
  const parsed = parseRouteSearch(`?account=2&reportId=${reportId}`, 'weeklySingle')
  assert.equal(parsed.reportId, reportId)
  assert.equal(serializeRouteSearch(parsed, 'weeklySingle'), `?account=2&reportId=${reportId}`)
  assert.equal(parseRouteSearch(`?reportId=${reportId}`, 'weekly').reportId, '')
  assert.equal(normalizeRouteSearch('?reportId=invalid', 'weeklySingle'), '')
})

test('content completion keeps account note and tab state across direct and legacy links', () => {
  const direct = parseRouteSearch('?account=2&note=10106&tab=materials', 'import')
  assert.equal(direct.accountId, 2)
  assert.equal(direct.noteId, 10106)
  assert.equal(direct.tab, 'materials')
  assert.equal(serializeRouteSearch(direct, 'import'), '?account=2&note=10106&tab=materials')

  const structuredImport = parseRouteSearch('?account=2&tab=content', 'import')
  assert.equal(structuredImport.tab, 'content')
  assert.equal(serializeRouteSearch(structuredImport, 'import'), '?account=2&tab=content')

  const invalid = parseRouteSearch('?account=2&tab=unknown', 'import')
  assert.equal(invalid.tab, 'excel')
  assert.deepEqual(invalid.invalid, ['tab'])
  assert.equal(serializeRouteSearch(invalid, 'import'), '?account=2')

  assert.equal(
    buildLegacyMaterialsRedirectSearch('?note=10106&q=%E6%9C%9F%E6%9C%AB&account=2'),
    '?account=2&note=10106&tab=materials&q=%E6%9C%9F%E6%9C%AB',
  )
  assert.equal(buildLegacyMaterialsRedirectSearch('?account=name&note=-2'), '?tab=materials')
})

test('navigation guard only blocks real location changes while dirty', () => {
  const current = { pathname: '/import', search: '?account=1&tab=excel', hash: '' }
  assert.equal(shouldBlockNavigation(false, current, { pathname: '/content', search: '', hash: '' }), false)
  assert.equal(shouldBlockNavigation(true, current, current), false)
  assert.equal(shouldBlockNavigation(true, current, { pathname: '/import', search: '?account=1&tab=content', hash: '', state: { routeStateUpdate: true } }), false)
  assert.equal(shouldBlockNavigation(true, current, { pathname: '/content', search: '', hash: '' }), true)
})

test('navigation guard treats any hash change as a real location change', () => {
  const current = { pathname: '/import', search: '?account=1&tab=excel', hash: '' }
  // baseline-pinned: 同 path+search 仅 hash 不同也拦截（视作真实位置变化），现状如此，待决
  assert.equal(shouldBlockNavigation(true, current, { pathname: '/import', search: '?account=1&tab=excel', hash: '#anchor' }), true)
  assert.equal(shouldBlockNavigation(true, current, { pathname: '/import', search: '?account=1&tab=excel', hash: '' }), false)
  assert.equal(shouldBlockNavigation(false, current, { pathname: '/import', search: '?account=1&tab=excel', hash: '#anchor' }), false)
})

test('account selection falls back to empty when the URL has no account and the stored id is invalid', () => {
  const accounts = [{ id: 1, name: 'A' }, { id: 2, name: 'B' }]
  assert.deepEqual(resolveAccountSelection({ routeState: parseRouteSearch('', 'dashboard'), accounts, storedAccountId: 99 }), {
    accountId: null, source: 'empty', normalize: false,
  })
  assert.deepEqual(resolveAccountSelection({ routeState: parseRouteSearch('', 'dashboard'), accounts, storedAccountId: null }), {
    accountId: null, source: 'empty', normalize: false,
  })
  assert.deepEqual(resolveAccountSelection({ routeState: parseRouteSearch('?account=', 'dashboard'), accounts, storedAccountId: 1 }), {
    accountId: null, source: 'invalid-url', normalize: true,
  })
})

test('SPA fallback leaves backend owned paths outside the frontend router', () => {
  assert.equal(isBackendOwnedPath('/api/accounts'), true)
  assert.equal(isBackendOwnedPath('/health'), true)
  assert.equal(isBackendOwnedPath('/downloads/report.xlsx'), true)
  assert.equal(isBackendOwnedPath('/dashboard'), false)
  assert.equal(isBackendOwnedPath('/assets/index.js'), false)
})
