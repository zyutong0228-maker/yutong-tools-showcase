import { useEffect, useMemo, useRef, useState } from 'react'
import './WeeklyReportPage.css'
import { Button, Dialog, EmptyState, useToast } from '../../components/ui/index.js'
import ReportEntry from '../../components/weekly/ReportEntry'
import MatrixReportView from '../../components/weekly/MatrixReportView'
import SingleReportView, { SingleReportSettingsPanel } from '../../components/weekly/SingleReportView.jsx'
import GenerationTaskStatus from '../../components/GenerationTaskStatus.jsx'
import { useGenerationTask } from '../../application/useGenerationTask.js'
import { materialConfirmation, previewGeneration, previewReportEdits, saveReportEdits } from '../../application/generation.js'
import { getReport } from '../../application/services.js'
import { buildSingleReportViewModelFromSnapshot } from '../../utils/weeklyReport/singleReportViewModel.js'
import { applySingleReportEdits } from '../../utils/weeklyReport/singleReportPresentation.js'
import { useUnsavedChanges } from '../../routing/UnsavedChangesContext.jsx'

const defaults = { includeNotes: true, includeProblemNotes: true, includeDetail: true, includeActions: true, tone: 'direct' }
const reportFrom = (document, reportId) => document ? { ...document.create, ...document.complete, reportId, status: 'completed' } : null

export default function WeeklyReportPage({ accounts = [], selectedAccount, dataVersion = 0, routePage = 'weekly', routeState = {}, onRouteStateChange, navigatePage }) {
  const toast = useToast()
  const [scope, setScope] = useState(routePage === 'weeklyMatrix' ? 'matrix' : 'single')
  const [accountId, setAccountId] = useState(routeState.accountId || selectedAccount || accounts[0]?.id || null)
  const [accountIds, setAccountIds] = useState(routeState.accountIds?.length ? routeState.accountIds : accounts.map(a => a.id))
  const accountSelectionInitialized = useRef(accounts.length > 0 || Boolean(routeState.accountIds?.length))
  const [periodMode, setPeriodMode] = useState(routeState.period === 'custom' ? 'custom' : routeState.period === '30d' ? 'month' : 'week')
  const [from, setFrom] = useState(routeState.from || '')
  const [to, setTo] = useState(routeState.to || '')
  const [settings, setSettings] = useState(defaults)
  const [configDirty, setConfigDirty] = useState(false)
  const [mode, setMode] = useState('local')
  const [preview, setPreview] = useState(null)
  const [confirmation, setConfirmation] = useState(null)
  const [report, setReport] = useState(null)
  const [view, setView] = useState(Boolean(routeState.reportId || routeState.taskId))
  const [version, setVersion] = useState('local')
  const [overlay, setOverlay] = useState('')
  const [editing, setEditing] = useState(false)
  const [edits, setEdits] = useState({})
  const [saving, setSaving] = useState(false)
  const [draftMarkdown, setDraftMarkdown] = useState(null)
  const [notice, setNotice] = useState('')
  const saveRequest = useRef(null)
  const pendingCommand = useRef(null)
  const ids = useMemo(() => scope === 'matrix' ? accountIds : accountId ? [Number(accountId)] : [], [scope, accountIds, accountId])
  const generation = useGenerationTask(scope, ids)
  const { task, busy, load: loadTask } = generation
  const taskId = task?.taskId
  const savedCommand = JSON.stringify(task?.command || null)
  const configKey = JSON.stringify({ scope, ids, periodMode, from, to, settings })
  const latestConfig = useRef(configKey)
  latestConfig.current = configKey
  const dirty = Object.keys(edits).length > 0
  const settingsDialog = useRef(null)
  useEffect(() => {
    const dialog = settingsDialog.current
    if (overlay === 'settings' && dialog && !dialog.open) dialog.showModal()
    if (!overlay && dialog?.open) dialog.close()
  }, [overlay])
  useUnsavedChanges('weekly-report', dirty || (configDirty && (!view || overlay === 'settings')))
  const command = useMemo(() => ({ requestId: crypto.randomUUID(), kind: scope, mode: 'local', accountIds: ids,
    period: { mode: periodMode, timezone: 'Asia/Shanghai', ...(from ? { dateFrom: from } : {}), ...(to ? { dateTo: to } : {}) },
    configuration: settings,
  }), [scope, ids, periodMode, from, to, settings])
  useEffect(() => {
    setPreview(null)
    setConfirmation(null)
    if (!ids.length || (scope === 'matrix' && ids.length < 2)) return
    const controller = new AbortController()
    previewGeneration(command, controller.signal).then(setPreview).catch(err => {
      if (!controller.signal.aborted) setNotice(err.userMessage || err.message)
    })
    return () => controller.abort()
  }, [command, dataVersion, ids.length, scope])
  useEffect(() => {
    if (!accountId && selectedAccount) setAccountId(selectedAccount)
    if (!accountSelectionInitialized.current && accounts.length) {
      accountSelectionInitialized.current = true
      setAccountIds(accounts.map(a => a.id))
    }
  }, [selectedAccount, accounts, accountId])
  useEffect(() => {
    if (!routeState.reportId) return
    const controller = new AbortController()
    getReport(routeState.reportId, { signal: controller.signal }).then(value => {
      setReport(value); setView(true); setScope(value.reportType); setVersion(value.generationMode)
      setEdits({}); setEditing(false)
      setSettings(Object.fromEntries(Object.entries(defaults).map(([key, fallback]) => [key, value.contentSnapshot.display?.settings?.[key] ?? fallback])))
      setPeriodMode(value.period.preset === '30d' ? 'month' : value.period.preset === '7d' ? 'week' : 'custom')
      setFrom(value.period.dateFrom); setTo(value.period.dateTo)
      setAccountId(value.accountScope.accounts[0]?.id)
      if (value.reportType === 'matrix') setAccountIds(value.accountScope.accounts.map(a => a.id))
    }).catch(err => { if (!controller.signal.aborted) setNotice(err.userMessage || err.message) })
    return () => controller.abort()
  }, [routeState.reportId])
  useEffect(() => {
    if (routeState.taskId && routeState.taskId !== taskId) loadTask(routeState.taskId).catch(() => {})
  }, [routeState.taskId, loadTask, taskId])
  useEffect(() => {
    if (!taskId || routeState.taskId !== taskId) return
    const saved = JSON.parse(savedCommand)
    setSettings(Object.fromEntries(Object.entries(defaults).map(([key, fallback]) => [key, saved.configuration?.[key] ?? fallback])))
    setPeriodMode(saved.period.mode)
    setFrom(saved.period.dateFrom || ''); setTo(saved.period.dateTo || '')
  }, [taskId, savedCommand, routeState.taskId])
  const linkedTask = task && (!report || [task.localReportId, task.reportId].includes(report.reportId))
  const localReport = reportFrom(task?.local?.document, task?.localReportId)
  const resultReport = reportFrom(task?.result?.document, task?.reportId)
  const taskMatchesRoute = task && (!routeState.taskId || task.taskId === routeState.taskId)
  const displayed = report || (view && taskMatchesRoute ? (version === 'ai' && task.status === 'succeeded' && task.mode === 'ai' ? resultReport : localReport) : null)
  const singleModel = useMemo(() => displayed?.reportType === 'single'
    ? applySingleReportEdits(buildSingleReportViewModelFromSnapshot(displayed), edits) : null, [displayed, edits])
  const matrixReport = useMemo(() => {
    if (displayed?.reportType !== 'matrix') return null
    const copy = structuredClone(displayed.contentSnapshot.report)
    if (edits.conclusion !== undefined) copy.conclusion = edits.conclusion
    copy.nextActions?.forEach((action, i) => {
      for (const [label, field] of [['title', 'direction'], ['description', 'description'], ['example', 'example']]) {
        const key = `action:local-action-${i}:${label}`
        if (edits[key] !== undefined) action[field] = edits[key]
      }
    })
    return copy
  }, [displayed, edits])
  useEffect(() => {
    setDraftMarkdown(null)
    if (!dirty || !displayed?.reportId) return
    let active = true
    previewReportEdits(displayed.reportId, edits).then(value => { if (active) setDraftMarkdown(value.markdown) })
      .catch(err => { if (active) setNotice(err.userMessage || err.message) })
    return () => { active = false }
  }, [displayed?.reportId, edits, dirty])
  const markdown = dirty ? draftMarkdown : displayed?.contentSnapshot.markdown || ''
  const configure = setter => value => { setConfigDirty(true); setter(value) }
  const patch = key => value => { setConfigDirty(true); setSettings(current => ({ ...current, [key]: value })) }
  const editText = (key, value) => { saveRequest.current = null; setEdits(current => ({ ...current, [key]: value })) }
  const clearDraft = () => !dirty || window.confirm('当前有未保存内容，离开后将丢失。是否继续？')
  const back = () => {
    if (!clearDraft()) return
    setView(false); setEditing(false); setEdits({}); setOverlay('')
    onRouteStateChange?.({ reportId: '', taskId: '' })
  }
  const showTask = async id => {
    if (!clearDraft()) return
    const value = await generation.load(id)
    setReport(null); setView(true); setEditing(false); setEdits({})
    setVersion(value.mode === 'ai' && value.status === 'succeeded' ? 'ai' : 'local')
    onRouteStateChange?.({ reportId: '', taskId: id })
  }
  const submit = async value => {
    setConfirmation(null)
    try {
      pendingCommand.current = value
      const accepted = await generation.start(value)
      if (!accepted || latestConfig.current !== configKey) return
      pendingCommand.current = null
      setConfigDirty(false); setOverlay('')
      setReport(null); setEdits({}); setEditing(false); setView(true); setVersion(value.mode)
      navigatePage?.(scope === 'single' ? 'weeklySingle' : 'weeklyMatrix', {
        allowDirty: true, accountId: accountId, accountIds: scope === 'matrix' ? accountIds : [], taskId: accepted.taskId, reportId: '',
        period: periodMode === 'month' ? '30d' : periodMode === 'week' ? '7d' : 'custom', from, to,
      })
    } catch (err) { setNotice(err.userMessage || err.message) }
  }
  const generate = async ai => {
    if (busy || !clearDraft()) return
    const next = { ...command, requestId: crypto.randomUUID(), mode: ai ? 'ai' : 'local',
      sourceReportId: displayed?.reportId || null, sourceTaskId: linkedTask ? task.taskId : null,
      configuration: { ...settings, aiMode: displayed ? (displayed.generationMode === 'ai' ? 'regenerate' : 'optimize') : 'direct_generate' } }
    if (!ai) { await submit(next); return }
    try {
      const fresh = await previewGeneration(next)
      if (latestConfig.current !== configKey) return
      setPreview(fresh)
      if (!fresh.aiAllowed) { setNotice('当前没有可分析笔记，请补充数据或生成本地版。'); return }
      setOverlay('')
      setConfirmation({ command: { ...next, confirmed: true, acceptLimited: true, preflightDigest: fresh.digest }, preview: fresh })
    } catch (err) { setNotice(err.userMessage || err.message) }
  }
  const finishEdit = async () => {
    if (!editing) { setEditing(true); return }
    if (!dirty) { setEditing(false); return }
    setSaving(true)
    try {
      saveRequest.current ||= crypto.randomUUID()
      const saved = await saveReportEdits(displayed.reportId, edits, saveRequest.current)
      setReport(saved); setEdits({}); setEditing(false); toast({ message: '已另存新版本，原报告保持不变', tone: 'ok' })
      onRouteStateChange?.({ reportId: saved.reportId, taskId: '' })
    } catch (err) { setNotice(err.userMessage || err.message) }
    finally { setSaving(false) }
  }
  const exportMarkdown = async () => dirty ? (await previewReportEdits(displayed.reportId, edits)).markdown : markdown
  const copy = async () => {
    try { await navigator.clipboard.writeText(await exportMarkdown()); toast({ message: '已复制报告', tone: 'ok' }) }
    catch { setNotice('复制失败，可下载Markdown文件') }
  }
  const download = async () => {
    try {
    const content = await exportMarkdown()
    const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url; anchor.download = `${displayed.title}-${displayed.period.dateTo}.md`; anchor.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    toast({ message: '已开始下载Markdown', tone: 'ok' })
    } catch (err) { setNotice(err.userMessage || err.message) }
  }
  const switchVersion = next => {
    if (!linkedTask) { setNotice('此历史报告没有可切换的关联任务，请从历史记录选择对应版本。'); return }
    if (!clearDraft()) return
    setEdits({}); setEditing(false); setReport(null); setVersion(next)
    onRouteStateChange?.({ reportId: '', taskId: task?.taskId || '' })
  }
  const entry = <ReportEntry embedded={view} scopeLocked={view} accounts={accounts} singleReportAccountId={accountId} setSingleReportAccountId={configure(value => setAccountId(Number(value)))}
      timeRange={periodMode} setTimeRange={configure(setPeriodMode)} customStart={from} setCustomStart={configure(setFrom)} customEnd={to} setCustomEnd={configure(setTo)}
      reportScope={scope} setReportScope={configure(setScope)} matrixIncludedAccountIds={accountIds}
      onMatrixAccountIdsChange={configure(setAccountIds)} tone={settings.tone} setTone={patch('tone')}
      generationMode={mode} setGenerationMode={configure(setMode)} includeNotes={settings.includeNotes} setIncludeNotes={patch('includeNotes')}
      includeProblemNotes={settings.includeProblemNotes} setIncludeProblemNotes={patch('includeProblemNotes')}
      includeActions={settings.includeActions} setIncludeActions={patch('includeActions')} includeDetail={settings.includeDetail} setIncludeDetail={patch('includeDetail')}
      reportPeriodLabel={preview?.period?.label || '请先选择账号'} dataAnchorLabel={preview?.window?.anchor || ''}
      missingPublishDateCount={preview?.missingPublishDateCount || 0} materialSummary={preview?.materialSummary || { total: 0, reliableBody: 0, reliableCover: 0 }}
      onGenerateLocal={() => generate(false)} onGenerateAI={() => generate(true)} generating={busy}
      onOpenHistory={() => navigatePage?.('reportHistory')} />
  const inlineMatrixFailure = Boolean(view && matrixReport && linkedTask && task?.mode === 'ai' && task.status === 'failed' && !generation.error)
  const taskStatus = <GenerationTaskStatus compact inline={inlineMatrixFailure} showCompleted={view} generation={{ ...generation, task: displayed && !linkedTask && !busy ? null : task }} onSelect={showTask}
    resultVisible={Boolean(view && displayed && linkedTask && (task?.mode !== 'ai' || displayed.generationMode === 'ai'))}
    onRetry={() => generate(task?.mode === 'ai')} onHistory={() => navigatePage?.('reportHistory')} />
  return <div className="weekly-page-v2" data-report-id={displayed?.reportId || undefined}>
    {notice && <div className="ui-banner ui-banner--warn weekly-no-print" role="status"><div className="ui-banner__body"><span>{notice}</span></div></div>}
    {!inlineMatrixFailure && taskStatus}
    {pendingCommand.current && <section className="ui-banner ui-banner--warn weekly-retry-banner weekly-no-print" role="alert">
      <div className="ui-banner__body"><strong className="ui-banner__title">任务状态需要核对</strong></div>
      <div className="ui-banner__actions"><Button type="button" size="sm" onClick={() => submit(pendingCommand.current)}>核对并重试同一请求（不会新建AI请求）</Button></div>
    </section>}
    {!view && entry}
    {view && !displayed && <EmptyState
      kind={task && ['failed', 'cancelled', 'interrupted'].includes(task.status) ? 'error' : 'noData'}
      title={task && ['failed', 'cancelled', 'interrupted'].includes(task.status) ? '本次任务暂无可查看的报告，可返回配置或从报告历史核对。' : '正在恢复报告；任务受理后即可关闭页面。'}
      action={<Button type="button" onClick={back}>返回配置</Button>}
    />}
    {view && singleModel && <SingleReportView viewModel={singleModel} editable={!busy}
      editing={editing} saving={saving} savedStatus={displayed?.reportId && !dirty && !saving ? (busy ? '本地版已保存' : '已保存') : ''} onEdit={editText} onToggleEdit={finishEdit} onCopy={copy} onExport={download}
      onPrint={() => window.print()} onBack={back} onHistory={() => navigatePage?.('reportHistory')} onSettings={() => setOverlay('settings')}
      onRegenerate={() => generate(displayed.generationMode === 'ai')} onGenerateAi={() => generate(true)}
      hasAiReport={linkedTask && task?.mode === 'ai' && task?.status === 'succeeded'} aiBusy={busy}
      headerActions={<><button type="button" aria-pressed={displayed.generationMode === 'local'} disabled={busy || !linkedTask || !localReport} onClick={() => switchVersion('local')}>本地版</button>
        <button type="button" aria-pressed={displayed.generationMode === 'ai'} disabled={busy || !linkedTask || task?.mode !== 'ai' || task?.status !== 'succeeded'} onClick={() => switchVersion('ai')}>AI 版</button></>} />}
    {view && matrixReport && <>
      <MatrixReportView selectedAccountCount={displayed.accountScope?.accounts?.length} accountScope={displayed.accountScope} report={matrixReport}
        statusNotice={inlineMatrixFailure ? taskStatus : null}
        key={displayed.reportId} factsSnapshot={displayed.factsSnapshot}
        viewEdits={{ ...displayed.contentSnapshot.viewEdits, ...edits }}
        serverDocument={displayed.reportSchemaVersion === 2 ? { ...displayed.contentSnapshot, viewEdits: { ...displayed.contentSnapshot.viewEdits, ...edits } } : null}
        editable={!busy} editing={editing} saving={saving} savedStatus={displayed?.reportId && !dirty && !saving ? '已保存' : ''}
        onToggleEdit={finishEdit} onCopy={copy} onExport={download} onSettings={() => { setMode(displayed.generationMode === 'ai' ? 'ai-direct' : 'local'); setOverlay('settings') }}
        canSwitchLocal={Boolean(linkedTask && localReport)} canSwitchAi={Boolean(linkedTask && task?.mode === 'ai' && task?.status === 'succeeded')}
        editPanel={editing && <section className="weekly-matrix-edit-panel weekly-no-print" aria-label="编辑矩阵报告文字">
        {(displayed.contentSnapshot.blocks || [{ id: 'conclusion', text: matrixReport.conclusion, editable: true }]).filter(block => block.editable).map(block => <label className="weekly-matrix-edit-field" key={block.id}>
          {block.id === 'conclusion' ? '整体判断' : '行动建议'}<textarea className="ui-input ui-input--area" aria-label={block.id === 'conclusion' ? '整体判断' : `行动建议 ${block.id.split(':')[1]} ${block.id.split(':')[2]}`} value={edits[block.id] ?? block.text} onChange={event => editText(block.id, event.target.value)} />
        </label>)}
      </section>}
        frozenMarkdown={markdown} exportPending={dirty && draftMarkdown === null} aiReport={displayed.generationMode === 'ai' ? markdown : linkedTask && task?.mode === 'ai' && task?.status === 'succeeded' ? resultReport?.contentSnapshot.markdown : null}
        aiTrust={displayed.contentSnapshot.aiTrust} activeVersion={displayed.generationMode} aiOptimizing={busy}
        periodLabel={displayed.period.label} onBack={back}
        onSwitchVersion={switchVersion} onAiOptimize={() => generate(true)} onOpenHistory={() => navigatePage?.('reportHistory')} />
    </>}
    {view && displayed?.contentSnapshot.legacyMarkdown && <details className="weekly-legacy-markdown"><summary>旧版本原文（历史记录，未重新核验）</summary><pre className="weekly-legacy-markdown-pre">{displayed.contentSnapshot.legacyMarkdown}</pre></details>}
    <Dialog open={overlay === 'settings' && scope === 'matrix'} title="重新生成设置"
      description="调整后重新生成才会生效；当前报告保持原有快照。" wide onClose={() => setOverlay('')}
      actions={<Button type="button" onClick={() => setOverlay('')}>关闭设置</Button>}>
      <div className="weekly-matrix-settings">{entry}</div>
    </Dialog>
    <Dialog open={overlay === 'settings' && scope !== 'matrix'} title="重新生成设置"
      description="调整后按新设置生成报告，当前报告在生成成功前保持不变。" wide onClose={() => setOverlay('')}
      actions={<Button type="button" onClick={() => setOverlay('')}>关闭设置</Button>}>
      {overlay === 'settings' && scope !== 'matrix' && <div className="weekly-single-settings">
        <SingleReportSettingsPanel timeRange={periodMode} customStart={from} customEnd={to}
          onTimeRangeChange={configure(setPeriodMode)} onCustomStartChange={configure(setFrom)} onCustomEndChange={configure(setTo)}
          rangeState={value => ({ active: value === periodMode, current: value === periodMode, disabled: busy })}
          {...settings} onIncludeNotesChange={patch('includeNotes')} onIncludeProblemNotesChange={patch('includeProblemNotes')}
          onIncludeDetailChange={patch('includeDetail')} onIncludeActionsChange={patch('includeActions')} onToneChange={patch('tone')}
          busy={busy} dataHint={preview?.period.label || ''} aiError={generation.error} draftChanged={configDirty}
          aiActive={displayed?.generationMode === 'ai'} onGenerateAi={() => generate(true)} onGenerateLocal={() => generate(false)} />
      </div>}
    </Dialog>
    <Dialog open={Boolean(confirmation)} title="确认生成AI分析" description={confirmation ? materialConfirmation(confirmation.preview) : ''}
      busy={busy} onClose={() => setConfirmation(null)}
      actions={<><Button type="button" disabled={busy} onClick={() => setConfirmation(null)}>先用本地版 / 补材料</Button><Button type="button" variant="primary" disabled={busy} onClick={() => submit(confirmation.command)}>确认调用AI</Button></>}>
      <span className="weekly-ai-confirmation" hidden />
    </Dialog>
  </div>
}
