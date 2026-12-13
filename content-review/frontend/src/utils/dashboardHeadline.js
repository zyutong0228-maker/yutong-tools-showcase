import { nullableNumber } from './businessRules.js'
import { getPublishDate } from './dateRange.js'
import { evaluateMaterialEvidence } from './materialEvidence.js'
import { formatWholeNumber } from './numberFormat.js'

const GUIDES = {
  down: '先看这篇与本周其他笔记的观看差距；只看观看量，不能判断标题、封面或正文原因。',
  up: '先核对数据和内容材料，再判断哪些做法值得复用。',
  neutral: '先查看各篇笔记的表现，再结合内容与数据完整度展开复盘。',
  small: '样本太少，不判断哪篇偏低或偏高；至少积累 3 篇后再找明显低点或高点。',
  lowBase: '本周总观看不足 50，只记录整体变化，不判断哪篇偏低或偏高。',
  empty: '先导入本周笔记，或补齐笔记发布日期；有内容后再做观看对比。',
  previousMissing: '上周观看量数据不完整，先补齐再比较；本周不判断哪篇偏低或偏高。',
}

function displayTitle(note) {
  const title = String(note?.title ?? '').trim()
  return title ? `《${title}》` : '无标题笔记'
}

function noteViews(note) {
  return nullableNumber(note?.views)
}

function formatPercent(value) {
  return `${Math.abs(value).toFixed(1)}%`
}

function changePhrase(value) {
  if (value > 0) return `比上周多了 ${formatPercent(value)}`
  if (value < 0) return `比上周少了 ${formatPercent(value)}`
  return '与上周持平'
}

function localFact(contentMetrics) {
  const count = contentMetrics.noteCount
  const average = Math.round(contentMetrics.views / count)
  return `本周共 ${count} 篇，平均阅读 ${formatWholeNumber(average)}`
}

function publishTimestamp(note) {
  const date = getPublishDate(note)
  if (!date) return 0
  const raw = [note?.publish_time, note?.publish_time_text, note?.publishedAt, note?.published_at, note?.publish_date]
    .find(value => value != null && String(value).trim() !== '') ?? ''
  const time = String(raw).match(/(?:^|[T\s])(\d{1,2}):(\d{2})(?::(\d{2}))?/)
  if (time) date.setHours(Number(time[1]), Number(time[2]), Number(time[3] || 0), 0)
  return date.getTime()
}

function sortTwoNotes(notes) {
  return notes
    .map((note, index) => ({ note, index }))
    .sort((a, b) => noteViews(b.note) - noteViews(a.note) || publishTimestamp(a.note) - publishTimestamp(b.note) || a.index - b.index)
    .map(item => item.note)
}

function coverClickRateMissing(note) {
  return nullableNumber(note?.cover_click_rate) === null
}

function singleMaterialGuide(note) {
  const title = displayTitle(note)
  if (coverClickRateMissing(note)) return `${title}封面点击率未提供；这里只说观看量事实，不推断标题、封面或正文原因。`
  const evidence = evaluateMaterialEvidence(note)
  if (!evidence.hasEffectiveBody && !evidence.hasReliableCover) return `${title}目前只有观看量事实；缺少有效正文和可靠封面，不总结内容原因或复用做法。`
  if (evidence.hasEffectiveBody && !evidence.hasReliableCover) return `${title}有可靠正文但缺少可靠封面；不判断封面原因。`
  if (!evidence.hasEffectiveBody && evidence.hasReliableCover) return `${title}有可靠封面但缺少有效正文；不推断正文原因。`
  return ''
}

function twoMaterialGuide(notes) {
  const missingRate = notes.filter(coverClickRateMissing)
  if (missingRate.length === 2) return '两篇的封面点击率都未提供；这里只说观看量事实，不推断标题、封面或正文原因。'
  if (missingRate.length === 1) return `${displayTitle(missingRate[0])}封面点击率未提供；两篇只列观看事实，不推断标题、封面或正文原因。`

  const missingMaterials = notes.filter(note => {
    const evidence = evaluateMaterialEvidence(note)
    return !evidence.hasEffectiveBody && !evidence.hasReliableCover
  })
  if (missingMaterials.length === 2) return '两篇都缺少有效正文和可靠封面；这里只列观看事实，不总结内容原因或复用做法。'
  if (missingMaterials.length === 1) return `${displayTitle(missingMaterials[0])}缺少有效正文和可靠封面；两篇只列观看事实，不总结内容原因或复用做法。`
  return ''
}

function listedGuide(notes, fallback) {
  if (notes.length === 1) return singleMaterialGuide(notes[0]) || fallback
  if (notes.length === 2) return twoMaterialGuide(notes) || fallback
  return fallback
}

function result(rule, headline, guide) {
  return { rule, headline, guide }
}

export function buildDashboardHeadline(contentMetrics, { fallbackHeadline = '', fallbackGuide = GUIDES.neutral } = {}) {
  const notes = Array.isArray(contentMetrics?.notes) ? contentMetrics.notes : []
  const count = contentMetrics?.noteCount ?? notes.length
  if (!contentMetrics?.periodLabel || count === 0) {
    return result('rule5a-empty', '本周暂无笔记数据', GUIDES.empty)
  }

  const missingNotes = notes.filter(note => noteViews(note) === null)
  const reportedMissing = nullableNumber(contentMetrics.missingViewsCount) ?? 0
  const missingCount = Math.max(missingNotes.length, reportedMissing)
  if (missingCount > 0 || contentMetrics.views === null) {
    const safeMissingCount = Math.max(1, missingCount)
    const headline = `本周共 ${count} 篇，${safeMissingCount} 篇观看未提供`
    if (safeMissingCount === 1) {
      return result('rule5a-current-missing', headline, `${displayTitle(missingNotes[0])}观看量未提供，先补齐再比较；本周不选最高或最低的一篇。`)
    }
    return result('rule5a-current-missing', headline, `本周有 ${safeMissingCount} 篇观看量未提供，先补齐再比较；不选最高或最低的一篇。`)
  }

  const comparisonValue = nullableNumber(contentMetrics.comparisons?.views?.value)
  const previous = contentMetrics.previous || {}
  if (comparisonValue === null) {
    const previousMissing = (nullableNumber(previous.missingViewsCount) ?? 0) > 0 || (previous.noteCount > 0 && previous.views === null)
    return result('rule4', localFact(contentMetrics), previousMissing ? GUIDES.previousMissing : GUIDES.neutral)
  }

  const total = nullableNumber(contentMetrics.views)
  if (total === null) return result('fallback', fallbackHeadline, fallbackGuide)
  const phrase = changePhrase(comparisonValue)

  if (count === 1) {
    const note = notes[0]
    const headline = `本周只有 1 篇，${displayTitle(note)}观看 ${formatWholeNumber(noteViews(note))}；总观看${phrase}，只做事实对照`
    return result('rule3-one', headline, listedGuide([note], GUIDES.small))
  }

  if (count === 2) {
    const sorted = sortTwoNotes(notes)
    const [first, second] = sorted
    const headline = `本周 2 篇：${displayTitle(first)}观看 ${formatWholeNumber(noteViews(first))}、${displayTitle(second)}观看 ${formatWholeNumber(noteViews(second))}；总观看${phrase}，不评最高或最低`
    return result('rule3-two', headline, listedGuide(sorted, GUIDES.small))
  }

  if (total < 50) {
    const headline = `本周共 ${count} 篇，总观看 ${formatWholeNumber(total)}；总观看${phrase}，基数不足，不评单篇高低`
    return result('rule3-low-base', headline, GUIDES.lowBase)
  }

  if (comparisonValue <= -5) {
    const lowest = Math.min(...notes.map(noteViews))
    const candidates = notes.filter(note => noteViews(note) === lowest)
    if (candidates.length === 1) {
      const note = candidates[0]
      const otherAverage = (total - lowest) / (count - 1)
      if (lowest <= otherAverage * 0.6) {
        const headline = `观看比上周少了 ${formatPercent(comparisonValue)}，${displayTitle(note)}只有 ${formatWholeNumber(lowest)}，是本周最低的一篇`
        return result('rule1', headline, listedGuide([note], GUIDES.down))
      }
    }
  }

  if (comparisonValue >= 5) {
    const highest = Math.max(...notes.map(noteViews))
    const candidates = notes.filter(note => noteViews(note) === highest)
    if (candidates.length === 1) {
      const note = candidates[0]
      const otherAverage = (total - highest) / (count - 1)
      if (otherAverage > 0 && highest >= otherAverage * 1.5) {
        const share = (highest / total * 100).toFixed(1)
        const headline = `观看比上周多了 ${formatPercent(comparisonValue)}，${displayTitle(note)}有 ${formatWholeNumber(highest)}，是本周最高的一篇`
        const fallback = `它占本周总观看的 ${share}%；${GUIDES.up}`
        return result('rule2', headline, listedGuide([note], fallback))
      }
    }
  }

  return result('fallback', fallbackHeadline, fallbackGuide)
}
