import { useId, useRef, useState } from 'react'
import Icon from './Icons.jsx'
import { useDismiss } from './Overlay.jsx'
import { pageWindow } from './pagination.js'
import './ui.css'

/** 账号序号：黑底白字方块。 */
export function NumberBadge({ value }) {
  return <span className="ui-badge-num" aria-hidden="true">{value}</span>
}

/** 涨跌文字：direction 为 up / down / flat。 */
export function Delta({ direction = 'flat', children }) {
  const tone = ['up', 'down'].includes(direction) ? direction : 'flat'
  return <span className={`ui-delta--${tone}`}>{children}</span>
}

/**
 * 一排指标。items: [{ key, label, value, delta?, deltaDirection?, note?, empty? }]。
 * 传了 onSelect 就能点（点哪个，图表切到哪个）。
 */
export function MetricStrip({ items, selectedKey, onSelect, label = '指标' }) {
  return (
    <div className="ui-metrics" role="group" aria-label={label} style={{ '--ui-metric-count': items.length }}>
      {items.map(item => {
        const body = (
          <>
            <span className="ui-metric__label">{item.label}</span>
            <span className={`ui-metric__value${item.empty ? ' ui-metric__value--empty' : ''}`}>{item.empty ? '—' : item.value}</span>
            <span className="ui-metric__note">
              {item.delta && <Delta direction={item.deltaDirection}>{item.delta}</Delta>}
              {item.delta && item.note ? '　' : ''}
              {item.note}
            </span>
          </>
        )
        return onSelect
          ? <button key={item.key} type="button" className="ui-metric ui-metric--clickable" aria-pressed={item.key === selectedKey} onClick={() => onSelect(item.key)}>{body}</button>
          : <div key={item.key} className="ui-metric">{body}</div>
      })}
    </div>
  )
}

/** 状态点：tone 为 good / warn / bad / neutral。 */
export function StatusDot({ tone = 'neutral', children }) {
  const cls = ['good', 'warn', 'bad'].includes(tone) ? ` ui-status--${tone}` : ''
  return <span className={`ui-status${cls}`}>{children}</span>
}

export function Pagination({ page, pageCount, onChange, label = '翻页' }) {
  if (pageCount <= 1) return null
  return (
    <nav className="ui-pager" aria-label={label}>
      <button type="button" disabled={page <= 1} onClick={() => onChange?.(page - 1)}>上一页</button>
      {pageWindow(page, pageCount).map((item, index) => (item === 'gap'
        ? <span key={`gap-${index}`} className="ui-pager__gap" aria-hidden="true">…</span>
        : <button key={item} type="button" aria-current={item === page ? 'page' : undefined} onClick={() => onChange?.(item)}>{item}</button>))}
      <button type="button" disabled={page >= pageCount} onClick={() => onChange?.(page + 1)}>下一页</button>
    </nav>
  )
}

/** 留在页面里的提示条（需要用户处理的事情才用）。tone 为 err / warn / info。 */
export function Banner({ tone = 'info', title, children, actions }) {
  return (
    <div className={`ui-banner ui-banner--${tone}`} role={tone === 'err' ? 'alert' : 'status'}>
      <div className="ui-banner__body">
        {title && <strong className="ui-banner__title">{title}</strong>}
        {children}
      </div>
      {actions && <div className="ui-banner__actions">{actions}</div>}
    </div>
  )
}

/** 进度条。value 为 0–100；不传就是一直在动的“处理中”。 */
export function ProgressBar({ value, label = '进度' }) {
  const known = Number.isFinite(value)
  return (
    <div
      className={`ui-progress${known ? '' : ' ui-progress--indeterminate'}`}
      role="progressbar"
      aria-label={label}
      aria-valuemin={known ? 0 : undefined}
      aria-valuemax={known ? 100 : undefined}
      aria-valuenow={known ? Math.round(value) : undefined}
    >
      <span className="ui-progress__bar" style={known ? { width: `${Math.max(0, Math.min(100, value))}%` } : undefined} />
    </div>
  )
}

export function Skeleton({ width = '100%', height = 12, className = '' }) {
  return <span className={`ui-skeleton ${className}`.trim()} style={{ width, height }} aria-hidden="true" />
}

const EMPTY_ICONS = { noAccount: 'userPlus', noData: 'inbox', noResult: 'searchEmpty', error: 'warning', missing: 'fileMissing' }

/**
 * 没内容 / 出错时的占位。kind 决定图标：noAccount、noData、noResult、error、missing。
 * 一定要告诉用户下一步做什么，所以通常带一个 action。
 */
export function EmptyState({ kind = 'noData', title, description, action, plain = false }) {
  const isError = kind === 'error'
  return (
    <div className={`ui-empty${plain ? ' ui-empty--plain' : ''}${isError ? ' ui-empty--error' : ''}`} role={isError ? 'alert' : undefined}>
      <span className="ui-empty__icon"><Icon name={EMPTY_ICONS[kind] || 'inbox'} strokeWidth={1.6} /></span>
      <p className="ui-empty__title">{title}</p>
      {description && <p className="ui-empty__desc">{description}</p>}
      {action}
    </div>
  )
}

/** 点问号出现的说明。 */
export function HelpPopover({ title, children, label = '查看说明' }) {
  const ref = useRef(null)
  const id = useId()
  const [open, setOpen] = useState(false)
  useDismiss(open, ref, () => setOpen(false))
  return (
    <span ref={ref} className="ui-popover-anchor">
      <button type="button" className="ui-popover-trigger" aria-label={label} aria-expanded={open} aria-controls={open ? id : undefined} onClick={() => setOpen(value => !value)}>?</button>
      {open && (
        <span id={id} className="ui-popover" role="dialog" aria-label={title || label}>
          {title && <strong className="ui-popover__title">{title}</strong>}
          {children}
        </span>
      )}
    </span>
  )
}
