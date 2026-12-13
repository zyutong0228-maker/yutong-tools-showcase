import { forwardRef } from 'react'
import Icon from './Icons.jsx'
import './ui.css'

const VARIANTS = ['primary', 'secondary', 'text', 'danger', 'go']

/**
 * 按钮。一块区域最多一个 primary。
 * variant="go" 用于“跳到别的页面”，自带加粗和 →。
 * loading 时按钮不可点，文字换成 loadingText（不传就保留原文字）。
 */
const Button = forwardRef(function Button(
  { variant = 'secondary', size, icon, loading = false, loadingText, disabled, className = '', children, type = 'button', ...rest },
  ref,
) {
  const tone = VARIANTS.includes(variant) ? variant : 'secondary'
  const classes = ['ui-btn', `ui-btn--${tone}`, size === 'sm' ? 'ui-btn--sm' : '', className].filter(Boolean).join(' ')
  return (
    <button
      ref={ref}
      type={type}
      className={classes}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...rest}
    >
      {loading ? <span className="ui-spinner" aria-hidden="true" /> : icon && <Icon name={icon} />}
      {loading && loadingText ? loadingText : children}
      {tone === 'go' && <span className="ui-btn__arrow" aria-hidden="true">→</span>}
    </button>
  )
})

export default Button

export function Spinner({ label = '加载中' }) {
  return <span className="ui-spinner" role="status" aria-label={label} />
}
