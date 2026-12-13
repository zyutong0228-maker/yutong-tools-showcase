import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import {
  Chart,
  BarController,
  BarElement,
  LineController,
  LineElement,
  PointElement,
  LinearScale,
  Tooltip,
  Legend,
  CategoryScale,
} from 'chart.js'
import { createPortal } from 'react-dom'
import { getTrendTooltipPosition, trendMetricValue } from '../features/dashboard/trendSeries.js'
import { formatWholeNumber } from '../utils/numberFormat'

Chart.register(
  BarController,
  BarElement,
  LineController,
  LineElement,
  PointElement,
  LinearScale,
  Tooltip,
  Legend,
  CategoryScale
)

const EMPTY_ROWS = []

const SUB_METRIC_COLORS = {
  views: '#a9bcdc',
  cover_click_rate: '#c47f17',
  total_likes: '#a9bcdc',
  total_saves: '#5d7fbd',
  total_comments: '#d3dcec',
  engagement_rate: '#c47f17',
  total_interaction: '#a9bcdc',
}

const METRIC_GROUPS = {
  exposure: {
    label: '曝光',
    subMetrics: [
      { key: 'views', label: '观看量', unit: '' },
      { key: 'cover_click_rate', label: '封面点击率', unit: '%', pct: true },
    ],
  },
  interaction: {
    label: '互动量',
    subMetrics: [
      { key: 'total_interaction', label: '互动总量', unit: '' },
      { key: 'total_likes', label: '点赞', unit: '' },
      { key: 'total_saves', label: '收藏', unit: '' },
      { key: 'total_comments', label: '评论', unit: '' },
    ],
  },
  engagement_rate: {
    label: '互动率',
    subMetrics: [
      { key: 'engagement_rate', label: '互动率', unit: '%', computed: true },
    ],
  },
}

const COMPARE_METRIC_LABELS = {
  views: '观看量',
  total_interaction: '互动量',
  engagement_rate: '互动率',
  cover_click_rate: '封面点击率',
}

function getValue(row, subMetric) {
  return trendMetricValue(row, subMetric.key)
}

function getCompareValue(row, metricKey) {
  return trendMetricValue(row, metricKey)
}

function formatTooltipValue(val, metricKey) {
  if (val == null || Number.isNaN(val)) return null
  if (metricKey === 'engagement_rate' || metricKey === 'cover_click_rate') {
    return Number(val).toFixed(1) + '%'
  }
  return formatWholeNumber(val)
}

function buildRateScale(maxValue) {
  const safeMax = Number(maxValue) > 0 ? Number(maxValue) : 0
  if (safeMax <= 0) return { max: 10, stepSize: 2 }

  if (safeMax <= 6) return { max: 8, stepSize: 2 }
  if (safeMax <= 10) return { max: 12, stepSize: 2 }
  if (safeMax <= 15) return { max: 20, stepSize: 5 }
  if (safeMax <= 20) return { max: 25, stepSize: 5 }
  if (safeMax <= 30) return { max: 35, stepSize: 5 }
  if (safeMax <= 40) return { max: 45, stepSize: 5 }
  if (safeMax <= 50) return { max: 55, stepSize: 5 }
  if (safeMax <= 60) return { max: 70, stepSize: 10 }
  if (safeMax <= 80) return { max: 90, stepSize: 10 }
  if (safeMax <= 100) return { max: 100, stepSize: 20 }

  const max = Math.ceil(safeMax / 25) * 25
  const stepSize = max <= 150 ? 25 : 50
  return { max, stepSize }
}

function getRowDate(row) {
  return row?.week_date || row?.publish_date || ''
}

function getRowTime(row) {
  const publishAt = row?.publish_at || ''
  if (!publishAt || publishAt.length < 16) return ''
  return publishAt.slice(11, 16)
}

function getTrendRows(rows) {
  return [...rows]
    .filter(row => row && getRowDate(row))
    .sort((a, b) => {
      const aDate = getRowDate(a)
      const bDate = getRowDate(b)
      if (aDate !== bDate) return aDate.localeCompare(bDate)
      const aTime = a.publish_at || ''
      const bTime = b.publish_at || ''
      if (aTime && bTime && aTime !== bTime) return aTime.localeCompare(bTime)
      if (aTime && !bTime) return -1
      if (!aTime && bTime) return 1
      return Number(a.id || 0) - Number(b.id || 0)
    })
}

function buildXAxisLabels(rows) {
  const dateCounts = rows.reduce((acc, row) => {
    const date = getRowDate(row)
    acc[date] = (acc[date] || 0) + 1
    return acc
  }, {})
  return rows.map(row => {
    if (row.displayLabel) return row.displayLabel
    const date = getRowDate(row)
    const shortDate = date?.slice(5) || ''
    const time = getRowTime(row)
    if (dateCounts[date] > 1 && time) return [shortDate, time]
    return shortDate
  })
}

function getTooltipTitle(row, fallback = '') {
  if (!row) return fallback
  if (row.grain === 'month') return `${row.periodStart.slice(0, 4)}年${row.periodStart.slice(5, 7)}月`
  if (row.periodStart) return row.actualStart === row.actualEnd ? row.actualStart : `${row.actualStart} 至 ${row.actualEnd}`
  const date = getRowDate(row)
  const time = getRowTime(row)
  return time ? `${date} ${time}` : date
}

function getTooltipNoteLine(row) {
  if (!row?.title) return null
  return row.title.length > 26 ? `${row.title.slice(0, 26)}...` : row.title
}

function shouldShowValueLabel(data, index, scale) {
  if (scale === 'compact') return false
  const value = data[index]
  return value != null && !Number.isNaN(value)
}

function boxesOverlap(a, b) {
  return !(a.right < b.left || a.left > b.right || a.bottom < b.top || a.top > b.bottom)
}


// 缺失点使用空心圈和虚线提示，不补成真实值。
function createMissingPointPlugin() {
  return {
    id: 'missingPointMarkers',
    afterDatasetsDraw(chart) {
      const { ctx } = chart
      chart.data.datasets.forEach((dataset, datasetIndex) => {
        if (dataset.type !== 'line') return
        const meta = chart.getDatasetMeta(datasetIndex)
        const data = dataset.data
        if (!data) return
        const validIdx = []
        data.forEach((v, i) => { if (v != null && !Number.isNaN(v)) validIdx.push(i) })
        if (!validIdx.length) return
        ctx.save()
        for (let i = 0; i < validIdx.length - 1; i++) {
          const from = validIdx[i]
          const to = validIdx[i + 1]
          if (to - from <= 1) continue
          const start = meta.data[from]
          const end = meta.data[to]
          if (!start || !end) continue
          ctx.beginPath()
          ctx.setLineDash([4, 4])
          ctx.strokeStyle = dataset.borderColor
          ctx.globalAlpha = 0.45
          ctx.lineWidth = 1.2
          ctx.moveTo(start.x, start.y)
          ctx.lineTo(end.x, end.y)
          ctx.stroke()
        }
        data.forEach((v, i) => {
          if (v != null && !Number.isNaN(v)) return
          const prev = [...validIdx].reverse().find(j => j < i)
          const next = validIdx.find(j => j > i)
          if (prev == null && next == null) return
          const el = meta.data[i]
          if (!el) return
          const elPrev = prev != null ? meta.data[prev] : null
          const elNext = next != null ? meta.data[next] : null
          let ry
          if (elPrev && elNext) ry = elPrev.y + (elNext.y - elPrev.y) * ((el.x - elPrev.x) / ((elNext.x - elPrev.x) || 1))
          else if (elPrev) ry = elPrev.y
          else ry = elNext.y
          ctx.beginPath()
          ctx.setLineDash([2.5, 2])
          ctx.strokeStyle = dataset.borderColor
          ctx.globalAlpha = 0.7
          ctx.lineWidth = 1.4
          ctx.fillStyle = '#ffffff'
          ctx.arc(el.x, ry, 3.2, 0, Math.PI * 2)
          ctx.fill()
          ctx.stroke()
        })
        ctx.restore()
      })
    },
  }
}

function withAlpha(hex, alpha) {
  const value = /^#([0-9a-f]{6})$/i.exec(hex)
  if (!value) return hex
  const number = Number.parseInt(value[1], 16)
  return `rgba(${number >> 16}, ${(number >> 8) & 255}, ${number & 255}, ${alpha})`
}

function inspectionBarColor(color) {
  return context => context.chart.$inspectionIndex == null || context.chart.$inspectionIndex === context.dataIndex
    ? color
    : withAlpha(color, 0.38)
}

function inspectionPointColor(color) {
  return context => context.chart.$inspectionIndex === context.dataIndex ? color : '#fff'
}

function inspectionPointRadius(base) {
  return context => context.chart.$inspectionIndex === context.dataIndex ? Math.max(5, base) : base
}

function createInspectionPlugin() {
  return {
    id: 'dashboardInspectionBand',
    beforeDatasetsDraw(chart) {
      const index = chart.$inspectionIndex
      if (index == null || !chart.chartArea) return
      const element = chart.getDatasetMeta(0).data[index]
      if (!element) return
      const step = (chart.chartArea.right - chart.chartArea.left) / Math.max(1, chart.data.labels.length)
      const width = Math.max(8, step - 4)
      const { ctx, chartArea } = chart
      ctx.save()
      ctx.fillStyle = '#eef0f4'
      ctx.beginPath()
      ctx.roundRect(element.x - width / 2, chartArea.top, width, chartArea.bottom - chartArea.top, 4)
      ctx.fill()
      ctx.restore()
    },
  }
}

function createValueLabelPlugin(rangeMode, scale = 'normal', showValues = true) {
  return {
    id: 'stableValueLabels',
    afterDatasetsDraw(chart) {
      if (!showValues) return
      const { ctx, chartArea } = chart
      const occupied = []
      const metas = chart.data.datasets
        .map((dataset, datasetIndex) => ({ dataset, datasetIndex, meta: chart.getDatasetMeta(datasetIndex) }))
        .filter(item => !item.meta.hidden)

      const drawText = (text, cx, cy, color) => {
        ctx.textAlign = 'center'
        ctx.textBaseline = 'middle'
        ctx.fillStyle = color
        ctx.fillText(text, cx, cy)
      }

      // 默认放在点位上方；与柱体或其他文字重叠时改放下方，仍重叠才省略。
      const barRects = []
      metas
        .filter(({ dataset }) => dataset.type === 'bar')
        .forEach(({ meta }) => {
          meta.data.forEach((element) => {
            if (!element || element.width == null) return
            barRects.push({
              left: element.x - element.width / 2,
              right: element.x + element.width / 2,
              top: element.y,
              bottom: chartArea.bottom,
            })
          })
        })
      // 折线的圆点也算占位：柱子的数字不能压在点上（用户 2026-11-13 定）。
      const pointRects = []
      metas
        .filter(({ dataset }) => dataset.type === 'line')
        .forEach(({ dataset, meta }) => {
          meta.data.forEach((element, index) => {
            const value = dataset.data[index]
            if (!element || value == null || Number.isNaN(value)) return
            pointRects.push({ index, left: element.x - 6, right: element.x + 6, top: element.y - 6, bottom: element.y + 6 })
          })
        })
      const drawLabel = (text, x, y, { color = '#5c6670', force = false, fontSize = 11, extraCandidates = [], selfIndex = null } = {}) => {
        if (!text) return false
        ctx.save()
        ctx.font = `600 ${fontSize}px system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`
        const width = ctx.measureText(text).width
        const height = fontSize + 3
        const makeBox = (cx, cy) => ({
          left: cx - width / 2 - 3,
          right: cx + width / 2 + 3,
          top: cy - height / 2,
          bottom: cy + height / 2,
        })
        const fits = (b) => b.left >= chartArea.left + 2 && b.right <= chartArea.right - 2 && b.top >= chartArea.top + 2 && b.bottom <= chartArea.bottom - 2
        const hitText = (b) => occupied.some(item => boxesOverlap(b, item))
        const hitBar = (b) => barRects.some(item => boxesOverlap(b, item))
        const hitPoint = (b) => pointRects.some(item => item.index !== selfIndex && boxesOverlap(b, item))
        const base = force
          ? [{ cx: x, cy: y, allowBar: true }]
          : [{ cx: x, cy: y - fontSize + 1, allowBar: false }, { cx: x, cy: y + fontSize + 5, allowBar: true }]
        const candidates = [...base, ...extraCandidates.map(cy => ({ cx: x, cy, allowBar: true }))]
        for (const c of candidates) {
          const b = makeBox(c.cx, c.cy)
          if (fits(b) && !hitPoint(b) && (force || (!hitText(b) && (c.allowBar || !hitBar(b))))) {
            drawText(text, c.cx, c.cy, color)
            occupied.push(b)
            ctx.restore()
            return true
          }
        }
        // 7 天必须显示全部数字：实在避不开圆点，才退回原来的位置。
        if (force) {
          const b = makeBox(x, y)
          drawText(text, x, y, color)
          occupied.push(b)
          ctx.restore()
          return true
        }
        ctx.restore()
        return false
      }

      metas
        .filter(({ dataset }) => dataset.type === 'bar')
        .forEach(({ dataset, meta }) => {
          meta.data.forEach((element, index) => {
            if (!shouldShowValueLabel(dataset.data, index, scale)) return
            const value = dataset.data[index]
            const text = formatTooltipValue(value, dataset.valueLabelMetric || 'views')
            const force = rangeMode === '7days'
            const minLabelY = chartArea.top + 16
            const labelY = Math.max(element.y - 8, minLabelY)
            // 被圆点挡住时：先挪到圆点上方，再试放进柱子顶部（柱子够高才放）。
            const point = pointRects.find(item => item.index === index)
            const extraCandidates = []
            if (point) extraCandidates.push(Math.max(point.top - 10, minLabelY))
            if (chartArea.bottom - element.y > 30) extraCandidates.push(element.y + 12)
            drawLabel(text, element.x, labelY, { force, extraCandidates })
          })
        })

      metas
        .filter(({ dataset }) => dataset.type === 'line' && dataset.showPointLabels)
        .forEach(({ dataset, meta }) => {
          meta.data.forEach((element, index) => {
            if (!shouldShowValueLabel(dataset.data, index, scale)) return
            const value = dataset.data[index]
            const text = formatTooltipValue(value, dataset.valueLabelMetric || 'cover_click_rate')
            const color = typeof dataset.borderColor === 'string' ? dataset.borderColor : '#5c6670'
            drawLabel(text, element.x, element.y, { color, fontSize: 9.5, selfIndex: index })
          })
        })
    },
  }
}

function buildTooltipOptions(labelResolver, titleResolver, noteResolver) {
  return {
    backgroundColor: '#15181e',
    titleColor: '#ffffff',
    bodyColor: '#e5e7eb',
    borderColor: '#15181e',
    borderWidth: 0,
    titleFont: { size: 12, weight: '700' },
    bodyFont: { size: 12, weight: '500' },
    padding: 12,
    cornerRadius: 8,
    caretSize: 6,
    boxWidth: 8,
    boxHeight: 8,
    usePointStyle: true,
    displayColors: true,
    titleMarginBottom: 6,
    bodySpacing: 6,
    callbacks: {
      title: titleResolver || ((items) => items?.[0]?.label || ''),
      beforeBody: noteResolver ? (items) => {
        const line = noteResolver(items)
        return line ? [line] : []
      } : undefined,
      label: labelResolver,
      labelPointStyle: () => ({
        pointStyle: 'circle',
        rotation: 0,
      }),
    },
  }
}

function getCommonXAxis(labels, scale = 'normal') {
  const isCompact = scale === 'compact'
  return {
    offset: true,
    grid: { display: false },
    ticks: {
      color: isCompact ? '#b8c0c9' : '#778498',
      font: { size: isCompact ? 9 : 11 },
      padding: 12,
      maxRotation: 0,
      minRotation: 0,
      autoSkip: true,
      maxTicksLimit: isCompact
        ? (labels.length <= 7 ? 7 : 6)
        : (labels.length <= 7 ? 7 : labels.length <= 14 ? 10 : 8),
    },
    border: { display: true, color: '#e4e8ee', width: 1 },
  }
}

function getRateYAxis(maxValue, metricKey, color = '#f59e0b', scale = 'normal') {
  const scaleInfo = buildRateScale(maxValue)
  const isCompact = scale === 'compact'
  return {
    beginAtZero: true,
    max: scaleInfo.max,
    grid: { color: '#f1f3f5', drawBorder: false, borderDash: [4, 4] },
    ticks: {
      color: isCompact ? '#b8c0c9' : color,
      font: { size: isCompact ? 9 : 11 },
      padding: isCompact ? 4 : 8,
      stepSize: scaleInfo.stepSize,
      callback: (v) => Number(v).toFixed(0) + '%',
    },
    border: { display: false },
  }
}

// The preview lets Chart.js round the range with 18% headroom, using neutral ticks.
function getPreviewAxis(percentage) {
  return {
    beginAtZero: true, grace: '18%', border: { display: false },
    ticks: { maxTicksLimit: 6, precision: percentage ? 1 : 0, color: '#778498', font: { size: 11 }, callback: value => `${value}${percentage ? '%' : ''}` },
    grid: { color: '#edf1f6', drawTicks: false },
  }
}

function buildExposureDualTrackChart(ctx, rows, rangeMode, scale = 'normal', showValues = true) {
  const chartRows = getTrendRows(rows)
  const labels = buildXAxisLabels(chartRows).map(label => Array.isArray(label) ? label.map(part => part.replace(/-/g, '/')) : label.replace(/-/g, '/'))
  const viewData = chartRows.map(row => getValue(row, { key: 'views' }))
  const rateData = chartRows.map(row => getValue(row, { key: 'cover_click_rate', pct: true }))

  return new Chart(ctx, {
    type: 'bar',
    plugins: [createInspectionPlugin(), createValueLabelPlugin(rangeMode, scale, showValues), createMissingPointPlugin()],
    data: {
      labels,
      datasets: [
        {
          type: 'bar',
          label: '观看量',
          data: viewData,
          backgroundColor: inspectionBarColor(SUB_METRIC_COLORS.views),
          borderColor: SUB_METRIC_COLORS.views,
          borderWidth: 0,
          borderRadius: 4,
          maxBarThickness: 30,
          categoryPercentage: labels.length <= 7 ? 0.66 : 0.74,
          barPercentage: 0.7,
          yAxisID: 'yViews',
          valueLabelMetric: 'views',
          order: 2,
        },
        {
          type: 'line',
          label: '封面点击率',
          data: rateData,
          borderColor: SUB_METRIC_COLORS.cover_click_rate,
          backgroundColor: SUB_METRIC_COLORS.cover_click_rate,
          borderWidth: 2.2,
          pointRadius: inspectionPointRadius(labels.length <= 7 ? 2.5 : 2),
          pointHoverRadius: 5,
          pointBackgroundColor: inspectionPointColor(SUB_METRIC_COLORS.cover_click_rate),
          pointBorderColor: SUB_METRIC_COLORS.cover_click_rate,
          pointBorderWidth: 1.8,
          tension: 0.15,
          cubicInterpolationMode: 'monotone',
          spanGaps: false,
          yAxisID: 'yRate',
          valueLabelMetric: 'cover_click_rate',
          showPointLabels: true,
          order: 1,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      layout: { padding: { top: 30, right: 14, bottom: 6, left: 14 } },
      interaction: { mode: 'nearest', intersect: true },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: '#1a1d23',
          titleFont: { size: 12, weight: '600' },
          bodyFont: { size: 12 },
          padding: 10,
          cornerRadius: 8,
          displayColors: true,
          ...buildTooltipOptions(
            (ctx) => {
              const metricKey = ctx.dataset.valueLabelMetric || 'views'
              const idx = ctx.dataIndex
              const row = idx != null ? chartRows[idx] : null
              if (metricKey === 'cover_click_rate') {
                const raw = row?.cover_click_rate
                if (raw == null || raw === '') {
                  return '封面点击率：-'
                }
                return `封面点击率：${formatTooltipValue(ctx.parsed.y, metricKey)}`
              }
              return `观看量：${formatTooltipValue(ctx.parsed.y, metricKey)}`
            },
            (items) => {
              const idx = items?.[0]?.dataIndex
              return getTooltipTitle(idx != null ? chartRows[idx] : null)
            },
            (items) => {
              const idx = items?.[0]?.dataIndex
              return getTooltipNoteLine(idx != null ? chartRows[idx] : null)
            }
          ),
        },
      },
      scales: {
        x: getCommonXAxis(labels, scale),
        yViews: { ...getPreviewAxis(false), position: 'left' },
        yRate: { ...getPreviewAxis(true), position: 'right', grid: { drawOnChartArea: false, drawTicks: false } },
      },
    },
  })
}

function buildSingleChart(ctx, rows, metric, subMetrics, rangeMode, scale = 'normal', showValues = true) {
  const group = METRIC_GROUPS[metric] || METRIC_GROUPS.exposure
  const activeSubMetrics = subMetrics && subMetrics.length > 0
    ? group.subMetrics.filter(sub => subMetrics.includes(sub.key))
    : group.subMetrics
  const showOverlay = false

  const chartRows = getTrendRows(rows)
  const labels = buildXAxisLabels(chartRows).map(label => Array.isArray(label) ? label.map(part => part.replace(/-/g, '/')) : label.replace(/-/g, '/'))
  const datasets = []
  let maxOverlayValue = 0

  activeSubMetrics.forEach((sub) => {
    const data = chartRows.map(row => getValue(row, sub))
    const subColor = SUB_METRIC_COLORS[sub.key] || '#1677ff'
    const isLineSubMetric = sub.key === 'cover_click_rate' || sub.key === 'engagement_rate'

    datasets.push({
      type: isLineSubMetric ? 'line' : 'bar',
      label: sub.label,
      data,
      backgroundColor: isLineSubMetric ? subColor : inspectionBarColor(subColor),
      borderColor: subColor,
      borderWidth: isLineSubMetric ? 2.4 : 0,
      borderRadius: 4,
      maxBarThickness: 30,
      barPercentage: activeSubMetrics.length > 1 ? 0.7 : 0.55,
      categoryPercentage: activeSubMetrics.length > 1 ? 0.7 : 0.6,
      yAxisID: 'y',
      order: isLineSubMetric ? 1 : 2,
      valueLabelMetric: sub.key,
      pointRadius: isLineSubMetric ? inspectionPointRadius(labels.length <= 14 ? 3 : 2) : undefined,
      pointHoverRadius: isLineSubMetric ? 5 : undefined,
      pointBackgroundColor: isLineSubMetric ? inspectionPointColor(subColor) : undefined,
      pointBorderColor: isLineSubMetric ? subColor : undefined,
      pointBorderWidth: isLineSubMetric ? 1.8 : undefined,
      tension: isLineSubMetric ? 0.15 : undefined,
      cubicInterpolationMode: 'monotone',
      spanGaps: isLineSubMetric ? false : undefined,
      fill: isLineSubMetric ? false : undefined,
      showPointLabels: true,
    })
  })

  const isPctMain = activeSubMetrics.length === 1 && (activeSubMetrics[0].key === 'engagement_rate' || activeSubMetrics[0].key === 'cover_click_rate')
  const mainAxis = getPreviewAxis(isPctMain)
  const overlayAxis = showOverlay ? getRateYAxis(maxOverlayValue, 'cover_click_rate', '#f59e0b', scale) : null

  // 只有 line 数据集时，chart type 也改为 line，避免 Chart.js 渲染异常
  const hasBar = datasets.some(d => d.type === 'bar')
  const chartType = hasBar ? 'bar' : 'line'

  return new Chart(ctx, {
    type: chartType,
    data: { labels, datasets },
    plugins: [createInspectionPlugin(), createValueLabelPlugin(rangeMode, scale, showValues), createMissingPointPlugin()],
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      layout: { padding: { top: metric === 'interaction' && activeSubMetrics.length > 1 ? 30 : 12, right: 4, bottom: 6, left: 14 } },
      interaction: { mode: 'nearest', intersect: true },
      plugins: {
        legend: { display: false },
        tooltip: buildTooltipOptions(
          (ctx) => {
            const val = ctx.parsed.y
            const metricKey = ctx.dataset.valueLabelMetric || (ctx.dataset.yAxisID === 'y1' ? 'cover_click_rate' : 'views')
            const row = ctx.dataIndex != null ? chartRows[ctx.dataIndex] : null
            if (metricKey === 'engagement_rate' && row && (row.views || 0) <= 0) return `${ctx.dataset.label}：无观看，不可计算`
            if (val == null || Number.isNaN(val)) return null
            return `${ctx.dataset.label}: ${formatTooltipValue(val, metricKey)}`
          },
          (items) => {
            const idx = items?.[0]?.dataIndex
            return getTooltipTitle(idx != null ? chartRows[idx] : null)
          },
          (items) => {
            const idx = items?.[0]?.dataIndex
            return getTooltipNoteLine(idx != null ? chartRows[idx] : null)
          }
        ),
      },
      scales: {
        x: getCommonXAxis(labels, scale),
        y: mainAxis,
        ...(showOverlay ? {
          y1: {
            ...overlayAxis,
            position: 'right',
            grid: { display: false },
            ticks: {
              ...overlayAxis.ticks,
              padding: 14,
            },
          },
        } : {}),
      },
    },
  })
}

function buildCompareChart(ctx, rows, compareMetric, accountName, color, rangeMode, scale = 'normal', showValues = true) {
  const chartRows = getTrendRows(rows)
  const labels = buildXAxisLabels(chartRows).map(label => Array.isArray(label) ? label.map(part => part.replace(/-/g, '/')) : label.replace(/-/g, '/'))
  const data = chartRows.map(row => getCompareValue(row, compareMetric))
  const isRateMetric = compareMetric === 'engagement_rate' || compareMetric === 'cover_click_rate'
  const label = COMPARE_METRIC_LABELS[compareMetric] || '指标'

  const datasets = isRateMetric
    ? [{
        type: 'line',
        label,
        data,
        borderColor: color,
        backgroundColor: color,
        borderWidth: 2.4,
        pointRadius: inspectionPointRadius(labels.length <= 14 ? 3 : 2),
        pointHoverRadius: 5,
        pointBackgroundColor: inspectionPointColor(color),
        pointBorderColor: 'white',
        pointBorderWidth: 1.5,
        tension: 0.3,
        spanGaps: false,
        yAxisID: 'y',
        valueLabelMetric: compareMetric,
        showPointLabels: true,
      }]
    : [{
        type: 'bar',
        label,
        data,
        backgroundColor: inspectionBarColor(color),
        borderColor: color,
        borderWidth: 0,
        borderRadius: 4,
        borderSkipped: false,
        maxBarThickness: 30,
        categoryPercentage: labels.length <= 7 ? 0.66 : 0.74,
        barPercentage: 0.7,
        yAxisID: 'y',
        valueLabelMetric: compareMetric,
      }]

  return new Chart(ctx, {
    type: isRateMetric ? 'line' : 'bar',
    data: { labels, datasets },
    plugins: [createInspectionPlugin(), createValueLabelPlugin(rangeMode, scale, showValues), createMissingPointPlugin()],
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      layout: { padding: { top: 12, right: 4, bottom: 6, left: 14 } },
      interaction: { mode: 'nearest', intersect: true },
      plugins: {
        legend: { display: false },
        tooltip: {
          ...buildTooltipOptions(
            (ctx) => {
              const val = ctx.parsed.y
              const row = ctx.dataIndex != null ? chartRows[ctx.dataIndex] : null
              if (compareMetric === 'engagement_rate' && row && (row.views || 0) <= 0) return `${label}：无观看，不可计算`
              if (val == null || Number.isNaN(val)) return null
              return `${label}: ${formatTooltipValue(val, compareMetric)}`
            },
            (items) => {
              const idx = items?.[0]?.dataIndex
              const title = getTooltipTitle(idx != null ? chartRows[idx] : null)
              return title ? `${accountName} · ${title}` : accountName
            },
            (items) => {
              const idx = items?.[0]?.dataIndex
              return getTooltipNoteLine(idx != null ? chartRows[idx] : null)
            }
          ),
        },
      },
      scales: {
        x: getCommonXAxis(labels, scale),
        y: { ...getPreviewAxis(isRateMetric), ticks: { ...getPreviewAxis(isRateMetric).ticks, maxTicksLimit: 4 } },
      },
    },
  })
}

function TrendChart({
  weeklyData = EMPTY_ROWS,
  accountData,
  accountId,
  accountName,
  metric = 'exposure',
  subMetrics,
  compareMetric = 'views',
  trendRange = '7days',
  showValues = true,
  trendCompareScale = 'normal',
  mode = 'single',
  accounts = EMPTY_ROWS,
  currentAccountId,
  getAccountColor,
  onDrill,
  inspectionDisabled = false,
}) {
  const sourceRows = accountData || weeklyData.filter(row => accountId == null || row.account_id === accountId)
  const sourceNoteCount = sourceRows.reduce((total, row) => total + (row.noteCount ?? 1), 0)
  const chartDescription = `${accountName || '当前账号'}，${sourceRows[0]?.grain === 'month' ? '按月汇总' : sourceRows[0]?.grain === 'week' ? '按周汇总' : '逐篇展示'}，${sourceRows.length}个数据点，包含${sourceNoteCount}篇笔记。左右方向键查看数值，回车查看汇总时段的逐篇笔记，Escape隐藏提示。`
  // Keep resize updates synchronous: a delayed Chart.js update can outlive destroy().
  const [inspection, setInspection] = useState(null)
  const tooltipRef = useRef(null)
  const canvasRef = useRef(null)
  const chartRef = useRef(null)
  const isExposureDual = mode === 'single'
    && metric === 'exposure'
    && subMetrics
    && subMetrics.includes('views')
    && subMetrics.includes('cover_click_rate')
  const interactionLegend = mode === 'single' && metric === 'interaction' && subMetrics?.length > 1
    ? METRIC_GROUPS.interaction.subMetrics.filter(sub => subMetrics.includes(sub.key))
    : []

  useEffect(() => {
    setInspection(null)
    if (chartRef.current) {
      chartRef.current.destroy()
      chartRef.current = null
    }

    const rows = (accountData || (accountId != null
      ? weeklyData.filter(row => row.account_id === accountId)
      : weeklyData
    )).filter(row => row && row.week_date)

    if (!canvasRef.current || rows.length < 1) return

    const sortedRows = getTrendRows(rows)
    const account = accounts.find(a => a.id === accountId) || accounts.find(a => a.id === currentAccountId)
    const name = accountName || account?.name || sortedRows[0]?.account_name || `账号${accountId || currentAccountId || ''}`
    const color = getAccountColor ? getAccountColor(name) : '#1677ff'
    const ctx = canvasRef.current.getContext('2d')

    chartRef.current = mode === 'multi'
      ? buildCompareChart(ctx, sortedRows, compareMetric, name, color, trendRange, trendCompareScale, showValues)
      : isExposureDual
        ? buildExposureDualTrackChart(ctx, sortedRows, trendRange, trendCompareScale, showValues)
        : buildSingleChart(ctx, sortedRows, metric, subMetrics, trendRange, trendCompareScale, showValues)

    const chart = chartRef.current
    const canvas = canvasRef.current
    let keyboardIndex = 0
    const inspect = (index, event) => {
      if (inspectionDisabled) index = null
      chart.$inspectionIndex = index
      if (index == null) {
        chart.setActiveElements([])
        setInspection(null)
        chart.update('none')
        return
      }
      keyboardIndex = index
      const row = sortedRows[index]
      const entries = chart.data.datasets.map(dataset => {
        const key = dataset.valueLabelMetric || compareMetric
        return {
          label: dataset.label + (row.periodStart && key === 'cover_click_rate' ? '（曝光加权）' : ''), color: dataset.borderColor,
          value: dataset.data[index] == null
            ? key === 'engagement_rate' && row?.views === 0 ? '无观看，不可计算'
              : key === 'cover_click_rate' && row?.coverRateReason ? '无法汇总' : '未提供'
            : formatTooltipValue(dataset.data[index], key),
        }
      })
      const point = chart.getDatasetMeta(0).data[index]
      const rect = canvas.getBoundingClientRect()
      const pointX = Number.isFinite(point?.x) ? point.x : chart.chartArea.left
      const pointY = Number.isFinite(point?.y) ? point.y : chart.chartArea.top
      const anchor = { x: rect.left + (event?.x ?? pointX) * rect.width / chart.width, y: rect.top + (event?.y ?? pointY) * rect.height / chart.height }
      chart.setActiveElements(chart.data.datasets.flatMap((dataset, datasetIndex) => dataset.data[index] == null ? [] : [{ datasetIndex, index }]))
      setInspection({ date: getTooltipTitle(row), title: row.grain ? `${row.noteCount} 篇笔记` : row.title, entries, anchor, grouped: Boolean(row.periodStart), rateReason: chart.data.datasets.some(dataset => dataset.valueLabelMetric === 'cover_click_rate') ? row.coverRateReason : '', account: mode === 'multi' ? name : '' })
      chart.update('none')
    }
    const indexAt = event => {
      if (inspectionDisabled) return null
      const area = chart.chartArea
      if (event.x < area.left || event.x > area.right || event.y < area.top || event.y > area.bottom) return null
      return chart.getElementsAtEventForMode(event, 'nearest', { intersect: true, axis: 'xy' }, false)[0]?.index ?? null
    }
    chart.options.plugins.tooltip.enabled = false
    chart.options.onHover = event => inspect(indexAt(event), event)
    chart.options.onClick = event => {
      const index = indexAt(event)
      if (index == null) { inspect(null); return }
      if (sortedRows[index]?.periodStart && onDrill) { onDrill(sortedRows[index]); return }
      inspect(index, event)
    }
    const leave = () => inspect(null)
    const keydown = event => {
      if (inspectionDisabled) return
      if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
        event.preventDefault()
        keyboardIndex = Math.max(0, Math.min(chart.data.labels.length - 1, keyboardIndex + (event.key === 'ArrowRight' ? 1 : -1)))
        inspect(keyboardIndex)
      } else if (event.key === 'Enter') {
        event.preventDefault()
        if (sortedRows[keyboardIndex]?.periodStart && onDrill) { onDrill(sortedRows[keyboardIndex]); return }
        inspect(keyboardIndex)
      } else if (event.key === 'Escape') {
        inspect(null)
      }
    }
    const outside = event => { if (event.target !== canvas) inspect(null) }
    const dismiss = () => inspect(null)
    canvas.addEventListener('mouseleave', leave)
    canvas.addEventListener('keydown', keydown)
    document.addEventListener('pointerdown', outside)
    window.addEventListener('scroll', dismiss, true)
    window.addEventListener('resize', dismiss)
    chart.update('none')

    return () => {
      canvas.removeEventListener('mouseleave', leave)
      canvas.removeEventListener('keydown', keydown)
      document.removeEventListener('pointerdown', outside)
      window.removeEventListener('scroll', dismiss, true)
      window.removeEventListener('resize', dismiss)
      if (chartRef.current) {
        chartRef.current.destroy()
        chartRef.current = null
      }
    }
  }, [weeklyData, accountData, accountId, accountName, metric, subMetrics, compareMetric, trendRange, showValues, trendCompareScale, mode, accounts, currentAccountId, getAccountColor, isExposureDual, onDrill, inspectionDisabled])

  useLayoutEffect(() => {
    if (!inspection || !tooltipRef.current) return
    const box = tooltipRef.current
    const position = getTrendTooltipPosition({ ...inspection.anchor, width: document.documentElement.clientWidth, height: window.innerHeight, boxWidth: box.offsetWidth, boxHeight: box.offsetHeight })
    box.style.left = `${position.left}px`
    box.style.top = `${position.top}px`
  }, [inspection])

  return (
    <div className={`trend-chart-wrapper ${interactionLegend.length ? 'has-legend' : ''}`}>
      {isExposureDual && (
        <>
          <span className="trend-axis-title trend-axis-left">观看量（次）</span>
          <span className="trend-axis-title trend-axis-right">封面点击率</span>
        </>
      )}
      {interactionLegend.length > 0 && (
        <div className="trend-chart-legend" aria-label="互动指标图例">
          {interactionLegend.map(sub => (
            <span key={sub.key}><i style={{ background: SUB_METRIC_COLORS[sub.key] }} />{sub.label}</span>
          ))}
        </div>
      )}
      <canvas ref={canvasRef} tabIndex={0} role="img" aria-label={chartDescription} />
      {inspection && !inspectionDisabled && createPortal(<div className="dashboard-live trend-tooltip-layer"><div ref={tooltipRef} className="trend-inspection" role="status">
        <div className="trend-inspection-head"><strong>{inspection.date}</strong></div>
        {inspection.account && <p className="trend-inspection-account">{inspection.account}</p>}
        {inspection.title && <p className="trend-inspection-title">{inspection.title}</p>}
        {inspection.entries.map(entry => <div className="trend-inspection-row" key={entry.label}><span><i style={{ color: entry.color }}>●</i> {entry.label}</span><strong>{entry.value}</strong></div>)}
        {inspection.rateReason && <p className="trend-inspection-note">{inspection.rateReason}</p>}
        {inspection.grouped && <p className="trend-inspection-note">点击图表或按回车查看逐篇表现</p>}
      </div></div>, document.body)}
    </div>
  )
}

export default TrendChart
