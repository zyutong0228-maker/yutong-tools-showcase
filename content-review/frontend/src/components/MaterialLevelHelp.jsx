import { Fragment as _Fragment, createElement, useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import './MaterialLevelHelp.css'

const descriptions = {
  M0: '待补充正文，可先分析标题和数据',
  M1: '正文已就绪',
  M2: '正文和封面已就绪',
  M3: '已有正文图片，文字待识别',
  M4: '正文、封面和图片文字已就绪',
}

function LevelHelp({ level }) {
  const id = useId()
  const trigger = useRef(null)
  const panel = useRef(null)
  const timer = useRef(null)
  const leaveTimer = useRef(null)
  const pinned = useRef(false)
  const [position, setPosition] = useState(null)
  const cancelTimers = () => {
    clearTimeout(timer.current)
    clearTimeout(leaveTimer.current)
  }
  const close = () => {
    cancelTimers()
    pinned.current = false
    setPosition(null)
  }
  const show = () => {
    cancelTimers()
    const rect = trigger.current.getBoundingClientRect()
    const width = Math.min(360, window.innerWidth - 24)
    setPosition({
      width,
      left: Math.max(12, Math.min(rect.left, window.innerWidth - width - 12)),
      ...(rect.bottom + 330 < window.innerHeight
        ? { top: rect.bottom + 8 }
        : { top: Math.max(12, rect.top - 330) }),
    })
  }
  const scheduleClose = () => {
    clearTimeout(timer.current)
    if (!pinned.current) leaveTimer.current = setTimeout(close, 250)
  }
  useEffect(() => () => {
    clearTimeout(timer.current)
    clearTimeout(leaveTimer.current)
  }, [])
  useEffect(() => {
    if (!position) return
    const dismiss = () => {
      clearTimeout(timer.current)
      clearTimeout(leaveTimer.current)
      pinned.current = false
      setPosition(null)
    }
    const outside = event => {
      if (!trigger.current?.contains(event.target) && !panel.current?.contains(event.target)) dismiss()
    }
    const keydown = event => {
      if (event.key === 'Escape') {
        if (panel.current?.contains(document.activeElement)) trigger.current?.focus()
        dismiss()
      }
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', keydown)
    window.addEventListener('resize', dismiss)
    const scroll = event => { if (!panel.current?.contains(event.target)) dismiss() }
    window.addEventListener('scroll', scroll, true)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('keydown', keydown)
      window.removeEventListener('resize', dismiss)
      window.removeEventListener('scroll', scroll, true)
    }
  }, [position])
  return <>
    <button
      ref={trigger}
      type="button"
      className="material-level-help-trigger"
      aria-label={`${level}：${descriptions[level]}，查看内容状态说明`}
      aria-expanded={Boolean(position)}
      aria-controls={position ? id : undefined}
      onPointerEnter={event => { if (event.pointerType === 'mouse') timer.current = setTimeout(show, 2000) }}
      onPointerLeave={scheduleClose}
      onFocus={event => { if (event.target.matches(':focus-visible')) show() }}
      onBlur={event => { if (!panel.current?.contains(event.relatedTarget)) scheduleClose() }}
      onClick={event => { event.stopPropagation(); if (pinned.current) close(); else { show(); pinned.current = true } }}
    >ⓘ</button>
    {position && createPortal(
      <section id={id} ref={panel} role="region" aria-label="内容状态说明" className="material-level-help-panel" style={position}
        onPointerEnter={cancelTimers} onPointerLeave={scheduleClose}
        onClick={event => event.stopPropagation()}
        onBlur={event => { if (!panel.current?.contains(event.relatedTarget) && !trigger.current?.contains(event.relatedTarget)) close() }}>
        <div className="material-level-help-heading"><strong>内容状态说明</strong><button type="button" aria-label="关闭内容状态说明" onClick={() => { trigger.current?.focus(); close() }}>×</button></div>
        <dl>{Object.entries(descriptions).map(([key, text]) => <div key={key} className={key === level ? 'is-current' : undefined}><dt>{key}：</dt><dd>{text}</dd></div>)}</dl>
        <p>表示内容准备情况，不代表质量评分或递增等级。封面已确认不等于已读取画面。</p>
      </section>, document.body)}
  </>
}

// Only decorate displayed text. Never rewrite report data or export strings.
export default function MaterialLevelHelp({ children }) {
  if (typeof children !== 'string') return children
  return children.split(/(\bM[0-4]\b)/g).map((part, index) => descriptions[part]
    ? <_Fragment key={index}>{part}{createElement(LevelHelp, { level: part })}</_Fragment>
    : part)
}
