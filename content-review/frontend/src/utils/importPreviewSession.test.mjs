import assert from 'node:assert/strict'
import test from 'node:test'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import {
  importPreviewErrorMessage,
  shouldDiscardImportPreview,
} from './importPreviewSession.js'

test('preview lifecycle errors use short Chinese guidance and discard stale state', () => {
  const cases = [
    ['预览不存在，请重新进行预览', '预览已失效，请重新进行预览'],
    ['预览已过期，请重新进行预览', '预览已过期，请重新进行预览'],
    ['预览已确认，不能重复导入，请重新进行预览', '该预览已经确认，无法重复导入，请重新进行预览'],
    ['服务已重启，旧预览已失效，请重新进行预览', '服务已重启，旧预览已失效，请重新进行预览'],
    ['预览类型与当前导入方式不匹配，请重新进行预览', '预览类型与当前导入方式不匹配，请重新进行预览'],
    ['预览与当前账号不匹配，请重新进行预览', '预览与当前账号不匹配，请重新进行预览'],
  ]

  for (const [detail, expected] of cases) {
    assert.equal(importPreviewErrorMessage(detail), expected)
    assert.equal(shouldDiscardImportPreview(detail), true)
  }
})

test('unexpected backend details stay hidden from ordinary users', () => {
  assert.equal(importPreviewErrorMessage("KeyError: 'items'"), '导入未完成，请重新进行预览')
  assert.equal(shouldDiscardImportPreview('临时网络错误'), false)
})

test('retryable write failures keep the current preview', () => {
  const detail = '导入暂未完成，请使用当前预览重试'
  assert.equal(importPreviewErrorMessage(detail), detail)
  assert.equal(shouldDiscardImportPreview(detail), false)
})

test('ImportPage clears stale preview state after lifecycle failures', () => {
  const currentDir = path.dirname(fileURLToPath(import.meta.url))
  const pageSource = fs.readFileSync(path.join(currentDir, '..', 'features', 'import', 'ImportPage.jsx'), 'utf8')
  assert.match(pageSource, /shouldDiscardImportPreview\(result\.detail\)/)
  assert.match(pageSource, /setExcelPreview\(null\)/)
  assert.match(pageSource, /setContentPreview\(null\)/)
})
