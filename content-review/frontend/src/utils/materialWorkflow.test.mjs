import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

import {
  canConfirmMaterialPreview,
  canStartMaterialPreview,
  createMaterialOperationState,
  focusMaterialNotePicker,
  formatMaterialPublishTime,
  MATERIAL_MODES,
  materialAnalysisSummary,
  materialContentSummary,
  materialGapLabel,
  materialLevelLabel,
  materialUserErrorMessage,
  reorderBodyImages,
  resetForAccountChange,
  resetForNoteChange,
} from './materialWorkflow.js'

const pagePath = fileURLToPath(new URL('../features/import/MaterialsPage.jsx', import.meta.url))
const cssPath = fileURLToPath(new URL('../features/import/MaterialsPage.css', import.meta.url))
const appPath = fileURLToPath(new URL('../App.jsx', import.meta.url))
const importPagePath = fileURLToPath(new URL('../features/import/ImportPage.jsx', import.meta.url))
const routesPath = fileURLToPath(new URL('../routing/routes.js', import.meta.url))
const routedPagePath = fileURLToPath(new URL('../routing/AppRoutes.jsx', import.meta.url))
const workflowPath = fileURLToPath(new URL('./materialWorkflow.js', import.meta.url))

test('account and note changes clear every operation artifact', () => {
  const dirty = {
    ...createMaterialOperationState('ocr'),
    manualBody: '旧草稿',
    structuredFile: { name: 'old.txt' },
    coverFile: { name: 'old.png' },
    bodyImages: [{ id: 'old-image' }],
    ocrOwnershipConfirmed: true,
    preview: { preview_session_id: 'old-session' },
    confirmOpen: true,
    receipt: { ok: true },
    error: '旧错误',
    busy: 'confirm',
  }
  const accountChanged = resetForAccountChange(dirty, 9)
  assert.equal(accountChanged.accountId, 9)
  assert.equal(accountChanged.noteId, null)
  assert.equal(accountChanged.manualBody, '')
  assert.equal(accountChanged.structuredFile, null)
  assert.equal(accountChanged.coverFile, null)
  assert.deepEqual(accountChanged.bodyImages, [])
  assert.equal(accountChanged.ocrOwnershipConfirmed, false)
  assert.equal(accountChanged.preview, null)
  assert.equal(accountChanged.confirmOpen, false)
  assert.equal(accountChanged.receipt, null)
  assert.equal(accountChanged.error, '')
  assert.equal(accountChanged.busy, '')

  const noteChanged = resetForNoteChange(dirty, 9, 31)
  assert.equal(noteChanged.accountId, 9)
  assert.equal(noteChanged.noteId, 31)
  assert.equal(noteChanged.manualBody, '')
  assert.equal(noteChanged.preview, null)
  assert.deepEqual(noteChanged.bodyImages, [])
})

test('preview start requires an explicit account note and mode input', () => {
  const base = createMaterialOperationState('manual')
  assert.equal(canStartMaterialPreview(base), false)
  assert.equal(canStartMaterialPreview({ ...base, accountId: 1, noteId: 2, manualBody: '正文' }), true)
  assert.equal(canStartMaterialPreview({ ...base, accountId: 1, manualBody: '正文' }), false)
  assert.equal(canStartMaterialPreview({ ...base, accountId: 1, noteId: 2, manualBody: '   ' }), false)
  assert.equal(canStartMaterialPreview({ ...base, accountId: 1, noteId: 2, mode: 'structured', structuredFile: { name: 'a.txt' } }), true)
  assert.equal(canStartMaterialPreview({ ...base, accountId: 1, noteId: 2, mode: 'cover', coverFile: { name: 'a.png' } }), false)
  assert.equal(canStartMaterialPreview({ ...base, accountId: 1, noteId: 2, mode: 'ocr', bodyImages: [{ id: 1 }], ocrOwnershipConfirmed: false }), false)
  assert.equal(canStartMaterialPreview({ ...base, accountId: 1, noteId: 2, mode: 'ocr', bodyImages: [{ id: 1 }], ocrOwnershipConfirmed: true }), true)
})

test('confirm stays unavailable before a confirmable preview and while busy', () => {
  const state = createMaterialOperationState()
  assert.equal(canConfirmMaterialPreview(state), false)
  assert.equal(canConfirmMaterialPreview({ ...state, preview: { confirmable: true } }), true)
  assert.equal(canConfirmMaterialPreview({ ...state, preview: { confirmable: false } }), false)
  assert.equal(canConfirmMaterialPreview({ ...state, preview: { confirmable: true }, busy: 'confirm' }), false)
})

test('the note picker helper scrolls to and focuses the existing select', () => {
  const calls = []
  const element = {
    scrollIntoView: options => calls.push(['scroll', options]),
    focus: options => calls.push(['focus', options]),
  }

  assert.equal(focusMaterialNotePicker(element), true)
  assert.deepEqual(calls, [
    ['scroll', { behavior: 'smooth', block: 'center' }],
    ['focus', { preventScroll: true }],
  ])
  assert.equal(focusMaterialNotePicker(null), false)
})

test('publish time is shown once without seconds and falls back to the known date', () => {
  assert.equal(formatMaterialPublishTime('2026-07-02 21:57:38', '2026-07-02'), '2026-07-02 21:57')
  assert.equal(formatMaterialPublishTime('2026-07-02T21:57:38', '2026-07-02'), '2026-07-02 21:57')
  assert.equal(formatMaterialPublishTime('', '2026-07-02'), '2026-07-02')
  assert.equal(formatMaterialPublishTime('', ''), '未记录具体时间')
})

test('material source labels cover the three preview sources exposed by the backend', () => {
  const pageSource = readFileSync(pagePath, 'utf8')
  const labelsBlock = pageSource.match(/const SOURCE_LABELS = \{([\s\S]*?)\n\}/)
  assert.ok(labelsBlock, 'SOURCE_LABELS should be defined in MaterialsPage.jsx')
  for (const key of ['manual_input', 'structured_text_file', 'local_body_image_upload']) {
    assert.match(labelsBlock[1], new RegExp(`^\\s*${key}:\\s*'`, 'm'), `SOURCE_LABELS missing ${key}`)
  }
})

test('material modes exclude cover upload even though the backend validates cover files', () => {
  // baseline-pinned: 后端已有 /api/materials/cover/preview（source=manual_upload），但封面上传未在前端 mode 中暴露，钉住现状待决
  assert.deepEqual(MATERIAL_MODES.map(mode => mode.key), ['manual', 'structured', 'ocr'])
  assert.equal(MATERIAL_MODES.some(mode => mode.key === 'cover'), false)
})

test('material level labels reuse the P28E level meanings and keep unknown states explicit', () => {
  assert.equal(materialLevelLabel('M0'), 'M0 · 仅有标题和数据')
  assert.equal(materialLevelLabel('M1'), 'M1 · 已有可靠正文')
  assert.equal(materialLevelLabel('M2'), 'M2 · 已有正文和可靠封面')
  assert.equal(materialLevelLabel('M3'), 'M3 · 已有正文图片，文字待识别')
  assert.equal(materialLevelLabel('M4'), 'M4 · 正文、封面和图片文字较完整')
  assert.equal(materialLevelLabel(''), '材料状态待确认')
  assert.equal(materialLevelLabel('M9'), '材料状态待确认')
})

test('body image order is stable and changes only by explicit movement', () => {
  const images = [{ id: 'a' }, { id: 'b' }, { id: 'c' }]
  assert.deepEqual(reorderBodyImages(images, 1, -1).map(item => item.id), ['b', 'a', 'c'])
  assert.deepEqual(reorderBodyImages(images, 1, 1).map(item => item.id), ['a', 'c', 'b'])
  assert.deepEqual(reorderBodyImages(images, 0, -1), images)
  assert.deepEqual(reorderBodyImages(images, 2, 1), images)
})

test('analysis range follows the current P28E capability flags', () => {
  const m0 = materialAnalysisSummary({
    dataFacts: true,
    titleTextObservation: true,
    bodyTheme: false,
    bodyStructure: false,
    bodyOpening: false,
    bodyEnding: false,
    bodyCta: false,
    coverVisual: false,
    imageText: false,
    jointContentAnalysis: false,
  })
  assert.deepEqual(m0.current, ['数据表现', '标题内容'])
  assert.deepEqual(m0.afterSupplement, ['正文主题', '正文结构与节奏', '行动引导', '封面画面', '图片文字', '图文整体'])

  const m4 = materialAnalysisSummary({
    dataFacts: true,
    titleTextObservation: true,
    bodyTheme: true,
    bodyStructure: true,
    bodyOpening: true,
    bodyEnding: true,
    bodyCta: true,
    coverVisual: true,
    imageText: true,
    jointContentAnalysis: true,
  })
  assert.equal(m4.afterSupplement.length, 0)
})

test('current material summary uses existing parsing and evidence without exposing section markers', () => {
  const content = [
    '【页面描述】',
    '【未执行】',
    '【话题标签】',
    '#OCR验收 #材料补充',
    '【封面 OCR】',
    '【未执行】',
    '【正文图片 OCR】',
    '【未执行】',
    '【采集状态】',
    '待补充',
  ].join('\n')
  const summary = materialContentSummary(content)

  assert.deepEqual(summary, [
    { label: '当前正文', value: '暂无可靠正文' },
    { label: '话题标签', value: '#OCR验收 #材料补充' },
    { label: '封面文字', value: '尚未识别' },
    { label: '正文图片文字', value: '尚未识别' },
  ])
  assert.doesNotMatch(JSON.stringify(summary), /【页面描述】|【封面 OCR】|【正文图片 OCR】|【未执行】|【采集状态】/)
})

test('current material summary keeps hashtags separate from body state', () => {
  const summary = materialContentSummary('#OCR验收 #材料补充')
  assert.deepEqual(summary, [
    { label: '当前正文', value: '暂无可靠正文' },
    { label: '话题标签', value: '#OCR验收 #材料补充' },
  ])
  assert.equal(summary[0].value.includes('#OCR验收'), false)
})

test('current material summary reports reliable body and OCR progress from P28E evidence', () => {
  const summary = materialContentSummary([
    '【页面描述】',
    '这是一段经过确认的可靠正文。',
    '【封面 OCR】',
    '暑期学习计划',
    '【正文图片 OCR】',
    '图片1：第一段识别文字',
    '图片2：【未执行】',
    '【采集状态】',
    '正文图片 OCR: 部分完成',
  ].join('\n'))

  assert.deepEqual(summary, [
    { label: '当前正文', value: '已有可靠正文' },
    { label: '封面文字', value: '已识别' },
    { label: '正文图片文字', value: '部分识别' },
  ])
})

test('missing cover uses a neutral state without an unavailable action hint', () => {
  assert.equal(materialGapLabel('reliableCover'), '封面待补充')
  assert.notEqual(materialGapLabel('reliableCover'), '可补封面')
})

test('material errors are translated into user actions without technical details', () => {
  assert.equal(
    materialUserErrorMessage({ technicalMessage: '预览会话不存在或已过期', status: 400 }),
    '预览已失效，请重新生成预览',
  )
  assert.equal(
    materialUserErrorMessage({ technicalMessage: 'preview_digest SHA-256 mismatch', status: 400 }),
    '文件内容与预览不一致，请重新上传',
  )
  assert.equal(
    materialUserErrorMessage({ technicalMessage: 'database error validation exception', status: 500 }),
    '保存失败，原有内容没有被修改',
  )
})

test('content completion is embedded under data import while the material workflow stays explicit', () => {
  const pageSource = readFileSync(pagePath, 'utf8')
  const cssSource = readFileSync(cssPath, 'utf8')
  const appSource = readFileSync(appPath, 'utf8')
  const importPageSource = readFileSync(importPagePath, 'utf8')
  const routesSource = readFileSync(routesPath, 'utf8')
  const routedPageSource = readFileSync(routedPagePath, 'utf8')
  const workflowSource = readFileSync(workflowPath, 'utf8')

  assert.match(routesSource, /path: '\/materials', page: 'materialsLegacy', navKey: 'import'/)
  assert.match(routesSource, /materials: '\/import'/)
  assert.match(appSource, /\{ key: 'import', label: '数据导入' \}/)
  assert.doesNotMatch(appSource, /\{ key: 'materials', label: '材料补充' \}/)
  assert.doesNotMatch(appSource, /\n\s*materials:\s*\(/)
  assert.match(routedPageSource, /route\.page === 'materialsLegacy'/)
  assert.match(routedPageSource, /createElement\(LegacyMaterialsRedirect\)/)
  assert.match(importPageSource, /import \{ MaterialsWorkspace as _MaterialsWorkspace \} from '\.\/MaterialsPage\.jsx'/)
  assert.equal((importPageSource.match(/<_MaterialsWorkspace/g) || []).length, 1)
  assert.match(importPageSource, /importMode === 'materials' \? \(\s*<_MaterialsWorkspace/)
  assert.match(pageSource, /export function MaterialsWorkspace/)
  assert.match(pageSource, /embedded[\s\S]{0,300}?materials-page-header-slim/)
  assert.match(pageSource, /embedded \? 'materials-page materials-page-embedded' : 'page-shell materials-page'/)
  assert.match(cssSource, /\.materials-page-embedded\s*\{[\s\S]*?display:\s*flex/)

  for (const label of ['选择要补充的笔记', '当前已有材料', '选择补充方式', '手动补正文', '导入文本文件', '正文图片 OCR', '补充内容预览', '保存结果']) {
    assert.match(`${pageSource}\n${workflowSource}`, new RegExp(label))
  }
  assert.match(pageSource, /详细信息：账号 ID/)
  assert.match(pageSource, /笔记 ID/)
  assert.doesNotMatch(`${pageSource}\n${workflowSource}`, /上传封面|可补封面|服务端预览|确认写入|写入回执|数据库可确认的事实|可用能力 \{|P28E 证据对象|当前 schema/)
  assert.doesNotMatch(pageSource, /\{preview\.current_excerpt\s*\|\||\{item\.current_excerpt\s*\|\||\{item\.new_excerpt\s*\|\|/)
  assert.match(pageSource, /<_MaterialContentSummary/)
  assert.match(workflowSource, /parseContentSections/)
  assert.match(workflowSource, /evaluateMaterialEvidence/)
  assert.match(pageSource, /AbortController/)
  assert.match(pageSource, /import \{[^}]*\bDialog\b[^}]*\} from '\.\.\/\.\.\/components\/ui'/)
  assert.match(pageSource, /<Dialog/)
  assert.equal((pageSource.match(/<Dialog/g) || []).length, 1)
  assert.match(pageSource, /preview: message === '预览已失效，请重新生成预览' \? null/)
  assert.doesNotMatch(pageSource, /window\.confirm|window\.alert|window\.prompt/)
  assert.match(cssSource, /\.materials-page\s*\{\s*overflow-x:\s*clip/)
  assert.match(cssSource, /@media \(max-width:\s*1100px\)/)
  assert.match(cssSource, /@media \(max-width:\s*760px\)/)
})

test('materials target selection uses a stable grid and progressive workspace disclosure', () => {
  const pageSource = readFileSync(pagePath, 'utf8')
  const cssSource = readFileSync(cssPath, 'utf8')
  const workflowSource = readFileSync(workflowPath, 'utf8')

  assert.match(cssSource, /\.materials-picker-grid\s*\{[\s\S]*?grid-template-columns:\s*minmax\(0,\s*1fr\)\s+minmax\(0,\s*2fr\)/)
  assert.match(cssSource, /\.materials-picker-grid \.searchable-select-trigger\s*\{[\s\S]*?height:\s*40px/)
  assert.match(pageSource, /triggerRef=\{notePickerRef\}/)
  assert.match(pageSource, /id="materials-note-select"/)
  assert.match(pageSource, /focusMaterialNotePicker\(notePickerRef\.current\)/)
  assert.match(pageSource, /<h3>\{loading \? '正在读取所选笔记' : '请先选择要补充的笔记'\}<\/h3>/)
  assert.match(pageSource, /选择具体笔记后，即可补充正文、导入文本文件或识别图片文字/)
  assert.match(pageSource, /\{target \? \(\s*<>\s*<div className="materials-mode-tabs"/)
  assert.match(pageSource, /\{target && \(\s*<_PreviewPanel/)
  assert.doesNotMatch(`${pageSource}\n${workflowSource}`, /导入结构化文本|选择结构化文本文件|结构化文本文件/)
})

test('selected material target aligns title publish time and level in balanced columns', () => {
  const pageSource = readFileSync(pagePath, 'utf8')
  const cssSource = readFileSync(cssPath, 'utf8')

  assert.match(pageSource, /<dl className="materials-target-summary">/)
  assert.match(pageSource, /className="materials-target-item"/)
  assert.match(pageSource, /<dt>标题<\/dt>/)
  assert.match(pageSource, /<dt>发布时间<\/dt>/)
  assert.match(pageSource, /<dt>材料等级<\/dt>/)
  assert.match(pageSource, /className="materials-target-title" title=\{target\.title\}>\{target\.title\}<\/strong>/)
  assert.match(cssSource, /\.materials-target-summary\s*\{[\s\S]*?grid-template-columns:\s*repeat\(3,\s*minmax\(0,\s*1fr\)\)/)
  assert.match(cssSource, /\.materials-target-summary\s*\{[\s\S]*?align-items:\s*start/)
  assert.match(cssSource, /\.materials-target-title\s*\{[\s\S]*?-webkit-line-clamp:\s*2/)
  assert.match(pageSource, /\{targetPublishTime\}/)
  assert.match(pageSource, /<time dateTime=\{target\.publish_at \|\| target\.publish_date \|\| undefined\}>/)
  assert.match(pageSource, /materialLevelLabel\(evidence\?\.materialLevel\)/)
  assert.match(pageSource, /详细信息：账号 ID/)
  const targetSummary = pageSource.match(/<div className="materials-target-lock"[\s\S]*?<\/dl>/)?.[0] || ''
  assert.doesNotMatch(targetSummary, /已选笔记|所属账号|materials-target-account|materials-target-kicker/)
  assert.doesNotMatch(pageSource, /按当前材料判断/)
  assert.doesNotMatch(pageSource, /<strong>\{target\.publish_date \|\| '未记录'\}<\/strong><small>\{target\.publish_at/)
  assert.doesNotMatch(cssSource, /\.materials-target-primary|\.materials-target-secondary|\.materials-target-meta/)
})
