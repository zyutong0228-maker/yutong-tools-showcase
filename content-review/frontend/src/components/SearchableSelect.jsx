import { useEffect, useId, useRef, useState } from 'react'
import './SearchableSelect.css'

// Shared single-choice picker. Values keep their original type for callers.
export default function SearchableSelect({ id, label, value, options, onChange, placeholder = '请选择', searchPlaceholder = '搜索', emptyText = '未找到匹配项', disabled = false, triggerRef }) {
  const generatedId = useId()
  const pickerId = id || generatedId
  const rootRef = useRef(null)
  const buttonRef = useRef(null)
  const inputRef = useRef(null)
  const listRef = useRef(null)
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const isOpen = open && !disabled
  const selected = options.find(option => String(option.value) === String(value))
  const search = query.trim().toLowerCase()
  const filtered = options.filter(option => !search || `${option.label} ${option.description || ''} ${option.searchText || ''}`.toLowerCase().includes(search))
  const currentIndex = Math.min(activeIndex, filtered.length - 1)

  useEffect(() => {
    if (!isOpen) return undefined
    inputRef.current?.focus()
    const closeOutside = event => {
      if (!rootRef.current?.contains(event.target)) setOpen(false)
    }
    document.addEventListener('pointerdown', closeOutside)
    return () => document.removeEventListener('pointerdown', closeOutside)
  }, [isOpen])

  useEffect(() => {
    if (isOpen) listRef.current?.children[currentIndex]?.scrollIntoView({ block: 'nearest' })
  }, [isOpen, currentIndex, query])

  const close = () => {
    setOpen(false)
    buttonRef.current?.focus()
  }
  const show = () => {
    setQuery('')
    setActiveIndex(Math.max(0, options.findIndex(option => String(option.value) === String(value))))
    setOpen(true)
  }
  const choose = option => {
    if (!option) return
    if (String(option.value) !== String(value)) onChange(option.value)
    close()
  }

  return (
    <div className="searchable-select" ref={rootRef} onBlur={event => {
      if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
    }}>
      <button
        ref={element => { buttonRef.current = element; if (triggerRef) triggerRef.current = element }}
        id={pickerId}
        type="button"
        className="searchable-select-trigger"
        aria-label={label}
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        aria-controls={isOpen ? `${pickerId}-popup` : undefined}
        disabled={disabled}
        onClick={() => isOpen ? close() : show()}
        onKeyDown={event => {
          if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); show() }
        }}
      >
        <span className={selected ? '' : 'searchable-select-placeholder'} title={selected?.label}>{selected?.label || placeholder}</span>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true" className={isOpen ? 'is-open' : ''}><path d="m6 9 6 6 6-6" /></svg>
      </button>
      {isOpen && (
        <div id={`${pickerId}-popup`} className="searchable-select-popup" role="dialog" aria-label={`${label}选择`}>
          <div className="searchable-select-search">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><circle cx="10" cy="10" r="7" /><path d="m15 15 6 6" /></svg>
            <input
              ref={inputRef}
              role="combobox"
              aria-label={searchPlaceholder}
              aria-autocomplete="list"
              aria-expanded="true"
              aria-controls={`${pickerId}-list`}
              aria-activedescendant={currentIndex >= 0 ? `${pickerId}-option-${currentIndex}` : undefined}
              value={query}
              placeholder={searchPlaceholder}
              onChange={event => { setQuery(event.target.value); setActiveIndex(0) }}
              onKeyDown={event => {
                if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close() }
                if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                  event.preventDefault()
                  setActiveIndex(Math.max(0, Math.min(filtered.length - 1, currentIndex + (event.key === 'ArrowDown' ? 1 : -1))))
                }
                if (event.key === 'Enter' && !event.nativeEvent.isComposing) { event.preventDefault(); choose(filtered[currentIndex]) }
              }}
            />
          </div>
          <div id={`${pickerId}-list`} className="searchable-select-list" ref={listRef} role="listbox" aria-label={label}>
            {filtered.map((option, index) => (
              <div
                id={`${pickerId}-option-${index}`}
                key={option.value}
                role="option"
                aria-selected={String(option.value) === String(value)}
                className={`searchable-select-option${index === currentIndex ? ' is-active' : ''}`}
                onPointerDown={event => event.preventDefault()}
                onClick={() => choose(option)}
              >
                <span className="searchable-select-option-copy">
                  <span className="searchable-select-option-title" title={option.label}>{option.label}</span>
                  {option.description && <span className="searchable-select-option-description">{option.description}</span>}
                </span>
                {String(option.value) === String(value) && <span className="searchable-select-check" aria-hidden="true">✓</span>}
              </div>
            ))}
          </div>
          {filtered.length === 0 && <p className="searchable-select-empty" role="status">{emptyText}</p>}
        </div>
      )}
    </div>
  )
}
