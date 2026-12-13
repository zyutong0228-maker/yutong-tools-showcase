import test from 'node:test'
import assert from 'node:assert/strict'

import { buildMaterialGatedDiagnosis, gateDiagnosisByMaterial } from './analysisMaterialGate.js'

const base = { title: '五年级计算总出错', views: 100, likes: 5, saves: 2, comments: 1, content: '', cover_url: '' }

test('single note local diagnosis follows M0 M1 M2 M3 M4 capabilities', () => {
  const m0 = buildMaterialGatedDiagnosis({ ...base, content: '#数学' }, {})
  assert.equal(m0.materialEvidence.materialLevel, 'M0')
  assert.equal(m0.dimensions.find(item => item.key === 'structure').grade, '待补')
  assert.equal(m0.dimensions.find(item => item.key === 'cover').grade, '待补')
  assert.equal(m0.overall.grade, '待验证')

  const m1 = buildMaterialGatedDiagnosis({ ...base, content: '第一段说明问题。\n\n第二段列出步骤。' }, {})
  assert.equal(m1.materialEvidence.materialLevel, 'M1')
  assert.match(JSON.stringify(m1.dimensions.find(item => item.key === 'structure')), /已读取可靠正文/)
  assert.equal(m1.dimensions.find(item => item.key === 'cover').grade, '待补')

  const m2 = buildMaterialGatedDiagnosis(
    { ...base, content: '第一段说明问题。', cover_url: 'https://img.example/cover.jpg' },
    {},
    { sourceEvidence: { cover_role: 'cover', cover_source: 'official_metadata', cover_confirmed: true } },
  )
  assert.equal(m2.materialEvidence.materialLevel, 'M2')
  assert.equal(m2.dimensions.find(item => item.key === 'cover').grade, '待验证')

  const m3 = buildMaterialGatedDiagnosis(
    { ...base, content_type: '长文', content: '【正文图片 OCR】\n图片1：[未执行]' },
    {},
    { sourceEvidence: { body_image_urls: ['https://img.example/body.jpg'] } },
  )
  assert.equal(m3.materialEvidence.materialLevel, 'M3')
  assert.match(JSON.stringify(m3), /OCR/)

  const m4 = buildMaterialGatedDiagnosis(
    { ...base, content_type: '长文', content: '【正文图片 OCR】\n图片1：正文内容完整。', cover_url: 'https://img.example/cover.jpg' },
    {},
    { sourceEvidence: { body_image_urls: ['https://img.example/body.jpg'], cover_role: 'cover', cover_source: 'official_metadata', cover_confirmed: true } },
  )
  assert.equal(m4.materialEvidence.materialLevel, 'M4')
  assert.equal(m4.materialEvidence.allowedCapabilities.jointContentAnalysis, true)
  assert.ok(m4.dimensions.every(item => ['待验证', '待补'].includes(item.grade)))
})

test('frontend merge gate removes fake AI overreach', () => {
  const local = buildMaterialGatedDiagnosis({ ...base, content: '#数学', cover_url: 'https://img.example/candidate.jpg' }, {})
  const fake = {
    diagnosis_mode: '完整诊断',
    overall: { grade: 'C', label: '待复盘', summary: '正文承接差，封面主体不突出' },
    dimensions: [
      { key: 'topic', label: '选题', grade: 'B', data_points: ['阅读 100'], content_points: ['正文围绕痛点'], action_points: ['继续测试'], examples: [] },
      { key: 'title', label: '标题', grade: 'B', data_points: ['标题 9 字'], content_points: ['标题文本'], action_points: ['继续测试'], examples: [] },
      { key: 'cover', label: '封面', grade: 'C', data_points: ['点击低'], content_points: ['颜色不好'], action_points: ['改排版'], examples: [] },
      { key: 'structure', label: '正文结构', grade: 'C', data_points: ['结构松散'], content_points: ['CTA无效'], action_points: ['改开头'], examples: [] },
    ],
  }
  const cleaned = gateDiagnosisByMaterial(fake, local.materialEvidence)
  const text = JSON.stringify(cleaned)
  assert.doesNotMatch(text, /正文承接差|主体不突出|结构松散|CTA无效/)
  assert.equal(cleaned.dimensions.find(item => item.key === 'structure').grade, '待补')
  assert.equal(cleaned.dimensions.find(item => item.key === 'cover').grade, '待补')
  assert.equal(cleaned.diagnosis_mode, '完整诊断')
})

test('frontend gate preserves missing allowed fields without template refill', () => {
  const local = buildMaterialGatedDiagnosis(
    { ...base, content: '可靠正文。' },
    {},
  )
  const sparse = {
    diagnosis_mode: '参考诊断',
    overall: { grade: '待验证', label: '参考诊断', summary: '' },
    dimensions: [
      {
        key: 'topic',
        label: '选题',
        grade: '待验证',
        data_points: [],
        content_points: [],
        action_points: [],
        examples: [],
      },
    ],
  }

  const cleaned = gateDiagnosisByMaterial(sparse, local.materialEvidence)

  assert.equal(cleaned.diagnosis_mode, '参考诊断')
  assert.deepEqual(cleaned.dimensions[0].data_points, [])
  assert.deepEqual(cleaned.dimensions[0].content_points, [])
  assert.deepEqual(cleaned.dimensions[0].action_points, [])
  assert.deepEqual(cleaned.dimensions[0].examples, [])
})
