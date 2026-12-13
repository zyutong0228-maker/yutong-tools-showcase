import { useCallback, useEffect, useRef, useState } from 'react'
import { cancelGeneration, generationReferenceKey, getGenerationTask, isTaskRunning, listGenerationTasks, submitGeneration } from './generation.js'

export function useGenerationTask(kind, accountIds, noteId = null) {
  const key = generationReferenceKey(kind, accountIds, noteId)
  const current = useRef(key)
  current.current = key
  const [task, setTask] = useState(null)
  const [tasks, setTasks] = useState([])
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const inFlight = useRef(false)
  const accept = useCallback(value => {
    if (current.current !== key || generationReferenceKey(value.kind, value.command.accountIds, value.command.noteId) !== key) return
    setTask(value)
    setTasks(items => [value, ...items.filter(item => item.taskId !== value.taskId)])
    setError('')
    try { localStorage.setItem(key, value.taskId) } catch { /* Server task and URL remain authoritative. */ }
  }, [key])
  const load = useCallback(async id => {
    const value = await getGenerationTask(id)
    accept(value)
    return value
  }, [accept])
  useEffect(() => {
    const controller = new AbortController()
    setTask(null)
    setSubmitting(false)
    setError('')
    setTasks([])
    let id
    try { id = localStorage.getItem(key) } catch { id = null }
    if (id) getGenerationTask(id, controller.signal).then(accept).catch(err => {
      if (!controller.signal.aborted && current.current === key) setError(err.userMessage || err.message)
    })
    listGenerationTasks(controller.signal).then(data => {
      if (current.current === key) setTasks(data.tasks.filter(item => item.kind === kind && generationReferenceKey(kind, item.command.accountIds, item.command.noteId) === key))
    }).catch(() => {})
    return () => controller.abort()
  }, [key, kind, accept])
  const taskId = task?.taskId
  const taskRunning = isTaskRunning(task)
  useEffect(() => {
    if (!taskRunning) return
    const controller = new AbortController()
    let timer
    const poll = async () => {
      try {
        accept(await getGenerationTask(taskId, controller.signal))
      } catch (err) {
        if (!controller.signal.aborted && current.current === key) setError(`连接中断，任务仍可恢复查看：${err.userMessage || err.message}`)
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 1500)
    }
    timer = setTimeout(poll, 1000)
    return () => { controller.abort(); clearTimeout(timer) }
  }, [taskId, taskRunning, accept, key])
  const start = useCallback(async command => {
    if (inFlight.current) return null
    inFlight.current = true
    setSubmitting(true)
    setError('')
    try {
      const value = await submitGeneration(command)
      accept(value)
      return value
    } catch (err) {
      if (current.current === key) setError(`${err.userMessage || err.message}；请先检查已有任务，勿重复发起AI。`)
      throw err
    } finally {
      inFlight.current = false
      if (current.current === key) setSubmitting(false)
    }
  }, [accept, key])
  const cancel = useCallback(async () => {
    if (!task) return
    try { accept(await cancelGeneration(task.taskId)) }
    catch (err) { setError(err.userMessage || err.message); throw err }
  }, [task, accept])
  return { task, tasks, error, start, load, cancel, busy: submitting || isTaskRunning(task) }
}
