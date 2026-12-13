import { useId, useRef, useState } from 'react'
import { matrixReaderPage, shortMatrixAccountName, sortMatrixArticles } from '../../utils/weeklyReport/matrixAiPresentation.js'
import './MatrixAiReport.css'

const numeric = value => typeof value === 'number' && Number.isFinite(value) && value >= 0
const number = value => numeric(value) ? value.toLocaleString('zh-CN') : '暂无数据'
const percent = value => numeric(value) ? `${value.toFixed(1)}%` : '暂无数据'
const textList = claims => [...new Set(claims.map(claim => claim.text).filter(Boolean))]
const unique = items => [...new Set(items.filter(Boolean))]
const orders = ['default', 'desc', 'asc']
const orderLabels = { default: '日期从新到旧', desc: '阅读量从高到低', asc: '阅读量从低到高' }
const pageSize = 6
const jump = element => element?.scrollIntoView({ block: 'start', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
const localActionParagraphs = (value, accounts) => String(value || '').split('；').reduce((paragraphs, part) => {
  // Only account boundaries start a new row; semicolons inside an account's advice remain intact.
  if (!paragraphs.length || accounts.some(account => part.trimStart().startsWith(`${account.name}：`))) paragraphs.push(part.trim())
  else paragraphs[paragraphs.length - 1] += `；${part}`
  return paragraphs
}, [])

function Claims({ values, empty }) {
  return values.length ? values.map((value, index) => <p key={index}>{value}</p>) : empty ? <p className="mra-muted">{empty}</p> : null
}

function NoteAnalysis({ note, limitations, readingLabel }) {
  if (!note) return <p className="mra-muted">此历史报告没有保存可展示的笔记目录。</p>
  return <>
    <div className="mra-note-owner"><span>{note.accountName}</span><span>{note.inferences.length || note.verifications.length ? '有逐篇分析' : '暂无逐篇分析'}</span></div>
    <h3>{note.title}</h3>
    <p className="mra-note-meta">{note.publishDate || '未记录日期'} · {readingLabel} {number(note.views)}</p>
    <section className="mra-note-section"><h4>内容分析 <small>合理推测</small></h4><Claims values={textList(note.inferences)} empty="这份报告尚未包含这篇笔记的内容判断。" /></section>
    <section className="mra-note-section"><h4>材料依据 <small>直接引用</small></h4>{note.quotes.length ? note.quotes.map((quote, index) => <blockquote key={index}>{quote}</blockquote>) : <p className="mra-muted">此报告未保存该篇分析的材料引文。</p>}{note.facts.length > 0 && <details><summary>查看对应事实</summary><Claims values={textList(note.facts)} /></details>}</section>
    <section className="mra-note-section mra-note-action"><h4>这一篇怎么改 <small>待验证</small></h4><Claims values={textList(note.verifications)} empty="这份报告尚未给出针对这篇笔记的验证建议。" /></section>
    <details className="mra-note-limits"><summary>分析依据与边界</summary><p>内容观察与建议不等于效果因果已经验证；缺少点击率、读完率等指标时，不据此判断点击或流失原因。</p><Claims values={limitations} /></details>
  </>
}

export default function MatrixAiReport({ model, selectedAccountCount, factsSnapshot = {}, printing = false, periodLabel }) {
  const { accounts, articles, actions, trust, material } = model
  const [scopeOpen, setScopeOpen] = useState(false)
  const scopeId = useId()
  const [accountState, setAccountState] = useState({ id: '', expanded: false })
  const [reader, setReader] = useState({ filter: 'all', order: 'default', selectedId: articles[0]?.id || '', page: 0 })
  const accountRefs = useRef(new Map())
  const readerRef = useRef(null)
  const planRef = useRef(null)
  const selected = articles.find(note => note.id === reader.selectedId) || articles[0]
  const visibleArticles = sortMatrixArticles(articles.filter(note => reader.filter === 'all' || note.accountId === reader.filter), reader.order)
  const pageCount = Math.max(1, Math.ceil(visibleArticles.length / pageSize))
  const page = Math.min(reader.page, pageCount - 1)
  const selectedPage = matrixReaderPage(visibleArticles, selected?.id)
  const pageArticles = visibleArticles.slice(page * pageSize, (page + 1) * pageSize)
  const evidenceAccount = accountState.expanded && accounts.find(account => account.id === accountState.id)
  const evidenceClaims = evidenceAccount ? [...trust.facts, ...trust.inferences, ...trust.verifications].filter(claim => String(claim.accountId || '') === evidenceAccount.id) : []
  const evidenceNote = evidenceClaims.flatMap(claim => claim.noteIds || []).map(String).map(id => articles.find(note => note.id === id && note.accountId === evidenceAccount.id)).find(Boolean)
  const scopeSources = Array.isArray(factsSnapshot.sources) ? factsSnapshot.sources : []
  const periodMetrics = Boolean(model.asOf) && scopeSources.length > 0 && scopeSources.every(source => source.metricScope === 'period')
  const readingLabel = periodMetrics ? '周期观测阅读' : model.asOf ? '截至观测阅读' : '累计阅读'
  const metrics = model.metrics
  const totalViews = metrics.totalViews
  const missingAccounts = numeric(selectedAccountCount) && numeric(metrics.accountCount) ? Math.max(0, selectedAccountCount - metrics.accountCount) : null
  const selectAccount = accountId => {
    setAccountState(current => current.id === accountId ? { id: '', expanded: false } : { id: accountId, expanded: current.expanded })
    jump(accountRefs.current.get(accountId))
  }
  const openNote = noteId => {
    const note = articles.find(item => item.id === noteId)
    if (!note) return
    setReader(current => {
      const next = sortMatrixArticles(articles.filter(item => item.accountId === note.accountId), current.order)
      return { ...current, filter: note.accountId, selectedId: note.id, page: matrixReaderPage(next, note.id) }
    })
    jump(readerRef.current)
  }
  const changeFilter = filter => setReader(current => {
    const next = sortMatrixArticles(articles.filter(note => filter === 'all' || note.accountId === filter), current.order)
    const selectedId = next.some(note => note.id === current.selectedId) ? current.selectedId : next[0]?.id || ''
    return { ...current, filter, selectedId, page: matrixReaderPage(next, selectedId) }
  })
  const changeOrder = () => setReader(current => {
    const order = orders[(orders.indexOf(current.order) + 1) % orders.length]
    const next = sortMatrixArticles(articles.filter(note => current.filter === 'all' || note.accountId === current.filter), order)
    return { ...current, order, page: matrixReaderPage(next, selected?.id) }
  })
  const nextOrder = orders[(orders.indexOf(reader.order) + 1) % orders.length]
  return <div className="matrix-ai-report" data-matrix-ai="focused">
    <section className="mra-summary">
      <header className="mra-overview-header">
        <div className="mr-report-heading"><span className="mr-report-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d="M6 3h9l4 4v14H6zM14 3v5h5M9 12h7M9 16h7" /></svg></span><div><h1>矩阵运营周报</h1><p>{periodLabel}<br />{selectedAccountCount != null && <>纳入 {number(selectedAccountCount)} 个账号 · </>}本期有数据 {number(metrics.accountCount)} 个账号 · {number(model.totalNotes)} 篇笔记</p></div></div>
        <button type="button" className="mra-scope-button" aria-expanded={scopeOpen} aria-controls={scopeId} onClick={() => setScopeOpen(value => !value)}><span aria-hidden="true">{scopeOpen ? '▾' : '▸'}</span>统计口径与材料</button>
      </header>
      <div className="mra-scope" id={scopeId} hidden={!scopeOpen}>
        <p><b>统计范围：</b>本期发布的 {number(model.totalNotes)} 篇笔记。{model.asOf ? `采用保存的历史观测（截至 ${model.asOf}），缺失值不使用当前值补齐。${model.metricMeaning}` : '使用已导入的当前累计指标，不代表账号在这一周新增的阅读。'}</p>
        <p><b>材料覆盖：</b>可靠正文 {material ? `${number(material.reliableBody)}/${number(material.total)}` : '未记录'} · 可靠封面 {material ? `${number(material.reliableCover)}/${number(material.total)}` : '未记录'}。材料齐全不等于效果因果关系已经验证。</p>
        <p><b>比较限制：</b>没有可比上期数据，不判断涨跌；阅读占比反映贡献规模，不作为账号优劣排名。</p>
        {missingAccounts > 0 && <p><b>账号范围：</b>另 {missingAccounts} 个账号本期没有可用笔记数据，不据此判断停更或表现下降。</p>}
        {model.readAt && <p>快照读取时间：{model.readAt}</p>}
        <Claims values={trust.limitations} />
      </div>
      <div className="mra-metrics">{[['本期发布笔记', number(model.totalNotes), 'M6 3h9l4 4v14H6zM14 3v5h5M9 12h7M9 16h7'], [`笔记${readingLabel}`, number(totalViews), 'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6'], ['矩阵互动率', percent(metrics.avgEng), 'M4 20V11m8 9V4m8 16v-7M2 20h20']].map(([label, value, icon]) => <div key={label}><span><svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d={icon} /></svg>{label}</span><strong>{value}{label === '本期发布笔记' && <small>篇</small>}</strong></div>)}</div>
      <div className="mra-summary-top"><div><p className="mra-eyebrow">本周判断 <small>{model.judgementKind}</small></p><h2>{model.judgementParagraphs.map((paragraph, index) => <span key={index}>{paragraph}</span>)}</h2>{model.judgementBasis && <p className="mra-judgement-basis">{model.judgementBasis}</p>}</div>
        <div className="mra-contribution"><div className="mra-contribution-head"><h3>本期笔记{readingLabel}占比</h3><span>阅读量 / 占比</span></div><div role="group" aria-label="账号阅读贡献">
          {accounts.map(account => {
            const share = numeric(totalViews) && totalViews > 0 && numeric(account.totalViews) ? account.totalViews / totalViews * 100 : null
            return <button type="button" className="mra-contribution-row" key={account.id} aria-pressed={accountState.id === account.id} onClick={() => selectAccount(account.id)}><span><strong>{account.name}</strong><span>{number(account.totalViews)} · {percent(share)}</span></span><span className="mra-track"><span style={{ width: `${share == null ? 0 : Math.min(100, share)}%` }} /></span></button>
          })}
        </div><p className="mra-muted">按保存的笔记指标计算 · 点击定位账号分析</p></div>
      </div>

      <details className="mra-judgement-evidence"><summary>判断依据与边界</summary>
        <table aria-label="本报告保存的账号指标"><thead><tr><th scope="col">账号</th><th scope="col">发布</th><th scope="col">篇均阅读</th><th scope="col">互动率</th></tr></thead><tbody>{model.judgementRows.map(account => <tr key={account.id}><th scope="row">{account.name}</th><td>{number(account.noteCount)}{numeric(account.noteCount) ? '篇' : ''}</td><td>{numeric(account.avgViews) ? account.avgViews.toFixed(1) : '暂无数据'}</td><td>{numeric(account.avgEng) ? `${account.avgEng.toFixed(2)}%` : '暂无数据'}</td></tr>)}</tbody></table>
        <dl><div><dt>数据来自哪里</dt><dd>使用本报告保存的账号指标，互动率沿用报告统计口径。当前内容库发生变化，不会改写这里的数据。</dd></div><div><dt>哪些判断需要验证</dt><dd>{model.asOf ? '指标口径以保存的历史观测为准。' : '这些累计指标不代表本周新增表现。'}缺少可比上期，暂不判断涨跌；缺少可靠正文或封面，暂不解释内容原因。</dd></div></dl>
        {model.overallClaims.length > 0 && <Claims values={textList(model.overallClaims)} />}
      </details>
      {model.settings.includeActions !== false && <div className="mra-priority"><div><h3>下一步</h3><p>{actions.length ? `已保存 ${actions.length} 项待验证行动，${actions.some(action => action.priority) ? '按报告保存的优先级查看并安排验证。' : '尚未设置优先级，请先核对执行顺序。'}` : '当前报告没有已保存的验证行动，请先核对数据和材料。'}</p></div>{actions.length > 0 && <button type="button" onClick={() => jump(planRef.current)}>查看行动 →</button>}</div>}
    </section>
    <section className="mra-panel"><div className="mra-panel-head"><h2>账号之间，差异在哪里</h2><span>本期有数据的 {accounts.length} 个账号</span></div>
      <div className="mra-accounts">{accounts.map(account => {
        const inferences = trust.inferences.filter(claim => String(claim.accountId || '') === account.id)
        const facts = trust.facts.filter(claim => String(claim.accountId || '') === account.id)
        return <article key={account.id} ref={element => { if (element) accountRefs.current.set(account.id, element); else accountRefs.current.delete(account.id) }} className={`mra-account ${accountState.id === account.id ? 'is-selected' : ''}`}>
          <div className="mra-account-owner"><span>{Array.from(account.name)[0]}</span><strong>{account.name}</strong></div>
          <h3>{inferences[0]?.text || '暂无该账号的内容判断'}</h3>
          <div><h4>已保存事实</h4><p>{facts[0]?.text || `本期 ${number(account.noteCount)} 篇笔记，${readingLabel} ${number(account.totalViews)}。`}</p></div>
          <div><h4>比较时注意</h4><p>{inferences.length ? '以上属于合理推测，不能把指标差异直接归因于内容；展开查看完整依据。' : '仅凭指标和标题，不补写正文或封面原因。'}</p></div>
          <button type="button" className="mra-evidence-toggle weekly-no-print" aria-expanded={accountState.id === account.id && accountState.expanded} aria-controls="matrix-account-evidence" onClick={() => setAccountState(current => current.id === account.id && current.expanded ? { id: '', expanded: false } : { id: account.id, expanded: true })}><span className="mra-disclosure-arrow" aria-hidden="true">▶</span>{accountState.id === account.id && accountState.expanded ? '收起分析依据' : '查看分析依据'}</button>
          <div className="mra-print-only"><Claims values={textList([...facts, ...inferences])} /></div>
        </article>
      })}</div>
      {evidenceAccount && <div className="mra-evidence weekly-no-print" id="matrix-account-evidence"><div className="mra-evidence-head"><h3>{evidenceAccount.name} · 分析依据</h3>{evidenceNote && <button type="button" onClick={() => openNote(evidenceNote.id)}>查看对应笔记 →</button>}<button type="button" onClick={() => setAccountState({ id: '', expanded: false })}>收起</button></div>
        <dl><div><dt>封面与正文</dt><dd><Claims values={unique(evidenceClaims.map(claim => claim.evidenceQuote))} empty="此报告没有保存可直接展示的材料引文，不补写原文。" /></dd></div><div><dt>支持什么判断</dt><dd><Claims values={textList(evidenceClaims.filter(claim => claim.claimType === 'inference'))} empty="当前没有该账号已保存的内容判断。" /></dd></div><div><dt>还不能说明什么</dt><dd><p>以上判断不证明点击、阅读或互动差异由某个内容因素造成。</p><Claims values={trust.limitations} /></dd></div></dl>
      </div>}
    </section>
    <section className="mra-panel" ref={readerRef}><div className="mra-panel-head"><h2>具体内容怎么复盘</h2><span>本期 {number(model.totalNotes)} 篇 · {model.analyzedNotes} 篇有逐篇分析</span></div>
      {!model.completeDirectory && <p className="mra-history-note">本期共 {number(model.totalNotes)} 篇笔记，这份历史报告只保留了其中 {articles.length} 篇的目录。</p>}
      <div className="mra-filters weekly-no-print" role="group" aria-label="按账号筛选笔记，数量单位为篇"><button type="button" aria-pressed={reader.filter === 'all'} onClick={() => changeFilter('all')}>全部笔记 · 共{articles.length}篇</button>{accounts.filter(account => articles.some(note => note.accountId === account.id)).map(account => <button type="button" key={account.id} aria-pressed={reader.filter === account.id} onClick={() => changeFilter(account.id)}>{account.name} · {articles.filter(note => note.accountId === account.id).length} 篇</button>)}</div>
      <div className="mra-reader weekly-no-print"><nav className="mra-directory" aria-label="本期笔记目录"><div className="mra-directory-head"><strong>笔记目录</strong><button type="button" className="mra-sort" data-order={reader.order} onClick={changeOrder} aria-label={`当前${orderLabels[reader.order]}，点击${nextOrder === 'default' ? '恢复' : '按'}${orderLabels[nextOrder]}排序`}>阅读量 <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path className="mra-sort-up" d="M7 20V4m-4 4 4-4 4 4" /><path className="mra-sort-down" d="M17 4v16m-4-4 4 4 4-4" /></svg></button></div><p className="mra-order" role="status">{orderLabels[reader.order]}</p>
        {pageArticles.map(note => <button type="button" className="mra-note-option" key={note.id} aria-pressed={selected?.id === note.id} aria-label={`${note.title}，${note.accountName}，${note.publishDate || '未记录日期'}，${readingLabel} ${number(note.views)}`} onClick={() => setReader(current => ({ ...current, selectedId: note.id }))}><strong>{note.title}</strong><span className="mra-list-meta"><span>{note.publishDate ? note.publishDate.slice(5) : '未记录'}</span><span className="mra-name"><span>{shortMatrixAccountName(note.accountName)}</span><span className="mra-name-tooltip" role="tooltip">{note.accountName}</span></span><span className="mra-views">{number(note.views)}</span></span></button>)}
        <div className="mra-pagination"><button type="button" disabled={page === 0} aria-label="上一页笔记" onClick={() => setReader(current => ({ ...current, page: page - 1 }))}>‹</button><span>{page + 1} / {pageCount} · {visibleArticles.length} 篇</span><button type="button" disabled={page + 1 >= pageCount} aria-label="下一页笔记" onClick={() => setReader(current => ({ ...current, page: page + 1 }))}>›</button></div>
        {selectedPage !== page && <div className="mra-locate"><span>当前笔记在第 {selectedPage + 1} 页</span><button type="button" onClick={() => setReader(current => ({ ...current, page: selectedPage }))}>定位当前笔记</button></div>}
      </nav><article className="mra-note-detail" aria-label="当前笔记分析" aria-live="polite"><NoteAnalysis note={selected} limitations={trust.limitations} readingLabel={readingLabel} /></article></div>
      <div className="mra-print-only">{(printing ? articles : []).map(note => <article className="mra-print-note" key={note.id}><NoteAnalysis note={note} limitations={trust.limitations} readingLabel={readingLabel} /></article>)}</div>
    </section>
    {model.settings.includeActions !== false && <section className="mra-panel" ref={planRef}><div className="mra-panel-head"><h2>下周优先行动</h2><span>{actions.some(action => action.priority) ? '按已保存的优先级排列' : '未给出优先级，按保存顺序展示'}</span></div>{actions.length ? <table className="mra-plan"><thead><tr><th>顺序 / 账号</th><th>验证动作</th><th>怎样判断结果</th></tr></thead><tbody>{actions.map((action, index) => <tr key={action.id}><th scope="row"><small>{action.priority || `顺序 ${index + 1}`}</small>{action.accountName}</th><td data-label="验证动作">{action.title && <strong className="mra-edited-action-title">{action.title}</strong>}{action.text}{action.edited && <small>已编辑的报告文字</small>}{action.noteIds[0] && <button type="button" className="weekly-no-print" onClick={() => openNote(action.noteIds[0])}>查看对应笔记 →</button>}</td><td data-label="怎样判断结果">{action.outcome || '未保存具体结果指标；下一周期先保留同口径数据，不预设改法有效。'}</td></tr>)}</tbody></table> : <p className="mra-muted">当前没有验证行动，先核对数据与材料。</p>}
      {model.localActions.length > 0 && <details><summary>查看本地规则建议（与 AI 验证行动分开）</summary>{model.localActions.map((action, index) => <div className="mra-local-action" key={index}><h3>{action.direction}</h3><div className="mra-local-action-accounts">{localActionParagraphs(action.description, accounts).map((paragraph, i) => <p key={i}>{paragraph}</p>)}</div>{action.example && <p className="mra-muted">{action.example}</p>}</div>)}</details>}
    </section>}
  </div>
}
