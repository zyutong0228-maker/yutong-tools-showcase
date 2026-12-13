import { useAsyncResource } from '../../application/useAsyncResource.js'
import { requestKeys, getNotes, uploadImport, previewTextImport, recognizeImageUrls, confirmNoteImport, saveWeeklyImport, getImportBatches, getImportBatch } from '../../application/services.js'
import ImportPreview from './ImportPreview.jsx'
import { useState, useEffect, useRef } from 'react'
import './ImportPage.css'
import { isPhase3 } from '../../api'
import { Banner, Button, Checkbox, Dialog, DropZone, PageHeader, Select, Spinner, StatusDot, Tabs, useToast } from '../../components/ui'
import { MaterialsWorkspace as _MaterialsWorkspace } from './MaterialsPage.jsx'
import {
  applyOcrResultsToStructuredText,
  buildOcrTaskPlan,
  buildTextImportPayload,
  createOcrBatchRunner,
  formatOcrSummary,
  sanitizeOcrErrorReason,
  summarizeOcrResults,
} from '../../utils/importOcrFlow'
import { formatMetricValue } from '../../utils/numberFormat'
import { buildRecentMaterialStatus } from '../../utils/recentMaterialStatus.js'
import { importPreviewErrorMessage, shouldDiscardImportPreview } from '../../utils/importPreviewSession.js'
import { useUnsavedChanges } from '../../routing/UnsavedChangesContext.jsx'

const IMPORT_MODES = [
  { key: 'excel', label: '笔记数据' },
  { key: 'weekly', label: '账号周数据' },
  { key: 'materials', label: '内容补全' },
]

const OCR_FIELDS = [
  { key: 'followers', label: '粉丝总数' },
  { key: 'new_followers', label: '净涨粉' },
  { key: 'total_likes', label: '周期点赞数' },
  { key: 'total_saves', label: '周期收藏数' },
  { key: 'total_comments', label: '周期评论数' },
  { key: 'profile_visits', label: '主页访客' },
  { key: 'notes_count', label: '笔记数' },
  { key: 'impressions', label: '曝光数' },
  { key: 'views', label: '观看量' },
  { key: 'cover_click_rate', label: '封面点击率' },
]

const RIGHT_PANEL_TIPS = {
  weekly: [
    '打开小红书创作者后台「数据中心」',
    '截图包含粉丝、点赞、曝光等关键指标',
    '支持拖拽、点击上传、粘贴截图',
    '识别结果可人工校对后保存',
    '除粉丝总数外，请录入所选周期内的数据；空白按 0 保存',
  ],
  excel: [
    '支持 .xlsx / .xls 格式',
    '自动识别标题、阅读、点赞、收藏、评论、发布日期',
    '预览会分别标明新增、更新、跳过和待确认记录',
    '异常字段会展示原始值和原因，确认时不会写入',
    '请核对预览日期；缺少年份的笔记保留，但不纳入日期统计',
  ],
  content: [
    '打开笔记详情页',
    '点击油猴脚本「暂存」按钮',
    '浏览完所有笔记后点击「复制全部暂存」',
    '回到这里粘贴导入',
    '采集器按采集时刻换算相对日期，导入不会重新换算，请核对预览日期',
  ],
}

const CONTENT_PLACEHOLDER = `---笔记START---
标题:示例笔记标题
发布时间:2024-01-15
点赞:120
收藏:45
评论:8
正文:
这里是笔记正文内容...
可以有多行
封面:https://example.com/cover.jpg
---笔记END---

（支持多段，每段用 ---笔记START--- 和 ---笔记END--- 包裹）`

function resolveVisibleImportMode(mode) {
  if (mode === 'weekly' || mode === 'materials') return mode
  return 'excel'
}

function ImportPage({
  accountId,
  accounts = [],
  setPage,
  defaultMode,
  onAccountChange,
  onDataChanged,
  onRouteStateChange,
  routeState,
  dataVersion,
}) {
  // === Global State ===
  const [selectedAccount, setSelectedAccount] = useState(accountId || '')
  const recentParams = { accountId: selectedAccount, sort: 'record_date', sortOrder: 'desc', limit: 10 }
  const recentResource = useAsyncResource(selectedAccount ? requestKeys.notes(recentParams) : null,
    ({ signal, force }) => getNotes(recentParams, { signal, force }), dataVersion)
  const recentNotes = recentResource.data || []
  const loadRecentNotes = recentResource.reload
  const [batches, setBatches] = useState([])
  const toastApi = useToast()
  const toastRef = useRef(toastApi)
  toastRef.current = toastApi
  const [importMode, setImportMode] = useState(() => resolveVisibleImportMode(defaultMode))
  const [noteImportSource, setNoteImportSource] = useState(() => defaultMode === 'content' ? 'text' : 'excel')

  // === OCR / Weekly State ===
  const [ocrLoading, setOcrLoading] = useState(false)
  const [ocrError, setOcrError] = useState('')
  const [ocrForm, setOcrForm] = useState(() => {
    const init = { week_date: '' }
    OCR_FIELDS.forEach(f => { init[f.key] = '' })
    return init
  })
  const [weeklySaving, setWeeklySaving] = useState(false)

  // === Excel State ===
  const [excelLoading, setExcelLoading] = useState(false)
  const [excelOverwrite, setExcelOverwrite] = useState(false)
  const [excelFile, setExcelFile] = useState(null)
  const [excelResult, setExcelResult] = useState(null)
  const [excelPreview, setExcelPreview] = useState(null)
  const [excelConfirmChecked, setExcelConfirmChecked] = useState(false)
  const [excelImporting, setExcelImporting] = useState(false)
  const [excelRecalcStatus, setExcelRecalcStatus] = useState(null)
  const fileInputRef = useRef(null)
  const excelOverwriteDebounceRef = useRef(null)

  // === Content State ===
  const [contentText, setContentText] = useState('')
  const [contentLoading, setContentLoading] = useState(false)
  const [contentResult, setContentResult] = useState(null)
  const [contentPreview, setContentPreview] = useState(null)
  const [contentConfirmChecked, setContentConfirmChecked] = useState(false)
  const [contentImporting, setContentImporting] = useState(false)
  const [ocrForContentLoading, setOcrForContentLoading] = useState(false)
  const [ocrForContentError, setOcrForContentError] = useState('')
  const [ocrForContentImages, setOcrForContentImages] = useState([])

  // === URL Batch OCR State ===
  const [urlOcrLoading, setUrlOcrLoading] = useState(false)
  const [urlOcrStatus, setUrlOcrStatus] = useState('')
  const [urlOcrConfirmPlan, setUrlOcrConfirmPlan] = useState(null)
  const [urlOcrProgress, setUrlOcrProgress] = useState({ completed: 0, total: 0 })
  const urlOcrRunnerRef = useRef(null)
  if (!urlOcrRunnerRef.current) urlOcrRunnerRef.current = createOcrBatchRunner()

  const handleOcrFileRef = useRef(null)
  const hasUnsavedImport = importMode !== 'materials' && Boolean(
    excelFile || excelPreview || contentPreview || contentText.trim() ||
    ocrForContentImages.length > 0 || Object.values(ocrForm).some(value => String(value || '').trim()),
  )
  useUnsavedChanges('import', hasUnsavedImport)

  // === Effects ===
  useEffect(() => {
    const nextAccount = accountId || ''
    setSelectedAccount(nextAccount)
  }, [accountId])

  useEffect(() => {
    setImportMode(resolveVisibleImportMode(defaultMode))
    if (defaultMode === 'content') setNoteImportSource('text')
    else if (defaultMode === 'excel') setNoteImportSource('excel')
  }, [defaultMode])

  const changeImportMode = (mode) => {
    if (onRouteStateChange) onRouteStateChange({ tab: mode }, { allowDirty: false })
    else setImportMode(mode)
  }

  const changeNoteImportSource = source => {
    const nextSource = source === 'text' ? 'text' : 'excel'
    const routeTab = nextSource === 'text' ? 'content' : 'excel'
    if (onRouteStateChange) onRouteStateChange({ tab: routeTab }, { allowDirty: false })
    else {
      setImportMode('excel')
      setNoteImportSource(nextSource)
    }
  }

  const effectiveImportMode = importMode === 'excel' && noteImportSource === 'text'
    ? 'content'
    : importMode

  // Excel 模式下，预览阶段修改 overwrite 后重新解析，确保 session 中的 overwrite 与最终确认一致
  useEffect(() => {
    if (!excelFile || !excelPreview || excelImporting) return

    if (excelOverwriteDebounceRef.current) clearTimeout(excelOverwriteDebounceRef.current)
    excelOverwriteDebounceRef.current = setTimeout(async () => {
      setExcelRecalcStatus('loading')
      try {
        const currentOverwrite = excelOverwrite
        await handleExcelFile(excelFile, { silent: true })
        // 若请求过程中 overwrite 又变了，则本次结果不再覆盖，避免旧数据闪烁
        if (excelOverwrite !== currentOverwrite) return
        setExcelRecalcStatus('success')
        const t = setTimeout(() => setExcelRecalcStatus(null), 1500)
        return () => clearTimeout(t)
      } catch {
        setExcelRecalcStatus(null)
      }
    }, 300)

    return () => {
      if (excelOverwriteDebounceRef.current) clearTimeout(excelOverwriteDebounceRef.current)
    }
  }, [excelOverwrite])

  useEffect(() => {
    if (!selectedAccount) {
      return
    }
    // 切换账号时清空各模式结果和预览
    setExcelResult(null)
    setExcelPreview(null)
    setExcelConfirmChecked(false)
    setExcelImporting(false)
    setExcelFile(null)
    setContentResult(null)
    setContentPreview(null)
    setContentConfirmChecked(false)
    setContentImporting(false)
    setOcrError('')
    setUrlOcrConfirmPlan(null)
    setUrlOcrProgress({ completed: 0, total: 0 })
    setUrlOcrStatus('')
  }, [selectedAccount])

  // 账号周数据模式：监听粘贴截图
  useEffect(() => {
    if (importMode !== 'weekly') return
    const handlePaste = (event) => {
      const items = event.clipboardData?.items || []
      const imageItem = Array.from(items).find(item => item.type.startsWith('image/'))
      if (!imageItem) return
      const file = imageItem.getAsFile()
      if (!file) return
      event.preventDefault()
      showToast('已读取剪贴板截图，正在识别')
      handleOcrFileRef.current(file)
    }
    window.addEventListener('paste', handlePaste)
    return () => window.removeEventListener('paste', handlePaste)
  }, [importMode])

  // 正文封面模式：监听粘贴图片
  useEffect(() => {
    if (effectiveImportMode !== 'content') return
    const handlePaste = (event) => {
      if (urlOcrLoading || urlOcrConfirmPlan) return
      const items = event.clipboardData?.items || []
      const imageItems = Array.from(items).filter(item => item.type.startsWith('image/'))
      if (imageItems.length === 0) return
      const files = imageItems.map(item => item.getAsFile()).filter(Boolean)
      if (files.length === 0) return
      event.preventDefault()
      showToast(`已读取 ${files.length} 张图片，正在识别文字`)
      handleOcrForContentFiles(files)
    }
    window.addEventListener('paste', handlePaste)
    return () => window.removeEventListener('paste', handlePaste)
  }, [effectiveImportMode, urlOcrLoading, urlOcrConfirmPlan])

  // === Helpers ===
  const showToast = (text, tone = 'ok') => {
    const toast = toastRef.current
    toast({ message: text, tone })
  }

  const currentAccountName = accounts.find(a => String(a.id) === String(selectedAccount))?.name || ''
  const formatRecentMetric = (note, field) => formatMetricValue(note?.[field], { record: note, field })

  // === OCR Handlers ===
  const handleOcrFile = async (file) => {
    if (!file.type.startsWith('image/')) {
      showToast('请上传图片文件', 'warn')
      return
    }
    setOcrLoading(true)
    setOcrError('')

    const formData = new FormData()
    formData.append('file', file)

    try {
      const { result } = await uploadImport('metrics', formData)
      if (result.ok && result.metrics) {
        setOcrForm(prev => ({ ...prev, ...result.metrics }))
        showToast('识别完成，已填充表单')
      } else {
        setOcrError(result.error || '识别失败，请手动填写')
        showToast('OCR 识别失败', 'err')
      }
    } catch (e) {
      setOcrError('上传异常：' + e.message)
      showToast('OCR 上传异常', 'err')
    } finally {
      setOcrLoading(false)
    }
  }
  handleOcrFileRef.current = handleOcrFile

  const saveWeeklyData = async () => {
    if (!selectedAccount) {
      showToast('请先选择账号', 'warn')
      return
    }
    if (!ocrForm.week_date) {
      showToast('请填写周日期', 'warn')
      return
    }
    setWeeklySaving(true)
    try {
      const body = {
        account_id: Number(selectedAccount),
        week_date: ocrForm.week_date,
        followers: Number(ocrForm.followers || 0),
        new_followers: Number(ocrForm.new_followers || 0),
        total_likes: Number(ocrForm.total_likes || 0),
        total_saves: Number(ocrForm.total_saves || 0),
        total_comments: Number(ocrForm.total_comments || 0),
        profile_visits: Number(ocrForm.profile_visits || 0),
        notes_count: Number(ocrForm.notes_count || 0),
        impressions: Number(ocrForm.impressions || 0),
        views: Number(ocrForm.views || 0),
        cover_click_rate: Number(ocrForm.cover_click_rate || 0),
      }
      const { ok } = await saveWeeklyImport(body)
      if (ok) {
        onDataChanged?.()
        showToast('周数据保存成功')
        setOcrForm(() => {
          const cleared = { week_date: '' }
          OCR_FIELDS.forEach(field => { cleared[field.key] = '' })
          return cleared
        })
      } else {
        showToast('保存失败', 'err')
      }
    } catch {
      showToast('网络错误，请重试', 'err')
    } finally {
      setWeeklySaving(false)
    }
  }

  // === Excel Handlers ===
  const handleExcelFile = async (file, options = {}) => {
    const { silent = false } = options
    if (!selectedAccount) {
      showToast('请先选择账号', 'warn')
      return
    }
    if (!file.name.match(/\.(xlsx|xls)$/i)) {
      showToast('仅支持 .xlsx, .xls 格式', 'warn')
      return
    }
    setExcelLoading(true)
    setExcelConfirmChecked(false)
    if (!silent) {
      setExcelResult(null)
      setExcelPreview(null)
      setExcelImporting(false)
      setExcelFile(file)
    }

    const formData = new FormData()
    formData.append('file', file)
    formData.append('account_id', selectedAccount)
    formData.append('overwrite', String(excelOverwrite))

    try {
      const { ok, result } = await uploadImport('excel', formData)
      if (!ok) {
        const msg = result.detail || '解析失败'
        if (silent) throw new Error(msg)
        showToast(msg, 'err')
        // 解析失败时清空文件状态，避免页面看似空白却仍被判定为未保存
        setExcelFile(null)
        if (fileInputRef.current) fileInputRef.current.value = ''
        return
      }
      setExcelPreview(result)
      if (!silent) {
        showToast(`解析完成：共 ${result.summary?.total_count || 0} 条，请确认后导入`)
      }
    } catch (e) {
      if (silent) throw e
      showToast('解析失败：' + e.message, 'err')
      // 同失败分支：清空文件状态，避免脏标记残留
      setExcelFile(null)
      if (fileInputRef.current) fileInputRef.current.value = ''
    } finally {
      setExcelLoading(false)
    }
  }

  // === Content OCR Helpers ===

  const isPlaceholderContent = (text) => {
    if (!text || !text.trim()) return true
    const PLACEHOLDERS = ['[纯图片笔记，未识别正文]', '[未识别正文]']
    return PLACEHOLDERS.some(p => text.trim() === p)
  }

  const isHashtagOnlyContent = (text) => {
    if (!text || !text.trim()) return false
    return /^\s*([#＃][^\s#＃]+\s*)+\s*$/.test(text.trim())
  }

  const buildMergedContentBody = (pageText, ocrText) => {
    const normalizedPage = (pageText || '').trim()
    const normalizedOcr = (ocrText || '').trim()
    if (!normalizedOcr) return normalizedPage

    const hasPageSection = normalizedPage.includes('【页面正文】')
    const hasOcrSection = normalizedPage.includes('【图片 OCR 正文】')

    // D. 已有【页面正文】和【图片 OCR 正文】
    if (hasPageSection && hasOcrSection) {
      const pageMatch = normalizedPage.match(/【页面正文】\n?([\s\S]*?)(?=\n?【图片 OCR 正文】|$)/)
      const ocrMatch = normalizedPage.match(/【图片 OCR 正文】\n?([\s\S]*)/)
      const existingPage = pageMatch ? pageMatch[1].trim() : ''
      const existingOcr = ocrMatch ? ocrMatch[1].trim() : ''
      const ocrBlocks = existingOcr.split('\n\n').map(s => s.trim()).filter(s => s)
      if (ocrBlocks.includes(normalizedOcr)) {
        return normalizedPage
      }
      return `【页面正文】\n${existingPage}\n\n【图片 OCR 正文】\n${existingOcr}\n\n${normalizedOcr}`
    }

    // E. 已有【图片 OCR 正文】但没有【页面正文】
    if (hasOcrSection && !hasPageSection) {
      const ocrMatch = normalizedPage.match(/【图片 OCR 正文】\n?([\s\S]*)/)
      const existingOcr = ocrMatch ? ocrMatch[1].trim() : ''
      const ocrBlocks = existingOcr.split('\n\n').map(s => s.trim()).filter(s => s)
      if (ocrBlocks.includes(normalizedOcr)) {
        return normalizedPage
      }
      return `【图片 OCR 正文】\n${existingOcr}\n\n${normalizedOcr}`
    }

    // A. 空/占位
    if (isPlaceholderContent(normalizedPage) || !normalizedPage) {
      return `【图片 OCR 正文】\n${normalizedOcr}`
    }

    // B. 纯话题标签
    if (isHashtagOnlyContent(normalizedPage)) {
      return `【页面正文】\n${normalizedPage}\n\n【图片 OCR 正文】\n${normalizedOcr}`
    }

    // C. 真实正文
    return `【页面正文】\n${normalizedPage}\n\n【图片 OCR 正文】\n${normalizedOcr}`
  }

  const mergeOcrTextIntoContentText = (prevText, ocrText) => {
    if (!prevText || !prevText.trim()) return ocrText
    if (!ocrText || !ocrText.trim()) return prevText

    // 尝试识别 START/END 标准格式
    const startMatch = prevText.match(/---笔记START---/)
    const endMatch = prevText.match(/---笔记END---/)

    if (startMatch && endMatch) {
      const firstBlockStart = prevText.indexOf('---笔记START---')
      const firstBlockEnd = prevText.indexOf('---笔记END---', firstBlockStart)

      if (firstBlockStart !== -1 && firstBlockEnd !== -1) {
        const block = prevText.slice(firstBlockStart, firstBlockEnd + '---笔记END---'.length)

        // 在块内找 "正文:"
        const bodyLabelIndex = block.indexOf('正文:')
        if (bodyLabelIndex !== -1) {
          const bodyStart = bodyLabelIndex + '正文:'.length
          const nextKeys = ['封面:', '图片2:', '图片3:', '图片4:', '图片5:', '---笔记END---']
          let nextKeyIndex = block.length
          for (const key of nextKeys) {
            const idx = block.indexOf(key, bodyStart)
            if (idx !== -1 && idx < nextKeyIndex) nextKeyIndex = idx
          }

          const originalBody = block.slice(bodyStart, nextKeyIndex).trim()
          const newBody = buildMergedContentBody(originalBody, ocrText)

          const newBlock =
            block.slice(0, bodyStart) +
            '\n' + newBody + '\n' +
            block.slice(nextKeyIndex)

          return prevText.slice(0, firstBlockStart) + newBlock + prevText.slice(firstBlockEnd + '---笔记END---'.length)
        }
      }
    }

    // 无法安全定位 START/END
    return buildMergedContentBody(prevText, ocrText)
  }

  const handleOcrForContentFiles = async (files) => {
    const imageFiles = Array.from(files).filter(f => f.type.startsWith('image/'))
    if (imageFiles.length === 0) {
      showToast('请选择图片文件', 'warn')
      return
    }

    setOcrForContentLoading(true)
    setOcrForContentError('')
    setOcrForContentImages(imageFiles.map(f => f.name))

    const allTexts = []
    for (let i = 0; i < imageFiles.length; i++) {
      const file = imageFiles[i]
      const formData = new FormData()
      formData.append('file', file)

      try {
        const { result } = await uploadImport('textOcr', formData)
        if (result.ok && result.full_text) {
          allTexts.push(result.full_text)
        } else {
          setOcrForContentError(result.error || `第 ${i + 1} 张图片识别失败`)
          showToast(`第 ${i + 1} 张图片识别失败`, 'err')
        }
      } catch (e) {
        setOcrForContentError(`上传异常：${e.message}`)
        showToast('OCR 上传异常', 'err')
      }
    }

    if (allTexts.length > 0) {
      const mergedOcr = allTexts.join('\n\n')
      setContentText(prev => mergeOcrTextIntoContentText(prev, mergedOcr))
      showToast(`已识别 ${allTexts.length} 张图片，正文已更新`)
    }

    setOcrForContentLoading(false)
  }

  // === Content Handlers ===
  // === URL Batch OCR Helpers ===

  const formatApiError = (errorBody) => {
    if (!errorBody) return '请求失败'

    // FastAPI 422: detail is array of objects
    if (Array.isArray(errorBody.detail)) {
      const msgs = errorBody.detail.map(d => {
        if (typeof d === 'string') return d
        if (d.msg) {
          const loc = d.loc ? d.loc.join(' → ') : ''
          return loc ? `${loc}: ${d.msg}` : d.msg
        }
        return String(d)
      })
      return msgs.join('; ') || '请求参数错误'
    }

    // detail is string
    if (typeof errorBody.detail === 'string') {
      return errorBody.detail
    }

    // error field
    if (typeof errorBody.error === 'string') {
      return errorBody.error
    }

    // object fallback
    if (typeof errorBody === 'object') {
      try {
        return JSON.stringify(errorBody)
      } catch {
        return '请求失败'
      }
    }

    return String(errorBody) || '请求失败'
  }

  const handleUrlBatchOcr = () => {
    if (!contentText.trim()) {
      showToast('请先粘贴结构化笔记文本', 'warn')
      return
    }
    if (urlOcrLoading || urlOcrConfirmPlan || urlOcrRunnerRef.current.isRunning()) {
      return
    }

    const plan = buildOcrTaskPlan(contentText)
    if (plan.tasks.length === 0) {
      showToast('未检测到图片 URL，请确认文本中包含 封面: 或 图片N: 字段', 'warn')
      return
    }
    setUrlOcrStatus('')
    setUrlOcrProgress({ completed: 0, total: plan.tasks.length })
    setUrlOcrConfirmPlan({ ...plan, sourceText: contentText })
  }

  const cancelUrlBatchOcr = () => {
    if (urlOcrLoading) return
    setUrlOcrConfirmPlan(null)
    setUrlOcrProgress({ completed: 0, total: 0 })
  }

  const confirmUrlBatchOcr = async () => {
    const plan = urlOcrConfirmPlan
    if (!plan || urlOcrLoading || urlOcrRunnerRef.current.isRunning()) return

    setUrlOcrConfirmPlan(null)
    setUrlOcrLoading(true)
    setUrlOcrProgress({ completed: 0, total: plan.tasks.length })

    try {
      const run = await urlOcrRunnerRef.current.run(plan.tasks, {
        executeTask: async (task) => {
          const label = task.imageRole === 'cover' ? '封面' : `图片${task.imageIndex}`
          const { ok, result } = await recognizeImageUrls({ urls: [task.sourceUrl], labels: [label] })
          if (!ok) throw new Error(formatApiError(result))

          const item = result.results?.[0]
          if (!item) throw new Error('OCR 返回结果缺失')
          const taskStatus = item.status === 'success'
            ? 'success'
            : (item.status === 'skipped' || item.status === 'no_text' ? item.status : 'failed')
          return {
            ...task,
            taskStatus,
            result: taskStatus === 'success' ? (item.text || '') : '',
            error: taskStatus === 'success' ? '' : sanitizeOcrErrorReason(item.error),
          }
        },
        onProgress: (completed, total) => setUrlOcrProgress({ completed, total }),
      })
      if (!run.started) return

      setContentText(current => applyOcrResultsToStructuredText(current, run.results))
      const summary = summarizeOcrResults(run.results)
      setUrlOcrStatus(formatOcrSummary({ ...summary, unresolvedCount: plan.unresolvedCount }))
    } catch (e) {
      const safeReason = sanitizeOcrErrorReason(e.message)
      setUrlOcrStatus(`OCR 失败：${safeReason}`)
    } finally {
      setUrlOcrLoading(false)
    }
  }

  const handleContentImport = async () => {
    if (!selectedAccount) {
      showToast('请先选择账号', 'warn')
      return
    }
    if (!contentText.trim()) {
      showToast('请输入笔记内容', 'warn')
      return
    }
    setContentLoading(true)
    setContentResult(null)
    setContentPreview(null)
    setContentConfirmChecked(false)
    setContentImporting(false)

    try {
      const importPayload = buildTextImportPayload(contentText)
      const { ok, result } = await previewTextImport(new URLSearchParams({
        account_id: String(selectedAccount),
        text: importPayload.previewText,
        clean_body_payload: JSON.stringify(importPayload.items),
        overwrite: 'false',
      }))
      if (!ok) {
        showToast(result.detail || '解析失败', 'err')
        return
      }
      setContentPreview(result)
      showToast(`解析完成：共 ${result.summary?.total_count || 0} 条，请确认后导入`)
    } catch (e) {
      showToast('解析失败：' + e.message, 'err')
    } finally {
      setContentLoading(false)
    }
  }

  const confirmImport = async (preview, mode) => {
    if (!preview) return
    const isExcel = mode === 'excel'
    const checked = isExcel ? excelConfirmChecked : contentConfirmChecked
    const importing = isExcel ? excelImporting : contentImporting
    const setImporting = isExcel ? setExcelImporting : setContentImporting
    const totalCount = preview?.summary?.total_count || 0
    if (totalCount === 0) {
      showToast('未解析到可导入笔记，请检查文本格式。', 'warn')
      return
    }
    if (importing) return
    if (!checked) {
      showToast('请先勾选确认', 'warn')
      return
    }

    setImporting(true)
    try {
      const { ok, result } = await confirmNoteImport({
        preview_session_id: preview.preview_session_id,
        ...(preview.preview_sha256 ? { preview_sha256: preview.preview_sha256 } : {}),
        account_id: preview.account.id,
        confirmed: true,
      }, mode === 'excel' ? 'note_import' : 'note_content_update')
      if (!ok) {
        const message = importPreviewErrorMessage(result.detail)
        if (shouldDiscardImportPreview(result.detail)) {
          if (isExcel) {
            setExcelPreview(null)
            setExcelConfirmChecked(false)
          } else {
            setContentPreview(null)
            setContentConfirmChecked(false)
          }
        }
        showToast(message, message === '该预览已过期，请重新预览' ? 'warn' : 'err')
        return
      }

      if (mode === 'excel') {
        setExcelResult(result)
        setExcelPreview(null)
        setExcelConfirmChecked(false)
        setExcelFile(null)
      } else {
        setContentResult(result)
        setContentPreview(null)
        setContentConfirmChecked(false)
        setContentText('')
      }
      showToast(`确认导入完成：新增 ${result.inserted || 0}，更新 ${result.updated || 0}`)
      loadRecentNotes()
      onDataChanged?.()
    } catch (e) {
      showToast(e?.userMessage || '导入请求失败，请检查服务状态', 'err')
    } finally {
      setImporting(false)
    }
  }

  // === Render: Import Preview ===


  const resetImportPreview = mode => {
    if (mode === 'excel') {
      setExcelPreview(null)
      setExcelConfirmChecked(false)
      setExcelFile(null)
      if (fileInputRef.current) fileInputRef.current.value = ''
    } else {
      setContentPreview(null)
      setContentConfirmChecked(false)
    }
  }

  // === Render: OCR Weekly Mode ===
  const renderWeeklyMode = () => (
    <>
      <div className="import-step-section">
        <div className="import-step-header">
          <span className="import-step-num">01</span>
          <h4 className="import-step-title">上传截图</h4>
        </div>
        {ocrLoading ? (
          <div
            className="ui-drop ui-drop--disabled import-drop-loading"
            onDragOver={event => event.preventDefault()}
            onDrop={event => event.preventDefault()}
          >
            <Spinner label="正在识别截图" />
            <span>正在识别截图...</span>
          </div>
        ) : (
          <DropZone
            accept="image/*"
            onFiles={files => handleOcrFile(files[0])}
            title={<><span className="import-drop-desktop">拖拽截图到此处</span><span className="import-drop-mobile">点击选择截图</span></>}
            actionText="点击上传"
            note={<><span className="import-drop-desktop">支持 PNG / JPG，按 <span className="import-kbd">Ctrl / ⌘ + V</span> 可直接粘贴；截图需包含粉丝、点赞、曝光、观看等关键指标</span><span className="import-drop-mobile">支持 PNG / JPG，截图需包含粉丝、点赞、曝光、观看等关键指标</span></>}
            overText="松开后开始识别"
          />
        )}
        {ocrError && (
          <div className="import-weekly-error">
            <Banner tone="err" actions={<Button variant="secondary" size="sm" onClick={() => setOcrError('')}>关闭</Button>}>
              {ocrError}
            </Banner>
          </div>
        )}
      </div>

      <div className="import-step-section">
        <div className="import-step-header">
          <span className="import-step-num">02</span>
          <h4 className="import-step-title">核对并录入数据</h4>
        </div>
        <div className="import-weekly-form">
          <label className="ui-field import-weekly-date-row">
            <span className="ui-field__label">周日期</span>
            <input
              type="date"
              className="ui-input"
              value={ocrForm.week_date}
              onChange={e => setOcrForm(p => ({ ...p, week_date: e.target.value }))}
            />
          </label>
          <div className="import-weekly-grid">
            {OCR_FIELDS.map(f => (
              <label key={f.key} className="ui-field">
                <span className="ui-field__label">{f.label}</span>
                <input
                  type="number"
                  className="ui-input"
                  value={ocrForm[f.key]}
                  onChange={e => setOcrForm(p => ({ ...p, [f.key]: e.target.value }))}
                  placeholder="0"
                />
              </label>
            ))}
          </div>
          <div className={`import-account-lock${selectedAccount ? '' : ' is-empty'}`}>
            {selectedAccount ? (
              <>
                本次周数据将保存到
                <strong>【{currentAccountName}】</strong>
                账号
              </>
            ) : (
              <>请先选择账号后再保存周数据</>
            )}
          </div>
          <div className="import-weekly-actions">
            <Button
              variant="primary"
              loading={weeklySaving}
              loadingText="保存中..."
              onClick={saveWeeklyData}
              disabled={weeklySaving || !selectedAccount}
            >
              保存周数据
            </Button>
          </div>
        </div>
      </div>
    </>
  )

  // === Render: Excel Mode ===
  const renderExcelMode = () => (
    <>
      {!excelPreview && !excelResult && (
        <div className="import-step-row">
          <div className="import-step-section">
            <div className="import-step-header">
              <span className="import-step-num">01</span>
              <h4 className="import-step-title">上传 Excel 文件</h4>
            </div>
            {excelLoading ? (
              <div
            className="ui-drop ui-drop--disabled import-drop-loading"
            onDragOver={event => event.preventDefault()}
            onDrop={event => event.preventDefault()}
          >
                <Spinner label="正在解析 Excel" />
                <span>正在解析...</span>
              </div>
            ) : (
              <DropZone
                accept=".xlsx,.xls"
                onFiles={files => handleExcelFile(files[0])}
                title={<><span className="import-drop-desktop">拖拽 Excel 文件到此处</span><span className="import-drop-mobile">点击选择 Excel 文件</span></>}
                actionText="点击选择"
                note="支持 .xlsx / .xls 格式"
                overText="松开后开始解析"
              />
            )}
          </div>

          <div className="import-step-section">
            <div className="import-step-header">
              <span className="import-step-num">02</span>
              <h4 className="import-step-title">目标账号与选项</h4>
            </div>
            <div className="import-account-card">
              <div>
                <span className="import-account-card-label">当前目标账号</span>
                <span className={`import-account-card-name${currentAccountName ? '' : ' is-empty'}`}>{currentAccountName || '未选择账号'}</span>
              </div>
              <div className="import-overwrite-box">
                <Checkbox
                  label="更新已存在笔记的数据"
                  checked={excelOverwrite}
                  onChange={e => setExcelOverwrite(e.target.checked)}
                />
                <span className="import-overwrite-hint">仅在确认 Excel 数据更准确时开启</span>
              </div>
            </div>
          </div>
        </div>
      )}

      {!excelPreview && !excelResult && (
        <div className="import-step-section import-step-section--fill">
          <div className="import-step-header">
            <span className="import-step-num">03</span>
            <h4 className="import-step-title">数据预览与确认</h4>
          </div>
          <div className="import-empty-preview">
            <span className="import-empty-preview-title">等待上传 Excel</span>
            <p className="import-empty-preview-desc">上传 Excel 后，这里会自动显示新增、更新、异常和预览表格。</p>
          </div>
        </div>
      )}

      {excelPreview && <ImportPreview preview={excelPreview} mode="excel"
          checked={excelConfirmChecked} setChecked={setExcelConfirmChecked} importing={excelImporting}
          onReset={() => resetImportPreview('excel')} onConfirm={() => confirmImport(excelPreview, 'excel')}
          excelOptions={{ overwrite: excelOverwrite, setOverwrite: setExcelOverwrite, loading: excelLoading, recalcStatus: excelRecalcStatus }} />}

      {excelResult && (
        <div className="import-step-section">
          <div className="import-step-header">
            <span className="import-step-num">03</span>
            <h4 className="import-step-title">导入完成</h4>
          </div>
          <div className="import-result-section">
            <div className="import-result-grid import-result-grid-5">
              {[
                { key: 'insert', label: '新增', value: excelResult.inserted || 0 },
                { key: 'update', label: '更新', value: excelResult.updated || 0 },
                { key: 'skip', label: '跳过', value: excelResult.skipped || 0 },
                { key: 'error', label: '异常', value: excelResult.errors?.length || 0 },
                { key: 'review', label: '待确认', value: excelResult.review || 0 },
              ].map(stat => (
                <div key={stat.key} className="import-result-cell">
                  <span className={`import-result-value${stat.value === 0 ? ' is-zero' : ''}`}>{stat.value}</span>
                  <span className="import-result-label"><span className={`import-stat-dot import-stat-dot--${stat.key}`} />{stat.label}</span>
                </div>
              ))}
            </div>

            {excelResult.missing_dates > 0 && (
              <Banner tone="warn">
                {excelResult.review || excelResult.missing_dates} 条待确认记录未写入，请补充可靠日期后重新导入
              </Banner>
            )}

            {excelResult.errors?.length > 0 && (
              <details className="import-errors-fold">
                <summary>查看异常详情 ({excelResult.errors.length})</summary>
                <ul>
                  {excelResult.errors.map((err, i) => (
                    <li key={i}>{err}</li>
                  ))}
                </ul>
              </details>
            )}

            <div className="import-next-actions">
              <Button variant="primary" size="sm" onClick={() => setPage?.('notes')}>查看内容库</Button>
              <Button variant="secondary" size="sm" onClick={() => changeNoteImportSource('text')}>导入结构化笔记文本</Button>
            </div>
          </div>
        </div>
      )}
    </>
  )

  // === Render: Content Mode ===
  const renderContentMode = () => (
    <div className="import-content-mode">
      <div className="import-step-section">
        <div className="import-step-header">
          <span className="import-step-num">01</span>
          <h4 className="import-step-title">图片 OCR 补正文（可选）</h4>
          <span className="import-step-meta">选填</span>
        </div>
        <p className="import-step-desc">用于纯图片长文笔记。上传或粘贴图片后，系统会识别图片文字并填入正文，识别结果可手动编辑。</p>
        {ocrForContentLoading ? (
          <div
            className="ui-drop ui-drop--disabled import-drop-loading"
            onDragOver={event => event.preventDefault()}
            onDrop={event => event.preventDefault()}
          >
            <Spinner label="正在识别图片" />
            <span>正在识别...</span>
          </div>
        ) : (
          <DropZone
            accept="image/*"
            multiple
            onFiles={files => handleOcrForContentFiles(files)}
            title={<><span className="import-drop-desktop">拖拽图片到此处</span><span className="import-drop-mobile">点击选择图片</span></>}
            actionText="点击选择"
            note={<><span className="import-drop-desktop">支持 JPG / PNG / WEBP，也可直接粘贴图片（Ctrl / ⌘ + V）</span><span className="import-drop-mobile">支持 JPG / PNG / WEBP</span></>}
            overText="松开后开始识别"
          />
        )}
        {ocrForContentImages.length > 0 && !ocrForContentLoading && (
          <div className="import-ocr-success">
            已识别 {ocrForContentImages.length} 张图片，正文已更新，可编辑后解析预览
          </div>
        )}
        {ocrForContentError && <Banner tone="err">{ocrForContentError}</Banner>}
      </div>

      <div className="import-step-section">
        <div className="import-step-header">
          <span className="import-step-num">02</span>
          <h4 className="import-step-title">粘贴结构化笔记文本</h4>
        </div>
        <p className="import-step-desc">支持从油猴脚本或其他工具复制结构化文本，系统将自动识别并解析。</p>

        {contentText.trim() && buildOcrTaskPlan(contentText).tasks.length > 0 && (
          <div className="import-url-ocr-bar">
            <div className="import-url-ocr-info">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                <rect x="3" y="3" width="18" height="18" rx="2" />
                <circle cx="8.5" cy="8.5" r="1.5" />
                <polyline points="21 15 16 10 5 21" />
              </svg>
              <span>检测到 {buildOcrTaskPlan(contentText).tasks.length} 张图片 URL</span>
            </div>
            <Button
              variant="secondary"
              size="sm"
              loading={urlOcrLoading}
              loadingText={`正在识别 ${urlOcrProgress.completed}/${urlOcrProgress.total}`}
              onClick={handleUrlBatchOcr}
              disabled={urlOcrLoading || Boolean(urlOcrConfirmPlan)}
            >
              自动 OCR 图片正文
            </Button>
          </div>
        )}

        {urlOcrStatus && (
          <div className={`import-url-ocr-status ${urlOcrStatus.includes('失败') && !urlOcrStatus.includes('0 张失败') ? 'is-error' : 'is-success'}`}>
            {urlOcrStatus}
          </div>
        )}

        <textarea
          className="ui-input ui-input--area import-textarea"
          placeholder={CONTENT_PLACEHOLDER}
          value={contentText}
          onChange={e => setContentText(e.target.value)}
          disabled={urlOcrLoading || Boolean(urlOcrConfirmPlan)}
        />
        <div className="import-text-actions">
          <Button
            variant="primary"
            loading={contentLoading}
            loadingText="解析中..."
            onClick={handleContentImport}
            disabled={contentLoading || urlOcrLoading}
          >
            解析预览
          </Button>
          <Button variant="secondary" onClick={() => setContentText('')} disabled={urlOcrLoading || Boolean(urlOcrConfirmPlan)}>清空</Button>
        </div>
      </div>

      {contentPreview && (
        <div className="import-step-section">
          <div className="import-step-header">
            <span className="import-step-num">03</span>
            <h4 className="import-step-title">预览与确认</h4>
          </div>
          <ImportPreview preview={contentPreview} mode="text"
          checked={contentConfirmChecked} setChecked={setContentConfirmChecked} importing={contentImporting}
          onReset={() => resetImportPreview('text')} onConfirm={() => confirmImport(contentPreview, 'text')}
          excelOptions={{ overwrite: excelOverwrite, setOverwrite: setExcelOverwrite, loading: excelLoading, recalcStatus: excelRecalcStatus }} />
        </div>
      )}

      {contentResult && (
        <div className="import-step-section">
          <div className="import-step-header">
            <span className="import-step-num">03</span>
            <h4 className="import-step-title">导入完成</h4>
          </div>
          <div className="import-result-section">
            <div className="import-result-grid import-result-grid-4">
              {[
                { key: 'insert', label: '新增', value: contentResult.inserted || 0 },
                { key: 'update', label: '更新', value: contentResult.updated || 0 },
                { key: 'skip', label: '跳过', value: contentResult.skipped || 0 },
                { key: 'error', label: '异常', value: contentResult.errors?.length || 0 },
              ].map(stat => (
                <div key={stat.key} className="import-result-cell">
                  <span className={`import-result-value${stat.value === 0 ? ' is-zero' : ''}`}>{stat.value}</span>
                  <span className="import-result-label"><span className={`import-stat-dot import-stat-dot--${stat.key}`} />{stat.label}</span>
                </div>
              ))}
            </div>
            {contentResult.missing_dates > 0 && (
              <Banner tone="warn">{contentResult.missing_dates} 条缺少发布时间，可在后续补充</Banner>
            )}
            <p className="import-result-note">更新包含补充正文、封面、发布时间等信息</p>
            <div className="import-next-actions">
              <Button variant="primary" size="sm" onClick={() => setPage?.('notes')}>去内容库查看</Button>
            </div>
          </div>
        </div>
      )}
    </div>
  )

  // === Render: Sidebar ===
  const renderSidebar = () => {
    const tips = RIGHT_PANEL_TIPS[effectiveImportMode] || []
    return (
      <div className="import-sidebar-body">
        <ol className="import-sidebar-steps">
          {tips.map((tip, i) => (
            <li key={i} className="import-sidebar-step">
              <span className="import-sidebar-step-index">{i + 1}.</span>
              <span>{tip}</span>
            </li>
          ))}
        </ol>

        {effectiveImportMode === 'excel' && (
          <>
            <div className="import-sidebar-divider" />
            <div>
              <p className="import-sidebar-section-title">支持字段</p>
              <div className="import-field-list">
                <div className="import-field-item"><span>标题</span><span>笔记标题</span></div>
                <div className="import-field-item"><span>阅读数</span><span>views</span></div>
                <div className="import-field-item"><span>点赞数</span><span>likes</span></div>
                <div className="import-field-item"><span>收藏数</span><span>saves</span></div>
                <div className="import-field-item"><span>评论数</span><span>comments</span></div>
                <div className="import-field-item"><span>发布日期</span><span>publish_date</span></div>
                <div className="import-field-item"><span>内容类型</span><span>content_type</span></div>
              </div>
            </div>
          </>
        )}

        {effectiveImportMode === 'content' && (
          <>
            <div className="import-sidebar-divider" />
            <div>
              <p className="import-sidebar-section-title">支持字段</p>
              <div className="import-field-list">
                <div className="import-field-item"><span>标题</span><span>必填</span></div>
                <div className="import-field-item"><span>发布时间</span><span>建议补全</span></div>
                <div className="import-field-item"><span>正文</span><span>支持分区格式</span></div>
                <div className="import-field-item"><span>封面</span><span>可选</span></div>
                <div className="import-field-item"><span>点赞/收藏/评论</span><span>可选</span></div>
              </div>
            </div>
          </>
        )}

        {effectiveImportMode === 'weekly' && (
          <>
            <div className="import-sidebar-divider" />
            <div>
              <p className="import-sidebar-section-title">支持指标</p>
              <div className="import-field-list">
                {OCR_FIELDS.map(f => (
                  <div key={f.key} className="import-field-item"><span>{f.label}</span></div>
                ))}
              </div>
            </div>
          </>
        )}
      </div>
    )
  }

  // === Main Render ===
  return (
    <div className="import-page-v2">
      <Dialog
        open={Boolean(urlOcrConfirmPlan)}
        title="确认批量识别图片正文？"
        description={urlOcrConfirmPlan
          ? `检测到 ${urlOcrConfirmPlan.noteCount} 篇笔记，共 ${urlOcrConfirmPlan.tasks.length} 张图片。`
          : ''}
        onClose={cancelUrlBatchOcr}
        actions={(
          <>
            <Button variant="secondary" onClick={cancelUrlBatchOcr}>取消</Button>
            <Button variant="primary" onClick={confirmUrlBatchOcr}>继续 OCR</Button>
          </>
        )}
      >
        <div className="import-dialog-body">
          <div>系统会按照每篇笔记中的图片顺序进行识别，并将结果写回对应笔记。</div>
          <div>识别完成后仍建议逐篇核对。</div>
        </div>
      </Dialog>

      <PageHeader
        title="数据导入"
        actions={importMode !== 'materials' ? (
          <div className="import-account-select">
            <Select
              options={[
                { value: '', label: accounts.length === 0 ? '暂无账号' : '选择账号' },
                ...accounts.map(a => ({ value: String(a.id), label: a.name })),
              ]}
              value={String(selectedAccount || '')}
              onChange={value => {
                if (value === String(selectedAccount || '')) return
                const newAccountId = value ? Number(value) : ''
                onAccountChange?.(newAccountId || null)
                // 账号切换时清空所有 preview / result / confirm 状态
                setExcelPreview(null)
                setContentPreview(null)
                setExcelResult(null)
                setContentResult(null)
                setExcelConfirmChecked(false)
                setContentConfirmChecked(false)
                setUrlOcrConfirmPlan(null)
                setUrlOcrProgress({ completed: 0, total: 0 })
                setUrlOcrStatus('')
                setOcrError('')
                setOcrForContentError('')
              }}
              disabled={urlOcrLoading}
              searchable={accounts.length >= 7}
              searchPlaceholder="搜索账号"
              aria-label="导入目标账号"
            />
          </div>
        ) : undefined}
      />

      <Tabs
        tabs={IMPORT_MODES.map(m => ({ value: m.key, label: m.label, disabled: urlOcrLoading }))}
        value={importMode}
        onChange={changeImportMode}
        label="数据导入模块"
        idPrefix="import-mode"
      />

      {importMode === 'materials' ? (
        <_MaterialsWorkspace
          embedded
          accountId={accountId}
          noteId={routeState?.noteId}
          accounts={accounts}
          onAccountChange={onAccountChange}
          onNoteChange={nextNoteId => onRouteStateChange?.({ noteId: nextNoteId }, { allowDirty: true })}
          onDataChanged={onDataChanged}
          dataVersion={dataVersion}
        />
      ) : (
        <>
          {/* Main Workbench */}
          <div className="import-workbench">
            <div className={`import-main-card${effectiveImportMode === 'excel' && !excelPreview && !excelResult ? ' import-main-card--fill' : ''}`}>
              <div className="import-main-card-inner">
                {importMode === 'excel' && (
                  <div className="import-source-row">
                    <span className="import-source-label">笔记数据导入方式</span>
                    <div className="ui-seg import-source-tabs" role="tablist" aria-label="笔记数据导入方式">
                      <button type="button" role="tab" aria-selected={noteImportSource === 'excel'} className="ui-seg__item" onClick={() => changeNoteImportSource('excel')}>Excel 数据表</button>
                      <button type="button" role="tab" aria-selected={noteImportSource === 'text'} className="ui-seg__item" onClick={() => changeNoteImportSource('text')}>正文封面文本</button>
                    </div>
                  </div>
                )}
                {effectiveImportMode === 'weekly' && renderWeeklyMode()}
                {effectiveImportMode === 'excel' && renderExcelMode()}
                {effectiveImportMode === 'content' && renderContentMode()}
              </div>
            </div>

            <aside className="import-sidebar-desktop">
              <div className="import-sidebar-card">
                <div className="import-sidebar-header">使用说明</div>
                {renderSidebar()}
              </div>
            </aside>
            <details className="import-sidebar-fold">
              <summary>使用说明与{effectiveImportMode === 'weekly' ? '支持指标' : '支持字段'}</summary>
              {renderSidebar()}
            </details>
          </div>

          {isPhase3() && selectedAccount && (
            <section className="import-panel-card">
              <div className="import-panel-header">
                <h3>已保存的导入预览与回执</h3>
                <Button variant="secondary" size="sm" onClick={async () => {
                  try { setBatches((await getImportBatches(selectedAccount)).batches) }
                  catch (error) { showToast(error.userMessage || '读取失败', 'err') }
                }}>读取最近30次记录</Button>
              </div>
              {batches.length > 0 && (
                <div className="import-batch-list">
                  {batches.map(batch => (
                    <div className="import-batch-row" key={batch.batch_id}>
                      <time className="import-batch-time">{new Date(batch.created_at).toLocaleString()}</time>
                      <Button variant="secondary" size="sm" onClick={async () => {
                        try {
                          const preview = await getImportBatch(batch.batch_id, selectedAccount)
                          if (preview.receipt) { const c = preview.receipt.counts; showToast(`已完成：新增 ${c.insert}，更新 ${c.update}，跳过 ${c.skip}，待复核 ${c.review}，异常 ${c.error}`); return }
                          if (preview.state === 'expired') { showToast('该预览已过期，请重新预览', 'warn'); return }
                          setImportMode('excel'); setNoteImportSource(preview.mode === 'excel' ? 'excel' : 'text')
                          if (preview.mode === 'excel') { setExcelResult(null); setExcelPreview(preview); setExcelConfirmChecked(false) }
                          else { setContentResult(null); setContentPreview(preview); setContentConfirmChecked(false) }
                        } catch (error) { showToast(error.userMessage || '读取失败', 'err') }
                      }}>查看回执或继续确认</Button>
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}

          <section className="import-panel-card">
            <div className="import-panel-header">
              <h3>最近导入笔记</h3>
              <span className="import-panel-count">{recentNotes.length} 条</span>
            </div>
            {recentNotes.length === 0 ? (
              <div className="ui-empty ui-empty--plain">
                <p className="ui-empty__title">暂无数据，导入后会自动显示</p>
              </div>
            ) : (
              <div className="import-recent-table-wrap ui-table-wrap">
                <table className="import-recent-table">
                  <thead>
                    <tr>
                      <th className="col-note">笔记</th>
                      <th className="col-import-time">导入时间</th>
                      <th className="col-stats">数据表现</th>
                      <th className="col-content">正文</th>
                      <th className="col-cover">封面</th>
                      <th className="col-date">发布时间</th>
                    </tr>
                  </thead>
                  <tbody>
                    {recentNotes.map(note => {
                      const materialStatus = buildRecentMaterialStatus(note)
                      return (
                      <tr key={note.id} data-note-id={note.id}>
                        <td className="col-note">
                          <span className="import-recent-note-title" title={note.title}>{note.title || '无标题'}</span>
                        </td>
                        <td className="col-import-time">{note.record_date?.slice(0, 16) || '未记录'}</td>
                        <td className="col-stats">
                          {formatRecentMetric(note, 'views')} 阅读 · {formatRecentMetric(note, 'likes')} 赞 · {formatRecentMetric(note, 'saves')} 藏
                        </td>
                        <td className="col-content">
                          <StatusDot tone={materialStatus.body.tone}>{materialStatus.body.label}</StatusDot>
                        </td>
                        <td className="col-cover">
                          <StatusDot tone={materialStatus.cover.tone}>{materialStatus.cover.label}</StatusDot>
                        </td>
                        <td className="col-date">{note.publish_date?.slice(0, 10) || '未记录'}</td>
                      </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  )
}

export default ImportPage
