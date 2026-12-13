import TopNotes from './TopNotes.jsx'
import DashboardActions from './DashboardActions.jsx'
import { buildTrendSeries, getTrendDrillRange, chooseTrendGrain, sortTrendNotes, TREND_GRAINS } from './trendSeries.js'
import TrendAccountPicker from './TrendAccountPicker.jsx'
import TrendComparison from './TrendComparison.jsx'
import TrendDetails from './TrendDetails.jsx'
import { buildCompareModel } from './compareModel.js'
import { buildTrendWindow } from './trendWindow.js'
import { mapNoteToTrendRow, COMPARE_METRICS, getDiagnosisStatusTag, normalizeInsightText, summarizeInsightText, OverflowTooltip, buildInsightSections } from "./DashboardPresentation.jsx"
import { useEffect, useMemo, useRef, useState } from "react"

import './Dashboard.css'
import './DashboardPreviewParity.css'
import './DashboardSummary.css'
import TrendChart from '../../components/TrendChart'
import { DashboardTaskBanner, InsightHistoryMenu, getAiConfirmationFacts, getAiConfirmationDetail } from './DashboardAi.jsx'
import { Button, ChipToggleGroup, Delta, Dialog, Drawer, EmptyState, PageHeader, SegmentedControl, Skeleton, StatusDot, TextInput, useToast } from '../../components/ui/index.js'
import { useGenerationTask } from '../../application/useGenerationTask.js'
import { previewGeneration } from '../../application/generation.js'
import { DATA_DISPLAY, formatPercentageValue, formatWholeNumber, toMetricNumber } from '../../utils/numberFormat'
import { hasContinuousWeeklyComparison } from '../../utils/trustMetrics'
import { engagementRate, interactionCount, weeklyCoverClickRatePercent } from '../../utils/businessRules'
import { calculatePeriodPercentChange, getDashboardPeriodState } from '../../utils/dashboardDataPeriods'
import { buildDashboardContentMetrics, formatDashboardDate, formatDashboardDateRange, getWeeklyComparisonReason } from "../../utils/dashboardKpiSemantics"
import { buildDashboardHeadline } from '../../utils/dashboardHeadline'
import { getDashboardBundle, requestKeys } from '../../application/services'
import { useAsyncResource } from '../../application/useAsyncResource'

function Dashboard({ accountId, accounts, setPage, dataVersion = 0, routeState, onRouteStateChange }) {
  const weeklyGeneration = useGenerationTask('single', accountId ? [Number(accountId)] : [])
  const isWeeklyRunning = weeklyGeneration.busy

  const showToast = useToast()

  const [trendAccounts, setTrendAccounts] = useState([])
  const [trendGrain, setTrendGrain] = useState('auto')
  const [trendDrill, setTrendDrill] = useState(null)
  const [trendMetric, setTrendMetric] = useState('exposure')
  const [trendSubMetrics, setTrendSubMetrics] = useState(['views', 'cover_click_rate'])
  const [interactionMode, setInteractionMode] = useState('total')
  const [trendCardMetric, setTrendCardMetric] = useState(null)
  const summaryTrendRef = useRef(null)
  const [trendRange, setTrendRange] = useState(() => routeState?.period === 'all' || routeState?.period === 'custom' ? routeState.period : `${Number.parseInt(routeState?.period || '7d', 10)}days`)
  const [showChartValues, setShowChartValues] = useState(false)
  const chartValuesDisabled = trendRange === 'all'
  const chartValuesEnabled = !chartValuesDisabled && showChartValues
  const [showTrendDetails, setShowTrendDetails] = useState(false)
  const trendRangeRef = useRef(trendRange)
  trendRangeRef.current = trendRange
  const [trendCustomStart, setTrendCustomStart] = useState(routeState?.from || '')
  const [trendCustomEnd, setTrendCustomEnd] = useState(routeState?.to || '')
  const [diagnosis, setDiagnosis] = useState(null)
  const [diagnosisLoading, setDiagnosisLoading] = useState(false)
  const [aiError, setAiError] = useState('')
  const [aiConfirmOpen, setAiConfirmOpen] = useState(false)
  const generation = useGenerationTask('insight', accountId ? [Number(accountId)] : [])
  const [localDiagnosis, setLocalDiagnosis] = useState(null)
  const insightCommand = useMemo(() => ({ requestId: crypto.randomUUID(), kind: 'insight', mode: 'local', accountIds: accountId ? [Number(accountId)] : [],
    period: { mode: routeState?.period === 'all' || routeState?.period === 'custom' ? 'custom' : routeState?.period === '30d' ? 'month' : routeState?.period === '14d' ? 'fortnight' : 'week', timezone: 'Asia/Shanghai',
      ...(routeState?.from ? { dateFrom: routeState.from } : {}), ...(routeState?.to ? { dateTo: routeState.to } : {}) }, configuration: {} }),
  [accountId, routeState?.period, routeState?.from, routeState?.to])
  useEffect(() => {
    setLocalDiagnosis(null)
    if (!accountId) return
    const controller = new AbortController()
    previewGeneration(insightCommand, controller.signal).then(value => setLocalDiagnosis(value.local.diagnosis)).catch(err => {
      if (!controller.signal.aborted) setAiError(err.userMessage || err.message)
    })
    return () => controller.abort()
  }, [accountId, insightCommand, dataVersion])
  const [aiPreflight, setAiPreflight] = useState(null)
  const currentInsightAccount = useRef(accountId)
  currentInsightAccount.current = accountId
  const [aiInsightDrawerOpen, setAiInsightDrawerOpen] = useState(false)
  const [aiGeneratedAt, setAiGeneratedAt] = useState('')
  const [showAccountManager, setShowAccountManager] = useState(false)
  const [compareMetric, setCompareMetric] = useState('views')
  const trendDetailsRef = useRef(null)
  const dashboardResource = useAsyncResource(
    accountId ? requestKeys.dashboardBundle(accountId) : null,
    ({ signal, force }) => getDashboardBundle(accountId, { signal, force }),
    dataVersion,
  )
  const { load: loadInsightTask, task: insightTask } = generation
  useEffect(() => {
    if (routeState?.taskId && routeState.taskId !== insightTask?.taskId) loadInsightTask(routeState.taskId).catch(() => {})
  }, [routeState?.taskId, loadInsightTask, insightTask?.taskId])
  useEffect(() => {
    setDiagnosisLoading(generation.busy)
    const task = generation.task
    if (!task || task.command.accountIds[0] !== Number(accountId)) return
    const result = task.result?.response || task.local?.response
    if (result?.diagnosis) {
      setDiagnosis({ ...result.diagnosis, source: result.ai_meta?.fallback_used ? 'local' : 'ai', ai_meta: result.ai_meta || null })
      setAiGeneratedAt(task.createdAt)
      setAiError(task.error?.userMessage || '')
    }
  }, [generation.task, generation.busy, accountId])

  useEffect(() => { setAiConfirmOpen(false); setAiPreflight(null) }, [accountId, routeState?.period, routeState?.from, routeState?.to])
  const data = dashboardResource.data?.dashboard || null
  const weeklyData = dashboardResource.data?.weekly || []
  const dashboardNotes = dashboardResource.data?.notes || []
  const accountNotes = dashboardNotes.filter(note => String(note.account_id) === String(accountId))
  const contentMetrics = buildDashboardContentMetrics(accountNotes, { topLimit: 3 })
  const dailyData = dashboardNotes.map(mapNoteToTrendRow)
  const loading = dashboardResource.status === 'loading'

  useEffect(() => {
    if (!routeState) return
    const nextRange = routeState.period === 'all' || routeState.period === 'custom'
      ? routeState.period
      : `${Number.parseInt(routeState.period, 10)}days`
    setTrendRange(nextRange)
    if (nextRange === 'all') setShowChartValues(false)
    setTrendCustomStart(routeState.from || '')
    setTrendCustomEnd(routeState.to || '')
  }, [routeState, trendAccounts.length])

  const changeTrendRange = (value) => {
    setTrendGrain('auto')
    setTrendDrill(null)
    setTrendRange(value)
    if (value === 'all') setShowChartValues(false)
    if (value !== 'custom') {
      const period = value === 'all' ? 'all' : `${Number.parseInt(value, 10)}d`
      onRouteStateChange?.({ period, from: '', to: '' })
    }
  }

  const changeCustomRange = (field, value) => {
    setTrendDrill(null)
    setTrendGrain('auto')
    if (field === 'from') setTrendCustomStart(value)
    else setTrendCustomEnd(value)
    const from = field === 'from' ? value : trendCustomStart
    const to = field === 'to' ? value : trendCustomEnd
    if (from && to && from <= to) {
      onRouteStateChange?.({ period: 'custom', from, to }, { replace: true })
    }
  }

  useEffect(() => {
    if (!accountId) return
    setTrendAccounts([accountId])
    setTrendDrill(null)
    setTrendGrain('auto')
    setShowTrendDetails(false)
    setShowChartValues(false)
    setTrendCardMetric(null)
    setShowAccountManager(false)
    setAiInsightDrawerOpen(false)
    setAiConfirmOpen(false)
    setAiError('')
  }, [accountId])

  useEffect(() => {
    if (!showTrendDetails) return
    const frame = requestAnimationFrame(() => {
      trendDetailsRef.current?.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' })
    })
    return () => cancelAnimationFrame(frame)
  }, [showTrendDetails])

  // 基于本地数据生成本地诊断

  if (loading) {
    return (
      <div className="dashboard-v2 dashboard-b3 dashboard-skeleton" aria-busy="true" aria-label="复盘看板加载中">
        <Skeleton width="180px" height={28} />
        <Skeleton width="72%" height={72} />
        <Skeleton height={104} />
        <Skeleton height={390} />
        <Skeleton height={260} />
      </div>
    )
  }

  if (!accountId) {
    return (
      <div className="dashboard-v2 dashboard-b3 dashboard-empty-account-select">
        <EmptyState
          kind="noAccount"
          title="请选择账号"
          description={<><span className="dashboard-empty-desktop">从左侧账号选择器选择一个账号后查看复盘看板。</span><span className="dashboard-empty-mobile">从顶部账号选择器选择一个账号后查看复盘看板。</span></>}
        />
      </div>
    )
  }

  if (dashboardResource.status === 'error') {
    return (
      <div className="dashboard-v2 dashboard-b3">
        <EmptyState
          kind="error"
          title="数据加载失败"
          description={dashboardResource.error?.userMessage || '请稍后重试'}
          action={<Button onClick={() => dashboardResource.reload()}>重新加载</Button>}
        />
      </div>
    )
  }

  if ((!data || !data.has_data) && accountNotes.length === 0) {
    return (
      <div className="dashboard-v2 dashboard-b3">
        <EmptyState
          kind="noData"
          title="暂无数据"
          description="请先导入笔记数据或录入周数据。"
          action={<Button onClick={() => setPage?.('import')}>去数据导入</Button>}
        />
      </div>
    )
  }

  const accountWeekly = weeklyData.filter(d => String(d.account_id) === String(accountId)).sort((a, b) => (b.week_date || '').localeCompare(a.week_date || ''))
  const hasWeeklyComparison = hasContinuousWeeklyComparison(accountWeekly[0], accountWeekly[1])
  const weeklyComparisonReason = getWeeklyComparisonReason(accountWeekly[0], accountWeekly[1])

  function aggregateWeeks(weeks) {
    if (!weeks || weeks.length === 0) return null
    const values = (key) => weeks.map(w => toMetricNumber(w[key])).filter(v => v !== null)
    const sum = (key) => {
      const nums = values(key)
      return nums.length ? nums.reduce((s, v) => s + v, 0) : null
    }
    const avg = (key) => {
      const nums = values(key)
      return nums.length ? nums.reduce((s, v) => s + v, 0) / nums.length : null
    }
    return {
      followers: sum('followers') === null ? null : Math.round(sum('followers')),
      views: sum('views') === null ? null : Math.round(sum('views')),
      total_likes: sum('total_likes') === null ? null : Math.round(sum('total_likes')),
      total_saves: sum('total_saves') === null ? null : Math.round(sum('total_saves')),
      total_comments: sum('total_comments') === null ? null : Math.round(sum('total_comments')),
      cover_click_rate: avg('cover_click_rate'),
    }
  }

  const w = aggregateWeeks(accountWeekly.slice(0, 1)) || {}
  const p = aggregateWeeks(accountWeekly.slice(1, 2)) || {}

  const _fcRaw = calculatePeriodPercentChange(w.followers, p.followers, hasWeeklyComparison)
  const _vcRaw = calculatePeriodPercentChange(w.views, p.views, hasWeeklyComparison)
  const _erRaw = engagementRate(w)

  const _ccrRaw = weeklyCoverClickRatePercent(w.cover_click_rate)
  const _lccrRaw = weeklyCoverClickRatePercent(p.cover_click_rate)
  const _ccrChange = hasWeeklyComparison && _ccrRaw !== null && _lccrRaw !== null ? _ccrRaw - _lccrRaw : null

  const formatMetricChange = (raw) => {
    if (raw === null || raw === undefined) return { text: '暂无对比', type: 'neutral' }
    const absRaw = Math.abs(Number(raw))
    if (Number(raw) === 0) return { text: '持平', type: 'neutral' }
    return { text: `${absRaw.toFixed(1)}%`, type: raw > 0 ? 'up' : 'down' }
  }

  const selectedTrendAccountIds = [accountId, ...trendAccounts.filter(id => id !== accountId)].filter(Boolean).slice(0, 10)
  const selectedTrendAccounts = selectedTrendAccountIds
    .map(id => accounts.find(acc => acc.id === id))
    .filter(Boolean)

  const trendWindow = buildTrendWindow(dailyData, selectedTrendAccountIds, trendRange, trendCustomStart, trendCustomEnd)
  const customRangeError = trendRange === 'custom' ? (!trendCustomStart || !trendCustomEnd ? '请选择完整日期' : trendCustomStart > trendCustomEnd ? '开始日期不能晚于结束日期' : '') : ''
  const getScopedTrendRows = id => trendWindow.getRowsForAccount(id).filter(row => !trendDrill || (row.week_date >= trendDrill.start && row.week_date <= trendDrill.end))
  const scopedTrendRows = sortTrendNotes(selectedTrendAccountIds.flatMap(getScopedTrendRows))
  const fullTrendRows = selectedTrendAccountIds.flatMap(id => trendWindow.getRowsForAccount(id))
  const effectiveTrendGrain = trendDrill ? 'note' : trendGrain === 'auto' ? chooseTrendGrain(fullTrendRows, trendRange) : trendGrain
  const getAccountChartRows = id => buildTrendSeries(getScopedTrendRows(id), effectiveTrendGrain)
  const currentChartDailyData = getAccountChartRows(accountId)
  const scopeStart = trendDrill?.start || trendWindow.start
  const scopeEnd = trendDrill?.end || trendWindow.end
  const compactTrendPeriod = scopeStart && scopeEnd ? `${scopeStart.replaceAll('-', '/')}–${(scopeStart.slice(0, 4) === scopeEnd.slice(0, 4) ? scopeEnd.slice(5) : scopeEnd).replaceAll('-', '/')}` : ''
  const trendScopeSummary = customRangeError ? '请选择有效日期' : compactTrendPeriod ? `${compactTrendPeriod} · ${scopedTrendRows.length}篇` : '暂无笔记'
  const trendScopeLabel = customRangeError ? '请选择有效的日期范围' : scopeStart && scopeEnd ? `${scopeStart} 至 ${scopeEnd} · ${scopedTrendRows.length} 篇笔记` : '当前范围暂无笔记'
  const drillIntoTrend = row => {
    if (!row.periodStart) return
    setTrendDrill(getTrendDrillRange(row, trendWindow.start, trendWindow.end))
  }

  const accountName = accounts.find(a => a.id === accountId)?.name || data?.account_name || ''
  const dashboardPeriods = getDashboardPeriodState(data?.report_period, contentMetrics.periodLabel)

  const SUB_METRIC_OPTIONS = {
    exposure: [
      { value: 'views', label: <><i className="dashboard-chip-bar" style={{ background: '#a9bcdc' }} />观看量</> },
      { value: 'cover_click_rate', label: <><i className="dashboard-chip-line" style={{ color: '#c47f17' }} />封面点击率</> },
    ],
    engagement_rate: [
      { value: 'engagement_rate', label: '互动率' },
    ],
  }

  // 如果还没有 diagnosis（缓存也未命中），用本地数据生成
  const currentDiagnosis = diagnosis || { ...(localDiagnosis || { judgment: '正在读取本地洞察', problem: '等待数据', reason: '按当前账号和周期核对事实', next_action: '稍后查看' }), source: 'local' }

  const handleAiDiagnosis = async () => {
    if (generation.busy || !accountId) return
    const command = { ...insightCommand, requestId: crypto.randomUUID(), mode: 'ai', sourceTaskId: generation.task?.taskId || null }
    try {
      const preview = await previewGeneration(command)
      if (currentInsightAccount.current !== accountId) return
      if (!preview.aiAllowed) { showToast('当前没有可分析笔记'); return }
      setAiPreflight({ command, preview }); setAiConfirmOpen(true)
    } catch (err) { showToast(err.userMessage || err.message) }
  }
  const handleCancelAiConfirm = () => setAiConfirmOpen(false)
  const handleStartAiDiagnosis = async () => {
    if (!aiPreflight || generation.busy) return
    setAiConfirmOpen(false)
    try {
      const task = await generation.start({ ...aiPreflight.command, confirmed: true, acceptLimited: true, preflightDigest: aiPreflight.preview.digest })
      if (task) onRouteStateChange?.({ taskId: task.taskId })
    } catch (err) { setAiError(err.userMessage || err.message) }
  }

  const selectTrendCard = (key) => {
    setTrendAccounts([accountId])
    setShowAccountManager(false)
    setTrendCardMetric(key)
    setTrendMetric(key === 'engagement_rate' ? 'engagement_rate' : 'exposure')
    setTrendSubMetrics([key])
    setCompareMetric(key)
  }

  const handleMetricChange = (metric) => {
    setTrendMetric(metric)
    setTrendCardMetric(null)
    setInteractionMode('total')
    const defaults = {
      exposure: ['views', 'cover_click_rate'],
      interaction: ['total_interaction'],
      engagement_rate: ['engagement_rate'],
    }
    setTrendSubMetrics(defaults[metric])
  }

  const handleInteractionMode = (mode) => {
    setInteractionMode(mode)
    setTrendCardMetric(null)
    setTrendSubMetrics(mode === 'split' ? ['total_likes', 'total_saves', 'total_comments'] : ['total_interaction'])
  }

  // ══════════════════════════════════════════
  // 优先动作：数据驱动的本周执行清单
  // ══════════════════════════════════════════
  const generatePriorityItems = () => {
    // 数据不足：本周无观看量，无法判断
    if (!w || !w.views) return []

    const actions = []
    let nextId = 1

    // 用近7天有非零观看的发布日期估算发布活跃度。
    const recentDaily = dailyData.filter(d => d.account_id === accountId)
    const allDates = [...new Set(recentDaily.map(d => d.week_date))].sort()
    const maxDate = allDates[allDates.length - 1] || ''
    let activeDays = 0
    if (maxDate) {
      const sevenDaysAgo = new Date(maxDate)
      sevenDaysAgo.setDate(sevenDaysAgo.getDate() - 7)
      const cutoff = sevenDaysAgo.toISOString().slice(0, 10)
      activeDays = new Set(recentDaily.filter(
        d => d.week_date >= cutoff && d.week_date <= maxDate && (d.views || 0) > 0
      ).map(d => d.week_date)).size
    }

    // 收藏相关计算
    const totalEngagement = interactionCount(w)
    const saveRate = w.views ? ((w.total_saves || 0) / w.views) * 100 : 0
    const saveRatio = totalEngagement !== null && totalEngagement > 0 ? (w.total_saves || 0) / totalEngagement : 0
    // dashboard 返回的 note 数据是格式化字符串（如 "1,234"），需清洗
    const parseFmtNum = (v) => {
      const n = parseInt(String(v || '0').replace(/,/g, ''), 10)
      return isNaN(n) ? 0 : n
    }
    const sNoteSaves = parseFmtNum(data?.saves_s)
    const sNoteLikes = parseFmtNum(data?.likes_s)

    // === 1. 封面点击率低 (P1) ===
    const hasLowCcr = _ccrRaw !== null && (_ccrRaw < 5 || _ccrChange < -3)
    if (hasLowCcr) {
      actions.push({
        id: nextId++, level: 'P1', score: 90,
        title: '测试2-3个新封面样式',
        reason: '封面点击率偏低，首屏吸引力不足',
        actionLabel: '改标题封面',
        actionType: 'notes',
      })
    }

    // === 2. 阅读量低 (P1) — 封面正常时才触发，避免与「改标题封面」重复 ===
    const hasLowViews = p.views > 0 && _vcRaw < -15
    if (!hasLowCcr && hasLowViews) {
      actions.push({
        id: nextId++, level: 'P1', score: 85,
        title: '优化低阅读笔记的标题封面',
        reason: '近7天观看低于账号均值，入口吸引力不足',
        actionLabel: '改标题封面',
        actionType: 'notes',
      })
    }

    // === 3. 收藏表现好 (P2) — 收紧条件 ===
    const hasGoodSaves = saveRate > 3 || saveRatio > 0.4 || (sNoteSaves > sNoteLikes && sNoteSaves >= 3)
    if (hasGoodSaves) {
      actions.push({
        id: nextId++, level: 'P2', score: 70,
        title: '提炼高收藏笔记的可复用结构',
        reason: '收藏表现好，说明内容有实用价值',
        actionLabel: '复用结构',
        actionType: 'notes',
      })
    }

    // === 4. 互动率低 (P2) ===
    const hasLowEngagement = _erRaw < 3 && w.views > 50
    if (hasLowEngagement) {
      actions.push({
        id: nextId++, level: 'P2', score: 65,
        title: '强化正文承接和评论引导',
        reason: '阅读有基础但互动转化不足',
        actionLabel: '去单篇诊断',
        actionType: 'analysis',
      })
    }

    // === 5. 发布节奏弱 (P3) ===
    const hasWeakPublish = activeDays < 3 && w.views < 200
    if (hasWeakPublish) {
      actions.push({
        id: nextId++, level: 'P3', score: 40,
        title: '恢复稳定发布节奏',
        reason: '发布样本偏少，短期数据判断不稳定',
        actionLabel: '查看内容库',
        actionType: 'notes',
      })
    }

    // === 排序：P1 > P2 > P3，同级按 score 降序 ===
    const levelOrder = { P1: 3, P2: 2, P3: 1 }
    actions.sort((a, b) => {
      const d = levelOrder[b.level] - levelOrder[a.level]
      return d !== 0 ? d : b.score - a.score
    })

    // === 数量控制 ===
    const abnormalCount = actions.filter(a => a.level === 'P1' || a.level === 'P2').length

    // 异常 >= 3 条：最多取 4 条
    if (abnormalCount >= 3) {
      return actions.slice(0, 4)
    }

    // === 观察型动作候选池（每条都有数据依据）===
    const observerPool = []
    if (activeDays <= 2 || totalEngagement === null || totalEngagement < 10) {
      observerPool.push({
        level: 'P3', score: 35,
        title: '继续补充样本再判断',
        reason: '当前样本较少，单篇数据容易放大波动',
        actionLabel: '查看趋势',
        actionType: 'trend',
      })
    } else {
      observerPool.push({
        level: 'P3', score: 25,
        title: '保持更新节奏，观察趋势变化',
        reason: '核心指标在正常区间，暂不需大幅调整',
        actionLabel: '查看趋势',
        actionType: 'trend',
      })
    }
    if (_ccrRaw >= 8 && !actions.some(a => a.title.includes('封面'))) {
      observerPool.push({
        level: 'P3', score: 20,
        title: '保持封面风格，持续观察点击率',
        reason: `封面点击率${_ccrRaw.toFixed(1)}%处于良好水平`,
        actionLabel: '查看趋势',
        actionType: 'trend',
      })
    }

    // 无异常：取 1 条观察型
    if (abnormalCount === 0) {
      for (const obs of observerPool) {
        actions.push({ ...obs, id: nextId++ })
        break
      }
      return actions.slice(0, 3)
    }

    // 异常 1-2 条：从候选池补观察型到 3 条（去重）
    if (abnormalCount >= 1 && abnormalCount < 3) {
      for (const obs of observerPool) {
        if (actions.length >= 3) break
        if (!actions.some(a => a.title === obs.title)) {
          actions.push({ ...obs, id: nextId++ })
        }
      }
    }

    // 最终取前 3 条（异常 >=3 条时已在前面返回）
    return actions.slice(0, 3)
  }

  const priorityItems = generatePriorityItems()

  const fcChange = formatMetricChange(_fcRaw)
  const followerChangeTooltip = weeklyComparisonReason || (fcChange.text === '暂无对比'
    ? (p.followers === 0 ? '上次粉丝数为 0，暂无对比。' : '粉丝数据不完整，暂无对比。')
    : fcChange.text === '持平'
      ? '较上次周数据持平。'
      : `较上次周数据${fcChange.type === 'up' ? '上涨' : '下降'} ${fcChange.text}。`)


  const isMultiMode = selectedTrendAccounts.length > 1
  const compareMetricLabel = COMPARE_METRICS.find(m => m.key === compareMetric)?.label || ''
  const chartTitle = isMultiMode
    ? `账号趋势对比 · ${compareMetricLabel}`
    : '本期笔记表现'

  const compareModel = isMultiMode ? buildCompareModel({
    accounts: selectedTrendAccounts.map(account => ({ ...account, badge: accounts.findIndex(item => item.id === account.id) + 1 })),
    rowsForAccount: getScopedTrendRows,
    start: scopeStart,
    end: scopeEnd,
    metric: compareMetric,
    selectedGrain: effectiveTrendGrain,
    drilled: Boolean(trendDrill),
  }) : null
  const allAccountsEmpty = isMultiMode && !compareModel.hasData

  const statusTag = getDiagnosisStatusTag(currentDiagnosis)
  const hasAiInsight = diagnosis?.source === 'ai' && !diagnosis?.ai_meta?.fallback_used
  const diagnosisSummary = {
    judgment: summarizeInsightText(currentDiagnosis.judgment, 40),
    problem: summarizeInsightText(currentDiagnosis.problem, 28),
    reason: summarizeInsightText(currentDiagnosis.reason, 34),
    next_action: summarizeInsightText(currentDiagnosis.next_action, 34),
  }
  const aiInsightSections = buildInsightSections(currentDiagnosis)
  const aiConfirmTitle = hasAiInsight ? '确认重新生成 AI 洞察？' : '确认生成 AI 深度洞察？'
  const aiConfirmDescription = hasAiInsight
    ? '重新生成将覆盖当前已生成的洞察结果，基于当前账号、本周数据和内容表现重新分析。'
    : '将基于当前账号、本周数据和内容表现生成一份深度经营诊断，包含问题分析、原因拆解和下周行动建议。'
  const aiConfirmButtonText = hasAiInsight ? '重新生成' : '开始分析'
  const aiInsightCopyText = [
    `核心结论：${normalizeInsightText(currentDiagnosis.judgment)}`,
    ...aiInsightSections.flatMap(section => [
      section.title,
      ...section.items.map((item, idx) => `${idx + 1}. ${item}`),
    ]),
    aiGeneratedAt ? `生成时间：${aiGeneratedAt}` : '',
  ].filter(Boolean).join('\n')
  const aiButtonText = 'AI 深度洞察'

  const handleCopyAiInsight = async () => {
    try {
      await navigator.clipboard.writeText(aiInsightCopyText)
      showToast('已复制 AI 洞察内容')
    } catch {
      showToast('复制失败，请手动选择内容')
    }
  }

  const contentDateText = formatDashboardDateRange(contentMetrics.start, contentMetrics.end)
  const viewsPeriodText = contentDateText
    ? `${contentMetrics.noteCount}篇累计`
    : '暂无内容日期'
  const engagementPeriodText = '(点赞+收藏+评论) / 总观看量'
  const coverClickPeriodText = contentDateText
    ? `${contentMetrics.coverClickSampleCount}篇有效`
    : '暂无内容日期'
  const contentNoteText = `${contentMetrics.noteCount} 篇`
  const viewsHintTooltip = contentMetrics.views === null
    ? `${contentDateText || '近 7 天'}，共 ${contentNoteText}，观看数据不完整。`
    : `${contentDateText || '近 7 天'}，共 ${contentNoteText}，累计观看 ${formatWholeNumber(contentMetrics.views)}。`
  const engagementHintTooltip = contentMetrics.engagementRate === null
    ? `近 7 天共 ${contentNoteText}，互动率暂无数据。`
    : `近 7 天共 ${contentNoteText}，综合互动率为 ${formatPercentageValue(contentMetrics.engagementRate, { normalizePercent: false })}。`
  const coverClickHintTooltip = contentMetrics.coverClickRate === null
    ? `近 7 天共 ${contentNoteText}，封面点击率暂无数据。`
    : `近 7 天共 ${contentNoteText}，封面点击率为 ${formatPercentageValue(contentMetrics.coverClickRate, { normalizePercent: false })}。`
  const followerDateText = formatDashboardDate(dashboardPeriods.accountDataEnd)
  const followerHintTooltip = followerDateText
    ? `粉丝数据截至 ${followerDateText}，当前为 ${formatWholeNumber(w.followers)}。`
    : '暂无粉丝数据。'
  const viewsChange = contentMetrics.comparisons.views
  const engagementChange = contentMetrics.comparisons.engagementRate
  const coverClickChange = contentMetrics.comparisons.coverClickRate

  const dashboardMetrics = [
    {
      tone: 'metric-blue',
      label: '粉丝',
      value: formatWholeNumber(w.followers),
      change: fcChange.text,
      changeType: fcChange.type,
      plainChange: fcChange.type === 'neutral',
      changeTooltip: followerChangeTooltip,
      hint: followerDateText ? `截至 ${followerDateText}` : '暂无粉丝日期',
      hintTooltip: followerHintTooltip,
      icon: (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M16 21v-2a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v2" />
          <circle cx="9.5" cy="7" r="4" />
          <path d="M22 21v-2a4 4 0 0 0-3-3.87" />
          <path d="M16 3.13a4 4 0 0 1 0 7.75" />
        </svg>
      ),
    },
    {
      tone: 'metric-cyan',
      label: '观看量',
      value: formatWholeNumber(contentMetrics.views),
      change: viewsChange.text,
      changeType: viewsChange.type,
      plainChange: viewsChange.type === 'neutral',
      changeTooltip: viewsChange.reason,
      hint: viewsPeriodText,
      hintTooltip: viewsHintTooltip,
      icon: (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6-10-6-10-6Z" />
          <circle cx="12" cy="12" r="3" />
        </svg>
      ),
    },
    {
      tone: 'metric-orange',
      label: '互动率',
      value: contentMetrics.engagementRate === null ? DATA_DISPLAY.missing : formatPercentageValue(contentMetrics.engagementRate, { normalizePercent: false }),
      change: engagementChange.text,
      changeType: engagementChange.type,
      plainChange: engagementChange.type === 'neutral',
      changeTooltip: engagementChange.reason,
      hint: engagementPeriodText,
      hintTooltip: engagementHintTooltip,
      icon: (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.6l-1-1a5.5 5.5 0 0 0-7.8 7.8l1 1L12 21l7.8-7.6 1-1a5.5 5.5 0 0 0 0-7.8Z" />
        </svg>
      ),
    },
    {
      tone: 'metric-green',
      label: '封面点击率',
      value: contentMetrics.coverClickRate === null ? DATA_DISPLAY.missing : formatPercentageValue(contentMetrics.coverClickRate, { normalizePercent: false }),
      change: coverClickChange.text,
      changeType: coverClickChange.type,
      plainChange: coverClickChange.type === 'neutral',
      changeTooltip: coverClickChange.reason,
      hint: coverClickPeriodText,
      hintTooltip: coverClickHintTooltip,
      icon: (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M4 4h16v12H4z" />
          <path d="m8 20 4-4 4 4" />
          <path d="M9 10h6" />
          <path d="M12 7v6" />
        </svg>
      ),
    },
  ]

  // ═══ 展示层映射（不改业务阈值与动作生成规则）═══
  const missingContinuous = !hasWeeklyComparison
  // 缺连续周数据时，状态与问题结论不用绝对化表达
  const statusTagText = hasAiInsight ? 'DeepSeek Pro 已生成' : missingContinuous ? '部分趋势待补充数据验证' : statusTag.text
  const diagnosisStatusTooltip = hasAiInsight
    ? '当前显示最近一次 AI 经营诊断。'
    : missingContinuous
      ? weeklyComparisonReason || '连续周数据不足，暂无趋势判断。'
      : ''
  const orderedDashboardMetrics = [dashboardMetrics[1], dashboardMetrics[2], dashboardMetrics[3], dashboardMetrics[0]]
  const fallbackSummaryHeadline = (() => {
    if (viewsChange.type === 'down' && coverClickChange.type === 'up') return '观看量下滑，封面点击率仍在提升'
    if (viewsChange.type === 'up' && coverClickChange.type === 'down') return '观看量提升，封面点击率有所回落'
    if (viewsChange.type === 'up') return '观看量较上一周期提升'
    if (viewsChange.type === 'down') return '观看量较上一周期下滑'
    return diagnosisSummary.judgment
  })()
  const fallbackSummaryGuide = viewsChange.type === 'down'
    ? '先看阅读下降集中在哪些笔记，再结合内容判断原因。'
    : viewsChange.type === 'up'
      ? '先找出带动阅读增长的笔记，再判断哪些做法值得复用。'
      : '先查看各篇笔记的表现，再结合内容与数据完整度展开复盘。'
  const { headline: summaryHeadline, guide: summaryGuide } = buildDashboardHeadline(contentMetrics, {
    fallbackHeadline: fallbackSummaryHeadline,
    fallbackGuide: fallbackSummaryGuide,
  })


  return (
    <div className="dashboard-v2 dashboard-live dashboard-b3">
      <DashboardTaskBanner generation={generation} error={aiError} />
      <PageHeader
        title="复盘看板"
        meta={<>
          <span title={dashboardPeriods.contentPeriodText}>{contentDateText || '统计周期暂无日期'}</span>
          {dashboardPeriods.accountWeeklyPending && <span className="dashboard-period-pending">账号周数据待更新</span>}
        </>}
        actions={<Button
          variant="primary"
          icon="calendar"
          loading={isWeeklyRunning}
          loadingText="生成中…"
          onClick={async () => {
            try {
              const task = await weeklyGeneration.start({ requestId: crypto.randomUUID(), kind: 'single', mode: 'local', accountIds: [Number(accountId)], period: { mode: 'week', timezone: 'Asia/Shanghai' }, configuration: {} })
              if (task) setPage?.('weeklySingle', { accountId, taskId: task.taskId })
            } catch (err) { showToast(err.userMessage || err.message) }
          }}
        >生成周报</Button>}
      />

      <section className="dashboard-lead" aria-labelledby="dashboardSummaryTitle">
        <div className="dashboard-lead-copy">
          <div className="dashboard-lead-kicker">
            <h2 id="dashboardSummaryTitle">本周概览</h2>
            <OverflowTooltip tooltip={diagnosisStatusTooltip} forceTooltip={Boolean(diagnosisStatusTooltip)}>
              <StatusDot tone={!hasAiInsight && missingContinuous ? 'warn' : 'good'}>
                {!hasAiInsight && missingContinuous ? '部分对比待补充' : statusTagText}
              </StatusDot>
            </OverflowTooltip>
          </div>
          <p className="dashboard-lead-headline">{summaryHeadline}</p>
          <p className="dashboard-lead-guide">{summaryGuide}</p>
        </div>
        <div className="dashboard-lead-actions">
          <InsightHistoryMenu tasks={generation.tasks} currentTaskId={generation.task?.taskId} onSelect={taskId => generation.load(taskId).catch(() => {})} />
          <Button
            variant="secondary"
            icon="sparkle"
            loading={diagnosisLoading}
            loadingText="正在分析…"
            onClick={hasAiInsight ? () => setAiInsightDrawerOpen(true) : handleAiDiagnosis}
          >{hasAiInsight ? '查看完整洞察' : aiButtonText}</Button>
        </div>
      </section>

      <div className="ui-metrics dashboard-metrics" role="group" aria-label="核心指标">
        {orderedDashboardMetrics.map(metric => {
          const isTextChange = metric.plainChange || (metric.change && (String(metric.change).includes('对比') || String(metric.change).includes('样本') || String(metric.change).includes('持平')))
          const metricKey = { 观看量: 'views', 互动率: 'engagement_rate', 封面点击率: 'cover_click_rate' }[metric.label]
          const isSelected = trendCardMetric === metricKey
          const Tag = metricKey ? 'button' : 'div'
          return (
            <Tag
              key={metric.label}
              type={metricKey ? 'button' : undefined}
              className={`ui-metric${metricKey ? ' ui-metric--clickable' : ''}`}
              aria-label={metricKey ? `查看${metric.label}趋势` : undefined}
              aria-pressed={metricKey ? isSelected : undefined}
              onClick={() => metricKey && selectTrendCard(metricKey)}
            >
              <span className="ui-metric__label">{metric.label}</span>
              <span className="dashboard-metric-value-row">
                <strong className={`ui-metric__value${metric.value === DATA_DISPLAY.missing ? ' ui-metric__value--empty' : ''}`}>{metric.value}</strong>
                <OverflowTooltip className="dashboard-delta" tooltip={metric.changeTooltip} forceTooltip={Boolean(metric.changeTooltip)} interactive={!metricKey}>
                  <Delta direction={isTextChange ? 'flat' : metric.changeType}>
                    {!isTextChange && <svg className="metric-change-arrow" width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={metric.changeType === 'up' ? 'M8 13V3M3.5 7.5 8 3l4.5 4.5' : 'M8 3v10M3.5 8.5 8 13l4.5-4.5'} /></svg>}
                    <span className="metric-change-direction">{isTextChange ? '' : metric.changeType === 'up' ? '上涨' : '下降'}</span>
                    <span>{metric.change}</span>
                  </Delta>
                </OverflowTooltip>
              </span>
              {metric.hint && <OverflowTooltip className="ui-metric__note" tooltip={metric.hintTooltip} interactive={!metricKey}>{metric.hint}</OverflowTooltip>}
            </Tag>
          )
        })}
      </div>

      <DashboardActions items={priorityItems} nextAction={currentDiagnosis.next_action} setPage={setPage} />

      <section className={`dashboard-trend-section ${isMultiMode ? 'dashboard-trend-multi' : 'dashboard-trend-single'}`}>
        <div ref={summaryTrendRef} tabIndex={-1} className={`trend-panel ${isMultiMode ? 'trend-panel-multi' : 'trend-panel-single'}`}>
          <div className="trend-panel-header">
            <div className="trend-heading">
              <div className="trend-title-line"><h3>{chartTitle}</h3>{trendDrill && <button type="button" className="trend-back" onClick={() => setTrendDrill(null)}>← {trendRange === 'all' ? '返回全历史' : '返回所选范围'}</button>}</div>
              <p className="trend-subtitle" title={`按笔记发布日期统计 · ${trendScopeLabel}`}>{trendScopeSummary}</p>
            </div>
            <div className="trend-header-tools">
              {(trendRange === 'all' || trendRange === 'custom') && (!isMultiMode || compareModel?.grain !== 'day') && <SegmentedControl
                label="趋势展示粒度"
                value={isMultiMode ? compareModel?.grain : effectiveTrendGrain}
                options={TREND_GRAINS.filter(([value]) => !isMultiMode || value !== 'note').map(([value, label]) => ({ value, label }))}
                onChange={value => { setTrendGrain(value); setTrendDrill(null) }}
              />}
              <SegmentedControl
                label="趋势时间范围"
                value={trendRange}
                options={[
                  { label: '近7天', value: '7days' },
                  { label: '近14天', value: '14days' },
                  { label: '全部', value: 'all' },
                  { label: '自定义', value: 'custom' },
                ]}
                onChange={changeTrendRange}
              />
            </div>
          </div>

          {trendRange === 'custom' && (
            <div className="trend-custom-row">
              <div className="trend-custom-range">
                {customRangeError && <span className="trend-custom-error" role="status">{customRangeError}</span>}
                <TextInput type="date" aria-label="趋势开始日期" value={trendCustomStart} onChange={event => changeCustomRange('from', event.target.value)} />
                <span>至</span>
                <TextInput type="date" aria-label="趋势结束日期" value={trendCustomEnd} onChange={event => changeCustomRange('to', event.target.value)} />
              </div>
            </div>
          )}

          <div className="trend-control-line">
            <div className="trend-control-left">
              {!isMultiMode ? (
                <>
                  <SegmentedControl
                    label="趋势指标"
                    value={trendMetric}
                    options={[
                      { label: '曝光', value: 'exposure' },
                      { label: '互动量', value: 'interaction' },
                      { label: '互动率', value: 'engagement_rate' },
                    ]}
                    onChange={handleMetricChange}
                  />
                  {trendMetric === 'interaction' ? (
                    <ChipToggleGroup
                      label="互动量展示方式"
                      values={[interactionMode]}
                      minSelected={1}
                      options={[{ value: 'total', label: '互动总量' }, { value: 'split', label: '点赞收藏评论' }]}
                      onChange={values => handleInteractionMode(values.find(value => value !== interactionMode) || interactionMode)}
                    />
                  ) : SUB_METRIC_OPTIONS[trendMetric]?.length > 1 && (
                    <ChipToggleGroup
                      label="曝光指标"
                      values={trendSubMetrics}
                      minSelected={1}
                      options={SUB_METRIC_OPTIONS[trendMetric]}
                      onChange={selected => {
                        setTrendSubMetrics(selected)
                        setTrendCardMetric(selected.length === 1 ? selected[0] : null)
                      }}
                    />
                  )}
                </>
              ) : (
                <SegmentedControl
                  label="对比指标"
                  value={compareMetric}
                  options={COMPARE_METRICS.map(metric => ({ value: metric.key, label: metric.label }))}
                  onChange={value => { setCompareMetric(value); setTrendCardMetric(null) }}
                />
              )}
            </div>
            <div className="trend-control-right">
              {!isMultiMode && <OverflowTooltip className="trend-values-hint" tooltip={chartValuesDisabled ? '全部数据较多，请悬停图表或查看明细。' : ''} forceTooltip={chartValuesDisabled}>
                <button type="button" className="ui-chip" disabled={chartValuesDisabled} onClick={() => setShowChartValues(value => !value)} aria-pressed={chartValuesEnabled} title={chartValuesDisabled ? undefined : chartValuesEnabled ? '隐藏数值' : '显示数值'}>数值</button>
              </OverflowTooltip>}
              <button type="button" className="ui-chip" aria-pressed={showTrendDetails} aria-expanded={showTrendDetails} aria-controls="dashboard-trend-details" onClick={() => setShowTrendDetails(value => !value)} title={showTrendDetails ? '收起笔记明细' : '查看笔记明细'}>明细</button>
              <TrendAccountPicker accounts={accounts} currentAccountId={accountId} selectedIds={selectedTrendAccountIds} open={showAccountManager} onOpenChange={setShowAccountManager} onChange={ids => {
                setTrendAccounts(ids)
                setTrendCardMetric(null)
                if (ids.length > selectedTrendAccountIds.length || ids.length <= 1) setShowChartValues(false)
              }} />
            </div>
          </div>


          {isMultiMode ? (
            allAccountsEmpty ? (
              <div className="trend-compare-empty">当前时间范围暂无趋势数据</div>
            ) : (
              <TrendComparison key={`${compareMetric}:${scopeStart}:${scopeEnd}`} model={compareModel} metric={compareMetric} currentAccountId={accountId} onDrill={drillIntoTrend} inspectionDisabled={showAccountManager} />
            )
          ) : (
            <div className="trend-chart-box">
              {currentChartDailyData.length === 0 && <p className="trend-range-empty">{customRangeError || '当前时间范围暂无趋势数据'}</p>}
              <TrendChart
                accountData={currentChartDailyData}
                onDrill={drillIntoTrend}
                inspectionDisabled={showAccountManager}
                accountId={accountId}
                accountName={accountName}
                metric={trendMetric}
                subMetrics={trendSubMetrics}
                trendRange={trendRange}
                showValues={chartValuesEnabled}
                accounts={accounts}
                currentAccountId={accountId}
              />
            </div>
          )}
          <TrendDetails key={`${selectedTrendAccountIds.join(',')}:${trendRange}:${trendCustomStart}:${trendCustomEnd}:${trendDrill?.start || ''}:${trendDrill?.end || ''}`} rows={scopedTrendRows} accounts={accounts} open={showTrendDetails} panelRef={trendDetailsRef} />
        </div>
      </section>

      <TopNotes key={accountId} notes={contentMetrics.notes} setPage={setPage} />

      <Dialog
        open={aiConfirmOpen}
        title={aiConfirmTitle}
        description={aiConfirmDescription}
        facts={getAiConfirmationFacts(aiPreflight?.preview)}
        onClose={handleCancelAiConfirm}
        busy={diagnosisLoading}
        actions={<>
          <Button onClick={handleCancelAiConfirm}>取消</Button>
          <Button variant="primary" onClick={handleStartAiDiagnosis} disabled={diagnosisLoading}>{aiConfirmButtonText}</Button>
        </>}
      >{getAiConfirmationDetail(aiPreflight?.preview)}</Dialog>

      <Drawer
        open={aiInsightDrawerOpen && hasAiInsight}
        title="AI 深度洞察"
        onClose={() => setAiInsightDrawerOpen(false)}
        footer={<div className="dashboard-insight-footer"><span>{aiGeneratedAt ? `生成时间：${aiGeneratedAt}` : '生成时间：本次会话'}</span><Button size="sm" onClick={handleCopyAiInsight}>复制全部内容</Button></div>}
      >
        <p className="dashboard-insight-subtitle">由 DeepSeek Pro 生成</p>
        <section className="dashboard-insight-summary">
          <small>核心结论</small>
          <p>{normalizeInsightText(currentDiagnosis.judgment)}</p>
        </section>
        {aiInsightSections.map(section => (
          <section className="dashboard-insight-section" key={section.title}>
            <h3>{section.title}</h3>
            <ol>{section.items.map((item, index) => <li key={`${section.title}-${index}`}>{item}</li>)}</ol>
          </section>
        ))}
      </Drawer>
    </div>
  )
}

export default Dashboard
