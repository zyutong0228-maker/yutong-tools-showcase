import test from 'node:test'
import assert from 'node:assert/strict'

import { buildLocalNoteAnalysis } from './singleReportAnalysis.js'

function note(overrides = {}) {
  return {
    id: 1,
    title: '五年级计算总出错怎么办',
    views: 100,
    likes: 5,
    saves: 2,
    comments: 1,
    content: '',
    cover_url: '',
    content_type: '图文',
    ...overrides,
  }
}

test('M0 analysis contains facts, material gap and candidate hypothesis only', () => {
  const result = buildLocalNoteAnalysis(note({ content: '#数学 #五年级' }), { averageViews: 80, isTop: true })
  const text = JSON.stringify(result)
  assert.equal(result.materialEvidence.materialLevel, 'M0')
  assert.match(text, /已证实事实/)
  assert.match(text, /材料不足/)
  assert.match(text, /待验证假设/)
  assert.doesNotMatch(text, /正文围绕|结构清晰|CTA设计有效|封面主体不突出|用户因正文/)
})

test('M1 allows objective body observation and keeps cover visual blocked', () => {
  const result = buildLocalNoteAnalysis(note({ content: '第一段说明计算错误。\n\n第二段给出检查步骤。' }), { averageViews: 80, isTop: true })
  const text = JSON.stringify(result)
  assert.equal(result.materialEvidence.materialLevel, 'M1')
  assert.match(text, /正文观察/)
  assert.match(text, /缺少可靠封面/)
  assert.doesNotMatch(text, /视觉冲击|主体不突出|颜色搭配/)
})

test('M2 confirms body and cover without claiming body image OCR', () => {
  const result = buildLocalNoteAnalysis(
    note({
      content: '【页面描述】\n先记录耗时，再定位卡点。',
      cover_url: 'https://img.example/cover.jpg',
    }),
    {
      averageViews: 80,
      isTop: true,
      sourceEvidence: {
        cover_role: 'cover',
        cover_source: 'official_metadata',
        cover_confirmed: true,
      },
    },
  )
  const text = JSON.stringify(result)
  assert.equal(result.materialEvidence.materialLevel, 'M2')
  assert.match(text, /可靠正文和可靠封面证据已确认/)
  assert.doesNotMatch(text, /正文图片 OCR 证据完整/)
})

test('M3 reports OCR pending and blocks body structure claims', () => {
  const result = buildLocalNoteAnalysis(
    note({ content_type: '长文', content: '【正文图片 OCR】\n图片1：[未执行]', cover_url: '' }),
    { averageViews: 80, isTop: false, sourceEvidence: { body_image_urls: ['https://img.example/body.jpg'] } },
  )
  const text = JSON.stringify(result)
  assert.equal(result.materialEvidence.materialLevel, 'M3')
  assert.match(text, /OCR/)
  assert.doesNotMatch(text, /正文结构清晰|痛点铺垫|CTA有效/)
})

test('M4 exposes complete capabilities without inventing pixel observations', () => {
  const result = buildLocalNoteAnalysis(
    note({
      content_type: '长文',
      content: '【正文图片 OCR】\n图片1：先说明问题。\n图片2：再列出三个步骤。',
      cover_url: 'https://img.example/cover.jpg',
    }),
    {
      averageViews: 80,
      isTop: true,
      sourceEvidence: {
        body_image_urls: ['https://img.example/body-1.jpg', 'https://img.example/body-2.jpg'],
        cover_role: 'cover',
        cover_source: 'official_metadata',
        cover_confirmed: true,
      },
    },
  )
  const text = JSON.stringify(result)
  assert.equal(result.materialEvidence.materialLevel, 'M4')
  assert.equal(result.materialEvidence.allowedCapabilities.jointContentAnalysis, true)
  assert.match(text, /可靠封面材料/)
  assert.doesNotMatch(text, /颜色搭配合理|视觉冲击强|主体突出/)
})
