const LABELS = { '7days': '近7天', '14days': '近14天', '30days': '近30天', all: '全部', custom: '自定义' }

function dateKey(date) {
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

export function createTimeRange(preset, { anchor = new Date(), dateFrom = '', dateTo = '', timezone = 'Asia/Shanghai' } = {}) {
  if (preset === 'all') {
    return { preset, dateFrom: '', dateTo: '', timezone, label: LABELS.all, inclusive: true }
  }
  if (preset === 'custom') {
    return { preset, dateFrom, dateTo, timezone, label: LABELS.custom, inclusive: true }
  }
  const days = Number.parseInt(preset, 10)
  if (![7, 14, 30].includes(days)) throw new Error(`Unsupported time range: ${preset}`)
  const end = new Date(anchor.getFullYear(), anchor.getMonth(), anchor.getDate())
  const start = new Date(end)
  start.setDate(end.getDate() - days + 1)
  return { preset, dateFrom: dateKey(start), dateTo: dateKey(end), timezone, label: LABELS[preset], inclusive: true }
}
