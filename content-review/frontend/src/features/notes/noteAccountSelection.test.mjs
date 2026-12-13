import assert from 'node:assert/strict'
import test from 'node:test'
import { getNoteAccountRouteIds, resolveNoteAccountSelection } from './noteAccountSelection.js'

const accounts = [{ id: 1 }, { id: 2 }, { id: 3 }]

test('missing URL accounts keeps only the current account', () => {
  assert.deepEqual(resolveNoteAccountSelection({ accountId: 1, routeAccountIds: [], accounts }), [1])
})

test('URL accounts restore a sorted multi-selection when they include the current account', () => {
  assert.deepEqual(resolveNoteAccountSelection({ accountId: 1, routeAccountIds: [2, 1], accounts }), [1, 2])
})

test('URL accounts are ignored when they do not include the current account', () => {
  assert.deepEqual(resolveNoteAccountSelection({ accountId: 1, routeAccountIds: [2, 3], accounts }), [1])
})

test('deleted accounts are removed before restoring the URL selection', () => {
  assert.deepEqual(resolveNoteAccountSelection({ accountId: 1, routeAccountIds: [1, 99, 2, 99], accounts }), [1, 2])
})

test('without a current account valid URL accounts are restored', () => {
  assert.deepEqual(resolveNoteAccountSelection({ accountId: null, routeAccountIds: [3, 1, 99], accounts }), [1, 3])
})

test('without a current account or URL accounts the fallback selects every available account', () => {
  assert.deepEqual(resolveNoteAccountSelection({ accountId: null, routeAccountIds: [], accounts }), [1, 2, 3])
})

test('only the current account serializes to an empty accounts parameter', () => {
  assert.deepEqual(getNoteAccountRouteIds([1], 1), [])
})

test('other selections serialize to sorted account ids', () => {
  assert.deepEqual(getNoteAccountRouteIds([3, 1, 2, 2], 1), [1, 2, 3])
  assert.deepEqual(getNoteAccountRouteIds([2], 1), [2])
})
