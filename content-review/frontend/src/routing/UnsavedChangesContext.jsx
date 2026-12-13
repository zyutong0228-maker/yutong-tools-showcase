import { createContext, createElement, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { useBeforeUnload, useBlocker } from 'react-router-dom'
import { shouldBlockNavigation } from './routingState.js'

const UnsavedChangesContext = createContext(null)
const LEAVE_MESSAGE = '当前有未保存内容，离开后将丢失。是否继续？'

function NavigationGuard({ isDirty }) {
  const blocker = useBlocker(({ currentLocation, nextLocation }) => (
    shouldBlockNavigation(isDirty, currentLocation, nextLocation)
  ))

  useBeforeUnload(useCallback((event) => {
    if (!isDirty) return
    event.preventDefault()
    event.returnValue = ''
  }, [isDirty]))

  useEffect(() => {
    if (blocker.state !== 'blocked') return
    if (window.confirm(LEAVE_MESSAGE)) blocker.proceed()
    else blocker.reset()
  }, [blocker])

  return null
}

export function UnsavedChangesProvider({ children }) {
  const [dirtySources, setDirtySources] = useState({})
  const setDirty = useCallback((source, dirty) => {
    setDirtySources(current => {
      if (Boolean(current[source]) === Boolean(dirty)) return current
      const next = { ...current }
      if (dirty) next[source] = true
      else delete next[source]
      return next
    })
  }, [])
  const isDirty = Object.keys(dirtySources).length > 0
  const value = useMemo(() => ({ isDirty, setDirty }), [isDirty, setDirty])

  return createElement(
    UnsavedChangesContext.Provider,
    { value },
    createElement(NavigationGuard, { isDirty }),
    children,
  )
}

export function useUnsavedChanges(source, dirty) {
  const context = useContext(UnsavedChangesContext)
  const setDirty = context?.setDirty
  useEffect(() => {
    setDirty?.(source, dirty)
    return () => setDirty?.(source, false)
  }, [setDirty, source, dirty])
}
