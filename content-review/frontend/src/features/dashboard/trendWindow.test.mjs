import test from 'node:test'
import assert from 'node:assert/strict'
import { buildTrendWindow } from './trendWindow.js'
const rows = Array.from({length:40},(_,i)=>({id:i+1,account_id:1,week_date:new Date(Date.UTC(2026,7,i+1)).toISOString().slice(0,10)}))
test('trend date window anchors only selected accounts and includes both endpoints', () => {
 const model = buildTrendWindow([...rows,{id:99,account_id:2,week_date:'2027-01-01'}],[1],'7days')
 assert.equal(model.getRowsForAccount(1).length,7)
 assert.equal(model.getRowsForAccount(1)[0].id,34)
 assert.equal(model.getRowsForAccount(2).length,0)
})
test('all trend includes full history and same-day records without truncation', () => {
 const model=buildTrendWindow([...rows,{id:55,account_id:1,week_date:rows.at(-1).week_date}],[1],'all')
 assert.equal(model.getRowsForAccount(1).length,41)
 assert.equal(model.getAccountChartRows(1).length,41)
 assert.equal(model.getAccountChartRows(1)[0].id,1)
})
test('custom trend filters inclusive dates and keeps chronological order', () => {
 const model=buildTrendWindow([...rows].reverse(),[1],'custom','2026-08-03','2026-08-05')
 assert.deepEqual(model.getAccountChartRows(1).map(x=>x.id),[3,4,5])
})

test('incomplete or reversed custom ranges do not silently fall back to all history', () => {
 for (const [from, to] of [['', ''], ['2026-08-03', ''], ['2026-08-05', '2026-08-03']]) {
  assert.equal(buildTrendWindow(rows, [1], 'custom', from, to).getAccountChartRows(1).length, 0)
 }
})
