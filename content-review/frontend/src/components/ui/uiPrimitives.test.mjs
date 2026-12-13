import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { nextEnabledIndex, edgeEnabledIndex, indexForKey, filterByQuery } from './listNavigation.js'
import { normalizeToast, pushToast, removeToast, dropExpired, TOAST_LIMIT, TOAST_DURATION_MS } from './toastQueue.js'
import { pageWindow } from './pagination.js'

test('page window shows every page up to seven and gaps beyond that', () => {
  assert.deepEqual(pageWindow(1, 3), [1, 2, 3])
  assert.deepEqual(pageWindow(1, 7), [1, 2, 3, 4, 5, 6, 7])
  assert.deepEqual(pageWindow(1, 20), [1, 2, 3, 4, 'gap', 20])
  assert.deepEqual(pageWindow(10, 20), [1, 'gap', 9, 10, 11, 'gap', 20])
  assert.deepEqual(pageWindow(20, 20), [1, 'gap', 17, 18, 19, 20])
})

const items = [{ label: '数学陈老师' }, { label: '英语林老师', disabled: true }, { label: '语文周老师' }, { label: '物理许老师' }]

test('keyboard movement skips disabled items and wraps around', () => {
  assert.equal(nextEnabledIndex(items, 0, 1), 2)
  assert.equal(nextEnabledIndex(items, 2, -1), 0)
  assert.equal(nextEnabledIndex(items, 3, 1), 0)
  assert.equal(nextEnabledIndex(items, 0, -1), 3)
  assert.equal(nextEnabledIndex([], 0, 1), -1)
  assert.equal(nextEnabledIndex([{ disabled: true }], 0, 1), -1)
})

test('home, end and arrow keys map to positions; other keys are ignored', () => {
  assert.equal(edgeEnabledIndex(items), 0)
  assert.equal(edgeEnabledIndex(items, true), 3)
  assert.equal(indexForKey(items, -1, 'ArrowDown'), 0)
  assert.equal(indexForKey(items, -1, 'ArrowUp'), 3)
  assert.equal(indexForKey(items, 0, 'ArrowRight', { horizontal: true }), 2)
  assert.equal(indexForKey(items, 0, 'ArrowDown', { horizontal: true }), null)
  assert.equal(indexForKey(items, 2, 'Home'), 0)
  assert.equal(indexForKey(items, 0, 'End'), 3)
  assert.equal(indexForKey(items, 0, 'Enter'), null)
})

test('search filter ignores case and surrounding spaces', () => {
  assert.deepEqual(filterByQuery(items, '  语文 ').map(item => item.label), ['语文周老师'])
  assert.equal(filterByQuery(items, '').length, 4)
  assert.deepEqual(filterByQuery([{ label: 'Excel 导入' }], 'excel').length, 1)
})

test('toasts default to success, last three seconds and keep at most three', () => {
  const toast = normalizeToast('已复制到剪贴板', 1, 1000)
  assert.equal(toast.tone, 'ok')
  assert.equal(toast.expiresAt, 1000 + TOAST_DURATION_MS)
  assert.equal(normalizeToast({ message: 'x', tone: 'bogus' }, 2, 0).tone, 'ok')
  let queue = []
  for (let i = 0; i < 5; i += 1) queue = pushToast(queue, normalizeToast(`消息 ${i}`, i, 0))
  assert.equal(queue.length, TOAST_LIMIT)
  assert.deepEqual(queue.map(item => item.message), ['消息 2', '消息 3', '消息 4'])
})

test('a repeated toast refreshes instead of stacking, and expiry removes it', () => {
  let queue = pushToast([], normalizeToast({ message: '保存失败，请重试', tone: 'err' }, 1, 0))
  queue = pushToast(queue, normalizeToast({ message: '保存失败，请重试', tone: 'err' }, 2, 2000))
  assert.equal(queue.length, 1)
  assert.equal(queue[0].id, 1)
  assert.equal(queue[0].expiresAt, 2000 + TOAST_DURATION_MS)
  assert.equal(dropExpired(queue, 2000 + TOAST_DURATION_MS).length, 0)
  assert.equal(removeToast(queue, 1).length, 0)
})

test('tokens file only declares --ui-* variables so importing it cannot restyle existing pages', () => {
  const css = readFileSync(new URL('../../styles/tokens.css', import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
  const selectors = [...css.matchAll(/([^{}]+)\{/g)].map(match => match[1].trim())
  assert.deepEqual(selectors.filter(selector => selector !== ':root' && !selector.startsWith('@font-face')), [])
  const declarations = [...css.matchAll(/^\s*(--[\w-]+)\s*:/gm)].map(match => match[1])
  assert.ok(declarations.length > 30)
  assert.ok(declarations.every(name => name.startsWith('--ui-')))
})

test('the bundled font exists, ships with its license and is only referenced by the ui font token', () => {
  const css = readFileSync(new URL('../../styles/tokens.css', import.meta.url), 'utf8')
  const src = css.match(/url\("([^"]+\.woff2)"\)/)?.[1]
  assert.ok(src, 'tokens.css 应该声明一个 woff2 字体')
  const font = readFileSync(new URL(src, new URL('../../styles/tokens.css', import.meta.url)))
  assert.equal(font.subarray(0, 4).toString('latin1'), 'wOF2')
  assert.ok(font.length < 2.5 * 1024 * 1024, `字体文件 ${font.length} 字节，超过 2.5MB 要先和用户确认`)
  assert.match(readFileSync(new URL('../../assets/fonts/OFL.txt', import.meta.url), 'utf8'), /SIL Open Font License/)
  assert.match(css, /--ui-font:\s*"Noto Sans SC"/)
})

test('component styles are scoped to ui- classes', () => {
  const css = readFileSync(new URL('./ui.css', import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
  const selectors = [...css.matchAll(/([^{}@]+)\{/g)]
    .flatMap(match => match[1].split(','))
    .map(selector => selector.trim())
    .filter(selector => selector && !/^(from|to|\d+%)$/.test(selector) && !/^(media|keyframes|supports)\b/.test(selector))
  const leaking = selectors.filter(selector => !selector.startsWith('.ui-'))
  assert.deepEqual(leaking, [])
})
