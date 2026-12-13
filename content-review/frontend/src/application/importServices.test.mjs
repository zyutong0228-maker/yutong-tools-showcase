import test from 'node:test'
import assert from 'node:assert/strict'
import { uploadImport, previewTextImport, recognizeImageUrls, confirmNoteImport, saveWeeklyImport } from './services.js'
import { resourceCache } from './resourceCache.js'
import { CACHE_TAGS } from './invalidation.js'

test('import commands preserve row/error contracts and never retry or share a query', async () => {
  const previous = globalThis.fetch
  const previousStorage = globalThis.localStorage
  globalThis.localStorage = { getItem: () => null }
  const calls = []
  globalThis.fetch = async (url, options) => {
    calls.push({ url, options })
    return new Response(JSON.stringify({ detail: 'preview_expired', rows: [{ action: 'review' }] }), { status: 409 })
  }
  try {
    const payload = new FormData()
    const excel = await uploadImport('excel', payload)
    assert.equal(excel.ok, false)
    assert.equal(excel.result.detail, 'preview_expired')
    await uploadImport('textOcr', payload)
    await recognizeImageUrls({ urls: ['https://example.invalid/fixture'], labels: ['封面'] })
    await previewTextImport(new URLSearchParams({ text: 'fictional', account_id: '1' }))
    assert.deepEqual(calls.map(x => x.url), ['/api/import/excel/preview', '/api/ocr/text', '/api/ocr/url-batch', '/api/import/text/preview'])
    assert.ok(calls.every(x => x.options.method === 'POST'))
    assert.equal(calls[0].options.body, payload)
  } finally { globalThis.fetch = previous; globalThis.localStorage = previousStorage }
})

test('confirmed imports invalidate only on successful response', async () => {
  const previous = globalThis.fetch
  const previousStorage = globalThis.localStorage
  globalThis.localStorage = { getItem: () => null }
  let status = 409
  globalThis.fetch = async () => new Response('{}', { status })
  try {
    resourceCache.clear()
    await resourceCache.load('test:notes', async () => [1], { tags: [CACHE_TAGS.NOTES], scope: { accountId: 1 } })
    await confirmNoteImport({ account_id: 1, confirmed: true }, 'note_import')
    assert.ok(resourceCache.peek('test:notes'))
    status = 200
    await confirmNoteImport({ account_id: 1, confirmed: true }, 'note_import')
    assert.equal(resourceCache.peek('test:notes'), null)
    await resourceCache.load('test:weekly', async () => [1], { tags: [CACHE_TAGS.WEEKLY] })
    await saveWeeklyImport({ account_id: 1 })
    assert.equal(resourceCache.peek('test:weekly'), null)
  } finally { resourceCache.clear(); globalThis.fetch = previous; globalThis.localStorage = previousStorage }
})
