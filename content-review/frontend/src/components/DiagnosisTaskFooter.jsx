import { useState } from 'react'
import { isTaskRunning } from '../application/generation.js'

const statusLabels = {
  queued: '排队中', running: '正在分析', succeeded: '已完成',
  failed: '分析未完成', interrupted: '分析已中断', cancelled: '已取消',
}

export default function DiagnosisTaskFooter({ generation, onSelect }) {
  const { task, tasks, error, cancel } = generation
  const [open, setOpen] = useState(false)
  const [actionError, setActionError] = useState('')
  const [cancelling, setCancelling] = useState(false)
  const history = [...(task ? [task] : []), ...tasks.filter(item => item.taskId !== task?.taskId)]
    .sort((a, b) => (b.createdAt || '').localeCompare(a.createdAt || ''))
  if (!history.length && !error) return null
  const current = task || history[0]
  const select = async id => {
    setActionError('')
    try { await onSelect(id); setOpen(false) }
    catch (err) { setActionError(err.userMessage || err.message) }
  }
  const cancelTask = async () => {
    setCancelling(true)
    setActionError('')
    try { await cancel() }
    catch (err) { setActionError(err.userMessage || err.message) }
    finally { setCancelling(false) }
  }
  return <div className="analysis-task-footer">
    {open && <div className="analysis-task-history" id="diagnosis-task-history">
      <div className="analysis-task-history-heading">诊断历史<span>查看不会重新分析</span></div>
      {history.length ? history.map(item => <button type="button" className="analysis-task-history-item" key={item.taskId}
        onClick={() => select(item.taskId)}>
        <span>{(item.createdAt || '').replace('T', ' ').slice(0, 16)} · {item.mode === 'ai' ? 'AI 诊断' : '本地诊断'}</span>
        <span>{statusLabels[item.status] || '状态未知'}</span>
      </button>) : <p>暂无诊断记录</p>}
    </div>}
    {(actionError || error || task?.error?.userMessage) && <p className="analysis-task-error" role="alert">{actionError || error || task.error.userMessage}</p>}
    <div className="analysis-task-line">
      <span role="status">{current ? `最近诊断：${current.mode === 'ai' ? 'AI 诊断' : '本地诊断'} · ${statusLabels[current.status] || '状态未知'}` : '暂时无法读取诊断记录'}</span>
      <div className="analysis-task-actions">
        {isTaskRunning(task) && <button type="button" disabled={cancelling} onClick={cancelTask}>{cancelling ? '取消中' : '取消任务'}</button>}
        <button type="button" aria-expanded={open} aria-controls="diagnosis-task-history" onClick={() => setOpen(!open)}>查看历史 {open ? '▴' : '▾'}</button>
      </div>
    </div>
  </div>
}
