import { listGenerationTasks } from '../../application/generation.js'
import { useAsyncResource } from '../../application/useAsyncResource.js'
import { TASK_STATUS_LABELS, weeklyTaskRoute } from '../../application/weeklyTaskPresentation.js'
import '../GenerationTaskStatus.css'

export default function ReportTaskHistory({ accounts, accountId, reportType, navigate }) {
  const resource = useAsyncResource('weekly-task-history', ({ signal }) => listGenerationTasks(signal))
  const tasks = (resource.data?.tasks || []).filter(task => ['single', 'matrix'].includes(task.kind)
    && task.status !== 'succeeded'
    && (!reportType || task.kind === reportType)
    && (!accountId || task.command?.accountIds?.some(id => String(id) === String(accountId))))
  if (resource.status === 'loading') return <div className="report-history-task-state"><p className="weekly-entry-hint">正在读取生成任务…</p></div>
  if (resource.status === 'error') return <div className="weekly-task-notice is-warning ui-banner ui-banner--warn" role="alert"><div className="ui-banner__body"><strong className="ui-banner__title">生成任务暂时无法读取</strong></div><div className="weekly-task-actions ui-banner__actions"><button type="button" className="ui-btn ui-btn--secondary ui-btn--sm" onClick={resource.reload}>重新加载</button></div></div>
  if (!tasks.length) return null
  return <details className="weekly-entry-section weekly-task-history report-history-tasks">
    <summary>生成任务 · {tasks.length} 条</summary>
    <p className="weekly-entry-hint">查看生成中、未完成或已取消的任务；打开不会重新调用 AI。</p>
    <div className="report-history-task-list">
      {tasks.map(task => <div className="weekly-task-history-row report-history-task-row" key={task.taskId}>
        <div className="report-history-task-main"><strong>{(task.command?.accountIds || []).map(id => accounts.find(account => String(account.id) === String(id))?.name || `账号 ${id}`).join('、')}</strong>
          <p className="weekly-entry-hint">{task.mode === 'ai' ? 'AI 分析' : '本地报告'} · {TASK_STATUS_LABELS[task.status] || '状态待确认'} · {task.createdAt ? new Date(task.createdAt).toLocaleString('zh-CN', { hour12: false }) : ''}</p>
        </div>
        <button type="button" className="ui-btn ui-btn--secondary ui-btn--sm" onClick={() => navigate(weeklyTaskRoute(task))}>查看任务</button>
      </div>)}
    </div>
  </details>
}
