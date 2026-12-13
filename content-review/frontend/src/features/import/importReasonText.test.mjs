import assert from 'node:assert/strict'
import test from 'node:test'

import { actionReasonText, fieldErrorText } from './importReasonText.js'

test('numeric field errors use the complete Chinese field mapping', () => {
  const cases = {
    impressions: '曝光',
    views: '观看量',
    likes: '点赞',
    comments: '评论',
    saves: '收藏',
    new_followers: '涨粉',
    shares: '分享',
    danmaku: '弹幕',
    private_messages: '私信',
  }
  for (const [field, label] of Object.entries(cases)) {
    assert.equal(fieldErrorText({ reason: `invalid_${field}` }), `${label}：不是有效数字`)
  }
})

test('duration and cover click rate keep their specialized units', () => {
  assert.equal(fieldErrorText({ reason: 'invalid_avg_view_duration' }), '人均观看时长：不是有效时长数字')
  assert.equal(fieldErrorText({ reason: 'invalid_cover_click_rate' }), '封面点击率：不是有效百分比')
})

test('non-numeric field errors have explicit Chinese explanations', () => {
  assert.equal(fieldErrorText({ reason: 'invalid_date' }), '发布日期：日期格式无法识别')
  assert.equal(fieldErrorText({ reason: 'invalid_text_field' }), '文本字段格式有误')
  assert.equal(fieldErrorText({ reason: 'invalid_record' }), '缺少必填字段')
})

test('unknown reasons fall back without dropping information', () => {
  assert.equal(fieldErrorText({ reason: 'invalid_xyz' }), '格式有误')
  assert.equal(fieldErrorText({ reason: '原始中文原因' }), '原始中文原因')
  assert.equal(fieldErrorText({ reason: 'unexpected_code' }), 'unexpected_code')
})

test('legacy field and raw value stay visible with a translated reason', () => {
  assert.equal(
    fieldErrorText({ field: '曝光', raw_value: 'abc', reason: 'invalid_impressions' }),
    '曝光：abc（不是有效数字）',
  )
  assert.equal(
    fieldErrorText({ field: '点赞', raw_value: '', reason: 'invalid_likes' }),
    '点赞：空值（不是有效数字）',
  )
  assert.equal(
    fieldErrorText({ field: '时长', raw_value: null, reason: 'invalid_avg_view_duration' }),
    '时长：空值（不是有效时长数字）',
  )
  assert.equal(
    fieldErrorText({ field: '备注', raw_value: 'x', reason: '原始中文原因' }),
    '备注：x（原始中文原因）',
  )
})

test('action reasons hide errors and preserve review and skip explanations', () => {
  assert.equal(actionReasonText('error', ['invalid_likes']), '')
  assert.equal(actionReasonText('review', ['duplicate_batch_target']), '文件里有重复的同一篇')
  assert.equal(actionReasonText('review', ['identity_or_date_review']), '对不上是哪一篇或日期待确认')
  assert.equal(actionReasonText('skip', ['no_effective_change']), '数据没有变化')
  assert.equal(
    actionReasonText('skip', ['no_effective_change', 'duplicate_batch_target', 'unknown_warning']),
    '数据没有变化；文件里有重复的同一篇；unknown_warning',
  )
})


test('modern mode only translates own dictionary keys', () => {
  assert.equal(fieldErrorText({ reason: 'constructor' }), 'constructor')
  assert.equal(fieldErrorText({ reason: 'toString' }), 'toString')
  assert.equal(fieldErrorText({ reason: 'invalid_constructor' }), '格式有误')
  assert.equal(fieldErrorText({ reason: 'invalid_toString' }), '格式有误')
  assert.equal(fieldErrorText({ reason: 'invalid___proto__' }), '格式有误')
})

test('legacy field and raw value mode also ignores inherited dictionary keys', () => {
  assert.equal(
    fieldErrorText({ field: '曝光', raw_value: 'abc', reason: 'constructor' }),
    '曝光：abc（constructor）',
  )
  assert.equal(
    fieldErrorText({ field: '曝光', raw_value: 'abc', reason: 'toString' }),
    '曝光：abc（toString）',
  )
  assert.equal(
    fieldErrorText({ field: '点赞', raw_value: '', reason: 'invalid_constructor' }),
    '点赞：空值（格式有误）',
  )
  assert.equal(
    fieldErrorText({ field: '点赞', raw_value: '', reason: 'invalid_toString' }),
    '点赞：空值（格式有误）',
  )
})

test('action reasons preserve inherited key names instead of functions', () => {
  assert.equal(
    actionReasonText('review', ['constructor', 'toString', 'no_effective_change']),
    'constructor；toString；数据没有变化',
  )
  assert.equal(actionReasonText('skip', ['invalid_constructor']), 'invalid_constructor')
})
