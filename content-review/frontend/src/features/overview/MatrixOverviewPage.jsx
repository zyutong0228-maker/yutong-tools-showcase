import { useEffect, useMemo, useRef, useState } from 'react'
import { buildOverviewModel } from './overviewModel.js'
import OverviewTrendChart from './OverviewTrendChart.jsx'
import { shouldShowTrendWindowHint } from './trendWindowHint.js'
import './MatrixOverviewPage.css'
import { getMatrixOverview, requestKeys } from '../../application/services'
import { useAsyncResource } from '../../application/useAsyncResource'
import { formatWholeNumber } from '../../utils/numberFormat'
import { AGGREGATED_ENGAGEMENT_LABEL } from '../../utils/businessRules'
import {
  Button,
  Checkbox,
  EmptyState,
  PageHeader,
  SegmentedControl,
  Skeleton,
  StatusDot,
  Tabs,
} from '../../components/ui/index.js'

const TIME_RANGES = [
  { key: 7, label: '近7天' },
  { key: 14, label: '近14天' },
  { key: 30, label: '近30天' },
  { key: 365, label: '全部' },
]

const TIME_RANGE_OPTIONS = TIME_RANGES.map(tr => ({ value: tr.key, label: tr.label }))

const ACCOUNT_TABS = [
  { value: 'all', label: '全部账号' },
  { value: 'leading', label: '本期高互动' },
]

const STATUS_TONE_BY_KEY = {
  high: 'good',
  low: 'warn',
}

function fmtNum(n) {
  return formatWholeNumber(n)
}

function fmtPct(n) {
  if (n == null || Number.isNaN(n)) return '暂无数据'
  return n.toFixed(1) + '%'
}

function MatrixOverviewPage({ accounts: propAccounts, setPage, routeState, onRouteStateChange }) {
  const [timeRange, setTimeRange] = useState(() => routeState?.period === 'all' ? 365 : Number.parseInt(routeState?.period || '7d', 10))
  const [accountTab, setAccountTab] = useState(routeState?.tab || 'all')
  const matrixResource = useAsyncResource(
    requestKeys.matrix({ accountIds: (propAccounts || []).map(account => account.id), period: 'all' }),
    ({ signal, force }) => getMatrixOverview({ signal, force }),
    0,
  )
  const accounts = useMemo(() => propAccounts || [], [propAccounts])
  const notes = useMemo(() => matrixResource.data?.notes || [], [matrixResource.data])
  const dailyTrend = useMemo(() => matrixResource.data?.dailyTrend || [], [matrixResource.data])
  const loading = matrixResource.status === 'loading'
  const error = matrixResource.status === 'error' ? matrixResource.error?.userMessage || '请稍后重试' : null

  // 账号多选：默认全选；账号选择仅为页面内状态，不写入 URL
  const [selectedAccountIds, setSelectedAccountIds] = useState(() => (propAccounts || []).map(account => account.id))
  const [accountPickerOpen, setAccountPickerOpen] = useState(false)
  const accountPickerRef = useRef(null)

  // 账号列表变化时保留仍存在的已选项；一个都不剩时回到全选
  useEffect(() => {
    setSelectedAccountIds(prev => {
      const kept = prev.filter(id => accounts.some(account => String(account.id) === String(id)))
      return kept.length > 0 ? kept : accounts.map(account => account.id)
    })
  }, [accounts])

  // 点击面板外部收起
  useEffect(() => {
    if (!accountPickerOpen) return
    const onMouseDown = (event) => {
      if (accountPickerRef.current && !accountPickerRef.current.contains(event.target)) {
        setAccountPickerOpen(false)
      }
    }
    document.addEventListener('mousedown', onMouseDown)
    return () => document.removeEventListener('mousedown', onMouseDown)
  }, [accountPickerOpen])

  const selectedIdSet = useMemo(() => new Set(selectedAccountIds.map(String)), [selectedAccountIds])
  const selectedAccounts = useMemo(
    () => accounts.filter(account => selectedIdSet.has(String(account.id))),
    [accounts, selectedIdSet],
  )
  const selectedNotes = useMemo(
    () => notes.filter(note => selectedIdSet.has(String(note.account_id))),
    [notes, selectedIdSet],
  )
  const selectedDailyTrend = useMemo(
    () => dailyTrend.filter(row => selectedIdSet.has(String(row.account_id))),
    [dailyTrend, selectedIdSet],
  )

  const accountPickerLabel = useMemo(() => {
    if (accounts.length === 0 || selectedAccountIds.length >= accounts.length) return '全部账号'
    if (selectedAccountIds.length <= 2) return selectedAccounts.map(account => account.name).join('、')
    return `已选 ${selectedAccountIds.length} 个账号`
  }, [accounts, selectedAccountIds, selectedAccounts])

  const toggleAccount = (id) => {
    setSelectedAccountIds(prev => {
      const checked = prev.some(pid => String(pid) === String(id))
      if (checked) {
        if (prev.length <= 2) return prev // 至少保留两个账号
        return prev.filter(pid => String(pid) !== String(id))
      }
      return [...prev, id]
    })
  }

  const selectAllAccounts = () => {
    setSelectedAccountIds(accounts.map(account => account.id))
  }

  // 清空保底：保留前两个账号（账号不足两个时退化为全选）
  const clearAccounts = () => {
    if (accounts.length > 0) setSelectedAccountIds(accounts.slice(0, 2).map(account => account.id))
  }

  useEffect(() => {
    setTimeRange(routeState?.period === 'all' ? 365 : Number.parseInt(routeState?.period || '7d', 10))
    setAccountTab(routeState?.tab || 'all')
  }, [routeState])

  const changeTimeRange = (value) => {
    setTimeRange(value)
    onRouteStateChange?.({ period: value === 365 ? 'all' : `${value}d` })
  }

  const changeAccountTab = (value) => {
    setAccountTab(value)
    onRouteStateChange?.({ tab: value })
  }

  const {
    notesNoDate,
    metrics,
    accountStats,
    topNotes,
    topicOpportunities,
    opportunityDateRange,
    trendSummary,
    rangeAnchorLabel,
  } = useMemo(() => {
    return buildOverviewModel(selectedNotes, selectedDailyTrend, selectedAccounts, timeRange)
  }, [selectedNotes, selectedDailyTrend, selectedAccounts, timeRange])

  const showTrendWindowHint = useMemo(
    () => shouldShowTrendWindowHint({ allNotes: notes, selectedNotes, timeRange }),
    [notes, selectedNotes, timeRange],
  )

  const rankSummary = useMemo(() => {
    const validStats = accountStats.filter(s => s.notesCount > 0)
    if (validStats.length === 0) return null
    const validRateStats = validStats.filter(s => s.engagementRate !== null)

    const byViews = [...validStats].sort((a, b) => b.views - a.views)[0]
    const byRate = [...validRateStats].sort((a, b) => b.engagementRate - a.engagementRate)[0] || null
    const byStability = [...validRateStats].sort((a, b) => {
      const aScore = a.notesCount * Math.min(a.engagementRate, 5)
      const bScore = b.notesCount * Math.min(b.engagementRate, 5)
      return bScore - aScore
    })[0] || null

    return { byViews, byRate, byStability }
  }, [accountStats])

  const displayedAccountStats = accountStats.filter(s => {
    if (accountTab === 'leading') return s.statusKey !== 'inactive'
    if (accountTab === 'optimize') return s.statusKey === 'low' || s.statusKey === 'inactive'
    return true
  })

  // 展示层排序：全部账号按观看量降序，本期高互动按互动率降序；待激活固定沉底
  const activeAccountStats = displayedAccountStats.filter(s => s.statusKey !== 'inactive')
  const inactiveAccountStats = displayedAccountStats.filter(s => s.statusKey === 'inactive')
  if (accountTab === 'leading') {
    activeAccountStats.sort((a, b) => (b.engagementRate ?? -1) - (a.engagementRate ?? -1))
  } else {
    activeAccountStats.sort((a, b) => (b.views || 0) - (a.views || 0))
  }

  // 「全部账号」页签下待激活账号默认折叠，点击展开/收起
  const [showInactiveAccounts, setShowInactiveAccounts] = useState(false)
  const canFoldInactive = accountTab === 'all' && inactiveAccountStats.length > 0
  const visibleAccountStats = canFoldInactive && !showInactiveAccounts
    ? activeAccountStats
    : [...activeAccountStats, ...inactiveAccountStats]

  const overviewMetrics = [
    {
      label: '总观看量',
      value: fmtNum(metrics.totalViews),
      icon: (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6-10-6-10-6Z" />
          <circle cx="12" cy="12" r="3" />
        </svg>
      ),
    },
    {
      label: '总互动量',
      value: fmtNum(metrics.totalInteraction),
      icon: (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.6l-1-1a5.5 5.5 0 0 0-7.8 7.8l1 1L12 21l7.8-7.6 1-1a5.5 5.5 0 0 0 0-7.8Z" />
        </svg>
      ),
    },
    {
      label: AGGREGATED_ENGAGEMENT_LABEL,
      value: fmtPct(metrics.avgEngagementRate),
      icon: (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M4 19V5" />
          <path d="M4 19h16" />
          <path d="m7 15 3-3 3 2 5-7" />
        </svg>
      ),
    },
    {
      label: '发布笔记数',
      value: metrics.publishedCount,
      unit: '篇',
      icon: (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
          <path d="M14 2v6h6" />
          <path d="M8 13h8" />
          <path d="M8 17h6" />
        </svg>
      ),
    },
  ]

  if (loading) {
    return (
      <div className="overview-page">
        <PageHeader title="综合数据" />
        <section className="overview-metrics" aria-label="指标加载中">
          {[0, 1, 2, 3].map(idx => (
            <div key={idx} className="overview-kpi-card">
              <Skeleton width={36} height={36} />
              <div className="overview-kpi-body">
                <Skeleton width={64} height={14} />
                <Skeleton width={82} height={24} />
              </div>
            </div>
          ))}
        </section>
        <section className="overview-card overview-skel-card">
          <Skeleton width={110} height={16} />
          <Skeleton width="100%" height={200} />
        </section>
        <section className="overview-card overview-skel-card">
          <Skeleton width={110} height={16} />
          <Skeleton width="100%" height={36} />
          <Skeleton width="100%" height={36} />
          <Skeleton width="100%" height={36} />
        </section>
      </div>
    )
  }

  if (error) {
    return (
      <div className="overview-page">
        <PageHeader title="综合数据" />
        <EmptyState
          kind="error"
          title="数据加载失败"
          description={error}
          action={
            <Button variant="secondary" onClick={() => matrixResource.reload()}>
              重新加载
            </Button>
          }
        />
      </div>
    )
  }

  const maxTopViews = Math.max(...topNotes.map(n => n.views || 0), 1)

  return (
    <div className="overview-page">
      <PageHeader
        title="综合数据"
        actions={
          <div className="overview-header-tools">
            <div className="overview-picker" ref={accountPickerRef}>
              <button
                type="button"
                className="ui-select__trigger overview-picker-trigger"
                aria-expanded={accountPickerOpen}
                onClick={() => setAccountPickerOpen(v => !v)}
                title={accountPickerLabel}
              >
                <span className="ui-select__value">{accountPickerLabel}</span>
                <svg className="ui-select__chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="m6 9 6 6 6-6" />
                </svg>
              </button>
              {accountPickerOpen && (
                <div className="overview-picker-menu" role="dialog" aria-label="选择账号">
                  <div className="overview-picker-actions">
                    <button type="button" className="ui-link" onClick={selectAllAccounts}>全选</button>
                    <button type="button" className="ui-link" onClick={clearAccounts} title="清空后保底保留前两个账号">清空</button>
                  </div>
                  <div className="overview-picker-list">
                    {accounts.map(account => {
                      const checked = selectedIdSet.has(String(account.id))
                      const isLastSelected = checked && selectedAccountIds.length <= 2
                      return (
                        <div
                          key={account.id}
                          className={`overview-picker-item${isLastSelected ? ' is-disabled' : ''}`}
                          title={isLastSelected ? '至少保留两个账号' : undefined}
                        >
                          <Checkbox
                            checked={checked}
                            disabled={isLastSelected}
                            onChange={() => toggleAccount(account.id)}
                            label={<span className="overview-picker-name">{account.name}</span>}
                          />
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}
            </div>
            <SegmentedControl
              options={TIME_RANGE_OPTIONS}
              value={timeRange}
              onChange={changeTimeRange}
              label="时间范围"
            />
          </div>
        }
      />

      <p className="overview-range-hint">
        按笔记发布日期统计{rangeAnchorLabel ? `，当前数据期截至 ${rangeAnchorLabel}` : ''}，缺少发布日期的笔记不计入当前范围
        {notesNoDate.length > 0 && `（${notesNoDate.length} 篇缺日期）`}
      </p>

      {/* 1. 4 项指标 */}
      <section className="overview-metrics">
        {overviewMetrics.map(metric => (
          <article key={metric.label} className="overview-kpi-card">
            <span className="overview-kpi-icon" aria-hidden="true">{metric.icon}</span>
            <div className="overview-kpi-body">
              <span className="overview-kpi-label">{metric.label}</span>
              <span className="overview-kpi-val-wrap">
                <span className="overview-kpi-val">{metric.value}</span>
                {metric.unit && <span className="overview-kpi-unit">{metric.unit}</span>}
              </span>
            </div>
          </article>
        ))}
      </section>

      {/* 2. 本期核心结论 */}
      <section className="overview-conclusion">
        <span className="overview-conclusion-label">本期核心结论</span>
        <div className="overview-conclusion-items">
          <span className="overview-conclusion-item">
            观看领先 <strong>{rankSummary?.byViews?.name || '暂无账号'} {fmtNum(rankSummary?.byViews?.views || 0)}</strong>
          </span>
          <span className="overview-conclusion-item">
            互动率最高 <strong>{rankSummary?.byRate?.name || '暂无账号'} {fmtPct(rankSummary?.byRate?.engagementRate || 0)}</strong>
          </span>
          <span className="overview-conclusion-item">
            发布数前列 <strong>{rankSummary?.byStability?.name || '暂无账号'} {rankSummary?.byStability?.notesCount || 0} 篇</strong>
          </span>
        </div>
      </section>

      {/* 3. 趋势总览（DOM 顺序在账号表现之前，桌面与手机一致） */}
      <section className="overview-card overview-trend-card">
        <div className="overview-card-head">
          <h3 className="overview-card-title">趋势总览</h3>
          <span className="overview-card-caption">按笔记发布日期统计</span>
        </div>
        {trendSummary.length > 0 ? (
          <>
            <div className="overview-trend-legend">
              <span className="overview-trend-lg"><span className="overview-trend-lg-bar" />观看量（当天发布笔记累计）</span>
              <span className="overview-trend-lg"><span className="overview-trend-lg-line" />互动率</span>
            </div>
            <OverviewTrendChart rows={trendSummary} />
            {showTrendWindowHint && (
              <p className="overview-trend-foot">趋势图显示近 365 天</p>
            )}
          </>
        ) : (
          <p className="overview-empty-text">暂无趋势数据</p>
        )}
      </section>

      {/* 4. 账号表现 */}
      <section className="overview-card overview-accounts-card">
        <div className="overview-card-head">
          <h3 className="overview-card-title">账号表现</h3>
        </div>
        <div className="overview-tabs-wrap">
          <Tabs
            tabs={ACCOUNT_TABS}
            value={accountTab}
            onChange={changeAccountTab}
            label="账号表现筛选"
          />
        </div>
        {accountStats.length > 0 ? (
          <div className="overview-table-wrap">
            <table className="ui-table overview-table">
              <thead>
                <tr>
                  <th>账号<span className="overview-table-count">（共 {displayedAccountStats.length} 个账号）</span></th>
                  <th>发布</th>
                  <th>观看</th>
                  <th>互动</th>
                  <th>互动率</th>
                  <th>收藏</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                {visibleAccountStats.map(s => (
                  <tr key={s.id}>
                    <td>
                      <span className="overview-table-acc-name" title={s.name}>{s.name}</span>
                    </td>
                    <td>{s.notesCount}</td>
                    <td>{fmtNum(s.views)}</td>
                    <td>{fmtNum(s.interaction)}</td>
                    <td>{fmtPct(s.engagementRate)}</td>
                    <td>{fmtNum(s.saves)}</td>
                    <td>
                      <StatusDot tone={STATUS_TONE_BY_KEY[s.statusKey] || 'neutral'}>{s.status}</StatusDot>
                    </td>
                  </tr>
                ))}
                {canFoldInactive && (
                  <tr className="overview-inactive-row">
                    <td colSpan={7}>
                      <button
                        type="button"
                        className="ui-link"
                        onClick={() => setShowInactiveAccounts(v => !v)}
                      >
                        {showInactiveAccounts ? '收起待激活账号' : `还有 ${inactiveAccountStats.length} 个账号待激活，点击展开`}
                      </button>
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="overview-empty-text">暂无账号数据</p>
        )}
      </section>

      {/* 5. 下半区：TOP 内容 | 选题机会（外框齐平，TOP 内部 5 条紧凑排上方、底下留白） */}
      <div className="overview-bottom-grid">
        <section className="overview-card overview-top-card">
          <div className="overview-card-head">
            <h3 className="overview-card-title">TOP 内容</h3>
          </div>
          {topNotes.length > 0 ? (
            <div className="overview-top-list">
              {topNotes.map((note, idx) => {
                const accName = accounts.find(a => String(a.id) === String(note.account_id))?.name || `账号${note.account_id}`
                const barPct = Math.max(Math.round(((note.views || 0) / maxTopViews) * 100), 4)
                return (
                  <div key={note.id || idx} className="overview-top-row">
                    <span className="overview-top-rank">{idx + 1}</span>
                    <div className="overview-top-main">
                      <div className="overview-top-head">
                        <span className="overview-top-title" title={note.title || '无标题'}>{note.title || '无标题'}</span>
                        <span className="overview-top-meta">{accName} · {note.publish_date || '无日期'}</span>
                      </div>
                      <div className="overview-top-barline">
                        <div className="overview-top-track">
                          <div className="overview-top-fill" style={{ width: `${barPct}%` }} />
                        </div>
                        <span className="overview-top-views"><strong>{fmtNum(note.views)}</strong> 阅读</span>
                        <span className="overview-top-sub">赞 {fmtNum(note.likes)} · 藏 {fmtNum(note.saves)} · 评 {fmtNum(note.comments)} · 率 {fmtPct(note.rate)}</span>
                      </div>
                    </div>
                    <span className="overview-top-action">
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => setPage?.('notes', { accountId: note.account_id, noteId: note.id })}
                      >
                        内容库
                      </Button>
                    </span>
                  </div>
                )
              })}
            </div>
          ) : (
            <p className="overview-empty-text">暂无 TOP 内容</p>
          )}
        </section>

        <section className="overview-card overview-opp-card">
          <div className="overview-card-head">
            <h3 className="overview-card-title">选题机会</h3>
          </div>
          <p className="overview-opp-scope">
            本页已选 {selectedAccounts.length} 个账号 · {metrics.publishedCount} 篇笔记<br />
            {opportunityDateRange}
          </p>
          <details className="overview-opp-method">
            <summary>分析依据：固定规则，非 AI 分析</summary>
            <p>根据本页账号多选与时间范围计算，不跟随左侧当前账号。多个账号的笔记合并计算篇均值，不按账号分别比较。</p>
            <p>近 7 / 14 / 30 天以所选账号最新笔记的发布日期为截止日；无有效发布日期的笔记不参与。收藏数与阅读数缺失时按 0 参与上述篇均值计算；账号互动率仅使用阅读大于 0 且互动数据完整的样本。</p>
            <p>提示由固定阈值触发，建议为预设文案，未分析正文、封面或账号定位，需结合原笔记核实。</p>
          </details>
          {topicOpportunities.length > 0 ? (
            <div className="overview-opp-list">
              {topicOpportunities.map((opp, idx) => (
                <div key={idx} className="overview-opp-item">
                  <div className="overview-opp-item-title">{opp.title}</div>
                  <div className="overview-opp-item-line">
                    <span className="overview-opp-item-label">依据：</span>{opp.reason}
                  </div>
                  <div className="overview-opp-item-line">
                    <span className="overview-opp-item-label">建议：</span>{opp.action}
                  </div>
                  <details className="overview-opp-method">
                    <summary>查看触发规则</summary>
                    <p>{opp.rule}</p>
                  </details>
                </div>
              ))}
            </div>
          ) : (
            <p className="overview-empty-text">当前范围未触发选题提示规则，不代表没有选题机会。</p>
          )}
        </section>
      </div>
    </div>
  )
}

export default MatrixOverviewPage
