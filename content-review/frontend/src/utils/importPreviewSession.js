const DISCARD_PREVIEW_PATTERN = /预览(?:不存在|已过期|已确认|已失效|类型|与当前账号|内容已变化|数据校验失败)|服务已重启|当前账号不可用/

export function shouldDiscardImportPreview(detail) {
  return DISCARD_PREVIEW_PATTERN.test(String(detail || ''))
}

export function importPreviewErrorMessage(detail) {
  const text = String(detail || '')
  if (/使用当前预览重试/.test(text)) return '导入暂未完成，请使用当前预览重试'
  if (/服务已重启/.test(text)) return '服务已重启，旧预览已失效，请重新进行预览'
  if (/已过期/.test(text)) return '预览已过期，请重新进行预览'
  if (/已确认|已消费/.test(text)) return '该预览已经确认，无法重复导入，请重新进行预览'
  if (/类型|导入方式/.test(text)) return '预览类型与当前导入方式不匹配，请重新进行预览'
  if (/当前账号|账号不匹配/.test(text)) return '预览与当前账号不匹配，请重新进行预览'
  if (/不存在|已失效/.test(text)) return '预览已失效，请重新进行预览'
  if (/内容已变化|内容校验|数据校验/.test(text)) return '预览内容已变化，请重新进行预览'
  return '导入未完成，请重新进行预览'
}
