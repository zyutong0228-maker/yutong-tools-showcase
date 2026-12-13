import { useNavigate, useParams } from 'react-router-dom'
import { archiveReport, getReport, requestKeys, restoreReport } from '../../application/services.js'
import { useAsyncResource } from '../../application/useAsyncResource.js'
import {
  createSnapshotMarkdownExport,
  downloadMarkdownExport,
  loadReportDetail,
  runReportArchiveOperation,
} from '../../application/reportWorkflows.js'
import _MatrixReportView from '../../components/weekly/MatrixReportView.jsx'
import _SingleReportView from '../../components/weekly/SingleReportView.jsx'
import { Button, EmptyState, Skeleton, useToast } from '../../components/ui/index.js'
import { buildAiDecisionDataFromReport } from '../../utils/weeklyReport/singleAiDecision.js'
import { buildSingleReportViewModelFromSnapshot } from '../../utils/weeklyReport/singleReportViewModel.js'
import '../weekly/WeeklyReportPage.css'

const UUID_V4_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

function statusMessage(error) {
  const messages = {
    report_not_found: '报告不存在或链接已经失效',
    invalid_report_id: '报告不存在或链接已经失效',
    report_snapshot_corrupt: '报告快照损坏，已停止加载',
    unsupported_report_version: '当前应用暂不支持这个报告版本',
    invalid_report_snapshot: '报告数据格式异常，已停止加载',
    report_migration_required: '报告历史尚未启用，请先按文档执行数据库迁移',
  }
  return messages[error?.code] || error?.userMessage || '报告加载失败'
}

function snapshotMetric(value) {
  return value === null || value === undefined || value === '' ? '暂无数据' : value
}

function _TrustedSingleAiSnapshotView({ report, decision }) {
  const sections = [
    { key: 'facts', title: '已证实事实', items: decision?.facts || [] },
    { key: 'inferences', title: '合理推测', items: decision?.inferences || [] },
    { key: 'verification', title: '待验证方向', items: decision?.verificationDirections || [] },
  ]
  const limitations = decision?.limitations || []

  return (
    <section className="weekly-doc-panel card weekly-print-area">
      <div className="weekly-doc-body">
        <div className="weekly-report-header">
          <h2 className="weekly-report-title">{report.title}</h2>
        </div>
        {sections.map(section => (
          <div className="weekly-doc-section" key={section.key}>
            <div className="weekly-section-header">
              <h3 className="weekly-doc-section-title">{section.title}</h3>
            </div>
            {section.items.length > 0 ? section.items.map(claim => (
              <div className="weekly-note-block" key={claim.claimId}>
                <p style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{claim.text}</p>
                <small>
                  {claim.accountId ? `账号 ID：${claim.accountId}` : '报告范围'}
                  {claim.noteIds?.length ? `，笔记 ID：${claim.noteIds.join('、')}` : ''}
                </small>
              </div>
            )) : (
              <p>当前没有通过可信校验的内容</p>
            )}
          </div>
        ))}
        {limitations.length > 0 && (
          <div className="weekly-doc-section">
            <div className="weekly-section-header">
              <h3 className="weekly-doc-section-title">证据限制</h3>
            </div>
            {limitations.map((item, index) => (
              <p key={`${index}-${item}`} style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{item}</p>
            ))}
          </div>
        )}
      </div>
    </section>
  )
}

function _SingleReportSnapshotView({ report }) {
  const snapshot = report.contentSnapshot || {}
  const content = snapshot.report || {}
  const display = snapshot.display || {}
  const overview = display.overviewMetrics || report.factsSnapshot?.metrics || {}
  const settings = display.settings || report.configuration || {}
  if (snapshot.renderer === 'single-ai-v1') {
    const trustedDecision = buildAiDecisionDataFromReport(null, { aiTrust: snapshot.aiTrust })
    if (snapshot.aiTrust?.trustRulesVersion === 'p28f-v1') {
      return <_TrustedSingleAiSnapshotView report={report} decision={trustedDecision} />
    }
    return (
      <section className="weekly-doc-panel card weekly-print-area">
        <div className="weekly-doc-body">
          <div className="weekly-report-header"><h2 className="weekly-report-title">{display.accountName || report.title}</h2></div>
          <pre style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', font: 'inherit', margin: 0 }}>{snapshot.markdown || '暂无 AI 内容快照'}</pre>
        </div>
      </section>
    )
  }
  return (
    <div className="weekly-layout-v2">
      <section className="weekly-doc-panel card">
        <div className="weekly-doc-body weekly-print-area">
          <div className="weekly-report-header">
            <div className="weekly-report-title-row">
              <div className="weekly-report-title-wrap">
                <h2 className="weekly-report-title">{display.accountName || report.title}</h2>
                <div className="weekly-report-meta">
                  <span className={`weekly-report-badge ${report.generationMode === 'ai' ? 'ai' : 'local'}`}>{report.generationMode === 'ai' ? 'AI 生成' : '本地生成'}</span>
                  <span className="weekly-report-period">{display.periodLabel || report.period?.label}</span>
                </div>
              </div>
            </div>
          </div>

          <div className="weekly-overview-card">
            <div className="weekly-overview-header"><h3 className="weekly-overview-title">数据概览</h3></div>
            <div className="weekly-overview-grid">
              {(overview.primary || []).map(metric => (
                <div className="weekly-overview-metric" key={metric.label}>
                  <div className="weekly-overview-metric-body">
                    <span className="weekly-overview-metric-label">{metric.label}</span>
                    <span className="weekly-overview-metric-value">{metric.value}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="weekly-doc-section">
            <div className="weekly-section-header"><h3 className="weekly-doc-section-title">一、周期结论</h3></div>
            <p style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{content.conclusion || '暂无结论'}</p>
          </div>
          <div className="weekly-doc-section">
            <div className="weekly-section-header"><h3 className="weekly-doc-section-title">二、关键数据</h3></div>
            <p style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{content.keyData?.summary || '暂无关键数据'}</p>
          </div>
          {settings.includeNotes !== false && (
            <div className="weekly-doc-section">
              <div className="weekly-section-header"><h3 className="weekly-doc-section-title">三、TOP 内容复盘</h3></div>
              {(content.topNotes || []).map(note => (
                <div className="weekly-note-block" key={note.id || note.title}>
                  <strong className="weekly-note-title">《{note.title}》</strong>
                  <p className="weekly-note-summary">阅读 {snapshotMetric(note.views)} · 赞 {snapshotMetric(note.likes)} · 藏 {snapshotMetric(note.saves)}</p>
                  {settings.includeDetail !== false && <p style={{ whiteSpace: 'pre-wrap' }}>{[note.dataAnalysis, note.contentAnalysis, note.followUp].filter(Boolean).join('\n')}</p>}
                </div>
              ))}
            </div>
          )}
          {settings.includeProblemNotes !== false && (
            <div className="weekly-doc-section">
              <div className="weekly-section-header"><h3 className="weekly-doc-section-title">四、问题内容</h3></div>
              {(content.problemNotes || []).map(note => (
                <div className="weekly-note-block" key={note.id || note.title}>
                  <strong className="weekly-note-title">《{note.title}》</strong>
                  <p className="weekly-note-summary">阅读 {snapshotMetric(note.views)} · 赞 {snapshotMetric(note.likes)} · 藏 {snapshotMetric(note.saves)}</p>
                  {settings.includeDetail !== false && <p style={{ whiteSpace: 'pre-wrap' }}>{[note.problemAnalysis, note.suggestion, note.rewrite].filter(Boolean).join('\n')}</p>}
                </div>
              ))}
            </div>
          )}
          {settings.includeActions !== false && (
            <div className="weekly-doc-section">
              <div className="weekly-section-header"><h3 className="weekly-doc-section-title">五、后续计划</h3></div>
              {(content.nextActions || []).map(action => (
                <div className="weekly-note-block" key={action.direction}>
                  <strong>{action.direction}</strong>
                  <p style={{ whiteSpace: 'pre-wrap' }}>{action.description}</p>
                  {action.example && <p>示例：{action.example}</p>}
                </div>
              ))}
            </div>
          )}
        </div>
      </section>
    </div>
  )
}

export default function ReportDetailPage() {
  const { reportId } = useParams()
  const navigate = useNavigate()
  const toast = useToast()
  const validReportId = UUID_V4_PATTERN.test(reportId || '')
  const resource = useAsyncResource(
    validReportId ? requestKeys.reportDetail(reportId) : null,
    ({ signal, force }) => loadReportDetail(reportId, { getReport, signal, force }),
    0,
  )
  const report = resource.data
  const singleViewModel = report?.reportType === 'single'
    ? buildSingleReportViewModelFromSnapshot(report)
    : null

  const changeArchivedState = async () => {
    try {
      await runReportArchiveOperation(report, { archiveReport, restoreReport, reload: resource.reload })
    } catch {
      toast({ message: report.status === 'archived' ? '恢复失败，请稍后重试' : '归档失败，请稍后重试', tone: 'err' })
    }
  }

  const exportMarkdown = () => {
    const ok = downloadMarkdownExport(createSnapshotMarkdownExport(report))
    toast({ message: ok ? 'Markdown 已开始下载' : '当前报告没有 Markdown 快照', tone: ok ? 'ok' : 'warn' })
  }

  if (!validReportId) {
    return (
      <div className="weekly-page-v2 report-detail-page">
        <EmptyState
          kind="error"
          title="报告不存在或链接已经失效"
          action={<Button onClick={() => navigate('/reports')}>返回报告历史</Button>}
        />
      </div>
    )
  }
  if (resource.status === 'loading' || resource.status === 'idle') {
    return (
      <div className="weekly-page-v2 report-detail-page">
        <div className="report-detail-skeleton" aria-busy="true">
          <span className="report-detail-skeleton-message">正在恢复报告快照...</span>
          <Skeleton width="40%" height={24} />
          <Skeleton height={120} />
        </div>
      </div>
    )
  }
  if (resource.status === 'error') {
    return (
      <div className="weekly-page-v2 report-detail-page">
        <EmptyState
          kind="error"
          title={statusMessage(resource.error)}
          action={<Button onClick={() => navigate('/reports')}>返回报告历史</Button>}
        />
      </div>
    )
  }

  return (
    <div className="weekly-page-v2 report-detail-page">
      <header className="report-detail-header weekly-no-print">
        <button type="button" className="ui-btn ui-btn--text" onClick={() => navigate('/reports')}><span aria-hidden="true">← </span>报告历史</button>
        <Button onClick={changeArchivedState}>{report.status === 'archived' ? '恢复报告' : '归档报告'}</Button>
      </header>
      {report.status === 'archived' && <div className="ui-banner ui-banner--warn weekly-no-print" role="status"><div className="ui-banner__body"><strong className="ui-banner__title">此报告已归档，快照内容仍完整保留。</strong></div></div>}
      {report.status === 'generating' && <EmptyState kind="noData" title="报告仍在生成或等待快照保存，请稍后刷新。" />}
      {report.status === 'failed' && <EmptyState kind="error" title={report.error?.message || '报告生成失败'} />}
      {(report.status === 'completed' || report.status === 'archived') && report.reportType === 'single' && (
        <div className="single-report-history-shell">
          <_SingleReportView viewModel={singleViewModel} editable={false} onExport={exportMarkdown} onPrint={() => window.print()} />
        </div>
      )}
      {(report.status === 'completed' || report.status === 'archived') && report.reportType === 'matrix' && (
        <_MatrixReportView
          onExport={exportMarkdown}
          key={report.reportId}
          selectedAccountCount={report.accountScope?.accounts?.length}
          accountScope={report.accountScope}
          factsSnapshot={report.factsSnapshot}
          report={report.contentSnapshot?.report}
          serverDocument={report.reportSchemaVersion === 2 ? report.contentSnapshot : null}
          frozenMarkdown={report.contentSnapshot?.markdown}
          aiReport={report.contentSnapshot?.aiReport || (report.generationMode === 'ai' ? report.contentSnapshot?.markdown : null)}
          aiTrust={report.contentSnapshot?.aiTrust || null}
          activeVersion={report.generationMode === 'ai' ? 'ai' : 'local'}
          aiOptimizing={false}
          aiError=""
          aiMode={report.configuration?.generation?.mode || null}
          periodLabel={report.contentSnapshot?.periodLabel || report.period?.label}
          onBack={() => navigate('/reports')}
          routeTab="overview"
          historyMode
        />
      )}
    </div>
  )
}
