import _MaterialLevelHelp from "../MaterialLevelHelp.jsx"
import { useEffect, useId, useRef, useState } from 'react'
import { formatSingleMetric as metric, readingShare, singleInsightPresentation, singleMaterialSummary, singleCandidatePresentation, singleNoteAnalysisSections, singleEvidencePresentation, singleAiNotePresentation, sortSingleArticles } from '../../utils/weeklyReport/singleReportPresentation.js'
import { Icon } from '../ui/index.js'
import './SingleReportView.css'

export function SingleReportSettingsPanel({
  timeRange,
  customStart,
  customEnd,
  onTimeRangeChange,
  onCustomStartChange,
  onCustomEndChange,
  rangeState,
  includeNotes,
  includeProblemNotes,
  includeDetail,
  includeActions,
  onIncludeNotesChange,
  onIncludeProblemNotesChange,
  onIncludeDetailChange,
  onIncludeActionsChange,
  tone,
  onToneChange,
  dataHint,
  busy,
  aiError,
  draftChanged,
  aiActive,
  onGenerateAi,
  onGenerateLocal,
}) {
  return (
    <aside className="weekly-config-panel weekly-no-print">
      <div className="weekly-config-section">
        <h4 className="weekly-config-section-title">时间范围</h4>
        <div className="weekly-config-group">
          <div className="weekly-config-radios">
            {['week', 'month', 'custom'].map(range => {
              const state = rangeState(range)
              return (
                <button key={range} type="button" className={`weekly-radio ${state.active ? 'active' : ''} ${state.current ? 'current' : ''}`} aria-pressed={state.active} disabled={state.disabled} onClick={() => onTimeRangeChange(range)}>
                  <span>{range === 'week' ? '近一周' : range === 'month' ? '近一月' : '自定义'}</span>
                  {state.current && <small>当前报告</small>}
                </button>
              )
            })}
          </div>
          {timeRange === 'custom' && (
            <div className="weekly-config-dates">
              <input type="date" className="input ui-input" value={customStart} onChange={event => onCustomStartChange(event.target.value)} />
              <span>至</span>
              <input type="date" className="input ui-input" value={customEnd} onChange={event => onCustomEndChange(event.target.value)} />
            </div>
          )}
          <p className="weekly-config-hint">{dataHint}</p>
        </div>
      </div>

      <div className="weekly-config-section">
        <h4 className="weekly-config-section-title">内容模块</h4>
        <label className="weekly-config-checkbox ui-check disabled"><input type="checkbox" checked disabled /><span>关键数据</span><span className="weekly-config-required">必选模块</span></label>
        <label className="weekly-config-checkbox ui-check"><input type="checkbox" checked={includeNotes} onChange={event => onIncludeNotesChange(event.target.checked)} /><span>TOP 内容复盘</span></label>
        <label className="weekly-config-checkbox ui-check"><input type="checkbox" checked={includeProblemNotes} onChange={event => onIncludeProblemNotesChange(event.target.checked)} /><span>问题内容</span></label>
        <label className="weekly-config-checkbox ui-check"><input type="checkbox" checked={includeDetail} onChange={event => onIncludeDetailChange(event.target.checked)} /><span>单篇拆解</span></label>
        <label className="weekly-config-checkbox ui-check"><input type="checkbox" checked={includeActions} onChange={event => onIncludeActionsChange(event.target.checked)} /><span>下周执行清单</span></label>
      </div>

      <div className="weekly-config-section">
        <h4 className="weekly-config-section-title">语气风格</h4>
        <div className="weekly-config-group">
          <select className="select ui-input" value={tone} onChange={event => onToneChange(event.target.value)}>
            <option value="direct">直接复盘</option>
            <option value="professional">专业分析</option>
            <option value="encouraging">鼓励型</option>
            <option value="boss">老板汇报</option>
            <option value="checklist">执行清单</option>
          </select>
          <p className="weekly-config-hint">
            {tone === 'professional' && '按数据、证据和建议组织分析'}
            {tone === 'encouraging' && '保留事实边界，用积极语气表达改进方向'}
            {tone === 'direct' && '语言简洁、直观，聚焦数据结论与改进方向'}
            {tone === 'boss' && '结论先行，突出业务价值与关键成果'}
            {tone === 'checklist' && '以清单形式呈现，便于执行和跟进'}
          </p>
        </div>
      </div>

      <div className="weekly-config-section weekly-config-ai-section">
        <h4 className="weekly-config-section-title">生成操作</h4>
        {draftChanged && <div className="weekly-config-change-note ui-banner ui-banner--info" role="status"><div className="ui-banner__body"><strong>设置已修改</strong><span>当前报告会保留，生成成功后再替换。</span></div></div>}
        {!aiActive && onGenerateLocal && <button type="button" className="ui-btn ui-btn--secondary" disabled={busy} onClick={onGenerateLocal}>按设置重新生成本地版</button>}
        <button type="button" className="ui-btn ui-btn--primary" disabled={busy} onClick={onGenerateAi}>
          {busy ? '生成中…' : aiError ? '重新尝试 AI 生成' : aiActive ? '重新生成 AI 周报' : draftChanged ? '用新设置生成 AI 周报' : '生成 AI 周报'}
        </button>
        <p className="weekly-config-hint">生成成功后留在当前工作台，历史快照同步保存。</p>
      </div>
    </aside>
  )
}

function _Icon({ type = 'chart' }) {
  const paths = {
    edit: <><path d="m16 3 5 5-12 12-6 1 1-6Z" /><path d="m14 5 5 5" /></>,
    download: <><path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5" /></>,
    arrow: <path d="M4 12h16m-6-6 6 6-6 6" />,
    spark: <path d="m12 3 3 6 6 3-6 3-3 6-3-6-6-3 6-3Z" />,
    alert: <><path d="m12 3 10 18H2Z" /><path d="M12 9v5m0 3v.1" /></>,
    target: <><circle cx="12" cy="12" r="9" /><circle cx="12" cy="12" r="5" /><circle cx="12" cy="12" r="1" /></>,
    chart: <path d="M4 20V10m8 10V4m8 16v-7" />,
    eye: <><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z" /><circle cx="12" cy="12" r="3" /></>,
    chat: <path d="M21 11a8 8 0 0 1-8 8H5l-3 3V11a9.5 9.5 0 0 1 19 0Z" />,
    file: <><path d="M14 2H5v20h14V7Z" /><path d="M14 2v5h5M8 12h8M8 16h6" /></>,
    percent: <><path d="m5 19 14-14" /><circle cx="6" cy="6" r="3" /><circle cx="18" cy="18" r="3" /></>,
    copy: <><rect x="8" y="8" width="13" height="13" rx="2" /><path d="M16 8V3H3v13h5" /></>,
  }
  return <svg className="sr-icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">{paths[type] || paths.chart}</svg>
}

function _Text({ value, field, label, editing, onEdit, empty = '当前材料不足，暂无可确认的分析。' }) {
  return editing
    ? <textarea className="sr-edit" aria-label={label} value={value || ''} onChange={event => onEdit?.(field, event.target.value)} />
    : <p className="sr-copy"><_MaterialLevelHelp>{value || empty}</_MaterialLevelHelp></p>
}

function _Card({ title, subtitle, icon = 'chart', className = '', tools, children }) {
  return <section className={`sr-card ${className}`}>
    <div className="sr-card-head"><div><h2><_Icon type={icon} />{title}</h2>{subtitle && <p className="sr-muted">{subtitle}</p>}</div>{tools}</div>
    {children}
  </section>
}

function _NoteHeading({ note, accountName }) {
  return <div className="sr-note-heading"><div><p className="sr-account">{accountName}</p><h3>{note.title}</h3></div><div className="sr-note-metrics"><span><_Icon type="eye" />阅读 <b>{metric(note.views)}</b></span><span><_Icon type="chat" />互动 <b>{metric(note.interactions)}</b></span></div></div>
}

export function EvidenceDrawerContent({ model, editing, onEdit }) {
  const [metricId, setMetricId] = useState('')
  const definitionId = useId()
  const returnFocus = useRef(null)
  const definitionRef = useRef(null)
  useEffect(() => {
    if (metricId) definitionRef.current?.scrollIntoView({ block: 'nearest' })
  }, [metricId])
  const presentation = singleEvidencePresentation(model)
  const selected = presentation.cards.find(card => card.id === metricId)
  return <>
    <section className="sr-scope-range" aria-label="统计范围">
      <dl><div><dt>统计周期</dt><dd>{model.periodLabel}</dd></div><div><dt>统计对象</dt><dd>{model.accountName} · {presentation.scope}</dd></div></dl>
      <p>阅读与互动是这些笔记的累计指标，不代表本周新增；没有可比上期数据时，不判断增长。</p>
    </section>
    <section className="sr-scope-stats" aria-label="指标速查">
      <h3>指标速查</h3>
      <div className="sr-scope-grid">{presentation.cards.map(card => <button type="button" className="sr-scope-card" key={card.id} id={definitionId + '-' + card.id} aria-label={card.label + ' ' + card.value + '，查看统计说明'} aria-expanded={selected?.id === card.id} aria-controls={definitionId}
        onClick={event => { returnFocus.current = event.currentTarget; setMetricId(selected?.id === card.id ? '' : card.id) }}>
        <span className="sr-scope-label">{card.label}<span aria-hidden="true">ⓘ</span></span><strong>{card.value}</strong><small>{card.foot}</small>
      </button>)}</div>
      <section ref={definitionRef} id={definitionId} className="sr-scope-definition" aria-live="polite" aria-atomic="true" aria-labelledby={selected ? definitionId + '-' + selected.id : undefined} hidden={!selected}>
        <div><h4>{selected?.title}</h4><button type="button" className="sr-scope-collapse" aria-label="收起统计说明" onClick={() => { setMetricId(''); returnFocus.current?.focus() }}>收起</button></div>
        <p>{selected?.formula}</p><p className="sr-scope-note">{selected?.note}</p>
      </section>
    </section>
    <section className="sr-scope-material" aria-label="材料覆盖与判断限制">
      <h3>材料覆盖与判断限制</h3>
      <dl>{presentation.material.map(item => <div key={item.label}><dt>{item.label}</dt><dd>{item.count == null ? '暂未记录' : <><strong>{item.count}</strong> / {item.total} 篇</>}</dd></div>)}</dl>
      <p>{presentation.materialNote}</p>
      {(model.limitations || []).map((text, index) => <p key={index}><_MaterialLevelHelp>{text}</_MaterialLevelHelp></p>)}
    </section>
    <details className="sr-scope-source" open={editing || undefined}><summary>{editing ? '编辑原始统计说明' : '查看报告原始说明'}</summary><_Text value={model.keyDataSummary} field="keyDataSummary" label="关键数据与统计口径" editing={editing} onEdit={onEdit} /></details>
  </>
}

function _LocalCandidateCard({ note, model, editing, onEdit, showDetail }) {
  const presentation = singleCandidatePresentation(note, model)
  return <article className="sr-review-candidate">
    <div className="sr-review-candidate-title">
      <h3>{note.title}</h3>
      <span>{note.publishDate ? note.publishDate.slice(5).replace('-', '.') : ''}{!showDetail && `${note.publishDate ? ' · ' : ''}阅读 ${metric(note.views)}`}</span>
    </div>
    {showDetail && <>
      <dl className="sr-candidate-summary weekly-no-print">
        <div><dt>数据概况</dt><dd className="sr-candidate-metrics">
          <span>阅读 <b>{metric(note.views)}</b><small>账号平均阅读 {presentation.averageViews}</small></span>
          <span>互动率 <b>{presentation.engagement}</b><small>账号加权互动率 {presentation.averageEngagement}</small></span>
        </dd></div>
        <div><dt>{presentation.materialLabel}</dt><dd><_MaterialLevelHelp>{presentation.materialText}</_MaterialLevelHelp></dd></div>
        <div className="sr-candidate-first-action"><dt>先做什么</dt><dd>{presentation.firstAction}</dd></div>
      </dl>
      <details className="sr-review-evidence" open={editing || undefined}>
        <summary><span className="sr-evidence-show">查看完整依据</span><span className="sr-evidence-hide">收起完整依据</span></summary>
        {editing ? <>
          <h4>原始判断</h4><_Text value={note.problemAnalysis} field={`note:${note.id}:problemAnalysis`} label={`${note.title} · 问题判断`} editing onEdit={onEdit} />
          <h4>建议先核对</h4><_Text value={note.suggestion} field={`note:${note.id}:suggestion`} label={`${note.title} · 修改建议`} editing onEdit={onEdit} />
        </> : <div className="sr-candidate-evidence-sections">
          {presentation.evidenceSections.map((section, index) => <section key={index}><h4>{section.label}</h4><p className="sr-copy"><_MaterialLevelHelp>{section.text}</_MaterialLevelHelp></p></section>)}
          {presentation.followUpSteps.length > 0 && <section><h4>后续核对</h4><ul>{presentation.followUpSteps.map((text, index) => <li key={index}><_MaterialLevelHelp>{text}</_MaterialLevelHelp></li>)}</ul></section>}
          {presentation.suggestionText && <section><h4>建议先核对</h4><p className="sr-copy"><_MaterialLevelHelp>{presentation.suggestionText}</_MaterialLevelHelp></p></section>}
        </div>}
      </details>
      <div className="sr-print-candidate-evidence"><p>{note.problemAnalysis}</p><p>{note.suggestion}</p></div>
    </>}
  </article>
}

function _AnalysisSections({ sections }) {
  return <dl className="sr-note-analysis-sections">{sections.map((section, index) => <div key={index} className={section.label ? '' : 'sr-note-analysis-plain'}>
    {section.label && <dt>{section.label}</dt>}
    <dd className="sr-copy">{section.steps?.length ? <ol className="sr-ai-action-steps">{section.steps.map((text, i) => <li key={i}><_MaterialLevelHelp>{text}</_MaterialLevelHelp></li>)}</ol> : <_MaterialLevelHelp>{section.text}</_MaterialLevelHelp>}</dd>
  </div>)}</dl>
}

function _AiNoteReading({ note }) {
  const presentation = singleAiNotePresentation(note)
  return <>
    <section className="sr-analysis"><h4>值得关注的点</h4><_AnalysisSections sections={presentation.content} /></section>
    <section className="sr-analysis"><h4>下一篇怎么做</h4><_AnalysisSections sections={presentation.followUp} /></section>
    {presentation.isTitleMethod ? <details className="sr-topic sr-ai-method" open><summary>标题测试方法 <span>待验证</span></summary><_Text value={note.rewrite.replace(/^标题候选：/, '')} /></details>
      : <section className="sr-analysis sr-topic"><h4>选题方向示例 · 待验证</h4><_Text value={note.rewrite} empty="尚无通过证据校验的选题方向。" /></section>}
  </>
}

export function AiArticleDirectory({ articles, selectedId, onSelect }) {
  const directoryRef = useRef(null)
  const [sticky, setSticky] = useState(false)
  const [order, setOrder] = useState('default')
  const orders = ['default', 'desc', 'asc']
  const orderLabels = { default: '默认顺序', desc: '阅读量从高到低', asc: '阅读量从低到高' }
  const nextOrder = orders[(orders.indexOf(order) + 1) % orders.length]
  const sortLabel = `当前${orderLabels[order]}，点击${nextOrder === 'default' ? '恢复默认顺序' : '按' + orderLabels[nextOrder] + '排序'}`
  useEffect(() => {
    const element = directoryRef.current
    const measure = () => setSticky(element.getBoundingClientRect().height <= window.innerHeight - 32)
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    window.addEventListener('resize', measure)
    measure()
    return () => { observer.disconnect(); window.removeEventListener('resize', measure) }
  }, [])
  return <aside ref={directoryRef} className={`sr-directory weekly-no-print ${sticky ? 'sr-directory-sticky' : ''}`}>
    <div className="sr-directory-head"><strong>全部文章 <small>{articles.length} 篇</small></strong><button type="button" className="sr-directory-sort" data-order={order} aria-label={sortLabel} title={sortLabel} onClick={() => setOrder(nextOrder)}>阅读量 <svg aria-hidden="true" className="sr-sort-arrows" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path className="sr-sort-up" d="M7 20V4m-4 4 4-4 4 4" /><path className="sr-sort-down" d="M17 4v16m-4-4 4 4 4-4" /></svg></button><span className="sr-sort-status" role="status">{orderLabels[order]}</span></div>
    <nav className="sr-note-list" aria-label="文章目录">{sortSingleArticles(articles, order).map(note => <button type="button" key={note.id} aria-pressed={selectedId === note.id} onClick={() => onSelect(note)}><span>{note.publishDate ? note.publishDate.slice(5).replace('-', '.') : '未记录'} {note.isTop ? '· TOP' : ''}</span><strong>{note.title}</strong></button>)}</nav>
  </aside>
}

function _NoteDetail({ note, model, editing, onEdit, tab, setTab, print = false }) {
  if (!note) return <p className="sr-muted">当前周期没有可拆解的文章。</p>
  const isAi = model.mode === 'ai'
  const fields = isAi
    ? [['contentAnalysis', '值得关注的点'], ['followUp', '下一篇怎么做'], ['rewrite', '选题方向示例 · 待验证']]
    : [['dataAnalysis', '数据判断'], ['contentAnalysis', '内容判断'], ['followUp', '后续动作']]
  const ordered = [...model.articles].filter(item => item.views != null).sort((a, b) => b.views - a.views)
  const total = model.articles.reduce((sum, item) => sum + (item.views || 0), 0)
  const complete = model.hasCompleteArticleSnapshot && model.articles.every(item => item.views != null)
  return <>
    {isAi || print ? <_NoteHeading note={note} accountName={model.accountName} /> : <div className="sr-local-note-heading"><h3>{note.title}</h3><div className="sr-note-metrics"><span>{note.publishDate || '发布日期未记录'}</span><span><_Icon type="eye" />阅读 <b>{metric(note.views)}</b></span><span><_Icon type="chat" />互动 <b>{metric(note.interactions)}</b></span></div></div>}
    {isAi && <div className="sr-fact-line"><span>阅读排名 <b>{complete && note.views != null ? `${ordered.findIndex(item => item.id === note.id) + 1} / ${ordered.length}` : '暂无数据'}</b></span><span>阅读占比 <b>{complete && total > 0 ? `${Math.round(note.views / total * 100)}%` : '暂无数据'}</b></span><span>互动率 <b>{note.views > 0 && note.interactions != null ? `${(note.interactions / note.views * 100).toFixed(1)}%` : '暂无数据'}</b></span></div>}
    {!isAi && !print && <div className="sr-detail-tabs weekly-no-print" aria-label="拆解维度">{fields.map(([field, label]) => <button type="button" key={field} aria-pressed={tab === field} onClick={() => setTab(field)}>{label}</button>)}</div>}
    {isAi && !print && !editing ? <_AiNoteReading note={note} /> : fields.filter(([field]) => isAi || print || field === tab).map(([field, label]) => <div className={`sr-analysis ${field === 'rewrite' ? 'sr-topic' : ''} ${!isAi && !print && !editing ? 'sr-structured-analysis' : ''}`} key={field}>
      {(isAi || print) && <h4>{label}</h4>}
      {!isAi && !print && !editing ? <dl className="sr-note-analysis-sections">
        {singleNoteAnalysisSections(note, field).map((section, index) => <div key={index} className={section.label ? '' : 'sr-note-analysis-plain'}>
          {section.label && <dt>{section.label}</dt>}
          <dd className="sr-copy"><_MaterialLevelHelp>{section.text}</_MaterialLevelHelp></dd>
        </div>)}
      </dl> : <_Text value={note[field]} field={`note:${note.id}:${field}`} label={`${note.title} · ${label}`} editing={editing && !print} onEdit={onEdit} empty={field === 'rewrite' ? '尚无通过证据校验的选题方向。' : undefined} />}
    </div>)}
    {isAi ? <details className="sr-judgement sr-ai-note-evidence" open={editing || print}><summary>{print ? '查看判断依据' : <><span className="sr-evidence-show">查看判断依据</span><span className="sr-evidence-hide">收起判断依据</span></>}</summary>{!editing && !print
      ? <_AnalysisSections sections={[...singleAiNotePresentation(note).evidence, ...(note.materialHint ? [{ label: '材料范围', text: note.materialHint }] : [])]} />
      : <><_Text value={note.dataAnalysis} field={`note:${note.id}:dataAnalysis`} label={`${note.title} · 数据判断`} editing={editing && !print} onEdit={onEdit} /><p className="sr-material"><_MaterialLevelHelp>{note.materialHint}</_MaterialLevelHelp></p></>}</details> : <div className="sr-local-material"><p>{singleMaterialSummary(note)}</p>{note.materialHint && <details className="sr-judgement"><summary>材料依据</summary><p><_MaterialLevelHelp>{note.materialHint}</_MaterialLevelHelp></p></details>}</div>}
  </>
}

export default function SingleReportView({
  viewModel, loading = false, editable = false, editing = false, saving = false,
  headerActions, upgradePrompt, footerStatus, actionStatus, savedStatus,
  onEdit, onToggleEdit, onCopy, onExport, onPrint, onBack, onHistory, onSettings, onRegenerate,
  onGenerateAi, hasAiReport = false, aiBusy = false,
  overlay: controlledOverlay, onOverlayChange,
}) {
  const evidenceRef = useRef(null)
  const reviewDetailRef = useRef(null)
  const toolsRef = useRef(null)
  const [localOverlay, setLocalOverlay] = useState('')
  const overlay = controlledOverlay ?? localOverlay
  const changeOverlay = onOverlayChange || setLocalOverlay
  const runAction = action => () => { changeOverlay(''); action?.() }
  const toggleMenu = name => event => {
    event.preventDefault()
    changeOverlay(overlay === name ? '' : name)
  }
  useEffect(() => {
    const dialog = evidenceRef.current
    if (overlay === 'evidence' && dialog && !dialog.open) dialog.showModal()
    else if (overlay !== 'evidence' && dialog?.open) dialog.close()
  }, [overlay])
  useEffect(() => {
    if (overlay !== 'export-menu' && overlay !== 'more-menu') return
    const onPointerDown = event => {
      if (!toolsRef.current?.contains(event.target)) changeOverlay('')
    }
    const onKeyDown = event => { if (event.key === 'Escape') changeOverlay('') }
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [overlay, changeOverlay])
  const [candidateId, setCandidateId] = useState('')
  const [selectedId, setSelectedId] = useState('')
  const [chartMetric, setChartMetric] = useState('views')
  const [detailTab, setDetailTab] = useState('dataAnalysis')
  if (loading) return <section className="sr-card"><p>加载数据中…</p></section>
  if (!viewModel) return null
  const model = viewModel
  const isAi = model.mode === 'ai'
  const settings = model.settings || {}
  const articles = model.articles || []
  const candidates = model.problemContent.items.map(note => ({ ...note, publishDate: note.publishDate || articles.find(article => String(article.id) === String(note.id))?.publishDate || '' }))
  const candidate = candidates.find(note => String(note.id) === String(candidateId)) || candidates[0]
  const selected = articles.find(note => String(note.id) === String(selectedId)) || articles[0]
  const allMetrics = [...model.overview.primary, ...model.overview.secondary]
  const metricByLabel = (...labels) => allMetrics.find(item => labels.includes(item.label))?.value ?? '暂无数据'
  const metrics = [
    ['eye', '累计阅读', metricByLabel('累计阅读')], ['chat', '累计互动', metricByLabel('累计互动')],
    ['file', '发布笔记', metricByLabel('发布笔记数', '可用笔记')], ['percent', '互动率', metricByLabel('互动率')],
  ]
  const maximum = Math.max(1, ...articles.map(note => note[chartMetric] || 0))
  const magnitude = 10 ** Math.floor(Math.log10(maximum))
  const ceiling = [1, 2, 4, 5, 8, 10].map(step => step * magnitude).find(value => value >= maximum)
  const insight = singleInsightPresentation(model.conclusion)
  const share = model.hasCompleteArticleSnapshot ? readingShare(articles) : null
  const fieldProps = { editing: editing && editable && !saving, onEdit }
  const selectNote = note => {
    setSelectedId(note.id)
    if (isAi && reviewDetailRef.current?.getBoundingClientRect().top < 0) reviewDetailRef.current.scrollIntoView({ block: 'start' })
  }
  const date = note => note.publishDate ? note.publishDate.slice(5).replace('-', '.') : '未记录'
  const notePicker = <select aria-label="选择拆解笔记" value={selected?.id || ''} onChange={event => setSelectedId(event.target.value)}>{articles.map(note => <option key={note.id} value={note.id}>{date(note)} · {note.title}</option>)}</select>
  const evidence = <><_Text value={model.keyDataSummary} field="keyDataSummary" label="关键数据与统计口径" {...fieldProps} /><div className="sr-evidence-metrics">{allMetrics.map(item => <div key={item.label}><span>{item.label}</span><b>{item.value}</b></div>)}</div><p className="sr-material">阅读与互动为本期发布内容的累计指标，不代表本周新增；无可比上期数据时不判断增长。</p>{model.limitations.map((item, index) => <p className="sr-muted" key={index}><_MaterialLevelHelp>{item}</_MaterialLevelHelp></p>)}</>
  const plans = settings.includeActions !== false && <_Card icon="target" title={isAi ? '下周计划' : '后续计划'} className={`sr-full sr-plans ${isAi ? 'sr-ai-plans' : ''}`}><div className="sr-plan-head"><span>重点任务</span><span>要做什么</span><span>看什么结果</span></div>{model.actions.items.length ? model.actions.items.map(action => <div className="sr-plan" key={action.id}><_Text value={action.title} field={`action:${action.id}:title`} label="行动方向" {...fieldProps} /><div><span className="sr-mobile-label">要做什么</span><_Text value={action.description} field={`action:${action.id}:description`} label={`${action.title} · 要做什么`} {...fieldProps} /></div><div><span className="sr-mobile-label">看什么结果</span><_Text value={action.example} field={`action:${action.id}:example`} label={`${action.title} · 看什么结果`} empty="待补充指标" {...fieldProps} /></div></div>) : <p className="sr-muted">{model.actions.empty}</p>}</_Card>
  return <section className={`single-results-v3 weekly-print-area ${isAi ? 'sr-ai' : 'sr-local'}`} data-single-report-component="SingleReportView" data-single-report-renderer="single-results-v3">
    {onBack && <div className="sr-breadcrumb weekly-no-print"><span>周报生成 / 单账号周报</span><button type="button" onClick={onBack} disabled={saving}>← 返回配置</button></div>}
    <section className="sr-hero">
    <div className="sr-toolbar weekly-no-print">
      <div className="sr-versions" aria-label="报告版本">{headerActions || <span>{isAi ? 'AI 版' : '本地版'} · 历史记录（只读）</span>}</div>
      <div ref={toolsRef} className="sr-tools" role="group" aria-label="报告操作">
        {savedStatus && <span className="weekly-saved-status" role="status"><span aria-hidden="true">✓ </span>{savedStatus}</span>}
        {onSettings && <button type="button" className="ui-btn ui-btn--secondary ui-btn--sm" onClick={onSettings} disabled={editing || saving || aiBusy}>调整设置</button>}
        {onHistory && <button type="button" className="ui-btn ui-btn--secondary ui-btn--sm" onClick={onHistory} disabled={saving}>报告历史</button>}
        {onExport && <details className="sr-menu" open={overlay === 'export-menu'}><summary className="ui-btn ui-btn--secondary ui-btn--sm" onClick={toggleMenu('export-menu')} aria-expanded={overlay === 'export-menu'}><span>导出周报</span><Icon name="chevronDown" aria-hidden="true" /></summary><div className="ui-menu ui-menu--right"><button type="button" className="ui-menu__item" onClick={runAction(onExport)}>导出 Markdown</button><button type="button" className="ui-menu__item" onClick={runAction(onPrint)}>导出 PDF</button></div></details>}
        {onGenerateAi && <button type="button" className="sr-primary ui-btn ui-btn--primary ui-btn--sm" onClick={onGenerateAi} disabled={editing || saving || aiBusy}>{aiBusy ? 'AI 生成中…' : hasAiReport ? '重新生成 AI 分析' : '生成 AI 分析版'}</button>}
        {editable && editing && <button type="button" className="ui-btn ui-btn--primary ui-btn--sm" onClick={runAction(onToggleEdit)} disabled={saving}>{saving ? '保存中…' : '完成并保存'}</button>}
        {(editable || onCopy) && <details className="sr-menu sr-more-menu" open={overlay === 'more-menu'}><summary className="ui-btn ui-btn--secondary ui-btn--sm" aria-label="更多操作" onClick={toggleMenu('more-menu')} aria-expanded={overlay === 'more-menu'}>•••</summary><div className="ui-menu ui-menu--right">{editable && !editing && <button type="button" className="ui-menu__item" onClick={runAction(onToggleEdit)} disabled={saving}>编辑报告</button>}{onCopy && <button type="button" className="ui-menu__item" onClick={runAction(onCopy)}>复制报告</button>}</div></details>}
      </div>
    </div>
    <header className="sr-report-head"><div className="sr-identity"><div><h1>{model.accountName}</h1><p>{model.periodLabel}</p></div></div><div className="sr-metrics">{metrics.map(([icon, label, value]) => <div className="sr-metric" key={label}><span><_Icon type={icon} />{label}</span><strong>{label === '互动率' && String(value).endsWith('%') ? <>{String(value).slice(0, -1)}<em>%</em></> : value}{label === '发布笔记' && /^\d+$/.test(String(value)) && <em>篇</em>}</strong></div>)}</div></header>
    </section>
    {editing && <div className="sr-notice ui-banner ui-banner--info weekly-no-print" role="status"><div className="ui-banner__body">正在编辑{isAi ? ' AI ' : '本地'}版。完成后保存为新历史记录；其他版本不受影响。</div></div>}
    {actionStatus && <div className="sr-notice weekly-no-print" role="status">{actionStatus}</div>}
    {!isAi && <div className="sr-summary"><div><strong>本期复盘</strong><_Text value={model.conclusion} field="conclusion" label="本期复盘" {...fieldProps} /></div><button type="button" onClick={() => changeOverlay('evidence')}><_Icon type="arrow" />数据口径</button></div>}
    <div className="sr-workspace">
      {isAi && <_Card title="本周洞察" icon="spark" className="sr-full sr-overview"><div className="sr-insight-layout"><div className="sr-insight">{editing ? <_Text value={model.conclusion} field="conclusion" label="本周洞察" {...fieldProps} /> : <>{insight.headline && <h3>{insight.headline}</h3>}{insight.analysis.map((part, index) => <p className="sr-copy sr-insight-analysis" key={index}>{part}</p>)}{insight.background.length > 0 && <div className="sr-insight-background">{insight.background.map((part, index) => <p key={index}>{part}</p>)}</div>}{insight.nextSteps.length > 0 && <div className="sr-insight-action"><h4><_Icon type="arrow" />下一步验证</h4>{insight.nextSteps.map((part, index) => <p key={index}>{part}</p>)}</div>}</>}</div><div className="sr-proof"><h3>判断从哪里来 <small>本期阅读分布</small></h3>{share ? <><div className="sr-proof-chart"><div className="sr-ring" style={{ '--share': `${share.percent}%` }}><div><strong>{share.percent}<small>%</small></strong><span>前 {share.count} 篇阅读占比</span></div></div><div><p>前 {share.count} 篇 <b>{metric(share.leading)}</b></p><p>其余文章 <b>{metric(share.total - share.leading)}</b></p></div></div><p className="sr-material">排序反映本期指标表现，原因需要结合材料验证。</p></> : <p className="sr-muted">阅读数据不足，暂不计算占比。</p>}</div></div></_Card>}
      {!isAi && settings.includeNotes !== false && <_Card title="本期内容表现" className="sr-full" tools={<div className="sr-switch" aria-label="图表指标">{[['views', '阅读'], ['interactions', '互动']].map(([value, label]) => <button type="button" key={value} aria-pressed={chartMetric === value} onClick={() => setChartMetric(value)}>{label}</button>)}</div>}>
        {!articles.length ? <p className="sr-muted">当前周期暂无文章。</p> : <><div className="sr-chart-caption"><span>{model.hasCompleteArticleSnapshot ? '全部' : '历史已保存'} {articles.length} 篇 · 按发布日期</span><span>{chartMetric === 'views' ? '阅读' : '互动'} / 次</span></div><div className="sr-chart-scroll"><div className="sr-chart" style={{ minWidth: Math.max(300, articles.length * 64) }}><div className="sr-axis">{[1, .75, .5, .25, 0].map(tick => <span key={tick}>{metric(ceiling * tick)}</span>)}</div><div className="sr-columns" style={{ gridTemplateColumns: `repeat(${articles.length}, minmax(0, 1fr))` }}>{articles.map(note => <button type="button" className={`sr-column ${selected?.id === note.id ? 'selected' : ''}`} key={note.id} aria-label={`${note.title}，${chartMetric === 'views' ? '阅读' : '互动'} ${metric(note[chartMetric])}`} aria-pressed={selected?.id === note.id} onClick={() => selectNote(note)}><div className="sr-bar-area"><div className="sr-bar" style={{ height: `${Math.max(0, (note[chartMetric] || 0) / ceiling * 100)}%` }}><strong>{metric(note[chartMetric])}</strong></div></div><span className="sr-date">{date(note)}</span></button>)}</div></div></div><div className="sr-article-index" style={{ '--article-rows': Math.ceil(articles.length / 2) }}>{articles.map(note => <button type="button" key={note.id} aria-pressed={selected?.id === note.id} onClick={() => selectNote(note)}><span className="sr-date">{date(note)}</span><span>{note.title}</span>{note.isTop && <small>TOP</small>}</button>)}</div></>}
        <p className="sr-muted sr-caption">点选文章联动下方单篇拆解；缺失指标显示“暂无数据”。</p>
      </_Card>}
      {isAi && (settings.includeNotes !== false || settings.includeDetail !== false) && <_Card icon="file" title="文章目录与逐篇分析" subtitle={`覆盖已保存的 ${articles.length} 篇文章 · TOP 仅标记领先内容`} className="sr-full"><div className="sr-review-layout"><AiArticleDirectory articles={articles} selectedId={selected?.id} onSelect={selectNote} /><div ref={reviewDetailRef} key={selected?.id} className="sr-review-detail sr-screen-detail" role="region" aria-label="当前文章分析">{settings.includeDetail !== false ? <_NoteDetail note={selected} model={model} {...fieldProps} /> : selected ? <_NoteHeading note={selected} accountName={model.accountName} /> : <p>当前周期暂无文章。</p>}</div></div></_Card>}
      {!isAi && settings.includeDetail !== false && <_Card icon="file" title="单篇拆解" className={`sr-local-detail ${settings.includeProblemNotes === false ? 'sr-full' : ''}`} tools={notePicker}><div className="sr-screen-detail"><_NoteDetail note={selected} model={model} {...fieldProps} tab={detailTab} setTab={setDetailTab} /></div></_Card>}
      {(settings.includeDetail !== false || (isAi && settings.includeNotes !== false)) && <div className="sr-print-articles">{articles.map(note => <_Card key={note.id} title={settings.includeDetail !== false ? "单篇拆解" : "本期文章"}>{settings.includeDetail !== false ? <_NoteDetail note={note} model={model} print /> : <_NoteHeading note={note} accountName={model.accountName} />}</_Card>)}</div>}
      {isAi && plans}
      {settings.includeProblemNotes !== false && <_Card icon="alert" title="候选问题内容" tools={!isAi ? <span className="sr-muted">{candidates.length} 篇待核对</span> : candidates.length > 1 ? <select aria-label="选择候选问题文章" value={candidate?.id || ''} onChange={event => setCandidateId(event.target.value)}>{candidates.map(note => <option key={note.id} value={note.id}>{note.title}</option>)}</select> : null} className={isAi ? 'sr-ai-candidates' : 'sr-candidates sr-candidate-list'}>
        {!isAi ? candidates.length ? candidates.map(note => <_LocalCandidateCard key={note.id} note={note} model={model} {...fieldProps} showDetail={settings.includeDetail !== false} />) : <p className="sr-muted">{model.problemContent.empty}</p> : candidate ? candidates.map(note => <article className={`sr-candidate ${candidate.id === note.id ? 'sr-active-candidate' : 'sr-other-candidate'}`} key={note.id}><_NoteHeading note={note} accountName={model.accountName} />{settings.includeDetail !== false && <><_Text value={note.problemAnalysis} field={`note:${note.id}:problemAnalysis`} label={`${note.title} · 问题判断`} {...fieldProps} /><h4>建议先核对</h4><_Text value={note.suggestion} field={`note:${note.id}:suggestion`} label={`${note.title} · 修改建议`} {...fieldProps} /></>}</article>) : <p className="sr-muted">{model.problemContent.empty}</p>}
      </_Card>}
      {!isAi && plans}
      {isAi && <div id="single-data-evidence" className={settings.includeProblemNotes !== false ? 'sr-evidence' : 'sr-evidence sr-full'}><_Card title="数据依据"><p className="sr-muted">AI 增加分析，不改写统计结果。</p><div className="sr-evidence-metrics">{model.overview.secondary.map(item => <div key={item.label}><span>{item.label}</span><b>{item.value}</b></div>)}</div><details className="sr-judgement"><summary>统计口径与其他指标</summary>{evidence}</details></_Card></div>}
      {isAi && settings.includeDetail !== false && model.opportunities.items.length > 0 && <_Card title="选题方向" className="sr-full">{model.opportunities.items.map((item, index) => <_Text key={index} value={item.text} field={`opportunity:${index}`} label={`选题方向 ${index + 1}`} {...fieldProps} />)}</_Card>}
    </div>
    <dialog ref={evidenceRef} className="sr-evidence-dialog weekly-no-print" aria-label="数据口径" onClose={() => { if (overlay === 'evidence') changeOverlay('') }}>
      <div className="sr-evidence-dialog-header"><h2>数据口径与材料依据</h2></div>
      <div className="sr-evidence-dialog-content"><EvidenceDrawerContent model={model} {...fieldProps} /></div>
      <div className="sr-evidence-dialog-actions"><button type="button" className="ui-btn ui-btn--secondary" onClick={() => evidenceRef.current?.close()}>关闭</button></div>
    </dialog>
    {!model.hasCompleteArticleSnapshot && <p className="sr-notice">此历史快照未保存全量文章，只展示当时保存的内容，不补入当前数据。</p>}
    {upgradePrompt && <div className="sr-upgrade weekly-no-print">{upgradePrompt}</div>}
    <footer className="sr-bottom weekly-no-print"><div>{model.accountName} · {model.periodLabel} · {isAi ? 'AI 版' : '本地版'}<div>{footerStatus}</div></div>{onRegenerate && <button type="button" className="ui-btn ui-btn--secondary ui-btn--sm" onClick={onRegenerate} disabled={editing || saving}>重新生成{isAi ? ' AI 版' : '本地版'}</button>}</footer>
  </section>
}
