// Run against Vite dev with the isolated fictional backend; no user data or AI.
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')
const assert = require('node:assert/strict')
;(async () => {
  const browser = await chromium.launch({ executablePath: process.env.BROWSER_EXECUTABLE })
  try {
    const results = []
    for (const mode of ['single', 'dual', 'multi']) {
      const page = await browser.newPage()
      const errors = []
      page.on('pageerror', error => errors.push(error.stack))
      await page.goto(process.env.PHASE6_DEV_URL || 'http://127.0.0.1:5175')
      await page.getByLabel('密码', { exact: true }).waitFor()
      const queued = await page.evaluate(async selectedMode => {
        const frames = []
        const observers = []
        window.requestAnimationFrame = callback => (frames.push(callback), frames.length)
        window.ResizeObserver = class {
          constructor(callback) { this.callback = callback; observers.push(this) }
          observe() {}
          disconnect() {}
        }
        const { mountTrendLifecycle } = await import('/scripts/chart-lifecycle-fixture.js')
        const { chart, unmount } = mountTrendLifecycle(selectedMode)
        if (!chart) throw new Error('Actual TrendChart did not mount')
        for (const observer of observers) observer.callback([{ contentRect: { width: 320, height: 200 } }])
        const count = frames.length
        for (const frame of frames.splice(0)) frame(performance.now())
        // Unmount between the resize callback and the former 120ms update timer.
        unmount()
        await new Promise(resolve => setTimeout(resolve, 180))
        return count
      }, mode)
      assert.ok(queued > 0, 'Must actually schedule a resize')
      assert.deepEqual(errors, [], `${mode}: ${errors.join('\n')}`)
      results.push({ mode, resizeBeforeUnmount: true, errors })
      await page.close()
    }
    console.log(JSON.stringify(results))
  } finally { await browser.close() }
})().catch(error => { console.error(error); process.exitCode = 1 })
