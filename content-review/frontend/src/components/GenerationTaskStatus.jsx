import { useState } from 'react'
import { weeklyTaskNotice } from '../application/weeklyTaskPresentation.js'
import './GenerationTaskStatus.css'
import { isTaskRunning } from '../application/generation.js'
import { ProgressBar } from './ui/index.js'

export default function GenerationTaskStatus({ generation, onSelect, compact = false, inline = false, resultVisible = false, showCompleted = true, onRetry, onHistory }) {
  const { task, tasks, error, load, cancel } = generation
  const [dismissed, setDismissed] = useState('')
  const select = id => (onSelect ? onSelect(id) : load(id)).catch(() => {})
  if (compact) {
    const notice = weeklyTaskNotice(task, resultVisible, error, showCompleted)
    const noticeKey = `${task?.taskId}:${task?.status}`
    if (!notice || (notice.dismiss && dismissed === noticeKey)) return null
    if (inline && task?.mode === 'ai' && task.status === 'failed' && !error) {
      const reason = (task.error?.userMessage || 'AI 服务暂不可用，请稍后重试。')
        .replace(/[，,；;。]?\s*本地(?:报告|结果)已保留[。]?$/, '')
      return <section className="weekly-task-notice weekly-task-inline ui-banner ui-banner--err weekly-no-print" aria-label="生成任务">
        <div className="weekly-task-copy ui-banner__body" role="alert">
          <strong>AI 分析生成失败</strong><span>本地报告已保存，可继续查看和导出。</span>
          <p className="weekly-task-failure-reason">{reason}</p>
        </div>
        {onRetry && <div className="weekly-task-actions ui-banner__actions"><button type="button" className="ui-btn ui-btn--secondary ui-btn--sm" onClick={onRetry}>重新生成 AI</button></div>}
      </section>
    }
    return <section className={`weekly-task-notice ui-banner ${notice.warning ? 'ui-banner--warn is-warning' : 'ui-banner--info'} weekly-no-print`} aria-label="生成任务">
      {isTaskRunning(task)
        ? <span className="weekly-task-icon ui-spinner" aria-hidden="true" />
        : task?.status === 'succeeded' ? <span className="weekly-task-icon weekly-task-success-dot" aria-hidden="true" /> : null}
      <div className="weekly-task-copy ui-banner__body" role={notice.warning ? 'alert' : 'status'}>
        <strong>{notice.title}</strong><span>{notice.detail}</span>
        {task?.error?.userMessage && task.error.userMessage !== error && <p>{task.error.userMessage}</p>}
        {isTaskRunning(task) && <ProgressBar label="生成进度" />}
      </div>
      <div className="weekly-task-actions ui-banner__actions">
        {notice.view && <button type="button" className="ui-btn ui-btn--primary ui-btn--sm" onClick={() => select(task.taskId)}>查看结果</button>}
        {notice.cancel && <button type="button" className="ui-btn ui-btn--secondary ui-btn--sm" onClick={() => cancel().catch(() => {})}>取消任务</button>}
        {notice.retry && onRetry && <button type="button" className="ui-btn ui-btn--secondary ui-btn--sm" onClick={onRetry}>重新生成</button>}
        {(notice.history || (notice.retry && !onRetry)) && onHistory && <button type="button" className="ui-btn ui-btn--text ui-btn--sm" onClick={onHistory}>查看任务</button>}
        {notice.dismiss && <button type="button" className="ui-btn ui-btn--text ui-btn--sm" onClick={() => setDismissed(noticeKey)}>收起提示</button>}
      </div>
    </section>
  }
  if (!task && tasks.length === 0 && !error) return null
  return <section className="card weekly-no-print" aria-label="生成任务" style={{ margin: '12px 0', padding: 12, overflowWrap: 'anywhere' }}>
    {error && <p role="alert">{error}</p>}
    {task && <>
      <p role="status">{({ queued: '已排队，可关闭页面后恢复', running: '正在生成，可关闭页面后恢复', succeeded: '已生成并保存', failed: 'AI生成未完成，本地结果已保留', interrupted: 'AI请求结果不确定，未自动重发', cancelled: '任务已取消；已发出请求可能产生费用' })[task.status]}</p>
      {task.error && <p role="alert">{task.error.userMessage}</p>}
      <button type="button" onClick={() => select(task.taskId)}>恢复查看</button>
      {isTaskRunning(task) && <button type="button" onClick={() => cancel().catch(() => {})}>取消任务</button>}
    </>}
    {tasks.length > 0 && <details><summary>已有任务（查看不调用AI）</summary><ul>{tasks.map(item => <li key={item.taskId}><button type="button" onClick={() => select(item.taskId)}>{item.createdAt.replace('T', ' ').slice(0, 19)} · {item.mode === 'ai' ? 'AI' : '本地'} · {item.status}</button></li>)}</ul></details>}
  </section>
}
