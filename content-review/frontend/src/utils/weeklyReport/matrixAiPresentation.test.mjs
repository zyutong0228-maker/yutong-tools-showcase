import test from 'node:test'
import assert from 'node:assert/strict'
import { buildMatrixAiPresentation, matrixReaderPage, shortMatrixAccountName, sortMatrixArticles } from './matrixAiPresentation.js'

const report = { coreMetrics: { totalNotes: 9, totalViews: 100 }, accountTiers: { top: [{ accountId: 1, name: '完整账号名字超过六字', totalViews: 100, topNote: { id: 1, title: 'TOP 旧标题', views: 100 } }], stable: [{ accountId: 2, name: '另一个账号', totalViews: 0 }] }, topNotes: [{ id: 1, accountId: 1, title: 'TOP 旧标题', views: 100 }], nextActions: [] }
const noteSummaries = Array.from({ length: 9 }, (_, i) => ({ id: i + 1, accountId: i % 2 + 1, title: `保存标题 ${i + 1}`, publishDate: `2026-10-${String(10 + i).padStart(2, '0')}`, views: i === 8 ? null : i * 10 }))
const claim = (claimType, props = {}) => ({ claimId: `${claimType}-1`, claimType, text: '正文先给步骤，承接标题问题', accountId: '1', noteIds: ['7'], evidenceQuote: '先核对，再排序', ...props })

test('frozen directory includes ordinary notes and preserves missing values, without mutating saved sources', () => {
  const original = structuredClone(report)
  const model = buildMatrixAiPresentation({ report, factsSnapshot: { noteSummaries } })
  assert.equal(model.articles.length, 9)
  assert.equal(model.completeDirectory, true)
  assert.equal(model.articles.find(n => n.id === '1').title, '保存标题 1')
  assert.equal(model.articles.find(n => n.id === '9').views, null)
  assert.equal(model.articles.find(n => n.id === '1').views, 0)
  assert.equal(model.actions.length, 0)
  assert.equal(model.analyzedNotes, 0)
  assert.deepEqual(report, original)
})

test('claims attach outside TOP, reject wrong accounts and distinguish material coverage from actual analysis', () => {
  const model = buildMatrixAiPresentation({ report, factsSnapshot: { noteSummaries, evidenceCoverage: { total: 9, analyzed: 9 } }, trustContext: { inferences: [claim('inference'), claim('inference', { accountId: '2', text: '错误串号', claimId: 'bad' })] }, isTrustedAi: true })
  assert.equal(model.articles.find(n => n.id === '7').inferences.length, 1)
  assert.equal(model.analyzedNotes, 1)
  assert.equal(model.evidenceCoverage.analyzed, 9)
  assert.deepEqual(model.articles.find(n => n.id === '7').quotes, ['先核对，再排序'])
})

test('actions use accepted verifications only, keep all actions, and use saved priority', () => {
  const verifications = Array.from({ length: 5 }, (_, i) => claim('verification', { text: `验证 ${i}`, claimId: `v${i}`, noteIds: ['7'] }))
  const model = buildMatrixAiPresentation({ report, factsSnapshot: { noteSummaries }, trustContext: { verifications }, aiTrust: { structured: { nextActions: [{ action: '验证 4', priority: 'P0', targetAccount: '完整账号名字超过六字', expectedOutcome: '记录同口径收藏率' }, { action: '未经校验的建议', priority: 'P0' }] } } })
  assert.equal(model.actions.length, 5)
  assert.equal(model.actions[0].text, '验证 4')
  assert.equal(model.actions[0].outcome, '记录同口径收藏率')
  assert.equal(model.actions[1].priority, '')
  assert.deepEqual(model.actions[0].noteIds, ['7'])
})

test('historical subset is explicit and legacy narrative does not become a trusted analysis', () => {
  const model = buildMatrixAiPresentation({ report: { ...report, conclusion: '未经校验的原因判断' }, aiTrust: null })
  assert.equal(model.completeDirectory, false)
  assert.equal(model.articles.length, 1)
  assert.equal(model.analyzedNotes, 0)
  assert.doesNotMatch(model.judgement, /未经校验的原因判断/)
})

test('user edits remain visible without relabeling accepted claims', () => {
  const verification = claim('verification')
  const model = buildMatrixAiPresentation({ report: { ...report, serverOwned: true, conclusion: '用户整体判断', editedBlocks: { conclusion: '用户整体判断', 'action:local-action-0:description': '用户改法', 'action:local-action-0:title': '用户行动标题' }, nextActions: [{ direction: '用户行动标题', description: '用户改法', example: '记录结果' }, { direction: '本地规则', description: '本地建议' }] }, trustContext: { inferences: [claim('inference')], verifications: [verification] }, isTrustedAi: true })
  assert.equal(model.judgement, '用户整体判断')
  assert.equal(model.judgementKind, '编辑后的报告文字')
  assert.equal(model.actions[0].text, '用户改法')
  assert.equal(model.actions[0].edited, true)
  assert.equal(model.actions[0].title, '用户行动标题')
  assert.equal(model.localActions[0].description, '本地建议')
  assert.equal(model.trust.verifications[0].text, verification.text)
})

test('three-state sort defaults to newest date, keeps ties stable and invalid metrics last; selection can be located', () => {
  const notes = [{ id: 'missing', views: null, publishDate: '' }, { id: 'a', views: 10, publishDate: '2026-10-20' }, { id: 'b', views: 10, publishDate: '2026-10-21' }, { id: 'zero', views: 0, publishDate: '2026-10-19' }, { id: 'invalid', views: NaN, publishDate: '' }]
  const original = structuredClone(notes)
  assert.deepEqual(sortMatrixArticles(notes).map(n => n.id), ['b', 'a', 'zero', 'missing', 'invalid'])
  assert.deepEqual(sortMatrixArticles(notes, 'desc').map(n => n.id), ['b', 'a', 'zero', 'missing', 'invalid'])
  assert.deepEqual(sortMatrixArticles(notes, 'asc').map(n => n.id), ['zero', 'b', 'a', 'missing', 'invalid'])
  assert.equal(matrixReaderPage(sortMatrixArticles(notes), 'zero', 2), 1)
  assert.deepEqual(notes, original)
})

test('account truncation counts graphemes and retains six characters before the ellipsis', () => {
  assert.equal(shortMatrixAccountName('一二三四五六'), '一二三四五六')
  assert.equal(shortMatrixAccountName('一二三四五六七'), '一二三四五六...')
  assert.equal(shortMatrixAccountName('👨‍👩‍👧‍👦一二三四五六'), '👨‍👩‍👧‍👦一二三四五...')
})
