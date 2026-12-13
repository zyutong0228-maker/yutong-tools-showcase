import { useId, useRef } from 'react'
import { indexForKey } from './listNavigation.js'
import './ui.css'

function focusAt(container, selector, index) {
  container?.querySelectorAll(selector)[index]?.focus()
}

/** 单选切换（近 7 天 / 近 14 天…）。左右方向键切换，像单选框一样只有选中项能用 Tab 进入。 */
export function SegmentedControl({ options, value, onChange, label, className = '' }) {
  const ref = useRef(null)
  const current = Math.max(0, options.findIndex(option => option.value === value))
  const onKeyDown = event => {
    const next = indexForKey(options, current, event.key, { horizontal: true })
    if (next == null || next < 0) return
    event.preventDefault()
    onChange?.(options[next].value)
    focusAt(ref.current, '.ui-seg__item', next)
  }
  return (
    <div ref={ref} className={`ui-seg ${className}`.trim()} role="radiogroup" aria-label={label} onKeyDown={onKeyDown}>
      {options.map((option, index) => (
        <button
          key={option.value}
          type="button"
          role="radio"
          className="ui-seg__item"
          aria-checked={index === current}
          tabIndex={index === current ? 0 : -1}
          disabled={option.disabled}
          onClick={() => onChange?.(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}

/** 可以多选的小框（图表上同时看观看和点击率）。 */
export function ChipToggleGroup({ options, values = [], onChange, label, minSelected = 0 }) {
  const toggle = optionValue => {
    const on = values.includes(optionValue)
    if (on && values.length <= minSelected) return
    onChange?.(on ? values.filter(item => item !== optionValue) : [...values, optionValue])
  }
  return (
    <div className="ui-chips" role="group" aria-label={label}>
      {options.map(option => (
        <button
          key={option.value}
          type="button"
          className="ui-chip"
          aria-pressed={values.includes(option.value)}
          disabled={option.disabled}
          onClick={() => toggle(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}

/** 页签。只负责切换按钮；内容区用返回的 id 关联：<div role="tabpanel" id={panelId(value)} aria-labelledby={tabId(value)}>。 */
export function Tabs({ tabs, value, onChange, label, idPrefix }) {
  const autoId = useId()
  const prefix = idPrefix || autoId
  const ref = useRef(null)
  const current = Math.max(0, tabs.findIndex(tab => tab.value === value))
  const onKeyDown = event => {
    const next = indexForKey(tabs, current, event.key, { horizontal: true })
    if (next == null || next < 0) return
    event.preventDefault()
    onChange?.(tabs[next].value)
    focusAt(ref.current, '.ui-tabs__tab', next)
  }
  return (
    <div ref={ref} className="ui-tabs" role="tablist" aria-label={label} onKeyDown={onKeyDown}>
      {tabs.map((tab, index) => (
        <button
          key={tab.value}
          type="button"
          role="tab"
          id={`${prefix}-tab-${tab.value}`}
          aria-controls={`${prefix}-panel-${tab.value}`}
          aria-selected={index === current}
          tabIndex={index === current ? 0 : -1}
          className="ui-tabs__tab"
          disabled={tab.disabled}
          onClick={() => onChange?.(tab.value)}
        >
          {tab.label}
        </button>
      ))}
    </div>
  )
}

export const tabPanelProps = (idPrefix, value) => ({
  role: 'tabpanel',
  id: `${idPrefix}-panel-${value}`,
  'aria-labelledby': `${idPrefix}-tab-${value}`,
})
