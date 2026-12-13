import test from 'node:test'
import assert from 'node:assert/strict'

import { buildSingleReportMarkdown } from './singleReportExport.js'

const report = {
  conclusion: '结论',
  keyData: { summary: '摘要' },
  topNotes: [{ title: '高阅读', views: 100, likes: 5, saves: 2, engagement: 7, dataAnalysis: '数据', contentAnalysis: '内容', followUp: '动作' }],
  problemNotes: [{ title: '待改进', views: 10, likes: 0, saves: 1, problemAnalysis: '问题', suggestion: '建议', rewrite: '改写' }],
  nextActions: [{ direction: '方向', description: '描述', example: '示例' }],
}

test('single Markdown adapter keeps the established complete report structure', () => {
  const markdown = buildSingleReportMarkdown(report, {
    accountName: '账号', periodLabel: '2026-07-01 至 2026-07-07', versionLabel: '本地周报',
    settings: { includeNotes: true, includeProblemNotes: true, includeDetail: true, includeActions: true },
  })
  assert.match(markdown, /^# 账号 运营周报/)
  assert.match(markdown, /版本：本地周报/)
  assert.match(markdown, /数据判断.*数据/s)
  assert.match(markdown, /问题判断.*问题/s)
  assert.match(markdown, /后续计划.*方向/s)
})

test('single Markdown adapter respects the saved module configuration', () => {
  const markdown = buildSingleReportMarkdown(report, {
    accountName: '账号', periodLabel: '周期', versionLabel: 'AI周报',
    settings: { includeNotes: false, includeProblemNotes: false, includeDetail: false, includeActions: false },
  })
  assert.match(markdown, /版本：AI周报/)
  assert.equal(markdown.includes('TOP 内容复盘'), false)
  assert.equal(markdown.includes('问题内容'), false)
  assert.equal(markdown.includes('后续计划'), false)
})

test('single Markdown adapter renders missing note metrics without null text or fake zero', () => {
  const markdown = buildSingleReportMarkdown({
    ...report,
    topNotes: [{
      ...report.topNotes[0],
      views: null,
      likes: 0,
      saves: undefined,
      engagement: null,
    }],
    problemNotes: [{
      ...report.problemNotes[0],
      views: null,
      likes: 0,
      saves: undefined,
    }],
  }, {
    accountName: '账号',
    periodLabel: '周期',
    settings: {
      includeNotes: true,
      includeProblemNotes: true,
      includeDetail: false,
      includeActions: false,
    },
  })

  assert.match(markdown, /阅读暂无数据 · 赞0 · 藏暂无数据 · 互动率暂无数据/)
  assert.doesNotMatch(markdown, /\bnull\b|\bundefined\b/)
})
