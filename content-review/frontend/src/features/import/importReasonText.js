const FIELD_LABELS = {
  impressions: '曝光',
  views: '观看量',
  likes: '点赞',
  comments: '评论',
  saves: '收藏',
  new_followers: '涨粉',
  shares: '分享',
  avg_view_duration: '人均观看时长',
  danmaku: '弹幕',
  private_messages: '私信',
  cover_click_rate: '封面点击率',
}

const DIRECT_REASON_TEXT = {
  invalid_date: '发布日期：日期格式无法识别',
  invalid_text_field: '文本字段格式有误',
  invalid_record: '缺少必填字段',
}

const SPECIAL_REASON_TEXT = {
  avg_view_duration: '不是有效时长数字',
  cover_click_rate: '不是有效百分比',
}

function reasonText(reason) {
  if (Object.hasOwn(DIRECT_REASON_TEXT, reason)) return DIRECT_REASON_TEXT[reason].split('：').at(-1)
  const field = reason.startsWith('invalid_') ? reason.slice('invalid_'.length) : ''
  if (Object.hasOwn(SPECIAL_REASON_TEXT, field)) return SPECIAL_REASON_TEXT[field]
  if (Object.hasOwn(FIELD_LABELS, field)) return '不是有效数字'
  if (reason.startsWith('invalid_')) return '格式有误'
  return reason
}

export function fieldErrorText(error) {
  if (typeof error === 'string') return error
  const reason = String(error?.reason ?? '')
  if (error?.field) {
    const rawValue = String(error.raw_value ?? '') || '空值'
    return `${error.field}：${rawValue}（${reasonText(reason)}）`
  }
  if (Object.hasOwn(DIRECT_REASON_TEXT, reason)) return DIRECT_REASON_TEXT[reason]
  if (reason.startsWith('invalid_')) {
    const field = reason.slice('invalid_'.length)
    if (Object.hasOwn(FIELD_LABELS, field)) return `${FIELD_LABELS[field]}：${reasonText(reason)}`
    return '格式有误'
  }
  return reason
}

const ACTION_REASON_TEXT = {
  duplicate_batch_target: '文件里有重复的同一篇',
  identity_or_date_review: '对不上是哪一篇或日期待确认',
  no_effective_change: '数据没有变化',
}

export function actionReasonText(action, warnings = []) {
  if (action === 'error') return ''
  return warnings.map(warning => Object.hasOwn(ACTION_REASON_TEXT, warning) ? ACTION_REASON_TEXT[warning] : warning).join('；')
}
