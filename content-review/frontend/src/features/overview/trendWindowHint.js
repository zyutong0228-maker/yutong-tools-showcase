import { formatDateKey, getLatestPublishDateAnchor, getPublishDate } from '../../utils/dateRange.js'

/**
 * 2A：「全部」时间范围下，后端 /api/daily_trend?days=365 按全部账号的最新发布日期往前取 365 天。
 * 仅当所选账号确有早于该 365 天窗口（即早于截止日往前 364 天）的有效发布日期笔记时，
 * 才在趋势图下方显示“趋势图显示近 365 天”。
 */
export function shouldShowTrendWindowHint({ allNotes = [], selectedNotes = [], timeRange }) {
  if (timeRange !== 365) return false
  const anchor = getLatestPublishDateAnchor(allNotes)
  if (!anchor) return false
  const cutoffDate = new Date(anchor.getFullYear(), anchor.getMonth(), anchor.getDate() - 364)
  const cutoffKey = formatDateKey(cutoffDate)
  if (!cutoffKey) return false
  return selectedNotes.some(note => {
    const pubDate = getPublishDate(note)
    if (!pubDate) return false
    const key = formatDateKey(pubDate)
    return Boolean(key && key < cutoffKey)
  })
}
