import { useCallback, useEffect, useRef, useState } from 'react'
import { createAsyncState } from './asyncState.js'
import { createLatestRequestRunner } from './latestRequest.js'

// Request parameters belong in requestKey; revision only signals successful writes.
export function useAsyncResource(requestKey, loader, revision = 0) {
  const [state, setState] = useState(createAsyncState)
  const loaderRef = useRef(loader)
  loaderRef.current = loader
  const runnerRef = useRef(null)

  useEffect(() => {
    const runner = createLatestRequestRunner(setState)
    runnerRef.current = runner
    if (requestKey) runner.run(requestKey, options => loaderRef.current(options))
    return () => runner.dispose()
  }, [requestKey, revision])

  const reload = useCallback(() => {
    if (!requestKey) return Promise.resolve()
    return runnerRef.current?.run(requestKey, options => loaderRef.current({ ...options, force: true }))
  }, [requestKey])

  // Effects run after render: never expose the previous account's data in that gap.
  const visible = requestKey && state.requestKey === requestKey ? state : { ...createAsyncState(), status: requestKey ? 'loading' : 'idle' }
  return { ...visible, reload }
}
