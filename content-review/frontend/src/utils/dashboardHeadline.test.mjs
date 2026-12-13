import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

import { buildDashboardContentMetrics } from './dashboardKpiSemantics.js'
import { buildDashboardHeadline } from './dashboardHeadline.js'

const RELIABLE_COVER = {
  cover_role: 'cover',
  cover_source: 'official_metadata',
  cover_confirmed: true,
}

function makeNote(views, index, current, overrides = {}) {
  return {
    id: `${current ? 'c' : 'p'}-${index}`,
    publish_date: `2026-07-${(current ? 17 : 10) + (index % 7)}`,
    title: `笔记 ${index + 1}`,
    views,
    cover_click_rate: 0.1,
    content: '这是一段用于测试的可靠正文，包含具体的复盘事实。',
    cover_url: 'https://img.example/cover.jpg',
    material_source_evidence: RELIABLE_COVER,
    ...overrides,
  }
}

function build(current, previous, options = {}) {
  const titles = options.titles || []
  const overrides = options.overrides || []
  const notes = [
    ...current.map((views, index) => makeNote(views, index, true, { title: titles[index] ?? `笔记 ${index + 1}`, ...overrides[index] })),
    ...previous.map((views, index) => makeNote(views, index, false)),
  ]
  const metrics = buildDashboardContentMetrics(notes)
  return buildDashboardHeadline(metrics, {
    fallbackHeadline: options.fallbackHeadline || 'AI 或通用兜底',
    fallbackGuide: options.fallbackGuide || '通用兜底引导',
  })
}

function material(mode) {
  if (mode === 'double-missing') return { content: '', cover_url: '', material_source_evidence: {} }
  if (mode === 'body-only') return { content: '可靠正文仍在', cover_url: '', material_source_evidence: {} }
  if (mode === 'cover-only') return { content: '', cover_url: 'https://img.example/cover.jpg', material_source_evidence: RELIABLE_COVER }
  return {}
}

test('例1：明显下降且唯一最低点过门槛，点名最低篇', () => {
  const actual = build([198,285,411,230,449], [520,466,560,366], { titles: ['小数乘法竖式易错点'] })
  assert.equal(actual.rule, 'rule1')
  assert.equal(actual.headline, '观看比上周少了 17.7%，《小数乘法竖式易错点》只有 198，是本周最低的一篇')
  assert.equal(actual.guide, '先看这篇与本周其他笔记的观看差距；只看观看量，不能判断标题、封面或正文原因。')
})

test('例2：明显上升且唯一最高点过门槛，点名最高篇并给出占比', () => {
  const actual = build([1200,420,380,400], [2000], { titles: ['面积公式一张图'] })
  assert.equal(actual.rule, 'rule2')
  assert.equal(actual.headline, '观看比上周多了 20.0%，《面积公式一张图》有 1,200，是本周最高的一篇')
  assert.equal(actual.guide, '它占本周总观看的 50.0%；先核对数据和内容材料，再判断哪些做法值得复用。')
})

test('例3：本周只有一篇，只做事实对照', () => {
  const actual = build([500], [600], { titles: ['错题复盘怎么做'] })
  assert.equal(actual.rule, 'rule3-one')
  assert.equal(actual.headline, '本周只有 1 篇，《错题复盘怎么做》观看 500；总观看比上周少了 16.7%，只做事实对照')
  assert.equal(actual.guide, '样本太少，不判断哪篇偏低或偏高；至少积累 3 篇后再找明显低点或高点。')
})

test('例4：两篇按观看量降序，引导语不使用内部规则名', () => {
  const actual = build([400,600], [800], { titles: ['面积易错题', '周长易错题'] })
  assert.equal(actual.rule, 'rule3-two')
  assert.equal(actual.headline, '本周 2 篇：《周长易错题》观看 600、《面积易错题》观看 400；总观看比上周多了 25.0%，不评最高或最低')
  assert.equal(actual.guide.includes('拖后腿'), false)
  assert.equal(actual.guide.includes('带节奏'), false)
})

test('例5：无法环比时用固定本地事实句，不读 AI 兜底', () => {
  const actual = build([500,300,200], [])
  assert.equal(actual.rule, 'rule4')
  assert.equal(actual.headline, '本周共 3 篇，平均阅读 333')
  assert.equal(actual.guide, '先查看各篇笔记的表现，再结合内容与数据完整度展开复盘。')
})

test('例6：本周观看缺失时直接报缺失，不计算平均或排名', () => {
  const actual = build([500,200,null], [700], { titles: ['分数比大小', '鸡兔同笼', '单位换算口诀'] })
  assert.equal(actual.rule, 'rule5a-current-missing')
  assert.equal(actual.headline, '本周共 3 篇，1 篇观看未提供')
  assert.equal(actual.guide, '《单位换算口诀》观看量未提供，先补齐再比较；本周不选最高或最低的一篇。')
})

test('例7：封面点击率缺失优先于材料提示', () => {
  const actual = build([198,285,411,230,449], [1912], {
    titles: ['小数乘法竖式易错点'],
    overrides: [{ cover_click_rate: null, ...material('double-missing') }],
  })
  assert.equal(actual.rule, 'rule1')
  assert.equal(actual.guide, '《小数乘法竖式易错点》封面点击率未提供；这里只说观看量事实，不推断标题、封面或正文原因。')
})

test('例8：降幅够但没有明显低点，通用退回且不套材料提示', () => {
  const actual = build([400,380,360], [1200], { overrides: [material('double-missing')] })
  assert.equal(actual.rule, 'fallback')
  assert.equal(actual.headline, 'AI 或通用兜底')
  assert.equal(actual.guide, '通用兜底引导')
})

test('例9：总观看不足50时退到规则3，不点名也不套单篇提示', () => {
  const actual = build([20,15,10], [30], { overrides: [material('double-missing')] })
  assert.equal(actual.rule, 'rule3-low-base')
  assert.equal(actual.headline, '本周共 3 篇，总观看 45；总观看比上周多了 50.0%，基数不足，不评单篇高低')
  assert.equal(actual.guide, '本周总观看不足 50，只记录整体变化，不判断哪篇偏低或偏高。')
})

test('例10：其他笔记平均观看为0时，最高点规则退回', () => {
  const actual = build([60,0,0], [50], { fallbackHeadline: '观看量较上一周期提升' })
  assert.equal(actual.rule, 'fallback')
  assert.equal(actual.headline, '观看量较上一周期提升')
})

test('例11：两篇材料双缺时使用两篇提示', () => {
  const actual = build([600,400], [800], {
    titles: ['周长易错题', '面积易错题'],
    overrides: [material('double-missing'), material('double-missing')],
  })
  assert.equal(actual.rule, 'rule3-two')
  assert.equal(actual.guide, '两篇都缺少有效正文和可靠封面；这里只列观看事实，不总结内容原因或复用做法。')
})

test('例12：没有本周内容周期时使用固定空数据句', () => {
  const actual = build([], [])
  assert.equal(actual.rule, 'rule5a-empty')
  assert.equal(actual.headline, '本周暂无笔记数据')
  assert.equal(actual.guide, '先导入本周笔记，或补齐笔记发布日期；有内容后再做观看对比。')
})

test('例13：两个15字标题完整保留，不截断', () => {
  const first = '小学数学易错题型整理与复习方法'
  const second = '孩子计算总出错可以这样查漏补缺'
  const actual = build([600,400], [800], { titles: [first, second] })
  assert.equal(actual.headline, `本周 2 篇：《${first}》观看 600、《${second}》观看 400；总观看比上周多了 25.0%，不评最高或最低`)
  assert.equal(actual.headline.includes('…'), false)
})

test('两篇同观看时按发布时间升序，空标题不出现《》', () => {
  const actual = build([400,400], [600], {
    titles: ['面积易错题', ''],
    overrides: [
      { publish_date: '2026-07-20', publish_time: '10:00' },
      { publish_date: '2026-07-20', publish_time: '09:00' },
    ],
  })
  assert.equal(actual.headline, '本周 2 篇：无标题笔记观看 400、《面积易错题》观看 400；总观看比上周多了 33.3%，不评最高或最低')
  assert.equal(actual.headline.includes('《》'), false)
})

test('只有上周缺观看时，固定本地句配上周缺失提示', () => {
  const actual = build([100,80,60], [50,null])
  assert.equal(actual.rule, 'rule4')
  assert.equal(actual.headline, '本周共 3 篇，平均阅读 80')
  assert.equal(actual.guide, '上周观看量数据不完整，先补齐再比较；本周不判断哪篇偏低或偏高。')
})

test('本周和上周都缺观看时，优先本周缺失提示', () => {
  const actual = build([100,null], [50,null], { titles: ['本周完整笔记', '本周缺观看'] })
  assert.equal(actual.rule, 'rule5a-current-missing')
  assert.equal(actual.headline, '本周共 2 篇，1 篇观看未提供')
  assert.equal(actual.guide, '《本周缺观看》观看量未提供，先补齐再比较；本周不选最高或最低的一篇。')
})

test('本周多篇缺观看时只报缺失篇数', () => {
  const actual = build([100,null,null], [300])
  assert.equal(actual.headline, '本周共 3 篇，2 篇观看未提供')
  assert.equal(actual.guide, '本周有 2 篇观看量未提供，先补齐再比较；不选最高或最低的一篇。')
})

test('两篇只有一篇缺封面点击率时，点实际缺数据的那篇', () => {
  const actual = build([600,400], [800], {
    titles: ['周长易错题', '面积易错题'],
    overrides: [{}, { cover_click_rate: null }],
  })
  assert.equal(actual.guide, '《面积易错题》封面点击率未提供；两篇只列观看事实，不推断标题、封面或正文原因。')
})

test('两篇都缺封面点击率时使用两篇共同提示', () => {
  const actual = build([600,400], [800], { overrides: [{ cover_click_rate: null }, { cover_click_rate: null }] })
  assert.equal(actual.guide, '两篇的封面点击率都未提供；这里只说观看量事实，不推断标题、封面或正文原因。')
})

test('两篇只有一篇材料双缺时，点实际缺材料的那篇', () => {
  const actual = build([600,400], [800], { titles: ['周长易错题', '面积易错题'], overrides: [{}, material('double-missing')] })
  assert.equal(actual.guide, '《面积易错题》缺少有效正文和可靠封面；两篇只列观看事实，不总结内容原因或复用做法。')
})

test('单篇结论只有可靠正文时，不判断封面原因', () => {
  const actual = build([500], [600], { titles: ['错题复盘怎么做'], overrides: [material('body-only')] })
  assert.equal(actual.guide, '《错题复盘怎么做》有可靠正文但缺少可靠封面；不判断封面原因。')
})

test('点名篇只有可靠封面时，不推断正文原因', () => {
  const actual = build([198,285,411,230,449], [1912], { titles: ['小数乘法竖式易错点'], overrides: [material('cover-only')] })
  assert.equal(actual.guide, '《小数乘法竖式易错点》有可靠封面但缺少有效正文；不推断正文原因。')
})

test('下降时最低篇并列则退回，不硬选一篇', () => {
  const actual = build([198,198,411,449], [1500])
  assert.equal(actual.rule, 'fallback')
})

test('上升时最高篇并列则退回，不硬选一篇', () => {
  const actual = build([600,600,100], [1000])
  assert.equal(actual.rule, 'fallback')
})

test('上升时最低篇并列不妨碍唯一最高点命中', () => {
  const actual = build([600,100,100], [600], { titles: ['面积公式一张图'] })
  assert.equal(actual.rule, 'rule2')
  assert.equal(actual.headline.includes('《面积公式一张图》有 600'), true)
})

test('总观看恰好50仍可申请最高点规则', () => {
  const actual = build([30,10,10], [40], { titles: ['面积公式一张图'] })
  assert.equal(actual.rule, 'rule2')
  assert.equal(actual.headline, '观看比上周多了 25.0%，《面积公式一张图》有 30，是本周最高的一篇')
})

test('规则2最高篇缺封面点击率时也触发5B', () => {
  const actual = build([1200,420,380,400], [2000], {
    titles: ['面积公式一张图'],
    overrides: [{ cover_click_rate: null }],
  })
  assert.equal(actual.rule, 'rule2')
  assert.equal(actual.guide, '《面积公式一张图》封面点击率未提供；这里只说观看量事实，不推断标题、封面或正文原因。')
})

test('规则2最高篇材料双缺时也触发5B', () => {
  const actual = build([1200,420,380,400], [2000], {
    titles: ['面积公式一张图'],
    overrides: [material('double-missing')],
  })
  assert.equal(actual.rule, 'rule2')
  assert.equal(actual.guide, '《面积公式一张图》目前只有观看量事实；缺少有效正文和可靠封面，不总结内容原因或复用做法。')
})

test('封面点击率的无效文本也按缺失处理', () => {
  const actual = build([1200,420,380,400], [2000], {
    titles: ['面积公式一张图'],
    overrides: [{ cover_click_rate: 'not-a-number' }],
  })
  assert.equal(actual.rule, 'rule2')
  assert.equal(actual.guide, '《面积公式一张图》封面点击率未提供；这里只说观看量事实，不推断标题、封面或正文原因。')
})

test('时间候选为空字符串时继续读取后面的完整时间', () => {
  const actual = build([400,400], [600], {
    titles: ['较晚笔记', '较早笔记'],
    overrides: [
      { publish_date: '2026-07-20 10:00', publish_time: '' },
      { publish_date: '2026-07-20', publish_time: '09:00' },
    ],
  })
  assert.equal(actual.headline, '本周 2 篇：《较早笔记》观看 400、《较晚笔记》观看 400；总观看比上周多了 33.3%，不评最高或最低')
})

test('Dashboard 接入整句标题，不再按逗号拆字重', () => {
  const dashboard = readFileSync(new URL('../features/dashboard/Dashboard.jsx', import.meta.url), 'utf8')
  const css = readFileSync(new URL('../features/dashboard/DashboardSummary.css', import.meta.url), 'utf8')
  assert.match(dashboard, /buildDashboardHeadline\(contentMetrics, \{/)
  assert.match(dashboard, /<p className="dashboard-lead-headline">\{summaryHeadline\}<\/p>/)
  assert.doesNotMatch(dashboard, /summaryHeadline\.split/)
  assert.doesNotMatch(css, /\.dashboard-lead-headline span/)
})
