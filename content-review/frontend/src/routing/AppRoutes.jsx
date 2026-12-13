import { lazyPage } from './LazyPage.jsx'
import { createElement } from 'react'
import { Navigate, useLocation, useNavigate, useOutletContext, useParams } from 'react-router-dom'
const AccountPage = lazyPage(() => import('../features/accounts/AccountPage.jsx'))
const AnalysisPage = lazyPage(() => import('../features/analysis/AnalysisPage.jsx'))
const Dashboard = lazyPage(() => import('../features/dashboard/Dashboard.jsx'))
const ImportPage = lazyPage(() => import('../features/import/ImportPage.jsx'))
const MatrixOverviewPage = lazyPage(() => import('../features/overview/MatrixOverviewPage.jsx'))
const NotesPage = lazyPage(() => import('../features/notes/NotesPage.jsx'))
const ReportHistoryPage = lazyPage(() => import('../features/reports/ReportHistoryPage.jsx'))
const WeeklyReportPage = lazyPage(() => import('../features/weekly/WeeklyReportPage.jsx'))
import { DEFAULT_ROUTE_PATH } from './routes.js'
import { buildLegacyMaterialsRedirectSearch } from './routingState.js'
import { useRouteState } from './useRouteState.js'

export function RootRedirect() {
  return createElement(Navigate, { to: DEFAULT_ROUTE_PATH, replace: true })
}

export function NotFoundPage() {
  const navigate = useNavigate()
  return (
    <div className="app-loading">
      <p className="app-error">页面不存在或链接已失效</p>
      <button className="btn btn-secondary" onClick={() => navigate(DEFAULT_ROUTE_PATH, { replace: true })}>
        返回复盘看板
      </button>
    </div>
  )
}

export function LegacyMaterialsRedirect() {
  const location = useLocation()
  const search = buildLegacyMaterialsRedirectSearch(location.search)
  return <Navigate to={{ pathname: '/import', search }} replace />
}

export function RoutedPage({ route }) {
  const context = useOutletContext()
  const [routeState, updateRouteState] = useRouteState(route.page)
  const common = { key: `${route.page}:${context.selectedAccount ?? 'all'}`, routeState, onRouteStateChange: updateRouteState }

  if (route.page === 'dashboard') {
    return createElement(Dashboard, { accountId: context.selectedAccount, accounts: context.accounts, setPage: context.navigatePage, onAccountChange: context.handleAccountChange, dataVersion: context.dataVersion, ...common })
  }
  if (route.page === 'overview') {
    return createElement(MatrixOverviewPage, { accounts: context.accounts, setPage: context.navigatePage, ...common })
  }
  if (route.page === 'content') {
    return createElement(NotesPage, { accountId: context.selectedAccount, accounts: context.accounts, onAccountChange: context.handleAccountChange, setPage: context.navigatePage, dataVersion: context.dataVersion, ...common })
  }
  if (route.page === 'import') {
    return createElement(ImportPage, { accountId: context.selectedAccount, accounts: context.accounts, defaultMode: routeState.tab, onAccountChange: context.handleAccountChange, onDataChanged: context.notifyDataChanged, setPage: context.navigatePage, dataVersion: context.dataVersion, ...common })
  }
  if (route.page === 'materialsLegacy') {
    return createElement(LegacyMaterialsRedirect)
  }
  if (route.page === 'accounts') {
    return createElement(AccountPage, { setPage: context.navigatePage, onAccountsChanged: context.refreshAccounts })
  }
  if (route.page === 'diagnosis') {
    return createElement(AnalysisPage, { key: common.key, accountId: context.selectedAccount, dataVersion: context.dataVersion, noteId: routeState.noteId, taskId: routeState.taskId, onRouteStateChange: updateRouteState, setPage: context.navigatePage })
  }
  if (route.page === 'reportHistory') {
    return createElement(ReportHistoryPage, { accounts: context.accounts, ...common })
  }
  return createElement(NotFoundPage)
}

export function WeeklyRoutedPage() {
  const context = useOutletContext()
  const navigate = useNavigate()
  const { scope } = useParams()
  const routePage = scope === 'single' ? 'weeklySingle' : scope === 'matrix' ? 'weeklyMatrix' : scope ? null : 'weekly'
  const [routeState, updateRouteState] = useRouteState(routePage || 'weekly')
  if (!routePage) return createElement(NotFoundPage)
  return createElement(WeeklyReportPage, {
    accounts: context.accounts,
    selectedAccount: context.selectedAccount,
    onAccountChange: context.handleAccountChange,
    dataVersion: context.dataVersion,
    routePage,
    routeState,
    onRouteStateChange: updateRouteState,
    navigatePage: context.navigatePage,
    openReport: reportId => navigate(`/reports/${reportId}`, { state: { routeStateUpdate: true } }),
  })
}
