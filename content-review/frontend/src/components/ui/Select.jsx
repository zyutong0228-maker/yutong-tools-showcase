import { useId, useMemo, useRef, useState } from 'react'
import Icon from './Icons.jsx'
import { useDismiss } from './Overlay.jsx'
import { filterByQuery, indexForKey } from './listNavigation.js'
import './ui.css'

/**
 * 自己画的下拉选择（替代浏览器原生 select）。
 * options: [{ value, label, badge?, disabled? }]；searchable 打开后顶部有搜索框。
 * 键盘：↑↓ 移动，回车选中，Esc 收起。
 */
export function Select({ options, value, onChange, placeholder = '请选择', searchable = false, searchPlaceholder = '搜索', disabled = false, id, footer, ...rest }) {
  const listId = useId()
  const rootRef = useRef(null)
  const triggerRef = useRef(null)
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(-1)
  const visible = useMemo(() => filterByQuery(options, query), [options, query])
  const selected = options.find(option => option.value === value)

  const close = (focusTrigger = true) => {
    setOpen(false)
    setQuery('')
    setActive(-1)
    if (focusTrigger) triggerRef.current?.focus()
  }
  useDismiss(open, rootRef, reason => close(reason === 'escape'))

  const openList = () => {
    if (disabled) return
    setOpen(true)
    setActive(Math.max(0, options.findIndex(option => option.value === value)))
  }
  const choose = option => {
    if (!option || option.disabled) return
    onChange?.(option.value)
    close()
  }
  const onKeyDown = event => {
    if (!open) {
      if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(event.key)) { event.preventDefault(); openList() }
      return
    }
    if (event.key === 'Enter') { event.preventDefault(); choose(visible[active]); return }
    if (event.key === 'Tab') { close(false); return }
    const next = indexForKey(visible, active, event.key)
    if (next != null) { event.preventDefault(); setActive(next) }
  }

  return (
    <div ref={rootRef} className="ui-select" onKeyDown={onKeyDown}>
      <button
        ref={triggerRef}
        id={id}
        type="button"
        className="ui-select__trigger"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        disabled={disabled}
        onClick={() => (open ? close() : openList())}
        {...rest}
      >
        <span className="ui-select__value">
          {selected ? <>{selected.badge != null && <span className="ui-badge-num">{selected.badge}</span>}{selected.label}</> : <span className="ui-select__placeholder">{placeholder}</span>}
        </span>
        <Icon name="chevronDown" className="ui-select__chevron" />
      </button>
      {open && (
        <div className="ui-menu">
          {searchable && (
            <div className="ui-menu__search">
              <input
                className="ui-input"
                autoFocus
                value={query}
                placeholder={searchPlaceholder}
                aria-label={searchPlaceholder}
                aria-controls={listId}
                onChange={event => { setQuery(event.target.value); setActive(0) }}
              />
            </div>
          )}
          <div id={listId} role="listbox">
            {visible.map((option, index) => (
              <div
                key={option.value}
                role="option"
                className="ui-menu__item"
                aria-selected={option.value === value}
                aria-disabled={option.disabled || undefined}
                data-active={index === active}
                onMouseEnter={() => setActive(index)}
                onMouseDown={event => event.preventDefault()}
                onClick={() => choose(option)}
              >
                {option.badge != null && <span className="ui-badge-num">{option.badge}</span>}
                {option.label}
                {option.value === value && <Icon name="check" className="ui-menu__check" strokeWidth={2.2} />}
              </div>
            ))}
            {!visible.length && <div className="ui-menu__empty">没有找到“{query.trim()}”</div>}
          </div>
          {footer && <><div className="ui-menu__sep" />{footer}</>}
        </div>
      )}
    </div>
  )
}

/**
 * “···”更多操作菜单。items: [{ key, label, onSelect, danger?, disabled? } | { separator: true }]。
 */
export function MoreMenu({ items, label = '更多操作', size = 'sm' }) {
  const rootRef = useRef(null)
  const triggerRef = useRef(null)
  const menuId = useId()
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)
  const actions = items.filter(item => !item.separator)
  const close = (focusTrigger = true) => { setOpen(false); setActive(-1); if (focusTrigger) triggerRef.current?.focus() }
  useDismiss(open, rootRef, reason => close(reason === 'escape'))
  const run = item => { if (!item || item.disabled) return; close(); item.onSelect?.() }
  const onKeyDown = event => {
    if (!open) {
      if (['ArrowDown', 'Enter', ' '].includes(event.key)) { event.preventDefault(); setOpen(true); setActive(indexForKey(actions, -1, 'ArrowDown')) }
      return
    }
    if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); run(actions[active]); return }
    if (event.key === 'Tab') { close(false); return }
    const next = indexForKey(actions, active, event.key)
    if (next != null) { event.preventDefault(); setActive(next) }
  }
  let actionIndex = -1
  return (
    <div ref={rootRef} className="ui-more" onKeyDown={onKeyDown}>
      <button
        ref={triggerRef}
        type="button"
        className={`ui-btn ui-btn--secondary${size === 'sm' ? ' ui-btn--sm' : ''}`}
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => (open ? close() : setOpen(true))}
      >
        <Icon name="more" strokeWidth={2.4} />
      </button>
      {open && (
        <div id={menuId} className="ui-menu ui-menu--right" role="menu" aria-label={label}>
          {items.map((item, index) => {
            if (item.separator) return <div key={`sep-${index}`} className="ui-menu__sep" role="separator" />
            actionIndex += 1
            const position = actionIndex
            return (
              <button
                key={item.key || item.label}
                type="button"
                role="menuitem"
                className={`ui-menu__item${item.danger ? ' ui-menu__item--danger' : ''}`}
                aria-disabled={item.disabled || undefined}
                data-active={position === active}
                tabIndex={-1}
                onMouseEnter={() => setActive(position)}
                onClick={() => run(item)}
              >
                {item.label}
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}
