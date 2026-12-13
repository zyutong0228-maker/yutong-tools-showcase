import assert from 'node:assert/strict'
import test from 'node:test'
import { shouldShowTrendWindowHint } from './trendWindowHint.js'

test('returns false when timeRange is not 365 (all)', () => {
  const notes = [
    { id: 1, account_id: 1, publish_date: '2026-11-20' },
    { id: 2, account_id: 1, publish_date: '2025-10-01' },
  ]
  assert.equal(shouldShowTrendWindowHint({ allNotes: notes, selectedNotes: notes, timeRange: 7 }), false)
  assert.equal(shouldShowTrendWindowHint({ allNotes: notes, selectedNotes: notes, timeRange: 14 }), false)
  assert.equal(shouldShowTrendWindowHint({ allNotes: notes, selectedNotes: notes, timeRange: 30 }), false)
})

test('returns true when selected accounts have a note earlier than 365-day window from global latest date', () => {
  const allNotes = [
    { id: 1, account_id: 1, publish_date: '2026-11-20' },
    { id: 2, account_id: 2, publish_date: '2025-11-20' }, // 365 days earlier -> outside [2025-11-21, 2026-11-20]
  ]
  assert.equal(
    shouldShowTrendWindowHint({ allNotes, selectedNotes: [allNotes[1]], timeRange: 365 }),
    true,
  )
})

test('returns false when only unselected accounts have older notes', () => {
  const allNotes = [
    { id: 1, account_id: 1, publish_date: '2026-11-20' },
    { id: 2, account_id: 2, publish_date: '2025-09-01' },
  ]
  assert.equal(
    shouldShowTrendWindowHint({ allNotes, selectedNotes: [allNotes[0]], timeRange: 365 }),
    false,
  )
})

test('returns false on exact 365th day boundary (anchor minus 364 days)', () => {
  const allNotes = [
    { id: 1, account_id: 1, publish_date: '2026-11-20' },
    { id: 2, account_id: 1, publish_date: '2025-11-21' }, // exact 364 days before 2026-11-20
  ]
  assert.equal(
    shouldShowTrendWindowHint({ allNotes, selectedNotes: allNotes, timeRange: 365 }),
    false,
  )
})

test('ignores notes without valid publish_date and handles empty dates', () => {
  const noDateOnly = [
    { id: 1, account_id: 1, publish_date: '' },
    { id: 2, account_id: 1, publish_date: null },
  ]
  assert.equal(
    shouldShowTrendWindowHint({ allNotes: noDateOnly, selectedNotes: noDateOnly, timeRange: 365 }),
    false,
  )
  const mixed = [
    { id: 1, account_id: 1, publish_date: '2026-11-20' },
    { id: 2, account_id: 1, publish_date: '' },
  ]
  assert.equal(
    shouldShowTrendWindowHint({ allNotes: mixed, selectedNotes: mixed, timeRange: 365 }),
    false,
  )
})
