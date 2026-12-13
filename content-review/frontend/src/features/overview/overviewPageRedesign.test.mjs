import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const cssSource = readFileSync(fileURLToPath(new URL('./MatrixOverviewPage.css', import.meta.url)), 'utf8')
const pageSource = readFileSync(fileURLToPath(new URL('./MatrixOverviewPage.jsx', import.meta.url)), 'utf8')
const chartSource = readFileSync(fileURLToPath(new URL('./OverviewTrendChart.jsx', import.meta.url)), 'utf8')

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
          // skip declaration block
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

test('MatrixOverviewPage.css scopes every selector under .overview-page (no CSS leak)', () => {
  const selectors = extractCssSelectors(cssSource)
  assert.ok(selectors.length > 0, 'expected non-empty selector list')
  const leaked = selectors.filter(sel => !sel.startsWith('.overview-page'))
  assert.deepEqual(leaked, [], `Found unprefixed selectors: ${leaked.join(', ')}`)
})

test('trend chart preserves M5-verified label collision avoidance rules', () => {
  const combined = pageSource + '\n' + chartSource
  assert.ok(combined.includes('dotY > by - 19 && dotY < by - 2'))
  assert.ok(combined.includes('cy - 8 + 3 >= barTop - 18 && cy - 8 - 8 <= barTop + 2'))
  assert.ok(combined.includes('const many = data.length > 14'))
})

test('error state provides reload action and avatar colors are removed', () => {
  assert.ok(pageSource.includes('matrixResource.reload'))
  assert.ok(!pageSource.includes('AVATAR_COLORS'))
})
