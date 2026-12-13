import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { NumberBadge, TextInput } from '../../components/ui/index.js'
import { groupAccountOptions, shouldShowAccountSearch, toAccountOptions } from '../../components/shell/accountOptions.js'

const COMPARE_LIMIT = 10

export default function TrendAccountPicker({ accounts, currentAccountId, selectedIds, onChange, open, onOpenChange }) {
  const triggerRef = useRef(null)
  const panelRef = useRef(null)
  const positionRef = useRef(null)
  const [position, setPosition] = useState(null)
  const [query, setQuery] = useState('')
  const panelId = useId()

  const toggle = () => {
    if (open) { onOpenChange(false); return }
    setQuery('')
    positionRef.current = null
    setPosition(null)
    onOpenChange(true)
  }

  const updatePosition = useCallback(() => {
    if (!panelRef.current || !triggerRef.current) return
    const anchor = triggerRef.current.getBoundingClientRect()
    const panel = panelRef.current.getBoundingClientRect()
    const width = document.documentElement.clientWidth
    const height = window.innerHeight
    const preferredTop = anchor.bottom + 8
    const top = preferredTop + panel.height <= height - 12 ? preferredTop
      : anchor.top - panel.height - 8 >= 12 ? anchor.top - panel.height - 8
        : Math.max(12, height - panel.height - 12)
    const left = Math.max(12, Math.min(anchor.right - panel.width, width - panel.width - 12))
    const previous = positionRef.current
    if (previous && Math.abs(previous.left - left) < 0.5 && Math.abs(previous.top - top) < 0.5) return
    positionRef.current = { left, top }
    setPosition(positionRef.current)
  }, [])

  useLayoutEffect(() => {
    if (open) updatePosition()
  }, [open, selectedIds, accounts.length, query, updatePosition])

  const positioned = position !== null
  useEffect(() => {
    if (open && positioned) panelRef.current?.querySelector('input:not(:disabled)')?.focus({ preventScroll: true })
  }, [open, positioned])

  useEffect(() => {
    if (!open) return
    const inside = target => panelRef.current?.contains(target) || triggerRef.current?.contains(target)
    const outside = event => { if (!inside(event.target)) onOpenChange(false) }
    const keydown = event => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      onOpenChange(false)
      triggerRef.current?.focus({ preventScroll: true })
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', keydown)
    document.addEventListener('scroll', updatePosition, true)
    window.addEventListener('resize', updatePosition)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('keydown', keydown)
      document.removeEventListener('scroll', updatePosition, true)
      window.removeEventListener('resize', updatePosition)
    }
  }, [open, onOpenChange, updatePosition])

  const options = toAccountOptions(accounts)
  const groups = groupAccountOptions(options, query)
  return <>
    <button ref={triggerRef} type="button" className={`ui-chip trend-account-add${open ? ' is-open' : ''}`} title={`已选 ${selectedIds.length}/${COMPARE_LIMIT} 个账号`} aria-expanded={open} aria-haspopup="dialog" aria-controls={panelId} onClick={toggle}>
      对比账号 ▾
    </button>
    {open && createPortal(<div className="dashboard-live trend-account-picker-layer">
      <section ref={panelRef} id={panelId} className="trend-account-picker" role="dialog" aria-label="对比账号" style={position ? { left: position.left, top: position.top } : { visibility: 'hidden' }}>
        <header className="trend-account-picker-head"><strong>对比账号</strong><span>{selectedIds.length}/{COMPARE_LIMIT}</span><button type="button" aria-label="清空对比" disabled={selectedIds.length <= 1} onClick={() => { onChange([currentAccountId]); onOpenChange(false); triggerRef.current?.focus({ preventScroll: true }) }}>清空</button></header>
        {shouldShowAccountSearch(accounts.length) && <div className="trend-account-picker-search"><TextInput type="search" value={query} placeholder="搜索账号名或序号" aria-label="搜索账号名或序号" onChange={event => setQuery(event.target.value)} /></div>}
        <div className="trend-account-picker-list" role="group" aria-label="选择对比账号">
          {groups.map(group => <div key={group.key}>
            {group.label && <div className="trend-account-picker-group">{group.label}</div>}
            {group.options.map(option => {
              const current = option.value === currentAccountId
              const selected = selectedIds.includes(option.value)
              const limited = !selected && selectedIds.length >= COMPARE_LIMIT
              return <label key={option.value} className={`trend-account-picker-row${selected ? ' is-selected' : ''}${current ? ' is-current' : ''}${limited ? ' is-limited' : ''}`} title={limited ? `最多对比${COMPARE_LIMIT}个账号` : option.label}>
                <input type="checkbox" checked={selected} disabled={current || limited} aria-label={`${option.label}${current ? '（当前）' : ''}`} onChange={event => {
                  if (current) return
                  if (event.target.checked) { if (selectedIds.length < COMPARE_LIMIT) onChange([...selectedIds, option.value]) }
                  else onChange(selectedIds.filter(id => id !== option.value))
                }} />
                <NumberBadge value={option.badge} />
                <span className="trend-account-picker-name">{option.label}</span>
                {current && <span className="trend-account-picker-current">当前</span>}
              </label>
            })}
          </div>)}
          {!groups.length && <div className="trend-account-picker-empty">没有找到“{query.trim()}”</div>}
        </div>
      </section>
    </div>, document.body)}
  </>
}
