import test from 'node:test'
import assert from 'node:assert/strict'
import { weeklyTaskNotice, weeklyTaskRoute } from './weeklyTaskPresentation.js'

test('completed result hides its banner only when that result is visible', () => {
  const task = { status: 'succeeded', mode: 'ai' }
  assert.equal(weeklyTaskNotice(task, true), null)
  assert.equal(weeklyTaskNotice(task, false).view, true)
  assert.equal(weeklyTaskNotice(null), null)
})
test('running task keeps cancellation visible even while viewing a local report', () => {
  assert.equal(weeklyTaskNotice({ status: 'running', mode: 'ai', localReportId: 'r' }, true).cancel, true)
  assert.equal(weeklyTaskNotice({ status: 'queued' }, true).cancel, true)
})
test('failure only claims a local result is saved when its ID exists', () => {
  assert.doesNotMatch(weeklyTaskNotice({ status: 'failed', mode: 'local' }).detail, /已保存/)
  assert.match(weeklyTaskNotice({ status: 'failed', localReportId: 'r' }).detail, /已保存/)
  assert.equal(weeklyTaskNotice({ status: 'failed' }).retry, true)
})
test('uncertain requests and connection errors guide inspection instead of retry', () => {
  const uncertain = weeklyTaskNotice({ status: 'interrupted' })
  assert.equal(uncertain.retry, undefined)
  assert.equal(uncertain.history, true)
  assert.equal(weeklyTaskNotice({ status: 'succeeded' }, true, '连接中断').history, true)
  assert.equal(weeklyTaskNotice({ status: 'running' }, true, '连接中断').cancel, true)
})
test('cancelled tasks remain dismissible and restore routes preserve scope', () => {
  assert.equal(weeklyTaskNotice({ status: 'cancelled' }).dismiss, true)
  assert.equal(weeklyTaskRoute({ kind: 'single', taskId: 'a', command: { accountIds: [3] } }), '/weekly/single?taskId=a&account=3')
  assert.equal(weeklyTaskRoute({ kind: 'matrix', taskId: 'b', command: { accountIds: [1,3] } }), '/weekly/matrix?taskId=b&accounts=1%2C3')
})


test('reentering configuration hides restored success but preserves active tasks and errors', () => {
  for (const mode of ['local', 'ai']) {
    assert.equal(weeklyTaskNotice({ status: 'succeeded', mode }, false, '', false), null)
  }
  assert.equal(weeklyTaskNotice({ status: 'running' }, false, '', false).cancel, true)
  assert.equal(weeklyTaskNotice({ status: 'failed' }, false, '', false).retry, true)
  assert.equal(weeklyTaskNotice({ status: 'interrupted' }, false, '', false).history, true)
  assert.equal(weeklyTaskNotice(null, false, '连接失败', false).warning, true)
  assert.equal(weeklyTaskNotice({ status: 'succeeded', mode: 'ai' }, false, '', true).view, true)
})
