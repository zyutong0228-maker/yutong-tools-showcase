import { cloneElement, isValidElement, useId, useState } from 'react'
import Icon from './Icons.jsx'
import './ui.css'

/** 带标签、说明和报错的表单项。会把 id、aria-describedby、aria-invalid 传给里面的输入框。 */
export function Field({ label, hint, error, children, className = '' }) {
  const id = useId()
  const describedBy = error || hint ? `${id}-hint` : undefined
  const control = isValidElement(children)
    ? cloneElement(children, { id: children.props.id || id, 'aria-describedby': describedBy, 'aria-invalid': error ? true : undefined })
    : children
  return (
    <div className={`ui-field ${className}`.trim()}>
      {label && <label className="ui-field__label" htmlFor={isValidElement(children) ? children.props.id || id : undefined}>{label}</label>}
      {control}
      {(error || hint) && <span id={describedBy} className={`ui-field__hint${error ? ' ui-field__hint--error' : ''}`}>{error || hint}</span>}
    </div>
  )
}

export function TextInput({ className = '', ...rest }) {
  return <input className={`ui-input ${className}`.trim()} {...rest} />
}

export function TextArea({ className = '', ...rest }) {
  return <textarea className={`ui-input ui-input--area ${className}`.trim()} {...rest} />
}

export function SearchInput({ className = '', ...rest }) {
  return (
    <span className="ui-input-wrap">
      <Icon name="search" />
      <input type="search" className={`ui-input ${className}`.trim()} {...rest} />
    </span>
  )
}

export function Checkbox({ label, disabled, className = '', ...rest }) {
  return (
    <label className={`ui-check${disabled ? ' ui-check--disabled' : ''} ${className}`.trim()}>
      <input type="checkbox" disabled={disabled} {...rest} />
      {label}
    </label>
  )
}

export function Radio({ label, disabled, className = '', ...rest }) {
  return (
    <label className={`ui-check ui-check--radio${disabled ? ' ui-check--disabled' : ''} ${className}`.trim()}>
      <input type="radio" disabled={disabled} {...rest} />
      {label}
    </label>
  )
}

/** 上传区：拖进来时变深色；键盘可以 Tab 进去按回车选文件。 */
export function DropZone({ accept, multiple = false, disabled = false, onFiles, title = '拖入文件', actionText = '选择文件', note, overText = '松开就开始读取' }) {
  const [over, setOver] = useState(false)
  const take = fileList => {
    const files = Array.from(fileList || [])
    if (files.length && !disabled) onFiles?.(multiple ? files : files.slice(0, 1))
  }
  return (
    <label
      className={`ui-drop${over ? ' ui-drop--over' : ''}${disabled ? ' ui-drop--disabled' : ''}`}
      onDragOver={event => { event.preventDefault(); if (!disabled) setOver(true) }}
      onDragLeave={() => setOver(false)}
      onDrop={event => { event.preventDefault(); setOver(false); take(event.dataTransfer?.files) }}
    >
      <input type="file" accept={accept} multiple={multiple} disabled={disabled} onChange={event => { take(event.target.files); event.target.value = '' }} />
      {over ? <strong>{overText}</strong> : <><strong>{title}</strong>，或 <span className="ui-link">{actionText}</span>{note && <small>{note}</small>}</>}
    </label>
  )
}
