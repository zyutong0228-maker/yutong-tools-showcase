import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const appPath = fileURLToPath(new URL('../App.jsx', import.meta.url))
const analysisPagePath = fileURLToPath(new URL('../features/analysis/AnalysisPage.jsx', import.meta.url))
const importPagePath = fileURLToPath(new URL('../features/import/ImportPage.jsx', import.meta.url))
const materialsPagePath = fileURLToPath(new URL('../features/import/MaterialsPage.jsx', import.meta.url))
const routesPath = fileURLToPath(new URL('./routes.js', import.meta.url))
const routingStatePath = fileURLToPath(new URL('./routingState.js', import.meta.url))
const routedPagePath = fileURLToPath(new URL('./AppRoutes.jsx', import.meta.url))

const appSource = readFileSync(appPath, 'utf8')
const analysisPageSource = readFileSync(analysisPagePath, 'utf8')
const importPageSource = readFileSync(importPagePath, 'utf8')
const materialsPageSource = readFileSync(materialsPagePath, 'utf8')
const routesSource = readFileSync(routesPath, 'utf8')
const routingStateSource = readFileSync(routingStatePath, 'utf8')
const routedPageSource = readFileSync(routedPagePath, 'utf8')

test('data import exposes exactly three top-level tasks', () => {
  const modes = importPageSource.match(/const IMPORT_MODES = \[[\s\S]*?\n\]/)?.[0] || ''
  const entries = [...modes.matchAll(/\{ key: '([^']+)', label: '([^']+)' \}/g)]
    .map(match => ({ key: match[1], label: match[2] }))

  assert.deepEqual(entries, [
    { key: 'excel', label: '笔记数据' },
    { key: 'weekly', label: '账号周数据' },
    { key: 'materials', label: '内容补全' },
  ])
  assert.match(routingStateSource, /tabs: \['excel', 'weekly', 'materials', 'content'\]/)
  assert.doesNotMatch(modes, /正文封面|材料补充/)
})

test('the legacy structured note import remains reachable inside note data', () => {
  assert.match(importPageSource, /defaultMode === 'content' \? 'text' : 'excel'/)
  assert.match(importPageSource, /const routeTab = nextSource === 'text' \? 'content' : 'excel'/)
  assert.match(importPageSource, />\s*Excel 数据表\s*<\/button>/)
  assert.match(importPageSource, />\s*正文封面文本\s*<\/button>/)
  assert.match(importPageSource, /effectiveImportMode === 'content' && renderContentMode\(\)/)
  assert.match(importPageSource, /uploadImport\('textOcr'/)
  assert.match(importPageSource, /recognizeImageUrls\(/)
  assert.match(importPageSource, /previewTextImport\(/)
  assert.match(importPageSource, /confirmNoteImport\(/)
})

test('content completion mounts one existing workspace without the import workbench shell', () => {
  assert.equal((importPageSource.match(/<_MaterialsWorkspace/g) || []).length, 1)
  assert.match(importPageSource, /importMode === 'materials' \? \(\s*<_MaterialsWorkspace/)
  assert.match(importPageSource, /\) : \(\s*<>\s*\{\/\* Main Workbench \*\/\}\s*<div className="import-workbench">/)
  assert.match(importPageSource, /embedded/)
  assert.match(materialsPageSource, /export function MaterialsWorkspace/)
  assert.match(materialsPageSource, /embedded \? 'materials-page materials-page-embedded' : 'page-shell materials-page'/)
  assert.match(materialsPageSource, /materials-page-header-slim/)
  assert.match(materialsPageSource, /不会创建新笔记，也不会修改阅读、点赞等表现数据/)
})

test('content completion keeps the original empty state and three material operations', () => {
  assert.match(materialsPageSource, /请先选择要补充的笔记/)
  assert.match(materialsPageSource, /选择具体笔记后，即可补充正文、导入文本文件或识别图片文字/)
  assert.match(materialsPageSource, /workspace\.mode === 'manual'/)
  assert.match(materialsPageSource, /workspace\.mode === 'structured'/)
  assert.match(materialsPageSource, /workspace\.mode === 'ocr'/)
  assert.match(materialsPageSource, /MATERIAL_MODES\.map/)
  assert.match(materialsPageSource, /canStartMaterialPreview/)
  assert.match(materialsPageSource, /canConfirmMaterialPreview/)
})

test('route note preselection uses an account-scoped numeric ID and clears with account changes', () => {
  assert.match(materialsPageSource, /notes\.some\(note => Number\(note\.id\) === requestedNoteId\)/)
  assert.doesNotMatch(materialsPageSource, /note\.title\s*===\s*target|find\([^)]*title/)
  assert.match(materialsPageSource, /onAccountChange\?\.\(nextId, \{ allowDirty: true \}\)/)
  assert.match(materialsPageSource, /onNoteChange\?\.\(nextId\)/)
  assert.match(appSource, /const handleAccountChange[\s\S]*?accountId: nextId,\s*noteId: null,/)
  assert.match(routedPageSource, /createElement\(ImportPage, \{ accountId: context\.selectedAccount, accounts: context\.accounts,/)
  assert.match(importPageSource, /function ImportPage\(\{\s*accountId,\s*accounts = \[\],/)
  assert.doesNotMatch(importPageSource, /getAccounts\(\)\.then\(setAccounts\)/)
  assert.match(importPageSource, /noteId=\{routeState\?\.noteId\}/)
  assert.match(importPageSource, /onRouteStateChange\?\.\(\{ noteId: nextNoteId \}, \{ allowDirty: true \}\)/)
})

test('the sidebar has one import entry and the old route redirects without mounting an old page', () => {
  assert.match(appSource, /\{ key: 'import', label: '数据导入' \}/)
  assert.doesNotMatch(appSource, /\{ key: 'materials', label: '材料补充' \}/)
  assert.doesNotMatch(appSource, /\n\s*materials:\s*\(/)
  assert.match(routesSource, /\{ path: '\/materials', page: 'materialsLegacy', navKey: 'import' \}/)
  assert.match(routesSource, /materials: '\/import'/)
  assert.match(routedPageSource, /function LegacyMaterialsRedirect/)
  assert.match(routedPageSource, /pathname: '\/import'/)
  assert.match(routedPageSource, /buildLegacyMaterialsRedirectSearch\(location\.search\)/)
  assert.match(routedPageSource, /<Navigate to=\{\{ pathname: '\/import', search \}\} replace \/>/)
  assert.doesNotMatch(routedPageSource, /createElement\(MaterialsPage/)
})

test('route-driven tabs support refresh history and deliberate workspace unmounting', () => {
  assert.match(importPageSource, /resolveVisibleImportMode\(defaultMode\)/)
  assert.match(importPageSource, /setImportMode\(resolveVisibleImportMode\(defaultMode\)\)/)
  assert.match(importPageSource, /onRouteStateChange\(\{ tab: mode \}, \{ allowDirty: false \}\)/)
  assert.match(importPageSource, /importMode !== 'materials' && Boolean/)
  assert.match(materialsPageSource, /useEffect\(\(\) => \(\) => \{\s*abortOperation\(\)\s*revokeObjectUrls\(\)/)
})

test('frontend entry points do not create new links to the legacy address', () => {
  const combined = `${appSource}\n${analysisPageSource}\n${importPageSource}\n${materialsPageSource}`
  assert.doesNotMatch(combined, /navigate\(['"]\/materials|href=["']\/materials|to=["']\/materials/)
  assert.doesNotMatch(combined, /setPage\?\.\(['"]materials|setPage\(['"]materials/)
  assert.match(analysisPageSource, /setPage\?\.\('contentCompletion', \{\s*accountId: selectedNote\.account_id \|\| selectedAccount,\s*noteId: selectedNote\.id/)
  assert.equal((analysisPageSource.match(/onClick=\{openContentCompletion\}/g) || []).length, 2)
  assert.match(analysisPageSource, /className="analysis-result-back-btn analysis-result-supplement-btn"\s*onClick=\{openContentCompletion\}/)
  assert.doesNotMatch(analysisPageSource, /manualContent|saveManualContent|<summary>补充笔记正文<\/summary>/)
  assert.match(analysisPageSource, /<summary>补充封面链接<\/summary>/)
  assert.match(analysisPageSource, /saveNoteFields\(\{ cover_url: url \}/)
})

test('account selection is scoped to server and user; account changes reset the note link', () => {
  assert.match(appSource, /const ACCOUNT_SELECTION_STORAGE_PREFIX = 'fanpan_selected_account'/)
  assert.match(appSource, /`\$\{ACCOUNT_SELECTION_STORAGE_PREFIX\}:\$\{serverBootId \|\| 'legacy_runtime'\}:\$\{authInfo.user\?\.user_id \|\| 'legacy'\}`/)
  assert.match(appSource, /const handleAccountChange[\s\S]*?accountId: nextId,\s*noteId: null,/)
})
