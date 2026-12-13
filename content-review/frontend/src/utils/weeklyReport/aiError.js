function errorText(error) {
  if (!error) return ''
  if (error instanceof Error) return error.message || ''
  if (typeof error === 'object') return error.error || error.message || ''
  return String(error)
}

function errorCode(error) {
  if (!error || typeof error !== 'object') return ''
  return String(error.code || error.errorType || '').toUpperCase()
}

export function createWeeklyAiError(result, fallbackMessage = 'AI 生成失败') {
  const error = new Error(result?.error || fallbackMessage)
  error.code = result?.errorType || result?.code || ''
  error.retryable = Boolean(result?.retryable)
  return error
}

export function sanitizeWeeklyAiError(error) {
  const code = errorCode(error)
  const codeMessages = {
    AI_CONFIG_ERROR: 'AI 服务配置不可用，已保留本地周报',
    AI_AUTH_ERROR: 'AI 服务认证失败，已保留本地周报',
    AI_PERMISSION_ERROR: 'AI 服务权限不可用，已保留本地周报',
    AI_QUOTA_ERROR: 'AI 服务额度不可用，已保留本地周报',
    AI_TIMEOUT: 'AI 请求超时，已保留本地周报',
    REQUEST_TIMEOUT: 'AI 请求超时，已保留本地周报',
    AI_BUSY: 'AI 服务繁忙，已保留本地周报',
    AI_RATE_LIMIT: 'AI 服务请求过于频繁，已保留本地周报',
    AI_MODEL_UNAVAILABLE: '当前 AI 模型不可用，已保留本地周报',
    AI_REQUEST_ERROR: 'AI 请求参数不兼容，已保留本地周报',
    AI_SERVICE_ERROR: 'AI 服务暂时异常，已保留本地周报',
    AI_INVALID_OUTPUT: 'AI 返回格式异常，已保留本地周报',
    AI_EMPTY_OUTPUT: 'AI 返回格式异常，已保留本地周报',
    AI_UNTRUSTED_OUTPUT: 'AI 返回未通过可信度校验，已保留本地周报',
    AI_UNAVAILABLE: 'AI 服务连接失败，已保留本地周报',
    NETWORK_UNAVAILABLE: 'AI 服务连接失败，已保留本地周报',
    AI_INTERNAL_ERROR: 'AI 调用失败，已保留本地周报',
  }
  if (codeMessages[code]) return { message: codeMessages[code], detail: '' }

  const raw = errorText(error).toLowerCase()
  if (raw.includes('quota') || raw.includes('权限失败') || raw.includes('permission denied') || raw.includes('403')) {
    return { message: 'AI 服务权限或额度不可用，请检查账号状态', detail: '' }
  }
  if (raw.includes('429') || raw.includes('rate limit') || raw.includes('too many requests')) {
    return { message: 'AI 服务繁忙，请稍后重试', detail: '' }
  }
  if (raw.includes('配置不可用') || raw.includes('api key 未配置')) {
    return { message: 'AI 服务配置不可用，请检查本地配置', detail: '' }
  }
  if (raw.includes('401') || raw.includes('unauthorized') || raw.includes('invalid api key') || raw.includes('认证失败')) {
    return { message: 'AI 服务鉴权失败，请检查本地配置', detail: '' }
  }
  if (raw.includes('404') || raw.includes('not found')) {
    return { message: 'AI 调用失败：模型暂不可用，请稍后重试', detail: '' }
  }
  if (raw.includes('timeout') || raw.includes('timed out') || raw.includes('请求超时')) {
    return { message: 'AI 调用失败：请求超时，请稍后重试', detail: '' }
  }
  if (raw.includes('network') || raw.includes('connection') || raw.includes('fetch')) {
    return { message: 'AI 调用失败：网络异常，请检查连接', detail: '' }
  }
  if (raw.includes('可信度校验')) {
    return { message: 'AI 返回未通过可信度校验，已保留本地周报', detail: '' }
  }
  if (raw.includes('结构化结果解析') || raw.includes('格式无效') || raw.includes('格式异常')) {
    return { message: 'AI 返回格式异常，已保留本地周报', detail: '' }
  }
  return { message: 'AI 暂不可用，已保留本地周报', detail: '' }
}
