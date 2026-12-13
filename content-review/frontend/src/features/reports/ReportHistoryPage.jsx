import ReportTaskHistory from '../../components/weekly/ReportTaskHistory.jsx'
import '../weekly/WeeklyReportPage.css'
import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { archiveReport, getReports, requestKeys, restoreReport } from '../../application/services.js'
import { useAsyncResource } from '../../application/useAsyncResource.js'
import { Button, EmptyState, PageHeader, Skeleton, StatusDot, useToast } from '../../components/ui/index.js'
import {
  buildReportDetailRoute,
  createReportListFilters,
  runReportArchiveOperation,
} from '../../application/reportWorkflows.js'

const STATUS_LABELS = {
  generating: '生成中', completed: '已完成', failed: '生成失败', archived: '已归档',
}

const STATUS_TONES = {
  generating: 'warn', completed: 'good', failed: 'bad', archived: 'neutral',
}

function formatDateTime(value) {
  if (!value) return '暂无'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false })
}

function accountNames(report) {
  return (report.accountScope?.accounts || []).map(account => account.name).join('、') || '未知账号'
}

export default function ReportHistoryPage({ accounts = [], routeState, onRouteStateChange }) {
  const navigate = useNavigate()
  const toast = useToast()
  const [page, setPage] = useState(1)
  const [reportType, setReportType] = useState('')
  const [status, setStatus] = useState('')
  const [accountId, setAccountId] = useState(() => String(routeState?.accountId || ''))
  useEffect(() => {
    setAccountId(String(routeState?.accountId || ''))
    setPage(1)
  }, [routeState?.accountId])
  const filters = useMemo(() => createReportListFilters({
    page, pageSize: 10, reportType, status, accountId,
  }), [accountId, page, reportType, status])
  const resource = useAsyncResource(
    requestKeys.reportList(filters),
    ({ signal, force }) => getReports(filters, { signal, force }),
    0,
  )
  const data = resource.data || { items: [], total: 0, totalPages: 0 }

  const updateFilter = (setter) => event => {
    setter(event.target.value)
    setPage(1)
  }

  const updateAccountFilter = event => {
    setAccountId(event.target.value)
    setPage(1)
    onRouteStateChange?.({ accountId: event.target.value || null }, { replace: true })
  }

  const changeArchivedState = async report => {
    try {
      await runReportArchiveOperation(report, { archiveReport, restoreReport, reload: resource.reload })
    } catch {
      toast({ message: report.status === 'archived' ? '恢复失败，请稍后重试' : '归档失败，请稍后重试', tone: 'err' })
    }
  }

  return (
    <div className="weekly-page-v2 report-history-page">
      <PageHeader
        title="报告历史"
        actions={<>
          <Button variant="text" onClick={() => navigate(accountId ? `/weekly?account=${accountId}` : '/weekly')}>← 返回周报</Button>
          <Button variant="primary" onClick={() => navigate('/weekly')}>生成新报告</Button>
        </>}
      />

      <section className="report-history-filters" aria-label="报告筛选">
        <select className="ui-input" value={reportType} onChange={updateFilter(setReportType)} aria-label="报告类型">
          <option value="">全部类型</option>
          <option value="single">单账号</option>
          <option value="matrix">矩阵</option>
        </select>
        <select className="ui-input" value={accountId} onChange={updateAccountFilter} aria-label="账号筛选">
          <option value="">全部账号</option>
          {accounts.map(account => <option key={account.id} value={account.id}>{account.name}</option>)}
        </select>
        <select className="ui-input" value={status} onChange={updateFilter(setStatus)} aria-label="报告状态">
          <option value="">正常报告</option>
          <option value="completed">已完成</option>
          <option value="generating">生成中</option>
          <option value="failed">生成失败</option>
          <option value="archived">已归档</option>
        </select>
      </section>

      <ReportTaskHistory accounts={accounts} accountId={accountId} reportType={reportType} navigate={navigate} />

      {resource.status === 'loading' && (
        <div className="report-history-skeleton" aria-busy="true">
          <span className="report-history-skeleton-message">正在加载报告历史...</span>
          <Skeleton width="45%" height={18} />
          <Skeleton width="72%" height={14} />
          <Skeleton width="52%" height={18} />
        </div>
      )}
      {resource.status === 'error' && (
        <EmptyState
          kind="error"
          title={resource.error?.userMessage || '报告历史加载失败'}
          action={<Button onClick={resource.reload}>重新加载</Button>}
        />
      )}
      {(resource.status === 'success' || resource.status === 'empty') && data.items.length === 0 && (
        <EmptyState kind="noResult" title="当前筛选条件下暂无报告" />
      )}
      {(resource.status === 'success' || resource.status === 'empty') && data.items.length > 0 && (
        <div className="report-history-list">
          {data.items.map(report => (
            <article className="report-history-item" key={report.reportId}>
              <div className="report-history-item-main">
                <div className="report-history-title-row">
                  <span className="report-history-type">{report.reportType === 'single' ? '单账号' : '矩阵'}</span>
                  <h2 className="report-history-title">{report.title}</h2>
                </div>
                <p className="report-history-accounts">{accountNames(report)}</p>
                <div className="report-history-meta">
                  <span>{report.period?.dateFrom || '暂无'} 至 {report.period?.dateTo || '暂无'}</span>
                  <span aria-hidden="true">·</span>
                  <span>{report.generationMode === 'ai' ? 'AI' : '本地'}</span>
                  <span aria-hidden="true">·</span>
                  <StatusDot tone={STATUS_TONES[report.status] || 'neutral'}>{STATUS_LABELS[report.status] || report.status}</StatusDot>
                  <span aria-hidden="true">·</span>
                  <span>{formatDateTime(report.createdAt)}</span>
                </div>
              </div>
              <div className="report-history-item-actions">
                <Button variant="primary" size="sm" onClick={() => navigate(buildReportDetailRoute(report.reportId))}>打开报告</Button>
                <Button size="sm" onClick={() => changeArchivedState(report)}>
                  {report.status === 'archived' ? '恢复报告' : '归档报告'}
                </Button>
              </div>
            </article>
          ))}
        </div>
      )}

      {data.totalPages > 1 && (
        <div className="report-history-pagination">
          <button type="button" className="ui-btn ui-btn--secondary ui-btn--sm" disabled={page <= 1} onClick={() => setPage(value => value - 1)}>上一页</button>
          <span className="report-history-page-number">{page} / {data.totalPages}</span>
          <button type="button" className="ui-btn ui-btn--secondary ui-btn--sm" disabled={page >= data.totalPages} onClick={() => setPage(value => value + 1)}>下一页</button>
        </div>
      )}
    </div>
  )
}
