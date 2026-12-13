import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { NumberBadge } from '../../components/ui/index.js'
import { formatWholeNumber } from '../../utils/numberFormat.js'
import { getTrendTooltipPosition } from './trendSeries.js'
import { getVisibleAxisLabels, isRateCompareMetric } from './compareModel.js'
import { OverflowTooltip } from './DashboardPresentation.jsx'

const HEIGHT = 48
const METRIC_LABELS = { views: '观看量', total_interaction: '互动量', engagement_rate: '互动率', cover_click_rate: '封面点击率' }

function formatValue(value, rate, empty = '—') {
  if (value == null || !Number.isFinite(value)) return empty
  return rate ? `${value.toFixed(1)}%` : formatWholeNumber(value, '—')
}

function useSvgWidth() {
  const ref = useRef(null)
  const [width, setWidth] = useState(0)
  useLayoutEffect(() => {
    if (!ref.current) return
    const update = () => setWidth(ref.current?.getBoundingClientRect().width || 0)
    update()
    if (typeof window.ResizeObserver !== 'function') {
      window.addEventListener('resize', update)
      return () => window.removeEventListener('resize', update)
    }
    const observer = new window.ResizeObserver(update)
    observer.observe(ref.current)
    return () => observer.disconnect()
  }, [])
  return { ref, width }
}

function sparklinePoints(row, columns, rate, width) {
  const values = row.trend.filter(value => value != null && Number.isFinite(value))
  if (!values.length || !width) return []
  const minimum = rate ? Math.min(...values) : 0
  const maximum = rate ? Math.max(...values) : Math.max(0, ...values)
  const spread = maximum - minimum || Math.max(1, Math.abs(maximum))
  const lower = rate ? minimum - spread * 0.2 : 0
  const upper = rate ? maximum + spread * 0.2 : maximum || 1
  const step = width / Math.max(1, columns.length)
  return row.trend.flatMap((value, index) => value == null || !Number.isFinite(value) ? [] : [{
    x: step * (index + 0.5),
    y: 4 + (upper - value) / (upper - lower) * 36,
  }])
}

function SparklineChart({ row, columns, rate, current, inspectionIndex, onInspect, onDrill, onDismiss, grouped }) {
  const { ref, width } = useSvgWidth()
  const keyboardIndex = useRef(0)
  const hasValues = row.trend.some(value => value != null && Number.isFinite(value))
  const points = sparklinePoints(row, columns, rate, width)
  if (!hasValues) return <div className="dashboard-sparkline-empty" />
  const color = current ? '#3f5f9e' : '#8ea4cc'
  const line = points.map((point, index) => `${index ? 'L' : 'M'}${point.x},${point.y}`).join(' ')
  const area = points.length ? `${line} L${points.at(-1).x},44 L${points[0].x},44 Z` : ''
  const step = width / Math.max(1, columns.length)
  const inspectAt = index => {
    const cell = ref.current?.querySelectorAll('[data-compare-cell]')[index]
    if (cell) onInspect(index, { currentTarget: cell })
  }
  const onKeyDown = event => {
    if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
      event.preventDefault()
      keyboardIndex.current = Math.max(0, Math.min(columns.length - 1, (inspectionIndex ?? keyboardIndex.current) + (event.key === 'ArrowRight' ? 1 : -1)))
      inspectAt(keyboardIndex.current)
    } else if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      const index = inspectionIndex ?? keyboardIndex.current
      inspectAt(index)
      if (grouped) onDrill(columns[index])
    } else if (event.key === 'Escape') {
      event.preventDefault()
      onDismiss()
    }
  }
  return (
    <svg
      ref={ref}
      className="dashboard-sparkline"
      viewBox={`0 0 ${width || 1} ${HEIGHT}`}
      tabIndex={0}
      role="group"
      aria-label={`${row.account.name}走势，左右键查看，回车进入汇总时段`}
      onKeyDown={onKeyDown}
    >
      {width > 0 && <>
        {inspectionIndex != null && <rect x={inspectionIndex * step + 2} y={0} width={Math.max(1, step - 4)} height={HEIGHT} rx={4} fill="#eef0f4" />}
        <path d={area} fill={color} opacity={0.12} />
        <path d={line} fill="none" stroke={color} strokeWidth={2} vectorEffect="non-scaling-stroke" />
        {points.length === 1 && <circle cx={points[0].x} cy={points[0].y} r={2.5} fill={color} />}
        {columns.map((column, index) => (
          <rect
            key={column.key}
            data-compare-cell
            x={index * step}
            y={0}
            width={step}
            height={HEIGHT}
            fill="transparent"
            tabIndex={-1}
            aria-hidden="true"
            onMouseEnter={event => onInspect(index, event)}
            onClick={event => {
              onInspect(index, event)
              if (grouped) onDrill(column)
            }}
          />
        ))}
      </>}
    </svg>
  )
}

function ComparisonAxis({ columns }) {
  const { ref, width } = useSvgWidth()
  const measureText = text => {
    const canvas = document.createElement('canvas')
    const context = canvas.getContext('2d')
    context.font = '10px "Noto Sans SC", sans-serif'
    return context.measureText(text).width
  }
  const visible = getVisibleAxisLabels(columns, width, measureText)
  const step = width / Math.max(1, columns.length)
  return (
    <svg ref={ref} className="dashboard-compare-axis" viewBox={`0 0 ${width || 1} 22`} aria-hidden="true">
      {visible.map(index => <text key={columns[index].key} x={step * (index + 0.5)} y={15} textAnchor="middle" fontSize={10} fill="#8a919d">{columns[index].label}</text>)}
    </svg>
  )
}

function ComparisonTooltip({ model, metric, inspection }) {
  const ref = useRef(null)
  useLayoutEffect(() => {
    if (!ref.current) return
    const position = getTrendTooltipPosition({
      x: inspection.x,
      y: inspection.y,
      width: document.documentElement.clientWidth,
      height: window.innerHeight,
      boxWidth: ref.current.offsetWidth,
      boxHeight: ref.current.offsetHeight,
    })
    ref.current.style.left = `${position.left}px`
    ref.current.style.top = `${position.top}px`
  }, [inspection])
  const column = model.columns[inspection.index]
  if (!column) return null
  const rate = isRateCompareMetric(metric)
  return createPortal(
    <div className="dashboard-compare-tooltip-layer">
      <div ref={ref} className="ui-tip dashboard-compare-tooltip" role="status">
        <strong>{column.tooltip}</strong>
        <div className="ui-tip__muted dashboard-compare-tooltip-metric">{METRIC_LABELS[metric]}</div>
        {model.rows.map(row => (
          <div className="dashboard-compare-tooltip-row" key={row.account.id}>
            <span>{row.account.name}</span>
            <strong>{row.trendCounts[inspection.index] === 0 ? '没发' : formatValue(row.trend[inspection.index], rate)}</strong>
          </div>
        ))}
        {model.grain !== 'day' && <div className="ui-tip__muted dashboard-compare-tooltip-note">点击查看这段时间的逐篇表现</div>}
      </div>
    </div>,
    document.body,
  )
}

export default function TrendComparison({ model, metric, currentAccountId, onDrill, inspectionDisabled = false }) {
  const [inspection, setInspection] = useState(null)
  const rootRef = useRef(null)
  useEffect(() => {
    if (inspectionDisabled) setInspection(null)
  }, [inspectionDisabled])
  useEffect(() => {
    const dismiss = () => setInspection(null)
    const keydown = event => { if (event.key === 'Escape') dismiss() }
    const outside = event => { if (rootRef.current && !rootRef.current.contains(event.target)) dismiss() }
    window.addEventListener('scroll', dismiss, true)
    window.addEventListener('resize', dismiss)
    document.addEventListener('keydown', keydown)
    document.addEventListener('pointerdown', outside)
    return () => {
      window.removeEventListener('scroll', dismiss, true)
      window.removeEventListener('resize', dismiss)
      document.removeEventListener('keydown', keydown)
      document.removeEventListener('pointerdown', outside)
    }
  }, [])
  const inspect = (index, event) => {
    if (inspectionDisabled) return
    const rect = event.currentTarget.getBoundingClientRect()
    setInspection({
      index,
      x: event.clientX || rect.left + rect.width / 2,
      y: event.clientY || rect.top + rect.height / 2,
    })
  }
  const drill = column => {
    if (model.grain === 'day') return
    onDrill?.({ periodStart: column.start, periodEnd: column.end, grain: model.grain })
  }
  const headers = model.headers
  const rate = isRateCompareMetric(metric)
  return (
    <div ref={rootRef} className="dashboard-compare" onMouseLeave={() => setInspection(null)} onClick={event => { if (!event.target.closest('[data-compare-cell]')) setInspection(null) }}>
      <div className="dashboard-compare-row dashboard-compare-header">
        <div className="dashboard-compare-account">账号</div>
        <div />
        <div className="dashboard-compare-number"><OverflowTooltip tooltip={headers.tooltip} forceTooltip className="dashboard-compare-header-tip">{headers.primary}</OverflowTooltip></div>
        <div className="dashboard-compare-number">{headers.secondary}</div>
        <div className="dashboard-compare-number">{headers.tertiary}</div>
        <div className="dashboard-compare-trend">{headers.trend}</div>
      </div>
      {model.rows.map(row => {
        const current = row.account.id === currentAccountId
        return (
          <div className={`dashboard-compare-row${current ? ' is-current' : ''}${row.hasNotes ? '' : ' is-empty'}`} key={row.account.id} data-account-id={row.account.id}>
            <div className="dashboard-compare-account">
              <NumberBadge value={row.account.badge} />
              <span className="dashboard-compare-name" title={row.account.name}>{row.account.name}</span>
              {current && <span className="dashboard-current-tag">当前</span>}
              <small>{row.noteCount} 篇</small>
            </div>
            <div className="dashboard-compare-bar-cell">
              {row.hasNotes ? <span className="dashboard-compare-bar"><i style={{ width: `${row.barRatio > 0 ? Math.max(1.5, row.barRatio * 100) : 0}%` }} /></span> : <span className="dashboard-compare-no-notes">这段时间没有笔记</span>}
            </div>
            {[['primary', headers.primary], ['secondary', headers.secondary], ['tertiary', headers.tertiary]].map(([key, label]) => (
              <div className={`dashboard-compare-number${key === 'primary' ? ' is-primary' : ''}`} key={key}>
                <span className="dashboard-compare-mobile-label">{label}</span>
                {row.hasNotes ? formatValue(row[key], rate) : ''}
              </div>
            ))}
            <div className="dashboard-compare-trend">
              <SparklineChart
                row={row}
                columns={model.columns}
                rate={rate}
                current={current}
                inspectionIndex={inspection?.index}
                onInspect={inspect}
                onDrill={drill}
                onDismiss={() => setInspection(null)}
                grouped={model.grain !== 'day'}
              />
            </div>
          </div>
        )
      })}
      <div className="dashboard-compare-row dashboard-compare-axis-row">
        <div /><div /><div /><div /><div />
        <div className="dashboard-compare-trend"><ComparisonAxis columns={model.columns} /></div>
      </div>
      {inspection && !inspectionDisabled && <ComparisonTooltip model={model} metric={metric} inspection={inspection} />}
    </div>
  )
}
