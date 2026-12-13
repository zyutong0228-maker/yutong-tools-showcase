export function parseDateKey(value) {
  if (!value) return null
  const text = String(value).trim()
  const match = text.match(/^(\d{4})-(\d{1,2})-(\d{1,2})/)
  if (!match) return null
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  const parsed = new Date(year, month - 1, day)
  if (parsed.getFullYear() !== year || parsed.getMonth() !== month - 1 || parsed.getDate() !== day) return null
  return new Date(year, month - 1, day)
}

export function getDayDistance(laterValue, earlierValue) {
  const later = parseDateKey(laterValue)
  const earlier = parseDateKey(earlierValue)
  if (!later || !earlier) return null
  const msPerDay = 24 * 60 * 60 * 1000
  return Math.round((later.getTime() - earlier.getTime()) / msPerDay)
}

export function hasContinuousWeeklyComparison(currentRow, previousRow) {
  if (!currentRow || !previousRow) return false
  const days = getDayDistance(currentRow.week_date, previousRow.week_date)
  return days !== null && days >= 5 && days <= 9
}

export function getWeeklyComparisonLabel(currentRow, previousRow) {
  return hasContinuousWeeklyComparison(currentRow, previousRow) ? '' : '缺少连续周数据'
}
