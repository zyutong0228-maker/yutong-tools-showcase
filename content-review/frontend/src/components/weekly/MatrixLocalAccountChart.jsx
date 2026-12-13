import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  formatLocalNumber as fmt,
  formatLocalPercent as pct,
  known,
  localIdentity,
  matrixChartScale,
  sortMatrixAccounts,
} from '../../utils/weeklyReport/matrixLocalReport.js'
import './MatrixLocalAccountChart.css'

const METRICS = {
  totalViews: { label: '阅读', unit: '次' },
  totalEng: { label: '互动', unit: '次' },
  avgEng: { label: '互动率', unit: '%' },
}
const PALETTE = [['#5789dc', '#3673cb'], ['#89a99e', '#659184'], ['#87a5c2', '#6389ae']]

function Tooltip({ account, metric, value, isRate }) {
  const interaction = metric === 'totalEng'
  const breakdown = key => known(account[key]) ? fmt(account[key]) : '未提供'
  return <span className={`column-tooltip${interaction || isRate ? ' interaction-tooltip' : ''}${isRate ? ' rate-tooltip' : ''}`} role="tooltip" id={`local-chart-tip-${localIdentity(account)}`}>
    <span className="interaction-card-heading"><strong>{account.name}</strong><span>{fmt(account.noteCount)} 篇</span></span>
    {interaction ? <>
      <span className="interaction-card-total"><span>总互动</span><strong>{fmt(account.totalEng)}{known(account.totalEng) ? <small>次</small> : null}</strong></span>
      <span className="interaction-card-grid">{[['likes', '点赞'], ['saves', '收藏'], ['comments', '评论']].map(([key, label]) => <span className="interaction-card-stat" key={key}><span>{label}</span><b className={breakdown(key) === '未提供' ? 'value-missing' : ''}>{breakdown(key)}</b></span>)}</span>
      <span className="interaction-card-extra"><span>转发 <b>{breakdown('shares')}</b></span><small>不计入总互动</small></span>
    </> : isRate ? <>
      <span className="interaction-card-total"><span>互动率</span><strong>{pct(account.avgEng)}</strong></span>
      <span className="interaction-card-grid rate-card-grid">{[['总互动', account.totalEng], ['阅读', account.totalViews]].map(([label, item]) => <span className="interaction-card-stat" key={label}><span>{label}</span><b className={!known(item) ? 'value-missing' : ''}>{fmt(item)}</b></span>)}</span>
      <span className="rate-card-formula">总互动 ÷ 阅读 × 100%</span>
    </> : <>
      <strong>{account.name}</strong>
      <span className="tooltip-main"><span>{METRICS[metric].label}</span><b>{value}</b></span>
      <span className="tooltip-secondary">发布 {fmt(account.noteCount)} 篇 · 累计指标</span>
    </>}
  </span>
}

function DataPane({ accounts, details }) {
  return <aside className="account-data-pane" id="local-account-data-panel" aria-label="账号详细数据" hidden={!details}>
    <h3>详细数据</h3>
    <div className="data-account-list">{accounts.map(account => <section className="data-account-row" key={localIdentity(account)}>
      <div className="data-account-heading"><strong>{account.name}</strong><span>{fmt(account.noteCount)} 篇</span></div>
      <dl className="data-account-metrics">{[['累计阅读', fmt(account.totalViews)], ['总互动', fmt(account.totalEng)], ['互动率', pct(account.avgEng)]].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    </section>)}</div>
  </aside>
}

export default function MatrixLocalAccountChart({ report, accounts, metric, order, details, onToggleDetails }) {
  const sorted = useMemo(() => sortMatrixAccounts(accounts, metric, order), [accounts, metric, order])
  const [selected, setSelected] = useState('')
  const [segments, setSegments] = useState([])
  const [viewBox, setViewBox] = useState('0 0 0 0')
  const plotRef = useRef(null)
  const isRate = metric === 'avgEng'
  const metricMeta = METRICS[metric]
  const benchmark = isRate && known(report.coreMetrics?.avgEng) && sorted.some(account => known(account.avgEng)) ? Number(report.coreMetrics.avgEng) : null
  const max = Math.max(0, ...sorted.filter(account => known(account[metric])).map(account => Number(account[metric])))
  const scale = matrixChartScale(known(benchmark) ? Math.max(max, benchmark) : max)
  const number = value => isRate ? pct(value) : fmt(value)
  const identities = accounts.slice().sort((a, b) => localIdentity(a).localeCompare(localIdentity(b)))
  const allMissing = sorted.every(account => !known(account[metric]))

  useLayoutEffect(() => {
    const plot = plotRef.current
    if (!plot || !isRate) {
      setSegments([])
      return undefined
    }
    const draw = () => {
      const box = plot.getBoundingClientRect()
      if (!box.width || !box.height) return
      const next = []
      let segment = []
      plot.querySelectorAll('.account-column').forEach(column => {
        const dot = column.querySelector('.rate-dot')
        if (!dot) {
          if (segment.length > 1) next.push(segment)
          segment = []
          return
        }
        const rect = dot.getBoundingClientRect()
        segment.push([rect.left + rect.width / 2 - box.left, rect.top + rect.height / 2 - box.top])
      })
      if (segment.length > 1) next.push(segment)
      setViewBox(`0 0 ${box.width} ${box.height}`)
      setSegments(next)
    }
    const frame = requestAnimationFrame(draw)
    const observer = new ResizeObserver(draw)
    observer.observe(plot)
    return () => {
      cancelAnimationFrame(frame)
      observer.disconnect()
    }
  }, [sorted, isRate, details])

  useEffect(() => {
    const close = event => {
      if (event.type === 'keydown' && event.key !== 'Escape') return
      if (event.type !== 'keydown' && event.target.closest('.column-hit')) return
      setSelected('')
    }
    document.addEventListener('pointerdown', close)
    document.addEventListener('keydown', close)
    return () => {
      document.removeEventListener('pointerdown', close)
      document.removeEventListener('keydown', close)
    }
  }, [])

  if (!sorted.length) return <div className="empty-state"><h3>暂无账号明细</h3><p>当前快照没有可比较的账号数据。</p></div>
  const note = isRate
    ? known(benchmark) ? <span className="benchmark-legend"><i aria-hidden="true" />矩阵互动率 {pct(benchmark)}</span> : '总互动 ÷ 阅读 × 100%'
    : metric === 'totalEng' ? '点赞、收藏、评论合计' : '本期发布笔记的累计阅读'

  return <>
    <div className="account-workspace">
    <div className="account-visual"><div className="chart-caption account-metric-note">{note}</div>
    <div className={`comparison-chart${isRate ? ' rate-chart' : ''}`} aria-label={`账号${metricMeta.label}${isRate ? '折线对比' : '柱状对比'}`}>
      <div className="chart-canvas">
        <div className="chart-y-axis" aria-hidden="true">{scale.ticks.map(tick => <span key={tick} style={{ top: `${(1 - tick / scale.ceiling) * 100}%` }}>{number(tick)}</span>)}</div>
        <div className="chart-plot" ref={plotRef}>
          <div className="chart-grid" aria-hidden="true">{scale.ticks.map(tick => <span key={tick} className={tick === 0 ? 'chart-baseline' : ''} style={{ top: `${(1 - tick / scale.ceiling) * 100}%` }} />)}{known(benchmark) ? <span className="chart-benchmark" style={{ top: `${(1 - benchmark / scale.ceiling) * 100}%` }} /> : null}</div>
          {isRate ? <svg className="rate-connection" aria-hidden="true" preserveAspectRatio="none" viewBox={viewBox}>{segments.map((points, index) => <path key={index} d={points.map(([x, y], pointIndex) => `${pointIndex ? 'L' : 'M'}${x.toFixed(2)},${y.toFixed(2)}`).join(' ')} fill="none" stroke="#7798c3" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />)}</svg> : null}
          <div className="chart-columns" style={{ '--account-count': sorted.length }}>{sorted.map(account => {
            const value = account[metric]
            const provided = known(value)
            const height = provided ? Math.max(0, Number(value)) / scale.ceiling * 100 : 0
            const color = PALETTE[identities.findIndex(item => localIdentity(item) === localIdentity(account)) % PALETTE.length] || PALETTE[0]
            const id = localIdentity(account)
            return <div className="account-column" data-account={id} key={id}>
              <button type="button" className={`column-hit${!provided ? ' is-missing' : Number(value) === 0 ? ' is-zero' : ''}${selected === id ? ' is-selected' : ''}`} aria-label={`${account.name}，${metricMeta.label} ${number(value)}${isRate || !provided ? '' : ' 次'}，发布 ${fmt(account.noteCount)} 篇。点击查看详情。`} aria-describedby={`local-chart-tip-${id}`} onClick={() => setSelected(current => current === id ? '' : id)}>
                <span className="column-value" style={{ bottom: `${height}%` }}>{number(value)}</span>
                {provided ? isRate
                  ? <span className="rate-dot" style={{ bottom: `${height}%`, '--dot-color': color[1] }} />
                  : <span className="column-fill" style={{ height: `${height}%`, '--bar-top': color[0], '--bar-bottom': color[1] }} />
                  : <span className="column-missing-mark" aria-hidden="true" />}
                <Tooltip account={account} metric={metric} value={number(value)} isRate={isRate} />
              </button>
            </div>
          })}</div>
        </div>
        <div className="chart-x-labels" style={{ '--account-count': sorted.length }}>{sorted.map(account => <div className="column-label" key={localIdentity(account)}><strong>{account.name}</strong><span>{fmt(account.noteCount)} 篇笔记</span></div>)}</div>
      </div>
      {allMissing ? <p className="chart-data-notice">当前指标均未提供，暂不绘制{isRate ? '数据点' : '柱形'}。</p> : null}
    </div>
    </div>
    <DataPane accounts={sorted} details={details} />
    <button type="button" className="account-data-toggle" data-action="toggle-account-data" aria-expanded={details} aria-controls="local-account-data-panel" onClick={onToggleDetails}>{details ? '收起详细数据' : '查看详细数据'}<span>›</span></button>
  </div>
  </>
}
