import { useRef, useState } from 'react'
import { Banner, Button, Spinner, useDismiss } from '../../components/ui/index.js'
import { isTaskRunning } from '../../application/generation.js'

const TASK_STATUS = {
  queued: '已排队',
  running: '生成中',
  succeeded: '已完成',
  failed: '未完成',
  cancelled: '已取消',
  interrupted: '结果不确定',
}

export function DashboardTaskBanner({ generation, error = '' }) {
  const task = generation.task
  const message = error || generation.error
  if (isTaskRunning(task)) {
    return (
      <div className="dashboard-task-banner">
        <Banner
          tone="info"
          title={<span className="dashboard-banner-title"><Spinner label="正在生成 AI 洞察" />正在生成 AI 洞察</span>}
          actions={<Button size="sm" onClick={() => generation.cancel().catch(() => {})}>取消任务</Button>}
        >可关闭页面后恢复。</Banner>
      </div>
    )
  }
  if (task?.status === 'failed' || (!task && message)) {
    return (
      <div className="dashboard-task-banner">
        <Banner
          tone="err"
          title="AI 生成未完成，本地结果已保留"
          actions={task && <Button size="sm" onClick={() => generation.load(task.taskId).catch(() => {})}>恢复查看</Button>}
        >{task?.error?.userMessage || message || 'AI 服务暂时不可用，请稍后重试。'}</Banner>
      </div>
    )
  }
  if (task?.status === 'cancelled') {
    return <div className="dashboard-task-banner"><Banner tone="warn" title="任务已取消">已发出的请求可能产生费用。</Banner></div>
  }
  if (task?.status === 'interrupted') {
    return <div className="dashboard-task-banner"><Banner tone="warn" title="AI 请求结果不确定，未自动重发">{task.error?.userMessage || message}</Banner></div>
  }
  return null
}

export function InsightHistoryMenu({ tasks, currentTaskId, onSelect }) {
  const rootRef = useRef(null)
  const [open, setOpen] = useState(false)
  useDismiss(open, rootRef, () => setOpen(false))
  if (!tasks.length) return null
  return (
    <div ref={rootRef} className="dashboard-history">
      <Button variant="text" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(value => !value)}>历史洞察 ▾</Button>
      {open && (
        <div className="ui-menu ui-menu--right dashboard-history-menu" role="menu" aria-label="历史洞察">
          <div className="dashboard-history-heading">已有任务（查看不调用 AI）</div>
          {tasks.map(task => (
            <button
              type="button"
              role="menuitem"
              className="ui-menu__item"
              aria-current={task.taskId === currentTaskId ? 'true' : undefined}
              key={task.taskId}
              onClick={() => {
                setOpen(false)
                onSelect(task.taskId)
              }}
            >{task.createdAt.replace('T', ' ').slice(0, 16)} · {task.mode === 'ai' ? 'AI' : '本地'} · {TASK_STATUS[task.status] || task.status}</button>
          ))}
        </div>
      )}
    </div>
  )
}

export function getAiConfirmationFacts(preview) {
  const material = preview?.materialSummary
  if (!material) return []
  return [
    ['可靠正文', `${material.reliableBody}/${material.total}`],
    ['可靠封面', `${material.reliableCover}/${material.total}`],
    ['AI 最多读取', `${preview.aiMaxNotes ?? material.total} 篇逐篇材料`],
  ]
}

export function getAiConfirmationDetail(preview) {
  if (!preview) return ''
  return `${preview.limited ? '仅分析已具备证据的部分，缺失材料不作结论。建议先补材料或使用本地版。' : '按已确认材料分析。'}事实统计使用完整集合。调用可能产生费用；输出未通过校验时仍可能计费。`
}
