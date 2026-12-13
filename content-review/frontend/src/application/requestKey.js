import { getAuthScope } from '../api.js'

function normalize(value, key = '') {
  if (value === undefined) return '__undefined__'
  if (value === null) return '__null__'
  if (value instanceof Date) return value.toISOString()
  if (Array.isArray(value)) {
    const normalized = value.map(item => normalize(item))
    return key === 'accountIds' ? normalized.sort((a, b) => String(a).localeCompare(String(b))) : normalized
  }
  if (value && typeof value === 'object') {
    return Object.keys(value).sort().reduce((result, childKey) => {
      result[childKey] = normalize(value[childKey], childKey)
      return result
    }, {})
  }
  return value
}

export function createRequestKey(resource, params = {}) {
  const scope = getAuthScope()
  if (scope) params = { ...params, authenticatedUser: scope }
  return `${resource}:${JSON.stringify(normalize(params))}`
}
