import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const dashboardSource = readFileSync(fileURLToPath(new URL('../features/dashboard/Dashboard.jsx', import.meta.url)), 'utf8') + '\n' + readFileSync(new URL('../features/dashboard/DashboardPresentation.jsx', import.meta.url), 'utf8')
const trendSource = readFileSync(new URL('../features/dashboard/trendWindow.js', import.meta.url), 'utf8')
const summaryCss = readFileSync(fileURLToPath(new URL('../features/dashboard/DashboardSummary.css', import.meta.url)), 'utf8')
const dashboardCss = readFileSync(fileURLToPath(new URL('../features/dashboard/DashboardPreviewParity.css', import.meta.url)), 'utf8')

assert.match(dashboardSource, /createPortal\(/)
assert.match(dashboardSource, /role="tooltip"/)
// PR 审查：普通提示仍可键盘聚焦；可点击指标里的提示不单独聚焦、不截断父按钮点击。
assert.match(dashboardSource, /tabIndex=\{isAvailable && interactive \? 0 : undefined\}/)
assert.match(dashboardSource, /onMouseEnter=\{show\}/)
assert.match(dashboardSource, /onFocus=\{show\}/)
assert.match(dashboardSource, /onClick=\{interactive \? handleClick : undefined\}/)
assert.match(dashboardSource, /interactive=\{!metricKey\}/)
assert.match(dashboardSource, /aria-describedby=\{open && isAvailable \? tooltipId : undefined\}/)
assert.match(dashboardSource, /isElementOverflowing\(triggerRef\.current\)/)
assert.match(dashboardSource, /\(!data \|\| !data\.has_data\) && accountNotes\.length === 0/)
assert.match(dashboardSource, /buildDashboardContentMetrics\(accountNotes, \{ topLimit: 3 \}\)/)
assert.match(dashboardSource, /<TopNotes[^>]*notes=\{contentMetrics\.notes\}/)
assert.match(dashboardSource, /const dailyData = dashboardNotes\.map\(mapNoteToTrendRow\)/)
assert.match(dashboardSource, /showValues=\{chartValuesEnabled\}/)
// B3 结论不再套卡，指标改为独立公共指标条。
assert.match(dashboardSource, /className="dashboard-lead"/)
assert.match(dashboardSource, /className="ui-metrics dashboard-metrics"/)
assert.match(readFileSync(new URL('../features/dashboard/TopNotes.jsx', import.meta.url), 'utf8'), /rankTopContent\(notes, \{ metric, limit: 3 \}\)/)
assert.match(trendSource, /const maxDailyDate = allDailyDates\[allDailyDates\.length - 1\]/)
assert.match(dashboardSource, /change:\s*viewsChange\.text/)
assert.match(dashboardSource, /change:\s*engagementChange\.text/)
assert.match(dashboardSource, /change:\s*coverClickChange\.text/)
assert.match(dashboardSource, /formatDashboardDateRange\(contentMetrics\.start, contentMetrics\.end\)/)
assert.match(dashboardSource, /`\$\{contentMetrics\.noteCount\}篇累计`/)
assert.match(dashboardSource, /`\$\{contentMetrics\.coverClickSampleCount\}篇有效`/)
assert.match(dashboardSource, /const engagementPeriodText = '\(点赞\+收藏\+评论\) \/ 总观看量'/)
// 数值与涨跌仍同排，提示仍省略显示并保留悬停说明。
assert.match(summaryCss, /\.dashboard-metric-value-row\s*\{[^}]*justify-content:\s*space-between;/s)
assert.match(summaryCss, /\.dashboard-metrics \.ui-metric__note\s*\{[^}]*text-overflow:\s*ellipsis;/s)
assert.match(summaryCss, /\.dashboard-metrics \.ui-metric__note\s*\{[^}]*white-space:\s*nowrap;/s)
assert.doesNotMatch(dashboardSource, /`内容数据 \$\{contentMetrics\.periodLabel\}`/)
assert.match(dashboardSource, /近 7 天共 \$\{contentNoteText\}/)
assert.doesNotMatch(dashboardSource, /数据来源为 note|最新 account_weekly|指标语义|实际新增量/)

// 浮层改由 B3 趋势样式承载，行为与边缘保护不变。
assert.match(dashboardCss, /\.dashboard-overflow-tooltip\s*\{[^}]*position:\s*fixed;/s)
assert.match(dashboardCss, /\.dashboard-overflow-tooltip\s*\{[^}]*z-index:\s*var\(--ui-z-popover\);/s)
assert.match(dashboardCss, /trend-panel-header \{ position: relative; z-index: var\(--ui-z-raised\);/)
assert.match(dashboardCss, /trend-tooltip-layer \{[^}]*z-index: var\(--ui-z-popover\);/)
assert.match(dashboardCss, /trend-account-picker-layer \{[^}]*z-index: var\(--ui-z-popover\);/)
assert.match(dashboardCss, /dashboard-compare-tooltip-layer \{[^}]*z-index: var\(--ui-z-popover\);/)
assert.match(dashboardCss, /\.dashboard-overflow-tooltip\s*\{[^}]*max-width:\s*min\(280px,/s)
assert.match(dashboardCss, /\.dashboard-overflow-tooltip\s*\{[^}]*white-space:\s*normal;/s)
assert.match(dashboardCss, /\.dashboard-overflow-tooltip\s*\{[^}]*overflow-wrap:\s*anywhere;/s)
assert.match(dashboardCss, /\.dashboard-overflow-tooltip\s*\{[^}]*pointer-events:\s*none;/s)

// 浏览器实测修复：自定义日期独立靠右，宽表只在框内滚动。
assert.match(dashboardSource, /className="trend-custom-row"/)
assert.match(dashboardCss, /\.dashboard-b3 \.trend-custom-row\s*\{[^}]*justify-content:\s*flex-end;/s)
assert.match(dashboardCss, /\.dashboard-b3 \.ui-table-wrap\s*\{[^}]*contain:\s*layout paint;/s)

// 丰富数据实测：标题与范围共用 flex 行，不再上下排。
assert.match(dashboardCss, /\.dashboard-b3 \.trend-panel-header\s*\{\s*display:\s*flex;/s)

// 状态行收尾：标题、状态和提示容器必须共享 18px 中线。
assert.match(summaryCss, /\.dashboard-lead-kicker h2,\s*\.dashboard-lead-kicker \.ui-status,\s*\.dashboard-lead-kicker \.overflow-tooltip-trigger\s*\{[^}]*height: 18px;[^}]*line-height: 18px;/s)
