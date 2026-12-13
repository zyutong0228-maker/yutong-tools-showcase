import { formatNumber, ExportModal } from "./../../features/reports/MatrixReportTabs.jsx"
import { flushSync } from 'react-dom'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Chart, DoughnutController, ArcElement, BarController, BarElement, LinearScale, CategoryScale, Tooltip, Legend } from 'chart.js'

import {
  buildMatrixReportViewModel, buildServerMatrixViewModel,
} from '../../utils/weeklyReport/matrixReportViewModel.js'

import BackToTop from './BackToTop'
import { Banner, EmptyState, Icon } from '../ui/index.js'
import MatrixLocalReport from './MatrixLocalReport.jsx'
import MatrixAiReport from './MatrixAiReport.jsx'
import { buildMatrixAiPresentation } from '../../utils/weeklyReport/matrixAiPresentation.js'
import './MatrixReportView.css'

Chart.register(DoughnutController, ArcElement, BarController, BarElement, LinearScale, CategoryScale, Tooltip, Legend)

export default function MatrixReportView({
  report,
  selectedAccountCount,
  accountScope = null,
  aiReport,
  aiTrust,
  activeVersion = 'local',
  aiOptimizing,
  aiError,
  periodLabel,
  onBack,
  onSwitchVersion,
  onAiOptimize,
  onOpenHistory,
  historyMode = false,
  serverDocument = null,
  frozenMarkdown = null,
  exportPending = false,
  factsSnapshot = {},
  viewEdits = null,
  editable = false,
  editing = false,
  saving = false,
  savedStatus = '',
  onToggleEdit,
  onCopy,
  onExport,
  onSettings,
  editPanel,
  statusNotice = null,
  canSwitchLocal = true,
  canSwitchAi = Boolean(aiReport),
}) {
  const [showExport, setShowExport] = useState(false)
  const [tab, setTab] = useState('overview')
  const [printing, setPrinting] = useState(false)
  const viewModel = useMemo(
    () =>
      serverDocument ? buildServerMatrixViewModel(report, serverDocument, activeVersion) : buildMatrixReportViewModel({ report, aiReport, aiTrust, activeVersion }),
    [report, aiReport, aiTrust, activeVersion, serverDocument],
  )
  const surfaceRef = useRef(null)
  const aiModel = useMemo(() => buildMatrixAiPresentation({
    report: viewModel.report, trustContext: viewModel.trustContext, factsSnapshot,
    document: serverDocument || {}, aiTrust, isTrustedAi: viewModel.isTrustedAi,
  }), [viewModel, factsSnapshot, serverDocument, aiTrust])
  useEffect(() => {
    const closeMenus = event => {
      if (event.type !== 'keydown' && event.target.closest('.mr-menu')) return
      if (event.type === 'keydown' && event.key !== 'Escape') return
      surfaceRef.current?.querySelectorAll('.mr-menu[open]').forEach(menu => { menu.open = false })
    }
    document.addEventListener('pointerdown', closeMenus)
    document.addEventListener('keydown', closeMenus)
    return () => {
      document.removeEventListener('pointerdown', closeMenus)
      document.removeEventListener('keydown', closeMenus)
    }
  }, [])
  useEffect(() => {
    let opened = []
    const preparePrint = () => {
      // Printing must include every local-report section, regardless of the active tab.
      flushSync(() => setPrinting(true))
      opened = Array.from(
        surfaceRef.current?.querySelectorAll(
          'details:not(.mr-legacy-details):not([open])',
        ) || [],
      ).filter((element) => !element.closest('.mr-legacy-details'))
      opened.forEach((element) => {
        element.open = true
      })
      Object.values(Chart.instances).forEach((chart) => {
        if (surfaceRef.current?.contains(chart.canvas)) {
          chart.stop()
          if (chart.config.type === 'doughnut') chart.resize(180, 132)
          else chart.resize()
          chart.update('none')
          chart.render()
        }
      })
    }
    const restorePrint = () => {
      opened.forEach((element) => {
        element.open = false
      })
      opened = []
      setPrinting(false)
      requestAnimationFrame(() => {
        Object.values(Chart.instances).forEach((chart) => {
          if (surfaceRef.current?.contains(chart.canvas)) chart.resize()
        })
      })
    }
    window.addEventListener('beforeprint', preparePrint)
    window.addEventListener('afterprint', restorePrint)
    return () => {
      restorePrint()
      window.removeEventListener('beforeprint', preparePrint)
      window.removeEventListener('afterprint', restorePrint)
    }
  }, [])
  const mergedReport = viewModel.report
  const isAi = activeVersion === 'ai'
  if (!mergedReport?.hasData)
    return (
      <div ref={surfaceRef} className="matrix-report-modern weekly-print-area" data-matrix-renderer="matrix-report-modern" data-matrix-version={activeVersion}>
        {historyMode && onExport && <section className="mr-hero">
          <div className="mr-unified-toolbar weekly-no-print" onClick={event => {
            if (event.target.closest('button')) event.target.closest('.mr-menu')?.removeAttribute('open')
          }} onToggle={event => {
            if (event.target.matches('.mr-menu[open]')) surfaceRef.current?.querySelectorAll('.mr-menu[open]').forEach(menu => { if (menu !== event.target) menu.open = false })
          }}>
            <div className="mr-versions" aria-label="报告版本"><span>{isAi ? 'AI 分析版 · 历史快照' : '本地数据版 · 历史快照'}</span></div>
            <div className="mr-toolbar-actions" role="group" aria-label="报告操作">
              <details className="mr-menu mr-export-menu"><summary className="ui-btn ui-btn--secondary ui-btn--sm" aria-disabled={exportPending || saving}><span className="mr-menu-label">导出周报</span><Icon name="chevronDown" className="mr-menu-chevron" aria-hidden="true" /></summary><div className="ui-menu ui-menu--right">
                <button type="button" className="ui-menu__item" disabled={exportPending || saving} onClick={onExport}>下载 Markdown</button>
                <button type="button" className="ui-menu__item" disabled={exportPending || saving} onClick={() => window.print()}>打印 / 保存 PDF</button>
              </div></details>
            </div>
          </div>
        </section>}
        <EmptyState
          kind="noData"
          title="暂无矩阵数据"
          description={mergedReport?.conclusion || '本周期暂无可用数据，请调整周期或先导入数据。'}
          action={<button type="button" className="ui-btn ui-btn--secondary" onClick={onBack}>{historyMode ? '返回报告历史' : '返回配置'}</button>}
        />
      </div>
    )
  const metrics = report.coreMetrics || {}
  return (
    <div
      ref={surfaceRef}
      className="matrix-report-modern weekly-print-area"
      data-matrix-renderer="matrix-report-modern"
      data-matrix-version={activeVersion}
      aria-busy={Boolean(aiOptimizing)}
    >
      {!historyMode && <div className="mr-breadcrumb weekly-no-print"><span>周报生成 <span aria-hidden="true"> / </span> <b>矩阵周报</b></span><button type="button" onClick={onBack} disabled={aiOptimizing || saving}>← {historyMode ? '返回报告历史' : '返回配置'}</button></div>}
      <section className="mr-hero">
      <div className="mr-unified-toolbar weekly-no-print" onClick={event => {
        if (event.target.closest('button')) event.target.closest('.mr-menu')?.removeAttribute('open')
      }} onToggle={event => {
        if (event.target.matches('.mr-menu[open]')) surfaceRef.current?.querySelectorAll('.mr-menu[open]').forEach(menu => { if (menu !== event.target) menu.open = false })
      }}>
        <div className="mr-versions" aria-label="报告版本">
          {historyMode ? <span>{isAi ? 'AI 分析版 · 历史快照' : '本地数据版 · 历史快照'}</span> : <>
            <button type="button" aria-pressed={!isAi} disabled={aiOptimizing || saving || !canSwitchLocal} onClick={() => onSwitchVersion?.('local')}>本地版</button>
            <button type="button" aria-pressed={isAi} disabled={aiOptimizing || saving || (!canSwitchAi && !onAiOptimize)} onClick={() => canSwitchAi ? onSwitchVersion?.('ai') : onAiOptimize?.()}>AI 版</button>
          </>}
        </div>
        <div className="mr-toolbar-actions" role="group" aria-label="报告操作">
          {savedStatus && <span className="weekly-saved-status">✓ {savedStatus}</span>}
          {editing && <button type="button" className="ui-btn ui-btn--primary ui-btn--sm" disabled={saving || aiOptimizing} onClick={onToggleEdit}>{saving ? '保存中…' : '完成并保存'}</button>}
          {!historyMode && <button type="button" className="mr-settings ui-btn ui-btn--secondary ui-btn--sm" disabled={aiOptimizing || saving} onClick={onSettings || onBack}>调整设置</button>}
          {!historyMode && !statusNotice && <button type="button" className="mr-primary mr-generate ui-btn ui-btn--primary ui-btn--sm" disabled={aiOptimizing || saving} onClick={onAiOptimize}>{aiOptimizing ? 'AI 生成中…' : aiReport ? '重新生成 AI 分析' : '生成 AI 分析版'}</button>}
          <details className="mr-menu mr-export-menu"><summary className="ui-btn ui-btn--secondary ui-btn--sm" aria-disabled={exportPending || saving}><span className="mr-menu-label">导出周报</span><Icon name="chevronDown" className="mr-menu-chevron" aria-hidden="true" /></summary><div className="ui-menu ui-menu--right">
            {onExport && <button type="button" className="ui-menu__item" disabled={exportPending || saving} onClick={onExport}>下载 Markdown</button>}
            <button type="button" className="ui-menu__item" disabled={exportPending || saving} onClick={() => window.print()}>打印 / 保存 PDF</button>
            <button type="button" className="ui-menu__item" disabled={exportPending || saving} onClick={() => setShowExport(true)}>更多导出格式</button>
          </div></details>
          {(editable || onCopy || (!historyMode && onOpenHistory)) && <details className="mr-menu"><summary className="ui-btn ui-btn--secondary ui-btn--sm" aria-label="更多报告操作">•••</summary><div className="ui-menu ui-menu--right">
            {editable && !editing && <button type="button" className="ui-menu__item" disabled={saving || aiOptimizing} onClick={onToggleEdit}>编辑报告</button>}
            {onCopy && <button type="button" className="ui-menu__item" onClick={onCopy}>复制报告</button>}
            {!historyMode && onOpenHistory && <button type="button" className="ui-menu__item" onClick={onOpenHistory}>报告历史</button>}
          </div></details>}
        </div>
      </div>
      {!isAi && <header className="mr-toolbar mlr-report-header">
        <div className="mr-report-heading"><div><h1>矩阵运营周报</h1><p><span className="local-label">本地数据版</span><span>{periodLabel}</span></p></div></div>
        <div className="report-coverage"><span>纳入 <b>{formatNumber(selectedAccountCount)}</b> 个账号</span><span>本期有数据 <b>{formatNumber(metrics.accountCount)}</b> 个<span className="coverage-separator"> / </span><b>{formatNumber(metrics.totalNotes)}</b> 篇笔记</span></div>
      </header>}
      </section>
      {statusNotice}
      {aiOptimizing && <div className="mr-ai-feedback weekly-no-print"><Banner tone="info">AI 正在生成矩阵周报，当前报告已保留…</Banner></div>}
      {aiError && !aiOptimizing && <div className="mr-ai-feedback weekly-no-print"><Banner tone="err" actions={!historyMode && <button type="button" className="ui-btn ui-btn--secondary ui-btn--sm" onClick={onAiOptimize}>重试</button>}>{aiError}</Banner></div>}
      {editPanel}
      {isAi && <MatrixAiReport periodLabel={periodLabel} key={serverDocument?.reportId || periodLabel} model={aiModel} selectedAccountCount={selectedAccountCount} factsSnapshot={factsSnapshot} printing={printing} />}
      {!isAi && <MatrixLocalReport
        report={{ ...mergedReport, editedBlocks: { ...mergedReport.editedBlocks, ...viewEdits } }}
        factsSnapshot={factsSnapshot}
        accountScope={accountScope}
        activeTab={tab}
        onTabChange={setTab}
        includeActions={!serverDocument || serverDocument.display?.settings?.includeActions !== false}
        printing={printing}
      />}
      {isAi && !viewModel.isTrustedAi && aiReport && (
        <details className="mr-panel mr-legacy-details weekly-no-print">
          <summary>查看原始历史 AI 报告（未重新核验）</summary>
          <pre
            style={{
              whiteSpace: 'pre-wrap',
              overflowWrap: 'anywhere',
              font: 'inherit',
            }}
          >
            {aiReport}
          </pre>
        </details>
      )}
      {showExport && (
        <ExportModal
          report={report}
          aiReport={aiReport}
          activeVersion={activeVersion}
          periodLabel={periodLabel}
          frozenMarkdown={frozenMarkdown}
          onClose={() => setShowExport(false)}
        />
      )}
      <BackToTop />
    </div>
  )
}
