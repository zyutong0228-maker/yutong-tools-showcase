import { createAsyncState, reduceAsyncState } from './asyncState.js'

export function createLatestRequestRunner(onState, { initialState = createAsyncState() } = {}) {
  let state = initialState
  let generation = 0
  let activeController = null
  let disposed = false

  const emit = action => {
    if (disposed) return
    state = reduceAsyncState(state, action)
    onState(state)
  }

  return {
    async run(requestKey, loader) {
      const currentGeneration = ++generation
      activeController?.abort()
      const controller = new AbortController()
      activeController = controller
      emit({ type: 'start', requestKey })
      try {
        const data = await loader({ signal: controller.signal, requestKey })
        if (!disposed && currentGeneration === generation && !controller.signal.aborted) emit({ type: 'success', requestKey, data })
        return data
      } catch (error) {
        const cancelled = error?.name === 'AbortError' || error?.code === 'request_cancelled' || controller.signal.aborted
        if (!disposed && currentGeneration === generation) {
          emit({ type: cancelled ? 'cancel' : 'failure', requestKey, error })
        }
        return undefined
      }
    },
    dispose() {
      disposed = true
      generation += 1
      activeController?.abort()
    },
    getState: () => state,
  }
}
