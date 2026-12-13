import _MaterialLevelHelp from "../../components/MaterialLevelHelp.jsx"
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  confirmMaterialPreview,
  getMaterialTarget,
  getNotes,
  previewBodyImageOcr,
  previewManualMaterial,
  previewStructuredMaterial,
} from '../../application/services.js'
import { Banner, Button, Checkbox, Dialog, DropZone, Skeleton, StatusDot } from '../../components/ui'
import { useUnsavedChanges } from '../../routing/UnsavedChangesContext.jsx'
import {
  MATERIAL_MODES,
  canConfirmMaterialPreview,
  canStartMaterialPreview,
  createMaterialOperationState,
  focusMaterialNotePicker,
  formatMaterialPublishTime,
  materialAnalysisSummary,
  materialContentSummary,
  materialGapLabel,
  materialLevelLabel,
  materialPreviewMessage,
  materialStatusLabel,
  materialUserErrorMessage,
  reorderBodyImages,
  resetForAccountChange,
  resetForNoteChange,
} from '../../utils/materialWorkflow.js'
import SearchableSelect from '../../components/SearchableSelect.jsx'
import './MaterialsPage.css'

const ACTION_LABELS = {
  update: '更新',
  skip: '跳过',
  review: '待人工检查',
  error: '错误',
}

const OCR_STATUS_LABELS = {
  pending: '待识别',
  processing: '识别中',
  success: '成功',
  skipped: '跳过',
  failed: '失败',
}

const SOURCE_LABELS = {
  manual_input: '手动输入',
  structured_text_file: '文本文件',
  local_body_image_upload: '本地正文图片',
}

function actionLabel(value) {
  return Object.hasOwn(ACTION_LABELS, value) ? ACTION_LABELS[value] : value
}

function ocrStatusLabel(value) {
  return Object.hasOwn(OCR_STATUS_LABELS, value) ? OCR_STATUS_LABELS[value] : value
}

function ocrStatusTone(value) {
  if (value === 'success') return 'good'
  if (value === 'failed') return 'bad'
  if (value === 'processing') return 'warn'
  return 'neutral'
}

function materialSourceLabel(value) {
  return Object.hasOwn(SOURCE_LABELS, value) ? SOURCE_LABELS[value] : '本次补充材料'
}

function isRequestCancelled(error, signal) {
  return Boolean(signal?.aborted || error?.code === 'request_cancelled' || error?.name === 'AbortError')
}

function formatBytes(bytes) {
  const value = Number(bytes || 0)
  if (value < 1024) return `${value} B`
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`
  return `${(value / 1024 / 1024).toFixed(1)} MB`
}

function _TargetEmpty({ accountId, notesLoading, noteCount }) {
  let text = '先选择账号，再选择具体笔记。'
  if (accountId && notesLoading) text = '正在读取该账号的笔记…'
  else if (accountId && noteCount === 0) text = '该账号暂无可补充的笔记，请先通过数据导入建立笔记记录。'
  else if (accountId) text = '请从“已有笔记”中选择具体笔记，并核对标题和发布时间。'
  return <div className="materials-inline-empty">{text}</div>
}

function _MaterialLevel({ level }) {
  const normalized = String(level || '').trim().toUpperCase()
  const displayLevel = /^M[0-4]$/.test(normalized) ? normalized : '待确认'
  const classLevel = /^M[0-4]$/.test(normalized) ? normalized.toLowerCase() : 'unknown'
  return <span className={`materials-level level-${classLevel}`}><_MaterialLevelHelp>{displayLevel}</_MaterialLevelHelp></span>
}

function _WorkspaceEmpty({ loading, onChooseNote, canChooseNote }) {
  return (
    <div className="materials-workspace-empty">
      <h3>{loading ? '正在读取所选笔记' : '请先选择要补充的笔记'}</h3>
      <p>
        {loading
          ? '读取完成后即可选择补充方式。'
          : '选择具体笔记后，即可补充正文、导入文本文件或识别图片文字。'}
      </p>
      {!loading && (
        <Button
          variant="secondary"
          size="sm"
          className="materials-choose-note-button"
          onClick={onChooseNote}
          disabled={!canChooseNote}
        >
          选择笔记
        </Button>
      )}
    </div>
  )
}

function _MaterialStatus({ evidence }) {
  if (!evidence) return null
  const missing = evidence.missingMaterials || []
  const analysis = materialAnalysisSummary(evidence.allowedCapabilities)
  return (
    <section className="materials-status-layout" aria-labelledby="materials-status-title">
      <div className="materials-status-panel">
        <div className="materials-section-heading compact">
          <div>
            <h2 id="materials-status-title">当前已有材料</h2>
          </div>
          <_MaterialLevel level={evidence.materialLevel} />
        </div>
        <dl className="materials-fact-list">
          <div><dt>正文</dt><dd>{evidence.hasEffectiveBody ? '已有可靠正文' : materialStatusLabel('pageDescriptionState', evidence.pageDescriptionState)}</dd></div>
          <div><dt>封面</dt><dd>{materialStatusLabel('coverState', evidence.coverState)}</dd></div>
          <div><dt>正文图片</dt><dd>{materialStatusLabel('imageState', evidence.imageState)}</dd></div>
          <div><dt>图片文字</dt><dd>{materialStatusLabel('bodyOcrState', evidence.bodyOcrState)}</dd></div>
        </dl>
        <div className="materials-gap-row">
          <span className="materials-gap-label">当前缺失</span>
          <div className="materials-chip-list">
            {missing.length > 0
              ? missing.map(item => <span className="materials-chip warning" key={item}>{materialGapLabel(item)}</span>)
              : <span className="materials-chip success">关键材料已齐</span>}
          </div>
        </div>
      </div>
      <div className="materials-scope-panel">
        <div className="materials-analysis-group">
          <span className="materials-sub-label">目前可以分析</span>
          <div className="materials-chip-list">
            {analysis.current.map(item => <span className="materials-chip success" key={item}>{item}</span>)}
          </div>
        </div>
        <div className="materials-analysis-group">
          <span className="materials-sub-label">补充材料后可分析</span>
          <div className="materials-chip-list">
            {analysis.afterSupplement.length > 0
              ? analysis.afterSupplement.map(item => <span className="materials-chip info" key={item}>{item}</span>)
              : <span className="materials-chip success">当前材料已支持全部材料分析</span>}
          </div>
        </div>
      </div>
    </section>
  )
}

function _ManualOperation({ workspace, updateWorkspace }) {
  return (
    <div className="materials-operation-body">
      <label className="ui-field" htmlFor="manual-material-body">
        <span className="ui-field__label">正文内容</span>
      </label>
      <textarea
        id="manual-material-body"
        className="ui-input ui-input--area materials-textarea"
        value={workspace.manualBody}
        disabled={!workspace.accountId || !workspace.noteId}
        readOnly={Boolean(workspace.preview) || Boolean(workspace.busy)}
        onChange={event => updateWorkspace({ manualBody: event.target.value })}
        placeholder="粘贴或输入这篇笔记的可靠正文。按模板整理的内容请使用文本文件入口。"
      />
      <div className="materials-field-meta">
        <span>{workspace.manualBody.trim().length.toLocaleString()} 字</span>
        <span>请填写完整正文，只有标签或占位内容无法保存</span>
      </div>
    </div>
  )
}

function _StructuredOperation({ workspace, onFile }) {
  return (
    <div className="materials-operation-body">
      <DropZone
        accept=".txt,text/plain"
        disabled={!workspace.accountId || !workspace.noteId || Boolean(workspace.preview) || Boolean(workspace.busy)}
        onFiles={files => onFile(files[0] || null)}
        title={<><span className="materials-drop-desktop">拖拽文本文件到此处</span><span className="materials-drop-mobile">点击选择文本文件</span></>}
        actionText="点击选择"
        note="选择按模板整理的 UTF-8 .txt 文件，可一次预览并补充一篇或多篇已有笔记"
        overText="松开后开始读取"
      />
      {workspace.structuredFile && (
        <div className="materials-file-row">
          <div className="materials-file-meta"><strong>{workspace.structuredFile.name}</strong><span>{formatBytes(workspace.structuredFile.size)}</span></div>
          <span className="materials-chip info">等待预览</span>
        </div>
      )}
      <p className="materials-rule-note">无法对应到已有笔记的内容会标记为待检查，不会创建新笔记。</p>
    </div>
  )
}

function _OcrOperation({ workspace, onFiles, onMove, onOwnershipChange }) {
  return (
    <div className="materials-operation-body">
      <DropZone
        multiple
        accept="image/jpeg,image/png,image/webp"
        disabled={!workspace.accountId || !workspace.noteId || Boolean(workspace.preview) || Boolean(workspace.busy)}
        onFiles={files => onFiles(files)}
        title={<><span className="materials-drop-desktop">拖拽正文图片到此处</span><span className="materials-drop-mobile">点击选择正文图片</span></>}
        actionText="点击选择"
        note="按当前顺序逐图识别，所有图片角色固定为正文图片（支持 JPG / PNG / WEBP）"
        overText="松开后开始识别"
      />
      {workspace.bodyImages.length > 0 && (
        <div className="materials-image-list">
          {workspace.bodyImages.map((item, index) => (
            <div className="materials-image-row" key={item.id}>
              <img className="materials-image-thumb" src={item.previewUrl} alt={`正文图片 ${index + 1}`} />
              <div className="materials-image-info">
                <strong>图片 {index + 1} · {item.file.name}</strong>
                <span>将补充到当前选择的笔记</span>
                {item.textExcerpt && <span className="materials-ocr-excerpt">{item.textExcerpt}</span>}
                {item.error && <span className="materials-image-error">{item.error}</span>}
              </div>
              <StatusDot tone={ocrStatusTone(item.status)}>{ocrStatusLabel(item.status)}</StatusDot>
              <div className="materials-order-actions">
                <button type="button" className="materials-order-button" onClick={() => onMove(index, -1)} disabled={index === 0 || Boolean(workspace.preview) || Boolean(workspace.busy)} aria-label={`图片 ${index + 1} 上移`}>↑</button>
                <button type="button" className="materials-order-button" onClick={() => onMove(index, 1)} disabled={index === workspace.bodyImages.length - 1 || Boolean(workspace.preview) || Boolean(workspace.busy)} aria-label={`图片 ${index + 1} 下移`}>↓</button>
              </div>
            </div>
          ))}
        </div>
      )}
      <Checkbox
        className="materials-check-row"
        label="已确认以上图片按当前顺序属于所选笔记"
        checked={workspace.ocrOwnershipConfirmed}
        disabled={!workspace.bodyImages.length || Boolean(workspace.preview) || Boolean(workspace.busy)}
        onChange={event => onOwnershipChange(event.target.checked)}
      />
      <p className="materials-rule-note">识别成功的文字会先进入预览，确认保存后补充到笔记。图片文件不会随文字一起保存。</p>
    </div>
  )
}

function _StructuredPreview({ preview }) {
  return (
    <div className="materials-batch-preview">
      <div className="materials-preview-summary">
        <span>共 {preview.summary?.total_count || 0} 篇</span>
        <span>更新 {preview.summary?.update_count || 0}</span>
        <span>跳过 {preview.summary?.skip_count || 0}</span>
        <span>待检查 {preview.summary?.review_count || 0}</span>
        <span>错误 {preview.summary?.error_count || 0}</span>
      </div>
      {(preview.items || []).map((item, index) => (
        <article className="materials-batch-item" key={`${item.row_number}-${item.title}-${index}`}>
          <div className="materials-batch-index">{String(index + 1).padStart(2, '0')}</div>
          <div className="materials-batch-main">
            <div className="materials-batch-title">
              <strong>{item.title || '未识别标题'}</strong>
              <span>{item.publish_date || '日期缺失'}</span>
            </div>
            <div className="materials-diff-grid">
              <div>
                <span>当前材料</span>
                <_MaterialContentSummary content={item.current_excerpt} />
              </div>
              <div>
                <span>本次材料</span>
                <_MaterialContentSummary content={item.new_excerpt} />
              </div>
            </div>
            <p className="materials-action-reason">{materialPreviewMessage(item.action_reason)}</p>
            {[...(item.warnings || []), ...(item.field_errors || []).map(error => error.reason)].map((warning, warningIndex) => (
              <span className="materials-inline-warning" key={`${warning}-${warningIndex}`}>{materialPreviewMessage(warning)}</span>
            ))}
          </div>
          <span className={`materials-action-badge action-${item.planned_action}`}>{actionLabel(item.planned_action)}</span>
        </article>
      ))}
    </div>
  )
}

function _MaterialContentSummary({ content, evidence }) {
  const summary = materialContentSummary(content, evidence)
  return (
    <dl className="materials-content-summary">
      {summary.map(item => (
        <div key={item.label}>
          <dt>{item.label}</dt>
          <dd>{item.value}</dd>
        </div>
      ))}
    </dl>
  )
}

function _PreviewPanel({ workspace, currentContent, onCancel, onConfirm }) {
  const preview = workspace.preview
  return (
    <section className="materials-preview-panel" aria-labelledby="materials-preview-title">
      <div className="materials-section-heading">
        <div>
          <span className="materials-sub-label">补充内容预览</span>
          <h2 id="materials-preview-title">保存前确认</h2>
        </div>
        {preview && <span className={`materials-action-badge action-${preview.planned_action}`}>{Object.hasOwn(ACTION_LABELS, preview.planned_action) ? ACTION_LABELS[preview.planned_action] : '已校验'}</span>}
      </div>
      {!preview ? (
        <div className="materials-preview-empty">
          <span>1. 准备材料</span><span>2. 预览补充内容</span><span>3. 确认后保存</span>
        </div>
      ) : (
        <div className="materials-preview-content">
          <div className="materials-preview-target">
            <div><span>目标账号</span><strong>{preview.target?.account_name}</strong></div>
            <div><span>目标笔记</span><strong>{preview.target?.title}</strong></div>
            <div><span>本次来源</span><strong>{materialSourceLabel(preview.source?.preview)}</strong></div>
          </div>

          {preview.operation === 'manual_body' && (
            <div className="materials-diff-grid manual-diff">
              <div>
                <span>当前材料</span>
                <_MaterialContentSummary
                  content={currentContent}
                  evidence={preview.current_material_evidence}
                />
              </div>
              <div><span>本次新材料</span><p>{preview.new_excerpt || '无有效正文'}</p></div>
            </div>
          )}

          {preview.operation === 'structured_text' && <_StructuredPreview preview={preview} />}

          {preview.operation === 'body_image_ocr' && (
            <div className="materials-ocr-preview-list">
              {(preview.ocr_items || []).map(item => (
                <div key={item.image_number}>
                  <span>图片 {item.image_number} · 正文图片</span>
                  <StatusDot tone={ocrStatusTone(item.status)}>{ocrStatusLabel(item.status)}</StatusDot>
                  <p>{item.text_excerpt || item.error || '等待结果'}</p>
                </div>
              ))}
              {preview.partial_success && <p className="materials-inline-warning">部分图片识别失败，失败项不会写入占位文本。</p>}
            </div>
          )}

          {(preview.warnings || []).map(item => <p className="materials-inline-warning" key={item}>{materialPreviewMessage(item)}</p>)}
          <div className="materials-preview-actions">
            <Button variant="secondary" onClick={onCancel} disabled={Boolean(workspace.busy)}>取消预览</Button>
            {preview.confirmable && (
              <Button variant="primary" onClick={onConfirm} disabled={!canConfirmMaterialPreview(workspace)}>
                确认保存
              </Button>
            )}
          </div>
        </div>
      )}
    </section>
  )
}

function _ReceiptPanel({ receipt, target }) {
  if (!receipt) return null
  return (
    <section className="materials-receipt" aria-labelledby="materials-receipt-title">
      <div>
        <span className="materials-receipt-mark">✓</span>
        <div>
          <span className="materials-sub-label">保存结果</span>
          <h2 id="materials-receipt-title">内容已保存</h2>
          <p>已更新笔记：{target?.title || '所选笔记'}</p>
        </div>
      </div>
      <div className="materials-receipt-meta">
        <_MaterialLevel level={receipt.material_evidence?.materialLevel} />
        <span>{receipt.idempotent ? '这次内容已经保存，无需重复操作' : '材料状态已重新计算'}</span>
      </div>
    </section>
  )
}

export function MaterialsWorkspace({
  accountId,
  noteId = null,
  accounts = [],
  onAccountChange,
  onNoteChange,
  onDataChanged,
  dataVersion,
  embedded = false,
}) {
  const [notes, setNotes] = useState([])
  const [notesLoading, setNotesLoading] = useState(false)
  const [notesReady, setNotesReady] = useState(false)
  const [notesError, setNotesError] = useState('')
  const [workspace, setWorkspace] = useState(() => ({ ...createMaterialOperationState(), accountId: accountId || null }))
  const [targetState, setTargetState] = useState({ loading: false, data: null, error: '' })
  const requestRef = useRef(null)
  const notePickerRef = useRef(null)
  const workspaceNoteIdRef = useRef(null)
  const objectUrlsRef = useRef(new Set())
  const hasUnsavedMaterials = !workspace.receipt && Boolean(
    workspace.manualBody.trim()
    || workspace.structuredFile
    || workspace.bodyImages.length
    || workspace.preview,
  )
  useUnsavedChanges('materials', hasUnsavedMaterials)

  const revokeObjectUrls = useCallback(() => {
    objectUrlsRef.current.forEach(url => URL.revokeObjectURL(url))
    objectUrlsRef.current.clear()
  }, [])

  const abortOperation = useCallback(() => {
    requestRef.current?.abort()
    requestRef.current = null
  }, [])

  useEffect(() => () => {
    abortOperation()
    revokeObjectUrls()
  }, [abortOperation, revokeObjectUrls])

  useEffect(() => {
    abortOperation()
    revokeObjectUrls()
    setWorkspace(current => resetForAccountChange(current, accountId))
    workspaceNoteIdRef.current = null
    setTargetState({ loading: false, data: null, error: '' })
    setNotes([])
    setNotesReady(false)
    setNotesError('')
  }, [accountId, abortOperation, revokeObjectUrls])

  useEffect(() => {
    if (!accountId) {
      setNotesLoading(false)
      setNotesReady(false)
      return undefined
    }
    const controller = new AbortController()
    setNotesLoading(true)
    setNotesReady(false)
    getNotes({ accountId, sort: 'publish_date', sortOrder: 'desc', limit: 5000 }, { signal: controller.signal, force: Boolean(dataVersion) })
      .then(items => {
        setNotes(items)
        setNotesError('')
      })
      .catch(error => {
        if (!isRequestCancelled(error, controller.signal)) setNotesError(materialUserErrorMessage(error))
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setNotesLoading(false)
          setNotesReady(true)
        }
    })
    return () => controller.abort()
  }, [accountId, dataVersion])

  useEffect(() => {
    if (!accountId || !notesReady) return
    const requestedNoteId = noteId ? Number(noteId) : null
    const nextNoteId = requestedNoteId && notes.some(note => Number(note.id) === requestedNoteId)
      ? requestedNoteId
      : null
    if (Number(workspaceNoteIdRef.current || 0) === Number(nextNoteId || 0)) return
    abortOperation()
    revokeObjectUrls()
    workspaceNoteIdRef.current = nextNoteId
    setWorkspace(current => resetForNoteChange(current, accountId, nextNoteId))
  }, [accountId, noteId, notes, notesReady, abortOperation, revokeObjectUrls])

  const loadTarget = useCallback((selectedAccountId, selectedNoteId) => {
    if (!selectedAccountId || !selectedNoteId) {
      setTargetState({ loading: false, data: null, error: '' })
      return () => {}
    }
    const controller = new AbortController()
    setTargetState({ loading: true, data: null, error: '' })
    getMaterialTarget(selectedAccountId, selectedNoteId, { signal: controller.signal })
      .then(data => setTargetState({ loading: false, data, error: '' }))
      .catch(error => {
        if (!isRequestCancelled(error, controller.signal)) setTargetState({ loading: false, data: null, error: materialUserErrorMessage(error) })
      })
    return () => controller.abort()
  }, [])

  useEffect(() => loadTarget(workspace.accountId, workspace.noteId), [loadTarget, workspace.accountId, workspace.noteId])

  const selectedAccount = accounts.find(account => String(account.id) === String(accountId))
  const loadedTarget = targetState.data?.target
  const target = loadedTarget?.account_id === workspace.accountId && loadedTarget?.note_id === workspace.noteId
    ? loadedTarget
    : null
  const evidence = targetState.data?.material_evidence
  const targetPublishTime = target
    ? formatMaterialPublishTime(target.publish_at, target.publish_date)
    : ''

  const resetCurrentOperation = useCallback((mode = workspace.mode) => {
    abortOperation()
    revokeObjectUrls()
    setWorkspace(current => ({
      ...resetForNoteChange({ ...current, mode }, current.accountId, current.noteId),
      mode,
    }))
  }, [abortOperation, revokeObjectUrls, workspace.mode])

  const handleAccountSelect = value => {
    const nextId = value ? Number(value) : null
    abortOperation()
    revokeObjectUrls()
    workspaceNoteIdRef.current = null
    setWorkspace(current => resetForAccountChange(current, nextId))
    onAccountChange?.(nextId, { allowDirty: true })
  }

  const handleNoteSelect = value => {
    const nextId = value ? Number(value) : null
    abortOperation()
    revokeObjectUrls()
    workspaceNoteIdRef.current = nextId
    setWorkspace(current => resetForNoteChange(current, accountId, nextId))
    onNoteChange?.(nextId)
  }

  const handleChooseNote = () => {
    focusMaterialNotePicker(notePickerRef.current)
  }

  const updateWorkspace = patch => {
    setWorkspace(current => ({ ...current, ...patch, preview: null, receipt: null, error: '' }))
  }

  const handleStructuredFile = file => updateWorkspace({ structuredFile: file })

  const handleBodyImages = files => {
    revokeObjectUrls()
    const items = files.map((file, index) => {
      const previewUrl = URL.createObjectURL(file)
      objectUrlsRef.current.add(previewUrl)
      return { id: `${file.name}-${file.size}-${file.lastModified}-${index}`, file, previewUrl, status: 'pending', textExcerpt: '', error: '' }
    })
    updateWorkspace({ bodyImages: items, ocrOwnershipConfirmed: false })
  }

  const handleMoveImage = (index, movement) => {
    setWorkspace(current => ({ ...current, bodyImages: reorderBodyImages(current.bodyImages, index, movement), preview: null, receipt: null }))
  }

  const runPreview = async () => {
    if (!canStartMaterialPreview(workspace)) return
    abortOperation()
    const controller = new AbortController()
    requestRef.current = controller
    const busy = workspace.mode === 'ocr' ? 'ocr' : 'preview'
    setWorkspace(current => ({
      ...current,
      busy,
      error: '',
      receipt: null,
      bodyImages: current.mode === 'ocr'
        ? current.bodyImages.map(item => ({ ...item, status: 'processing', textExcerpt: '', error: '' }))
        : current.bodyImages,
    }))
    try {
      let preview
      if (workspace.mode === 'manual') {
        preview = await previewManualMaterial({ account_id: workspace.accountId, note_id: workspace.noteId, content: workspace.manualBody }, { signal: controller.signal })
      } else if (workspace.mode === 'structured') {
        const form = new FormData()
        form.append('account_id', workspace.accountId)
        form.append('note_id', workspace.noteId)
        form.append('file', workspace.structuredFile)
        preview = await previewStructuredMaterial(form, { signal: controller.signal })
      } else {
        const form = new FormData()
        form.append('account_id', workspace.accountId)
        form.append('note_id', workspace.noteId)
        workspace.bodyImages.forEach(item => form.append('files', item.file))
        preview = await previewBodyImageOcr(form, { signal: controller.signal })
      }
      if (controller.signal.aborted) return
      setWorkspace(current => ({
        ...current,
        preview,
        busy: '',
        error: '',
        bodyImages: current.mode === 'ocr'
          ? current.bodyImages.map((item, index) => ({
              ...item,
              status: preview.ocr_items?.[index]?.status || 'failed',
              textExcerpt: preview.ocr_items?.[index]?.text_excerpt || '',
              error: preview.ocr_items?.[index]?.error || '',
            }))
          : current.bodyImages,
      }))
    } catch (error) {
      if (controller.signal.aborted) return
      setWorkspace(current => ({
        ...current,
        busy: '',
        error: materialUserErrorMessage(error),
        bodyImages: current.mode === 'ocr'
          ? current.bodyImages.map(item => ({ ...item, status: 'failed', error: '本次 OCR 请求未完成' }))
          : current.bodyImages,
      }))
    } finally {
      if (requestRef.current === controller) requestRef.current = null
    }
  }

  const confirmPreview = async () => {
    if (!canConfirmMaterialPreview(workspace)) return
    abortOperation()
    const controller = new AbortController()
    requestRef.current = controller
    setWorkspace(current => ({ ...current, busy: 'confirm', error: '' }))
    try {
      const receipt = await confirmMaterialPreview({
        preview_session_id: workspace.preview.preview_session_id,
        preview_digest: workspace.preview.preview_digest,
        account_id: workspace.accountId,
        note_id: workspace.noteId,
        confirmed: true,
      }, { signal: controller.signal })
      if (controller.signal.aborted) return
      setWorkspace(current => ({
        ...current,
        busy: '',
        confirmOpen: false,
        receipt,
        preview: { ...current.preview, confirmable: false, completed: true },
      }))
      onDataChanged?.()
      loadTarget(workspace.accountId, workspace.noteId)
    } catch (error) {
      if (controller.signal.aborted) return
      const message = materialUserErrorMessage(error)
      setWorkspace(current => ({
        ...current,
        busy: '',
        confirmOpen: false,
        error: message,
        preview: message === '预览已失效，请重新生成预览' ? null : current.preview,
      }))
    } finally {
      if (requestRef.current === controller) requestRef.current = null
    }
  }

  const previewButtonText = workspace.busy === 'ocr'
    ? '正在逐图识别…'
    : workspace.busy === 'preview'
      ? '正在生成预览…'
      : workspace.mode === 'ocr'
        ? '识别图片文字并预览'
        : '预览补充内容'

  return (
    <div className={embedded ? 'materials-page materials-page-embedded' : 'page-shell materials-page'}>
      {embedded ? (
        /* 嵌入数据导入页时页签已表达「内容补全」，标题省略；
           说明小字与信任徽章并为一行，省下标题高度 */
        <header className="materials-page-header materials-page-header-slim">
          <p className="materials-page-subtitle">
            为已有笔记补充正文或识别图片文字，不会创建新笔记，也不会修改阅读、点赞等表现数据。
          </p>
          <span className="materials-trust-label">只更新已有笔记</span>
        </header>
      ) : (
      <header className="materials-page-header">
        <div>
          <h1 className="materials-page-title">材料补充</h1>
          <p className="materials-page-subtitle">
            为已有笔记补充正文或识别图片文字。保存前会先展示预览，确认无误后才会更新。
          </p>
        </div>
        <span className="materials-trust-label">只更新已有笔记</span>
      </header>
      )}

      <section className="materials-target-card" aria-labelledby="materials-target-title">
        <div className="materials-section-heading">
          <div>
            <h2 id="materials-target-title">选择要补充的笔记</h2>
            <p className="materials-heading-help">先选择账号，再选择具体笔记。请核对标题和发布时间，避免补错内容。</p>
          </div>
          <span className="materials-step-label">请确认材料将补充到正确的笔记</span>
        </div>
        <div className="materials-picker-grid">
          <div className="materials-picker-field">
            <label htmlFor="materials-account-select">当前账号</label>
            <SearchableSelect
              id="materials-account-select"
              label="当前账号"
              value={accountId || ''}
              options={[...(accountId ? [{ value: '', label: '清空当前账号' }] : []), ...accounts.map(account => ({ value: account.id, label: account.name }))]}
              onChange={handleAccountSelect}
              placeholder="选择账号"
              searchPlaceholder="搜索账号"
              emptyText="未找到匹配账号"
              disabled={Boolean(workspace.busy)}
            />
          </div>
          <div className="materials-picker-field materials-note-picker">
            <label htmlFor="materials-note-select">已有笔记</label>
            <SearchableSelect
              key={accountId || 'no-account'}
              triggerRef={notePickerRef}
              id="materials-note-select"
              label="已有笔记"
              value={workspace.noteId || ''}
              options={[...(workspace.noteId ? [{ value: '', label: '清空已选笔记' }] : []), ...notes.map(note => ({ value: note.id, label: note.title || '未命名笔记', description: note.publish_date?.slice(0, 10) || '日期缺失', searchText: `${note.id} ${note.publish_date || ''}` }))]}
              onChange={handleNoteSelect}
              placeholder={notesLoading ? '正在加载笔记…' : '选择具体笔记'}
              searchPlaceholder="搜索标题或发布时间"
              emptyText={notes.length ? '未找到匹配笔记' : '该账号暂无笔记'}
              disabled={!accountId || notesLoading || Boolean(workspace.busy)}
            />
          </div>
        </div>
        {notesError && <Banner tone="err">{notesError}</Banner>}
        {!target && !targetState.loading && <_TargetEmpty accountId={accountId} notesLoading={notesLoading} noteCount={notes.length} />}
        {targetState.loading && <div className="materials-target-skeleton"><Skeleton width={14} height={14} /><span>正在读取笔记和材料状态…</span></div>}
        {targetState.error && <Banner tone="err">{targetState.error}</Banner>}
        {target && (
          <div className="materials-target-lock" aria-label="当前补充笔记">
            <dl className="materials-target-summary">
              <div className="materials-target-item">
                <dt>标题</dt>
                <dd><strong className="materials-target-title" title={target.title}>{target.title}</strong></dd>
              </div>
              <div className="materials-target-item">
                <dt>发布时间</dt>
                <dd><time dateTime={target.publish_at || target.publish_date || undefined}>{targetPublishTime}</time></dd>
              </div>
              <div className="materials-target-item">
                <dt>材料等级</dt>
                <dd><span className="materials-target-level"><_MaterialLevelHelp>{materialLevelLabel(evidence?.materialLevel)}</_MaterialLevelHelp></span></dd>
              </div>
            </dl>
            <small className="materials-target-detail">详细信息：账号 ID {target.account_id} · 笔记 ID {target.note_id}</small>
          </div>
        )}
      </section>

      {target && <_MaterialStatus evidence={evidence} />}

      <section className="materials-workspace" aria-labelledby="materials-method-title">
        <div className="materials-section-heading">
          <div>
            <h2 id="materials-method-title">一次处理一种材料</h2>
          </div>
          {selectedAccount && <span className="materials-step-label">{target ? `${selectedAccount.name} · ${target.title}` : selectedAccount.name}</span>}
        </div>
        {target ? (
          <>
            <div className="materials-mode-tabs" role="tablist" aria-label="材料补充方式">
              {MATERIAL_MODES.map(mode => (
                <button
                  type="button"
                  role="tab"
                  aria-selected={workspace.mode === mode.key}
                  className="ui-seg__item"
                  key={mode.key}
                  disabled={Boolean(workspace.busy)}
                  onClick={() => resetCurrentOperation(mode.key)}
                >
                  {mode.label}
                </button>
              ))}
            </div>
            <div className="materials-operation-panel">
              {workspace.mode === 'manual' && <_ManualOperation workspace={workspace} updateWorkspace={updateWorkspace} />}
              {workspace.mode === 'structured' && <_StructuredOperation workspace={workspace} onFile={handleStructuredFile} />}
              {workspace.mode === 'ocr' && (
                <_OcrOperation
                  workspace={workspace}
                  onFiles={handleBodyImages}
                  onMove={handleMoveImage}
                  onOwnershipChange={checked => updateWorkspace({ ocrOwnershipConfirmed: checked })}
                />
              )}
              {workspace.error && <Banner tone="err">{workspace.error}</Banner>}
              <div className="materials-operation-actions">
                <div>
                  <span>当前目标</span>
                  <strong>{`${target.account_name} · ${target.title}`}</strong>
                </div>
                <Button
                  variant="primary"
                  loading={workspace.busy === 'preview' || workspace.busy === 'ocr'}
                  loadingText={previewButtonText}
                  onClick={runPreview}
                  disabled={!canStartMaterialPreview(workspace) || Boolean(workspace.preview)}
                >
                  {previewButtonText}
                </Button>
              </div>
            </div>
          </>
        ) : (
          <_WorkspaceEmpty
            loading={Boolean(workspace.noteId && targetState.loading)}
            onChooseNote={handleChooseNote}
            canChooseNote={Boolean(accountId && !notesLoading)}
          />
        )}
      </section>

      {target && (
        <_PreviewPanel
          workspace={workspace}
          currentContent={targetState.data?.note?.content || ''}
          onCancel={() => setWorkspace(current => ({ ...current, preview: null, confirmOpen: false, receipt: null, error: '' }))}
          onConfirm={() => setWorkspace(current => ({ ...current, confirmOpen: true }))}
        />
      )}
      <_ReceiptPanel receipt={workspace.receipt} target={target} />

      <Dialog
        open={workspace.confirmOpen}
        title="确认保存补充内容"
        description="请再次核对账号、笔记和补充内容。保存后会更新这篇笔记。"
        facts={target ? [
          ['账号', target.account_name],
          ['笔记', target.title],
          ['发布时间', targetPublishTime],
        ] : []}
        busy={workspace.busy === 'confirm'}
        onClose={() => setWorkspace(current => ({ ...current, confirmOpen: false }))}
        actions={(
          <>
            <Button variant="secondary" disabled={workspace.busy === 'confirm'} onClick={() => setWorkspace(current => ({ ...current, confirmOpen: false }))}>取消</Button>
            <Button variant="primary" loading={workspace.busy === 'confirm'} loadingText="保存中…" onClick={confirmPreview} disabled={workspace.busy === 'confirm'}>确认保存</Button>
          </>
        )}
      >
        <div className="materials-dialog-body">
          {target ? `详细信息：账号 ID ${target.account_id} · 笔记 ID ${target.note_id}` : ''}
        </div>
      </Dialog>
    </div>
  )
}

function MaterialsPage(props) {
  return <MaterialsWorkspace {...props} />
}

export default MaterialsPage
