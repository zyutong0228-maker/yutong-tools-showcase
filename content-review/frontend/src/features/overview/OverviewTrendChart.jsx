import { formatWholeNumber } from '../../utils/numberFormat'
import { engagementRate } from '../../utils/businessRules'

function fmtNum(n) {
  return formatWholeNumber(n)
}

function fmtPct(n) {
  if (n == null || Number.isNaN(n)) return '暂无数据'
  return n.toFixed(1) + '%'
}

// 趋势总览双轨图：观看量柱（左轴）+ 互动率线（右轴）。
// 坐标、刻度、柱宽与防重叠避让规则经人工检查 M5 验收，仅换方向 A 配色与类名。
export default function OverviewTrendChart({ rows }) {
  if (!rows?.length) return null
  const data = rows.map(row => ({
    fullDate: row.date || '',
    date: row.date?.slice(5) || row.date,
    views: row.views || 0,
    likes: row.likes || 0,
    saves: row.saves || 0,
    comments: row.comments || 0,
    rate: engagementRate(row),
  }))
  const viewVals = data.map(d => d.views)
  const rateVals = data.map(d => (d.rate == null ? 0 : d.rate))
  const maxV = Math.max(...viewVals, 1)
  const avgV = Math.round(viewVals.reduce((sum, v) => sum + v, 0) / viewVals.length)
  const peakIdx = viewVals.indexOf(maxV)
  const step = [10, 20, 50, 100, 200, 250, 500, 1000, 2000, 5000, 10000].find(s => maxV / s <= 4) || 20000
  const niceMax = Math.ceil(maxV / step) * step
  const maxRate = Math.max(...rateVals, 0.1)
  const rStep = [1, 2, 5, 10, 20, 50, 100].find(s => maxRate / s <= 2) || 100
  const rateMax = Math.ceil(maxRate / rStep) * rStep

  const W = 1140
  const H = 305
  const L = 44
  const R = 46
  const T = 18
  const B = 34
  const plotW = W - L - R
  const plotH = H - T - B
  const slot = plotW / data.length
  const bw = Math.min(slot * 0.5, 56)
  const y = v => T + plotH - (v / niceMax) * plotH
  const yr = v => T + plotH - (v / rateMax) * plotH
  const many = data.length > 14
  const xStep = Math.ceil(data.length / 14)

  return (
    <div className="overview-trend-wrap">
      <svg className="overview-trend-svg" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="每日观看与互动率趋势">
        {[0, 1, 2, 3, 4].map(t => {
          const gv = Math.round((niceMax * t) / 4)
          const gy = y(gv)
          return (
            <g key={`grid-${t}`}>
              <line className="overview-trend-grid" x1={L} y1={gy} x2={W - R} y2={gy} />
              <text className="overview-trend-tick" x={L - 8} y={gy + 3} textAnchor="end">{fmtNum(gv)}</text>
            </g>
          )
        })}
        {[0, 1, 2].map(t => {
          const rv = (rateMax * t) / 2
          return (
            <text key={`rtick-${t}`} className="overview-trend-rate-tick" x={W - R + 8} y={yr(rv) + 3}>
              {`${Number.isInteger(rv) ? rv : rv.toFixed(1)}%`}
            </text>
          )
        })}
        <line className="overview-trend-axis" x1={L} y1={T + plotH} x2={W - R} y2={T + plotH} />
        <line className="overview-trend-avg-line" x1={L} y1={y(avgV)} x2={W - R} y2={y(avgV)} />
        <text className="overview-trend-avg-label" x={W - R - 2} y={y(avgV) - 4} textAnchor="end">日均 {fmtNum(avgV)}</text>
        {data.map((d, i) => {
          const bx = L + slot * i + (slot - bw) / 2
          const by = y(d.views)
          const bh = Math.max(plotH - (by - T), 2)
          const showVal = !many || i === peakIdx
          const showX = i % xStep === 0 || i === data.length - 1
          return (
            <g key={d.fullDate || i}>
              <title>{`${d.fullDate} 观看 ${fmtNum(d.views)} · 点赞 ${fmtNum(d.likes)} · 收藏 ${fmtNum(d.saves)} · 评论 ${fmtNum(d.comments)} · 互动率 ${fmtPct(d.rate)}`}</title>
              <rect
                className="overview-trend-bar"
                x={bx}
                y={by}
                width={bw}
                height={bh}
                rx={bw > 10 ? 4 : 2}
                fill={i === peakIdx ? '#3f5f9e' : '#a9bcdc'}
              />
              {showVal && (() => {
                // 互动率点会压住柱顶数值时，数值挪进柱体内部；放不下则保持原位（描边兜底）
                const dotY = yr(rateVals[i])
                const dotHitsValue = dotY > by - 19 && dotY < by - 2
                const vy = dotHitsValue && by + 14 <= T + plotH - 4 ? by + 14 : by - 7
                return <text className="overview-trend-bar-label" x={bx + bw / 2} y={vy} textAnchor="middle">{fmtNum(d.views)}</text>
              })()}
              {showX && <text className="overview-trend-x-label" x={bx + bw / 2} y={H - 8} textAnchor="middle">{d.date}</text>}
            </g>
          )
        })}
        <polyline
          points={data.map((d, i) => `${(L + slot * i + slot / 2).toFixed(1)},${yr(rateVals[i]).toFixed(1)}`).join(' ')}
          fill="none"
          stroke="#c47f17"
          strokeWidth="2"
          strokeLinejoin="round"
          strokeLinecap="round"
        />
        {!many && data.map((d, i) => {
          const cx = L + slot * i + slot / 2
          const cy = yr(rateVals[i])
          const barTop = y(d.views)
          // 参照复盘看板趋势图的标签级联：
          // 1. 默认放点位上方，若压到柱顶/柱顶数值区 → 2. 改放点位下方（允许压柱体，白描边保证可读）
          // 3. 下方出绘图区（互动率近 0 贴底）→ 挪到柱顶数值上方；都不够放才省略，不强行叠印、不做左右摆放
          const hitsTopZone = cy - 8 + 3 >= barTop - 18 && cy - 8 - 8 <= barTop + 2
          let ly = cy - 8
          let below = false
          if (hitsTopZone) {
            if (cy + 5 >= barTop + 2 && cy + 16 <= T + plotH + 17) { ly = cy + 13; below = true }
            else if (barTop - 28 >= T) { ly = barTop - 20 }
            else { ly = null }
          }
          const onBar = below || (ly !== null && cy - 4 > barTop + 2)
          return (
            <g key={`rate-${d.fullDate || i}`}>
              <circle cx={cx} cy={cy} r="3" fill="#c47f17" stroke="#fff" strokeWidth="1.5" />
              {ly !== null && (
                <text className={`overview-trend-rate-label${onBar ? ' overview-trend-rate-label--below' : ''}`} x={cx} y={ly} textAnchor="middle">{fmtPct(d.rate)}</text>
              )}
            </g>
          )
        })}
      </svg>
    </div>
  )
}
