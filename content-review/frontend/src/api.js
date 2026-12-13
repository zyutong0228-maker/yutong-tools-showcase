const API_BASE = (import.meta.env?.VITE_API_BASE || '').replace(/\/+$/, '')

const AUTH_KEY = 'fanpan_auth_token'

let authEnabled = true
let phase3 = false
let authScope = ''
export function setAuthScope(value) { authScope = value || '' }
export function getAuthScope() { return authScope }
export function announceAuthChange() { localStorage.setItem('fupan_auth_changed', String(Date.now())) }

export function setPhase3(enabled) {
  phase3 = enabled
  if (enabled) clearToken()
}

export function setAuthEnabled(enabled) {
  authEnabled = enabled
}

export function isPhase3() { return phase3 }

export function getAuthEnabled() {
  return authEnabled
}

export function getToken() {
  return localStorage.getItem(AUTH_KEY)
}

export function setToken(token) {
  localStorage.setItem(AUTH_KEY, token)
}

export function clearToken() {
  localStorage.removeItem(AUTH_KEY)
}

export function isLoggedIn() {
  return !!getToken()
}

function getNetworkErrorMessage(err) {
  if (err.message === 'Failed to fetch') {
    return '后端服务未连接，请确认后端已启动在 ' + API_BASE
  }
  if (err.name === 'TypeError' && err.message.includes('fetch')) {
    return '无法连接后端服务，请检查 API 地址和后端启动状态'
  }
  return err.message || '请求失败'
}

export class ApiError extends Error {
  constructor({ code, userMessage, technicalMessage, retryable = false, status = 0, cause = null }) {
    super(userMessage, cause ? { cause } : undefined)
    this.name = 'ApiError'
    this.code = code
    this.userMessage = userMessage
    this.technicalMessage = technicalMessage
    this.retryable = retryable
    this.status = status
    this.cause = cause
  }
}

export function normalizeApiError(error, details = {}) {
  if (error instanceof ApiError) return error
  const status = details.status || 0
  const technicalMessage = details.technicalMessage || error?.message || String(error || '')
  let code = details.code || 'unknown_error'
  let userMessage = '发生未知错误，请稍后重试'
  let retryable = status >= 500 || status === 0

  if (error?.name === 'AbortError' || details.code === 'request_cancelled') {
    code = 'request_cancelled'; userMessage = '请求已取消'; retryable = false
  } else if (details.code === 'request_timeout' || error?.name === 'TimeoutError') {
    code = 'request_timeout'; userMessage = '请求超时，请稍后重试'
  } else if (error instanceof TypeError && /fetch|network/i.test(technicalMessage)) {
    code = 'network_unavailable'; userMessage = '后端服务未连接，请检查服务状态'
  } else if (status === 401 || status === 403) {
    code = details.code || 'auth_failed'; userMessage = '权限或认证失败，请重新登录'; retryable = false
  } else if (status === 404) {
    code = details.code || 'not_found'; userMessage = '未找到数据'; retryable = false
  } else if (details.code === 'invalid_response') {
    userMessage = '数据格式异常，请稍后重试'
  } else if (status >= 400) {
    userMessage = status >= 500 ? '数据加载失败，请稍后重试' : '请求未能完成，请检查输入'
  }
  return new ApiError({ code, userMessage, technicalMessage, retryable, status, cause: error })
}

function combineSignals(signal, timeoutMs) {
  const controller = new AbortController()
  let timedOut = false
  const abort = () => controller.abort(signal?.reason)
  if (signal?.aborted) abort()
  else signal?.addEventListener('abort', abort, { once: true })
  const timer = timeoutMs > 0 ? setTimeout(() => { timedOut = true; controller.abort() }, timeoutMs) : null
  return { signal: controller.signal, cleanup: () => { if (timer) clearTimeout(timer); signal?.removeEventListener('abort', abort) }, didTimeout: () => timedOut }
}

export async function apiJsonResponse(url, options = {}) {
  const response = await apiFetch(url, options)
  let result
  try { result = response.status === 204 ? null : await response.json() }
  catch (error) {
    // Proxy/server failures may return an empty or HTML body; keep the HTTP failure.
    throw normalizeApiError(error, { status: response.status, code: response.ok ? 'invalid_response' : 'http_error' })
  }
  return { response, ok: response.ok, result }
}

export async function apiRequest(url, options = {}) {
  const { timeoutMs = 30_000, signal, ...fetchOptions } = options
  const combined = combineSignals(signal, timeoutMs)
  try {
    const { response, result: data } = await apiJsonResponse(url, { ...fetchOptions, signal: combined.signal })
    if (!response.ok) {
      const backendCode = data?.code || data?.error?.code
      const backendMessage = data?.detail || data?.message || data?.error?.message
      throw normalizeApiError(new Error(backendMessage || `HTTP ${response.status}`), {
        status: response.status, code: backendCode, technicalMessage: backendMessage || `HTTP ${response.status}`,
      })
    }
    return data
  } catch (error) {
    if (combined.didTimeout()) throw normalizeApiError(error, { code: 'request_timeout' })
    throw normalizeApiError(error)
  } finally {
    combined.cleanup()
  }
}

export async function apiLogin(password, username) {
  try {
    const res = await fetch(`${API_BASE}/api/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify(username === undefined ? { password } : { username, password }),
    })
    const data = await res.json()
    if (!res.ok) {
      throw new Error(data.detail || '登录失败')
    }
    if (data.phase3) { setPhase3(true); announceAuthChange(); return true }
    setToken(data.token)
    return data.token
  } catch (err) {
    throw new Error(getNetworkErrorMessage(err))
  }
}

export async function apiFetch(url, options = {}) {
  const token = getToken()
  const headers = {
    ...(options.headers || {}),
  }
  if (phase3 && authScope) headers['X-User-Scope'] = authScope
  if (phase3 && !['GET', 'HEAD', 'OPTIONS'].includes((options.method || 'GET').toUpperCase())) {
    const csrf = document.cookie.split('; ').find(value => value.startsWith('fupan_csrf='))
    if (csrf) headers['X-CSRF-Token'] = decodeURIComponent(csrf.slice('fupan_csrf='.length))
  }
  if (token && authEnabled && !phase3) {
    headers['Authorization'] = `Bearer ${token}`
  }
  try {
    const res = await fetch(url.startsWith('http') ? url : `${API_BASE}${url}`, {
      ...options,
      credentials: 'include',
      headers,
    })
    if (res.status === 401 && authEnabled) {
      clearToken()
      window.dispatchEvent(new Event('fanpan_auth_401'))
      throw normalizeApiError(new Error('登录已过期，请重新登录'), { status: 401, code: 'auth_expired' })
    }
    return res
  } catch (err) {
    if (err instanceof ApiError || err?.name === 'AbortError') throw err
    throw normalizeApiError(err)
  }
}
