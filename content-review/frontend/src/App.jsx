import { resourceCache } from './application/resourceCache.js'
import { useState, useEffect, useRef, useCallback, useMemo } from 'react'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'
import LoginPage from './features/auth/LoginPage'
import SpaceSettings from './features/settings/SpaceSettings'
import { isLoggedIn, clearToken, apiRequest, setAuthEnabled, setPhase3, setAuthScope, announceAuthChange } from './api'
import { getAccounts } from './application/services'
import { getPathForPage, getRouteByPath } from './routing/routes.js'
import { normalizeRouteSearch, parseRouteSearch, resolveAccountSelection, updateRouteSearch } from './routing/routingState.js'
import AccountSwitcher from './components/shell/AccountSwitcher.jsx'
import { Brand, MobileTopBar, NavDrawer, ShellFooter, ShellNav, ShellScreen } from './components/shell/Shell.jsx'
import Button, { Spinner } from './components/ui/Button.jsx'
import { ToastProvider } from './components/ui/Toast.jsx'
import './App.css'
import './components/shell/shell.css'

const ACCOUNT_SELECTION_STORAGE_PREFIX = 'fanpan_selected_account'
const BACKEND_DOWN_MESSAGE = '后端服务未启动，请先运行后端服务'

const NAV_ITEMS = [
  { key: 'dashboard', label: '复盘看板' },
  { key: 'matrixOverview', label: '综合数据' },
  { key: 'notes', label: '内容库' },
  { key: 'import', label: '数据导入' },
  { key: 'accounts', label: '矩阵账号' },
  { key: 'weekly', label: '周报生成' },
  { key: 'analysis', label: '单篇诊断' },
]

function App() {
  const location = useLocation()
  const navigate = useNavigate()
  const activeRoute = useMemo(() => getRouteByPath(location.pathname), [location.pathname])
  const locationRef = useRef(location)
  const activeRouteRef = useRef(activeRoute)
  const accountRoutingInitializedRef = useRef(false)
  const [accounts, setAccounts] = useState([])
  const [selectedAccount, setSelectedAccount] = useState(null)
  const [loading, setLoading] = useState(true)
  const [accountsReady, setAccountsReady] = useState(false)
  const [error, setError] = useState(null)
  const [dataVersion, setDataVersion] = useState(0)
  const [authInfo, setAuthInfo] = useState({})
  const [showSpaceSettings, setShowSpaceSettings] = useState(false)
  const [navDrawerOpen, setNavDrawerOpen] = useState(false)
  const [loggedIn, setLoggedIn] = useState(isLoggedIn())
  const [authEnabled, setAuthEnabledState] = useState(true)
  const [authResolved, setAuthResolved] = useState(false)
  const [authCheckError, setAuthCheckError] = useState(null)
  const [serverBootId, setServerBootId] = useState('')

  useEffect(() => {
    locationRef.current = location
    activeRouteRef.current = activeRoute
  }, [activeRoute, location])

  // 手机菜单开着时把窗口拉宽到电脑尺寸，菜单要关掉，否则背后页面一直不能滚动
  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 901px)')
    const onChange = event => { if (event.matches) setNavDrawerOpen(false) }
    desktop.addEventListener('change', onChange)
    return () => desktop.removeEventListener('change', onChange)
  }, [])

  useEffect(() => {
    const onAuthChange = event => { if (event.key === 'fupan_auth_changed') { resourceCache.clear(); window.location.reload() } }
    window.addEventListener('storage', onAuthChange)
    return () => window.removeEventListener('storage', onAuthChange)
  }, [])

  useEffect(() => {
    function on401() {
      resourceCache.clear()
      setAuthScope('')
      setLoggedIn(false)
      setError('登录已过期，请重新登录')
    }
    window.addEventListener('fanpan_auth_401', on401)
    return () => window.removeEventListener('fanpan_auth_401', on401)
  }, [])

  useEffect(() => {
    apiRequest('/api/auth/status')
      .then(data => {
        setAuthScope(data.phase3 ? data.user?.user_id : '')
        setAuthInfo(data)
        setPhase3(data.phase3 === true)
        if (data.phase3) setLoggedIn(data.authenticated === true)
        const enabled = data.auth_enabled === true
        setServerBootId(data.server_boot_id || '')
        setAuthEnabled(enabled)
        setAuthEnabledState(enabled)
        if (!enabled) {
          setLoggedIn(true)
        }
        setAuthResolved(true)
      })
      .catch(error => {
        setAuthEnabled(true)
        setAuthEnabledState(true)
        setAuthCheckError(error?.userMessage || '后端服务未连接，请检查服务状态')
        setAuthResolved(true)
      })
  }, [])

  const getAccountStorageKey = useCallback(() => {
    return `${ACCOUNT_SELECTION_STORAGE_PREFIX}:${serverBootId || 'legacy_runtime'}:${authInfo.user?.user_id || 'legacy'}`
  }, [serverBootId, authInfo.user?.user_id])

  const persistSelectedAccount = useCallback((accountId) => {
    const key = getAccountStorageKey()
    if (!key) return
    if (accountId == null || accountId === '') {
      window.sessionStorage.removeItem(key)
      return
    }
    window.sessionStorage.setItem(key, String(accountId))
  }, [getAccountStorageKey])

  const readStoredAccount = useCallback((list) => {
    const key = getAccountStorageKey()
    if (!key) return null
    const raw = window.sessionStorage.getItem(key)
    if (!raw) return null
    const matched = list.find(a => String(a.id) === String(raw))
    return matched ? matched.id : null
  }, [getAccountStorageKey])

  const updateCurrentRoute = useCallback((patch, { replace = false, allowDirty = false } = {}) => {
    const route = activeRouteRef.current
    const currentLocation = locationRef.current
    if (!route || !currentLocation) return false
    const search = updateRouteSearch(currentLocation.search, patch, route.page)
    if (search === currentLocation.search) return false
    navigate({ pathname: currentLocation.pathname, search }, { replace, state: allowDirty ? { routeStateUpdate: true } : null })
    return true
  }, [navigate])

  const handleAccountChange = useCallback((accountId, { replace = false, allowDirty = false } = {}) => {
    const nextId = accountId == null || accountId === '' ? null : Number(accountId)
    accountRoutingInitializedRef.current = true
    const navigating = updateCurrentRoute({
      accountId: nextId,
      noteId: null,
    }, { replace, allowDirty })
    if (!navigating) {
      setSelectedAccount(nextId)
      persistSelectedAccount(nextId)
    }
  }, [persistSelectedAccount, updateCurrentRoute])

  const refreshAccounts = useCallback(async ({ selectAccountId } = {}) => {
    const list = await getAccounts()
    setAccounts(list)
    if (selectAccountId != null) {
      const nextId = Number(selectAccountId)
      setSelectedAccount(nextId)
      persistSelectedAccount(nextId)
      accountRoutingInitializedRef.current = true
      const route = activeRouteRef.current
      const currentLocation = locationRef.current
      if (route && currentLocation) {
        const search = updateRouteSearch(currentLocation.search, { accountId: nextId, noteId: null }, route.page)
        if (search !== currentLocation.search) navigate({ pathname: currentLocation.pathname, search }, { replace: true })
      }
    }
    return list
  }, [navigate, persistSelectedAccount])

  const notifyDataChanged = useCallback(() => {
    setDataVersion(v => v + 1)
  }, [])

  useEffect(() => {
    if (!loggedIn) {
      setLoading(false)
      setAccountsReady(false)
      return
    }
    setLoading(true)
    setAccountsReady(false)
    refreshAccounts()
      .then(() => {
        setAccountsReady(true)
        setLoading(false)
      })
      .catch(e => {
        if (e.message?.includes('登录')) {
          setError(e.message)
        } else {
          setError(BACKEND_DOWN_MESSAGE)
        }
        setLoading(false)
      })
  }, [loggedIn, refreshAccounts])

  useEffect(() => {
    if (loading || !accountsReady || !authResolved || !loggedIn || !activeRoute) return
    const routeState = parseRouteSearch(location.search, activeRoute.page)
    const storedAccountId = accountRoutingInitializedRef.current ? null : readStoredAccount(accounts)
    const resolution = resolveAccountSelection({ routeState, accounts, storedAccountId })
    accountRoutingInitializedRef.current = true
    setSelectedAccount(current => current === resolution.accountId ? current : resolution.accountId)
    persistSelectedAccount(resolution.accountId)

    let canonicalSearch = normalizeRouteSearch(location.search, activeRoute.page)
    if (resolution.normalize) {
      canonicalSearch = updateRouteSearch(canonicalSearch, { accountId: resolution.accountId, noteId: null }, activeRoute.page)
    }
    if (canonicalSearch !== location.search) {
      navigate({ pathname: location.pathname, search: canonicalSearch }, { replace: true })
    }
  }, [accounts, accountsReady, activeRoute, authResolved, loading, location.pathname, location.search, loggedIn, navigate, persistSelectedAccount, readStoredAccount])

  const navigatePage = useCallback((page, options = {}) => {
    const pathname = getPathForPage(page)
    const targetRoute = getRouteByPath(pathname)
    if (!targetRoute) return
    const contentCompletionTarget = page === 'materials' || page === 'contentCompletion'
    const accountId = Object.prototype.hasOwnProperty.call(options, 'accountId') ? options.accountId : selectedAccount
    const patch = {
      accountId,
      noteId: options.noteId ?? null,
      reportId: options.reportId ?? null,
      taskId: options.taskId ?? null,
      period: options.period,
      from: options.from,
      to: options.to,
      tab: options.tab ?? (contentCompletionTarget ? 'materials' : undefined),
      sort: options.sort,
      page: options.page,
      query: options.query,
      filter: options.filter,
      accountIds: options.accountIds,
    }
    const search = updateRouteSearch('', patch, targetRoute.page)
    navigate(
      { pathname, search },
      {
        replace: options.replace === true,
        state: options.allowDirty === true ? { routeStateUpdate: true } : null,
      },
    )
  }, [navigate, selectedAccount])

  if (!authResolved) {
    return (
      <ShellScreen>
        <Spinner label="正在连接后端" />
        <p className="shell-screen__text">正在连接后端…</p>
      </ShellScreen>
    )
  }

  if (authEnabled && !loggedIn) {
    return <LoginPage serverError={authCheckError} phase3={authInfo.phase3} setupRequired={authInfo.setup_required} />
  }

  if (loading) {
    return (
      <ShellScreen>
        <Spinner />
        <p className="shell-screen__text">加载中…</p>
      </ShellScreen>
    )
  }

  if (error) {
    const backendDown = error === BACKEND_DOWN_MESSAGE
    return (
      <ShellScreen>
        <p className="shell-screen__title" role="alert">{backendDown ? '连不上后端服务' : error}</p>
        {backendDown && (
          <p className="shell-screen__desc">在项目文件夹里双击 <code>启动.command</code>，等它启动好后刷新本页。</p>
        )}
        {authEnabled && (
          <div className="shell-screen__actions">
            <Button variant={backendDown ? 'secondary' : 'primary'} onClick={() => { clearToken(); setLoggedIn(false); setError(null) }}>
              重新登录
            </Button>
          </div>
        )}
      </ShellScreen>
    )
  }

  const activeNavKey = activeRoute?.navKey
  const goToPage = key => {
    setNavDrawerOpen(false)
    navigatePage(key)
  }
  const logout = async () => {
    try { if (authInfo.phase3) await apiRequest('/api/auth/logout', { method: 'POST' }); resourceCache.clear(); setAuthScope(''); clearToken(); announceAuthChange(); window.location.reload() }
    catch (err) { setError(err.userMessage || '退出失败，请重试') }
  }
  const openSpaceSettings = authInfo.phase3 ? () => { setNavDrawerOpen(false); setShowSpaceSettings(true) } : null
  const accountSwitcher = (
    <AccountSwitcher
      accounts={accounts}
      selectedAccount={selectedAccount}
      onChange={handleAccountChange}
      onAddAccount={() => goToPage('accounts')}
    />
  )

  return (
    <ToastProvider>
      <div className="app-wrapper">
        {/* 电脑：左侧边栏 */}
        <aside className="sidebar shell-side">
          <Brand />
          {accountSwitcher}
          <ShellNav items={NAV_ITEMS} activeKey={activeNavKey} onNavigate={goToPage} />
          {authEnabled && <ShellFooter onSpaceSettings={openSpaceSettings} onLogout={logout} />}
        </aside>

        {/* 手机：顶栏 + 左侧滑出的菜单 */}
        <MobileTopBar menuOpen={navDrawerOpen} onOpenMenu={() => setNavDrawerOpen(true)} drawerId="shell-nav-drawer">
          {accountSwitcher}
        </MobileTopBar>
        <NavDrawer id="shell-nav-drawer" open={navDrawerOpen} onClose={() => setNavDrawerOpen(false)}>
          <ShellNav items={NAV_ITEMS} activeKey={activeNavKey} onNavigate={goToPage} />
          {authEnabled && <ShellFooter onSpaceSettings={openSpaceSettings} onLogout={logout} />}
        </NavDrawer>

        {showSpaceSettings && <SpaceSettings user={authInfo.user} onClose={() => setShowSpaceSettings(false)} onRestored={() => { setDataVersion(value => value + 1); window.location.reload() }} />}
        <div className="main-area">
          <main className="main-content">
            <Outlet context={{ accounts, selectedAccount, handleAccountChange, refreshAccounts, notifyDataChanged, navigatePage, dataVersion }} />
          </main>
        </div>
      </div>
    </ToastProvider>
  )
}

export default App
