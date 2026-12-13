import { useEffect, useId, useRef } from 'react'
import { createPortal } from 'react-dom'
import Icon from './Icons.jsx'
import './ui.css'

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

/** 点外面或按 Esc 关闭（下拉、菜单、说明浮层共用）。 */
export function useDismiss(open, ref, onDismiss) {
  const latest = useRef(onDismiss)
  useEffect(() => { latest.current = onDismiss }, [onDismiss])
  useEffect(() => {
    if (!open) return undefined
    const onPointer = event => { if (ref.current && !ref.current.contains(event.target)) latest.current?.('outside') }
    const onKey = event => { if (event.key === 'Escape') { event.stopPropagation(); latest.current?.('escape') } }
    // 捕获阶段监听并拦下 Esc：下拉开在弹窗里时，Esc 只收起下拉，不关弹窗
    document.addEventListener('mousedown', onPointer)
    document.addEventListener('keydown', onKey, true)
    return () => {
      document.removeEventListener('mousedown', onPointer)
      document.removeEventListener('keydown', onKey, true)
    }
  }, [open, ref])
}

/**
 * 弹窗和抽屉的共同行为：打开时把焦点放进去、Tab 不跑出去、Esc 关闭、
 * 背后页面不滚动；关掉后焦点回到打开它的那个按钮。busy 时不让关。
 */
export function useModal(open, panelRef, { onClose, busy = false, initialFocusRef } = {}) {
  const closeRef = useRef(onClose)
  const busyRef = useRef(busy)
  useEffect(() => { closeRef.current = onClose; busyRef.current = busy }, [onClose, busy])
  useEffect(() => {
    if (!open) return undefined
    const opener = document.activeElement
    const panel = panelRef.current
    const first = initialFocusRef?.current || panel?.querySelector('[data-autofocus]') || panel?.querySelector(FOCUSABLE) || panel
    first?.focus({ preventScroll: true })
    const onKey = event => {
      if (event.key === 'Escape') {
        event.preventDefault()
        if (!busyRef.current) closeRef.current?.()
        return
      }
      if (event.key !== 'Tab' || !panel) return
      const items = [...panel.querySelectorAll(FOCUSABLE)].filter(item => item.offsetParent !== null || item === document.activeElement)
      if (!items.length) { event.preventDefault(); return }
      const head = items[0]
      const tail = items[items.length - 1]
      if (event.shiftKey && (document.activeElement === head || !panel.contains(document.activeElement))) { event.preventDefault(); tail.focus() }
      else if (!event.shiftKey && document.activeElement === tail) { event.preventDefault(); head.focus() }
    }
    document.addEventListener('keydown', onKey)
    const { overflow, paddingRight } = document.body.style
    const gap = window.innerWidth - document.documentElement.clientWidth
    document.body.style.overflow = 'hidden'
    if (gap > 0) document.body.style.paddingRight = `${gap}px`
    return () => {
      document.removeEventListener('keydown', onKey)
      document.body.style.overflow = overflow
      document.body.style.paddingRight = paddingRight
      if (opener && typeof opener.focus === 'function' && document.contains(opener)) opener.focus({ preventScroll: true })
    }
  }, [open, panelRef, initialFocusRef])
}

function CloseButton({ onClick, disabled }) {
  return (
    <button type="button" className="ui-dialog__close" aria-label="关闭" onClick={onClick} disabled={disabled}>
      <Icon name="close" />
    </button>
  )
}

/** 弹窗。actions 放按钮；facts 是一组“名称-内容”，用来写清这次操作的范围（比如要花钱的确认）。 */
export function Dialog({ open, title, description, facts, children, actions, onClose, busy = false, wide = false, closable = true, initialFocusRef }) {
  const panelRef = useRef(null)
  const titleId = useId()
  useModal(open, panelRef, { onClose, busy, initialFocusRef })
  if (!open) return null
  return createPortal(
    <div className="ui-overlay" onMouseDown={event => { if (event.target === event.currentTarget && !busy) onClose?.() }}>
      <div ref={panelRef} className={`ui-dialog${wide ? ' ui-dialog--wide' : ''}`} role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}>
        {closable && <CloseButton onClick={onClose} disabled={busy} />}
        <h2 id={titleId} className="ui-dialog__title">{title}</h2>
        {description && <p className="ui-dialog__desc">{description}</p>}
        {facts?.length > 0 && (
          <dl className="ui-dialog__facts">
            {facts.map(([term, detail]) => <FactRow key={term} term={term} detail={detail} />)}
          </dl>
        )}
        {children && <div className="ui-dialog__body">{children}</div>}
        {actions && <div className="ui-dialog__actions">{actions}</div>}
      </div>
    </div>,
    document.body,
  )
}

function FactRow({ term, detail }) {
  return <><dt>{term}</dt><dd>{detail}</dd></>
}

/** 侧边抽屉（新增、编辑账号）。 */
export function Drawer({ open, title, children, footer, onClose, busy = false, initialFocusRef }) {
  const panelRef = useRef(null)
  const titleId = useId()
  useModal(open, panelRef, { onClose, busy, initialFocusRef })
  if (!open) return null
  return createPortal(
    <div className="ui-overlay ui-overlay--drawer" onMouseDown={event => { if (event.target === event.currentTarget && !busy) onClose?.() }}>
      <aside ref={panelRef} className="ui-drawer" role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}>
        <CloseButton onClick={onClose} disabled={busy} />
        <h2 id={titleId} className="ui-dialog__title">{title}</h2>
        {children}
        {footer && <div className="ui-drawer__footer">{footer}</div>}
      </aside>
    </div>,
    document.body,
  )
}
