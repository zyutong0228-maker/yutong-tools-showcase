import assert from 'node:assert/strict'
import {
  calculatePeriodPercentChange,
  getDashboardPeriodState,
} from './dashboardDataPeriods.js'

const delayedWeekly = getDashboardPeriodState(
  '2026-06-21',
  '2026-07-17 至 2026-07-23',
)
assert.equal(delayedWeekly.accountPeriodText, '账号周数据截至 2026-06-21')
assert.equal(delayedWeekly.contentPeriodText, '内容数据 2026-07-17 至 2026-07-23')
assert.equal(delayedWeekly.accountWeeklyPending, true)

const alignedPeriods = getDashboardPeriodState(
  '2026-07-23',
  '2026-07-17 至 2026-07-23',
)
assert.equal(alignedPeriods.accountWeeklyPending, false)

// 反向用例：账号周数据日晚于内容期末 → 不属于「周数据待更新」
const weeklyAhead = getDashboardPeriodState(
  '2026-07-30',
  '2026-07-17 至 2026-07-23',
)
assert.equal(weeklyAhead.accountWeeklyPending, false)

// 反向用例：report_period 为「暂无数据」时文案兜底，且不判定为待更新
const missingAccountPeriod = getDashboardPeriodState(
  '暂无数据',
  '2026-07-17 至 2026-07-23',
)
assert.equal(missingAccountPeriod.accountPeriodText, '账号周数据暂无日期')
assert.equal(missingAccountPeriod.accountWeeklyPending, false)

const missingPeriods = getDashboardPeriodState('暂无数据', '暂无数据')
assert.equal(missingPeriods.accountPeriodText, '账号周数据暂无日期')
assert.equal(missingPeriods.contentPeriodText, '内容数据暂无日期')
assert.equal(missingPeriods.accountWeeklyPending, false)

assert.equal(calculatePeriodPercentChange(120, 100, true), 20)
assert.equal(calculatePeriodPercentChange(0, 100, true), -100)
assert.equal(calculatePeriodPercentChange(null, 100, true), null)
assert.equal(calculatePeriodPercentChange(100, null, true), null)
assert.equal(calculatePeriodPercentChange(100, 0, true), null)
assert.equal(calculatePeriodPercentChange(120, 100, false), null)
