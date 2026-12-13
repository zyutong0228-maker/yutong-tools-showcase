export const DEFAULT_ROUTE_PATH = '/dashboard'

export const APP_ROUTES = Object.freeze([
  { path: '/dashboard', page: 'dashboard', navKey: 'dashboard' },
  { path: '/overview', page: 'overview', navKey: 'matrixOverview' },
  { path: '/content', page: 'content', navKey: 'notes' },
  { path: '/import', page: 'import', navKey: 'import' },
  { path: '/materials', page: 'materialsLegacy', navKey: 'import' },
  { path: '/accounts', page: 'accounts', navKey: 'accounts' },
  { path: '/weekly', page: 'weekly', navKey: 'weekly' },
  { path: '/weekly/single', page: 'weeklySingle', navKey: 'weekly' },
  { path: '/weekly/matrix', page: 'weeklyMatrix', navKey: 'weekly' },
  { path: '/reports', page: 'reportHistory', navKey: 'weekly' },
  { path: '/diagnosis', page: 'diagnosis', navKey: 'analysis' },
])

const PATH_BY_PAGE = Object.freeze({
  dashboard: '/dashboard',
  matrixOverview: '/overview',
  overview: '/overview',
  notes: '/content',
  content: '/content',
  import: '/import',
  materials: '/import',
  contentCompletion: '/import',
  accounts: '/accounts',
  weekly: '/weekly',
  weeklySingle: '/weekly/single',
  weeklyMatrix: '/weekly/matrix',
  reportHistory: '/reports',
  analysis: '/diagnosis',
  diagnosis: '/diagnosis',
})

export function getRouteByPath(pathname) {
  return APP_ROUTES.find(route => route.path === pathname) || null
}

export function getPathForPage(page) {
  return PATH_BY_PAGE[page] || DEFAULT_ROUTE_PATH
}
