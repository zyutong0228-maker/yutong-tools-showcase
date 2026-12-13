import { apiRequest, getAuthScope } from '../api.js'
import { markMutationSuccess } from './services.js'

export const isTaskRunning = task => ['queued', 'running'].includes(task?.status)
const post = (path, body, signal) => apiRequest(path, {
  method: 'POST', signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
})
export const previewGeneration = (command, signal) => post('/api/generation/preview', command, signal)
export const submitGeneration = async (command, signal) => {
  const task = await post('/api/generation/tasks', command, signal)
  markMutationSuccess('report_create')
  return task
}
export const getGenerationTask = (id, signal) => apiRequest(`/api/generation/tasks/${encodeURIComponent(id)}`, { signal })
export const listGenerationTasks = signal => apiRequest('/api/generation/tasks', { signal })
export const cancelGeneration = id => post(`/api/generation/tasks/${encodeURIComponent(id)}/cancel`, {})
export const retryGenerationSave = id => post(`/api/generation/tasks/${encodeURIComponent(id)}/retry-save`, {})
export const previewReportEdits = (reportId, edits) => post(`/api/reports/${encodeURIComponent(reportId)}/edits/preview`, { requestId: crypto.randomUUID(), edits })
export async function saveReportEdits(reportId, edits, requestId) {
  const { report } = await post(`/api/reports/${encodeURIComponent(reportId)}/edits`, { requestId, edits })
  markMutationSuccess('report_create')
  return report
}
export function generationReferenceKey(kind, accountIds, noteId = null) {
  return `generation:${getAuthScope()}:${kind}:${[...accountIds].sort((a, b) => a - b).join(',')}:${noteId || ''}`
}
export function materialConfirmation(preview) {
  const m = preview.materialSummary
  return `可靠正文 ${m.reliableBody}/${m.total}，可靠封面 ${m.reliableCover}/${m.total}。${preview.limited ? '仅分析已具备证据的部分，缺失材料不作结论。建议先补材料或使用本地版。' : '按已确认材料分析。'}AI最多读取 ${preview.aiMaxNotes ?? m.total} 篇逐篇材料，事实统计使用完整集合。调用可能产生费用；输出未通过校验时仍可能计费。`
}
