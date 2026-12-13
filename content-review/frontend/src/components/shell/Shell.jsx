import { useRef } from 'react'
import Icon from '../ui/Icons.jsx'
import { useModal } from '../ui/Overlay.jsx'

// 导航项的 key 对应的图标
const NAV_ICON = {
  dashboard: 'dashboard',
  matrixOverview: 'overview',
  notes: 'notes',
  import: 'importData',
  accounts: 'accounts',
  weekly: 'weekly',
  analysis: 'analysis',
}

export function Brand() {
  return (
    <div className="shell-brand">
      <span className="shell-brand__mark" aria-hidden="true"><i /></span>
      复盘神器
    </div>
  )
}

/** 页面导航。当前页用灰底标出来（用户 2026-11-10 定，不用蓝色）。 */
export function ShellNav({ items, activeKey, onNavigate, id }) {
  return (
    <nav className="shell-nav" id={id} aria-label="页面导航">
      {items.map(item => {
        const isActive = item.key === activeKey
        return (
          <button
            key={item.key}
            type="button"
            className="shell-nav__item"
            aria-current={isActive ? 'page' : undefined}
            onClick={() => onNavigate(item.key)}
          >
            <Icon name={NAV_ICON[item.key] || 'dashboard'} />
            {item.label}
          </button>
        )
      })}
    </nav>
  )
}

/** 侧栏底部：空间设置、退出。 */
export function ShellFooter({ onSpaceSettings, onLogout }) {
  return (
    <div className="shell-foot">
      {onSpaceSettings && <button type="button" className="shell-foot__item" onClick={onSpaceSettings}>空间设置</button>}
      <button type="button" className="shell-foot__item" onClick={onLogout}>退出</button>
    </div>
  )
}

/** 手机顶栏：菜单按钮 + 账号切换。只在 900px 以下显示。 */
export function MobileTopBar({ menuOpen, onOpenMenu, drawerId, children }) {
  return (
    <header className="shell-topbar">
      <button
        type="button"
        className="shell-icon-btn"
        aria-label="打开菜单"
        aria-expanded={menuOpen}
        aria-controls={drawerId}
        onClick={onOpenMenu}
      >
        <Icon name="menu" />
      </button>
      {children}
    </header>
  )
}

/**
 * 手机菜单：从左边滑出。打开时焦点进去、Tab 不跑出去、Esc 关、背后不滚动，
 * 关掉后焦点回到菜单按钮（沿用 B1 弹窗的行为）。
 */
export function NavDrawer({ open, onClose, id, children }) {
  const panelRef = useRef(null)
  useModal(open, panelRef, { onClose })
  return (
    <div className="shell-drawer" data-open={open} inert={!open}>
      <div className="shell-drawer__scrim" aria-hidden="true" onClick={onClose} />
      <aside ref={panelRef} id={id} className="shell-drawer__panel" role="dialog" aria-modal="true" aria-label="菜单" tabIndex={-1}>
        <div className="shell-drawer__head">
          <Brand />
          <button type="button" className="shell-icon-btn" aria-label="关闭菜单" onClick={onClose}>
            <Icon name="close" />
          </button>
        </div>
        {children}
      </aside>
    </div>
  )
}

/** 整屏状态：连接后端、加载账号、出错。 */
export function ShellScreen({ children }) {
  return <div className="shell-screen">{children}</div>
}
