import { useEffect } from 'react'
import SearchableSelect from '../SearchableSelect.jsx'
import { Button, PageHeader } from '../ui/index.js'
import './ReportEntry.css'

function PeriodDisplay({ label }) {
  const dates = String(label || '').match(/\d{4}-\d{2}-\d{2}/g)
  if (dates?.length !== 2)
    return <div className="we-period-summary">{label}</div>
  const [start, end] = dates.map((value) => new Date(`${value}T12:00:00`))
  if (!Number.isFinite(start.getTime()) || !Number.isFinite(end.getTime()))
    return <div className="we-period-summary">{label}</div>
  return (
    <div className="we-period-summary">
      {[start, end].map((date, i) => (
        <div className="we-date" key={i}>
          <span>{i ? '结束日期' : '开始日期'}</span>
          <strong>
            {String(date.getMonth() + 1).padStart(2, '0')}月
            {String(date.getDate()).padStart(2, '0')}日{' '}
            <small>周{'日一二三四五六'[date.getDay()]}</small>
          </strong>
        </div>
      ))}
      <span className="we-date-days">
        共 {Math.round((end - start) / 86400000) + 1} 天
      </span>
    </div>
  )
}

export default function ReportEntry({
  accounts = [],
  singleReportAccountId,
  setSingleReportAccountId,
  timeRange,
  setTimeRange,
  customStart,
  setCustomStart,
  customEnd,
  setCustomEnd,
  reportScope,
  setReportScope,
  matrixIncludedAccountIds = [],
  onMatrixAccountIdsChange,
  tone,
  setTone,
  generationMode,
  setGenerationMode,
  includeNotes,
  setIncludeNotes,
  includeProblemNotes,
  setIncludeProblemNotes,
  includeActions,
  setIncludeActions,
  includeDetail,
  setIncludeDetail,
  reportPeriodLabel,
  dataAnchorLabel,
  missingPublishDateCount,
  materialSummary,
  onGenerateLocal,
  onGenerateAI,
  generating,
  onOpenHistory,
  scopeLocked = false,
  embedded = false,
}) {
  const single = reportScope === 'single'
  const ai = generationMode === 'ai-direct'
  const selectedAccount = accounts.find(
    (a) => String(a.id) === String(singleReportAccountId),
  )
  const selectedAccounts = accounts.filter((a) =>
    matrixIncludedAccountIds.some((id) => String(id) === String(a.id)),
  )
  const allAccountsSelected = accounts.length > 0 && selectedAccounts.length === accounts.length
  const missing = single && !selectedAccount
  const insufficient = !single && matrixIncludedAccountIds.length < 2
  const modules = !single ? [
    { key: 'keyData', label: '矩阵指标', required: true, description: '发布、阅读、互动及统计口径' },
    { key: 'accounts', label: ai ? '账号差异分析' : '账号对比', required: true, description: '账号差异与对应分析依据' },
    { key: 'detail', label: ai ? '笔记目录与复盘' : '内容排名', required: true, description: '本期保存的笔记及可用的分析' },
    ...(!ai ? [{ key: 'contribution', label: '阅读贡献', required: true, description: '各账号的阅读量及占比' }] : []),
    { key: 'actions', label: '下周行动', checked: includeActions, set: setIncludeActions, description: '验证动作与结果观察方式' },
  ] : [
    {
      key: 'keyData',
      label: '关键数据',
      required: true,
      description: '阅读、互动、发布量及数据口径',
    },
    {
      key: 'notes',
      label: 'TOP 内容复盘',
      checked: includeNotes,
      set: setIncludeNotes,
      description: '本期领先笔记及后续复测方向',
    },
    {
      key: 'problem',
      label: '候选问题内容',
      checked: includeProblemNotes,
      set: setIncludeProblemNotes,
      description: '需要进一步检查的内容与材料',
    },
    {
      key: 'detail',
      label: '单篇拆解',
      checked: includeDetail,
      set: setIncludeDetail,
      description: '展开具体笔记的分析与改进建议',
    },
    {
      key: 'actions',
      label: '下周动作',
      checked: includeActions,
      set: setIncludeActions,
      description: '具体动作与结果观察方式',
    },
  ]
  const included = single
    ? modules
        .filter((m) => m.required || m.checked)
        .map((m) => [m.label, m.description])
    : ai
      ? [
          ['核心判断', '本期最值得关注的问题和机会'],
          ['账号差异分析', '比较各账号表现，解释可验证的差异'],
          ['具体内容分析', '结合已有正文与指标拆解笔记'],
          ['下周行动', '各账号分别做什么、如何验证'],
          ['数据依据', '保留指标与账号对比，便于核对'],
        ].filter(([title]) => title !== '下周行动' || includeActions)
      : [
          ['矩阵数据概览', '发布量、阅读、互动与互动率'],
          ['账号对比', '按同一尺度比较各账号数据'],
          ['内容排名', '查看本期高阅读笔记'],
          ['阅读贡献', '各账号的阅读量及占比'],
        ].concat(includeActions ? [['下周行动', '基于本地规则的后续建议']] : [])
  const selection = single
    ? `单账号 · ${ai ? 'AI 分析版' : '本地版'}`
    : ai
      ? 'AI 分析周报'
      : '本地数据周报'
  useEffect(() => {
    if (generationMode === 'ai-optimize') setGenerationMode('local')
  }, [generationMode, setGenerationMode])

  return (
    <div className="weekly-entry-modern we-page">
      {!embedded && <PageHeader title="周报生成" actions={<Button type="button" onClick={onOpenHistory}>报告历史</Button>} />}
      <section className="we-panel" aria-labelledby="we-scope-title">
        <h2 id="we-scope-title">报告范围</h2>
        {!scopeLocked && <div className="we-scope-grid">
          {[
            ['single', '单账号周报', '复盘一个账号的内容与表现'],
            ['matrix', '矩阵周报', '汇总多个账号，比较差异'],
          ].map(([value, title, description]) => (
            <button
              key={value}
              type="button"
              className="we-scope"
              aria-pressed={reportScope === value}
              onClick={() => setReportScope(value)}
            >
              <strong>{title}</strong>
              <span>{description}</span>
            </button>
          ))}
        </div>}
        <div className="we-field">
          {single ? (
            <>
              <label htmlFor="we-account">本次报告账号</label>
              <SearchableSelect
                id="we-account"
                label="本次报告账号"
                value={singleReportAccountId ?? ''}
                options={accounts.map(account => ({ value: account.id, label: account.name }))}
                onChange={setSingleReportAccountId}
                placeholder="请选择账号"
                searchPlaceholder="搜索账号"
                emptyText="未找到匹配账号"
              />
              <p className="we-hint">
                {selectedAccount
                  ? `${selectedAccount.name} · ${materialSummary?.total ?? 0} 篇笔记 · 可在此更换账号`
                  : '请选择本次报告的账号'}
              </p>
            </>
          ) : (
            <>
              <div className="we-row we-account-heading">
                <span className="we-label" id="we-accounts-label">
                  纳入账号 · 已选 {selectedAccounts.length} 个
                </span>
                <div className="we-account-actions">
                  <label className="we-select-all ui-check">
                    <input
                      type="checkbox"
                      checked={allAccountsSelected}
                      ref={node => { if (node) node.indeterminate = selectedAccounts.length > 0 && !allAccountsSelected }}
                      disabled={!accounts.length}
                      onChange={event => onMatrixAccountIdsChange(event.target.checked ? accounts.map(account => account.id) : [])}
                    />
                    全选
                  </label>
                </div>
              </div>
              <div className="we-accounts" role="group" aria-labelledby="we-accounts-label">
                {accounts.map(account => {
                  const checked = selectedAccounts.some(selected => String(selected.id) === String(account.id))
                  return (
                    <label className={`we-account-option ui-check${checked ? ' selected' : ''}`} key={account.id}>
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={event => onMatrixAccountIdsChange(event.target.checked
                          ? [...matrixIncludedAccountIds, account.id]
                          : matrixIncludedAccountIds.filter(id => String(id) !== String(account.id)))}
                      />
                      <span>{account.name}</span>
                    </label>
                  )
                })}
              </div>
              <p className="we-hint">
                {accounts.length ? `本期共 ${materialSummary?.total ?? 0} 篇笔记` : '暂无账号，请先添加账号'}
              </p>
              {insufficient && (
                <p className="we-hint">
                  矩阵周报至少需要选择 2 个账号。
                </p>
              )}
            </>
          )}
        </div>
        <div className="we-field">
          <span className="we-label">报告周期</span>
          <div className="we-period-tabs">
            {[
              ['week', '近一周'],
              ['month', '近一月'],
              ['custom', '自定义'],
            ].map(([value, label]) => (
              <button
                key={value}
                type="button"
                aria-pressed={timeRange === value}
                onClick={() => setTimeRange(value)}
              >
                {label}
              </button>
            ))}
          </div>
          {timeRange === 'custom' ? (
            <div className="we-custom-dates">
              <label>
                开始日期
                <input
                  type="date"
                  value={customStart}
                  onChange={(e) => setCustomStart(e.target.value)}
                />
              </label>
              <span>至</span>
              <label>
                结束日期
                <input
                  type="date"
                  value={customEnd}
                  onChange={(e) => setCustomEnd(e.target.value)}
                />
              </label>
            </div>
          ) : (
            <PeriodDisplay label={reportPeriodLabel} />
          )}
          <p className="we-hint">
            {dataAnchorLabel
              ? `当前数据期截至 ${dataAnchorLabel}`
              : '当前暂无有效发布日期'}{' '}
            ·{' '}
            {missingPublishDateCount > 0
              ? `${missingPublishDateCount} 篇缺少发布日期，未纳入统计`
              : '缺少发布日期的笔记不纳入统计'}
          </p>
        </div>
        <div className="we-material">
          <h3>本期材料</h3>
          <p>
            {materialSummary?.total ?? 0} 篇笔记 ·{' '}
            {materialSummary?.reliableBody ?? 0} 篇有可靠正文
            <br />
            缺少正文的内容仅参与数据统计，不做正文分析。
          </p>
        </div>
      </section>
      <section className="we-panel" aria-labelledby="we-mode-title">
        <h2 id="we-mode-title">选择生成方式</h2>
        <div className="we-mode-grid">
          {[
            [
              'local',
              '本地数据周报',
              '免费 · 不调用 AI',
              single
                ? '账号指标、内容复盘与后续计划。可编辑文字，复制或导出。'
                : '指标汇总、账号对比、内容排名。快速查数，直接导出。',
            ],
            [
              'ai-direct',
              'AI 分析周报',
              '调用模型 · 可能产生费用',
              single
                ? '分析具体内容、候选问题和改进方向，形成下周行动。'
                : '分析账号差异、具体内容和改进方向，形成下周行动。',
            ],
          ].map(([value, title, fee, description]) => (
            <label
              key={value}
              className={`we-mode ${generationMode === value ? 'selected' : ''}`}
            >
              <input
                type="radio"
                name="generationMode"
                aria-label={title}
                value={value}
                checked={generationMode === value}
                onChange={() => setGenerationMode(value)}
              />
              <span className="we-mode-top">
                <span className="we-check">
                  {generationMode === value ? '✓ 当前选择' : '选用此版本'}
                </span>
              </span>
              <strong>{title}</strong>
              <span className="we-fee">{fee}</span>
              <p>{description}</p>
            </label>
          ))}
        </div>
        <div className="we-included">
          <div className="we-selection">
            <span>✓</span>
            <div>
              <h3>当前选择：{selection}</h3>
              <p>
                {single
                  ? ai
                    ? '结合已有材料分析内容，生成建议。'
                    : '汇总数据与规则复盘，文字可编辑。'
                  : `这份报告将包含以下 ${included.length} 个模块`}
              </p>
            </div>
          </div>
          <div className="we-included-grid">
            {included.map(([title, description]) => (
              <div key={title}>
                <strong>{title}</strong>
                <p>{description}</p>
              </div>
            ))}
          </div>
        </div>
        <div className="we-options">
          <span className="we-label">内容模块</span>
          <div className="we-checkboxes">
            {modules.map((m) => (
              <label className="ui-check" key={m.key}>
                <input
                  type="checkbox"
                  checked={m.required || m.checked}
                  disabled={m.required}
                  onChange={(e) => m.set?.(e.target.checked)}
                />
                {m.label}
                {m.required && ' · 必选'}
              </label>
            ))}
          </div>
        </div>
        {ai && (
          <div className="we-options">
            <label className="we-label" htmlFor="we-tone">
              AI 风格
            </label>
            <select
              id="we-tone"
              value={tone}
              onChange={(e) => setTone(e.target.value)}
            >
              <option value="direct">直接复盘</option>
              <option value="professional">专业分析</option>
              <option value="encouraging">鼓励型</option>
            </select>
          </div>
        )}
        <footer className="we-footer">
          <span>
            {selection} · {ai ? '可能产生费用' : '免费'}
          </span>
          <Button
            type="button"
            variant="primary"
            className="we-primary"
            onClick={ai ? onGenerateAI : onGenerateLocal}
            disabled={generating || missing || insufficient}
          >
            {generating
              ? '生成中…'
              : missing
                ? '先选择账号'
                : ai
                  ? '生成 AI 分析周报'
                  : '生成本地周报'}
          </Button>
        </footer>
      </section>
    </div>
  )
}
