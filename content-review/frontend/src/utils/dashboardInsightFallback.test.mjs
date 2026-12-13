import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import test from 'node:test'

const dashboardSource = readFileSync(fileURLToPath(new URL('../features/dashboard/Dashboard.jsx', import.meta.url)), 'utf8')
const analysisSource = readFileSync(fileURLToPath(new URL('../features/analysis/AnalysisPage.jsx', import.meta.url)), 'utf8')

test('dashboard uses server fallback and does not label it AI success', async () => {
  assert.match(dashboardSource, /task.result\?\.response \|\| task.local\?\.response/)
  assert.match(dashboardSource, /result.ai_meta\?\.fallback_used \? 'local' : 'ai'/)

})

test('dashboard keeps durable task failure visible', async () => {
  assert.match(dashboardSource, /setAiError\(task.error\?\.userMessage/)
  // B3 用看板私有 Banner 替换共享任务灰框；失败仍必须常驻可见。
  assert.match(dashboardSource, /<DashboardTaskBanner/)
  const bannerSource = readFileSync(fileURLToPath(new URL('../features/dashboard/DashboardAi.jsx', import.meta.url)), 'utf8')
  assert.match(bannerSource, /AI 生成未完成，本地结果已保留/)

})

test('analysis restores server fallback with a persistent notice', async () => {
  assert.match(analysisSource, /task.result\?\.response \|\| task.local\?\.response/)
  assert.match(analysisSource, /setShowAiFallbackNotice\(task.mode === 'ai'.*result.ai_meta\?\.fallback_used/)
  assert.match(analysisSource, /isResultVisible && showAiFallbackNotice &&/)
  assert.match(analysisSource, /className="analysis-page-notice" role="status"/)

})
