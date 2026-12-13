import assert from 'node:assert/strict'
import {
  formatCoverClickRate,
  getCoverClickRateValue,
  getDateShortcutRange,
} from './noteMetrics.js'
import { formatWholeNumber } from './numberFormat.js'

const notes = [
  { publish_date: '2026-06-12', cover_click_rate: 0.158 },
  { publish_date: '2026-06-18', cover_click_rate: 23.4 },
  { publish_date: '2026-05-20', cover_click_rate: null },
]

assert.equal(formatCoverClickRate({ cover_click_rate: 0.158 }), '15.8%')
assert.equal(formatCoverClickRate({ cover_click_rate: 23.4 }), '23.4%')
assert.equal(formatCoverClickRate({ cover_click_rate: null }), '暂无数据')
assert.equal(getCoverClickRateValue({ cover_click_rate: 0.158 }), 15.8)
assert.equal(getCoverClickRateValue({ cover_click_rate: 23.4 }), 23.4)
assert.equal(getCoverClickRateValue({ cover_click_rate: null }), null)

assert.deepEqual(getDateShortcutRange(notes, 7), {
  start: '2026-06-12',
  end: '2026-06-18',
})

assert.deepEqual(getDateShortcutRange(notes, 14), {
  start: '2026-06-05',
  end: '2026-06-18',
})

assert.equal(formatWholeNumber(1389), '1,389')
assert.equal(formatWholeNumber(10584), '10,584')
assert.equal(formatWholeNumber('1234'), '1,234')
assert.equal(formatWholeNumber(10000), '10,000')
assert.equal(formatWholeNumber(100000), '100,000')
assert.equal(formatWholeNumber(1000000), '1,000,000')
assert.equal(formatWholeNumber(123456), '123,456')
assert.equal(formatWholeNumber(100000000), '100,000,000')
assert.equal(formatWholeNumber(null), '暂无数据')
