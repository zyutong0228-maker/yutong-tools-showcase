import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

import {
  applyOcrResultsToStructuredText,
  buildOcrTaskPlan,
  buildTextImportPayload,
  createOcrBatchRunner,
  stripLeadingDuplicateTitle,
  summarizeOcrResults,
} from './importOcrFlow.js'

const fixturePath = fileURLToPath(new URL('../../../tests/fixtures/import_ocr_two_notes.txt', import.meta.url))
const imageLongformFixturePath = fileURLToPath(new URL('../../../tests/fixtures/import_ocr_image_longform.txt', import.meta.url))
const sourcePath = fileURLToPath(new URL('../features/import/ImportPage.jsx', import.meta.url))
const modalCssPath = fileURLToPath(new URL('../components/ConfirmModal.css', import.meta.url))
const servicesPath = fileURLToPath(new URL('../application/services.js', import.meta.url))
const fixture = readFileSync(fixturePath, 'utf8')
const imageLongformFixture = readFileSync(imageLongformFixturePath, 'utf8')
const importPageSource = readFileSync(sourcePath, 'utf8') + '\n' + readFileSync(new URL('../features/import/ImportPreview.jsx', import.meta.url), 'utf8')
const modalCssSource = readFileSync(modalCssPath, 'utf8')
const servicesSource = readFileSync(servicesPath, 'utf8')

test('two structured note blocks create eight owned OCR tasks', () => {
  const plan = buildOcrTaskPlan(fixture)
  assert.equal(plan.noteCount, 2)
  assert.equal(plan.tasks.length, 8)
  assert.deepEqual(plan.tasks.map(task => task.noteIndex), [0, 0, 0, 0, 1, 1, 1, 1])
  assert.deepEqual(plan.tasks.filter(task => task.imageRole === 'cover').map(task => task.noteIndex), [0, 1])
  assert.deepEqual(plan.tasks.filter(task => task.imageRole === 'bodyImage').map(task => task.imageIndex), [2, 3, 4, 2, 3, 4])
  assert.ok(plan.tasks.every(task => task.noteIdentity && task.sourceUrl && task.targetSection))
})

test('five image longform tasks retain physical page order and cover page identity', () => {
  const plan = buildOcrTaskPlan(imageLongformFixture)
  assert.equal(plan.noteCount, 1)
  assert.equal(plan.tasks.length, 5)
  assert.deepEqual(plan.tasks.map(task => task.pageIndex), [1, 2, 3, 4, 5])
  assert.deepEqual(plan.tasks.map(task => task.imageRole), ['cover', 'bodyImage', 'bodyImage', 'bodyImage', 'bodyImage'])
  assert.ok(plan.tasks.every(task => task.sourceUrl.includes('xhscdn.com')))
})

test('cover OCR with opening text becomes body page one and keeps a distinct cover partition', () => {
  const plan = buildOcrTaskPlan(imageLongformFixture)
  const results = plan.tasks.map(task => ({
    ...task,
    taskStatus: 'success',
    result: task.pageIndex === 1
      ? '路线选择记录\n中午吃饭时，同事跟我说她改了路线。'
      : `第 ${task.pageIndex} 页正文延续。`,
    error: '',
  }))
  const merged = applyOcrResultsToStructuredText(imageLongformFixture, results)
  assert.match(merged, /【封面 OCR】\n路线选择记录\n中午吃饭时，同事跟我说她改了路线。/)
  assert.match(merged, /【正文图片 OCR】\n【图片1】\n路线选择记录/)
  assert.ok(merged.indexOf('【图片1】') < merged.indexOf('【图片2】'))
  assert.ok(merged.indexOf('【图片2】') < merged.indexOf('【图片3】'))
  assert.ok(merged.indexOf('【图片3】') < merged.indexOf('【图片4】'))
  assert.ok(merged.indexOf('【图片4】') < merged.indexOf('【图片5】'))
  assert.match(merged, /图片1角色: 封面, 正文第一页/)
})

test('title only cover stays out of combined body OCR', () => {
  const plan = buildOcrTaskPlan(imageLongformFixture)
  const results = plan.tasks.map(task => ({
    ...task,
    taskStatus: 'success',
    result: task.pageIndex === 1 ? '路线选择记录' : `第 ${task.pageIndex} 页正文。`,
    error: '',
  }))
  const merged = applyOcrResultsToStructuredText(imageLongformFixture, results)
  assert.match(merged, /【封面 OCR】\n路线选择记录/)
  assert.doesNotMatch(merged, /【正文图片 OCR】\n【图片1】/)
  assert.match(merged, /【正文图片 OCR】\n【图片2】/)
})

test('multiline dialogue cover survives an OCR title mismatch and becomes page one', () => {
  const plan = buildOcrTaskPlan(imageLongformFixture)
  const results = plan.tasks.map(task => ({
    ...task,
    taskStatus: 'success',
    result: task.pageIndex === 1
      ? '路线选泽纪录\n中午见到同事。\n她说：“我们已经换路线了。”'
      : `第 ${task.pageIndex} 页正文。`,
    error: '',
  }))
  const merged = applyOcrResultsToStructuredText(imageLongformFixture, results)
  assert.match(merged, /【正文图片 OCR】\n【图片1】\n路线选泽纪录/)
  assert.match(merged, /图片1角色: 封面, 正文第一页/)
})

test('single line title OCR mismatch remains cover only', () => {
  const plan = buildOcrTaskPlan(imageLongformFixture)
  const results = plan.tasks.map(task => ({
    ...task,
    taskStatus: 'success',
    result: task.pageIndex === 1 ? '路线选泽纪录' : `第 ${task.pageIndex} 页正文。`,
    error: '',
  }))
  const merged = applyOcrResultsToStructuredText(imageLongformFixture, results)
  assert.doesNotMatch(merged, /【正文图片 OCR】\n【图片1】/)
})

test('failed first image marks the longform partial and identifies page one', () => {
  const plan = buildOcrTaskPlan(imageLongformFixture)
  const results = plan.tasks.map(task => task.pageIndex === 1
    ? { ...task, taskStatus: 'failed', result: '', error: '图片地址解析失败' }
    : { ...task, taskStatus: 'success', result: `第 ${task.pageIndex} 页正文。`, error: '' })
  const merged = applyOcrResultsToStructuredText(imageLongformFixture, results)
  assert.doesNotMatch(merged, /【图片1】/)
  assert.match(merged, /正文图片 OCR: 部分完成/)
  assert.match(merged, /OCR 成功页数: 4/)
  assert.match(merged, /OCR 失败页数: 1/)
  assert.match(merged, /失败页: 图片1/)
  assert.match(merged, /内容完整度: 部分完整/)
  assert.doesNotMatch(merged, /正文图片 OCR: 未执行/)
})

test('failed middle page leaves an explicit gap without reordering later pages', () => {
  const plan = buildOcrTaskPlan(imageLongformFixture)
  const results = plan.tasks.map(task => task.pageIndex === 3
    ? { ...task, taskStatus: 'failed', result: '', error: '图片下载失败' }
    : {
        ...task,
        taskStatus: 'success',
        result: task.pageIndex === 1 ? '路线选择记录\n第一页开场。' : `第 ${task.pageIndex} 页正文。`,
        error: '',
      })
  const merged = applyOcrResultsToStructuredText(imageLongformFixture, results)
  assert.ok(merged.indexOf('【图片2】') < merged.indexOf('【图片4】'))
  assert.doesNotMatch(merged, /【图片3】/)
  assert.match(merged, /失败页: 图片3/)
  assert.match(merged, /正文图片 OCR: 部分完成/)
})

test('all five successful pages synchronize complete status and counts', () => {
  const plan = buildOcrTaskPlan(imageLongformFixture)
  const results = plan.tasks.map(task => ({
    ...task,
    taskStatus: 'success',
    result: task.pageIndex === 1 ? '路线选择记录\n第一页正文。' : `第 ${task.pageIndex} 页正文。`,
    error: '',
  }))
  const merged = applyOcrResultsToStructuredText(imageLongformFixture, results)
  assert.match(merged, /封面 OCR: 完成/)
  assert.match(merged, /正文图片 OCR: 完整/)
  assert.match(merged, /OCR 成功页数: 5/)
  assert.match(merged, /OCR 未成功页数: 0/)
  assert.match(merged, /OCR 跳过页数: 0/)
  assert.match(merged, /未成功页: 无/)
  assert.doesNotMatch(merged, /失败页: 无/)
  assert.match(merged, /内容完整度: 完整/)
  assert.doesNotMatch(merged, /正文图片 OCR: 未执行/)
})

test('more than one thousand OCR characters remain intact after merge and rerun', () => {
  const plan = buildOcrTaskPlan(imageLongformFixture)
  const longText = `路线选择记录\n${'完整原文段落。'.repeat(220)}`
  const results = plan.tasks.map(task => ({
    ...task,
    taskStatus: 'success',
    result: task.pageIndex === 1 ? longText : `第 ${task.pageIndex} 页正文。`,
    error: '',
  }))
  const once = applyOcrResultsToStructuredText(imageLongformFixture, results)
  const twice = applyOcrResultsToStructuredText(once, results)
  assert.ok(longText.length > 1000)
  assert.equal((twice.match(new RegExp(longText.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'g')) || []).length, 2)
  assert.equal((twice.match(/【图片1】/g) || []).length, 1)
})

test('payload separates trace text from clean ordered body text', () => {
  const plan = buildOcrTaskPlan(imageLongformFixture)
  const results = plan.tasks.map(task => ({
    ...task,
    taskStatus: 'success',
    result: task.pageIndex === 1
      ? '路线选择记录\n第一页开场，用户自然写出图片1。'
      : `第 ${task.pageIndex} 页正文。`,
    error: '',
  }))
  const traceText = applyOcrResultsToStructuredText(imageLongformFixture, results)
  const payload = buildTextImportPayload(traceText)
  const item = payload.items[0]
  assert.equal(payload.previewText, traceText)
  assert.match(item.traceText, /【图片1】/)
  assert.equal(item.title, '路线选择记录')
  assert.ok(item.cleanBodyText.startsWith('第一页开场，用户自然写出图片1。'))
  assert.ok(item.cleanBodyText.indexOf('第 2 页正文。') < item.cleanBodyText.indexOf('第 5 页正文。'))
  assert.doesNotMatch(item.cleanBodyText, /【(?:封面 OCR|正文图片 OCR|图片\d+)】/)
  assert.doesNotMatch(item.cleanBodyText, /https?:\/\//)
  assert.doesNotMatch(item.cleanBodyText, /OCR 成功页数|采集状态|内容完整度/)
  assert.equal(item.bodyPageCount, 5)
  assert.deepEqual(item.pageItems.map(page => page.pageIndex), [1, 2, 3, 4, 5])
  assert.deepEqual(item.pageItems[0].imageRole, ['cover', 'bodyPage'])
})

test('multiline title dedupe removes only the leading exact title', () => {
  const title = '小升初路线选择记录'
  const body = '小升初路线\n选择记录\n开场正文。\n小升初路线选择记录再次出现。'
  assert.equal(
    stripLeadingDuplicateTitle(title, body),
    '开场正文。\n小升初路线选择记录再次出现。',
  )
})

test('title dedupe accepts NFKC zero width and whitespace only', () => {
  assert.equal(stripLeadingDuplicateTitle('Ａ B', '\u200bA\tB\n正文。'), '正文。')
  assert.equal(stripLeadingDuplicateTitle('标题', '标题有差异\n正文。'), '标题有差异\n正文。')
})

test('failed page remains traceable but never enters clean body', () => {
  const plan = buildOcrTaskPlan(imageLongformFixture)
  const results = plan.tasks.map(task => task.pageIndex === 3
    ? { ...task, taskStatus: 'failed', result: '', error: '合成失败原因' }
    : {
        ...task,
        taskStatus: 'success',
        result: task.pageIndex === 1 ? '路线选择记录\n第一页正文。' : `第 ${task.pageIndex} 页正文。`,
        error: '',
      })
  const payload = buildTextImportPayload(applyOcrResultsToStructuredText(imageLongformFixture, results))
  const item = payload.items[0]
  assert.equal(item.bodyCompleteness, '部分完成')
  assert.equal(item.pageItems.find(page => page.pageIndex === 3).ocrStatus, 'failed')
  assert.doesNotMatch(item.cleanBodyText, /失败|图片3/)
  assert.ok(item.cleanBodyText.indexOf('第 2 页正文。') < item.cleanBodyText.indexOf('第 4 页正文。'))
})

test('plain structured page description remains importable clean body', () => {
  const payload = buildTextImportPayload(imageLongformFixture.replace(
    '【页面描述】\n',
    '【页面描述】\n普通正文原文。\n',
  ))
  assert.equal(payload.items[0].cleanBodyText, '普通正文原文。')
})

test('ImportPage sends trace and clean body payload separately', () => {
  assert.match(importPageSource, /const importPayload = buildTextImportPayload\(contentText\)/)
  assert.match(importPageSource, /text: importPayload\.previewText/)
  assert.match(importPageSource, /clean_body_payload: JSON\.stringify\(importPayload\.items\)/)
  assert.match(importPageSource, /body_image_page_count \?\? it\.body_image_url_count/)
})

test('malformed image URL remains an owned task for an explicit page failure', () => {
  const malformed = imageLongformFixture.replace(
    /图片3: https:\/\/[^\n]+/,
    '图片3: malformed-image-address',
  )
  const plan = buildOcrTaskPlan(malformed)
  assert.equal(plan.tasks.length, 5)
  assert.equal(plan.unresolvedCount, 0)
  const pageThree = plan.tasks.find(task => task.pageIndex === 3)
  assert.equal(pageThree.sourceUrl, 'malformed-image-address')
})

test('application modal replaces native confirm and one click opens one plan', () => {
  assert.match(importPageSource, /import \{[^}]*\bDialog\b[^}]*\} from '\.\.\/\.\.\/components\/ui'/)
  assert.match(importPageSource, /<Dialog/)
  assert.equal((importPageSource.match(/<Dialog/g) || []).length, 1)
  assert.doesNotMatch(importPageSource, /window\.confirm|window\.alert|window\.prompt/)
  assert.match(importPageSource, /setUrlOcrConfirmPlan\(\{ \.\.\.plan, sourceText: contentText \}\)/)
  assert.match(modalCssSource, /position:\s*fixed/)
  assert.match(modalCssSource, /align-items:\s*center/)
  assert.match(modalCssSource, /justify-content:\s*center/)
})

test('cancel path performs zero OCR requests', () => {
  const plan = buildOcrTaskPlan(fixture)
  assert.equal(plan.tasks.length, 8)
  const cancelHandler = importPageSource.match(/const cancelUrlBatchOcr = \(\) => \{[\s\S]*?\n {2}\}/)?.[0] || ''
  assert.match(cancelHandler, /setUrlOcrConfirmPlan\(null\)/)
  assert.doesNotMatch(cancelHandler, /apiFetch|setContentText/)
})

test('image URLs outside complete note blocks stay unresolved', () => {
  const plan = buildOcrTaskPlan(`${fixture}\n图片9: https://sns-webpic-qc.xhscdn.com/orphan.jpg`)
  assert.equal(plan.tasks.length, 8)
  assert.equal(plan.unresolvedCount, 1)
})

test('runner executes eight tasks once and blocks a duplicate run', async () => {
  const plan = buildOcrTaskPlan(fixture)
  const runner = createOcrBatchRunner()
  let requests = 0
  const executeTask = async task => {
    requests += 1
    await Promise.resolve()
    return { ...task, taskStatus: 'success', result: `OCR-${task.taskId}`, error: '' }
  }
  const first = runner.run(plan.tasks, { executeTask })
  const duplicate = await runner.run(plan.tasks, { executeTask })
  const completed = await first
  assert.equal(completed.started, true)
  assert.equal(duplicate.started, false)
  assert.equal(requests, 8)
  assert.equal(completed.results.length, 8)
})

test('progress covers zero through eight and completion fires once', async () => {
  const plan = buildOcrTaskPlan(fixture)
  const runner = createOcrBatchRunner()
  const progress = []
  let completions = 0
  await runner.run(plan.tasks, {
    executeTask: async task => ({ ...task, taskStatus: 'success', result: '文字', error: '' }),
    onProgress: (completed, total) => progress.push(`${completed}/${total}`),
    onComplete: () => { completions += 1 },
  })
  assert.deepEqual(progress, ['0/8', '1/8', '2/8', '3/8', '4/8', '5/8', '6/8', '7/8', '8/8'])
  assert.equal(completions, 1)
})

test('one failed image does not stop later tasks', async () => {
  const plan = buildOcrTaskPlan(fixture)
  const runner = createOcrBatchRunner()
  const result = await runner.run(plan.tasks, {
    executeTask: async task => {
      if (task.taskId.endsWith(':2')) throw new Error('图片下载超时')
      return { ...task, taskStatus: 'success', result: `完成-${task.taskId}`, error: '' }
    },
  })
  assert.equal(result.results.length, 8)
  assert.equal(result.results.filter(item => item.taskStatus === 'failed').length, 2)
  assert.equal(result.results.filter(item => item.taskStatus === 'success').length, 6)
})

test('OCR results stay inside their note and target partition', () => {
  const plan = buildOcrTaskPlan(fixture)
  const results = plan.tasks.map(task => ({
    ...task,
    taskStatus: 'success',
    result: `笔记${task.noteIndex + 1}-${task.imageRole}-${task.imageIndex}`,
    error: '',
  }))
  const merged = applyOcrResultsToStructuredText(fixture, results)
  const blocks = merged.match(/---笔记START---[\s\S]*?---笔记END---/g)
  assert.equal(blocks.length, 2)
  assert.match(blocks[0], /【封面 OCR】\n笔记1-cover-0/)
  assert.match(blocks[0], /【正文图片 OCR】\n【图片2】\n笔记1-bodyImage-2/)
  assert.doesNotMatch(blocks[0], /笔记2-/)
  assert.match(blocks[1], /【封面 OCR】\n笔记2-cover-0/)
  assert.match(blocks[1], /【图片4】\n笔记2-bodyImage-4/)
  assert.doesNotMatch(blocks[1], /笔记1-/)
})

test('rerun replaces matching OCR slots and failed tasks preserve existing text', () => {
  const plan = buildOcrTaskPlan(fixture)
  const first = plan.tasks.map(task => ({ ...task, taskStatus: 'success', result: `旧-${task.taskId}`, error: '' }))
  const once = applyOcrResultsToStructuredText(fixture, first)
  const second = plan.tasks.map(task => task.noteIndex === 0 && task.imageIndex === 2
    ? { ...task, taskStatus: 'success', result: '新结果', error: '' }
    : { ...task, taskStatus: 'failed', result: '', error: '图片下载超时' })
  const twice = applyOcrResultsToStructuredText(once, second)
  assert.match(twice, /【图片2】\n新结果/)
  assert.doesNotMatch(twice, new RegExp(`旧-${plan.tasks[1].taskId}`))
  assert.match(twice, new RegExp(`旧-${plan.tasks[2].taskId}`))
  assert.doesNotMatch(twice, /\[识别失败\]/)
})

test('summary groups safe reasons and lists notes needing review once', () => {
  const plan = buildOcrTaskPlan(fixture)
  const results = plan.tasks.map((task, index) => ({
    ...task,
    taskStatus: index < 6 ? 'success' : 'failed',
    result: index < 6 ? '文字' : '',
    error: index === 6 ? '图片地址未通过安全校验' : '图片下载超时',
  }))
  const summary = summarizeOcrResults(results)
  assert.equal(summary.successful, 6)
  assert.equal(summary.skipped, 0)
  assert.equal(summary.failed, 2)
  assert.deepEqual(summary.failureReasons, [
    { reason: '图片地址未通过安全校验', count: 1 },
    { reason: '图片下载超时', count: 1 },
  ])
  assert.deepEqual(summary.reviewNoteIndexes, [1])
})

test('recent imports request record_date ordering and refresh after confirmation', () => {
  assert.match(importPageSource, /const recentParams = \{ accountId: selectedAccount, sort: 'record_date', sortOrder: 'desc', limit: 10 \}/)
  assert.match(importPageSource, /loadRecentNotes\(\)/)
  assert.doesNotMatch(importPageSource, /recentNotes[^\n]*sort\([^\n]*views/)
  assert.match(importPageSource, /导入时间/)
  assert.match(importPageSource, /note\.record_date/)
  assert.match(importPageSource, /useAsyncResource\(selectedAccount \? requestKeys.notes\(recentParams\) : null/)
  assert.match(importPageSource, /recentResource.data \|\| \[\]/)
  assert.match(servicesSource, /sort_order:\s*params\.sortOrder/)
  assert.match(servicesSource, /cache:\s*force \? 'no-store' : 'default'/)

  const recentLoader = importPageSource.match(/const recentParams[\s\S]*?const loadRecentNotes = recentResource.reload/)?.[0] || ''
  assert.ok(recentLoader)
  assert.doesNotMatch(recentLoader, /sort\([^)]*(?:views|reads|likes|collects|comments|engagement)/i)
})

test('recent import table keeps core import time first and publish time last', () => {
  const table = importPageSource.match(/<table className="import-recent-table">[\s\S]*?<\/table>/)?.[0] || ''
  const headers = [...table.matchAll(/<th[^>]*>([^<]+)<\/th>/g)].map(match => match[1])
  assert.deepEqual(headers, ['笔记', '导入时间', '数据表现', '正文', '封面', '发布时间'])

  const row = table.match(/<tr key=\{note\.id\}[\s\S]*?<\/tr>/)?.[0] || ''
  const cellClasses = [...row.matchAll(/<td className="([^"]+)">/g)].map(match => match[1])
  assert.deepEqual(cellClasses, ['col-note', 'col-import-time', 'col-stats', 'col-content', 'col-cover', 'col-date'])
  assert.match(row, /note\.publish_date\?\.slice\(0, 10\) \|\| '未记录'/)
  assert.doesNotMatch(table, /recentNotes[^\n]*sort\(/)
})
