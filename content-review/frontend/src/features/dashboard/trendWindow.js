export function buildTrendWindow(dailyData, selectedTrendAccountIds, trendRange, trendCustomStart, trendCustomEnd) {
  const relevantDaily = dailyData.filter(d => selectedTrendAccountIds.includes(d.account_id))
  const allDailyDates = [...new Set(relevantDaily.map(d => d.week_date))].sort()
  const maxDailyDate = allDailyDates[allDailyDates.length - 1] || ''
  let minDailyDate = ''
  let maxDate = maxDailyDate
  if (trendRange === '7days' && maxDailyDate) {
    const d = new Date(maxDailyDate)
    d.setDate(d.getDate() - 6)
    minDailyDate = d.toISOString().slice(0, 10)
  } else if (trendRange === '14days' && maxDailyDate) {
    const d = new Date(maxDailyDate)
    d.setDate(d.getDate() - 13)
    minDailyDate = d.toISOString().slice(0, 10)
  } else if (trendRange === 'custom' && trendCustomStart && trendCustomEnd) {
    minDailyDate = trendCustomStart
    maxDate = trendCustomEnd
  } else {
    minDailyDate = allDailyDates[0] || ''
  }
  const invalidCustom = trendRange === 'custom' && (!trendCustomStart || !trendCustomEnd || trendCustomStart > trendCustomEnd)
  const filteredDailyData = invalidCustom ? [] : relevantDaily.filter(d => d.week_date >= minDailyDate && d.week_date <= maxDate)

  const getRowsForAccount = (id) => filteredDailyData
    .filter(d => d.account_id === id)
    .sort((a, b) => {
      const dateCompare = (a.week_date || '').localeCompare(b.week_date || '')
      if (dateCompare !== 0) return dateCompare
      const aTime = a.publish_at || ''
      const bTime = b.publish_at || ''
      if (aTime && bTime && aTime !== bTime) return aTime.localeCompare(bTime)
      if (aTime && !bTime) return -1
      if (!aTime && bTime) return 1
      return Number(a.id || 0) - Number(b.id || 0)
    })

  const getAccountChartRows = getRowsForAccount
  return { getRowsForAccount, getAccountChartRows, start: minDailyDate, end: maxDate }
}
