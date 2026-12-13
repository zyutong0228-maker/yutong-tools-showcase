export const DATA_DISPLAY = {
  missing: '暂无数据',
  invalid: '解析失败',
  notImported: '未导入',
  incomplete: '数据不完整',
}

export function hasMetricField(record, field) {
  if (!record || !field || typeof record !== 'object') return true
  return Object.prototype.hasOwnProperty.call(record, field)
}

export function isMissingValue(value) {
  return value === null || value === undefined || (typeof value === 'string' && value.trim() === '')
}

export function isInvalidNumber(value) {
  if (isMissingValue(value)) return false
  if (typeof value === 'number') return Number.isNaN(value) || !Number.isFinite(value)
  const text = String(value).trim()
  if (text.toLowerCase() === 'nan') return true
  return !Number.isFinite(Number(text))
}

export function toMetricNumber(value, options = {}) {
  const { normalizePercent = false } = options
  if (isMissingValue(value) || isInvalidNumber(value)) return null
  const num = Number(value)
  if (!Number.isFinite(num)) return null
  if (normalizePercent && num > 0 && num < 1) return num * 100
  return num
}

export function formatMetricValue(value, options = {}) {
  const {
    record,
    field,
    fallback = DATA_DISPLAY.missing,
    invalidFallback = DATA_DISPLAY.invalid,
    missingFieldFallback = DATA_DISPLAY.notImported,
    decimals = 0,
    suffix = '',
    normalizePercent = false,
    useGrouping = true,
  } = options

  if (record && field && !hasMetricField(record, field)) return missingFieldFallback
  if (isMissingValue(value)) return fallback
  if (isInvalidNumber(value)) return invalidFallback

  const num = toMetricNumber(value, { normalizePercent })
  if (num === null) return invalidFallback
  const formatted = decimals === null
    ? String(num)
    : Number(num).toLocaleString('en-US', {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals,
        useGrouping,
      })
  return `${formatted}${suffix}`
}

export function formatWholeNumber(value, fallback = DATA_DISPLAY.missing, options = {}) {
  return formatMetricValue(value, {
    ...options,
    fallback,
    decimals: 0,
  })
}

export function formatPercentageValue(value, options = {}) {
  const {
    fallback = DATA_DISPLAY.missing,
    decimals = 1,
    normalizePercent = false,
  } = options
  return formatMetricValue(value, {
    ...options,
    fallback,
    decimals,
    normalizePercent,
    suffix: '%',
  })
}

export function getDataCompletenessStatus(record, fields = []) {
  const missingFields = []
  const emptyFields = []
  const invalidFields = []

  for (const field of fields) {
    if (!hasMetricField(record, field)) {
      missingFields.push(field)
      continue
    }
    const value = record?.[field]
    if (isMissingValue(value)) {
      emptyFields.push(field)
    } else if (isInvalidNumber(value)) {
      invalidFields.push(field)
    }
  }

  const complete = missingFields.length === 0 && emptyFields.length === 0 && invalidFields.length === 0
  return {
    complete,
    status: complete ? 'complete' : DATA_DISPLAY.incomplete,
    missingFields,
    emptyFields,
    invalidFields,
  }
}
