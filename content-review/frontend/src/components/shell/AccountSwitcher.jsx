import { Fragment, useEffect, useId, useMemo, useRef, useState } from 'react'
import Icon from '../ui/Icons.jsx'
import { useDismiss } from '../ui/Overlay.jsx'
import { indexForKey } from '../ui/listNavigation.js'
import { findSelectedOption, groupAccountOptions, shouldShowAccountSearch, toAccountOptions } from './accountOptions.js'

/**
 * 侧栏和手机顶栏里的账号切换。
 * 收起时是白底细框，只写账号名；展开的列表里账号前面是黑底白字序号。
 * 7 个账号起才有搜索框，可以搜名字或序号；选中了账号才有“清空当前账号”。
 * 键盘：↑↓ 移动，回车选中（搜索时选最上面那个），Esc 收起。
 */
export default function AccountSwitcher({ accounts, selectedAccount, onChange, onAddAccount }) {
  const listId = useId()
  const rootRef = useRef(null)
  const triggerRef = useRef(null)
  const listRef = useRef(null)
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(-1)
  const options = useMemo(() => toAccountOptions(accounts), [accounts])
  const groups = useMemo(() => groupAccountOptions(options, query), [options, query])
  // 键盘上下移动按分组后的顺序走，所以“最上面那个”就是序号组的第一项
  const visible = useMemo(() => groups.flatMap(group => group.options), [groups])
  const selected = findSelectedOption(options, selectedAccount)
  const showSearch = shouldShowAccountSearch(options.length)

  const close = (focusTrigger = true) => {
    setOpen(false)
    setQuery('')
    setActive(-1)
    if (focusTrigger) triggerRef.current?.focus()
  }
  useDismiss(open, rootRef, reason => close(reason === 'escape'))

  useEffect(() => {
    if (!open || active < 0) return
    listRef.current?.querySelector('[data-active="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [open, active])

  const openMenu = () => {
    setOpen(true)
    setActive(Math.max(0, options.findIndex(option => option === selected)))
  }
  const choose = option => {
    if (!option) return
    onChange?.(option.value)
    close()
  }
  const onKeyDown = event => {
    if (!open) {
      if (['ArrowDown', 'ArrowUp'].includes(event.key)) { event.preventDefault(); openMenu() }
      return
    }
    if (event.key === 'Tab') { close(false); return }
    if (!visible.length) return
    if (event.key === 'Enter') { event.preventDefault(); choose(visible[active]); return }
    const next = indexForKey(visible, active, event.key)
    if (next != null) { event.preventDefault(); setActive(next) }
  }

  return (
    <div ref={rootRef} className="shell-account" onKeyDown={onKeyDown}>
      <button
        ref={triggerRef}
        type="button"
        className="shell-account__trigger"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open && options.length ? listId : undefined}
        onClick={() => (open ? close() : openMenu())}
      >
        {selected ? (
          <span className="shell-account__name">{selected.label}</span>
        ) : (
          <span className="shell-account__name shell-account__name--muted">{options.length ? '选择账号' : '还没有账号'}</span>
        )}
        <Icon name="chevronDown" className="shell-account__chevron" />
      </button>
      {open && (
        <>
          <div className="shell-account__dim" aria-hidden="true" onClick={() => close(false)} />
          <div className="shell-account__menu">
            {options.length === 0 ? (
              <div className="shell-account__empty">
                <b>还没有账号</b>
                <p>先加一个小红书账号，才能导入数据和看复盘。</p>
                <button type="button" className="ui-link" onClick={() => { close(false); onAddAccount?.() }}>去矩阵账号新增 →</button>
              </div>
            ) : (
              <>
                {showSearch && (
                  <div className="ui-menu__search">
                    <input
                      className="ui-input"
                      autoFocus
                      value={query}
                      placeholder="搜索账号名或序号"
                      aria-label="搜索账号名或序号"
                      aria-controls={listId}
                      onChange={event => { setQuery(event.target.value); setActive(0) }}
                    />
                  </div>
                )}
                <div ref={listRef} id={listId} role="listbox" aria-label="账号" className="shell-account__list">
                  {groups.map(group => {
                    const rows = group.options.map(option => {
                      const index = visible.indexOf(option)
                      const isSelected = option === selected
                      return (
                        <div
                          key={option.value}
                          role="option"
                          className="ui-menu__item"
                          aria-selected={isSelected}
                          data-active={index === active}
                          onMouseEnter={() => setActive(index)}
                          onMouseDown={event => event.preventDefault()}
                          onClick={() => choose(option)}
                        >
                          <span className="ui-badge-num">{option.badge}</span>
                          <span className="shell-account__name">{option.label}</span>
                          {isSelected && <Icon name="check" className="ui-menu__check" strokeWidth={2.2} />}
                        </div>
                      )
                    })
                    if (!group.label) return <Fragment key={group.key}>{rows}</Fragment>
                    return (
                      <div key={group.key} role="group" aria-label={group.label} className="shell-account__group">
                        <div className="shell-account__group-label" aria-hidden="true">{group.label}</div>
                        {rows}
                      </div>
                    )
                  })}
                  {!visible.length && <div className="ui-menu__empty">没有找到“{query.trim()}”</div>}
                </div>
                {selected && (
                  <>
                    <div className="ui-menu__sep" />
                    <button type="button" className="ui-menu__item shell-account__clear" onClick={() => { onChange?.(null); close() }}>
                      清空当前账号
                    </button>
                  </>
                )}
              </>
            )}
          </div>
        </>
      )}
    </div>
  )
}
