import { formatDateKey, getLatestPublishDateAnchor, getRecentDateWindow } from './dateRange.js'
import { DATA_DISPLAY, formatPercentageValue, toMetricNumber } from './numberFormat.js'

export function getCoverClickRateValue(note) {
  const raw = note?.cover_click_rate
  const value = toMetricNumber(raw, { normalizePercent: true })
  return value === null ? null : Number(value.toFixed(1))
}

export function formatCoverClickRate(note, fallback = DATA_DISPLAY.missing) {
  const raw = note?.cover_click_rate
  return formatPercentageValue(raw, {
    record: note,
    field: 'cover_click_rate',
    fallback,
    decimals: 1,
    normalizePercent: true,
  })
}

export function getDateShortcutRange(notes, days) {
  const anchor = getLatestPublishDateAnchor(notes)
  const window = getRecentDateWindow(anchor, days)
  if (!window) return { start: '', end: '' }
  return {
    start: formatDateKey(window.start),
    end: formatDateKey(window.end),
  }
}
