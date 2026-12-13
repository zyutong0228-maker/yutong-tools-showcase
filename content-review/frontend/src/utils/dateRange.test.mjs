import assert from 'node:assert/strict'
import { getPublishDate, parsePublishDate } from './dateRange.js'

// 只断言与 new Date() 的相对差值，不断言绝对日期：
// parsePublishDate 的相对日期分支以「今天」为锚点。
function localDayDiff(from, to) {
  const a = new Date(from.getFullYear(), from.getMonth(), from.getDate())
  const b = new Date(to.getFullYear(), to.getMonth(), to.getDate())
  // 四舍五入：跨夏令时切换的那天只有 23 或 25 小时，毫秒差除以 24 小时不是整数。
  return Math.round((a - b) / 86400000)
}

const threeDaysAgo = parsePublishDate('3天前')
assert.ok(threeDaysAgo instanceof Date)
assert.equal(localDayDiff(new Date(), threeDaysAgo), 3)

const today = parsePublishDate('今天')
assert.equal(localDayDiff(new Date(), today), 0)

const lastWeek = parsePublishDate('一周前')
assert.equal(localDayDiff(new Date(), lastWeek), 7)

const yesterday = parsePublishDate('昨天')
assert.equal(localDayDiff(new Date(), yesterday), 1)

// getPublishDate 对笔记对象取 publish_date 字段（PUBLISH_DATE_FIELDS 首位）
const note = parsePublishDate('2026-06-01')
const fromPublishDate = getPublishDate({ publish_date: '2026-06-01' })
assert.ok(fromPublishDate instanceof Date)
assert.equal(fromPublishDate.getTime(), note.getTime())

// publish_date 优先级高于靠后的候选字段
const priority = getPublishDate({ publish_date: '2026-06-01', date: '2026-05-01' })
assert.equal(priority.getTime(), note.getTime())

// publish_date 无法解析时继续尝试后续候选字段
const fallback = getPublishDate({ publish_date: '', date: '2026-05-01' })
assert.ok(fallback instanceof Date)
assert.equal(fallback.getFullYear(), 2026)
assert.equal(fallback.getMonth(), 4)
assert.equal(fallback.getDate(), 1)

// 非对象 / 无任何可用字段 → null
assert.equal(getPublishDate(null), null)
assert.equal(getPublishDate('2026-06-01'), null)
assert.equal(getPublishDate({ title: '没有日期的笔记' }), null)
