import test from 'node:test'
import assert from 'node:assert/strict'

import { createRequestKey } from './requestKey.js'
import { AsyncResourceCache } from './resourceCache.js'
import { ASYNC_STATUS, createAsyncState, reduceAsyncState } from './asyncState.js'
import { createLatestRequestRunner } from './latestRequest.js'
import { createTimeRange } from './timeRange.js'
import { normalizeApiError } from '../api.js'
import { CACHE_TAGS, invalidateAfterMutation } from './invalidation.js'
import { requestKeys } from './services.js'

const deferred = () => {
  let resolve
  let reject
  const promise = new Promise((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

test('request key is stable and isolates account and time range', () => {
  const first = createRequestKey('notes', { accountId: 1, dateFrom: '2026-07-01', filters: { b: 2, a: 1 } })
  const reordered = createRequestKey('notes', { filters: { a: 1, b: 2 }, dateFrom: '2026-07-01', accountId: 1 })
  assert.equal(first, reordered)
  assert.notEqual(first, createRequestKey('notes', { accountId: 2, dateFrom: '2026-07-01', filters: { a: 1, b: 2 } }))
  assert.notEqual(first, createRequestKey('notes', { accountId: 1, dateFrom: '2026-07-02', filters: { a: 1, b: 2 } }))
  assert.notEqual(
    createRequestKey('notes', { accountId: 1, sort: 'views', sortOrder: 'desc', limit: 10 }),
    createRequestKey('notes', { accountId: 1, sort: 'record_date', sortOrder: 'desc', limit: 10 }),
  )
  assert.notEqual(
    createRequestKey('notes', { accountId: 1, sort: 'record_date', sortOrder: 'asc', limit: 10 }),
    createRequestKey('notes', { accountId: 1, sort: 'record_date', sortOrder: 'desc', limit: 10 }),
  )
  assert.equal(createRequestKey('matrix', { accountIds: [3, 1] }), createRequestKey('matrix', { accountIds: [1, 3] }))
})

test('cache deduplicates pending requests and isolates keys', async () => {
  const cache = new AsyncResourceCache({ now: () => 100 })
  let calls = 0
  const pending = deferred()
  const load = () => { calls += 1; return pending.promise }
  const a1 = cache.load('notes:1', load, { ttl: 1000 })
  const a2 = cache.load('notes:1', load, { ttl: 1000 })
  const b = cache.load('notes:2', async () => 'b', { ttl: 1000 })
  assert.equal(calls, 1)
  assert.equal(await b, 'b')
  pending.resolve('a')
  assert.equal(await a1, 'a')
  assert.equal(await a2, 'a')
  assert.equal(calls, 1)
})

test('one cancelled consumer does not poison a shared pending request', async () => {
  const cache = new AsyncResourceCache()
  const pending = deferred()
  let sharedSignal
  let calls = 0
  const loader = ({ signal }) => {
    calls += 1
    sharedSignal = signal
    return pending.promise
  }
  const firstController = new AbortController()
  const secondController = new AbortController()
  const first = cache.load('shared', loader, { signal: firstController.signal })
  firstController.abort()
  const second = cache.load('shared', loader, { signal: secondController.signal })
  await assert.rejects(first, error => error.name === 'AbortError')
  await Promise.resolve()
  assert.equal(sharedSignal.aborted, false)
  assert.equal(calls, 1)
  pending.resolve('shared-result')
  assert.equal(await second, 'shared-result')
})

test('cache expires after TTL and does not cache failures', async () => {
  let now = 0
  const cache = new AsyncResourceCache({ now: () => now })
  let calls = 0
  const load = async () => { calls += 1; return calls }
  assert.equal(await cache.load('key', load, { ttl: 10 }), 1)
  assert.equal(await cache.load('key', load, { ttl: 10 }), 1)
  now = 11
  assert.equal(await cache.load('key', load, { ttl: 10 }), 2)
  await assert.rejects(cache.load('bad', async () => { throw new Error('fail') }))
  assert.equal(cache.peek('bad'), null)
})

test('async reducer distinguishes loading refreshing empty error and cancellation', () => {
  let state = createAsyncState()
  state = reduceAsyncState(state, { type: 'start', requestKey: 'a' })
  assert.equal(state.status, ASYNC_STATUS.LOADING)
  state = reduceAsyncState(state, { type: 'success', requestKey: 'a', data: [] })
  assert.equal(state.status, ASYNC_STATUS.EMPTY)
  state = reduceAsyncState(state, { type: 'start', requestKey: 'a' })
  assert.equal(state.status, ASYNC_STATUS.REFRESHING)
  const cancelled = reduceAsyncState(state, { type: 'cancel', requestKey: 'a' })
  assert.equal(cancelled.status, ASYNC_STATUS.EMPTY)
  state = reduceAsyncState(state, { type: 'failure', requestKey: 'a', error: { code: 'failed' } })
  assert.equal(state.status, ASYNC_STATUS.ERROR)
  assert.notEqual(state.status, ASYNC_STATUS.EMPTY)
})

test('latest request prevents old account and old time response from updating state', async () => {
  const updates = []
  const runner = createLatestRequestRunner(state => updates.push(state))
  const oldRequest = deferred()
  const newRequest = deferred()
  const oldRun = runner.run('account:1|range:7', () => oldRequest.promise)
  const newRun = runner.run('account:2|range:14', () => newRequest.promise)
  newRequest.resolve(['new'])
  await newRun
  oldRequest.resolve(['old'])
  await oldRun
  assert.deepEqual(updates.at(-1).data, ['new'])
  assert.equal(updates.at(-1).requestKey, 'account:2|range:14')
})

test('abort and dispose never enter ordinary error or update after unmount', async () => {
  const updates = []
  const runner = createLatestRequestRunner(state => updates.push(state))
  const pending = deferred()
  const run = runner.run('a', () => pending.promise)
  runner.dispose()
  pending.resolve(['late'])
  await run
  assert.equal(updates.some(state => state.status === ASYNC_STATUS.ERROR), false)
  assert.equal(updates.some(state => state.data?.[0] === 'late'), false)
})

test('time ranges use inclusive boundaries with stable date parameters', () => {
  const anchor = new Date(2026, 6, 12)
  assert.deepEqual(createTimeRange('7days', { anchor }), {
    preset: '7days', dateFrom: '2026-07-06', dateTo: '2026-07-12', timezone: 'Asia/Shanghai', label: '近7天', inclusive: true,
  })
  assert.equal(createTimeRange('14days', { anchor }).dateFrom, '2026-06-29')
  assert.deepEqual(createTimeRange('custom', { dateFrom: '2026-07-02', dateTo: '2026-07-09' }).dateTo, '2026-07-09')
})

test('API errors map to safe Chinese messages without leaking technical details', () => {
  const network = normalizeApiError(new TypeError('Failed to fetch'))
  assert.equal(network.code, 'network_unavailable')
  assert.match(network.userMessage, /后端服务未连接/)
  const backend = normalizeApiError(new Error('/Users/private/app.py stack trace'), { status: 500, code: 'internal_error' })
  assert.equal(backend.userMessage.includes('/Users/private'), false)
  assert.equal(backend.technicalMessage.includes('/Users/private'), true)
})

test('successful mutations invalidate exact related tags and failed writes preserve cache', () => {
  const invalidated = []
  const cache = { invalidateTags: (tags, scope) => invalidated.push({ tags, scope }) }
  invalidateAfterMutation(cache, 'note_import', { accountId: 7, success: false })
  assert.equal(invalidated.length, 0)
  invalidateAfterMutation(cache, 'note_import', { accountId: 7, success: true })
  assert.deepEqual(invalidated[0], {
    tags: [CACHE_TAGS.DASHBOARD, CACHE_TAGS.NOTES, CACHE_TAGS.DIAGNOSIS, CACHE_TAGS.WEEKLY_REPORT, CACHE_TAGS.MATRIX],
    scope: { accountId: 7 },
  })
})

test('invalidated pending data cannot reappear after a successful write', async () => {
  const cache = new AsyncResourceCache()
  const pending = deferred()
  const request = cache.load('notes:7', () => pending.promise, { tags: [CACHE_TAGS.NOTES], scope: { accountId: 7 } })
  cache.invalidateTags([CACHE_TAGS.NOTES], { accountId: 7 })
  pending.resolve(['stale'])
  await assert.rejects(request, { name: 'AbortError' })
  assert.equal(cache.peek('notes:7'), null)
})

test('report request keys isolate report ids and normalize list filters', () => {
  assert.notEqual(requestKeys.reportDetail('a'), requestKeys.reportDetail('b'))
  assert.equal(
    requestKeys.reportList({ status: 'completed', reportType: 'single' }),
    requestKeys.reportList({ reportType: 'single', status: 'completed' }),
  )
})

test('report mutations invalidate list and exact detail only after success', () => {
  const invalidated = []
  const cache = { invalidateTags: (tags, scope) => invalidated.push({ tags, scope }) }
  invalidateAfterMutation(cache, 'report_archive', { reportId: 'report-a', success: false })
  assert.equal(invalidated.length, 0)
  invalidateAfterMutation(cache, 'report_archive', { reportId: 'report-a', success: true })
  assert.deepEqual(invalidated[0], {
    tags: [CACHE_TAGS.REPORT_LIST, CACHE_TAGS.REPORT_DETAIL],
    scope: { reportId: 'report-a' },
  })
})

test('account change invalidates accounts and matrix only after success', () => {
  const invalidated = []
  const cache = { invalidateTags: (tags, scope) => invalidated.push({ tags, scope }) }
  invalidateAfterMutation(cache, 'account_change', { accountId: 3, success: false })
  assert.equal(invalidated.length, 0)
  invalidateAfterMutation(cache, 'account_change', { accountId: 3, success: true })
  assert.deepEqual(invalidated[0], {
    tags: [CACHE_TAGS.ACCOUNTS, CACHE_TAGS.MATRIX],
    scope: { accountId: 3 },
  })
})

test('weekly import invalidates dashboard weekly weekly report and matrix after success', () => {
  const invalidated = []
  const cache = { invalidateTags: (tags, scope) => invalidated.push({ tags, scope }) }
  invalidateAfterMutation(cache, 'weekly_import', { accountId: 5, success: false })
  assert.equal(invalidated.length, 0)
  invalidateAfterMutation(cache, 'weekly_import', { accountId: 5, success: true })
  assert.deepEqual(invalidated[0], {
    tags: [CACHE_TAGS.DASHBOARD, CACHE_TAGS.WEEKLY, CACHE_TAGS.WEEKLY_REPORT, CACHE_TAGS.MATRIX],
    scope: { accountId: 5 },
  })
})

test('completed report details cache longer while generating state expires quickly', async () => {
  let now = 0
  const cache = new AsyncResourceCache({ now: () => now })
  await cache.load('completed', async () => ({ status: 'completed' }), { ttl: data => data.status === 'completed' ? 1000 : 10 })
  await cache.load('generating', async () => ({ status: 'generating' }), { ttl: data => data.status === 'completed' ? 1000 : 10 })
  now = 11
  assert.equal(cache.peek('completed')?.data.status, 'completed')
  assert.equal(cache.peek('generating'), null)
})

test('clearing a session aborts every pending loader and cannot repopulate cache', async () => {
  const cache = new AsyncResourceCache()
  const pending = deferred()
  let signal
  const run = cache.load('owner:1', options => { signal = options.signal; return pending.promise })
  cache.clear()
  assert.equal(signal.aborted, true)
  pending.resolve('old-owner')
  await assert.rejects(run, { name: 'AbortError' })
  assert.equal(cache.peek('owner:1'), null)
})

test('a cancelled shared request is replaced for the next consumer', async () => {
  const cache = new AsyncResourceCache()
  const controller = new AbortController()
  const pending = deferred()
  const first = cache.load('key', () => pending.promise, { signal: controller.signal })
  controller.abort()
  await assert.rejects(first, { name: 'AbortError' })
  await Promise.resolve()
  assert.equal(await cache.load('key', async () => 'fresh'), 'fresh')
  pending.resolve('late')
  await Promise.resolve()
  assert.equal(cache.peek('key').data, 'fresh')
})

test('force reload wins over an older pending completion', async () => {
  const cache = new AsyncResourceCache()
  const pending = deferred()
  const first = cache.load('key', () => pending.promise)
  assert.equal(await cache.load('key', async () => 'new', { force: true }), 'new')
  pending.resolve('old')
  await first
  assert.equal(cache.peek('key').data, 'new')
})

test('the unified runner classifies normalized cancellation without an ordinary error', async () => {
  const states = []
  const runner = createLatestRequestRunner(value => states.push(value))
  await runner.run('a', async () => { throw { code: 'request_cancelled' } })
  assert.equal(states.some(state => state.status === 'error'), false)
  runner.dispose()
})
