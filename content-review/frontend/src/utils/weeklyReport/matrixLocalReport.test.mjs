import test from 'node:test'
import assert from 'node:assert/strict'
import {
  isBalancedNote,
  localIdentity,
  matrixAccounts,
  matrixActionPlan,
  matrixChartScale,
  matrixLocalEdits,
  matrixNoteInterpretation,
  matrixNoteRank,
  matrixScope,
  mergeMatrixNotes,
  sortMatrixAccounts,
  sortMatrixNotes,
} from './matrixLocalReport.js'

const report = {
  hasData: true,
  coreMetrics: { accountCount: 3, totalNotes: 5, totalViews: 5637, totalEng: 59, avgEng: 1 },
  accountTiers: {
    stable: [
      { id: 2, name: '示例账号B', noteCount: 2, totalViews: 729, totalEng: 21, avgEng: 2.2 },
      { id: 3, name: '示例账号A', noteCount: 1, totalViews: 2995, totalEng: 34, avgEng: 1.4, avgViews: 2995 },
    ],
    risk: [{ id: 100, name: '示例账号C', noteCount: 2, totalViews: 1041, totalEng: 2, avgEng: 0.3, avgViews: 218.5 }],
  },
  topNotes: [
    { id: 10144, accountId: 3, accountName: '示例账号A', title: '最高阅读', views: 2995, likes: 16, saves: 14, comments: 4, shares: 28, interactions: 34, engagement: 1.135, ccr: 28.8 },
    { id: 10163, accountId: 100, accountName: '示例账号C', title: '零互动', views: 583, likes: 0, saves: 0, comments: 0, shares: 0, interactions: 0, engagement: 0, ccr: 22.6 },
    { id: 10120, accountId: 2, accountName: '示例账号B', title: '双指标领先', views: 471, likes: 9, saves: 6, comments: 4, shares: 8, interactions: 19, engagement: 4, ccr: 19.6 },
    { id: 10165, accountId: 100, accountName: '示例账号C', title: '基线以上', views: 458, likes: 1, saves: 1, comments: 0, shares: 0, interactions: 2, engagement: 0.4, ccr: 25.4 },
  ],
}
const factsSnapshot = {
  noteSummaries: [
    ...report.topNotes.map(note => ({ id: note.id, accountId: note.accountId, accountName: note.accountName, title: note.title, publishDate: '2026-07-18', views: note.views })),
    { id: 10199, accountId: 2, accountName: '示例账号B', title: '仅有阅读', publishDate: '2026-07-19', views: 258 },
  ],
  materialSummary: { total: 5, reliableBody: 0, reliableCover: 0 },
}

test('mergeMatrixNotes preserves the complete frozen directory and only merges saved TOP metrics', () => {
  const notes = mergeMatrixNotes(report, factsSnapshot)
  assert.equal(notes.length, 5)
  assert.equal(notes[0].id, 10144)
  assert.equal(notes[0].publishDate, '2026-07-18')
  assert.equal(notes[0].shares, 28)
  assert.equal(notes[0].ccr, 28.8)
  const missing = notes.find(note => note.id === 10199)
  assert.equal(missing.title, '仅有阅读')
  assert.equal(missing.views, 258)
  assert.equal(missing.interactions, null)
  assert.equal(missing.engagement, null)
  assert.equal(missing.ccr, undefined)
  assert.equal(factsSnapshot.noteSummaries[0].likes, undefined)
})

test('matrixAccounts derives missing average views without changing account identity', () => {
  const accounts = matrixAccounts(report)
  assert.equal(accounts.length, 3)
  assert.equal(localIdentity(accounts[0]), '2')
  assert.equal(accounts[0].avgViews, 364.5)
  assert.equal(accounts[1].avgViews, 2995)
})

test('scope separates true zero from missing and identifies balanced samples', () => {
  const notes = mergeMatrixNotes(report, factsSnapshot)
  const scope = matrixScope(report, notes, 'all')
  assert.equal(scope.zeroNotes.length, 1)
  assert.equal(scope.zeroNotes[0].id, 10163)
  assert.equal(scope.leader.id, 10144)
  const account = scope.accounts.find(item => localIdentity(item) === '2')
  assert.equal(isBalancedNote(notes.find(note => note.id === 10120), account), true)
  assert.equal(isBalancedNote(notes.find(note => note.id === 10144), scope.accounts.find(item => localIdentity(item) === '3')), false)
  assert.equal(matrixNoteInterpretation(scope.leader, scope).badge, '本期阅读最高')
  assert.match(matrixNoteInterpretation(scope.zeroNotes[0], scope).finding, /点赞、收藏、评论均为 0/)
})

test('action plan follows check, review and single-variable verification order', () => {
  const actions = matrixActionPlan(report, mergeMatrixNotes(report, factsSnapshot))
  assert.deepEqual(actions.map(action => action.kind), [0, 1, 2])
  assert.deepEqual(actions.map(action => action.stage), ['先核对', '再复盘', '小范围验证'])
  assert.equal(actions[0].note.id, 10163)
  assert.equal(actions[1].note.id, 10120)
  assert.equal(actions[2].note.id, 10144)
  assert.match(actions[0].why, /1 篇未记录互动/)
})

test('sorting keeps missing metrics last and computes tied ranks consistently', () => {
  const notes = mergeMatrixNotes(report, factsSnapshot)
  const sorted = sortMatrixNotes(notes, 'views')
  assert.equal(sorted.at(-1).id, 10199)
  assert.equal(sorted[0].id, 10144)
  assert.equal(matrixNoteRank(sorted, sorted[1], 'views'), 2)
  const byMissing = sortMatrixNotes(notes, 'likes')
  assert.equal(byMissing.at(-1).id, 10199)
  const accounts = sortMatrixAccounts(matrixAccounts(report), 'totalEng', 'desc')
  assert.deepEqual(accounts.map(localIdentity), ['3', '2', '100'])
})

test('chart scale starts at zero and produces bounded positive ticks', () => {
  const scale = matrixChartScale(4041)
  assert.equal(scale.ticks.at(-1), 0)
  assert.ok(scale.ceiling >= 4041)
  assert.ok(scale.ticks.every(Number.isFinite))
  assert.deepEqual(matrixChartScale(0), { ceiling: 1, ticks: [1, 0] })
})

test('manual report blocks retain server identities and never acquire a derived sample link', () => {
  const source = {
    ...report,
    nextActions: [
      { direction: '保存的原始行动', description: '原始行动内容', example: '原始验收' },
      { direction: '另一条保存行动', description: '继续保留', example: '待验证' },
    ],
    editedBlocks: {
      conclusion: '人工判断\n第二行',
      'action:local-action-0:title': '手动行动标题',
      'action:local-action-0:description': '手动执行步骤',
      'action:local-action-0:example': '',
    },
  }
  const before = structuredClone(source)
  const edited = matrixLocalEdits(source)
  assert.equal(edited.conclusion, '人工判断\n第二行')
  assert.equal(edited.actions.length, 2)
  assert.equal(edited.actions[0].title, '手动行动标题')
  assert.equal(edited.actions[0].what, '手动执行步骤')
  assert.equal(edited.actions[0].result, '')
  assert.equal(edited.actions[1].title, '另一条保存行动')
  assert.ok(edited.actions.every(action => action.manual && action.note === null))
  assert.deepEqual(source, before)
})

test('unedited and explicitly cleared judgments remain distinct', () => {
  assert.deepEqual(matrixLocalEdits(report), { conclusion: null, actions: null })
  assert.equal(matrixLocalEdits({ ...report, editedBlocks: { conclusion: '' } }).conclusion, '')
})
