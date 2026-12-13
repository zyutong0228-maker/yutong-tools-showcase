import test from 'node:test'
import assert from 'node:assert/strict'
import { matrixOverviewJudgement, judgementParagraphs } from './matrixOverviewJudgement.js'
import { buildMatrixAiPresentation } from './matrixAiPresentation.js'

const accounts = [
  { id: 'a', name: '阅读账号', noteCount: 7, avgViews: 577.3, avgEng: 1.36 },
  { id: 'b', name: '互动账号', noteCount: 7, avgViews: 254, avgEng: 2.19 },
  { id: 'c', name: '其他账号', noteCount: 7, avgViews: 218.6, avgEng: .26 },
]
test('matrix synthesis compares per-note reach and engagement across all accounts without mutation', () => {
  const before = structuredClone(accounts)
  assert.match(matrixOverviewJudgement(accounts, 21).paragraphs[0], /分散在不同账号/)
  assert.match(matrixOverviewJudgement(accounts, 21).basis, /各发布7篇/)
  assert.deepEqual(accounts, before)
  const changed = accounts.map(row => ({ ...row, avgEng: row.id === 'a' ? 3 : row.avgEng }))
  assert.match(matrixOverviewJudgement(changed, 21).paragraphs[0], /同时领先/)
})
test('missing metrics and partial coverage never become matrix rankings', () => {
  assert.match(matrixOverviewJudgement([{ ...accounts[0], avgEng: null }, accounts[1]], 14).paragraphs[0], /不足以完整比较/)
  assert.match(matrixOverviewJudgement(accounts, 21, { views: 20 }).paragraphs[0], /不足以完整比较/)
  assert.match(matrixOverviewJudgement(accounts, 28).paragraphs[0], /不足以完整比较/)
  assert.match(matrixOverviewJudgement(accounts, 21, null).paragraphs[0], /分散在不同账号/)
  assert.match(matrixOverviewJudgement([accounts[0]], 7).paragraphs[0], /不足以完整比较/)
})
test('ties and zero values do not fabricate a leading account', () => {
  const zero = accounts.map(row => ({ ...row, avgViews: 0, avgEng: 0 }))
  assert.match(matrixOverviewJudgement(zero, 21).paragraphs[0], /尚未拉开差距/)
})
test('account-specific inference cannot stand in for matrix judgement; global AI and edits retain priority', () => {
  const report = { coreMetrics: { totalNotes: 21 }, accountTiers: { stable: accounts.map(a => ({ ...a, accountId: a.id })) } }
  const args = { report, isTrustedAi: true, trustContext: { inferences: [{ accountId: 'a', text: '单账号原因' }] } }
  assert.match(buildMatrixAiPresentation(args).judgement, /分散在不同账号/)
  assert.equal(buildMatrixAiPresentation({ ...args, trustContext: { inferences: [{ text: '保存的矩阵分析' }] } }).judgement, '保存的矩阵分析')
  assert.equal(buildMatrixAiPresentation({ ...args, report: { ...report, editedBlocks: { conclusion: '编辑' }, conclusion: '用户文字' } }).judgement, '用户文字')
})
test('paragraph breaks preserve all source text', () => {
  const value = '整体判断。\n\n下周方向。'
  assert.deepEqual(judgementParagraphs(value), ['整体判断。', '下周方向。'])
})
