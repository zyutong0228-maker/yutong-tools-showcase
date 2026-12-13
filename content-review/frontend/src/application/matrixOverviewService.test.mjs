import test from 'node:test'
import assert from 'node:assert/strict'

import { getMatrixOverview } from './services.js'

const deferred = () => {
  let resolve
  let reject
  const promise = new Promise((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

test('getMatrixOverview fetches notes and daily trend concurrently and returns them as-is', async (t) => {
  const originalFetch = globalThis.fetch
  const originalLocalStorage = globalThis.localStorage

  const notesRequest = deferred()
  const trendRequest = deferred()
  const calls = []

  globalThis.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} }
  globalThis.fetch = (url) => {
    calls.push(url)
    if (url.endsWith('/api/notes?limit=5000')) {
      return notesRequest.promise
    }
    if (url.endsWith('/api/daily_trend?days=365')) {
      return trendRequest.promise
    }
    return Promise.reject(new Error(`unexpected url: ${url}`))
  }
  t.after(() => {
    globalThis.fetch = originalFetch
    globalThis.localStorage = originalLocalStorage
  })

  const overviewPromise = getMatrixOverview()

  // 两个请求应并发发出：都不需要先等对方完成
  assert.equal(calls.filter(u => u.includes('/api/notes')).length, 1)
  assert.equal(calls.filter(u => u.includes('/api/daily_trend')).length, 1)

  notesRequest.resolve({ ok: true, status: 200, json: async () => ({ notes: [{ id: 1, title: 'n1' }] }) })
  trendRequest.resolve({ ok: true, status: 200, json: async () => ({ data: [{ week_date: '2026-07-01', views: 10 }] }) })

  const overview = await overviewPromise

  assert.deepEqual(overview.notes, [{ id: 1, title: 'n1' }])
  assert.deepEqual(overview.dailyTrend, [{ week_date: '2026-07-01', views: 10 }])
})
