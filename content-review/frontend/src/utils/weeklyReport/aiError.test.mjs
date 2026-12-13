import test from 'node:test'
import assert from 'node:assert/strict'

import { createWeeklyAiError, sanitizeWeeklyAiError } from './aiError.js'

test('weekly AI errors are classified without returning raw secrets', () => {
  const timeout = sanitizeWeeklyAiError(
    new Error('APITimeoutError Authorization Bearer sk-secret-value'),
  )
  assert.deepEqual(timeout, {
    message: 'AI 调用失败：请求超时，请稍后重试',
    detail: '',
  })
  assert.equal(JSON.stringify(timeout).includes('sk-secret-value'), false)

  assert.equal(
    sanitizeWeeklyAiError(new Error('429 rate limit quota')).message,
    'AI 服务权限或额度不可用，请检查账号状态',
  )
  assert.equal(
    sanitizeWeeklyAiError(new Error('429 rate limit')).message,
    'AI 服务繁忙，请稍后重试',
  )
  assert.equal(
    sanitizeWeeklyAiError(new Error('401 invalid api key')).message,
    'AI 服务鉴权失败，请检查本地配置',
  )
  assert.equal(
    sanitizeWeeklyAiError(new Error('network connection failed')).message,
    'AI 调用失败：网络异常，请检查连接',
  )
  assert.equal(
    sanitizeWeeklyAiError(new Error('AI 输出未通过可信度校验，结果未保存')).message,
    'AI 返回未通过可信度校验，已保留本地周报',
  )
  assert.deepEqual(sanitizeWeeklyAiError(new Error('private database path')), {
    message: 'AI 暂不可用，已保留本地周报',
    detail: '',
  })
})

test('weekly AI structured error codes map to distinct user messages', () => {
  const cases = [
    ['AI_CONFIG_ERROR', 'AI 服务配置不可用，已保留本地周报'],
    ['AI_AUTH_ERROR', 'AI 服务认证失败，已保留本地周报'],
    ['AI_PERMISSION_ERROR', 'AI 服务权限不可用，已保留本地周报'],
    ['AI_QUOTA_ERROR', 'AI 服务额度不可用，已保留本地周报'],
    ['AI_TIMEOUT', 'AI 请求超时，已保留本地周报'],
    ['request_timeout', 'AI 请求超时，已保留本地周报'],
    ['AI_BUSY', 'AI 服务繁忙，已保留本地周报'],
    ['AI_RATE_LIMIT', 'AI 服务请求过于频繁，已保留本地周报'],
    ['AI_REQUEST_ERROR', 'AI 请求参数不兼容，已保留本地周报'],
    ['AI_SERVICE_ERROR', 'AI 服务暂时异常，已保留本地周报'],
    ['AI_INVALID_OUTPUT', 'AI 返回格式异常，已保留本地周报'],
    ['AI_UNTRUSTED_OUTPUT', 'AI 返回未通过可信度校验，已保留本地周报'],
    ['AI_MODEL_UNAVAILABLE', '当前 AI 模型不可用，已保留本地周报'],
    ['network_unavailable', 'AI 服务连接失败，已保留本地周报'],
    ['AI_INTERNAL_ERROR', 'AI 调用失败，已保留本地周报'],
  ]

  for (const [code, message] of cases) {
    const error = createWeeklyAiError({
      success: false,
      error: 'provider detail must stay hidden',
      errorType: code,
    })
    assert.deepEqual(sanitizeWeeklyAiError(error), { message, detail: '' })
  }
})
