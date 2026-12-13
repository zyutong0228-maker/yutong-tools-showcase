export const TASK_STATUS_LABELS = {
  queued: '排队中', running: '生成中', succeeded: '已完成', failed: '生成未完成',
  interrupted: '结果待核对', cancelled: '已取消',
}

export function weeklyTaskNotice(task, resultVisible = false, error = '', showCompleted = true) {
  if (error) return { title: '任务状态需要核对', detail: error, warning: true, history: true, cancel: ['queued', 'running'].includes(task?.status) }
  if (!task) return null
  const ai = task.mode === 'ai'
  const localSaved = Boolean(task.localReportId)
  const localDetail = localSaved ? '本地报告已保存，可以继续查看或导出。' : '可在报告历史中查看任务详情。'
  switch (task.status) {
    case 'queued':
    case 'running':
      return { title: `${task.status === 'queued' ? '正在排队' : '正在生成'}${ai ? ' AI 分析' : '本地报告'}`, detail: localSaved ? '可继续查看本地版，离开页面后也能恢复。' : '离开页面后可从报告历史恢复查看。', cancel: true }
    case 'succeeded':
      return resultVisible || !showCompleted ? null : { title: ai ? 'AI 分析已生成并保存' : '报告已生成并保存', detail: '查看已保存的结果，不会重新生成。', view: true }
    case 'failed':
      return { title: ai ? 'AI 分析未完成' : '报告生成未完成', detail: localDetail, warning: true, retry: true }
    case 'interrupted':
      return { title: '生成结果待核对', detail: '请求结果尚不确定，请先查看任务详情，避免重复调用。', warning: true, history: true }
    case 'cancelled':
      return { title: '生成已取消', detail: `${localSaved ? '本地报告已保留。' : ''}${ai ? '已发出的 AI 请求可能产生费用。' : ''}`, dismiss: true }
    default:
      return { title: '任务状态待确认', detail: '请在报告历史中查看详情。', history: true }
  }
}

export function weeklyTaskRoute(task) {
  const ids = task.command?.accountIds || []
  const params = new URLSearchParams({ taskId: task.taskId })
  if (task.kind === 'matrix') params.set('accounts', ids.join(','))
  else if (ids[0]) params.set('account', String(ids[0]))
  return `/weekly/${task.kind === 'matrix' ? 'matrix' : 'single'}?${params}`
}
