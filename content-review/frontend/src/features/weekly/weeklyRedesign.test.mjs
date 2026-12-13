import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const entrySource = read('../../components/weekly/ReportEntry.jsx')
const entryCss = read('../../components/weekly/ReportEntry.css')
const weeklySource = read('./WeeklyReportPage.jsx')
const weeklyCss = read('./WeeklyReportPage.css')
const singleSource = read('../../components/weekly/SingleReportView.jsx')
const singleCss = read('../../components/weekly/SingleReportView.css')
const matrixSource = read('../../components/weekly/MatrixReportView.jsx')
const matrixCss = read('../../components/weekly/MatrixReportView.css')
const matrixLocalSource = read('../../components/weekly/MatrixLocalReport.jsx')
const matrixLocalCss = read('../../components/weekly/MatrixLocalReport.css')
const tabsSource = read('../reports/MatrixReportTabs.jsx')
const historySource = read('../reports/ReportHistoryPage.jsx')
const detailSource = read('../reports/ReportDetailPage.jsx')
const taskHistorySource = read('../../components/weekly/ReportTaskHistory.jsx')
const taskCss = read('../../components/GenerationTaskStatus.css')

function openingTag(source, marker, tagName = 'button') {
  const markerIndex = source.indexOf(marker)
  assert.ok(markerIndex >= 0, `missing marker ${marker}`)
  const start = source.lastIndexOf(`<${tagName}`, markerIndex)
  assert.ok(start >= 0, `missing opening tag ${tagName} for ${marker}`)
  let depth = (source.slice(start, markerIndex).match(/\{/g) || []).length - (source.slice(start, markerIndex).match(/\}/g) || []).length
  let end = markerIndex
  while (end < source.length) {
    if (source[end] === '{') depth += 1
    else if (source[end] === '}') depth -= 1
    else if (source[end] === '>' && depth === 0) break
    end += 1
  }
  assert.ok(end > start && end < source.length, `unclosed opening tag ${tagName} for ${marker}`)
  return source.slice(start, end + 1)
}

function assertControl(source, marker, expression, tagName) {
  const tag = openingTag(source, marker, tagName)
  assert.ok(tag.includes(expression), `${marker} is missing ${expression}: ${tag}`)
}

function splitCssSelectors(header) {
  const selectors = []
  let depth = 0
  let start = 0
  for (let index = 0; index < header.length; index += 1) {
    if (header[index] === '(') depth += 1
    else if (header[index] === ')') depth -= 1
    else if (header[index] === ',' && depth === 0) {
      selectors.push(header.slice(start, index).trim())
      start = index + 1
    }
  }
  selectors.push(header.slice(start).trim())
  return selectors.filter(Boolean)
}

function extractCssSelectors(css) {
  const cleaned = css.replace(/\/\*[\s\S]*?\*\//g, '')
  const selectors = []
  let i = 0

  function parseBlock(inKeyframes = false) {
    let buffer = ''
    while (i < cleaned.length) {
      const character = cleaned[i]
      if (character === '}') { i += 1; return }
      if (character === '{') {
        i += 1
        const header = buffer.trim()
        buffer = ''
        if (header.startsWith('@keyframes')) parseBlock(true)
        else if (header.startsWith('@media') || header.startsWith('@supports')) parseBlock(false)
        else {
          if (!inKeyframes && header && !header.startsWith('@')) {
            splitCssSelectors(header).forEach(selector => selectors.push(selector))
          }
          let depth = 1
          while (i < cleaned.length && depth > 0) {
            if (cleaned[i] === '{') depth += 1
            else if (cleaned[i] === '}') depth -= 1
            i += 1
          }
        }
      } else {
        buffer += character
        i += 1
      }
    }
  }

  parseBlock()
  return selectors.filter(Boolean)
}

function assertScoped(css, root, allowedPrefixes = []) {
  const selectors = extractCssSelectors(css)
  assert.ok(selectors.length > 0)
  const leaked = selectors.filter(selector => !selector.startsWith(root) && !allowedPrefixes.some(prefix => selector.startsWith(prefix)))
  assert.deepEqual(leaked, [], `unscoped selectors: ${leaked.join(' | ')}`)
}

test('weekly redesign scopes configuration and report styles to their own surfaces', () => {
  assertScoped(entryCss, '.we-page')
  assertScoped(singleCss, '.single-results-v3', [
    '.single-report-workbench.weekly-layout-v2',
    '.weekly-page-v2:has(',
    '.app-wrapper:has(.single-results-v3)',
    '.main-content:has(.weekly-page-v2',
    'html:has(.single-results-v3',
    'body:has(.single-results-v3',
  ])
  assertScoped(matrixCss, '.matrix-report-modern', [
    '.weekly-page-v2',
    '.main-content:has(.weekly-page-v2',
    '.weekly-settings-dialog',
    'html:has(.matrix-report-modern',
    'body:has(.matrix-report-modern',
    '.main-area:has(.matrix-report-modern',
  ])
  assertScoped(matrixLocalCss, '.matrix-local-reading', ['.matrix-report-modern .matrix-local-reading'])
})

test('weekly page B7 additions stay scoped including portal dialogs and print', () => {
  const start = weeklyCss.indexOf('/* B7 start */')
  const end = weeklyCss.indexOf('/* B7 end */', start)
  assert.ok(start >= 0 && end > start)
  const selectors = extractCssSelectors(weeklyCss.slice(start, end))
  const leaked = selectors.filter(selector => ![
    '.weekly-page-v2',
    '.report-history-page',
    '.report-detail-page',
    '.ui-dialog:has(.weekly-',
    'body:has(.weekly-page-v2) .ui-overlay:has(.weekly-',
    'body:has(.weekly-page-v2)',
  ].some(prefix => selector.startsWith(prefix)))
  assert.deepEqual(leaked, [])
})

test('legacy task stylesheet stays unchanged and weekly dialogs sit above the desktop sidebar', () => {
  assert.ok(taskCss.includes('.weekly-task-history summary { cursor: pointer; color: #526b89; font-weight: 600; }'))
  assert.ok(taskCss.includes('border-bottom: 1px solid #e7edf5;'))
  const mobileTaskRules = taskCss.slice(taskCss.indexOf('@media (max-width: 900px)'), taskCss.indexOf('@media (max-width: 800px)'))
  assert.doesNotMatch(mobileTaskRules, /weekly-task-history/)
  assert.ok(taskCss.includes('@media (max-width: 800px)'))
  for (const name of ['weekly-ai-confirmation', 'weekly-single-settings', 'weekly-matrix-settings', 'weekly-export-dialog']) {
    assert.ok(weeklyCss.includes(`body:has(.weekly-page-v2) .ui-overlay:has(.${name})`), `missing overlay scope ${name}`)
  }
  assert.match(weeklyCss, /body:has\(\.weekly-page-v2\) \.ui-overlay:has\(\.weekly-export-dialog\) \{ z-index: 55; \}/)
})

test('approved decorations are removed and the two report headers are fused', () => {
  assert.doesNotMatch(matrixSource, /MATRIX WEEKLY|✧/)
  assert.doesNotMatch(singleSource, /sr-avatar/)
  assert.doesNotMatch(matrixLocalSource, /Array\.from\(account\.name/)
  assert.match(matrixLocalSource, /className="account-rank" aria-hidden="true">\{String\(index \+ 1\)\.padStart\(2, '0'\)\}/)
  assert.match(singleSource, /<section className="sr-hero">[\s\S]*?className="sr-toolbar weekly-no-print"[\s\S]*?className="sr-report-head"/)
  assert.match(matrixSource, /<section className="mr-hero">[\s\S]*?className="mr-unified-toolbar weekly-no-print"[\s\S]*?className="mr-toolbar mlr-report-header"/)
  assert.doesNotMatch(entrySource, /先选报告范围，再选择周期与生成方式。|we-mode-icon/)
})

test('weekly status notice remains outside the matrix fused card', () => {
  const heroStart = matrixSource.indexOf('<section className="mr-hero">')
  const heroEnd = matrixSource.indexOf('</section>', heroStart)
  const status = matrixSource.indexOf('{statusNotice}', heroStart)
  assert.ok(heroStart >= 0 && heroEnd > heroStart && status > heroEnd)
})

test('legacy menu selectors and the native evidence dialog remain available', () => {
  for (const expression of ['sr-menu', 'sr-more-menu', 'aria-label="更多操作"', '<dialog', 'aria-label="数据口径"', 'sr-print-articles', 'sr-article-index']) {
    assert.ok(singleSource.includes(expression), `missing ${expression}`)
  }
  for (const expression of ['mr-export-menu', 'mr-generate', 'aria-label="更多报告操作"', 'role="group" aria-label="报告操作"', 'mr-toolbar', 'mlr-report-header', 'mr-breadcrumb']) {
    assert.ok(matrixSource.includes(expression), `missing ${expression}`)
  }
  assert.match(matrixLocalSource, /className="account-story-row"/)
})

test('generation, version, saving and export locks stay on their exact controls', () => {
  assert.ok(entrySource.includes('const missing = single && !selectedAccount'))
  assert.ok(entrySource.includes('const insufficient = !single && matrixIncludedAccountIds.length < 2'))
  assertControl(entrySource, 'className="we-primary"', 'disabled={generating || missing || insufficient}', 'Button')
  assertControl(entrySource, 'checked={allAccountsSelected}', 'disabled={!accounts.length}', 'input')
  assertControl(entrySource, 'disabled={m.required}', 'disabled={m.required}', 'input')

  assertControl(weeklySource, '>本地版</button>', 'disabled={busy || !linkedTask || !localReport}')
  assertControl(weeklySource, '>AI 版</button>', "disabled={busy || !linkedTask || task?.mode !== 'ai' || task?.status !== 'succeeded'}")
  assertControl(weeklySource, 'title="确认生成AI分析"', 'busy={busy}', 'Dialog')
  assertControl(weeklySource, '>先用本地版 / 补材料</Button>', 'disabled={busy}', 'Button')
  assertControl(weeklySource, '>确认调用AI</Button>', 'disabled={busy}', 'Button')
  assertControl(weeklySource, 'rangeState={',
    'rangeState={value => ({ active: value === periodMode, current: value === periodMode, disabled: busy })}',
    'SingleReportSettingsPanel')

  assertControl(singleSource, '>调整设置</button>', 'disabled={editing || saving || aiBusy}')
  assertControl(singleSource, '>← 返回配置</button>', 'disabled={saving}')
  assertControl(singleSource, '>报告历史</button>', 'disabled={saving}')
  assertControl(singleSource, 'className="sr-primary ui-btn ui-btn--primary ui-btn--sm"', 'disabled={editing || saving || aiBusy}')
  assertControl(singleSource, ">{saving ? '保存中…' : '完成并保存'}</button>", 'disabled={saving}')
  assertControl(singleSource, '>编辑报告</button>', 'disabled={saving}')
  assertControl(singleSource, 'onClick={() => onTimeRangeChange(range)}', 'disabled={state.disabled}')
  assertControl(singleSource, '>按设置重新生成本地版</button>', 'disabled={busy}')
  assertControl(singleSource, "{busy ? '生成中…' : aiError ?", 'disabled={busy}')
  assert.ok(singleSource.includes('{!aiActive && onGenerateLocal && <button type="button" className="ui-btn ui-btn--secondary" disabled={busy}'))
  assertControl(singleSource, '>重新生成{isAi ? \' AI 版\' : \'本地版\'}</button>', 'disabled={editing || saving}')

  assertControl(matrixSource, '>本地版</button>', 'disabled={aiOptimizing || saving || !canSwitchLocal}')
  assertControl(matrixSource, '>AI 版</button>', 'disabled={aiOptimizing || saving || (!canSwitchAi && !onAiOptimize)}')
  assertControl(matrixSource, '>AI 版</button>', "onClick={() => canSwitchAi ? onSwitchVersion?.('ai') : onAiOptimize?.()}")
  assertControl(matrixSource, ">{saving ? '保存中…' : '完成并保存'}</button>", 'disabled={saving || aiOptimizing}')
  assertControl(matrixSource, '>调整设置</button>', 'disabled={aiOptimizing || saving}')
  assertControl(matrixSource, 'className="mr-primary mr-generate ui-btn ui-btn--primary ui-btn--sm"', 'disabled={aiOptimizing || saving}')
  assert.ok(matrixSource.includes('{!historyMode && !statusNotice && <button type="button" className="mr-primary mr-generate'))
  assertControl(matrixSource, 'aria-disabled={exportPending || saving}', 'aria-disabled={exportPending || saving}', 'summary')
  for (const name of ['下载 Markdown', '打印 / 保存 PDF', '更多导出格式']) {
    assertControl(matrixSource, `>${name}</button>`, 'disabled={exportPending || saving}')
  }
  assertControl(matrixSource, '>编辑报告</button>', 'disabled={saving || aiOptimizing}')
  assertControl(matrixSource, ">← {historyMode ? '返回报告历史' : '返回配置'}</button>", 'disabled={aiOptimizing || saving}')
})

test('closed settings dialogs do not evaluate the single settings panel', () => {
  assert.match(weeklySource, /\{overlay === 'settings' && scope !== 'matrix' && <div className="weekly-single-settings">/)
})

test('success receipts use toast and matrix export no longer calls alert', () => {
  assert.doesNotMatch(weeklySource, /import ConfirmModal|actionStatus=\{notice\}/)
  for (const message of ['已另存新版本，原报告保持不变', '已复制报告', '已开始下载Markdown']) {
    assert.ok(weeklySource.includes(`toast({ message: '${message}', tone: 'ok' })`), `missing toast ${message}`)
  }
  assert.equal((weeklySource.match(/title="确认生成AI分析"/g) || []).length, 1)
  assert.match(weeklySource, /<Dialog open=\{Boolean\(confirmation\)\} title="确认生成AI分析"[\s\S]*?busy=\{busy\}/)
  const exportStart = tabsSource.indexOf('function ExportModal')
  const exportEnd = tabsSource.indexOf('const TABS', exportStart)
  const exportSource = tabsSource.slice(exportStart, exportEnd)
  assert.doesNotMatch(exportSource, /alert\(/)
  assert.match(exportSource, /closable=\{false\}/)
  assert.match(exportSource, /setFeedback\('已复制到剪贴板'\)/)
  assert.match(exportSource, /toast\(\{ message: '已打开打印窗口', tone: 'info' \}\)/)
  assert.match(exportSource, /const request = \+\+copyRequest\.current/)
  assert.match(exportSource, /onChange=\{value => \{ copyRequest\.current \+= 1; setActiveTab\(value\); setFeedback\(''\) \}\}/)
  assert.equal((exportSource.match(/if \(request === copyRequest\.current\) setFeedback\(/g) || []).length, 2)
})

test('local-only color overrides keep the approved neutral values and no selected-row border', () => {
  assert.match(singleCss, /\.single-results-v3\.sr-local \.sr-column\.selected \.sr-bar \{ background: var\(--ui-ink\); \}/)
  assert.match(singleCss, /\.single-results-v3\.sr-local \.sr-bar \{ background: var\(--ui-line-strong\); \}/)
  assert.match(singleCss, /\.single-results-v3\.sr-local \.sr-article-index button\[aria-pressed=true\] \{ border-left-width: 0; background: var\(--ui-sunk\);/)
  assert.match(matrixLocalCss, /\.matrix-local-reading \{ --mlr-paper: #f5f1e8; \}/)
  assert.match(matrixLocalCss, /linear-gradient\(112deg, var\(--ui-sunk\) 0%, var\(--ui-bg\) 54%, var\(--mlr-paper\) 100%\)/)
  assert.match(matrixLocalCss, /\.matrix-local-reading \.concentration-feature > strong \{ color: var\(--ui-ink\); \}/)
  assert.doesNotMatch(matrixLocalCss, /data-accent/)
})

test('report history and detail use the approved B7 surface without obsolete headers or badges', () => {
  assert.match(historySource, /className="weekly-page-v2 report-history-page"/)
  assert.match(historySource, /<PageHeader[\s\S]*?title="报告历史"/)
  assert.doesNotMatch(historySource, /按保存快照重新打开|weekly-report-badge/)
  assert.match(detailSource, /className="weekly-page-v2 report-detail-page"/)
  assert.doesNotMatch(detailSource, /报告 ID：|weekly-header-v2|weekly-toast/)
  assert.match(detailSource, /<span aria-hidden="true">← <\/span>报告历史/)
  assert.match(detailSource, /ui-banner ui-banner--warn weekly-no-print/)
  assert.ok(weeklyCss.includes('.report-detail-page .single-results-v3 .sr-menu { position: static; }'))
  assert.match(taskHistorySource, /weekly-task-notice is-warning ui-banner ui-banner--warn/)
  assert.match(taskHistorySource, /className="ui-btn ui-btn--secondary ui-btn--sm" onClick=\{resource\.reload\}/)
})

test('archive failures show toast without changing the archive operation or its reload order', () => {
  for (const source of [historySource, detailSource]) {
    const start = source.indexOf('const changeArchivedState')
    const changeSource = source.slice(start, source.indexOf('\n\n', start))
    assert.ok(start >= 0)
    assert.match(changeSource, /await runReportArchiveOperation\(report, \{ archiveReport, restoreReport, reload: resource\.reload \}\)/)
    assert.match(changeSource, /\} catch \{/)
    assert.match(changeSource, /report\.status === 'archived' \? '恢复失败，请稍后重试' : '归档失败，请稍后重试'/)
    assert.match(changeSource, /tone: 'err'/)
  }
  assert.match(detailSource, /const ok = downloadMarkdownExport\(createSnapshotMarkdownExport\(report\)\)/)
  assert.match(detailSource, /tone: ok \? 'ok' : 'warn'/)
})

test('report history filters and pagination keep their accessible names and lock expressions', () => {
  for (const label of ['报告类型', '账号筛选', '报告状态']) {
    assert.ok(historySource.includes(`aria-label="${label}"`), `missing filter ${label}`)
  }
  assert.ok(historySource.includes('disabled={page <= 1}'))
  assert.ok(historySource.includes('disabled={page >= data.totalPages}'))
  assert.match(historySource, /<article className="report-history-item"/)
  assert.match(historySource, /<StatusDot tone=\{STATUS_TONES\[report\.status\] \|\| 'neutral'\}>/)
})

test('historical reports hide duplicate breadcrumbs but keep empty-state navigation', () => {
  assert.match(singleSource, /\{onBack && <div className="sr-breadcrumb weekly-no-print">/)
  assert.match(matrixSource, /\{!historyMode && <div className="mr-breadcrumb weekly-no-print">/)
  assert.match(matrixSource, /action=\{<button type="button" className="ui-btn ui-btn--secondary" onClick=\{onBack\}>\{historyMode \? '返回报告历史' : '返回配置'\}<\/button>\}/)
})

test('empty matrix history keeps snapshot markdown and print actions', () => {
  const start = matrixSource.indexOf('if (!mergedReport?.hasData)')
  const end = matrixSource.indexOf('const metrics', start)
  const emptySource = matrixSource.slice(start, end)
  assert.ok(start >= 0 && end > start)
  assert.match(emptySource, /\{historyMode && onExport && <section className="mr-hero">/)
  assert.match(emptySource, /className="mr-menu mr-export-menu"/)
  assert.match(emptySource, /onClick=\{onExport\}>下载 Markdown<\/button>/)
  assert.match(emptySource, /onClick=\{\(\) => window\.print\(\)\}>打印 \/ 保存 PDF<\/button>/)
  assert.match(emptySource, /title="暂无矩阵数据"/)
  assert.match(emptySource, /historyMode \? '返回报告历史' : '返回配置'/)
})
