// 轻提示队列（纯函数）：同时最多显示 3 条；相同内容不重复叠加，只刷新时间

export const TOAST_TONES = ['ok', 'warn', 'err', 'info']
export const TOAST_DURATION_MS = 3000
export const TOAST_LIMIT = 3

export function normalizeToast(input, id, now) {
  const toast = typeof input === 'string' ? { message: input } : { ...input }
  const tone = TOAST_TONES.includes(toast.tone) ? toast.tone : 'ok'
  const duration = Number.isFinite(toast.duration) && toast.duration > 0 ? toast.duration : TOAST_DURATION_MS
  return { id, message: String(toast.message ?? ''), tone, action: toast.action || null, expiresAt: now + duration }
}

export function pushToast(queue, toast) {
  const same = queue.find(item => item.message === toast.message && item.tone === toast.tone)
  if (same) return queue.map(item => (item === same ? { ...toast, id: same.id } : item))
  return [...queue, toast].slice(-TOAST_LIMIT)
}

export function removeToast(queue, id) {
  return queue.filter(item => item.id !== id)
}

export function dropExpired(queue, now) {
  return queue.filter(item => item.expiresAt > now)
}
