import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const notesPagePath = fileURLToPath(new URL('../features/notes/NotesPage.jsx', import.meta.url))
const notesPageSource = readFileSync(notesPagePath, 'utf8')

test('notes sorting and pagination push history so browser back restores each layer', () => {
  assert.match(notesPageSource, /onRouteStateChange\?\.\(\{ sort: nextOrder === 'asc' \? `\$\{field\}-asc` : field, page: 1 \}, \{ replace: false \}\)/)
  assert.match(notesPageSource, /onRouteStateChange\?\.\(\{ page \}, \{ replace: false \}\)/)
  assert.equal((notesPageSource.match(/\{ replace: false \}/g) || []).length, 2)
})

test('notes search, filters and note selection keep replacing the current entry', () => {
  assert.match(notesPageSource, /setSearch\(e\.target\.value\); onRouteStateChange\?\.\(\{ query: e\.target\.value, page: 1 \}, \{ replace: true \}\)/)
  assert.match(notesPageSource, /onRouteStateChange\?\.\(\{ period: 'all', from: '', to: '', query: '', page: 1, accountIds: getNoteAccountRouteIds\(normalizedIds, accountId\) \}, \{ replace: true \}\)/)
  assert.match(notesPageSource, /onRouteStateChange\?\.\(\{ noteId: null \}, \{ replace: true \}\)/)
})
