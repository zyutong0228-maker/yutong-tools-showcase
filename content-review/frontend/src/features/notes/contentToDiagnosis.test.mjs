import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const routesSource = readFileSync(fileURLToPath(new URL('../../routing/AppRoutes.jsx', import.meta.url)), 'utf8')
const notesPageSource = readFileSync(fileURLToPath(new URL('./NotesPage.jsx', import.meta.url)), 'utf8')
const detailPanelSource = readFileSync(fileURLToPath(new URL('./NoteDetailPanel.jsx', import.meta.url)), 'utf8')

test('content drawer diagnosis entry carries the note account and id', () => {
  assert.match(detailPanelSource, /setPage\?\.\('analysis', \{ accountId: note\.account_id, noteId: note\.id \}\)/)
  assert.match(detailPanelSource, /诊断这篇 →/)
  assert.match(notesPageSource, /<NoteDetailPanel[\s\S]*setPage=\{setPage\}/)
})

test('content route receives navigatePage without adding history writes', () => {
  assert.match(routesSource, /createElement\(NotesPage, \{[^\n]*setPage: context\.navigatePage/)
  assert.equal((notesPageSource.match(/\{ replace: false \}/g) || []).length, 2)
})

test('content account selection restores from URL and writes changes with replace', () => {
  assert.match(notesPageSource, /resolveNoteAccountSelection\(\{ accountId, routeAccountIds: routeState\?\.accountIds, accounts \}\)/)
  assert.match(notesPageSource, /onRouteStateChange\?\.\(\{ accountIds: getNoteAccountRouteIds\(normalizedIds, accountId\) \}, \{ replace: true \}\)/)
  assert.equal((notesPageSource.match(/\{ replace: false \}/g) || []).length, 2)
})

test('current account checkbox stays checked and disabled with a current-account hint', () => {
  assert.match(notesPageSource, /const isCurrentAccount = Number\(account\.id\) === Number\(accountId\)/)
  assert.match(notesPageSource, /disabled=\{isCurrentAccount \|\| isLastSelected\}/)
  assert.match(notesPageSource, /title=\{isCurrentAccount \? '当前账号' : isLastSelected \? '至少保留一个账号' : undefined\}/)
  assert.match(notesPageSource, /title=\{accountId \? '清空后只保留当前账号' : '清空后保底保留第一个账号'\}/)
})
