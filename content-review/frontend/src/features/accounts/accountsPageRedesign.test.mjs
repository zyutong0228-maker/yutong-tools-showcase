import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const cssSource = readFileSync(fileURLToPath(new URL('./AccountPage.css', import.meta.url)), 'utf8')
const pageSource = readFileSync(fileURLToPath(new URL('./AccountPage.jsx', import.meta.url)), 'utf8')

function extractCssSelectors(css) {
  const cleaned = css.replace(/\/\*[\s\S]*?\*\//g, '')
  const selectors = []
  let i = 0
  const n = cleaned.length

  function parseBlock(inKeyframes = false) {
    let buf = ''
    while (i < n) {
      const ch = cleaned[i]
      if (ch === '}') {
        i += 1
        return
      }
      if (ch === '{') {
        i += 1
        const header = buf.trim()
        buf = ''
        if (header.startsWith('@keyframes')) {
          parseBlock(true)
        } else if (header.startsWith('@media') || header.startsWith('@supports')) {
          parseBlock(false)
        } else {
          if (!inKeyframes && header && !header.startsWith('@')) {
            header.split(',').forEach(sel => {
              const trimmed = sel.trim()
              if (trimmed) selectors.push(trimmed)
            })
          }
          let depth = 1
          while (i < n && depth > 0) {
            if (cleaned[i] === '{') depth += 1
            else if (cleaned[i] === '}') depth -= 1
            i += 1
          }
        }
      } else {
        buf += ch
        i += 1
      }
    }
  }

  parseBlock(false)
  return selectors
}

test('AccountPage.css scopes page selectors and portal drawer overrides', () => {
  const selectors = extractCssSelectors(cssSource)
  assert.ok(selectors.length > 0, 'expected non-empty selector list')
  const leaked = selectors.filter(sel => (
    !sel.startsWith('.accounts-page') &&
    !sel.startsWith('.ui-drawer:has(.accounts-')
  ))
  assert.deepEqual(leaked, [], `Found unscoped selectors: ${leaked.join(', ')}`)
})

test('account page uses B1 Drawer and Dialog with safe action order', () => {
  assert.ok(!pageSource.includes('components/PageShell'))
  assert.ok(!pageSource.includes('components/ConfirmModal'))
  assert.ok(pageSource.includes('<Drawer'))
  assert.ok(pageSource.includes('busy={confirmOpen}'))
  const dialogSource = pageSource.slice(pageSource.indexOf('<Dialog'))
  const actionsSource = dialogSource.slice(dialogSource.indexOf('actions={'))
  const cancelIndex = actionsSource.indexOf('>取消</Button>')
  const confirmIndex = actionsSource.indexOf("{isPhase3() ? '确认移除' : '确认删除'}")
  assert.ok(cancelIndex >= 0, 'cancel action missing')
  assert.ok(confirmIndex > cancelIndex, 'cancel must come before destructive confirmation')
})

test('development badge and unavailable export action stay removed', () => {
  assert.ok(!pageSource.includes('优化方案'))
  assert.ok(!pageSource.includes('导出数据'))
})

test('both legacy and phase3 danger-zone explanations are preserved verbatim', () => {
  assert.ok(pageSource.includes('删除账号将同时清除该账号的所有笔记和周数据，此操作不可恢复。'))
  assert.ok(pageSource.includes('移除后可在空间设置中恢复，历史报告仍保留。'))
})
