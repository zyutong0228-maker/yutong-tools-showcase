import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { dropExpired, normalizeToast, pushToast, removeToast } from './toastQueue.js'
import './ui.css'

const ToastContext = createContext(null)

/**
 * 轻提示：出现在页面顶部，3 秒后自己消失。
 * 用法：const toast = useToast(); toast('已复制到剪贴板'); toast({ message: '保存失败，请重试', tone: 'err', action: { label: '重试', onClick } })
 */
export function ToastProvider({ children }) {
  const [queue, setQueue] = useState([])
  const nextId = useRef(1)
  const show = useCallback(input => {
    const toast = normalizeToast(input, nextId.current, Date.now())
    nextId.current += 1
    if (toast.message) setQueue(current => pushToast(current, toast))
    return toast.id
  }, [])
  const dismiss = useCallback(id => setQueue(current => removeToast(current, id)), [])

  useEffect(() => {
    if (!queue.length) return undefined
    const soonest = Math.min(...queue.map(item => item.expiresAt))
    const timer = setTimeout(() => setQueue(current => dropExpired(current, Date.now())), Math.max(0, soonest - Date.now()) + 20)
    return () => clearTimeout(timer)
  }, [queue])

  const api = useMemo(() => Object.assign(input => show(input), { show, dismiss }), [show, dismiss])
  return (
    <ToastContext.Provider value={api}>
      {children}
      {typeof document !== 'undefined' && createPortal(
        <div className="ui-toasts" role="status" aria-live="polite">
          {queue.map(item => (
            <div key={item.id} className={`ui-toast ui-toast--${item.tone}`} role={item.tone === 'err' ? 'alert' : undefined}>
              {item.message}
              {item.action && (
                <button type="button" className="ui-toast__action" onClick={() => { dismiss(item.id); item.action.onClick?.() }}>
                  {item.action.label}
                </button>
              )}
            </div>
          ))}
        </div>,
        document.body,
      )}
    </ToastContext.Provider>
  )
}

export function useToast() {
  const api = useContext(ToastContext)
  if (!api) throw new Error('useToast 需要放在 ToastProvider 里面使用')
  return api
}
