import assert from 'node:assert/strict'
import {
  getDayDistance,
  getWeeklyComparisonLabel,
  hasContinuousWeeklyComparison,
} from './trustMetrics.js'

assert.equal(getDayDistance('2026-07-02', '2026-06-26'), 6)
assert.equal(getDayDistance('2026-07-10', '2026-06-26'), 14)
assert.equal(hasContinuousWeeklyComparison({ week_date: '2026-07-02' }, { week_date: '2026-06-26' }), true)
assert.equal(hasContinuousWeeklyComparison({ week_date: '2026-07-10' }, { week_date: '2026-06-26' }), false)
assert.equal(hasContinuousWeeklyComparison({ week_date: 'bad-date' }, { week_date: '2026-06-26' }), false)
assert.equal(getWeeklyComparisonLabel({ week_date: '2026-07-10' }, { week_date: '2026-06-26' }), '缺少连续周数据')
