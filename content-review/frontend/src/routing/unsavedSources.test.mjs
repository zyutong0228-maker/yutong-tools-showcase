import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const unsavedContextPath = fileURLToPath(new URL('./UnsavedChangesContext.jsx', import.meta.url))
const importPagePath = fileURLToPath(new URL('../features/import/ImportPage.jsx', import.meta.url))
const materialsPagePath = fileURLToPath(new URL('../features/import/MaterialsPage.jsx', import.meta.url))
const analysisPagePath = fileURLToPath(new URL('../features/analysis/AnalysisPage.jsx', import.meta.url))

const unsavedContextSource = readFileSync(unsavedContextPath, 'utf8')
const importPageSource = readFileSync(importPagePath, 'utf8')
const materialsPageSource = readFileSync(materialsPagePath, 'utf8')
const analysisPageSource = readFileSync(analysisPagePath, 'utf8')

test('isDirty aggregates any dirty source and cleanup always clears its own flag', () => {
  assert.match(unsavedContextSource, /const isDirty = Object\.keys\(dirtySources\)\.length > 0/)
  assert.match(unsavedContextSource, /setDirty\?\.\(source, dirty\)/)
  assert.match(unsavedContextSource, /return \(\) => setDirty\?\.\(source, false\)/)
  assert.match(unsavedContextSource, /blocker\.state !== 'blocked'/)
  assert.match(unsavedContextSource, /window\.confirm\(LEAVE_MESSAGE\)/)
})

test('the leave confirmation copy is stable', () => {
  assert.ok(unsavedContextSource.includes('当前有未保存内容，离开后将丢失。是否继续？'))
})

test('the import page marks the workbench dirty when any excel, preview, text or OCR input is present', () => {
  assert.match(importPageSource, /const hasUnsavedImport = importMode !== 'materials' && Boolean\(/)
  assert.match(importPageSource, /excelFile \|\| excelPreview \|\| contentPreview \|\| contentText\.trim\(\) \|\|/)
  assert.match(importPageSource, /ocrForContentImages\.length > 0 \|\| Object\.values\(ocrForm\)\.some\(value => String\(value \|\| ''\)\.trim\(\)\)/)
  assert.match(importPageSource, /useUnsavedChanges\('import', hasUnsavedImport\)/)
})

test('the materials page only counts unfinished edits toward unsaved state', () => {
  assert.match(materialsPageSource, /const hasUnsavedMaterials = !workspace\.receipt && Boolean\(/)
  assert.match(materialsPageSource, /workspace\.manualBody\.trim\(\)/)
  assert.match(materialsPageSource, /\|\| workspace\.structuredFile/)
  assert.match(materialsPageSource, /\|\| workspace\.bodyImages\.length/)
  assert.match(materialsPageSource, /\|\| workspace\.preview,/)
  assert.match(materialsPageSource, /useUnsavedChanges\('materials', hasUnsavedMaterials\)/)
})

test('the diagnosis page only tracks a cover draft for notes that have no cover yet', () => {
  // baseline-pinned: 有封面时草稿不算脏、其他字段编辑不计入，现状如此，待决
  assert.match(analysisPageSource, /const hasUnsavedNoteEdit = Boolean\(\s*selectedNote && \(\s*\(!selectedNote\.cover_url && coverDraft\.trim\(\)\)/)
  assert.match(analysisPageSource, /useUnsavedChanges\('diagnosis-note-edit', hasUnsavedNoteEdit\)/)
})
