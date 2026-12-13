const NOTE_BLOCK_PATTERN = /---笔记START---[\s\S]*?---笔记END---/g
const PARTITION_BOUNDARY = /\n(?=(?:【(?:页面描述|话题标签|封面 OCR|正文图片 OCR|采集状态)】|封面:|图片\d+:|---笔记END---))/
const NATURAL_TEXT_PATTERN = /[\u4e00-\u9fffA-Za-z0-9]/
const OCR_STATUS_LINE_PATTERN = /^(?:封面 OCR|正文图片 OCR|OCR 成功页数|OCR 失败页数|OCR 未成功页数|OCR 跳过页数|失败页|未成功页|跳过页|图片1角色|内容完整度)\s*[:：]/
const ZERO_WIDTH_PATTERN = /[\u200B-\u200D\u2060\uFEFF]/g

function normalizeSourceUrl(rawUrl) {
  const value = String(rawUrl || '').trim()
  if (value.startsWith('//')) return `https:${value}`
  return value
}

function readTopLevelValue(block, field) {
  const match = block.match(new RegExp(`^${field}:\\s*(.+)$`, 'm'))
  return match ? match[1].trim() : ''
}

function readPartition(block, marker) {
  const label = `【${marker}】`
  const labelIndex = block.indexOf(label)
  if (labelIndex < 0) return null
  const lineEnd = block.indexOf('\n', labelIndex + label.length)
  const contentStart = lineEnd < 0 ? labelIndex + label.length : lineEnd + 1
  const rest = block.slice(contentStart)
  const boundary = rest.match(PARTITION_BOUNDARY)
  const contentEnd = boundary ? contentStart + boundary.index : block.length
  return {
    content: block.slice(contentStart, contentEnd).trim(),
    contentStart,
    contentEnd,
  }
}

function replacePartition(block, marker, content) {
  const partition = readPartition(block, marker)
  if (!partition) return block
  return block.slice(0, partition.contentStart) + content.trim() + block.slice(partition.contentEnd)
}

function parseBodyOcrSlots(content) {
  const slots = new Map()
  const pattern = /【图片(\d+)】\s*\n([\s\S]*?)(?=\n\s*【图片\d+】|$)/g
  let match
  while ((match = pattern.exec(content || '')) !== null) {
    slots.set(Number(match[1]), match[2].trim())
  }
  return slots
}

function normalizeTitleForDedupe(value) {
  return String(value || '')
    .normalize('NFKC')
    .replace(ZERO_WIDTH_PATTERN, '')
    .replace(/\s+/g, ' ')
    .trim()
}

export function stripLeadingDuplicateTitle(title, bodyText) {
  const expected = normalizeTitleForDedupe(title)
  const lines = String(bodyText || '').replace(/\r\n?/g, '\n').split('\n')
  if (!expected || lines.length === 0) return String(bodyText || '').trim()

  let leadingBlankCount = 0
  while (leadingBlankCount < lines.length && !lines[leadingBlankCount].trim()) leadingBlankCount += 1
  const candidates = lines.slice(leadingBlankCount, leadingBlankCount + 3)
  let matchedLineCount = 0
  for (let count = 1; count <= candidates.length; count += 1) {
    if (normalizeTitleForDedupe(candidates.slice(0, count).join('')) === expected) {
      matchedLineCount = count
    }
  }
  if (matchedLineCount === 0) return String(bodyText || '').trim()
  return lines.slice(leadingBlankCount + matchedLineCount).join('\n').trim()
}

function readImageReferences(block) {
  const references = new Map()
  const pattern = /^(封面|图片(\d+)):\s*(.+)$/gm
  let match
  while ((match = pattern.exec(block || '')) !== null) {
    const pageIndex = match[1] === '封面' ? 1 : Number(match[2])
    references.set(pageIndex, normalizeSourceUrl(match[3]))
  }
  return references
}

function readFailedPageIndexes(collectionStatus) {
  const indexes = new Set()
  const match = String(collectionStatus || '').match(/^(?:失败页|未成功页)\s*[:：]\s*(.+)$/m)
  if (!match || match[1].trim() === '无') return indexes
  for (const item of match[1].matchAll(/图片\s*(\d+)/g)) indexes.add(Number(item[1]))
  return indexes
}

function readSkippedPageIndexes(collectionStatus) {
  const indexes = new Set()
  const match = String(collectionStatus || '').match(/^跳过页\s*[:：]\s*(.+)$/m)
  if (!match || match[1].trim() === '无') return indexes
  for (const item of match[1].matchAll(/图片\s*(\d+)/g)) indexes.add(Number(item[1]))
  return indexes
}

function buildCleanBodyItem(block, noteIndex) {
  const title = readTopLevelValue(block, '标题')
  const link = readTopLevelValue(block, '链接')
  const bodyPartition = readPartition(block, '正文图片 OCR')
  const pageDescription = readPartition(block, '页面描述')?.content || ''
  const collectionStatus = readPartition(block, '采集状态')?.content || ''
  const slots = parseBodyOcrSlots(bodyPartition?.content || '')
  const references = readImageReferences(block)
  const failedPages = readFailedPageIndexes(collectionStatus)
  const skippedPages = readSkippedPageIndexes(collectionStatus)
  const imageOneIsBody = /^图片1角色\s*[:：]\s*.*正文第一页/m.test(collectionStatus)
  const declaredStatus = collectionStatus.match(/^正文图片 OCR\s*[:：]\s*(.+)$/m)?.[1]?.trim() || ''
  const allPageIndexes = new Set([...references.keys(), ...slots.keys(), ...failedPages, ...skippedPages])
  const pageItems = [...allPageIndexes]
    .sort((left, right) => left - right)
    .map(pageIndex => ({
      pageIndex,
      rawText: slots.get(pageIndex) || '',
      imageRole: pageIndex === 1
        ? (imageOneIsBody || slots.has(1) ? ['cover', 'bodyPage'] : ['cover'])
        : ['bodyPage'],
      ocrStatus: slots.has(pageIndex)
        ? 'success'
        : (skippedPages.has(pageIndex) ? 'skipped' : (declaredStatus === '未执行' ? 'not_started' : 'failed')),
      imageRef: references.get(pageIndex) || '',
    }))

  const successfulPageTexts = pageItems
    .filter(item => item.ocrStatus === 'success' && hasNaturalText(item.rawText))
    .map(item => item.rawText.trim())
  let cleanBodyText = successfulPageTexts.join('\n\n')
  if (!cleanBodyText && hasNaturalText(pageDescription)) cleanBodyText = pageDescription.trim()
  cleanBodyText = stripLeadingDuplicateTitle(title, cleanBodyText)

  const bodyPages = pageItems.filter(item => item.imageRole.includes('bodyPage'))
  const successfulBodyPages = bodyPages.filter(item => item.ocrStatus === 'success').length
  const bodyCompleteness = bodyPages.length > 0 && successfulBodyPages === bodyPages.length
    ? '完整'
    : (successfulBodyPages > 0 ? '部分完成' : (declaredStatus === '失败' ? '失败' : '未执行'))
  return {
    noteIndex,
    title,
    identity: link || title || `note-block-${noteIndex + 1}`,
    traceText: block,
    cleanBodyText,
    bodyCompleteness,
    bodyPageCount: successfulPageTexts.length,
    pageItems,
  }
}

export function buildTextImportPayload(text) {
  const previewText = String(text || '')
  const blocks = previewText.match(NOTE_BLOCK_PATTERN) || []
  return {
    previewText,
    items: blocks.map((block, noteIndex) => buildCleanBodyItem(block, noteIndex)),
  }
}

function hasNaturalText(value) {
  const text = String(value || '')
    .replace(/https?:\/\/\S+/gi, '')
    .replace(/[#＃][^\s#＃]+/g, '')
    .replace(/[[\]【】*_`|=：:\s-]/g, '')
  return NATURAL_TEXT_PATTERN.test(text)
}

function normalizeComparableText(value) {
  return String(value || '')
    .toLowerCase()
    .replace(/[^\u4e00-\u9fffA-Za-z0-9]/g, '')
}

function coverHasBodyText(title, coverText, declaredImageLongform) {
  if (!hasNaturalText(coverText)) return false
  const normalizedCover = normalizeComparableText(coverText)
  const normalizedTitle = normalizeComparableText(title)
  if (!normalizedTitle) return declaredImageLongform
  if (normalizedCover === normalizedTitle) return false
  if (normalizedCover.includes(normalizedTitle)) {
    return hasNaturalText(normalizedCover.replace(normalizedTitle, ''))
  }
  if (declaredImageLongform) return true
  const naturalLines = String(coverText || '')
    .split(/\r?\n/)
    .map(line => line.trim())
    .filter(hasNaturalText)
  return naturalLines.length > 1 && /[：“”"']/.test(String(coverText || ''))
}

function resultPageIndex(result) {
  return Number(result.pageIndex || (result.imageRole === 'cover' ? 1 : result.imageIndex))
}

function resultPageLabel(result) {
  return `图片${resultPageIndex(result)}`
}

function taskSucceeded(result) {
  return result.taskStatus === 'success' && hasNaturalText(result.result)
}

function taskSkipped(result) {
  return ['skipped', 'no_text'].includes(result.taskStatus)
}

function replaceCollectionStatus(block, lines) {
  const partition = readPartition(block, '采集状态')
  if (!partition) return block
  const preserved = partition.content
    .split(/\r?\n/)
    .map(line => line.trim())
    .filter(line => line && !OCR_STATUS_LINE_PATTERN.test(line))
  return replacePartition(block, '采集状态', [...preserved, ...lines].join('\n'))
}

function bodyOcrRunStatus(results) {
  if (results.length === 0) return '未执行'
  const successful = results.filter(taskSucceeded).length
  const incomplete = results.length - successful
  if (successful === results.length) return '完整'
  if (successful > 0 && incomplete > 0) return '部分完成'
  return '失败'
}

function inferCoverBodyRole(block, noteResults) {
  const declaredType = readTopLevelValue(block, '内容类型')
  const declaredImageLongform = ['纯图片长文', '混合长文'].includes(declaredType)
  const pageDescription = readPartition(block, '页面描述')?.content || ''
  const bodyResults = noteResults.filter(result => result.imageRole === 'bodyImage')
  const hasSuccessfulBodyPage = bodyResults.some(taskSucceeded)
  return {
    affectsBodyCompleteness: declaredImageLongform || (!hasNaturalText(pageDescription) && hasSuccessfulBodyPage),
    declaredImageLongform,
  }
}

export function buildOcrTaskPlan(text) {
  const sourceText = String(text || '')
  const notes = []
  const tasks = []
  const matches = sourceText.match(NOTE_BLOCK_PATTERN) || []

  matches.forEach((block, noteIndex) => {
    const link = readTopLevelValue(block, '链接')
    const title = readTopLevelValue(block, '标题')
    const contentType = readTopLevelValue(block, '内容类型')
    const noteIdentity = link || title || `note-block-${noteIndex + 1}`
    const note = { noteIndex, noteIdentity, title, link, contentType }
    notes.push(note)

    const imagePattern = /^(封面|图片(\d+)):\s*(.+)$/gm
    let imageMatch
    while ((imageMatch = imagePattern.exec(block)) !== null) {
      const sourceUrl = normalizeSourceUrl(imageMatch[3])
      const imageRole = imageMatch[1] === '封面' ? 'cover' : 'bodyImage'
      const imageIndex = imageRole === 'cover' ? 0 : Number(imageMatch[2])
      if (!sourceUrl) continue
      tasks.push({
        taskId: `${noteIndex}:${imageRole}:${imageIndex}`,
        noteIndex,
        noteIdentity,
        imageRole,
        imageIndex,
        pageIndex: imageRole === 'cover' ? 1 : imageIndex,
        sourceUrl,
        targetSection: imageRole === 'cover' ? '封面 OCR' : '正文图片 OCR',
        taskStatus: 'pending',
        result: '',
        error: '',
      })
    }
  })

  const allImageLines = sourceText.match(/^(?:封面|图片\d+):\s*\S+$/gm) || []
  return {
    noteCount: notes.length,
    notes,
    tasks,
    unresolvedCount: Math.max(0, allImageLines.length - tasks.length),
  }
}

export function sanitizeOcrErrorReason(error) {
  const raw = String(error || '').replace(/https?:\/\/\S+/gi, '图片地址已隐藏').trim()
  if (!raw) return '识别失败'
  if (/超时/.test(raw)) return '图片下载超时'
  if (/安全|允许范围|地址不安全/.test(raw)) return '图片地址未通过安全校验'
  if (/过大/.test(raw)) return '图片文件过大'
  if (/有效图片|图片格式|Content-Type/i.test(raw)) return '图片格式无效'
  if (/无文字/.test(raw)) return '图片未识别到文字'
  return raw.slice(0, 80)
}

export function createOcrBatchRunner() {
  let running = false

  return {
    isRunning: () => running,
    async run(tasks, { executeTask, onProgress, onComplete } = {}) {
      if (running) return { started: false, results: [] }
      running = true
      const queue = Array.isArray(tasks) ? tasks : []
      const results = []
      onProgress?.(0, queue.length)

      try {
        for (let index = 0; index < queue.length; index += 1) {
          const task = queue[index]
          try {
            const result = await executeTask(task)
            results.push({ ...task, ...result })
          } catch (error) {
            results.push({
              ...task,
              taskStatus: 'failed',
              result: '',
              error: sanitizeOcrErrorReason(error?.message || error),
            })
          }
          onProgress?.(index + 1, queue.length)
        }
        const completed = { started: true, results }
        onComplete?.(completed)
        return completed
      } finally {
        running = false
      }
    },
  }
}

export function applyOcrResultsToStructuredText(text, results) {
  const byNote = new Map()
  ;(results || []).forEach(result => {
    if (!byNote.has(result.noteIndex)) byNote.set(result.noteIndex, [])
    byNote.get(result.noteIndex).push(result)
  })

  let noteIndex = 0
  return String(text || '').replace(NOTE_BLOCK_PATTERN, block => {
    const noteResults = byNote.get(noteIndex) || []
    noteIndex += 1
    let nextBlock = block

    const coverResult = noteResults.find(result => (
      result.imageRole === 'cover'
      && taskSucceeded(result)
    ))
    if (coverResult) {
      nextBlock = replacePartition(nextBlock, '封面 OCR', coverResult.result)
    }

    const bodySuccesses = noteResults.filter(result => (
      result.imageRole === 'bodyImage'
      && taskSucceeded(result)
    ))
    const existing = readPartition(nextBlock, '正文图片 OCR')
    const slots = parseBodyOcrSlots(existing?.content || '')
    const coverRole = inferCoverBodyRole(nextBlock, noteResults)
    const title = readTopLevelValue(nextBlock, '标题')
    const coverEntersBody = Boolean(coverResult) && coverRole.affectsBodyCompleteness && coverHasBodyText(
      title,
      coverResult.result,
      coverRole.declaredImageLongform,
    )
    if (coverEntersBody) {
      slots.set(1, String(coverResult.result).trim())
    }
    bodySuccesses.forEach(result => slots.set(resultPageIndex(result), String(result.result).trim()))
    if (slots.size > 0) {
      const bodyContent = [...slots.entries()]
        .sort(([left], [right]) => left - right)
        .map(([imageIndex, value]) => `【图片${imageIndex}】\n${value}`)
        .join('\n\n')
      nextBlock = replacePartition(nextBlock, '正文图片 OCR', bodyContent)
    }

    const coverTask = noteResults.find(result => result.imageRole === 'cover')
    const bodyRelevantResults = noteResults.filter(result => result.imageRole === 'bodyImage')
    if (coverRole.affectsBodyCompleteness && coverTask) bodyRelevantResults.push(coverTask)
    const bodyStatus = bodyOcrRunStatus(bodyRelevantResults)
    const successful = noteResults.filter(taskSucceeded)
    const skipped = noteResults.filter(taskSkipped)
    const failed = noteResults.filter(result => !taskSucceeded(result) && !taskSkipped(result))
    const coverStatus = !coverTask
      ? '未执行'
      : (taskSucceeded(coverTask) ? '完成' : (taskSkipped(coverTask) ? '跳过' : '失败'))
    const completeness = bodyStatus === '完整'
      ? '完整'
      : (bodyStatus === '部分完成' ? '部分完整' : '不完整')
    const failedPages = failed.map(resultPageLabel)
    const skippedPages = skipped.map(resultPageLabel)
    nextBlock = replaceCollectionStatus(nextBlock, [
      `封面 OCR: ${coverStatus}`,
      `正文图片 OCR: ${bodyStatus}`,
      `OCR 成功页数: ${successful.length}`,
      `${failed.length > 0 ? 'OCR 失败页数' : 'OCR 未成功页数'}: ${failed.length}`,
      `OCR 跳过页数: ${skipped.length}`,
      `${failedPages.length ? '失败页' : '未成功页'}: ${failedPages.length ? failedPages.join('、') : '无'}`,
      `跳过页: ${skippedPages.length ? skippedPages.join('、') : '无'}`,
      `图片1角色: ${coverRole.affectsBodyCompleteness ? '封面, 正文第一页' : '封面'}`,
      `内容完整度: ${completeness}`,
    ])

    return nextBlock
  })
}

export function summarizeOcrResults(results) {
  const items = results || []
  const successful = items.filter(taskSucceeded).length
  const skipped = items.filter(taskSkipped).length
  const failed = items.length - successful - skipped
  const reasonCounts = new Map()
  const reviewNoteIndexes = new Set()

  items.forEach(item => {
    if (item.taskStatus === 'success') return
    reviewNoteIndexes.add(item.noteIndex)
    const reason = sanitizeOcrErrorReason(item.error)
    reasonCounts.set(reason, (reasonCounts.get(reason) || 0) + 1)
  })

  return {
    successful,
    skipped,
    failed,
    failureReasons: [...reasonCounts.entries()].map(([reason, count]) => ({ reason, count })),
    reviewNoteIndexes: [...reviewNoteIndexes].sort((left, right) => left - right),
  }
}

export function formatOcrSummary(summary) {
  const lines = [
    `OCR 完成：${summary.successful} 张成功，${summary.skipped} 张跳过，${summary.failed} 张失败。`,
  ]
  if (summary.failureReasons.length > 0) {
    lines.push('失败原因：')
    summary.failureReasons.forEach(item => lines.push(`· ${item.count} 张：${item.reason}`))
  }
  if (summary.reviewNoteIndexes.length > 0) {
    lines.push(`需要人工检查：${summary.reviewNoteIndexes.map(index => `第 ${index + 1} 篇`).join('、')}`)
  }
  if (summary.unresolvedCount > 0) {
    lines.push(`无法确认归属：${summary.unresolvedCount} 张，未自动处理，需要人工检查。`)
  }
  return lines.join('\n')
}
