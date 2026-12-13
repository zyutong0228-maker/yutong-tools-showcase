import test from 'node:test'
import assert from 'node:assert/strict'
import { buildSingleReportViewModel, buildSingleReportViewModelFromSnapshot } from './singleReportViewModel.js'
import { applySingleReportEdits, buildSingleViewMarkdown, readingShare, singleCandidatePresentation, singleNoteAnalysisSections, singleEvidencePresentation, singleAiNotePresentation, sortSingleArticles } from './singleReportPresentation.js'
import { buildLocalNoteAnalysis } from './singleReportAnalysis.js'

const articles = Array.from({ length: 11 }, (_, index) => ({
  id: index + 1, title: `文章 ${index + 1}`, publishDate: `2026-09-${String(20 + index % 7).padStart(2, '0')}`,
  views: index === 0 ? 0 : index === 1 ? null : (index + 1) * 100,
  likes: index, saves: index, comments: index === 1 ? null : 0,
  dataAnalysis: `事实 ${index + 1}`, contentAnalysis: `内容 ${index + 1}`, followUp: `建议 ${index + 1}`,
}))
const report = { allNotes: articles, topNotes: [articles[10]], problemNotes: [articles[0]], conclusion: '本地结论', keyData: { summary: '统计口径', pills: [] }, nextActions: [{ direction: '核对', description: '记录', example: '' }] }
const display = { accountName: '测试账号', periodLabel: '9月20日至26日', settings: {} }

test('article reading sort keeps zero values, missing values last, ties stable and restores saved order without mutation', () => {
  const notes = [{ id: 'missing', views: null }, { id: 'high', views: 282 }, { id: 'zero', views: 0 }, { id: 'tie', views: 282 }, { id: 'low', views: 45 }, { id: 'invalid', views: NaN }]
  const original = notes.map(note => note.id)
  assert.deepEqual(sortSingleArticles(notes, 'desc').map(note => note.id), ['high', 'tie', 'low', 'zero', 'missing', 'invalid'])
  assert.deepEqual(sortSingleArticles(notes, 'asc').map(note => note.id), ['zero', 'low', 'high', 'tie', 'missing', 'invalid'])
  assert.deepEqual(sortSingleArticles(notes).map(note => note.id), original)
  assert.deepEqual(notes.map(note => note.id), original)
  assert.notEqual(sortSingleArticles(notes), notes)
})
const local = () => buildSingleReportViewModel({ report, display })

test('v3 includes all 11 notes in date order, retaining zero, missing metrics and TOP identity', () => {
  const model = local()
  assert.equal(model.articles.length, 11)
  assert.equal(model.hasCompleteArticleSnapshot, true)
  assert.deepEqual(model.articles.map(n => n.publishDate), model.articles.map(n => n.publishDate).sort())
  assert.equal(model.articles.find(n => n.id === 1).views, 0)
  assert.equal(model.articles.find(n => n.id === 2).views, null)
  assert.equal(model.articles.find(n => n.id === 2).interactions, null)
  assert.equal(model.articles.filter(n => n.isTop).length, 1)
  assert.equal(readingShare(model.articles), null)
})

test('AI attaches accepted claims to ordinary articles outside TOP/problem groups', () => {
  const model = buildSingleReportViewModel({ report, display, generationMode: 'ai', aiTrust: {
    trustRulesVersion: 'p28f-v1', trust: { acceptedClaims: [{ claimId: 'n8', claimType: 'inference', capability: 'titleText', accountId: 1, noteIds: [8], text: '第八篇标题方向待验证' }] },
  } })
  assert.equal(model.articles.length, 11)
  assert.match(model.articles.find(n => n.id === 8).contentAnalysis, /第八篇标题方向待验证/)
})

test('version edits are isolated, facts immutable, empty edits preserved and export includes all notes', () => {
  const base = local()
  const edited = applySingleReportEdits(base, { conclusion: '手动结论', 'note:8:followUp': '单独建议', 'note:1:dataAnalysis': '', 'note:1:views': '999', accountName: '伪造' })
  const ai = applySingleReportEdits({ ...base, mode: 'ai' }, { conclusion: 'AI 手动结论' })
  assert.equal(base.conclusion, '本地结论')
  assert.equal(edited.conclusion, '手动结论')
  assert.equal(ai.conclusion, 'AI 手动结论')
  assert.equal(edited.accountName, display.accountName)
  assert.equal(edited.articles.find(n => n.id === 1).views, 0)
  assert.equal(edited.articles.find(n => n.id === 1).dataAnalysis, '')
  const markdown = buildSingleViewMarkdown(edited)
  assert.match(markdown, /单独建议/)
  assert.match(markdown, /文章 11/)
  assert.match(markdown, /看什么结果：待补充指标/)
  assert.doesNotMatch(buildSingleViewMarkdown(ai), /单独建议/)
})

test('saved local and AI snapshots restore edits without reading current business data', () => {
  for (const generationMode of ['local', 'ai']) {
    const snapshot = { reportType: 'single', generationMode, contentSnapshot: {
      renderer: generationMode === 'ai' ? 'single-ai-v1' : 'single-weekly-v1',
      report: generationMode === 'ai' ? {} : report, localReport: report, display,
      viewEdits: { conclusion: '历史编辑', 'note:8:followUp': '历史建议' },
    } }
    const restored = buildSingleReportViewModelFromSnapshot(snapshot)
    assert.equal(restored.conclusion, '历史编辑')
    assert.equal(restored.articles.length, 11)
    assert.match(buildSingleViewMarkdown(restored), /历史建议/)
  }
  const old = buildSingleReportViewModelFromSnapshot({ generationMode: 'local', contentSnapshot: { report: { ...report, allNotes: undefined }, display } })
  assert.equal(old.hasCompleteArticleSnapshot, false)
  assert.equal(old.articles.length, 2)
  assert.match(buildSingleViewMarkdown(old), /旧历史只包含已保存文章/)
})

test('module selection governs export and reading share is computed from actual values', () => {
  const hidden = { ...local(), settings: { includeNotes: false, includeDetail: false, includeProblemNotes: false, includeActions: false } }
  const markdown = buildSingleViewMarkdown(hidden)
  assert.doesNotMatch(markdown, /文章 11|候选问题内容|下周计划/)
  assert.match(markdown, /统计口径/)
  assert.equal(readingShare([{ views: 10 }, { views: 20 }, { views: 70 }]).percent, 90)
  assert.equal(readingShare([{ views: 0 }]), null)
  assert.equal(readingShare([]), null)
})

test('ordinary content is not falsely labelled as candidate problem content', () => {
  const result = buildLocalNoteAnalysis({ id: 8, title: '普通内容', views: 100, likes: 5, saves: 1, comments: 1 }, { isCandidate: false })
  assert.doesNotMatch(result.contentAnalysis, /候选问题/)
  assert.match(result.contentAnalysis, /缺少可靠正文/)
})

test('compact review uses saved averages and preserves zero and missing values', async () => {
  const { singleReviewSummary, singleTextLead, singleMaterialSummary } = await import('./singleReportPresentation.js')
  const model = { overview: { secondary: [{ label: '平均阅读数', value: '3,273' }] } }
  assert.match(singleReviewSummary({ views: 2400, interactions: 21 }, model).context, /0.9%/)
  assert.match(singleReviewSummary({ views: 0, interactions: 0 }, model).heading, /低于/)
  assert.match(singleReviewSummary({ views: null, interactions: null }, model).heading, /数据不足/)
  assert.match(singleReviewSummary({ views: 200, interactions: 1 }, { overview: { secondary: [] } }).heading, /数据不足/)
  assert.equal(singleTextLead('待验证方向：核对发布时间；补充正文。'), '核对发布时间')
  assert.equal(singleMaterialSummary({ materialHint: '材料等级 M0，允许分析 数据事实' }), '目前仅有标题与指标，正文和封面待补。')
})

test('compact review identifies edited text without losing the full export content', () => {
  const edited = applySingleReportEdits(local(), { 'note:1:dataAnalysis': '我的判断', 'note:1:problemAnalysis': '核对原因；完整补充', 'note:1:suggestion': '先核对；再补材料' })
  assert.ok(edited.articles.find(note => note.id === 1).editedFields.includes('dataAnalysis'))
  const markdown = buildSingleViewMarkdown(edited)
  assert.match(markdown, /我的判断/)
  assert.match(markdown, /核对原因；完整补充/)
  assert.match(markdown, /先核对；再补材料/)
})

test('long AI observations become body copy without losing quoted titles or verification steps', async () => {
  const { singleInsightPresentation } = await import('./singleReportPresentation.js')
  const analysis = '从现有样本看，标题原文“同一份学习规划，不同阶段怎么落地”可能值得在后续内容中继续测试；从现有样本看，标题原文“期中复盘：从错题整理看提分节奏”可能值得在后续内容中继续测试'
  const steps = '建议通过后续内容测试验证“同一份学习规划，不同阶段怎么落地”；建议通过后续内容测试验证“期中复盘：从错题整理看提分节奏”'
  const view = singleInsightPresentation(`7 篇笔记，平均阅读 254。\n\nAI策略判断：${analysis}\n\n下周优先验证：${steps}`)
  assert.equal(view.headline, '')
  assert.deepEqual(view.analysis, [analysis])
  assert.deepEqual(view.nextSteps, [steps])
  assert.deepEqual(view.background, ['7 篇笔记，平均阅读 254。'])
})

test('short insights, manual long edits, single newlines and empty conclusions remain readable', async () => {
  const { singleInsightPresentation } = await import('./singleReportPresentation.js')
  assert.equal(singleInsightPresentation('短结论。').headline, '短结论。')
  const manual = '我手动写的判断。'.repeat(8)
  assert.deepEqual(singleInsightPresentation(manual).analysis, [manual])
  assert.deepEqual(singleInsightPresentation('第一行\n第二行').analysis, ['第一行\n第二行'])
  assert.equal(singleInsightPresentation('').headline, '')
})

test('candidate reading separates saved facts, material gaps and uncertainty without rewriting the source', () => {
  const generated = buildLocalNoteAnalysis({ title: '候选标题', views: 118, likes: 1, saves: 0, comments: 2 }, { averageViews: 254, averageEngagement: 2.2 })
  const note = { ...generated, views: 118, interactions: 3 }
  const original = JSON.stringify(note)
  const model = { overview: { primary: [{ label: '互动率', value: '2.2%' }], secondary: [{ label: '平均阅读数', value: '254' }] } }
  const view = singleCandidatePresentation(note, model)
  assert.equal(view.engagement, '2.5%')
  assert.equal(view.averageViews, '254')
  assert.equal(view.averageEngagement, '2.2%')
  assert.match(view.materialText, /缺少可靠正文、可靠封面/)
  assert.match(view.evidenceSections.find(item => item.label === '判断边界').text, /可能对应多个原因/)
  assert.match(view.followUpSteps.join('；'), /补充可靠正文后再检查内容维度；补充可靠封面证据后再检查视觉维度/)
  assert.doesNotMatch(view.followUpSteps.join('；'), /先记录标题/)
  assert.equal(JSON.stringify(note), original)
})

test('candidate reading retains old and edited prose, missing metrics and explicit zero values', () => {
  for (const note of [
    { problemAnalysis: '先核对；还需要保留全部条件\n下一段。', suggestion: '我的建议；补充条件', views: null, interactions: null },
    { problemAnalysis: '已证实事实：我的修改。材料不足：这段是引用，不可自动拆开。', suggestion: '待验证方向：我的修改；不可删', editedFields: ['problemAnalysis', 'suggestion'], views: 0, interactions: 0 },
  ]) {
    const view = singleCandidatePresentation(note, {})
    assert.equal(view.evidenceSections[0].text, note.problemAnalysis)
    assert.equal(view.suggestionText, note.suggestion)
    assert.equal(view.engagement, '暂无数据')
    assert.equal(view.averageViews, '暂无数据')
  }
  const complete = singleCandidatePresentation({ views: 100, interactions: 0, problemAnalysis: '已证实事实：阅读 100。材料状态：可靠正文和可靠封面证据已确认。待验证假设：原因仍需核对。' }, {})
  assert.equal(complete.engagement, '0.0%')
  assert.equal(complete.materialLabel, '材料状态')
  assert.doesNotMatch(complete.materialText, /缺少/)
})

test('single-note reading separates observations from missing material and unverified claims', () => {
  const note = buildLocalNoteAnalysis({ title: '测试标题', views: 0, likes: 0, saves: 0, comments: 0 }, { averageViews: 254, averageEngagement: 2.2 })
  const original = JSON.stringify(note)
  const sections = singleNoteAnalysisSections(note, 'contentAnalysis')
  assert.deepEqual(sections.map(section => section.label), ['内容观察', '材料缺口', '封面材料', '待验证假设'])
  assert.match(sections.find(section => section.label === '材料缺口').text, /缺少可靠正文、可靠封面/)
  assert.match(sections.find(section => section.label === '封面材料').text, /视觉结论保持关闭/)
  assert.match(sections.find(section => section.label === '待验证假设').text, /需通过新内容数据验证/)
  assert.match(singleNoteAnalysisSections(note, 'dataAnalysis')[0].text, /阅读 0，点赞 0，收藏 0，评论 0，互动率 暂无数据/)
  assert.equal(singleNoteAnalysisSections(note, 'followUp')[0].text, note.followUp.replace(/^待验证方向：/, ''))
  assert.equal(JSON.stringify(note), original)
})

test('single-note reading leaves custom prose, edits and unknown formats intact', () => {
  for (const text of ['旧报告的完整原文；保留条件\n下一段', '已证实事实：我引用“材料不足：”这个词。']) {
    const note = { contentAnalysis: text, editedFields: ['contentAnalysis'] }
    assert.deepEqual(singleNoteAnalysisSections(note, 'contentAnalysis'), [{ label: '', text }])
  }
  assert.deepEqual(singleNoteAnalysisSections({ contentAnalysis: '旧格式，不能自动判断段落。' }, 'contentAnalysis'), [{ label: '', text: '旧格式，不能自动判断段落。' }])
})

test('AI reading keeps accepted inference, verification and fact supplements separate from baseline facts', () => {
  const base = buildLocalNoteAnalysis({ title: '测试标题', views: 0, likes: 0, saves: 0, comments: 0 }, { averageViews: 254, averageEngagement: 2.2 })
  const note = { ...base,
    contentAnalysis: base.contentAnalysis + '\n\nAI合理推测：标题可能影响选择，仍需对照验证。提到“已证实事实：”不改变推测性质。',
    followUp: base.followUp + '\n\nAI待验证方向：只改一个变量；记录新内容表现。',
    dataAnalysis: base.dataAnalysis + '\n\nAI核验补充：仅核验已保存的标题文本。',
  }
  const original = JSON.stringify(note)
  const view = singleAiNotePresentation(note)
  assert.equal(view.content.find(item => item.label === 'AI合理推测').text, '标题可能影响选择，仍需对照验证。提到“已证实事实：”不改变推测性质。')
  assert.doesNotMatch(view.content.find(item => item.label === '内容观察').text, /标题可能影响/)
  assert.match(view.evidence.find(item => item.label === '本篇数据').text, /阅读 0，点赞 0，收藏 0，评论 0，互动率 暂无数据/)
  assert.match(view.evidence.find(item => item.label === '本期对照').text, /账号平均阅读 254/)
  assert.equal(view.evidence.find(item => item.label === 'AI核验补充').text, '仅核验已保存的标题文本。')
  assert.equal(view.followUp.find(item => item.label === 'AI待验证方向').text, '只改一个变量；记录新内容表现。')
  assert.equal(JSON.stringify(note), original)
})

test('AI reading retains manually edited prose and unknown historical formats verbatim', () => {
  const text = '已证实事实：引用“待验证方向：”不代表这里是新段落。\n保留所有条件；不要拆句。'
  const view = singleAiNotePresentation({ contentAnalysis: text, followUp: text, dataAnalysis: text, editedFields: ['contentAnalysis', 'followUp', 'dataAnalysis'] })
  assert.deepEqual(view.content, [{ label: '', text }])
  assert.deepEqual(view.followUp, [{ label: '', text, steps: [] }])
  assert.deepEqual(view.evidence, [{ label: '原始判断', text }])
  assert.equal(singleAiNotePresentation({ dataAnalysis: '历史说明，无结构标记。' }).evidence[0].text, '历史说明，无结构标记。')
})

test('AI reading distinguishes generic title testing instructions from actual title examples', () => {
  const rewrite = '标题候选：围绕《原标题》保留原主题，只测试一个可识别的文本变量，并用新内容数据验证。'
  assert.equal(singleAiNotePresentation({ rewrite }).isTitleMethod, true)
  assert.equal(singleAiNotePresentation({ rewrite, editedFields: ['rewrite'] }).isTitleMethod, false)
  assert.equal(singleAiNotePresentation({ rewrite: '标题候选：孩子选学校时，最先划掉了哪一所？' }).isTitleMethod, false)
  const steps = singleAiNotePresentation({ followUp: '待验证方向：保留标题文本候选，补充可靠正文，补充并确认可靠封面。' }).followUp[0].steps
  assert.deepEqual(steps, ['保留标题文本候选', '补充可靠正文', '补充并确认可靠封面。'])
})

test('evidence drawer only merges equal note counts and preserves saved metric values and additional metrics', () => {
  const model = { overview: { primary: [{ label: '可用笔记', value: 7 }, { label: '累计阅读', value: '1,778' }, { label: '累计互动', value: 39 }], secondary: [{ label: '发布笔记数', value: '7 篇' }, { label: '平均阅读数', value: '254.0' }, { label: '互动率', value: '2.2%' }, { label: '封面点击率', value: '17.5%' }] } }
  const original = JSON.stringify(model)
  const view = singleEvidencePresentation(model)
  assert.equal(view.cards.length, 6)
  assert.equal(view.cards.find(card => card.id === 'views').value, '1,778')
  assert.equal(view.cards.find(card => card.id === 'average').value, '254.0')
  const different = singleEvidencePresentation({ ...model, overview: { ...model.overview, primary: [{ label: '可用笔记', value: 5 }, { label: '自定义指标', value: '原样保留' }] } })
  assert.equal(different.cards.find(card => card.label === '可用笔记').value, '5')
  assert.equal(different.cards.find(card => card.label === '自定义指标').value, '原样保留')
  assert.equal(JSON.stringify(model), original)
})

test('evidence drawer keeps missing coverage unknown and prefers complete saved material evidence over prose', () => {
  const old = singleEvidencePresentation({ overview: {}, keyDataSummary: '手写统计说明，包含未验证条件。', hasCompleteArticleSnapshot: false })
  assert.ok(old.cards.every(card => card.value === '暂无数据'))
  assert.ok(old.material.every(item => item.count === null))
  assert.match(old.scope, /未补入当前内容库/)
  const model = { serverOwned: true, overview: {}, hasCompleteArticleSnapshot: true, articles: [{ views: 0, interactions: 0, materialEvidence: { hasEffectiveBody: false, hasReliableCover: false } }], keyDataSummary: '材料覆盖：可靠正文 1/1，可靠封面 1/1。已知收藏合计 0。' }
  const view = singleEvidencePresentation(model)
  assert.deepEqual(view.material.map(item => item.count), [0, 0])
  assert.match(view.cards.find(card => card.id === 'interactions').foot, /已知收藏 0/)
  assert.doesNotMatch(view.cards.find(card => card.id === 'interactions').foot, /^含/)
  assert.match(view.cards.find(card => card.id === 'average').formula, /有阅读指标的笔记数/)
  assert.match(view.cards.find(card => card.id === 'engagement').note, /同.*样本|样本内计算/)
})

test('evidence drawer can display saved legacy coverage without inferring coverage from current note counts', () => {
  const view = singleEvidencePresentation({ overview: { primary: [{ label: '可用笔记', value: 0 }] }, keyDataSummary: '材料覆盖：可靠正文 0/7，可靠封面 2/7。', articles: [], hasCompleteArticleSnapshot: false })
  assert.equal(view.cards.find(card => card.id === 'count').value, '0')
  assert.deepEqual(view.material.map(item => [item.count, item.total]), [[0, 7], [2, 7]])
  assert.match(view.materialNote, /缺少对应材料/)
})
