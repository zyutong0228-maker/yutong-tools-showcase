import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const cssSource = readFileSync(fileURLToPath(new URL('./MaterialsPage.css', import.meta.url)), 'utf8')
const pageSource = readFileSync(fileURLToPath(new URL('./MaterialsPage.jsx', import.meta.url)), 'utf8')
const selectSource = readFileSync(fileURLToPath(new URL('../../components/SearchableSelect.jsx', import.meta.url)), 'utf8')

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

test('MaterialsPage.css scopes every selector to materials page or its dialog', () => {
  const selectors = extractCssSelectors(cssSource)
  assert.ok(selectors.length > 0)
  const leaked = selectors.filter(sel => !sel.startsWith('.materials-page') && !sel.startsWith('.ui-dialog:has(.materials-') && !sel.startsWith('.ui-overlay:has(.materials-'))
  assert.deepEqual(leaked, [], `Found unprefixed selectors: ${leaked.join(', ')}`)
})

test('material dialog and drop zones preserve the approved structure without cover upload', () => {
  assert.ok(!pageSource.includes('上传封面'))
  assert.match(pageSource, /import \{[^}]*\bDialog\b[^}]*\} from '\.\.\/\.\.\/components\/ui'/)
  assert.equal((pageSource.match(/<Dialog/g) || []).length, 1)
  assert.ok(pageSource.includes("busy={workspace.busy === 'confirm'}"))
  assert.ok(pageSource.includes("disabled={workspace.busy === 'confirm'}"))
  assert.equal((pageSource.match(/<DropZone/g) || []).length, 2)
  assert.ok(pageSource.includes('accept=".txt,text/plain"'))
  assert.ok(pageSource.includes('accept="image/jpeg,image/png,image/webp"'))
  assert.ok(pageSource.includes('onFiles={files => onFile(files[0] || null)}'))
  assert.ok(pageSource.includes('onFiles={files => onFiles(files)}'))
  assert.ok(pageSource.includes('multiple'))
  assert.match(cssSource, /\.ui-overlay:has\(\.materials-dialog-body\)\s*\{\s*z-index:\s*55;\s*\}/)
})

test('SearchableSelect skips same values while real account and note changes keep the original resets', () => {
  assert.match(selectSource, /if \(String\(option.value\) !== String\(value\)\) onChange\(option.value\)/)
  assert.equal(pageSource.match(/const handleAccountSelect = value => \{[\s\S]*?\n {2}\}/)?.[0], `const handleAccountSelect = value => {
    const nextId = value ? Number(value) : null
    abortOperation()
    revokeObjectUrls()
    workspaceNoteIdRef.current = null
    setWorkspace(current => resetForAccountChange(current, nextId))
    onAccountChange?.(nextId, { allowDirty: true })
  }`)
  assert.equal(pageSource.match(/const handleNoteSelect = value => \{[\s\S]*?\n {2}\}/)?.[0], `const handleNoteSelect = value => {
    const nextId = value ? Number(value) : null
    abortOperation()
    revokeObjectUrls()
    workspaceNoteIdRef.current = nextId
    setWorkspace(current => resetForNoteChange(current, accountId, nextId))
    onNoteChange?.(nextId)
  }`)
})

test('material dictionaries only accept their own keys', () => {
  for (const table of ['ACTION_LABELS', 'OCR_STATUS_LABELS', 'SOURCE_LABELS']) {
    assert.ok(pageSource.includes(`Object.hasOwn(${table},`), `${table} must use Object.hasOwn`)
  }
  assert.doesNotMatch(pageSource, /SOURCE_LABELS\[value\] \|\|/)
  assert.doesNotMatch(pageSource, /OCR_STATUS_LABELS\[item.status\] \|\|/)
})

test('image ordering buttons are independent and never nested', () => {
  const operation = pageSource.match(/function _OcrOperation[\s\S]*?function _StructuredPreview/)?.[0] || ''
  assert.ok(operation)
  let depth = 0
  let maxDepth = 0
  for (const match of operation.matchAll(/<(\/?)button\b[^>]*>/g)) {
    depth += match[1] ? -1 : 1
    maxDepth = Math.max(maxDepth, depth)
    assert.ok(depth >= 0, 'button closes before it opens')
  }
  assert.equal(depth, 0)
  assert.equal(maxDepth, 1)
  assert.equal((operation.match(/className="materials-order-button"/g) || []).length, 2)
})
