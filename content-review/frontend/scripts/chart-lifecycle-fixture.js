import { createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { flushSync } from 'react-dom'
import { Chart } from 'chart.js'
import TrendChart from '../src/components/TrendChart.jsx'

// Browser-only fixture: exercise the real component, including its cleanup.
export function mountTrendLifecycle(mode) {
  const container = document.createElement('div')
  container.style.cssText = 'width:400px;height:240px'
  document.body.append(container)
  const root = createRoot(container)
  flushSync(() => root.render(createElement(TrendChart, {
    accountId: 1, accountName: '虚构账号',
    weeklyData: [{ account_id: 1, week_date: '2026-09-01', views: 100, total_views: 100, cover_click_rate: 5 }],
    mode: mode === 'multi' ? 'multi' : 'single',
    metric: mode === 'dual' ? 'exposure' : 'views',
    subMetrics: mode === 'dual' ? ['views', 'cover_click_rate'] : undefined,
  })))
  return { chart: Chart.getChart(container.querySelector('canvas')), unmount: () => flushSync(() => root.unmount()) }
}
