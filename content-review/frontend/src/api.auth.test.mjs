import assert from 'node:assert/strict'
import test from 'node:test'

import {
  apiFetch,
  apiRequest,
  apiLogin,
  clearToken,
  setPhase3,
  getToken,
} from './api.js'

const AUTH_KEY = 'fanpan_auth_token'

function installBrowserStubs() {
  const store = new Map()
  const dispatched = []
  globalThis.localStorage = {
    getItem: (key) => (store.has(key) ? store.get(key) : null),
    setItem: (key, value) => store.set(key, String(value)),
    removeItem: (key) => store.delete(key),
  }
  globalThis.window = {
    dispatchEvent: (event) => {
      dispatched.push(event.type)
    },
  }
  return {
    dispatched,
    fetchCalls: [],
    fetch(handler) {
      globalThis.fetch = async (url, options = {}) => {
        this.fetchCalls.push({ url, options })
        return handler(url, options)
      }
    },
  }
}

const stubs = installBrowserStubs()

const okJson = (payload, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => payload,
})

test('apiLogin 成功时把 token 写入 localStorage 并返回 token', async () => {
  stubs.fetchCalls.length = 0
  stubs.fetch(() => okJson({ token: 'tok-abc' }))
  const token = await apiLogin('test-auth-password')
  assert.equal(token, 'tok-abc')
  assert.equal(getToken(), 'tok-abc')
  assert.equal(localStorage.getItem(AUTH_KEY), 'tok-abc')
  assert.equal(stubs.fetchCalls.length, 1)
  const { url, options } = stubs.fetchCalls[0]
  assert.equal(url, '/api/auth/login')
  assert.equal(options.method, 'POST')
  assert.equal(options.headers['Content-Type'], 'application/json')
  assert.equal(options.body, JSON.stringify({ password: 'test-auth-password' }))
})

test('apiLogin 失败时抛出后端 detail 信息且不写 token', async () => {
  clearToken()
  stubs.fetch(() => okJson({ detail: '密码错误' }, 401))
  await assert.rejects(apiLogin('wrong'), /密码错误/)
  assert.equal(getToken(), null)
})

test('apiFetch 在已登录时给请求带上 Authorization: Bearer', async () => {
  clearToken()
  stubs.fetchCalls.length = 0
  stubs.fetch(() => okJson({ accounts: [] }))
  localStorage.setItem(AUTH_KEY, 'tok-xyz')
  await apiFetch('/api/accounts')
  assert.equal(stubs.fetchCalls.length, 1)
  const { url, options } = stubs.fetchCalls[0]
  assert.equal(url, '/api/accounts')
  assert.equal(options.headers['Authorization'], 'Bearer tok-xyz')
})

test('apiFetch 遇到 401 时清除 token、派发 fanpan_auth_401 并抛 auth_expired', async () => {
  localStorage.setItem(AUTH_KEY, 'tok-expired')
  stubs.dispatched.length = 0
  stubs.fetch(() => okJson({ detail: '未登录或登录已过期' }, 401))
  await assert.rejects(apiFetch('/api/accounts'), (error) => {
    assert.equal(error.code, 'auth_expired')
    assert.equal(error.status, 401)
    return true
  })
  assert.equal(getToken(), null)
  assert.deepEqual(stubs.dispatched, ['fanpan_auth_401'])
})

 test('正式登录使用 cookie 与 CSRF，不保存登录令牌', async () => {
  stubs.fetchCalls.length = 0
  stubs.fetch(() => okJson({ ok: true, phase3: true }))
  assert.equal(await apiLogin('fictional-password', 'owner'), true)
  assert.equal(getToken(), null)
  globalThis.document = { cookie: 'fupan_csrf=fictional-csrf' }
  await apiFetch('/api/accounts', { method: 'POST' })
  const call = stubs.fetchCalls.at(-1)
  assert.equal(call.options.credentials, 'include')
  assert.equal(call.options.headers['X-CSRF-Token'], 'fictional-csrf')
  assert.equal(call.options.headers.Authorization, undefined)
  setPhase3(false)
})

test('缓存键随认证主体隔离，同一账号参数不共享结果', async () => {
  const { createRequestKey } = await import('./application/requestKey.js')
  const { setAuthScope } = await import('./api.js')
  setAuthScope('fictional-user-a')
  const first = createRequestKey('notes', { accountId: 1 })
  setAuthScope('fictional-user-b')
  assert.notEqual(first, createRequestKey('notes', { accountId: 1 }))
  setAuthScope('')
})


test('非JSON的服务错误保留HTTP状态，不误报数据格式异常', async () => {
  for (const status of [500, 502, 503]) {
    stubs.fetch(() => ({ ok: false, status, json: async () => { throw new SyntaxError('Unexpected end of JSON input') } }))
    await assert.rejects(apiRequest('/api/generation/preview'), error => {
      assert.equal(error.status, status)
      assert.equal(error.code, 'http_error')
      assert.equal(error.userMessage, '数据加载失败，请稍后重试')
      assert.equal(error.retryable, true)
      return true
    })
  }
})

test('成功响应的JSON损坏仍报告数据格式异常', async () => {
  stubs.fetch(() => ({ ok: true, status: 200, json: async () => { throw new SyntaxError('Unexpected token <') } }))
  await assert.rejects(apiRequest('/api/generation/preview'), error => {
    assert.equal(error.status, 200)
    assert.equal(error.code, 'invalid_response')
    assert.equal(error.userMessage, '数据格式异常，请稍后重试')
    return true
  })
})
