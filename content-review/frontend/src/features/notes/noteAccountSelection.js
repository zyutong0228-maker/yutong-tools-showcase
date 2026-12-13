function normalizeNoteAccountIds(ids) {
  return [...new Set((ids || []).map(Number).filter(id => Number.isInteger(id) && id > 0))].sort((a, b) => a - b)
}

export function resolveNoteAccountSelection({ accountId, routeAccountIds = [], accounts }) {
  const availableIds = normalizeNoteAccountIds(accounts.map(account => account.id))
  const validRouteIds = normalizeNoteAccountIds(routeAccountIds).filter(id => availableIds.includes(id))
  const currentId = Number(accountId)
  const hasCurrentAccount = availableIds.includes(currentId)
  if (hasCurrentAccount) return validRouteIds.includes(currentId) ? validRouteIds : [currentId]
  return validRouteIds.length ? validRouteIds : availableIds
}

export function getNoteAccountRouteIds(selectedAccountIds, accountId) {
  const ids = normalizeNoteAccountIds(selectedAccountIds)
  return ids.length === 1 && ids[0] === Number(accountId) ? [] : ids
}
