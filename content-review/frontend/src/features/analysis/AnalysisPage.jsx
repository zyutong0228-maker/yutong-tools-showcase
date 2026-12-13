import _MaterialLevelHelp from "../../components/MaterialLevelHelp.jsx"
import { DIM_CONFIG, LOADING_STEPS, normalizeGrade, getDisplayGrade, getDiagnosisModeOverview, getDiagnosisConfirmationFacts, getDiagnosisConfirmationDetail, cleanMarkdown, cleanDisplayPoint, isRawJsonLeak, emptyDiagnosis, parseAnalysisResult, sanitizeTitleRewrites } from "./diagnosisPresentation.js"
import { useState, useEffect, useMemo, useRef } from 'react'
import './AnalysisPage.css'
import DiagnosisTaskFooter from '../../components/DiagnosisTaskFooter.jsx'
import { Banner, Button, Dialog, EmptyState, PageHeader, SearchInput, Skeleton, Spinner, TextInput, useToast } from '../../components/ui/index.js'
import { useGenerationTask } from '../../application/useGenerationTask.js'
import { previewGeneration } from '../../application/generation.js'
import { getNote, getNotes, mutateJson, requestKeys } from '../../application/services'
import { useAsyncResource } from '../../application/useAsyncResource'
import { useUnsavedChanges } from '../../routing/UnsavedChangesContext.jsx'
import {
  DATA_DISPLAY,
  formatMetricValue,
  formatPercentageValue,
  getDataCompletenessStatus,
  toMetricNumber,
} from '../../utils/numberFormat'
import { evaluateMaterialEvidence, parseContentSections } from '../../utils/materialEvidence.js'
import { formatCoverClickRate } from '../../utils/noteMetrics.js'

function AnalysisPage({ accountId, dataVersion = 0, noteId = null, taskId = null, onRouteStateChange, setPage }) {
  const selectedAccount = accountId

  const [notes, setNotes] = useState([])
  const [selectedNote, setSelectedNote] = useState(null)
  const generation = useGenerationTask('note', selectedAccount ? [Number(selectedAccount)] : [], selectedNote?.id)
  const [preflight, setPreflight] = useState(null)
  // 只记录本次进入页面发起的诊断，不从历史任务或本地存储恢复。
  const [visitTaskIds, setVisitTaskIds] = useState(() => new Set())
  const [diagnosedThisVisit, setDiagnosedThisVisit] = useState(() => new Set())
  const selectedKey = useRef('')
  selectedKey.current = `${selectedAccount}:${selectedNote?.id}`
  const [coverError, setCoverError] = useState(false)
  const [coverDraft, setCoverDraft] = useState('')
  const [savingNote, setSavingNote] = useState(false)
  const [analyzing, setAnalyzing] = useState(false)
  const [analysisStepIndex, setAnalysisStepIndex] = useState(0)
  const [analysisDurationHint, setAnalysisDurationHint] = useState('')
  const [showAnalysisResult, setShowAnalysisResult] = useState(false)
  const showToast = useToast()
  const [aiText, setAiText] = useState('')
  const [noteQuery, setNoteQuery] = useState('')
  const [notePickerOpen, setNotePickerOpen] = useState(false)
  const [contentExpanded, setContentExpanded] = useState(false)
  const [showAiFallbackNotice, setShowAiFallbackNotice] = useState(false)

  const [diagnosis, setDiagnosis] = useState(emptyDiagnosis())
  const [titleRewrites, setTitleRewrites] = useState([])
  const [copiedTitle, setCopiedTitle] = useState('')
  const [confirmOpen, setConfirmOpen] = useState(false)
  const hasUnsavedNoteEdit = Boolean(
    selectedNote && (
      (!selectedNote.cover_url && coverDraft.trim())
    ),
  )
  useUnsavedChanges('diagnosis-note-edit', hasUnsavedNoteEdit)
  const [rawStructured, setRawStructured] = useState(null)
  const diagnosisNotesResource = useAsyncResource(
    selectedAccount ? requestKeys.notes({ accountId: selectedAccount, sort: 'publish_date', limit: 500, forDiagnosis: true }) : null,
    ({ signal, force }) => getNotes({ accountId: selectedAccount, sort: 'publish_date', limit: 500, forDiagnosis: true }, { signal, force }),
    dataVersion,
  )

  useEffect(() => {
    if (!selectedAccount) {
      setNotes([])
      setSelectedNote(null)
      return
    }
    if (diagnosisNotesResource.status === 'success' || diagnosisNotesResource.status === 'empty') {
      const list = sortNotesForPicker(diagnosisNotesResource.data || [])
      setNotes(list)
      if (noteId != null) {
        setSelectedNote(list.find(note => Number(note.id) === Number(noteId)) || null)
      } else {
        setSelectedNote(prev => list.find(n => n.id === prev?.id) || list[0] || null)
      }
    }
  }, [selectedAccount, diagnosisNotesResource.data, diagnosisNotesResource.status, noteId])

  useEffect(() => {
    if (!selectedAccount || !noteId || notes.some(note => Number(note.id) === Number(noteId))) return
    const controller = new AbortController()
    getNote(noteId, { signal: controller.signal }).then(note => {
      if (Number(note.account_id) === Number(selectedAccount)) {
        setNotes(current => current.some(item => item.id === note.id) ? current : [note, ...current])
        setSelectedNote(note)
      }
    }).catch(() => {})
    return () => controller.abort()
  }, [selectedAccount, noteId, notes])

  useEffect(() => {
    if (selectedNote) {
      setCoverError(false)
      setDiagnosis(emptyDiagnosis())
      setAiText('')
      setCoverDraft('')
      setSavingNote(false)
      setAnalyzing(false)
      setAnalysisStepIndex(0)
      setAnalysisDurationHint('')
      setShowAnalysisResult(false)
      setContentExpanded(false)
      setShowAiFallbackNotice(false)
      setTitleRewrites([])
      setCopiedTitle('')
      setRawStructured(null)
    }
  }, [selectedNote])

  const fmtNum = (val, record, field) => formatMetricValue(val, { record, field })

  const getNoteTimeValue = (note) => {
    const raw = note?.publish_at || note?.imported_at || note?.created_at || note?.updated_at || note?.publish_date || ''
    const time = raw ? new Date(raw).getTime() : 0
    return Number.isNaN(time) ? 0 : time
  }

  const formatPublishTime = (note) => {
    const dateSource = note?.publish_date || note?.publish_at || ''
    if (!dateSource) return '未记录'
    const datePart = dateSource.slice(0, 10)
    const monthDay = datePart.length >= 10 ? datePart.slice(5, 10) : datePart
    const time = note?.publish_at?.slice(11, 16) || dateSource.slice(11, 16)
    return time ? `${monthDay} ${time}` : monthDay
  }

  const sortNotesForPicker = (list) => [...list].sort((a, b) => {
    const timeDiff = getNoteTimeValue(b) - getNoteTimeValue(a)
    if (timeDiff !== 0) return timeDiff
    return Number(b.id || 0) - Number(a.id || 0)
  })

  const applyUpdatedNote = (note) => {
    if (!note) return
    setSelectedNote(note)
    setNotes(prev => sortNotesForPicker(prev.map(item => item.id === note.id ? note : item)))
    setCoverError(false)
  }

  const selectDiagnosisNote = (note) => {
    setSelectedNote(note)
    setNotePickerOpen(false)
    onRouteStateChange?.({ noteId: note.id })
  }

  const openContentCompletion = () => {
    if (!selectedNote) return
    setPage?.('contentCompletion', {
      accountId: selectedNote.account_id || selectedAccount,
      noteId: selectedNote.id,
    })
  }

  const saveNoteFields = async (fields, successText) => {
    if (!selectedNote || savingNote) return
    setSavingNote(true)
    try {
      const data = await mutateJson(`/api/notes/${selectedNote.id}`, {
        method: 'PATCH', body: fields, mutation: 'note_content_update', accountId: selectedAccount,
      })
      applyUpdatedNote(data.note)
      showToast(successText)
    } catch (e) {
      showToast(e.message || '保存失败')
    } finally {
      setSavingNote(false)
    }
  }

  const saveCoverUrl = () => {
    const url = coverDraft.trim()
    if (!url) {
      showToast('请先填写封面链接')
      return
    }
    saveNoteFields({ cover_url: url }, '封面已保存，其他页面会同步读取')
  }

  const visibleNotes = useMemo(() => {
    const q = noteQuery.trim().toLowerCase()
    if (!q) return notes
    return notes.filter(note => (
      (note.title || '').toLowerCase().includes(q) ||
      (note.account_name || '').toLowerCase().includes(q)
    ))
  }, [notes, noteQuery])

  const getNoteSummary = (note) => {
    const text = (note?.content || '').replace(/\s+/g, ' ').trim()
    if (!text) return ''
    return text.length > 120 ? `${text.slice(0, 120)}...` : text
  }

  const getNoteAccountName = (note) => note?.account_name || `账号 ${note?.account_id || selectedAccount || '-'}`

  const computeEngagementValue = (note) => {
    const status = getDataCompletenessStatus(note, ['views', 'likes', 'saves', 'comments'])
    if (!status.complete) return null
    const views = toMetricNumber(note.views)
    const likes = toMetricNumber(note.likes)
    const saves = toMetricNumber(note.saves)
    const comments = toMetricNumber(note.comments)
    if (views === null || likes === null || saves === null || comments === null) return null
    if (views === 0) return 0
    return Math.min(((likes + saves + comments) / views) * 100, 100)
  }

  const computeEngagementRate = (note) => {
    const status = getDataCompletenessStatus(note, ['views', 'likes', 'saves', 'comments'])
    if (status.missingFields.length > 0) return DATA_DISPLAY.notImported
    if (status.invalidFields.length > 0) return DATA_DISPLAY.invalid
    if (status.emptyFields.length > 0) return DATA_DISPLAY.incomplete
    const value = computeEngagementValue(note)
    if (value === null) return DATA_DISPLAY.missing
    return formatPercentageValue(value, { normalizePercent: false })
  }

  useEffect(() => { setConfirmOpen(false); setPreflight(null) }, [selectedAccount, selectedNote?.id])
  const analysisCommand = (mode = 'ai') => ({ requestId: crypto.randomUUID(), kind: 'note', mode,
    accountIds: [Number(selectedAccount)], noteId: selectedNote.id, sourceTaskId: generation.task?.taskId || null,
    period: { mode: 'month', timezone: 'Asia/Shanghai' }, configuration: {},
  })
  const startAnalysis = async () => {
    if (!selectedNote || generation.busy) return
    const key = selectedKey.current
    try {
      const command = analysisCommand()
      const preview = await previewGeneration(command)
      if (key !== selectedKey.current) return
      if (!preview.aiAllowed) { showToast('当前没有可分析材料'); return }
      setPreflight({ command, preview })
      setConfirmOpen(true)
    } catch (err) { showToast(err.userMessage || err.message) }
  }
  const handleConfirmAnalysis = async () => {
    if (!preflight) return
    const key = selectedKey.current
    setConfirmOpen(false)
    try {
      const task = await generation.start({ ...preflight.command, confirmed: true, acceptLimited: true, preflightDigest: preflight.preview.digest })
      if (task) setVisitTaskIds(ids => new Set(ids).add(task.taskId))
      if (task && key === selectedKey.current) {
        onRouteStateChange?.({ taskId: task.taskId })
        setShowAnalysisResult(true)
      }
    } catch (err) { showToast(err.userMessage || err.message) }
  }
  const { load: loadAnalysisTask, task: analysisTask } = generation
  useEffect(() => {
    if (taskId && selectedNote?.id && taskId !== analysisTask?.taskId) loadAnalysisTask(taskId).catch(() => {})
  }, [taskId, selectedNote?.id, loadAnalysisTask, analysisTask?.taskId])
  useEffect(() => {
    setAnalyzing(generation.busy)
    setAnalysisStepIndex(generation.busy ? 1 : LOADING_STEPS.length - 1)
    setAnalysisDurationHint(generation.busy ? '任务已保存，可关闭页面后恢复' : '')
    const task = generation.task
    if (!task || task.command.noteId !== selectedNote?.id) return
    const result = task.result?.response || task.local?.response
    const parsed = result && parseAnalysisResult(result)
    if (!parsed) return
    if (visitTaskIds.has(task.taskId) && !generation.busy) {
      setDiagnosedThisVisit(keys => {
        const key = selectedKey.current
        return keys.has(key) ? keys : new Set(keys).add(key)
      })
    }
    setAiText(result.text || '')
    setRawStructured(result.structured)
    setDiagnosis(parsed)
    setTitleRewrites(sanitizeTitleRewrites(parsed.title_rewrites || []))
    // 恢复保存的数据不改变视图；仅显式查看或本次发起分析时打开结果。
    setShowAiFallbackNotice(task.mode === 'ai' && ['failed', 'interrupted'].includes(task.status) && Boolean(result.ai_meta?.fallback_used))
  }, [generation.task, generation.busy, selectedNote?.id, visitTaskIds])

  const copyTitle = async (text) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopiedTitle(text)
      showToast('已复制')
    } catch {
      showToast('复制失败')
    }
  }

  const engRate = computeEngagementRate(selectedNote)
  const selectedViews = toMetricNumber(selectedNote?.views)
  const selectedLikes = toMetricNumber(selectedNote?.likes)
  const selectedSaves = toMetricNumber(selectedNote?.saves)
  const selectedComments = toMetricNumber(selectedNote?.comments)
  const engShares = selectedViews && selectedLikes !== null && selectedSaves !== null && selectedComments !== null && computeEngagementValue(selectedNote) !== null
    ? {
        likes: ((selectedLikes / selectedViews) * 100).toFixed(1),
        saves: ((selectedSaves / selectedViews) * 100).toFixed(1),
        comments: ((selectedComments / selectedViews) * 100).toFixed(1),
      }
    : null

  const hasAnalyzed = diagnosis.overall.grade !== '-'
  const analysisActionLabel = diagnosedThisVisit.has(selectedKey.current) ? '重新分析' : '开始 AI 分析'
  const isResultVisible = hasAnalyzed && showAnalysisResult && !analyzing
  const modeOverview = getDiagnosisModeOverview(diagnosis.diagnosis_mode)
  const overallBadgeLabel = modeOverview ? diagnosis.diagnosis_mode : diagnosis.overall.label
  const rawNoteText = (selectedNote?.content || '').trim()
  const selectedMaterialEvidence = evaluateMaterialEvidence({ ...selectedNote, content: rawNoteText })
  const parsedNoteContent = parseContentSections(rawNoteText)
  const noteText = parsedNoteContent.effectiveBodyText.trim()
  const noteTextLength = Array.from(noteText).length
  const noteCoverSrc = selectedNote?.cover_url && !coverError
    ? selectedNote.cover_url.split('|')[0]
    : ''
  const coverDisplayLabel = selectedMaterialEvidence.hasReliableCover ? '可靠封面' : '图片候选'
  const hasNoteContent = selectedMaterialEvidence.hasEffectiveBody
  const hasCompleteMaterial = selectedMaterialEvidence.materialLevel === 'M2' || selectedMaterialEvidence.materialLevel === 'M4'
  const materialMissingText = [
    !selectedMaterialEvidence.hasEffectiveBody ? '可靠正文' : '',
    !selectedMaterialEvidence.hasReliableCover ? '可靠封面' : '',
    selectedMaterialEvidence.materialLevel === 'M3' ? '完整 OCR' : '',
  ].filter(Boolean).join('、')
  const renderContentPreview = ({ compact = false } = {}) => {
    if (!selectedNote) return null
    const summary = getNoteSummary(selectedNote)
    if (compact) {
      return (
        <div className="analysis-target-card analysis-target-card-compact">
          <div className="analysis-target-summary">
            <div className="analysis-target-cover">
              {noteCoverSrc ? (
                <img
                  src={noteCoverSrc}
                  alt={coverDisplayLabel}
                  onError={() => setCoverError(true)}
                />
              ) : (
                <div className="analysis-target-cover-empty">缺封面</div>
              )}
            </div>

            <div className="analysis-target-main">
              <div className="analysis-target-label">诊断对象</div>
              <h2 className="analysis-target-title">{selectedNote.title || '无标题'}</h2>
              <div className="analysis-target-meta">
                <span>{getNoteAccountName(selectedNote)}</span>
                <span className="analysis-time-chip">{formatPublishTime(selectedNote)}</span>
                <span>{selectedNote.content_type || '图文'}</span>
                <span>材料 <_MaterialLevelHelp>{selectedMaterialEvidence.materialLevel}</_MaterialLevelHelp></span>
                {hasNoteContent && <span>正文 {noteTextLength} 字</span>}
                {!hasCompleteMaterial && (
                  <span className="analysis-material-warning">缺少：{materialMissingText}</span>
                )}
              </div>
            </div>
          </div>

          {hasNoteContent && contentExpanded && (
            <div className="analysis-content-body analysis-target-body">
              <div className="analysis-content-body-head">
                <span>当前笔记正文</span>
                <span>{noteTextLength} 字</span>
              </div>
              <p className="analysis-content-text">{noteText}</p>
            </div>
          )}
        </div>
      )
    }

    return (
      <div className="analysis-content-preview">
        <div className="analysis-content-summary">
          <div className="analysis-content-cover">
            {noteCoverSrc ? (
              <img
                src={noteCoverSrc}
                alt={coverDisplayLabel}
                onError={() => setCoverError(true)}
              />
            ) : (
              <div className="analysis-content-cover-empty">缺封面</div>
            )}
          </div>
          <div className="analysis-content-meta">
            <div className="analysis-content-kicker">{compact ? '内容摘要' : '内容预览'}</div>
            <h2 className="analysis-content-title">{selectedNote.title || '无标题'}</h2>
            <div className="analysis-content-tags">
              <span>{getNoteAccountName(selectedNote)}</span>
              <span className="analysis-time-chip">{formatPublishTime(selectedNote)}</span>
              <span>{selectedNote.content_type || '图文'}</span>
              <span>材料 <_MaterialLevelHelp>{selectedMaterialEvidence.materialLevel}</_MaterialLevelHelp></span>
              {hasNoteContent && <span>正文 {noteTextLength} 字</span>}
              {!hasCompleteMaterial && <span className="analysis-material-warning">缺少：{materialMissingText}</span>}
            </div>
            <p className="analysis-content-brief">
              {summary || '已读取标题、封面和基础数据。'}
            </p>
          </div>
        </div>

        {hasNoteContent && (
          <div className="analysis-content-body">
            <div className="analysis-content-body-head">
              <span>当前笔记正文</span>
              {hasNoteContent && <span>{noteTextLength} 字</span>}
            </div>
            <p className="analysis-content-text">{noteText}</p>
          </div>
        )}

        {!noteCoverSrc && (
          <details className="analysis-manual-drawer analysis-cover-drawer">
            <summary>补充封面链接</summary>
            <div className="analysis-manual-panel">
              <TextInput
                className="analysis-cover-input"
                type="url"
                aria-label="封面图片链接"
                placeholder="粘贴封面图片链接..."
                value={coverDraft}
                onChange={e => setCoverDraft(e.target.value)}
              />
              <Button
                className="analysis-save-btn"
                loading={savingNote}
                loadingText="保存中"
                onClick={saveCoverUrl}
              >保存封面</Button>
            </div>
          </details>
        )}

      </div>
    )
  }

  const renderSection = (label, points) => {
    const safe = (points || []).filter(p => p && typeof p === 'string' && !isRawJsonLeak(p)).map(cleanDisplayPoint).filter(Boolean)
    if (safe.length === 0) {
      return (
        <div className="dim-section">
          <div className="dim-section-label">{label}</div>
          <div className="dim-section-empty">暂无足够信息</div>
        </div>
      )
    }
    return (
      <div className="dim-section">
        <div className="dim-section-label">{label}</div>
        <ul className="dim-section-list">
          {safe.map((p, i) => (
            <li key={i}>{p}</li>
          ))}
        </ul>
      </div>
    )
  }

  const renderExamples = (examples) => {
    const safe = (examples || []).filter(p => p && typeof p === 'string' && !isRawJsonLeak(p)).map(cleanDisplayPoint).filter(Boolean)
    if (safe.length === 0) return null
    return (
      <div className="dim-example-block">
        <div className="dim-section-label">示例</div>
        <div className="dim-example-list">
          {safe.map((p, i) => (
            <div key={i} className="dim-example-item">{p}</div>
          ))}
        </div>
      </div>
    )
  }

  const renderDimension = (dim) => {
    const hasAny = dim.data_points.length > 0 || dim.content_points.length > 0 || dim.action_points.length > 0 || dim.examples.length > 0
    return (
      <div key={dim.key} className="dim-block">
        <div className="dim-block-header">
          <span className="dim-block-name">{dim.label}</span>
          <span className="dim-block-grade">{getDisplayGrade(dim.grade)}</span>
        </div>
        <div className="dim-block-body">
          {hasAny ? <>
            {renderSection('已证实事实', dim.data_points)}
            {renderSection('合理推测', dim.content_points)}
            {renderSection('待验证方向', dim.action_points)}
            {renderExamples(dim.examples)}
          </> : <div className="dim-section-empty">暂无足够信息</div>}
        </div>
      </div>
    )
  }

  const pageMeta = selectedAccount ? `${visibleNotes.length} 篇可诊断` : '未选择账号'

  if (diagnosisNotesResource.status === 'loading') {
    return (
      <div className="analysis-page-v2 analysis-page-loading" aria-busy="true" aria-label="单篇诊断加载中">
        <PageHeader title="单篇诊断" meta={pageMeta} />
        <div className="analysis-skeleton-layout">
          {[0, 1, 2].map(column => (
            <section className={`analysis-skeleton-panel analysis-skeleton-panel-${column}`} key={column}>
              <Skeleton width="42%" height={18} />
              <Skeleton height={38} />
              <Skeleton height={column === 1 ? 220 : 110} />
              <Skeleton height={column === 1 ? 160 : 180} />
            </section>
          ))}
        </div>
      </div>
    )
  }

  if (diagnosisNotesResource.status === 'error') {
    return (
      <div className="analysis-page-v2 analysis-page-error">
        <PageHeader title="单篇诊断" meta={pageMeta} />
        <EmptyState
          kind="error"
          title="数据加载失败"
          description={diagnosisNotesResource.error?.userMessage || '请稍后重试'}
          action={<Button onClick={() => diagnosisNotesResource.reload()}>重新加载</Button>}
        />
      </div>
    )
  }

  return (
    <div className="analysis-page-v2">
      <PageHeader title="单篇诊断" meta={pageMeta} />

      {isResultVisible && showAiFallbackNotice && (
        <div className="analysis-page-notice" role="status">
          <Banner
            tone="err"
            title="AI 服务暂不可用"
            actions={<Button size="sm" onClick={() => setShowAiFallbackNotice(false)} aria-label="关闭 AI 提示">关闭</Button>}
          >本次已使用本地诊断结果，结论仅供参考。你可以稍后重新分析。</Banner>
        </div>
      )}

      <div className={`analysis-layout-v2 ${isResultVisible ? 'is-result' : 'is-precheck'}`}>
        <div className="analysis-picker-wrap">
          {selectedAccount && (
            <button
              type="button"
              className="analysis-mobile-picker-toggle"
              aria-expanded={notePickerOpen}
              aria-controls="diagnosis-note-picker"
              onClick={() => setNotePickerOpen(open => !open)}
            >
              <span className="analysis-mobile-picker-current">
                <strong>{selectedNote?.title || '请选择一篇笔记'}</strong>
                <small>{getNoteAccountName(selectedNote)} · {visibleNotes.length} 篇可诊断笔记</small>
              </span>
              <span className="analysis-mobile-picker-action">{notePickerOpen ? '收起' : '更换笔记 ↓'}</span>
            </button>
          )}
          <section id="diagnosis-note-picker" className={`analysis-left-panel ${notePickerOpen || !selectedAccount ? 'is-open' : ''}`}>
            <h2 className="analysis-panel-title">笔记选择</h2>
            {!selectedAccount ? (
              <div className="analysis-note-picker-empty">请先在左侧选择账号</div>
            ) : (
              <div className="analysis-note-picker">
                <div className="analysis-note-picker-tools">
                  <SearchInput
                    value={noteQuery}
                    onChange={e => setNoteQuery(e.target.value)}
                    placeholder="搜索笔记标题"
                    aria-label="搜索可诊断笔记"
                  />
                  <div className="analysis-note-picker-meta-row">
                    <span>共 {visibleNotes.length} 篇可诊断笔记</span>
                    {selectedNote && <strong>已选中 1 篇</strong>}
                  </div>
                </div>
                <div className="analysis-note-picker-list">
                  {visibleNotes.length === 0 ? (
                    <div className="analysis-note-picker-empty">
                      {notes.length === 0 ? '当前账号暂无可诊断笔记' : '未找到匹配笔记'}
                    </div>
                  ) : (
                    visibleNotes.map(note => (
                      <button
                        key={note.id}
                        type="button"
                        className={`analysis-note-picker-item ${selectedNote?.id === note.id ? 'active' : ''}`}
                        aria-pressed={selectedNote?.id === note.id}
                        onClick={() => selectDiagnosisNote(note)}
                      >
                        <span className="analysis-note-picker-title">{note.title || '无标题'}</span>
                        {!evaluateMaterialEvidence(note).hasEffectiveBody && (
                          <span className="analysis-note-picker-flag-row">
                            <span className="analysis-note-picker-flag">资料不全</span>
                          </span>
                        )}
                        <span className="analysis-note-picker-meta">
                          <span className="analysis-note-picker-time">{formatPublishTime(note)}</span>
                          <span>阅读 {fmtNum(note.views, note, 'views')}</span>
                          <span>互动率 {computeEngagementRate(note)}</span>
                        </span>
                      </button>
                    ))
                  )}
                </div>
              </div>
            )}
          </section>
        </div>

        <section className="analysis-mid-panel">
          {!selectedNote ? (
            <div className="analysis-mid-empty">
              <EmptyState
                kind={noteId ? 'missing' : 'noData'}
                title={noteId ? '找不到该笔记，笔记可能已删除或不属于当前账号' : '请先选择一篇笔记'}
                action={noteId ? <Button onClick={() => onRouteStateChange?.({ noteId: null }, { replace: true })}>返回笔记选择</Button> : undefined}
              />
            </div>
          ) : (!hasAnalyzed || !showAnalysisResult) && !analyzing ? (
            <div className="analysis-precheck-state">
              {renderContentPreview()}
              <div className="analysis-precheck-actions">
                {!hasNoteContent && <Button onClick={openContentCompletion}>补充笔记正文</Button>}
                {hasAnalyzed && <Button className="analysis-view-result-btn" onClick={() => setShowAnalysisResult(true)}>查看诊断结果</Button>}
                <Button variant="primary" className="analysis-start-btn" onClick={startAnalysis}>{analysisActionLabel}</Button>
              </div>
              {!hasNoteContent && (
                <Banner tone="warn">
                  {selectedMaterialEvidence.materialLevel === 'M3'
                    ? '正文图片已获得，OCR 尚未完成。本次只使用标题和数据事实。'
                    : '当前笔记缺少可靠正文，本次只使用标题和数据事实。'}
                </Banner>
              )}
            </div>
          ) : analyzing ? (
            <div className="analysis-loading-state">
              <Spinner label="正在分析" />
              <div>
                <div className="analysis-loading-main">正在分析这篇笔记</div>
                <div className="analysis-loading-sub">
                  正在核对材料并分析已允许的维度，{analysisDurationHint || '按请求耗时推进'}
                </div>
              </div>
              <div className="analysis-loading-list">
                {LOADING_STEPS.map((item, i) => (
                  <div
                    key={i}
                    className={[
                      'analysis-loading-item',
                      i < analysisStepIndex ? 'is-done' : '',
                      i === analysisStepIndex ? 'is-active' : '',
                    ].filter(Boolean).join(' ')}
                  >
                    <span className="analysis-loading-dot">{i < analysisStepIndex ? '✓' : ''}</span>
                    {item}
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <>
              <div className="analysis-mid-header analysis-result-header">
                <div className="analysis-overall-badge">
                  <strong>{normalizeGrade(diagnosis.overall.grade) === '-' ? '—' : normalizeGrade(diagnosis.overall.grade)}</strong>
                  {!modeOverview && <span>{overallBadgeLabel}</span>}
                </div>
                {modeOverview && <span className="analysis-mode-overview">{modeOverview.label}</span>}
                <span className="analysis-result-material">材料 <_MaterialLevelHelp>{selectedMaterialEvidence.materialLevel}</_MaterialLevelHelp></span>
                {!hasNoteContent && (
                  <button
                    type="button"
                    className="analysis-result-back-btn analysis-result-supplement-btn"
                    onClick={openContentCompletion}
                  >补充正文</button>
                )}
                <div className="analysis-mid-header-actions">
                  <Button variant="text" onClick={() => setShowAnalysisResult(false)}>← 返回</Button>
                  <Button variant="primary" className="analysis-reanalyze-btn" onClick={startAnalysis} disabled={analyzing}>重新分析</Button>
                </div>
              </div>

              <div className="analysis-mid-scroll">
                <div className="analysis-mid-content analysis-result-content">
                  <div className="analysis-diagnosis-list">
                    {diagnosis.dimensions.map((dim) => {
                      const cfg = DIM_CONFIG.find(c => c.key === dim.key)
                      return renderDimension(dim, cfg?.color || '#adb5bd')
                    })}
                  </div>

                  {/* 标题改写建议 */}
                  <div className="analysis-rewrite-section">
                    <div className="analysis-rewrite-header">
                      <span className="analysis-rewrite-title">标题改写</span>
                      <span className="analysis-rewrite-limit">20字内</span>
                    </div>
                    {titleRewrites.length > 0 ? (
                      <div className="analysis-rewrite-list">
                        {titleRewrites.map((t, i) => (
                          <div key={i} className="rewrite-item">
                            <span className="rewrite-text" title={t}>{t}</span>
                            <Button
                              size="sm"
                              className="rewrite-copy"
                              onClick={() => copyTitle(t)}
                              title="复制"
                            >{copiedTitle === t ? '已复制' : '复制'}</Button>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <div className="analysis-rewrite-empty">暂无标题改写建议</div>
                    )}
                  </div>

                  {/* 折叠区 */}
                  {(aiText || rawStructured) && (
                    <details className="analysis-ai-raw">
                      <summary>查看结构化返回</summary>
                      <div className="analysis-structured-summary">
                        {diagnosis.overall.grade !== '-' && (
                          <div className="structured-summary-row">
                            <span className="structured-summary-label">总评级</span>
                            <span className="structured-summary-grade">
                              {normalizeGrade(diagnosis.overall.grade)} · {diagnosis.overall.label}
                            </span>
                          </div>
                        )}
                        {diagnosis.overall.summary && (
                          <div className="structured-summary-row">
                            <span className="structured-summary-label">摘要</span>
                            <span className="structured-summary-text"><_MaterialLevelHelp>{cleanMarkdown(diagnosis.overall.summary)}</_MaterialLevelHelp></span>
                          </div>
                        )}
                        <div className="structured-summary-dims">
                          {diagnosis.dimensions.map(dim => (
                            <div key={dim.key} className="structured-summary-dim">
                              <span className="structured-summary-dim-name">{dim.label}</span>
                              <span className="structured-summary-dim-grade">{normalizeGrade(dim.grade)}</span>
                              <span className="structured-summary-dim-count">
                                {dim.data_points.length + dim.content_points.length + dim.action_points.length} 条
                              </span>
                            </div>
                          ))}
                        </div>
                        {diagnosis.limitations?.length > 0 && (
                          <div className="structured-summary-row structured-summary-row--full">
                            服务端证据限制：<_MaterialLevelHelp>{diagnosis.limitations.join('；')}</_MaterialLevelHelp>
                          </div>
                        )}
                      </div>
                      {rawStructured && (
                        <details className="analysis-debug-json">
                          <summary>开发调试：查看原始 JSON</summary>
                          <pre>{JSON.stringify(rawStructured, null, 2)}</pre>
                        </details>
                      )}
                    </details>
                  )}
                </div>
              </div>
            </>
          )}
          {selectedNote && <DiagnosisTaskFooter
            key={`${selectedAccount}:${selectedNote.id}`}
            generation={generation}
            onSelect={async id => {
              const key = selectedKey.current
              onRouteStateChange?.({ taskId: id })
              await loadAnalysisTask(id)
              if (key === selectedKey.current) setShowAnalysisResult(true)
            }}
          />}
        </section>

        {/* 右侧：数据表现，结果页追加诊断对象 */}
        {selectedNote && (
        <section className={`analysis-right-panel ${isResultVisible ? 'is-result' : 'is-precheck'}`}>
          {isResultVisible && (
              <div className="analysis-side-card analysis-side-target-card">
                {renderContentPreview({ compact: true })}
              </div>
          )}

              <div className={`analysis-side-card analysis-data-section ${isResultVisible ? 'is-result' : 'is-precheck'}`}>
                <div className="analysis-panel-subtitle">数据表现</div>

                <div className="analysis-data-grid">
                  <div className="data-cell">
                    <span className="data-value">{fmtNum(selectedNote.views, selectedNote, 'views')}</span>
                    <span className="data-label">阅读</span>
                  </div>
                  <div className="data-cell">
                    <span className="data-value">{fmtNum(selectedNote.likes, selectedNote, 'likes')}</span>
                    <span className="data-label">点赞</span>
                  </div>
                  <div className="data-cell">
                    <span className="data-value">{fmtNum(selectedNote.saves, selectedNote, 'saves')}</span>
                    <span className="data-label">收藏</span>
                  </div>
                  <div className="data-cell">
                    <span className="data-value">{fmtNum(selectedNote.comments, selectedNote, 'comments')}</span>
                    <span className="data-label">评论</span>
                  </div>
                </div>

                <div className="analysis-quality-row">
                  <div className="quality-cell">
                    <span className="quality-label">互动率</span>
                    <span className="quality-value">{engRate}</span>
                  </div>
                  <div className="quality-cell">
                    <span className="quality-label">封面点击</span>
                    <span className="quality-value">{formatCoverClickRate(selectedNote)}</span>
                  </div>
                  <div className="quality-cell">
                    <span className="quality-label">涨粉</span>
                    <span className="quality-value">{fmtNum(selectedNote.new_followers, selectedNote, 'new_followers')}</span>
                  </div>
                </div>

                {engShares && (
                  <div className="analysis-engagement-bar">
                    <div className="analysis-engagement-track">
                      <div className="analysis-engagement-segment likes" style={{ width: `${Math.min(parseFloat(engShares.likes) * 5, 100)}%` }} />
                      <div className="analysis-engagement-segment saves" style={{ width: `${Math.min(parseFloat(engShares.saves) * 5, 100)}%` }} />
                      <div className="analysis-engagement-segment comments" style={{ width: `${Math.min(parseFloat(engShares.comments) * 5, 100)}%` }} />
                    </div>
                    <div className="analysis-engagement-legend">
                      <span><span className="dot likes" />赞 {engShares.likes}%</span>
                      <span><span className="dot saves" />藏 {engShares.saves}%</span>
                      <span><span className="dot comments" />评 {engShares.comments}%</span>
                    </div>
                  </div>
                )}

                <p className="analysis-right-hint">AI 诊断用于拆解内容，数据仅作参考</p>
              </div>
        </section>
        )}
      </div>

      <Dialog
        open={confirmOpen}
        title="确认调用 AI"
        description={getDiagnosisConfirmationDetail(preflight?.preview)}
        facts={getDiagnosisConfirmationFacts(preflight?.preview)}
        wide
        busy={analyzing}
        onClose={() => setConfirmOpen(false)}
        actions={<>
          <Button onClick={() => setConfirmOpen(false)} disabled={analyzing}>取消</Button>
          <Button variant="primary" loading={analyzing} loadingText="生成中" onClick={handleConfirmAnalysis}>确认生成</Button>
        </>}
      >本地诊断已可直接使用，AI 适合在需要更细原因分析时生成。</Dialog>
    </div>
  )
}

export default AnalysisPage
