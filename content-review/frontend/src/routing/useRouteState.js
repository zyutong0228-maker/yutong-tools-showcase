import { useCallback, useMemo } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { parseRouteSearch, updateRouteSearch } from './routingState.js'

export function useRouteState(routeKey) {
  const location = useLocation()
  const navigate = useNavigate()
  const state = useMemo(() => parseRouteSearch(location.search, routeKey), [location.search, routeKey])
  const update = useCallback((patch, { replace = false, allowDirty = true } = {}) => {
    const search = updateRouteSearch(location.search, patch, routeKey)
    if (search === location.search) return
    navigate({ pathname: location.pathname, search }, { replace, state: allowDirty ? { routeStateUpdate: true } : null })
  }, [location.pathname, location.search, navigate, routeKey])
  return [state, update]
}
