import { useEffect, useMemo, useRef, useState } from 'react'
import MatrixLocalAccountChart from './MatrixLocalAccountChart.jsx'
import {
  formatLocalNumber as fmt,
  formatLocalPercent as pct,
  isBalancedNote,
  known,
  localIdentity,
  matrixAccounts,
  matrixActionPlan,
  matrixLocalEdits,
  matrixNoteInterpretation,
  matrixNoteRank,
  matrixScope,
  mergeMatrixNotes,
  sortMatrixAccounts,
  sortMatrixNotes,
} from '../../utils/weeklyReport/matrixLocalReport.js'
import './MatrixLocalReport.css'

const CONTENT_METRICS = {
  views: { label: '阅读', format: fmt },
  ccr: { label: '封面点击率', format: pct },
  likes: { label: '点赞', format: fmt },
  saves: { label: '收藏', format: fmt },
  comments: { label: '评论', format: fmt },
  shares: { label: '转发', format: fmt },
  interactions: { label: '总互动', format: fmt },
  engagement: { label: '互动率', format: pct },
}
const FOCUS_NAMES = { all: '全部内容', leader: '最高阅读单篇', balanced: '双指标领先', zero: '零互动内容' }

function Icon({ name }) {
  const paths = {
    eye: <><path d="M2 12s3-6 10-6 10 6 10 6-3 6-10 6-10-6-10-6Z" /><circle cx="12" cy="12" r="3" /></>,
    note: <><rect x="5" y="3" width="14" height="18" rx="2" /><path d="M9 8h6M9 12h6M9 16h4" /></>,
    message: <path d="M20 4H4v13h5l3 4 3-4h5V4ZM8 9h8M8 13h5" />,
    percent: <><path d="m6 18 12-12" /><circle cx="7" cy="7" r="2" /><circle cx="17" cy="17" r="2" /></>,
    arrow: <path d="M5 12h14m-5-5 5 5-5 5" />,
    chevron: <path d="m9 5 7 7-7 7" />,
    info: <><circle cx="12" cy="12" r="9" /><path d="M12 11v6M12 7v1" /></>,
    check: <path d="m5 12 4 4L19 6" />,
    calendar: <><rect x="3" y="4" width="18" height="18" rx="2" /><path d="M8 2v4M16 2v4M3 10h18" /></>,
  }
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name] || paths.note}</svg>
}

function Kpis({ report }) {
  const metrics = report.coreMetrics || {}
  const items = [
    ['eye', '累计阅读', fmt(metrics.totalViews), '次', '本期发布笔记的累计表现'],
    ['note', '发布笔记', fmt(metrics.totalNotes), '篇', `本期有数据 ${fmt(metrics.accountCount)} 个账号`],
    ['message', '总互动', fmt(metrics.totalEng), '次', '点赞、收藏、评论合计'],
    ['percent', '互动率', pct(metrics.avgEng), '', '总互动 ÷ 总阅读'],
  ]
  return <div className="kpi-grid">{items.map(([icon, label, value, unit, note]) => <div className="kpi" key={label}>
    <span className="kpi-label"><Icon name={icon} />{label}</span>
    <strong data-kpi={label}>{value}<small>{unit}</small></strong>
    <span className="kpi-note">{note}</span>
  </div>)}</div>
}

function OverviewHero({ report, notes, onOpenContent }) {
  const editedConclusion = matrixLocalEdits(report).conclusion
  const scope = matrixScope(report, notes, 'all')
  const accounts = scope.accounts.slice().sort((a, b) => Number(b.totalViews ?? -1) - Number(a.totalViews ?? -1))
  const leaderAccount = accounts[0]
  const leader = scope.leader
  const accountShare = leaderAccount && scope.totalViews > 0 ? pct(leaderAccount.totalViews / scope.totalViews * 100) : null
  const noteShare = leader && scope.totalViews > 0 ? pct(leader.views / scope.totalViews * 100) : '未提供'
  return <section className="summary-block refined-summary">
    <div className="summary-copy">
      <div className="summary-eyebrow"><span className="report-section-number">01</span><h2>本周关键判断</h2><span className="evidence-status">{editedConclusion !== null ? '人工编辑' : '本地数据解读'}</span><button className="subtle-link" type="button" onClick={() => onOpenContent('all')}>进入内容复盘 <Icon name="arrow" /></button></div>
      <div className="overview-hero-grid">
        <div className="overview-narrative"><h3 className={editedConclusion !== null ? 'is-user-edited' : undefined}>{editedConclusion !== null ? editedConclusion || '整体判断未填写' : accountShare ? <>阅读向头部集中，<span>互动仍需逐篇验证</span></> : '本期暂无可比较的数据'}</h3><p>{accountShare ? <><strong>{leaderAccount.name}</strong> 贡献 {accountShare} 阅读；本期有 {scope.zeroNotes.length} 篇内容有阅读却零互动。先核对承接，再决定放大什么。</> : '补充本期笔记后，再查看账号和内容表现。'}</p></div>
        <button type="button" className="concentration-feature" onClick={() => onOpenContent('leader')}><span>一篇内容贡献</span><strong>{noteShare}</strong><small>当前范围全部阅读</small><span className="feature-link">查看最高阅读笔记 <Icon name="arrow" /></span></button>
      </div>
    </div>
    <Kpis report={report} />
  </section>
}

function Findings({ report, notes, onOpenContent }) {
  const scope = matrixScope(report, notes, 'all')
  const balanced = scope.notes.filter(note => isBalancedNote(note, scope.accounts.find(account => localIdentity(account) === String(note.accountId))))
  const items = [
    ['zero', '01', '先核对异常', `${scope.zeroNotes.length} 篇`, '有阅读，点赞、收藏、评论均为 0', '查看零互动内容'],
    ['balanced', '02', '再拆解领先', `${balanced.length} 篇`, '阅读、互动率均高于本账号基线', '查看领先样本'],
    ['leader', '03', '最后验证放大', scope.leader && scope.totalViews > 0 ? pct(scope.leader.views / scope.totalViews * 100) : '未提供', '最高阅读单篇占比，不把流量直接等同于质量', '查看这篇笔记'],
  ]
  return <section className="finding-panel"><div className="section-heading"><div><span className="section-overline">REVIEW ROUTE</span><h2>本周，沿着这三条线索往下复盘</h2></div><span>从数据走到下一步</span></div><div className="finding-links">{items.map(([key, index, label, value, detail, cta]) => <button type="button" className="finding-link" key={key} onClick={() => onOpenContent(key)}><div><span className="finding-label"><span className="finding-index">{index}</span>{label}</span><strong>{value}</strong><span className="finding-detail">{detail}</span></div><span className="finding-cta">{cta}<Icon name="arrow" /></span></button>)}</div></section>
}

function AccountPulse({ report, accounts, printing }) {
  const [metric, setMetric] = useState('totalViews')
  const [order, setOrder] = useState('desc')
  const [chartOpen, setChartOpen] = useState(false)
  const [details, setDetails] = useState(false)
  const sorted = sortMatrixAccounts(accounts, metric, order)
  const totalViews = report.coreMetrics?.totalViews
  const expanded = printing || chartOpen
  return <section className={`accounts-panel panel${details || printing ? ' data-open' : ''}`}>
    <header className="account-panel-header"><div><span className="section-overline">ACCOUNT PULSE</span><h2>账号差异，不只看谁阅读最高</h2><p>先看规模，再看互动效率；点击指标可重排账号。</p></div><div className="account-panel-actions"><div className="segmented" role="group" aria-label="对比指标">{[['totalViews', '阅读'], ['totalEng', '互动'], ['avgEng', '互动率']].map(([key, label]) => <button type="button" key={key} aria-pressed={metric === key} onClick={() => setMetric(key)}>{label}</button>)}</div><button type="button" className="sort-button" onClick={() => setOrder(current => current === 'desc' ? 'asc' : 'desc')}>{order === 'desc' ? '↓ 从高到低' : '↑ 从低到高'}</button></div></header>
    <div className="account-story-head"><span>账号 / 发布</span><span>累计阅读</span><span>总互动</span><span>互动率</span></div>
    <div className="account-story-list">{sorted.map((account, index) => {
      const share = known(totalViews) && totalViews > 0 && known(account.totalViews) ? account.totalViews / totalViews * 100 : null
      return <article className="account-story-row" key={localIdentity(account)}><div className="account-identity"><span className="account-rank" aria-hidden="true">{String(index + 1).padStart(2, '0')}</span><div><h3>{account.name}</h3><p>{fmt(account.noteCount)} 篇笔记 · 阅读占比 {pct(share)}</p></div></div><strong>{fmt(account.totalViews)}</strong><strong>{fmt(account.totalEng)}</strong><strong>{pct(account.avgEng)}</strong></article>
    })}</div>
    <details className="account-chart-fold" open={expanded} onToggle={event => setChartOpen(event.currentTarget.open)}><summary><span>展开图形对比<small>保留逐账号提示与详细数据</small></span><span>查看图表 <Icon name="chevron" /></span></summary>{expanded ? <MatrixLocalAccountChart report={report} accounts={accounts} metric={metric} order={order} details={details || printing} onToggleDetails={() => setDetails(current => !current)} /> : null}</details>
  </section>
}

function ScopePanel({ report, factsSnapshot, accountOptions, accounts }) {
  const material = factsSnapshot.materialSummary || report.materialSummary
  const dataIds = new Set(accounts.map(localIdentity))
  const noData = accountOptions.filter(account => !dataIds.has(localIdentity(account)))
  return <aside className="scope-panel panel"><details><summary><span><Icon name="info" />统计口径与材料范围</span><Icon name="chevron" /></summary><div className="scope-content"><p>统计本期发布的 {fmt(report.coreMetrics?.totalNotes)} 篇笔记，使用已导入的累计指标，不代表账号本期新增阅读。</p><p>没有可比的上期数据，本地版不展示整体涨跌。</p><dl><div><dt>可靠正文</dt><dd>{material ? `${fmt(material.reliableBody)} / ${fmt(material.total)}` : '未记录'}</dd></div><div><dt>可靠封面</dt><dd>{material ? `${fmt(material.reliableCover)} / ${fmt(material.total)}` : '未记录'}</dd></div></dl><p>缺少正文或可靠封面，不据此推断内容结构或视觉问题。</p>{noData.length ? <div className="scope-uncovered"><strong>纳入但本期无笔记的 {noData.length} 个账号</strong><p>{noData.map(account => account.name).join('、')}</p><p className="muted">未参与本期账号指标对比。</p></div> : null}</div></details></aside>
}

function Overview({ report, factsSnapshot, accountOptions, accounts, notes, onOpenContent, printing }) {
  return <div className="overview-layout"><OverviewHero report={report} notes={notes} onOpenContent={onOpenContent} /><AccountPulse report={report} accounts={accounts} printing={printing} /><Findings report={report} notes={notes} onOpenContent={onOpenContent} /><ScopePanel report={report} factsSnapshot={factsSnapshot} accountOptions={accountOptions} accounts={accounts} /></div>
}

function AccountPicker({ account, accountOptions, notes, onChange }) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const rootRef = useRef(null)
  const searchRef = useRef(null)
  const options = useMemo(() => {
    const all = [{ id: 'all', name: '全部笔记' }, ...accountOptions]
    return all.map(item => ({ ...item, count: item.id === 'all' ? notes.length : notes.filter(note => localIdentity(item) === String(note.accountId)).length }))
      .filter(item => !query.trim() || item.name.toLowerCase().includes(query.trim().toLowerCase()))
  }, [accountOptions, notes, query])
  const selected = accountOptions.find(item => localIdentity(item) === String(account))
  const text = selected ? `${selected.name} · ${notes.filter(note => String(note.accountId) === localIdentity(selected)).length} 篇` : `全部笔记 · 共 ${notes.length} 篇`
  useEffect(() => {
    const close = event => {
      if (rootRef.current && !rootRef.current.contains(event.target)) setOpen(false)
    }
    document.addEventListener('pointerdown', close)
    document.addEventListener('focusin', close)
    return () => {
      document.removeEventListener('pointerdown', close)
      document.removeEventListener('focusin', close)
    }
  }, [])
  useEffect(() => {
    if (open) searchRef.current?.focus({ preventScroll: true })
    setActiveIndex(0)
  }, [open, query])
  const choose = item => {
    onChange(String(item.id))
    setOpen(false)
    setQuery('')
  }
  return <div className="review-account-picker" ref={rootRef}><span className="review-filter-label">筛选账号</span><button type="button" className="review-select-trigger" aria-label="筛选账号" aria-haspopup="dialog" aria-expanded={open} aria-controls="local-account-popup" onClick={() => setOpen(current => !current)}><span>{text}</span><Icon name="chevron" /></button><div id="local-account-popup" className="review-select-popup" role="dialog" aria-label="筛选账号选择" hidden={!open}><div className="review-select-search"><input ref={searchRef} role="combobox" aria-label="搜索账号" placeholder="搜索账号" value={query} aria-autocomplete="list" aria-expanded="true" aria-controls="local-account-list" aria-activedescendant={options.length ? `local-account-option-${activeIndex}` : undefined} onChange={event => setQuery(event.target.value)} onKeyDown={event => {
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); setOpen(false) }
    if (['ArrowDown', 'ArrowUp'].includes(event.key)) { event.preventDefault(); setActiveIndex(current => Math.max(0, Math.min(options.length - 1, current + (event.key === 'ArrowDown' ? 1 : -1)))) }
    if (event.key === 'Enter' && !event.isComposing && options[activeIndex]) { event.preventDefault(); choose(options[activeIndex]) }
  }} /></div><div className="review-select-list" id="local-account-list" role="listbox" aria-label="筛选账号">{options.length ? options.map((item, index) => <div id={`local-account-option-${index}`} role="option" aria-selected={String(item.id) === String(account)} className={`review-select-option${index === activeIndex ? ' is-active' : ''}`} key={String(item.id)} onMouseDown={event => event.preventDefault()} onClick={() => choose(item)}><span>{item.name}</span><small>{item.count} 篇</small><b aria-hidden="true">{String(item.id) === String(account) ? '✓' : ''}</b></div>) : <p className="review-select-empty" role="status">未找到匹配账号</p>}</div></div></div>
}

function NoteMetrics({ note, rankedMetric }) {
  const group = (keys, className) => <dl className={className}>{keys.map(key => {
    const item = CONTENT_METRICS[key]
    return <div className={`metric-${key}${rankedMetric === key ? ' is-ranked' : ''}`} key={key}><dt>{item.label}</dt><dd>{item.format(note[key])}</dd></div>
  })}</dl>
  return <>{group(['views', 'ccr', 'engagement'], 'spotlight-primary-metrics')}{group(['interactions', 'likes', 'saves', 'comments', 'shares'], 'spotlight-secondary-metrics')}</>
}

function ContentView({ report, accountOptions, notes, state, onStateChange, surfaceRef, printing }) {
  const scope = matrixScope(report, notes, state.account)
  const balanced = scope.notes.filter(note => isBalancedNote(note, scope.accounts.find(account => localIdentity(account) === String(note.accountId))))
  const candidates = state.focus === 'zero' ? scope.zeroNotes : state.focus === 'balanced' ? balanced : state.focus === 'leader' ? (scope.leader ? [scope.leader] : []) : scope.notes
  const filtered = sortMatrixNotes(candidates, state.metric)
  const list = printing ? filtered : state.showAll ? filtered : filtered.slice(0, 5)
  const selected = filtered.find(note => String(note.id) === String(state.selectedId)) || list[0]
  const leadShare = scope.leader && scope.totalViews > 0 ? pct(scope.leader.views / scope.totalViews * 100) : '未提供'
  const selectNote = note => {
    onStateChange({ selectedId: note.id })
    if (window.matchMedia('(max-width: 980px)').matches) requestAnimationFrame(() => surfaceRef.current?.querySelector('.note-spotlight')?.scrollIntoView({ block: 'start', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }))
  }
  const signals = [
    ['all', '全部内容', `${scope.notes.length} 篇`, '完整范围'],
    ['leader', '最高阅读单篇', leadShare, '阅读占比'],
    ['balanced', '双指标领先', `${balanced.length} 篇`, '优先拆解'],
    ['zero', '零互动内容', `${scope.zeroNotes.length} 篇`, '优先核对'],
  ]
  return <div className="review-content"><section className="content-brief"><div className="brief-heading"><div><div className="summary-eyebrow"><span className="report-section-number">02</span><span className="section-kicker">本期内容判断</span></div><h2>{scope.notes.length ? <>阅读领先，<span>不代表互动也领先</span></> : '当前账号本期没有笔记'}</h2><p>{scope.notes.length ? '先从列表找到值得复盘的样本，再在右侧读懂数据与下一步。' : '切换到有数据的账号，继续查看本期内容。'}</p></div><AccountPicker account={state.account} accountOptions={accountOptions} notes={notes} onChange={account => onStateChange({ account, selectedId: null, showAll: false })} /></div><div className="content-signals" aria-label="内容筛选">{signals.map(([key, label, value, hint]) => <button type="button" key={key} aria-pressed={state.focus === key} onClick={() => onStateChange({ focus: key, selectedId: null, showAll: false })}><span>{label}</span><strong>{value}</strong><small>{hint}</small></button>)}</div></section><section className="content-workspace"><header className="content-workspace-head"><div><span className="section-overline">NOTE REVIEW</span><h2>{FOCUS_NAMES[state.focus]}<span>{filtered.length} 篇{state.account !== 'all' ? ' · 当前账号' : ' · 全部账号'}</span></h2></div><div className="segmented" aria-label="内容排序指标">{[['views', '阅读'], ['ccr', '封面点击率'], ['saves', '收藏'], ['comments', '评论'], ['engagement', '互动率']].map(([key, label]) => <button type="button" key={key} aria-pressed={state.metric === key} onClick={() => onStateChange({ metric: key, selectedId: null })}>{label}</button>)}</div></header>{filtered.length ? <div className="content-review-grid"><div className="note-directory"><div className="note-directory-caption"><span>按{CONTENT_METRICS[state.metric].label}排序</span><span>{list.length} / {filtered.length} 篇</span></div><div className="note-directory-list">{list.map(note => {
    const review = matrixNoteInterpretation(note, scope)
    const active = String(selected?.id) === String(note.id)
    const rank = matrixNoteRank(filtered, note, state.metric)
    const balancedNote = isBalancedNote(note, scope.accounts.find(account => localIdentity(account) === String(note.accountId)))
    return <button type="button" className={`directory-note${active ? ' is-active' : ''}`} key={note.id} aria-pressed={active} onClick={() => selectNote(note)}><span className="directory-rank">{known(note[state.metric]) ? String(rank).padStart(2, '0') : '—'}</span><span className="directory-note-body"><strong>{note.title}</strong><span className="directory-note-foot"><span className={`note-signal${balancedNote ? ' signal-positive' : note.interactions === 0 ? ' signal-attention' : ''}`}>{review.badge}</span></span><span className="directory-data-row"><span className="directory-values"><b>{fmt(note.views)}</b> 阅读 <i /> <b>{pct(note.engagement)}</b> 互动率</span><span className="directory-meta">{note.accountName}<i />{note.publishDate?.slice(5) || '日期未提供'}</span></span></span><span className="directory-arrow"><Icon name="arrow" /></span></button>
  })}</div>{filtered.length > 5 ? <button type="button" className="directory-show-all" onClick={() => onStateChange({ showAll: !state.showAll })}>{state.showAll ? '收起到前 5 篇' : `查看全部 ${filtered.length} 篇`}<Icon name="chevron" /></button> : null}</div>{selected ? <article className="note-spotlight" data-review-note={selected.id} tabIndex={-1} aria-live="polite"><header className="spotlight-head"><span className="spotlight-label">NOTE / {String(filtered.findIndex(note => note.id === selected.id) + 1).padStart(2, '0')}</span><span className={`note-signal${isBalancedNote(selected, scope.accounts.find(account => localIdentity(account) === String(selected.accountId))) ? ' signal-positive' : selected.interactions === 0 ? ' signal-attention' : ''}`}>{matrixNoteInterpretation(selected, scope).badge}</span></header><p className="spotlight-meta">{selected.accountName}<span>·</span>{selected.publishDate || '日期未提供'}</p><h2>{selected.title}</h2><NoteMetrics note={selected} rankedMetric={state.metric} /><div className="spotlight-reading"><section><h3><span>01</span>数据怎么读</h3><p>{matrixNoteInterpretation(selected, scope).finding}</p></section><section className="spotlight-next"><h3><span>02</span>下一步验证</h3><p>{matrixNoteInterpretation(selected, scope).next}</p></section></div><footer>基于本账号基线的本地数据解读 · 不直接推断正文或封面原因</footer></article> : null}</div> : <div className="content-empty"><h3>当前范围没有{state.focus === 'all' ? '笔记' : FOCUS_NAMES[state.focus]}</h3><p>没有记录不等于表现为 0，换一个范围继续查看。</p><button type="button" className="text-button" onClick={() => onStateChange({ account: 'all', focus: 'all', selectedId: null, showAll: false })}>查看全部内容</button></div>}</section><p className="review-evidence-limit"><Icon name="info" /> 总互动 = 点赞 + 收藏 + 评论；转发单列。双指标领先以各账号篇均阅读、整体互动率为基线，仅用于筛选复盘样本。</p></div>
}

function ActionsView({ report, factsSnapshot, notes, onReviewSample }) {
  const editedActions = matrixLocalEdits(report).actions
  const actions = editedActions || matrixActionPlan(report, notes)
  const titles = ['核对零互动内容', '拆解双指标领先样本', '做一次单变量复测']
  const descriptions = ['选 1 篇补齐正文和封面，核对互动数据，再找值得验证的问题。', '记录原文中的选题问题、标题承诺与互动设计，提炼一条复用假设。', '沿用阅读领先的选题方向试 1 篇，只改标题或互动设计中的一项。']
  const results = ['一份有原文依据的问题清单', '一条可以再次测试的假设', '一组阅读、收藏、评论及互动率对照']
  const material = factsSnapshot.materialSummary || report.materialSummary
  const headline = actions.length === 3 ? '只做三件' : actions.length === 2 ? '只做两件' : actions.length === 1 ? '只做一件' : '先补齐复盘依据'
  return <div className="review-actions"><section className="action-brief"><div className="summary-eyebrow"><span className="report-section-number">03</span><h2>下周行动计划</h2><span className="evidence-status">{editedActions ? '含人工编辑 · 待验证' : '待验证建议'}</span></div><div className="action-hero"><div><h3>下周，{headline}<br /><span>能被验证的事</span></h3><p>{editedActions ? '按已保存的行动文字展示，执行结果留待下次复盘核对。' : '不是任务堆砌，而是一条从核对问题、拆解样本到小范围复测的路径。'}</p></div><div className="action-volume"><strong>{String(actions.length).padStart(2, '0')}</strong><span>ACTIONS<br />ONE WEEK</span></div></div><div className="action-sequence">{actions.map((action, index) => <a href={`#action-step-${index}`} key={action.kind}><span>{String(index + 1).padStart(2, '0')}</span><b>{action.stage}</b>{index < actions.length - 1 ? <Icon name="arrow" /> : null}</a>)}</div></section><ol className="action-roadmap refined-roadmap">{actions.map((action, index) => <li id={`action-step-${index}`} className="action-task" key={action.kind}><div className="action-task-rail"><span>{String(index + 1).padStart(2, '0')}</span><small>{action.stage}</small></div><div className="action-task-main"><span className="action-stage">{action.target}</span><h3 className={action.manual ? 'is-user-edited' : undefined}>{action.manual ? action.title || '行动标题未填写' : titles[action.kind] || action.title}</h3><p className={`action-description${action.manual ? ' is-user-edited' : ''}`}>{action.manual ? action.what || '行动内容未填写' : descriptions[action.kind] || action.what}</p><div className="action-evidence"><h4>为什么先做</h4><p>{action.why}</p></div></div><aside className="action-task-check"><span className="check-label"><Icon name="check" />完成后留下什么</span><h4 className={action.manual ? 'is-user-edited' : undefined}>{action.manual ? action.result || '验收结果未填写' : results[action.kind] || action.result}</h4>{action.note ? <button type="button" className="sample-button" onClick={() => onReviewSample(action.note)}>查看对应样本 <Icon name="arrow" /></button> : null}</aside></li>)}</ol><div className="action-review-rule"><span><Icon name="calendar" /> 下次复盘</span><p>带着这 {actions.length} 份结果回来，用同样的指标核对变化。表现未复现，就保留假设、继续取样，不急着扩大投入。</p><strong>先验证，再放大</strong></div><p className="review-evidence-limit"><Icon name="info" /> 当前可靠正文 {fmt(material?.reliableBody)}/{fmt(material?.total)}，可靠封面 {fmt(material?.reliableCover)}/{fmt(material?.total)}。这些是基于指标的行动建议，内容原因仍需原文验证。</p></div>
}

export default function MatrixLocalReport({
  report,
  factsSnapshot = {},
  accountScope = null,
  activeTab = 'overview',
  onTabChange,
  includeActions = true,
  printing = false,
}) {
  const notes = useMemo(() => mergeMatrixNotes(report, factsSnapshot), [report, factsSnapshot])
  const accounts = useMemo(() => matrixAccounts(report), [report])
  const accountOptions = useMemo(() => {
    const saved = Array.isArray(accountScope?.accounts) ? accountScope.accounts : accounts
    return saved.map(account => ({ ...account, accountId: account.accountId ?? account.id }))
  }, [accountScope, accounts])
  const [contentState, setContentState] = useState({ account: 'all', focus: 'all', metric: 'views', selectedId: null, showAll: false })
  const surfaceRef = useRef(null)
  const changeTab = next => {
    onTabChange?.(next)
  }
  const openContent = (focus, noteId = null, accountId = 'all') => {
    setContentState(current => ({ ...current, account: String(accountId), focus, selectedId: noteId, showAll: Boolean(noteId) }))
    changeTab('content')
    if (noteId) requestAnimationFrame(() => surfaceRef.current?.querySelector(`[data-review-note="${noteId}"]`)?.scrollIntoView({ block: 'start', behavior: 'auto' }))
  }
  const patchContent = patch => setContentState(current => ({ ...current, ...patch }))
  const showActions = includeActions || printing
  return <div className="matrix-local-reading" ref={surfaceRef}>
    <nav className="mlr-report-tabs weekly-no-print" role="tablist" aria-label="矩阵报告栏目">{[['overview', '总览'], ['content', '内容表现'], ...(showActions ? [['actions', '下周动作']] : [])].map(([key, label]) => <button type="button" role="tab" id={`local-tab-${key}`} aria-controls="local-report-panel" aria-selected={activeTab === key} tabIndex={activeTab === key ? 0 : -1} key={key} onClick={() => changeTab(key)} onKeyDown={event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
      event.preventDefault()
      const tabs = showActions ? ['overview', 'content', 'actions'] : ['overview', 'content']
      const index = tabs.indexOf(activeTab)
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length
      changeTab(tabs[next])
      document.getElementById(`local-tab-${tabs[next]}`)?.focus({ preventScroll: true })
    }}>{label}</button>)}</nav>
    <section id="local-report-panel" role="tabpanel" aria-labelledby={`local-tab-${activeTab}`} tabIndex={0}>
      {(printing || activeTab === 'overview') && <Overview report={report} factsSnapshot={factsSnapshot} accountOptions={accountOptions} accounts={accounts} notes={notes} onOpenContent={openContent} printing={printing} />}
      {(printing || activeTab === 'content') && <ContentView report={report} accountOptions={accountOptions} notes={notes} state={contentState} onStateChange={patchContent} surfaceRef={surfaceRef} printing={printing} />}
      {showActions && (printing || activeTab === 'actions') && <ActionsView report={report} factsSnapshot={factsSnapshot} notes={notes} onReviewSample={note => openContent('all', note.id, note.accountId)} />}
    </section>
    <footer className="report-footer"><span><Icon name="check" />基于已保存报告 · 本地数据解读</span></footer>
  </div>
}
