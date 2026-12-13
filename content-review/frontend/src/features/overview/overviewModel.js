import { formatDateKey, getLatestPublishDateAnchor, getPublishDate, parsePublishDate } from '../../utils/dateRange.js'
import { aggregateMetrics, getAccountPeriodStatus, interactionCount, engagementRate, rankTopContent } from '../../utils/businessRules.js'
import { createTimeRange } from '../../application/timeRange.js'

function inRange(date, range) {
  if (!date || !range) return true
  const key = formatDateKey(date)
  return key >= range.dateFrom && key <= range.dateTo
}
const fmtPct = value => value == null || Number.isNaN(value) ? '暂无数据' : value.toFixed(1) + '%'

export function buildOverviewModel(selectedNotes, selectedDailyTrend, selectedAccounts, timeRange) {
    const rangeAnchorDate = getLatestPublishDateAnchor(selectedNotes) || new Date()
    const rangeAnchorLabel = selectedNotes.length ? formatDateKey(rangeAnchorDate) : ''
    const activeRange = timeRange === 365 ? null : createTimeRange(`${timeRange}days`, { anchor: rangeAnchorDate })

    const inR = []
    const noDate = []
    for (const note of selectedNotes) {
      const d = getPublishDate(note)
      if (!d) { noDate.push(note); continue }
      if (inRange(d, activeRange)) { inR.push(note) }
    }

    const totalViews = inR.reduce((s, n) => s + (n.views || 0), 0)
    const aggregate = aggregateMetrics(inR)
    const totalInteraction = aggregate.total_interactions
    const avgEngagementRate = aggregate.engagement_rate

    const m = { totalViews, totalInteraction, avgEngagementRate, publishedCount: inR.length }

    const statsMap = new Map()
    for (const acc of selectedAccounts) {
      statsMap.set(acc.id, {
        id: acc.id, name: acc.name,
        notesCount: 0, views: 0, likes: 0, saves: 0, comments: 0, interaction: 0,
        records: [],
      })
    }

    for (const note of inR) {
      const s = statsMap.get(note.account_id)
      if (!s) continue
      s.notesCount += 1
      s.views += (note.views || 0)
      s.likes += (note.likes || 0)
      s.saves += (note.saves || 0)
      s.comments += (note.comments || 0)
      s.records.push(note)
    }

    for (const s of statsMap.values()) {
      const accountAggregate = aggregateMetrics(s.records)
      s.interaction = accountAggregate.total_interactions
      s.engagementRate = accountAggregate.engagement_rate
      delete s.records
    }

    const statsList = Array.from(statsMap.values())
    const activeStats = statsList.filter(s => s.notesCount > 0 && s.views > 0 && s.engagementRate !== null)

    for (const s of statsList) {
      const accountStatus = getAccountPeriodStatus({
        noteCount: s.notesCount,
        views: s.views,
        engagementRate: s.engagementRate,
      })
      s.status = accountStatus.label
      s.statusKey = accountStatus.key
      s.statusClass = accountStatus.className
    }

    const avgViews = inR.length > 0 ? inR.reduce((s, n) => s + (n.views || 0), 0) / inR.length : 0
    const avgSaves = inR.length > 0 ? inR.reduce((s, n) => s + (n.saves || 0), 0) / inR.length : 0
    const isSmallSample = inR.length < 5

    const scored = inR.map(note => {
      const engagement = interactionCount(note)
      const rate = engagementRate(note)

      const tags = isSmallSample || statsMap.get(note.account_id)?.notesCount < 3
        ? ['数据样本小']
        : ['按阅读排序']

      return { ...note, rate, engagement, tags }
    })

    const top = rankTopContent(scored, { metric: 'views', limit: 5 })

    const opportunities = []
    if (inR.length < 5) {
      opportunities.push({
        title: '补足发布样本',
        reason: `时间范围内仅 ${inR.length} 篇笔记，数据不足以支撑判断`,
        action: '继续积累样本，至少 5 篇后再查看其他规则提示',
        rule: '有效发布日期落在所选范围内的笔记不足 5 篇时，仅提示补足样本。',
      })
    } else {
      const highSaveNotes = inR.filter(n => (n.saves || 0) > avgSaves * 1.3)
      if (highSaveNotes.length >= 3) {
        opportunities.push({
          title: '复盘收藏较高的笔记',
          reason: `${highSaveNotes.length} 篇笔记的收藏数超过本范围篇均收藏数的 1.3 倍`,
          action: '查看这些笔记的主题与正文，确认是否存在可复用的结构',
          rule: '至少 3 篇符合条件时展示；比较收藏数，不是收藏率，也未分析正文结构。',
        })
      }
      const lowViewNotes = inR.filter(n => (n.views || 0) < avgViews * 0.4 && (n.views || 0) > 0)
      if (lowViewNotes.length >= 4) {
        opportunities.push({
          title: '排查低阅读笔记',
          reason: `${lowViewNotes.length} 篇笔记的阅读数大于 0，且低于本范围篇均阅读数的 40%`,
          action: '结合曝光、封面点击率和发布时间排查原因，再决定是否调整标题或封面',
          rule: '至少 4 篇符合条件时展示；仅凭阅读数不能判断点击率低。',
        })
      }
      const highRateAccounts = activeStats.filter(s => s.engagementRate !== null && s.engagementRate > 3)
      if (highRateAccounts.length > 0) {
        const best = highRateAccounts.sort((a, b) => b.engagementRate - a.engagementRate)[0]
        opportunities.push({
          title: '复盘互动率较高的账号',
          reason: `${best.name} 互动率 ${fmtPct(best.engagementRate)}，超过固定阈值 3%`,
          action: `查看 ${best.name} 的笔记与评论，寻找值得验证的表达方式`,
          rule: '取互动率超过 3% 的账号中最高者，并非与均值比较；互动率为有效样本的（点赞＋收藏＋评论）合计 ÷ 阅读合计。',
        })
      }
      if (inR.length >= 10) {
        const titleWords = {}
        for (const note of inR) {
          if (!note.title) continue
          const words = note.title.replace(/[^一-龥a-zA-Z0-9]/g, ' ').split(/\s+/).filter(w => w.length >= 2)
          for (const w of words) { titleWords[w] = (titleWords[w] || 0) + (note.views || 0) }
        }
        const topWords = Object.entries(titleWords).sort((a, b) => b[1] - a[1]).slice(0, 3).map(([w]) => w)
        if (topWords.length >= 2) {
          opportunities.push({
            title: '参考阅读加权的标题片段',
            reason: `「${topWords.join('」「')}」在标题片段的累计阅读权重中排名靠前`,
            action: '先确认这些片段对应的主题与内容，再评估是否值得做系列',
            rule: '至少 10 篇笔记时，按标点或空格切分标题，保留长度至少 2 的片段；每次出现累加该笔记阅读数，取前 3 个，至少 2 个才展示。未做中文分词或潜力预测。',
          })
        }
      }
    }

    const trendMap = new Map()
    for (const row of selectedDailyTrend) {
      const d = row.week_date
      if (!d) continue
      const pd = parsePublishDate(d)
      if (!pd) continue
      if (!inRange(pd, activeRange)) continue
      const existing = trendMap.get(d) || { date: d, views: 0, likes: 0, saves: 0, comments: 0 }
      existing.views += (row.views || 0)
      existing.likes += (row.total_likes || 0)
      existing.saves += (row.total_saves || 0)
      existing.comments += (row.total_comments || 0)
      trendMap.set(d, existing)
    }
    const tSummary = Array.from(trendMap.values()).sort((a, b) => a.date.localeCompare(b.date))

    return {
      notesNoDate: noDate,
      metrics: m,
      accountStats: statsList,
      topNotes: top,
      topicOpportunities: opportunities,
      opportunityDateRange: activeRange
        ? `${activeRange.dateFrom} 至 ${activeRange.dateTo}`
        : '全部有有效发布日期的笔记',
      trendSummary: tSummary,
      rangeAnchorLabel,
    }
}
