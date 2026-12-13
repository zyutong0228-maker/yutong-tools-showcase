import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const cssSource = readFileSync(fileURLToPath(new URL('./ImportPage.css', import.meta.url)), 'utf8')
const pageSource = readFileSync(fileURLToPath(new URL('./ImportPage.jsx', import.meta.url)), 'utf8')
const previewSource = readFileSync(fileURLToPath(new URL('./ImportPreview.jsx', import.meta.url)), 'utf8')
const combinedSource = `${pageSource}\n${previewSource}`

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

test('ImportPage.css scopes every selector to the import page or its dialog', () => {
  const selectors = extractCssSelectors(cssSource)
  assert.ok(selectors.length > 0, 'expected non-empty selector list')
  const leaked = selectors.filter(sel => (
    !sel.startsWith('.import-page-v2') && !sel.startsWith('.ui-dialog:has(.import-')
  ))
  assert.deepEqual(leaked, [], `Found unprefixed selectors: ${leaked.join(', ')}`)
})

test('phase 5 selectors survive and obsolete import copy is removed', () => {
  for (const className of [
    'import-textarea',
    'import-row-status',
    'import-stat-value',
    'import-recent-table',
    'import-preview-empty-error',
  ]) {
    assert.ok(combinedSource.includes(className), `missing ${className}`)
  }
  assert.ok(!previewSource.includes('（ID:'))
  assert.ok(!pageSource.includes('支持多模式导入'))
  assert.ok(!pageSource.includes('Command+V'))
  assert.doesNotMatch(pageSource, />\s*重试\s*<\/(?:button|Button)>/)
})

test('import safety locks and confirm gating keep their exact expressions', () => {
  for (const expression of [
    'disabled={urlOcrLoading}',
    'disabled: urlOcrLoading',
    'disabled={weeklySaving || !selectedAccount}',
    'disabled={urlOcrLoading || Boolean(urlOcrConfirmPlan)}',
    'disabled={contentLoading || urlOcrLoading}',
  ]) {
    assert.ok(pageSource.includes(expression), `missing ${expression}`)
  }
  assert.ok(previewSource.includes('disabled={excelLoading}'))
  assert.ok(previewSource.includes('disabled={!checked || totalCount === 0 || importing}'))
  assert.ok(previewSource.includes('const canConfirm = totalCount > 0 && confirmableCount > 0'))
  assert.ok(previewSource.includes('{canConfirm && ('))
})

test('preview uses translated reasons and an explicit missing cover fallback', () => {
  assert.ok(previewSource.includes('fieldErrorText(error)'))
  assert.ok(previewSource.includes('actionReasonText(action, it.warnings)'))
  assert.ok(previewSource.includes("import-cover-status--${coverStatusClass[it.cover_status] || 'neutral'}"))
  assert.ok(previewSource.includes(") : '—'}"))
})


test('reselecting the current account returns before any clearing calls', () => {
  assert.match(
    pageSource,
    /onChange=\{value => \{\s*if \(value === String\(selectedAccount \|\| ''\)\) return\s*const newAccountId = value \? Number\(value\) : ''/,
  )
})

test('all three loading blocks prevent default drag and drop without uploading', () => {
  const blocks = [...pageSource.matchAll(/<div\s+className="ui-drop ui-drop--disabled import-drop-loading"[\s\S]*?<\/div>/g)]
    .map(match => match[0])
  assert.equal(blocks.length, 3)
  for (const block of blocks) {
    assert.equal((block.match(/onDragOver=\{event => event\.preventDefault\(\)\}/g) || []).length, 1)
    assert.equal((block.match(/onDrop=\{event => event\.preventDefault\(\)\}/g) || []).length, 1)
    assert.doesNotMatch(block, /handleOcrFile|handleExcelFile|handleOcrForContentFiles|uploadImport/)
  }
})
