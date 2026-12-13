export const ASYNC_STATUS = Object.freeze({
  IDLE: 'idle', LOADING: 'loading', SUCCESS: 'success', EMPTY: 'empty', ERROR: 'error', REFRESHING: 'refreshing',
})

export function createAsyncState(data = null) {
  return { status: ASYNC_STATUS.IDLE, data, error: null, requestKey: null, updatedAt: null, isStale: false }
}

function isEmpty(data) {
  if (data == null) return true
  if (Array.isArray(data)) return data.length === 0
  return typeof data === 'object' && Object.keys(data).length === 0
}

export function reduceAsyncState(state, action) {
  if (action.type !== 'start' && action.requestKey !== state.requestKey) return state
  switch (action.type) {
    case 'start': {
      const hasCurrentData = state.requestKey === action.requestKey && state.data != null
      return {
        ...state,
        status: hasCurrentData ? ASYNC_STATUS.REFRESHING : ASYNC_STATUS.LOADING,
        data: hasCurrentData ? state.data : null,
        error: null,
        requestKey: action.requestKey,
        isStale: hasCurrentData,
      }
    }
    case 'success':
      return {
        status: isEmpty(action.data) ? ASYNC_STATUS.EMPTY : ASYNC_STATUS.SUCCESS,
        data: action.data, error: null, requestKey: action.requestKey,
        updatedAt: action.updatedAt || Date.now(), isStale: false,
      }
    case 'failure':
      return { ...state, status: ASYNC_STATUS.ERROR, data: null, error: action.error, isStale: false }
    case 'cancel':
      return { ...state, status: isEmpty(state.data) ? ASYNC_STATUS.EMPTY : ASYNC_STATUS.SUCCESS, error: null, isStale: false }
    default:
      return state
  }
}
