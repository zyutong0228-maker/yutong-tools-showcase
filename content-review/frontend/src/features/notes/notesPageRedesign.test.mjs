import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const notesPageSource = readFileSync(
  fileURLToPath(new URL('./NotesPage.jsx', import.meta.url)),
  'utf8',
)
const detailPanelSource = readFileSync(
  fileURLToPath(new URL('./NoteDetailPanel.jsx', import.meta.url)),
  'utf8',
)

test('content page migrates from RightPanel to B1 Drawer and protects Esc layering', () => {
  assert.doesNotMatch(notesPageSource, /\bRightPanel\b/)
  assert.match(notesPageSource, /<Drawer[\s\S]*open=\{Boolean\(selectedNote\)\}[\s\S]*busy=\{Boolean\(deleteConfirmNote\)\}/)
})

test('content page delete confirmation uses B1 Dialog with cancel before confirm', () => {
  const actionsMatch = notesPageSource.match(/<Dialog[\s\S]*?actions=\{\(\s*<>([\s\S]*?)<\/>\s*\)\}/)
  assert.ok(actionsMatch, 'expected B1 Dialog actions in NotesPage.jsx')
  const actionsBlock = actionsMatch[1]
  const cancelIndex = actionsBlock.indexOf('取消')
  const confirmIndex = actionsBlock.indexOf('确认移除')
  assert.ok(cancelIndex > -1 && confirmIndex > -1, 'expected cancel and confirm labels in Dialog actions')
  assert.ok(cancelIndex < confirmIndex, 'cancel button must appear before confirm button')
})

test('content page error state offers reload action calling notesResource.reload', () => {
  assert.match(notesPageSource, /notesResource\.status === 'error'[\s\S]*notesResource\.reload\(\)/)
  assert.match(notesPageSource, /重新加载/)
})

test('content detail panel uses neutral performance tags and keeps material help', () => {
  assert.doesNotMatch(detailPanelSource, /badge-\$\{/)
  assert.match(detailPanelSource, /<_MaterialLevelHelp>\{detailAnalysis\.materialLabel\}<\/_MaterialLevelHelp>/)
})
