const ACCOUNT_COLOR_POOL = [
  '#2563eb', '#16a34a', '#f59e0b', '#9333ea', '#0891b2',
  '#a16207', '#db2777', '#65a30d', '#475569', '#eab308',
]

import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react"
import { createPortal } from 'react-dom'

import { noteCoverClickRatePercent } from '../../utils/businessRules.js'
import { toMetricNumber } from "../../utils/numberFormat"

import { isElementOverflowing } from "../../utils/dashboardKpiSemantics"

function getAccountColor(name) {
  let hash = 0
  for (let i = 0; i < name.length; i++) {
    hash = ((hash << 5) - hash) + name.charCodeAt(i)
    hash |= 0
  }
  const idx = Math.abs(hash) % ACCOUNT_COLOR_POOL.length
  return ACCOUNT_COLOR_POOL[idx]
}

function mapNoteToTrendRow(note) {
  const nullableMetric = (value) => toMetricNumber(value)
  return {
    ...note,
    week_date: note.publish_date || '',
    views: nullableMetric(note.views),
    total_likes: nullableMetric(note.likes ?? note.total_likes),
    total_saves: nullableMetric(note.saves ?? note.total_saves),
    total_comments: nullableMetric(note.comments ?? note.total_comments),
    cover_click_rate: noteCoverClickRatePercent(note.cover_click_rate),
    cover_click_rate_unit: 'percent',
    followers: nullableMetric(note.new_followers),
  }
}

const COMPARE_METRICS = [
  { key: 'views', label: '观看量' },
  { key: 'total_interaction', label: '互动量' },
  { key: 'engagement_rate', label: '互动率' },
  { key: 'cover_click_rate', label: '封面点击率' },
]

function getModelDisplayName(model) {
  if (!model) return ''
  if (model.includes('deepseek-v4-pro')) return 'DeepSeek Pro'
  if (model.includes('deepseek')) return 'DeepSeek'
  if (model.includes('moonshot')) return 'Kimi'
  return model
}

function getDiagnosisStatusTag(diagnosis) {
  if (!diagnosis || diagnosis.source === 'local') {
    return { text: '当前指标正常', className: 'tag-local' }
  }
  const meta = diagnosis.ai_meta
  if (meta && meta.fallback_used) {
    return { text: '本地可用', className: 'tag-fallback' }
  }
  const name = getModelDisplayName(meta?.model)
  return { text: name ? `${name} 已生成` : '已生成', className: 'tag-ai' }
}

function normalizeInsightText(text) {
  return String(text || '')
    .replace(/\s+/g, ' ')
    .replace(/^[\s\d.、:：一二三四五六七八九十]+/, '')
    .trim()
}

function summarizeInsightText(text, maxLength = 36) {
  const clean = normalizeInsightText(text)
  if (clean.length <= maxLength) return clean
  const firstClause = clean.split(/[。；;，,]/).find(Boolean) || clean
  if (firstClause.length <= maxLength) return firstClause
  return `${firstClause.slice(0, Math.max(0, maxLength - 1))}…`
}

function splitInsightItems(text) {
  const raw = String(text || '').trim()
  if (!raw) return ['暂无可展示内容']
  const lines = raw
    .split(/\n+/)
    .map(line => normalizeInsightText(line.replace(/^[-*•]\s*/, '')))
    .filter(Boolean)
  if (lines.length > 1) return lines.slice(0, 6)
  return raw
    .split(/[。；;]/)
    .map(normalizeInsightText)
    .filter(Boolean)
    .slice(0, 6)
}

// JSX component references are not counted by the current no-unused-vars setup.
function OverflowTooltip({
  as: _Tag = 'span',
  children,
  className = '',
  tooltip,
  forceTooltip = false,
  interactive = true,
}) {
  const triggerRef = useRef(null)
  const tooltipRef = useRef(null)
  const tooltipId = useId()
  const [isTruncated, setIsTruncated] = useState(false)
  const [open, setOpen] = useState(false)
  const [pinned, setPinned] = useState(false)
  const [position, setPosition] = useState({ left: 0, top: 0, above: false })
  const tooltipText = String(tooltip || '')
  const isAvailable = Boolean(tooltipText) && (forceTooltip || isTruncated)

  const measure = useCallback(() => {
    setIsTruncated(isElementOverflowing(triggerRef.current))
  }, [])

  const updatePosition = useCallback(() => {
    const rect = triggerRef.current?.getBoundingClientRect()
    if (!rect) return
    const maxWidth = Math.min(280, Math.max(window.innerWidth - 24, 160))
    const halfWidth = maxWidth / 2
    const center = rect.left + rect.width / 2
    const left = Math.max(12 + halfWidth, Math.min(center, window.innerWidth - 12 - halfWidth))
    const above = rect.bottom + 176 > window.innerHeight && rect.top > 176
    setPosition({
      left,
      top: above ? window.innerHeight - rect.top + 8 : rect.bottom + 8,
      above,
    })
  }, [])

  useLayoutEffect(() => {
    measure()
    const observer = typeof window.ResizeObserver === 'function'
      ? new window.ResizeObserver(measure)
      : null
    if (triggerRef.current && observer) observer.observe(triggerRef.current)
    window.addEventListener('resize', measure)
    return () => {
      observer?.disconnect()
      window.removeEventListener('resize', measure)
    }
  }, [children, tooltipText, measure])

  useEffect(() => {
    if (!open) return undefined
    updatePosition()
    window.addEventListener('resize', updatePosition)
    window.addEventListener('scroll', updatePosition, true)
    return () => {
      window.removeEventListener('resize', updatePosition)
      window.removeEventListener('scroll', updatePosition, true)
    }
  }, [open, updatePosition])

  useEffect(() => {
    if (!open) return undefined
    const close = () => {
      setOpen(false)
      setPinned(false)
    }
    const handleKeyDown = event => {
      if (event.key === 'Escape') close()
    }
    const handlePointerDown = event => {
      if (!pinned || triggerRef.current?.contains(event.target) || tooltipRef.current?.contains(event.target)) return
      close()
    }
    document.addEventListener('keydown', handleKeyDown)
    document.addEventListener('pointerdown', handlePointerDown)
    return () => {
      document.removeEventListener('keydown', handleKeyDown)
      document.removeEventListener('pointerdown', handlePointerDown)
    }
  }, [open, pinned])

  const show = () => {
    if (!isAvailable) return
    updatePosition()
    setOpen(true)
  }

  const handleClick = event => {
    if (!isAvailable) return
    event.stopPropagation()
    updatePosition()
    setPinned(current => {
      const next = !current
      setOpen(next)
      return next
    })
  }

  return (
    <>
      <_Tag
        ref={triggerRef}
        className={`${className} overflow-tooltip-trigger ${isAvailable ? 'is-tooltip-available' : ''}`.trim()}
        tabIndex={isAvailable && interactive ? 0 : undefined}
        aria-describedby={open && isAvailable ? tooltipId : undefined}
        onMouseEnter={show}
        onMouseLeave={() => { if (!pinned) setOpen(false) }}
        onFocus={show}
        onBlur={() => { if (!pinned) setOpen(false) }}
        onClick={interactive ? handleClick : undefined}
      >
        {children}
      </_Tag>
      {open && isAvailable && createPortal(
        <div
          ref={tooltipRef}
          id={tooltipId}
          role="tooltip"
          className={`dashboard-overflow-tooltip ${position.above ? 'is-above' : ''}`}
          style={position.above
            ? { left: position.left, bottom: position.top }
            : { left: position.left, top: position.top }}
        >
          {tooltipText}
        </div>,
        document.body,
      )}
    </>
  )
}

function buildInsightSections(diagnosis) {
  return [
    { title: '问题深度分析', items: splitInsightItems(diagnosis?.problem) },
    { title: '核心原因拆解', items: splitInsightItems(diagnosis?.reason) },
    { title: '下周行动建议', items: splitInsightItems(diagnosis?.next_action) },
  ]
}

export { getAccountColor, mapNoteToTrendRow, COMPARE_METRICS, getDiagnosisStatusTag, normalizeInsightText, summarizeInsightText, OverflowTooltip, buildInsightSections }
