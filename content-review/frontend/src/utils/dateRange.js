const INVALID_DATE_VALUES = new Set(['', 'nan', 'nat', 'null', 'undefined', '-', 'none'])

export const PUBLISH_DATE_FIELDS = [
  'publish_date',
  'publishDate',
  'publishedAt',
  'published_at',
  'publish_time',
  'publish_time_text',
  'noteDate',
  'note_date',
  'date',
  'time',
  '发布日期',
  '发布时间',
  '笔记发布时间',
]

export function parsePublishDate(value) {
  if (value == null) return null
  if (value instanceof Date && !Number.isNaN(value.getTime())) {
    return toDateOnly(value)
  }

  const now = new Date()
  const currentYear = now.getFullYear()
  const raw = String(value).trim()
  if (INVALID_DATE_VALUES.has(raw.toLowerCase())) return null

  if (/^\d+(\.\d+)?$/.test(raw)) {
    const serial = Number(raw)
    if (serial > 20000 && serial < 60000) {
      const excelEpoch = new Date(1899, 11, 30)
      const parsed = new Date(excelEpoch)
      parsed.setDate(excelEpoch.getDate() + Math.floor(serial))
      return toDateOnly(parsed)
    }
  }

  if (raw === '今天') return toDateOnly(now)
  if (raw === '昨天') return new Date(currentYear, now.getMonth(), now.getDate() - 1)
  if (raw === '前天') return new Date(currentYear, now.getMonth(), now.getDate() - 2)
  if (raw === '一周前') return new Date(currentYear, now.getMonth(), now.getDate() - 7)

  const relativeDay = raw.match(/^(\d+)\s*天前$/)
  if (relativeDay) return new Date(currentYear, now.getMonth(), now.getDate() - Number(relativeDay[1]))

  const normalized = raw
    .replace(/[年月]/g, '-')
    .replace(/日/g, '')
    .replace(/\./g, '-')
    .replace(/\//g, '-')
    .replace(/\s+\d{1,2}:\d{1,2}(:\d{1,2})?.*$/, '')
    .trim()

  const full = normalized.match(/^(\d{4})-(\d{1,2})-(\d{1,2})/)
  if (full) {
    const year = Number(full[1])
    const month = Number(full[2])
    const day = Number(full[3])
    const parsed = new Date(year, month - 1, day)
    if (parsed.getFullYear() === year && parsed.getMonth() === month - 1 && parsed.getDate() === day) {
      return parsed
    }
    return null
  }

  const short = normalized.match(/^(\d{1,2})-(\d{1,2})$/)
  if (short) {
    const month = Number(short[1])
    const day = Number(short[2])
    let parsed = new Date(currentYear, month - 1, day)
    if (parsed.getMonth() !== month - 1 || parsed.getDate() !== day) return null
    const tomorrow = new Date(currentYear, now.getMonth(), now.getDate() + 1)
    if (parsed > tomorrow) parsed = new Date(currentYear - 1, month - 1, day)
    return parsed
  }

  return null
}

export function getPublishDate(item) {
  if (!item || typeof item !== 'object') return null
  for (const field of PUBLISH_DATE_FIELDS) {
    const parsed = parsePublishDate(item[field])
    if (parsed) return parsed
  }
  return null
}

export function getLatestPublishDateAnchor(items) {
  if (!Array.isArray(items)) return null
  let latest = null
  for (const item of items) {
    const date = getPublishDate(item)
    if (!date) continue
    if (!latest || date.getTime() > latest.getTime()) latest = date
  }
  return latest
}

export function getRecentDateWindow(anchorDate, days) {
  const anchor = parsePublishDate(anchorDate)
  const safeDays = Number(days)
  if (!anchor || !Number.isFinite(safeDays) || safeDays <= 0) return null
  const end = toDateOnly(anchor)
  const start = new Date(end)
  start.setDate(end.getDate() - Math.max(safeDays - 1, 0))
  return { start, end }
}

export function isDateInWindow(value, window) {
  if (!window?.start || !window?.end) return false
  const date = parsePublishDate(value)
  if (!date) return false
  return date >= window.start && date <= window.end
}

export function countMissingPublishDate(items) {
  if (!Array.isArray(items)) return 0
  return items.reduce((count, item) => count + (getPublishDate(item) ? 0 : 1), 0)
}

export function formatDateKey(date) {
  const parsed = parsePublishDate(date)
  if (!parsed) return ''
  const y = parsed.getFullYear()
  const m = String(parsed.getMonth() + 1).padStart(2, '0')
  const d = String(parsed.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

function toDateOnly(date) {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate())
}
