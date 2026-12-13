import { execFileSync, spawnSync } from 'node:child_process'
import { mkdirSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

const baseUrl = process.env.MATRIX_WEEKLY_TEST_URL || 'http://localhost:5175'
const session = `matrix-weekly-runtime-${process.pid}`
const pwcli = process.env.PWCLI || join(homedir(), '.codex', 'skills', 'playwright', 'scripts', 'playwright_cli.sh')
const localReportId = '66666666-6666-4666-8666-666666666666'
const aiReportId = '77777777-7777-4777-8777-777777777777'
const editedReportId = '99999999-9999-4999-8999-999999999999'
const screenshotDir = process.env.MATRIX_WEEKLY_SCREENSHOT_DIR || ''

if (screenshotDir) mkdirSync(screenshotDir, { recursive: true })

function run(args, capture = false) {
  if (capture) {
    const result = spawnSync(pwcli, ['--session', session, ...args], {
      encoding: 'utf8',
      maxBuffer: 20 * 1024 * 1024,
    })
    if (result.status !== 0) throw new Error(result.stderr || result.stdout || `Playwright CLI exited with ${result.status}`)
    return `${result.stdout || ''}${result.stderr || ''}`
  }
  return execFileSync(pwcli, ['--session', session, ...args], {
    encoding: 'utf8',
    stdio: 'inherit',
    maxBuffer: 20 * 1024 * 1024,
  })
}

function runCode(code) {
  const output = run(['--raw', 'run-code', code], true)
  if (/### Error\b/.test(output)) throw new Error(output.trim())
  return output
}

const matrixReport = {
  hasData: true,
  conclusion: '当前周期保留历史矩阵结构。',
  coreMetrics: {
    accountCount: 2,
    totalNotes: 2,
    totalViews: 1500,
    totalEng: 45,
    avgEng: 3,
    ccr: null,
    topNotesCount: 2,
  },
  accountTiers: {
    top: [{ id: 2, accountId: 2, name: '账号甲', noteCount: 1, totalViews: 1000, avgEng: 3.5, tier: 'top' }],
    stable: [{ id: 3, accountId: 3, name: '账号乙', noteCount: 1, totalViews: 500, avgEng: 2, tier: 'stable' }],
    needsImprovement: [],
    risk: [],
  },
  topNotes: [
    { id: 21, accountId: 2, accountName: '账号甲', title: '真实标题甲', views: 1000, likes: 20, saves: 10, comments: 5, engagement: 3.5, ccr: null },
    { id: 31, accountId: 3, accountName: '账号乙', title: '真实标题乙', views: 500, likes: 5, saves: 3, comments: 2, engagement: 2, ccr: 0 },
  ],
  contentOpportunities: [{ accountName: '账号甲', direction: '继续观察标题表现', note: null }],
  nextActions: [{ direction: '保留本地动作', description: '按同口径记录下一周期数据', example: '' }],
  resourceAllocation: [
    { rank: 1, name: '账号甲', reason: '阅读 1,000，互动率 3.5%', action: '保持观察' },
    { rank: 2, name: '账号乙', reason: '阅读 500，互动率 2.0%', action: '保持观察' },
  ],
}

const acceptedClaims = [
  { claimId: 'fact-runtime', claimType: 'fact', capability: 'dataFacts', accountId: 2, noteIds: [21], text: '本周期共发布 2 篇' },
  { claimId: 'infer-runtime', claimType: 'inference', capability: 'titleText', accountId: 2, noteIds: [21], text: '标题表达可能值得继续观察' },
  { claimId: 'verify-runtime', claimType: 'verification', capability: 'titleText', accountId: 2, noteIds: [21], text: '下一周期验证标题变量' },
]

const aiStructured = {
  trustRulesVersion: 'p28f-v1',
  overallJudgement: '保留可验证的推测。',
  nextActions: [{ priority: 'P1', action: '下一周期验证标题变量', expectedOutcome: '记录同口径数据', targetAccount: '账号甲' }],
  claims: acceptedClaims,
  limitations: ['fixture 只验证历史工作台状态。'],
}

const aiTrust = {
  trustRulesVersion: 'p28f-v1',
  structured: aiStructured,
  trust: {
    trustRulesVersion: 'p28f-v1',
    claims: acceptedClaims,
    acceptedClaims,
    droppedClaims: [],
    limitations: aiStructured.limitations,
    evidenceBundle: { version: 'p28f-v1', notes: [] },
  },
  evidence: { version: 'p28f-v1', notes: [] },
}

const snapshotBase = {
  reportType: 'matrix',
  status: 'completed',
  title: '矩阵运营周报',
  accountScope: { accounts: [{ id: 2, name: '账号甲' }, { id: 3, name: '账号乙' }] },
  period: { dateFrom: '2026-07-17', dateTo: '2026-07-23', timezone: 'Asia/Shanghai', preset: '7d', label: '2026-07-17 至 2026-07-23' },
  configuration: { modules: { topNotes: true, problemNotes: true, detail: true, actions: true }, tone: 'direct' },
  factsSnapshot: { metrics: matrixReport.coreMetrics, topContent: matrixReport.topNotes },
}

const localSnapshot = {
  ...snapshotBase,
  reportId: localReportId,
  generationMode: 'local',
  contentSnapshot: { renderer: 'matrix-weekly-v1', periodLabel: snapshotBase.period.label, report: matrixReport, markdown: '# 矩阵运营周报', blocks: [
    { id: 'conclusion', editable: true, text: matrixReport.conclusion },
    ...[['title', 'direction'], ['description', 'description'], ['example', 'example']].map(([field, key]) => ({ id: `action:local-action-0:${field}`, editable: true, text: matrixReport.nextActions[0][key] })),
  ] },
}

const aiSnapshot = {
  ...snapshotBase,
  reportId: aiReportId,
  generationMode: 'ai',
  contentSnapshot: { renderer: 'matrix-weekly-v1', periodLabel: snapshotBase.period.label, report: matrixReport, markdown: '# AI 矩阵周报', aiReport: '# AI 矩阵周报', aiTrust, acceptedClaims, limitations: aiStructured.limitations },
}

const aiSuccess = {
  success: true,
  data: {
    version: 'ai',
    optimizedMarkdown: '# AI 矩阵周报',
    structured: aiStructured,
    trust: aiTrust.trust,
  },
}

try {
  run(['open', 'about:blank'])
  const evidence = runCode(String.raw`async page => {
    const fail = message => { throw new Error(message) }
    const context = page.context()
    const snapshotBase = ${JSON.stringify(snapshotBase)}
    const localReportId = ${JSON.stringify(localReportId)}
    const editedReportId = ${JSON.stringify(editedReportId)}
    const aiReportId = ${JSON.stringify(aiReportId)}
    const localSnapshot = ${JSON.stringify(localSnapshot)}
    const aiSnapshot = ${JSON.stringify(aiSnapshot)}
    const aiSuccess = ${JSON.stringify(aiSuccess)}
    const screenshotDir = ${JSON.stringify(screenshotDir)}
    let optimizeResponse = aiSuccess
    let submittedTaskCount = 0
    let editedSnapshot = null
    const editedMarkdown = edits => '# 编辑后的矩阵周报\n' + Object.values(edits).join('\n')
    const fulfill = (route, status, body) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
    const taskForCurrentResponse = () => {
      const create = generationMode => ({
        reportType: 'matrix', generationMode, title: '矩阵运营周报', accountScope: snapshotBase.accountScope,
        period: snapshotBase.period, configuration: snapshotBase.configuration, reportSchemaVersion: 2,
      })
      const localDocument = { create: create('local'), complete: { factsSnapshot: localSnapshot.factsSnapshot, contentSnapshot: localSnapshot.contentSnapshot } }
      const aiDocument = { create: create('ai'), complete: { factsSnapshot: aiSnapshot.factsSnapshot, contentSnapshot: aiSnapshot.contentSnapshot } }
      const succeeded = Boolean(optimizeResponse.success)
      return {
        taskId: '88888888-8888-4888-8888-888888888888', kind: 'matrix', mode: 'ai', status: succeeded ? 'succeeded' : 'failed',
        command: { kind: 'matrix', accountIds: [2, 3], configuration: snapshotBase.configuration, period: { mode: 'week' } },
        reportId: succeeded ? aiReportId : null, localReportId,
        local: { document: localDocument },
        result: succeeded ? { document: aiDocument } : null,
        error: succeeded ? null : { userMessage: 'AI 暂不可用，已保留本地周报重试' },
      }
    }

    await context.route('**/api/**', route => {
      const path = '/' + route.request().url().split('/').slice(3).join('/').split('?')[0]
      if (path === '/api/auth/status') return fulfill(route, 200, { auth_enabled: false })
      if (path === '/api/accounts') return fulfill(route, 200, { accounts: [{ id: 2, name: '账号甲' }, { id: 3, name: '账号乙' }] })
      if (path === '/api/notes') return fulfill(route, 200, { notes: [
        { id: 21, account_id: 2, title: '真实标题甲', publish_date: '2026-07-20', views: 1000, likes: 20, saves: 10, comments: 5, shares: 0 },
        { id: 31, account_id: 3, title: '真实标题乙', publish_date: '2026-07-21', views: 500, likes: 5, saves: 3, comments: 2, shares: 0 },
      ] })
      if (path === '/api/generation/preview') return fulfill(route, 200, {
        aiAllowed: true, digest: 'matrix-fixture', period: snapshotBase.period,
        window: { anchor: snapshotBase.period.dateTo }, limited: false, aiMaxNotes: 2,
        materialSummary: { total: 2, reliableBody: 0, reliableCover: 0 },
      })
      if (path === '/api/generation/tasks' && route.request().method() === 'POST') {
        submittedTaskCount += 1
        return fulfill(route, 200, taskForCurrentResponse())
      }
      if (path === '/api/generation/tasks') return fulfill(route, 200, { tasks: [taskForCurrentResponse()] })
      if (path.startsWith('/api/generation/tasks/')) return fulfill(route, 200, taskForCurrentResponse())
      if (path === '/api/weekly') return fulfill(route, 200, { weekly: [] })
      if (path === '/api/reports') return fulfill(route, 200, { reports: [localSnapshot, aiSnapshot], total: 2 })
      return fulfill(route, 200, {})
    })
    await context.route('**/api/weekly/optimize', route => fulfill(route, 200, optimizeResponse))
    await context.route('**/api/reports/**', route => {
      const request = route.request()
      const url = request.url()
      if (request.method() === 'POST' && url.endsWith('/edits/preview')) return fulfill(route, 200, { markdown: editedMarkdown(request.postDataJSON().edits) })
      if (request.method() === 'POST' && url.endsWith('/edits')) {
        const edits = request.postDataJSON().edits
        const report = structuredClone(localSnapshot.contentSnapshot.report)
        report.conclusion = edits.conclusion
        report.nextActions[0] = { direction: edits['action:local-action-0:title'], description: edits['action:local-action-0:description'], example: edits['action:local-action-0:example'] }
        editedSnapshot = { ...structuredClone(localSnapshot), reportId: editedReportId, sourceReportId: localReportId, reportSchemaVersion: 2,
          contentSnapshot: { ...structuredClone(localSnapshot.contentSnapshot), renderer: 'matrix-weekly-v2', report, viewEdits: edits, markdown: editedMarkdown(edits) } }
        return fulfill(route, 200, { report: editedSnapshot })
      }
      if (request.method() === 'GET' && url.includes('/api/reports/' + editedReportId)) return fulfill(route, 200, { report: editedSnapshot })
      if (request.method() === 'GET' && url.includes('/api/reports/' + localReportId)) return fulfill(route, 200, { report: localSnapshot })
      if (request.method() === 'GET' && url.includes('/api/reports/' + aiReportId)) return fulfill(route, 200, { report: aiSnapshot })
      if (request.method() === 'POST' && url.endsWith('/complete')) return fulfill(route, 200, { report: aiSnapshot })
      if (request.method() === 'POST' && url.endsWith('/fail')) return fulfill(route, 200, { report: { ...localSnapshot, reportId: aiReportId, generationMode: 'ai', status: 'failed' } })
      return route.fallback()
    })
    await context.route('**/api/reports*', route => {
      const request = route.request()
      if (request.method() === 'POST') return fulfill(route, 201, { report: { reportId: aiReportId, reportType: 'matrix', generationMode: 'ai', status: 'generating' } })
      return route.fallback()
    })

    const aiShell = page.locator('[data-matrix-renderer="matrix-report-modern"][data-matrix-version="ai"]')
    const localShell = page.locator('[data-matrix-renderer="matrix-report-modern"][data-matrix-version="local"]')
    const workbenchShell = page.locator('.weekly-page-v2')
    const assertReportId = async reportId => {
      if (await workbenchShell.getAttribute('data-report-id') !== reportId) fail('reportId 状态错误：实际=' + await workbenchShell.getAttribute('data-report-id') + '，预期=' + reportId + '，URL=' + page.url())
    }
    const assertLocalShell = async (reportId, verifyIdentity = true) => {
      try {
        await localShell.waitFor({ timeout: 10000 })
      } catch {
        fail('本地 shell 缺失：' + JSON.stringify(await page.evaluate(() => window.__matrixErrors || [])) + ' / ' + (await page.locator('body').innerText()).slice(0, 1200))
      }
      if (await aiShell.count()) fail('本地矩阵错误渲染为 AI 长页面')
      if (await localShell.getAttribute('data-matrix-version') !== 'local') fail('本地矩阵版本状态错误')
      if (verifyIdentity) await assertReportId(reportId)
      for (const title of ['本周关键判断', '账号差异，不只看谁阅读最高', '本周，沿着这三条线索往下复盘']) {
        if (await localShell.getByRole('heading', { name: title, exact: true }).count() !== 1) fail('本地模块缺失：' + title)
      }
      await localShell.getByRole('tab', { name: '内容表现', exact: true }).click()
      if (!await localShell.getByRole('heading', { name: '全部内容', exact: false }).isVisible()) fail('内容表现切换失败')
      await localShell.getByRole('tab', { name: '下周动作', exact: true }).click()
      if (!await localShell.getByText('能被验证的事', { exact: false }).isVisible()) fail('下周动作切换失败')
      await localShell.getByRole('tab', { name: '总览', exact: true }).click()
      if (await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth)) fail('本地矩阵存在水平滚动')
    }
    const assertAiShell = async (reportId, verifyIdentity = true) => {
      try {
        await aiShell.waitFor({ timeout: 10000 })
      } catch {
        fail('AI shell 缺失：' + JSON.stringify(await page.evaluate(() => window.__matrixErrors || [])) + ' / ' + (await page.locator('body').innerText()).slice(0, 1600))
      }
      if (await localShell.count()) fail('AI 矩阵错误渲染为本地三页签页面')
      if (await page.locator('.matrix-tab-btn').count()) fail('AI 长页面不应出现矩阵页签')
      if (await aiShell.getAttribute('data-matrix-version') !== 'ai') fail('AI 矩阵版本状态错误')
      if (verifyIdentity) await assertReportId(reportId)
      for (const title of ['账号之间，差异在哪里', '具体内容怎么复盘', '下周优先行动']) {
        if (await aiShell.getByRole('heading', { name: title, exact: true }).count() !== 1) fail('AI 模块缺失：' + title)
      }
      if (await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth)) fail('AI 矩阵存在水平滚动')
    }

    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto(${JSON.stringify(baseUrl)} + '/weekly/matrix?reportId=' + localReportId)
    await assertLocalShell(localReportId)
    const operations = localShell.getByRole('group', { name: '报告操作' })
    await operations.locator('summary[aria-label="更多报告操作"]').click()
    for (const name of ['调整设置', '报告历史', '导出周报', '生成 AI 分析版']) {
      if (name === '导出周报') {
        if (await operations.locator('summary').filter({ hasText: '导出周报' }).count() !== 1) fail('顶部操作未统一: ' + name)
        continue
      }
      if (await operations.getByRole('button', { name, exact: true }).count() !== 1) fail('顶部操作未统一: ' + name)
    }
    await operations.locator('summary[aria-label="更多报告操作"]').click()
    if (await localShell.locator('footer button').count()) fail('底部仍有重复操作')
    if (screenshotDir) await page.screenshot({ path: screenshotDir + '/13_矩阵统一操作栏.png' })
    const states = [{ state: 'local-workbench', url: page.url() }]
    if (screenshotDir) await page.screenshot({ path: screenshotDir + '/01_本地工作台_总览_1440x900.png' })

    const localHistoryRequests = []
    const watchLocalHistory = request => {
      if (/\/api\/(dashboard|weekly|notes)(?:[/?]|$)/.test(request.url())) localHistoryRequests.push(request.url())
    }
    page.on('request', watchLocalHistory)
    await page.goto(${JSON.stringify(baseUrl)} + '/reports/' + localReportId)
    await assertLocalShell(localReportId, false)
    page.off('request', watchLocalHistory)
    if (await page.getByText('生成配置').count()) fail('本地历史详情显示生成配置')
    if (await page.locator('input:not([readonly]):not([disabled]), textarea:not([readonly]):not([disabled])').count()) fail('本地历史详情包含可编辑控件')
    if (localHistoryRequests.length) fail('本地历史详情请求当前业务数据')
    states.push({ state: 'local-history-readonly', currentDataRequests: localHistoryRequests, url: page.url() })

    await page.goto(${JSON.stringify(baseUrl)} + '/weekly/matrix?reportId=' + localReportId)
    await assertLocalShell(localReportId)

    await localShell.locator('summary[aria-label="更多报告操作"]').click()
    await page.getByRole('button', { name: '编辑报告', exact: true }).click()
    await page.getByRole('textbox', { name: '整体判断', exact: true }).fill('核验手动整体判断')
    await page.getByRole('textbox', { name: '行动建议 local-action-0 title', exact: true }).fill('核验手动行动')
    await page.getByRole('textbox', { name: '行动建议 local-action-0 description', exact: true }).fill('核验手动执行步骤')
    await page.getByRole('textbox', { name: '行动建议 local-action-0 example', exact: true }).fill('核验手动验收结果')
    if (!(await localShell.locator('.overview-narrative').innerText()).includes('核验手动整体判断')) fail('编辑草稿未同步显示整体判断')
    await localShell.getByRole('tab', { name: '下周动作', exact: true }).click()
    for (const text of ['核验手动行动', '核验手动执行步骤', '核验手动验收结果']) {
      if (!(await localShell.locator('.action-roadmap').innerText()).includes(text)) fail('编辑草稿未同步显示 ' + text)
    }
    if (await localShell.locator('.sample-button').count()) fail('人工编辑行动错误继承无关样本')
    await page.getByRole('button', { name: '完成并保存', exact: true }).click()
    await page.getByText('已另存新版本，原报告保持不变', { exact: true }).waitFor()
    await assertReportId(editedReportId)
    await page.reload()
    await assertLocalShell(editedReportId)
    if (!(await localShell.locator('.overview-narrative').innerText()).includes('核验手动整体判断')) fail('刷新后人工判断丢失')
    await localShell.locator('.mr-export-menu > summary').click()
    await page.getByRole('button', { name: '更多导出格式', exact: true }).click()
    if (!(await page.locator('.export-preview').innerText()).includes('核验手动行动')) fail('另存后的导出与行动文字不一致')
    await page.getByRole('button', { name: '关闭', exact: true }).click()
    states.push({ state: 'edited-local-save-as-refresh-export', url: page.url() })
    await page.goto(${JSON.stringify(baseUrl)} + '/weekly/matrix?reportId=' + localReportId)
    await assertLocalShell(localReportId)
    if ((await localShell.locator('.overview-narrative').innerText()).includes('核验手动整体判断')) fail('编辑覆盖了原报告')

    await page.getByRole('button', { name: '生成 AI 分析版' }).click()
    await page.getByRole('button', { name: '确认调用AI' }).click()
    await page.waitForFunction(() => document.querySelector('[data-matrix-version="ai"]'))
    await assertAiShell(aiReportId)
    if (!page.url().includes('/weekly/matrix?') || page.url().includes('/reports/')) fail('AI 成功后离开矩阵工作台')
    states.push({ state: 'ai-success-workbench', url: page.url() })
    if (screenshotDir) await page.screenshot({ path: screenshotDir + '/02_AI工作台_首屏_1440x900.png' })

    await page.getByRole('button', { name: '本地版', exact: true }).click()
    await assertLocalShell(localReportId)
    if (await page.getByRole('button', { name: 'AI 版', exact: true }).count() !== 1) fail('本地页面缺少返回已有 AI 版本的入口')
    await page.getByRole('button', { name: 'AI 版', exact: true }).click()
    await assertAiShell(aiReportId)
    states.push({ state: 'version-switch-local-ai', url: page.url() })

    await page.reload()
    await assertLocalShell(localReportId)
    await page.getByRole('button', { name: '查看结果', exact: true }).click()
    await assertAiShell(aiReportId)
    if (await page.getByText('本周期共发布 2 篇').count() < 1) fail('P28F 事实未进入历史模块')
    if (await page.getByText('下一周期验证标题变量', { exact: true }).count() < 1) fail('P28F 验证方向未进入动作模块')
    if (screenshotDir) {
      await page.locator('.mr-actions').scrollIntoViewIfNeeded()
      await page.screenshot({ path: screenshotDir + '/03_下周实验票据_1440x900.png' })
      await page.locator('.mr-analysis-list').scrollIntoViewIfNeeded()
      await page.screenshot({ path: screenshotDir + '/04_资源取舍建议_1440x900.png' })
      await page.locator('.mr-review-points').scrollIntoViewIfNeeded()
      await page.screenshot({ path: screenshotDir + '/05_正文结构建议_1440x900.png' })
    }
    states.push({ state: 'report-id-refresh', url: page.url() })

    const currentDataRequests = []
    const watch = request => {
      if (/\/api\/(dashboard|weekly|notes)(?:[/?]|$)/.test(request.url())) currentDataRequests.push(request.url())
    }
    page.on('request', watch)
    await page.goto(${JSON.stringify(baseUrl)} + '/reports/' + aiReportId)
    await assertAiShell(aiReportId, false)
    page.off('request', watch)
    if (await page.getByText('生成配置').count()) fail('历史详情显示生成配置')
    if (await page.locator('input:not([readonly]):not([disabled]), textarea:not([readonly]):not([disabled])').count()) fail('历史详情包含可编辑控件')
    if (currentDataRequests.length) fail('历史详情请求当前业务数据')
    if (screenshotDir) await page.screenshot({ path: screenshotDir + '/06_AI历史只读_1440x900.png' })
    states.push({ state: 'history-readonly', currentDataRequests, url: page.url() })

    optimizeResponse = { success: false, error: 'fixture failure', errorType: 'AI_UPSTREAM_ERROR', retryable: true }
    await page.goto(${JSON.stringify(baseUrl)} + '/weekly/matrix?reportId=' + localReportId)
    await assertLocalShell(localReportId)
    await page.getByRole('button', { name: /^(生成 AI 分析版|重新生成 AI)$/ }).click()
    await page.getByRole('button', { name: '确认调用AI' }).click()
    await page.locator('.weekly-task-notice').getByText('AI 分析生成失败', { exact: true }).waitFor()
    await assertLocalShell(localReportId)
    if (await page.locator('.weekly-ai-error-banner').count()) fail('AI 失败被报告组件重复提示')
    if (await page.locator('.matrix-report-modern > .weekly-task-inline').count() !== 1) fail('AI 失败提示应收在报告工具栏下方')
    if (await page.getByText('AI 暂不可用，已保留本地周报重试', { exact: true }).count() !== 1) fail('AI 失败原因应只显示一次')
    if (!await page.locator('.weekly-task-failure-reason').isVisible()) fail('简短失败原因应直接可读')
    if (await page.getByText('查看原因', { exact: true }).count()) fail('短原因不应再要求展开并移动正文')
    if (await page.getByRole('button', { name: '重新生成 AI', exact: true }).count() !== 1) fail('AI 失败应保留一个任务重试入口')
    if (await localShell.locator('.mr-generate').count()) fail('失败状态不应重复展示工具栏生成按钮')
    const failurePosition = await page.evaluate(() => ({ scroll: window.scrollY, title: document.querySelector('.mlr-report-header').getBoundingClientRect().top }))
    const taskCountBeforeCancel = submittedTaskCount
    await page.getByRole('button', { name: '重新生成 AI', exact: true }).click()
    await page.getByRole('button', { name: '先用本地版 / 补材料', exact: true }).click()
    const afterCancel = await page.evaluate(() => ({ scroll: window.scrollY, title: document.querySelector('.mlr-report-header').getBoundingClientRect().top }))
    if (Math.abs(failurePosition.scroll - afterCancel.scroll) > 1 || Math.abs(failurePosition.title - afterCancel.title) > 1) fail('取消重试不应移动阅读位置')
    if (submittedTaskCount !== taskCountBeforeCancel) fail('重试确认取消不应新建AI任务')
    states.push({ state: 'ai-failure-fallback', url: page.url() })

    optimizeResponse = aiSuccess
    await page.setViewportSize({ width: 1280, height: 720 })
    await page.goto(${JSON.stringify(baseUrl)} + '/weekly/matrix?reportId=' + aiReportId)
    await assertAiShell(aiReportId)
    if (screenshotDir) {
      await page.locator('.mr-toolbar').scrollIntoViewIfNeeded()
      await page.screenshot({ path: screenshotDir + '/07_AI工作台_1280x720.png' })
    }
    states.push({ state: 'responsive-1280', url: page.url() })
    // Export always uses the selected version; print expands its data without a model call.
    await page.locator('.mr-menu > summary').filter({ hasText: '导出周报' }).click()
    await page.locator('.mr-menu').getByRole('button', { name: '更多导出格式', exact: true }).click()
    await page.locator('.export-preview').waitFor()
    if (!(await page.locator('.export-preview').textContent()).includes('AI 矩阵周报')) fail('AI 导出未使用当前版本')
    await page.getByRole('button', { name: '关闭', exact: true }).click()
    await page.evaluate(() => window.dispatchEvent(new Event('beforeprint')))
    if (!await aiShell.getByRole('table').first().isVisible()) fail('打印未展开数据依据')
    await page.evaluate(() => window.dispatchEvent(new Event('afterprint')))
    states.push({ state: 'export-and-print' })

    await page.setViewportSize({ width: 390, height: 844 })
    if (await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth)) fail('小屏 AI 矩阵存在水平溢出')
    if (screenshotDir) await page.screenshot({ path: screenshotDir + '/08_AI窄屏.png' })
    await page.goto(${JSON.stringify(baseUrl)} + '/weekly')
    const entry = page.locator('.weekly-entry-modern')
    await entry.waitFor()
    if (await entry.getByRole('button', { name: '报告历史', exact: true }).count() !== 1) fail('报告历史入口丢失')
    await entry.getByRole('button', { name: '矩阵周报', exact: false }).click()
    await entry.locator('.we-included').waitFor()
    await entry.getByRole('radio', { name: 'AI 分析周报', exact: false }).check()
    await entry.getByText('当前选择：AI 分析周报', { exact: true }).waitFor()
    await entry.getByRole('button', { name: '自定义', exact: true }).click()
    if (await entry.locator('input[type=date]').count() !== 2) fail('自定义日期入口丢失')
    await entry.getByRole('button', { name: '近一周', exact: true }).click()
    if (await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth)) fail('小屏入口存在水平溢出')
    await page.setViewportSize({ width: 1440, height: 1000 })
    if (screenshotDir) await entry.screenshot({ path: screenshotDir + '/09_生成入口.png' })
    await entry.getByRole('radio', { name: '本地数据周报', exact: true }).check()
    await entry.getByText('当前选择：本地数据周报', { exact: true }).waitFor()
    if (screenshotDir) await entry.screenshot({ path: screenshotDir + '/10_矩阵本地入口.png' })
    await entry.getByRole('button', { name: '单账号周报', exact: false }).click()
    await entry.getByLabel('本次报告账号', { exact: true }).click()
    await page.getByRole('option', { name: '账号甲', exact: true }).click()
    await entry.getByText('当前选择：单账号 · 本地版', { exact: true }).waitFor()
    await entry.getByRole('checkbox', { name: '单篇拆解', exact: true }).uncheck()
    if (await entry.locator('.we-included-grid').getByText('单篇拆解', { exact: true }).count()) fail('单账号模块摘要未随勾选更新')
    await entry.getByRole('checkbox', { name: '单篇拆解', exact: true }).check()
    if (screenshotDir) await entry.screenshot({ path: screenshotDir + '/11_单账号本地入口.png' })
    await entry.getByRole('radio', { name: 'AI 分析周报', exact: true }).check()
    await entry.getByLabel('AI 风格', { exact: true }).selectOption('professional')
    if (screenshotDir) await entry.screenshot({ path: screenshotDir + '/12_单账号AI入口.png' })
    states.push({ state: 'four-entry-modes-and-unified-actions' })
    return { passed: true, states }
  }`)

  if (!evidence.includes('"passed":true')) throw new Error('Browser verification did not return a completion result: ' + evidence)
  process.stdout.write(evidence)
} finally {
  try {
    run(['close'])
  } catch {
    // Preserve the primary assertion failure.
  }
}
