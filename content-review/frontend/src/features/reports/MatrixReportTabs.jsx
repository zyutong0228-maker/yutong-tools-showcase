import _MaterialLevelHelp from "../../components/MaterialLevelHelp.jsx"
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Chart } from "chart.js"
import { buildMatrixMarkdown, buildMatrixPlainText } from "../../utils/weeklyReport/matrixReport"

import { formatWholeNumber } from "../../utils/numberFormat"
import { aggregateMetrics } from "../../utils/businessRules"
import { Button, Dialog, Tabs, useToast } from "../../components/ui/index.js"

function formatNumber(n) {
  if (n === null || n === undefined) return '暂无数据'
  return formatWholeNumber(n, '暂无数据')
}

function formatWan(n) {
  if (n === null || n === undefined) return '暂无数据'
  return formatWholeNumber(n, '暂无数据')
}

function formatPercentOne(value) {
  if (value === null || value === undefined || value === '') return '暂无数据'
  const num = Number(value)
  if (!Number.isFinite(num)) return '暂无数据'
  return `${num.toFixed(1)}%`
}

function compactTitle(title, max = 12) {
  if (!title) return '暂无内容'
  const normalized = String(title).replace(/\s+/g, '')
  if (normalized.length <= max) return normalized
  return `${normalized.slice(0, max)}…`
}

function inferContentPattern(title) {
  const text = String(title || '')
  if (/[?？]|怎么|如何|为什么|有没有|能不能/.test(text)) return '问题判断型选题'
  if (/差距|排队|信号|天赋|开始/.test(text)) return '痛点识别型标题'
  if (/日常|精神|老师|妈妈|孩子/.test(text)) return '人物场景型内容'
  return '高阅读标题结构'
}

function getInitial(name) {
  if (!name) return '?'
  return name.trim().charAt(0)
}

function getAvatarColor(name) {
  const colors = ['#2a5ee8', '#1677ff', '#06b6d4', '#10b981', '#84cc16', '#f59e0b', '#f97316', '#ef4444', '#8b5cf6', '#ec4899']
  let hash = 0
  for (let i = 0; i < (name || '').length; i++) hash = name.charCodeAt(i) + ((hash << 5) - hash)
  return colors[Math.abs(hash) % colors.length]
}

function ExportModal({ report, aiReport, activeVersion, periodLabel, frozenMarkdown, onClose }) {
  const toast = useToast()
  const [activeTab, setActiveTab] = useState('markdown')
  const [feedback, setFeedback] = useState('')
  const copyRequest = useRef(0)
  const markdown = frozenMarkdown ?? (activeVersion === 'ai' && aiReport ? aiReport : buildMatrixMarkdown(report, periodLabel))
  const plainText = frozenMarkdown ?? (activeVersion === 'ai' && aiReport ? aiReport : buildMatrixPlainText(report, periodLabel))

  const copy = async () => {
    const request = ++copyRequest.current
    const content = activeTab === 'markdown' ? markdown : activeTab === 'plain' ? plainText : ''
    if (!content) {
      setFeedback('暂无可复制内容')
      return
    }
    try {
      await navigator.clipboard.writeText(content)
      if (request === copyRequest.current) setFeedback('已复制到剪贴板')
    } catch {
      if (request === copyRequest.current) setFeedback('复制失败，请手动复制')
    }
  }

  const handlePrint = () => {
    onClose()
    setTimeout(() => {
      window.print()
      toast({ message: '已打开打印窗口', tone: 'info' })
    }, 200)
  }

  return (
    <Dialog open title="导出矩阵周报" wide closable={false} onClose={onClose}
      actions={<><Button type="button" onClick={onClose}>关闭</Button>{activeTab !== 'pdf' && <Button type="button" variant="primary" onClick={copy}>复制</Button>}</>}>
      <div className="weekly-export-dialog">
        <div className="export-tabs"><Tabs
          tabs={[{ value: 'markdown', label: 'Markdown' }, { value: 'plain', label: '纯文字' }, { value: 'pdf', label: 'PDF' }]}
          value={activeTab}
          onChange={value => { copyRequest.current += 1; setActiveTab(value); setFeedback('') }}
          label="导出格式"
          idPrefix="weekly-export"
        /></div>
        {activeTab !== 'pdf' ? (
          <pre className="export-preview">{activeTab === 'markdown' ? markdown : plainText}</pre>
        ) : (
          <div className="export-pdf-panel">
            <p>将调用浏览器打印功能，您可选择「保存为 PDF」。</p>
            <Button type="button" variant="primary" onClick={handlePrint}>打印 / 保存 PDF</Button>
          </div>
        )}
        {feedback && <p className="weekly-export-feedback" role="status">{feedback}</p>}
      </div>
    </Dialog>
  )
}

const TABS = [
  { key: 'overview', label: '总览' },
  { key: 'hits', label: '爆款分布' },
  { key: 'opportunities', label: '内容机会' },
  { key: 'accounts', label: '账号对比' },
  { key: 'actions', label: '下周重点动作' },
]

const TIER_META = {
  top: { label: '头部', color: '#10b981', bg: 'rgba(16, 185, 129, 0.1)', desc: '阅读量与互动率双高' },
  stable: { label: '稳定', color: '#2a5ee8', bg: 'rgba(42, 94, 232, 0.1)', desc: '表现平稳，维持节奏' },
  needsImprovement: { label: '待提升', color: '#f59e0b', bg: 'rgba(245, 158, 11, 0.1)', desc: '需优化标题或封面' },
  risk: { label: '风险', color: '#ef4444', bg: 'rgba(239, 68, 68, 0.1)', desc: '活跃度或质量偏低' },
}

function TrustFootnote({ label, claims = [], limitations = [] }) {
  if (claims.length === 0 && limitations.length === 0) return null
  const claimText = claims.slice(0, 2).map(claim => claim.text).filter(Boolean).join('；')
  const limitationText = limitations.join('；')
  return (
    <div className="matrix-trust-footnote" title={limitationText || claimText}>
      <span>{label}</span>
      {claimText && <p>{claimText}</p>}
      {limitations.length > 0 && <em>证据限制 {limitations.length} 条</em>}
    </div>
  )
}

function MetricIcon({ type }) {
  const icons = {
    users: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2" />
        <circle cx="9" cy="7" r="4" />
        <path d="M23 21v-2a4 4 0 0 0-3-3.87" />
        <path d="M16 3.13a4 4 0 0 1 0 7.75" />
      </svg>
    ),
    eye: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6-10-6-10-6Z" />
        <circle cx="12" cy="12" r="3" />
      </svg>
    ),
    message: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
      </svg>
    ),
    percent: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <line x1="19" y1="5" x2="5" y2="19" />
        <circle cx="6.5" cy="6.5" r="2.5" />
        <circle cx="17.5" cy="17.5" r="2.5" />
      </svg>
    ),
    fire: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-1.5-4.5-1.5-4.5S7.5 7.5 6 9c-2 2.5-2 5.5-2 7 0 4.418 3.582 8 8 8s8-3.582 8-8c0-1.5-.5-3.5-2-5.5-1.5-2-3-2.5-3-2.5s-.5 2.5-1.5 4.5c-.5 1-1 1.62-1 3a2.5 2.5 0 0 0 2.5 2.5" />
      </svg>
    ),
    alert: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
        <line x1="12" y1="9" x2="12" y2="13" />
        <line x1="12" y1="17" x2="12.01" y2="17" />
      </svg>
    ),
    target: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <circle cx="12" cy="12" r="10" />
        <circle cx="12" cy="12" r="6" />
        <circle cx="12" cy="12" r="2" />
      </svg>
    ),
    grid: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <rect x="3" y="3" width="7" height="7" rx="1" />
        <rect x="14" y="3" width="7" height="7" rx="1" />
        <rect x="3" y="14" width="7" height="7" rx="1" />
        <rect x="14" y="14" width="7" height="7" rx="1" />
      </svg>
    ),
    heart: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 0 0-7.8 7.8l1 1L12 21l7.8-7.6 1-1a5.5 5.5 0 0 0 0-7.8z" />
      </svg>
    ),
    play: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <polygon points="8 5 19 12 8 19 8 5" />
      </svg>
    ),
    trend: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <polyline points="3 17 9 11 13 15 21 7" />
        <polyline points="15 7 21 7 21 13" />
      </svg>
    ),
  }
  return icons[type] || icons.eye
}

function AccountAvatar({ name }) {
  const color = useMemo(() => getAvatarColor(name), [name])
  return <span className="matrix-account-avatar" style={{ background: color }}>{getInitial(name)}</span>
}

function TierBadge({ tier }) {
  const meta = TIER_META[tier] || TIER_META.stable
  return <span className="matrix-tier-badge" style={{ color: meta.color, background: meta.bg }}>{meta.label}</span>
}

function useChartCleanup(chartRef) {
  useEffect(() => () => {
    if (chartRef.current) {
      chartRef.current.destroy()
      chartRef.current = null
    }
  }, [chartRef])
}

function TierDistributionChart({ accountTiers }) {
  const canvasRef = useRef(null)
  const chartRef = useRef(null)
  useChartCleanup(chartRef)

  const data = useMemo(() => [
    { key: 'top', label: '头部', value: accountTiers.top?.length || 0, color: '#10b981' },
    { key: 'stable', label: '稳定', value: accountTiers.stable?.length || 0, color: '#2a5ee8' },
    { key: 'needsImprovement', label: '待提升', value: accountTiers.needsImprovement?.length || 0, color: '#f59e0b' },
    { key: 'risk', label: '风险', value: accountTiers.risk?.length || 0, color: '#ef4444' },
  ], [accountTiers])

  const total = useMemo(() => data.reduce((s, d) => s + d.value, 0), [data])

  useLayoutEffect(() => {
    if (!canvasRef.current) return
    if (chartRef.current) chartRef.current.destroy()
    chartRef.current = new Chart(canvasRef.current, {
      type: 'doughnut',
      data: {
        labels: data.map(d => d.label),
        datasets: [{
          data: data.map(d => d.value),
          backgroundColor: data.map(d => d.color),
          borderWidth: 0,
          hoverOffset: 3,
        }],
      },
      options: {
        animation: window.matchMedia('print').matches ? false : undefined,
        responsive: true,
        maintainAspectRatio: false,
        cutout: '72%',
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (ctx) => {
                const v = ctx.raw || 0
                const pct = total > 0 ? ((v / total) * 100).toFixed(1) : 0
                return `${ctx.label}: ${v} (${pct}%)`
              },
            },
          },
        },
      },
    })
  }, [data, total])

  return (
    <div className="matrix-chart-card">
      <div className="matrix-chart-header">
        <div className="matrix-chart-name">账号分层分布</div>
      </div>
      <div className="matrix-doughnut-box">
        <canvas ref={canvasRef} />
        {total === 0 && <div className="matrix-chart-empty">暂无数据</div>}
        {total > 0 && (
          <div className="matrix-doughnut-center">
            <span className="matrix-doughnut-total">{total}</span>
            <span className="matrix-doughnut-label">账号</span>
          </div>
        )}
      </div>
      <div className="matrix-doughnut-legend">
        {data.map(d => (
          <div className="matrix-legend-item" key={d.key}>
            <span className="matrix-legend-dot" style={{ background: d.color }} />
            <span className="matrix-legend-label">{d.label}</span>
            <span className="matrix-legend-value">{d.value}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

function HitsBarChart({ topNotes, title = '阅读量 TOP5' }) {
  const canvasRef = useRef(null)
  const chartRef = useRef(null)
  useChartCleanup(chartRef)

  const data = useMemo(() => {
    return (topNotes || []).slice(0, 5).map(n => ({
      label: n.title?.length > 8 ? `${n.title.slice(0, 8)}…` : n.title || '无标题',
      value: n.views || 0,
    }))
  }, [topNotes])
  const maxValue = useMemo(() => Math.max(0, ...data.map(d => Number(d.value) || 0)), [data])
  const chartInsights = useMemo(() => {
    const notes = (topNotes || []).slice(0, 5)
    const topNote = notes[0] || null
    const bestCcrNote = notes.reduce((best, note) => {
      const current = Number(note.ccr)
      const bestValue = Number(best?.ccr)
      if (!Number.isFinite(current)) return best
      if (!best || !Number.isFinite(bestValue) || current > bestValue) return note
      return best
    }, null)
    const accountMap = new Map()
    notes.forEach(note => {
      const name = note.accountName || '未知账号'
      accountMap.set(name, (accountMap.get(name) || 0) + 1)
    })
    const topAccount = Array.from(accountMap.entries()).sort((a, b) => b[1] - a[1])[0]
    const pattern = topNote ? inferContentPattern(topNote.title || bestCcrNote?.title) : '当前证据不足'

    return {
      topNote,
      bestCcrNote,
      pattern,
      topAccount: topAccount ? { name: topAccount[0], count: topAccount[1] } : null,
    }
  }, [topNotes])

  const topLabelsPlugin = useMemo(() => ({
    id: 'topLabels',
    afterDatasetsDraw(chart) {
      const { ctx } = chart
      ctx.save()
      ctx.font = '600 11px Inter, system-ui, sans-serif'
      ctx.fillStyle = '#0f4aa5'
      ctx.textAlign = 'center'
      ctx.textBaseline = 'bottom'
      chart.data.datasets.forEach((dataset, i) => {
        const meta = chart.getDatasetMeta(i)
        meta.data.forEach((bar, idx) => {
          const value = dataset.data[idx]
          if (value == null) return
          ctx.fillText(formatWholeNumber(value), bar.x, bar.y - 4)
        })
      })
      ctx.restore()
    },
  }), [])

  useLayoutEffect(() => {
    if (!canvasRef.current) return
    if (chartRef.current) chartRef.current.destroy()
    chartRef.current = new Chart(canvasRef.current, {
      type: 'bar',
      data: {
        labels: data.map(d => d.label),
        datasets: [{
          label: '阅读量',
          data: data.map(d => d.value),
          backgroundColor: '#1d4ed8',
          borderRadius: 4,
          barThickness: 30,
          maxBarThickness: 34,
          categoryPercentage: 0.56,
        }],
      },
      options: {
        animation: window.matchMedia('print').matches ? false : undefined,
        responsive: true,
        maintainAspectRatio: false,
        layout: {
          padding: { top: 8, right: 6, bottom: 0, left: 0 },
        },
        scales: {
          x: { grid: { display: false }, ticks: { font: { size: 10 }, color: '#6b7280', maxRotation: 0, minRotation: 0 } },
          y: { beginAtZero: true, suggestedMax: maxValue ? Math.ceil(maxValue * 1.14) : undefined, grid: { color: '#e5e7eb' }, ticks: { font: { size: 10 }, color: '#6b7280', padding: 4 } },
        },
        plugins: {
          legend: { display: false },
          tooltip: { callbacks: { label: ctx => `阅读 ${formatWholeNumber(ctx.raw)}` } },
        },
      },
      plugins: [topLabelsPlugin],
    })
  }, [data, maxValue, topLabelsPlugin])

  return (
    <div className="matrix-chart-card matrix-hits-chart-card">
      <div className="matrix-chart-header">
        <div className="matrix-chart-name">{title}</div>
      </div>
      <div className="matrix-hits-chart-layout">
        <div className="matrix-hits-chart-main">
          <div className="matrix-bar-box matrix-hits-bar-box">
            <canvas ref={canvasRef} />
            {data.length === 0 && <div className="matrix-chart-empty">暂无高阅读内容数据</div>}
          </div>
        </div>
        <div className="matrix-hits-insights">
          <div className="matrix-hits-insights-head">
            <span>可复用模式洞察</span>
          </div>
          <div className="matrix-hits-insight-row">
            <span className="matrix-hits-insight-icon blue"><MetricIcon type="users" /></span>
            <div className="matrix-hits-insight-meta">
              <span>最强账号</span>
              <b>{chartInsights.topAccount?.name || '暂无账号'}</b>
              <em>贡献 {chartInsights.topAccount ? `${chartInsights.topAccount.count} 篇进入 TOP5` : '暂无高阅读内容'}</em>
            </div>
          </div>
          <div className="matrix-hits-insight-row">
            <span className="matrix-hits-insight-icon green"><MetricIcon type="play" /></span>
            <div className="matrix-hits-insight-meta">
              <span>标题模式</span>
              <b>{chartInsights.pattern}</b>
              <em>{chartInsights.topNote ? `来自《${compactTitle(chartInsights.topNote.title, 18)}》` : '当前证据不足'}</em>
            </div>
          </div>
          <div className="matrix-hits-insight-row">
            <span className="matrix-hits-insight-icon amber"><MetricIcon type="trend" /></span>
            <div className="matrix-hits-insight-meta">
              <span>下周建议</span>
              <b>{chartInsights.topNote ? '优先拆解当前高阅读样本' : '继续积累 TOP 样本'}</b>
              <em>{chartInsights.bestCcrNote ? `封面点击率 ${formatPercentOne(chartInsights.bestCcrNote.ccr)}` : '当前证据不足'}</em>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

function RankMedal({ rank }) {
  if (rank === 1) return <span className="matrix-rank-medal gold">1</span>
  if (rank === 2) return <span className="matrix-rank-medal silver">2</span>
  if (rank === 3) return <span className="matrix-rank-medal bronze">3</span>
  return <span className="matrix-rank-num">{rank}</span>
}

function ActionCard({ action, idx }) {
  const fallbackPriority = idx === 0 ? 'P0' : idx === 1 ? 'P1' : 'P2'
  const priority = action.priority || (action.claimType === 'verification' ? '待验证' : fallbackPriority)
  const priorityClass = priority === 'P0' ? 'p0' : priority === 'P1' ? 'p1' : 'p2'
  const deadline = action.deadline || '未设置日期'
  return (
    <div className={`matrix-action-row ${priorityClass}`}>
      <div className="matrix-action-priority">
        <span className={`matrix-action-tag ${priorityClass}`}>{priority}</span>
      </div>
      <div className="matrix-action-main">
        <div className="matrix-action-title">
          {action.direction}
          <span className="matrix-action-deadline">{deadline}</span>
        </div>
        <div className="matrix-action-desc">{action.description || '根据本周矩阵表现安排执行动作。'}</div>
        {action.example && <div className="matrix-action-outcome"><span>预期结果：</span>{action.example}</div>}
      </div>
    </div>
  )
}

function MiniKpiStrip({ items }) {
  return (
    <div className="matrix-mini-kpi-strip">
      {items.map(item => (
        <div className="matrix-mini-kpi" key={item.label}>
          <span>{item.label}</span>
          <strong>{item.value}</strong>
          {item.hint && <em>{item.hint}</em>}
        </div>
      ))}
    </div>
  )
}

function AccountComparisonTab({ report, sortBy }) {
  const { accountTiers } = report

  const allAccounts = useMemo(() => {
    const list = []
    Object.entries(accountTiers || {}).forEach(([tier, items]) => {
      items.forEach(acc => list.push({ ...acc, tier }))
    })
    return list
  }, [accountTiers])

  const maxViews = useMemo(() => Math.max(1, ...allAccounts.map(a => a.totalViews || 0)), [allAccounts])
  const maxEng = useMemo(() => Math.max(0.1, ...allAccounts.map(a => a.avgEng || 0)), [allAccounts])
  const topAccount = allAccounts.slice().sort((a, b) => (b.totalViews || 0) - (a.totalViews || 0))[0]
  const bestEngAccount = allAccounts.slice().sort((a, b) => (b.avgEng || 0) - (a.avgEng || 0))[0]
  const totalNotes = allAccounts.reduce((sum, acc) => sum + Number(acc.noteCount || 0), 0)
  const totalViews = allAccounts.reduce((sum, acc) => sum + Number(acc.totalViews || 0), 0)

  return (
    <div className="matrix-tab-body matrix-unified-grid12">
      <section className="matrix-grid-span-12">
        <MiniKpiStrip items={[
          { label: '参与账号', value: `${allAccounts.length} 个`, hint: '本周纳入对比' },
          { label: '总发布', value: `${totalNotes} 篇`, hint: '矩阵内容供给' },
          { label: '总阅读', value: formatWan(totalViews), hint: '账号贡献合计' },
          { label: '阅读领先', value: topAccount?.name || '-', hint: topAccount ? formatWan(topAccount.totalViews) : '暂无数据' },
          { label: '互动领先', value: bestEngAccount?.name || '-', hint: bestEngAccount?.avgEng != null ? `${bestEngAccount.avgEng.toFixed(1)}%` : '暂无数据' },
        ]} />
      </section>

      <section className="matrix-grid-span-6">
        <TierDistributionChart accountTiers={accountTiers} />
      </section>
      <section className="matrix-grid-span-6">
        <div className="matrix-summary-card matrix-equal-card">
          <div className="matrix-card-header">
            <div className="matrix-card-title">对比摘要</div>
            <div className="matrix-card-subtitle">判断强弱账号和处置方向</div>
          </div>
          <div className="matrix-account-summary-list">
            <div><span>加码对象</span><strong>{topAccount?.name || '暂无'}</strong><em>阅读贡献最高，适合承接重点选题。</em></div>
            <div><span>效率样本</span><strong>{bestEngAccount?.name || '暂无'}</strong><em>互动效率领先，适合拆解标题和结构。</em></div>
            <div><span>调整对象</span><strong>{(accountTiers?.risk || [])[0]?.name || '暂无高风险账号'}</strong><em>关注发布节奏、点击和互动承接。</em></div>
          </div>
        </div>
      </section>

      <section className="matrix-grid-span-12">
        <div className="matrix-table-card">
          <div className="matrix-card-header">
            <div className="matrix-card-title">账号趋势对比</div>
            <div className="matrix-card-subtitle">用阅读贡献和互动效率判断加码优先级</div>
          </div>
          <div className="matrix-trend-compare-list">
            {allAccounts
              .slice()
              .sort((a, b) => (b.totalViews || 0) - (a.totalViews || 0))
              .slice(0, 6)
              .map(acc => (
                <div className="matrix-trend-compare-row" key={acc.id || acc.name}>
                  <span className="matrix-trend-account"><AccountAvatar name={acc.name} />{acc.name}</span>
                  <div className="matrix-trend-bar-group">
                    <span>阅读</span>
                    <div className="matrix-mini-bar-wrap"><div className="matrix-mini-bar" style={{ width: `${(acc.totalViews / maxViews) * 100}%` }} /></div>
                    <em>{formatWan(acc.totalViews)}</em>
                  </div>
                  <div className="matrix-trend-bar-group">
                    <span>互动</span>
                    <div className="matrix-mini-bar-wrap"><div className="matrix-mini-bar orange" style={{ width: `${Math.min(100, (acc.avgEng / maxEng) * 100)}%` }} /></div>
                    <em>{acc.avgEng != null ? `${acc.avgEng.toFixed(1)}%` : '暂无数据'}</em>
                  </div>
                </div>
              ))}
            {allAccounts.length === 0 && <div className="matrix-empty-row">暂无账号数据</div>}
          </div>
        </div>
      </section>

      <section className="matrix-grid-span-12">
        <div className="matrix-table-card">
          <div className="matrix-card-header">
            <div className="matrix-card-title">账号表现对比表</div>
            <div className="matrix-card-subtitle">多维指标横向对比</div>
          </div>
          <div className="matrix-table-scroll">
            <div className="matrix-compare-table">
              <div className="matrix-compare-thead">
                <div className="matrix-compare-tr">
                  <span>排名</span>
                  <span>账号</span>
                  <span>发布数</span>
                  <span>总阅读</span>
                  <span>阅读占比</span>
                  <span>互动率</span>
                  <span>互动强度</span>
                  <span>分层</span>
                </div>
              </div>
              <div className="matrix-compare-tbody">
                {allAccounts
                  .sort((a, b) => {
                    let av, bv
                    if (sortBy === 'views') { av = a.totalViews || 0; bv = b.totalViews || 0 }
                    else if (sortBy === 'engagement') { av = a.avgEng || 0; bv = b.avgEng || 0 }
                    else if (sortBy === 'notes') { av = a.noteCount || 0; bv = b.noteCount || 0 }
                    else { av = a.engagementScore || 0; bv = b.engagementScore || 0 }
                    return bv - av
                  })
                  .map((acc, idx) => (
                    <div className="matrix-compare-tr" key={acc.id || acc.name}>
                      <span><RankMedal rank={idx + 1} /></span>
                      <span className="matrix-compare-name">
                        <AccountAvatar name={acc.name} />
                        <span>{acc.name}</span>
                      </span>
                      <span>{acc.noteCount || 0}</span>
                      <span className="num">{formatNumber(acc.totalViews)}</span>
                      <span className="matrix-compare-bar-cell">
                        <div className="matrix-mini-bar-wrap">
                          <div className="matrix-mini-bar" style={{ width: `${(acc.totalViews / maxViews) * 100}%` }} />
                        </div>
                      </span>
                      <span className="num">{acc.avgEng != null ? `${acc.avgEng.toFixed(1)}%` : '暂无数据'}</span>
                      <span className="matrix-compare-bar-cell">
                        <div className="matrix-mini-bar-wrap">
                          <div className="matrix-mini-bar orange" style={{ width: `${Math.min(100, (acc.avgEng / maxEng) * 100)}%` }} />
                        </div>
                      </span>
                      <span><TierBadge tier={acc.tier} /></span>
                    </div>
                  ))}
              </div>
            </div>
          </div>
        </div>
      </section>
    </div>
  )
}

function HitDistributionTab({ report }) {
  const { topNotes, trustContext } = report
  const hitBriefs = useMemo(() => {
    const notes = (topNotes || []).slice(0, 5)
    if (!notes.length) return null

    const topNote = notes[0]
    const bestCcrNote = notes.reduce((best, note) => {
      const current = Number(note.ccr)
      const bestValue = Number(best?.ccr)
      if (!Number.isFinite(current)) return best
      if (!best || !Number.isFinite(bestValue) || current > bestValue) return note
      return best
    }, null)
    const accountMap = new Map()
    notes.forEach(note => {
      const name = note.accountName || '未知账号'
      accountMap.set(name, (accountMap.get(name) || 0) + 1)
    })
    const topAccount = Array.from(accountMap.entries()).sort((a, b) => b[1] - a[1])[0]

    return [
      { icon: 'grid', tone: 'blue', label: '本周信号', value: '', meta: '' },
      { icon: 'eye', tone: 'indigo', label: '阅读峰值', value: formatNumber(topNote.views), meta: `来自《${compactTitle(topNote.title, 18)}》` },
      { icon: 'target', tone: 'blue', label: '最高封面点击率', value: bestCcrNote ? formatPercentOne(bestCcrNote.ccr) : '暂无数据', meta: `来自《${compactTitle(bestCcrNote?.title, 18)}》` },
      { icon: 'heart', tone: 'green', label: '最受欢迎账号', value: topAccount ? topAccount[0] : '-', meta: topAccount ? `贡献 ${topAccount[1]} 篇进入 TOP5` : '' },
    ]
  }, [topNotes])

  return (
    <div className="matrix-tab-body matrix-hits-grid">
      <section className="matrix-grid-span-12">
        <div className="matrix-table-card matrix-hit-table-card">
          <div className="matrix-card-header">
            <div className="matrix-card-title">TOP 内容明细</div>
            <span className="matrix-hit-badge">按阅读量排序</span>
          </div>
          <div className="matrix-table-scroll">
            <div className="matrix-hit-detail-table">
              <div className="matrix-hit-detail-thead">
                <div className="matrix-hit-detail-tr">
                  <span>排名</span>
                  <span>内容标题</span>
                  <span>来源账号</span>
                  <span>阅读</span>
                  <span>赞</span>
                  <span>藏</span>
                  <span>评</span>
                  <span>封面点击率</span>
                </div>
              </div>
              <div className="matrix-hit-detail-tbody">
                {(topNotes || []).map((note, idx) => (
                  <div className="matrix-hit-detail-tr" key={note.id || idx}>
                    <span><RankMedal rank={idx + 1} /></span>
                    <span className="matrix-hit-detail-title" title={note.title}>{note.title}</span>
                    <span className="matrix-hit-detail-account" title={note.accountName}>{note.accountName}</span>
                    <span className="num">{formatNumber(note.views)}</span>
                    <span className="num">{formatNumber(note.likes)}</span>
                    <span className="num">{formatNumber(note.saves)}</span>
                    <span className="num">{formatNumber(note.comments)}</span>
                    <span className="num">{formatPercentOne(note.ccr)}</span>
                  </div>
                ))}
                {(topNotes || []).length === 0 && <div className="matrix-empty-row">暂无 TOP 内容数据</div>}
              </div>
            </div>
          </div>
          {hitBriefs && (
            <div className="matrix-hit-brief-strip">
              <div className="matrix-hit-brief-list">
                {hitBriefs.map(item => (
                  <div className="matrix-hit-brief-item" key={item.label}>
                    <span className={`matrix-hit-brief-icon ${item.tone || ''}`}><MetricIcon type={item.icon} /></span>
                    <div className="matrix-hit-brief-text">
                      <span>{item.label}</span>
                      {item.value && <strong>{item.value}</strong>}
                      <em>{item.meta}</em>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
          <TrustFootnote
            label="TOP 内容事实"
            claims={(trustContext?.facts || []).filter(claim => claim.noteIds.length > 0)}
            limitations={trustContext?.limitations || []}
          />
        </div>
      </section>

      <section className="matrix-grid-span-12">
        <HitsBarChart topNotes={topNotes} title="TOP 内容阅读量 TOP5" />
      </section>
    </div>
  )
}

function useOpportunityGroups(report) {
  const { contentOpportunities, accountTiers, topNotes } = report
  const topAccounts = accountTiers?.top || []

  const enrichedOpportunities = useMemo(() => {
    const base = (contentOpportunities || []).map(o => ({
      ...o,
      type: o.claimType === 'verification' ? '待验证方向' : o.claimType === 'inference' ? '合理推测' : '候选机会',
      evidence: o.evidence || (o.note ? `参考笔记阅读 ${formatNumber(o.note.views)}` : '基于账号整体表现'),
    }))
    const derived = topAccounts.slice(0, 2).map(acc => ({
      accountName: acc.name,
      direction: `${acc.name} 本期互动率领先，可作为同类选题的小范围测试对象`,
      type: '头部候选',
      evidence: `互动率 ${acc.avgEng != null ? `${acc.avgEng.toFixed(1)}%` : '暂无数据'}，总阅读 ${formatNumber(acc.totalViews)}`,
    }))
    return [...base, ...derived]
  }, [contentOpportunities, topAccounts])

  const templates = useMemo(() => buildTemplatesFromTopNotes(topNotes), [topNotes])

  return {
    enrichedOpportunities,
    templates,
  }
}

function buildTemplatesFromTopNotes(topNotes) {
  const map = new Map()
  ;(topNotes || []).forEach(note => {
    const name = inferContentPattern(note.title)
    const current = map.get(name) || { name, count: 0, views: 0, saves: 0, records: [], example: note.title || '无标题' }
    const views = Number(note.views || 0)
    const saves = Number(note.saves || 0)
    current.count += 1
    current.views += views
    current.saves += saves
    current.records.push(note)
    if (views > current.bestViews || current.bestViews == null) {
      current.bestViews = views
      current.example = note.title || '无标题'
    }
    map.set(name, current)
  })
  return Array.from(map.values())
    .sort((a, b) => b.views - a.views)
    .slice(0, 3)
    .map(item => {
      const aggregate = aggregateMetrics(item.records, 1)
      const avgEng = aggregate.engagement_rate === null ? '样本不足' : `${aggregate.engagement_rate.toFixed(1)}%`
      const avgSave = item.views > 0 ? `${((item.saves / item.views) * 100).toFixed(1)}%` : '样本不足'
      return {
        name: item.name,
        scene: `来自 ${item.count} 篇 TOP 排序样本`,
        avgEng,
        avgSave,
        evidence: `互动率 ${avgEng} · 收藏率 ${avgSave}`,
        example: `《${compactTitle(item.example, 22)}》`,
      }
    })
}

function ReusableContentTemplates({ templates, onUnavailable }) {
  return (
    <div className="matrix-table-card">
      <div className="matrix-card-header">
        <div className="matrix-card-title">可复用内容结构模板</div>
        <div className="matrix-card-subtitle">高互动/高收藏模板</div>
      </div>
      <div className="matrix-table-scroll">
        <div className="matrix-template-table">
          <div className="matrix-template-thead">
            <div className="matrix-template-tr">
              <span>内容结构模板</span>
              <span>适用场景</span>
              <span>互动率依据</span>
              <span>收藏率依据</span>
              <span>代表内容示例</span>
              <span>操作</span>
            </div>
          </div>
          <div className="matrix-template-tbody">
            {templates.map((t, idx) => (
              <div className="matrix-template-tr" key={idx}>
                <span className="matrix-template-name"><span className="matrix-template-idx">{idx + 1}</span>{t.name}</span>
                <span>{t.scene}</span>
                <span className="num">{t.avgEng}</span>
                <span className="num">{t.avgSave}</span>
                <span className="matrix-template-example" title={t.example}>{t.example}</span>
                <span>
                  <button type="button" className="matrix-template-link" onClick={() => onUnavailable?.('查看示例功能暂未开放')}>
                    查看示例
                  </button>
                </span>
              </div>
            ))}
            {templates.length === 0 && <div className="matrix-empty-row">当前证据不足</div>}
            </div>
        </div>
      </div>
      {templates.length > 0 && (
        <button type="button" className="matrix-opp-pool-more" onClick={() => onUnavailable?.('查看更多模板功能开发中')}>
          查看更多模板 ({templates.length})
        </button>
      )}
    </div>
  )
}

function ContentOpportunityTab({ report, onUnavailable }) {
  const { conclusion, trustContext } = report
  const { enrichedOpportunities, templates } = useOpportunityGroups(report)
  const accountCount = new Set(enrichedOpportunities.map(item => item.accountName).filter(Boolean)).size
  const topicExamples = enrichedOpportunities.slice(0, 3).map((item, idx) => ({
    priority: idx === 0 ? 'P0' : idx === 1 ? 'P1' : 'P2',
    label: item.accountName || '矩阵机会',
    desc: item.direction,
    tags: [item.type || '候选方向', item.claimType === 'verification' ? '待验证' : '有数据依据'],
  }))
  const opportunityInsight = trustContext?.inferences?.[0]?.text || conclusion || '当前证据不足，暂不生成内容机会判断。'

  return (
    <div className="matrix-tab-body matrix-unified-grid12">
      <section className="matrix-grid-span-12">
        <div className="matrix-opportunity-alert">
          <span className="matrix-insight-icon"><MetricIcon type="fire" /></span>
          <strong>{opportunityInsight}</strong>
        </div>
      </section>

      <section className="matrix-grid-span-7">
        <div className="matrix-table-card matrix-opp-pool-card">
          <div className="matrix-card-header">
            <div className="matrix-card-title">内容机会池</div>
            <div className="matrix-card-subtitle">优先进入下周排期的选题方向</div>
          </div>
          <div className="matrix-opp-pool-body">
            <div className="matrix-opp-pool-metrics">
              <div className="matrix-opp-pool-metric">
                <span className="matrix-opp-pool-value">{enrichedOpportunities.length || '暂无'}</span>
                <span className="matrix-opp-pool-label">条候选机会</span>
              </div>
              <div className="matrix-opp-pool-metric">
                <span className="matrix-opp-pool-value">{topicExamples.length || '暂无'}</span>
                <span className="matrix-opp-pool-label">个待验证方向</span>
              </div>
              <div className="matrix-opp-pool-metric">
                <span className="matrix-opp-pool-value">{accountCount || '暂无'}</span>
                <span className="matrix-opp-pool-label">涉及账号</span>
              </div>
            </div>
            <div className="matrix-opp-pool-list">
              {enrichedOpportunities.slice(0, 4).map((item, idx) => (
                <div className="matrix-opp-pool-item" key={`${item.accountName || 'scope'}-${item.direction || idx}`}>
                  <span className="matrix-opp-pool-num">{idx + 1}</span>
                  <div className="matrix-opp-pool-info">
                    <div className="matrix-opp-pool-direction">{item.accountName ? `「${item.accountName}」` : '矩阵机会'}{item.direction}</div>
                    <div className="matrix-opp-pool-evidence">{item.evidence || '基于当前周期数据，仍需下周期验证'}</div>
                  </div>
                </div>
              ))}
              {enrichedOpportunities.length === 0 && <div className="matrix-empty-row">当前证据不足</div>}
            </div>
            {enrichedOpportunities.length > 0 && (
              <button type="button" className="matrix-opp-pool-more" onClick={() => onUnavailable?.('查看全部机会功能开发中')}>
                查看全部机会 ({enrichedOpportunities.length})
              </button>
            )}
          </div>
          <TrustFootnote
            label="推测与验证方向"
            claims={[...(trustContext?.inferences || []), ...(trustContext?.verifications || [])]}
            limitations={trustContext?.limitations || []}
          />
        </div>
      </section>

      <section className="matrix-grid-span-5">
        <div className="matrix-table-card matrix-equal-card">
          <div className="matrix-card-header">
            <div className="matrix-card-title">高潜选题方向</div>
            <div className="matrix-card-subtitle">按价值与可行性排序</div>
          </div>
          <div className="matrix-topic-list">
            {topicExamples.map((item, idx) => (
              <div className="matrix-topic-item" key={`${item.label}-${idx}`}>
                <span className={`matrix-topic-priority ${item.priority.toLowerCase()}`}>{item.priority}</span>
                <div>
                  <strong>{item.label}</strong>
                  <p>{item.desc}</p>
                  <div className="matrix-topic-tags">
                    {item.tags.map(tag => <span key={tag}><_MaterialLevelHelp>{tag}</_MaterialLevelHelp></span>)}
                  </div>
                </div>
              </div>
            ))}
            {topicExamples.length === 0 && <div className="matrix-empty-row">当前证据不足</div>}
          </div>
        </div>
      </section>

      <section className="matrix-grid-span-12">
        <ReusableContentTemplates templates={templates} onUnavailable={onUnavailable} />
      </section>
    </div>
  )
}

function SummaryInsightStrip({ conclusion }) {
  return (
    <div className="matrix-insight-strip">
      <span className="matrix-insight-icon"><MetricIcon type="fire" /></span>
      <strong>{conclusion || '当前证据不足，暂不生成矩阵判断。'}</strong>
    </div>
  )
}

function DecisionSummaryCards({ report }) {
  const topCount = report.accountTiers?.top?.length || 0
  const riskCount = report.accountTiers?.risk?.length || 0
  const actionCount = report.nextActions?.length || 0
  const stableCount = report.accountTiers?.stable?.length || 0
  const total = Math.max(1, (report.accountTiers?.top?.length || 0) + (report.accountTiers?.stable?.length || 0) + (report.accountTiers?.needsImprovement?.length || 0) + (report.accountTiers?.risk?.length || 0))
  const healthPct = Math.round(((topCount + stableCount) / total) * 100)

  const cards = [
    { label: '头部账号', value: topCount, hint: '本期表现领先', icon: 'target' },
    { label: '健康占比', value: `${healthPct}%`, hint: '头部+稳定账号', icon: 'percent' },
    { label: '主要风险', value: riskCount, hint: '需复盘调整账号', icon: 'alert' },
    { label: '优化建议', value: actionCount, hint: '条重点建议', icon: 'message' },
  ]

  return (
    <div className="matrix-brief-grid">
      {cards.map(card => (
        <div className="matrix-brief-card" key={card.label}>
          <span className="matrix-brief-icon"><MetricIcon type={card.icon} /></span>
          <div>
            <span>{card.label}</span>
            <strong>{card.value}</strong>
            <em>{card.hint}</em>
          </div>
        </div>
      ))}
    </div>
  )
}

function NextActionsTab({ report }) {
  const { nextActions, contentOpportunities, accountTiers, conclusion, trustContext } = report
  const riskAccounts = accountTiers?.risk || []

  return (
    <div className="matrix-tab-body matrix-actions-grid12">
      <section className="matrix-grid-span-12">
        <SummaryInsightStrip conclusion={conclusion} />
      </section>

      <section className="matrix-grid-span-12">
        <DecisionSummaryCards report={report} />
      </section>

      <section className="matrix-grid-span-12">
        <div className="matrix-table-card matrix-action-main-card">
          <div className="matrix-card-header">
            <div className="matrix-card-title">下周重点动作清单</div>
            <div className="matrix-card-subtitle">按优先级排序，明确目标账号与预期结果</div>
          </div>
          <div className="matrix-action-list">
            {(nextActions || []).map((action, idx) => (
              <ActionCard action={action} idx={idx} key={idx} />
            ))}
            {(nextActions || []).length === 0 && <div className="matrix-empty-row">暂无动作数据</div>}
          </div>
          <TrustFootnote
            label="下周验证方向"
            claims={trustContext?.verifications || []}
            limitations={trustContext?.limitations || []}
          />
        </div>
      </section>

      <section className="matrix-grid-span-6">
        <div className="matrix-table-card matrix-balanced-card">
          <div className="matrix-card-header">
            <div className="matrix-card-title">内容机会池</div>
            <div className="matrix-card-subtitle">优先转入下周排期</div>
          </div>
          <div className="matrix-topic-list">
            {(contentOpportunities || []).slice(0, 3).map((item, idx) => (
              <div className="matrix-topic-item" key={`${item.accountName || 'scope'}-${item.direction || idx}`}>
                <span>{idx + 1}</span>
                <div>
                  <strong>{item.accountName || '矩阵机会'}</strong>
                  <p>{item.direction}</p>
                </div>
              </div>
            ))}
            {(contentOpportunities || []).length === 0 && <div className="matrix-empty-row">当前证据不足</div>}
          </div>
        </div>
      </section>

      <section className="matrix-grid-span-6">
        <div className="matrix-table-card matrix-balanced-card">
          <div className="matrix-card-header">
            <div className="matrix-card-title">风险预警</div>
            <div className="matrix-card-subtitle">下周优先处理</div>
          </div>
          <div className="matrix-risk-warning-list">
            {riskAccounts.slice(0, 3).map((acc, idx) => (
              <div className="matrix-risk-warning" key={acc.id || acc.name}>
                <span>{idx + 1}</span>
                <strong>{acc.name}</strong>
                <em>优先处理</em>
              </div>
            ))}
            {riskAccounts.length === 0 && (
              <div className="matrix-risk-warning calm">
                <span>1</span>
                <strong>暂无高风险账号</strong>
                <em>保持监测</em>
              </div>
            )}
          </div>
        </div>
      </section>
    </div>
  )
}

export { formatNumber, ExportModal, TABS, AccountComparisonTab, HitDistributionTab, ContentOpportunityTab, NextActionsTab }
