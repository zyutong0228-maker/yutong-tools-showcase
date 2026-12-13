import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const source = readFileSync(fileURLToPath(new URL('../../components/TrendChart.jsx', import.meta.url)), 'utf8')
const dashboardSource = readFileSync(fileURLToPath(new URL('./Dashboard.jsx', import.meta.url)), 'utf8')
assert.match(source, /if \(!showValues\) return/)
assert.match(source, /valueLabelMetric: 'cover_click_rate',\s+showPointLabels: true/)
// B3 定稿：互动总量和点赞/收藏/评论都是柱，只有比率是折线。
assert.match(source, /const isLineSubMetric = sub\.key === 'cover_click_rate' \|\| sub\.key === 'engagement_rate'/)
assert.match(source, /withAlpha\(color, 0\.38\)/)
assert.match(source, /createInspectionPlugin\(\)/)
assert.doesNotMatch(source, /取消固定/)
// PR 审查修复：改变命中点后必须重新执行脚本化取色，不能只重绘缓存。
assert.match(source, /chart\.\$inspectionIndex = index/)
assert.doesNotMatch(source, /chart\.draw\(\)/)
assert.match(source, /chart\.update\('none'\)/)
assert.match(source, /showPointLabels: true/)
assert.match(source, /offset: true/)
// 双指标轴标题独占顶部一行，避免与顶部刻度叠字。
assert.match(source, /layout: \{ padding: \{ top: 30, right: 14, bottom: 6, left: 14 \} \}/)
assert.match(source, /spanGaps: false/)
assert.doesNotMatch(source, /v < 50/)
assert.doesNotMatch(source, /strokeText/)
assert.match(source, /buildCompareChart\(ctx, sortedRows, compareMetric, name, color, trendRange, trendCompareScale, showValues\)/)
assert.match(dashboardSource, /const \[trendCardMetric, setTrendCardMetric\] = useState\(null\)/)
assert.match(dashboardSource, /const selectTrendCard = \(key\) =>/)
assert.match(dashboardSource, /setShowChartValues\(false\)/)
assert.doesNotMatch(dashboardSource, /metric.label === '观看量' \? 'primary'/)
const metricCardHandler = dashboardSource.slice(dashboardSource.indexOf('const selectTrendCard ='), dashboardSource.indexOf('const handleMetricChange ='))
assert.doesNotMatch(metricCardHandler, /scrollIntoView/)

// PR 丰富数据验收：SVG 先挂载测宽，只有真正无有效值才显示空态。
const comparisonSource = readFileSync(fileURLToPath(new URL('./TrendComparison.jsx', import.meta.url)), 'utf8')
assert.match(comparisonSource, /if \(!hasValues\) return/)
assert.doesNotMatch(comparisonSource, /if \(!points\.length\) return/)
assert.doesNotMatch(comparisonSource, /preserveAspectRatio="none"/)
