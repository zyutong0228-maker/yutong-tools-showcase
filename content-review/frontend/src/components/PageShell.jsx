/* 统一页面骨架：顶部标题区 + 主工作区 */
export default function PageShell({ title, subtitle, headerRight, children }) {
  return (
    <div className="page-shell">
      <header className="page-header">
        <div>
          <h1 className="page-title">{title}</h1>
          {subtitle && <p className="page-subtitle">{subtitle}</p>}
        </div>
        {headerRight && <div className="page-header-right">{headerRight}</div>}
      </header>
      <div className="page-body">{children}</div>
    </div>
  )
}

/* 右侧详情面板 */
export function RightPanel({ title, onClose, children, docked = false }) {
  return (
    <>
      <div className={`right-panel-backdrop ${docked ? 'docked' : ''}`} onClick={onClose} />
      <aside className={`right-panel ${docked ? 'docked' : ''}`}>
        <div className="right-panel-header">
          <h3>{title}</h3>
          <button className="right-panel-close" onClick={onClose}>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </div>
        <div className="right-panel-body">{children}</div>
      </aside>
    </>
  )
}

/* 抽屉（从右侧滑出） */
export function Drawer({ open, title, onClose, children }) {
  return (
    <>
      {open && <div className="drawer-backdrop" onClick={onClose} />}
      <aside className={`drawer ${open ? 'open' : ''}`}>
        <div className="drawer-header">
          <h3>{title}</h3>
          <button className="drawer-close" onClick={onClose}>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </div>
        <div className="drawer-body">{children}</div>
      </aside>
    </>
  )
}
