import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const pageSource = readFileSync(fileURLToPath(new URL('./MatrixOverviewPage.jsx', import.meta.url)), 'utf8')

test('TOP content opens the selected note drawer with its account and note ids', () => {
  assert.ok(pageSource.includes("setPage?.('notes', { accountId: note.account_id, noteId: note.id })"))
  assert.ok(!pageSource.includes("setPage('notes')"))
})
