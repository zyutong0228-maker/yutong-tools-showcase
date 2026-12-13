import _MaterialLevelHelp from "../MaterialLevelHelp.jsx"
import { useMemo, useState } from 'react'
import { buildMatrixPlainText } from '../../utils/weeklyReport/matrixReport.js'

const EMPTY_ACTION = {
  label: '暂无',
  action: '当前没有可执行且有依据的行动建议。',
  expected: '补充证据后再生成预期结果。',
  metric: '当前没有通过校验的验证指标。',
}

function MatrixEvidenceLimit({ limitations }) {
  if (!limitations?.length) return null
  return (
    <div className="matrix-ai-evidence-limit" title={limitations.join('；')}>
      <span>证据限制</span>
      <p><_MaterialLevelHelp>{limitations.slice(0, 2).join('；')}</_MaterialLevelHelp></p>
    </div>
  )
}

export default function MatrixAiHistoricalView({
  decision,
  report,
  aiReport,
  activeVersion,
  aiOptimizing,
  aiError,
  periodLabel,
  onBack,
  onSwitchVersion,
  onAiOptimize,
  onExport,
  historyMode = false,
}) {
  const [actionStatus, setActionStatus] = useState('')
  const experimentRows = decision.experiments.length ? decision.experiments : [EMPTY_ACTION]
  const plainText = useMemo(() => buildMatrixPlainText(report, periodLabel), [report, periodLabel])

  const copyReport = async () => {
    try {
      await navigator.clipboard.writeText(plainText)
      setActionStatus('已复制')
    } catch {
      setActionStatus('复制失败，请使用导出功能')
    }
    window.setTimeout(() => setActionStatus(''), 2200)
  }

  return (
    <main
      className="weekly-ai-result-page weekly-print-area matrix-ai-history-surface"
      data-matrix-renderer="historical-ai-longform"
      data-matrix-version={activeVersion}
    >
      {aiOptimizing && (
        <div className="weekly-ai-optimizing-overlay">
          <div className="loading-spinner" />
          <p>AI 正在生成矩阵周报，请稍候…</p>
        </div>
      )}

      {aiError && !aiOptimizing && (
        <div className="weekly-ai-error-banner weekly-no-print" role="alert">
          <span>{aiError}</span>
          {!historyMode && <button type="button" className="weekly-ai-optimize-link" onClick={onAiOptimize}>重试</button>}
        </div>
      )}

      {!historyMode && <header className="weekly-ai-result-top weekly-no-print">
        <div className="weekly-ai-result-title-block">
          <div className="weekly-ai-result-kicker">AI 研判结果</div>
          <h2>{activeVersion === 'ai' ? '矩阵 AI 运营周报' : '矩阵运营周报'}</h2>
          <div className="weekly-ai-result-meta">
            <span className={`weekly-report-badge ${activeVersion === 'ai' ? 'ai' : 'local'}`}>
              {decision.sourceLabel}
            </span>
            {activeVersion === 'ai' && <span className="weekly-kept-hint">本地周报已保留</span>}
            <span className="weekly-report-period">{periodLabel || '当前周期'}</span>
          </div>
        </div>

        <div className="weekly-ai-result-controls">
          {!historyMode && (
            <div className="weekly-version-tabs">
              <button
                type="button"
                className={`weekly-version-tab ${activeVersion === 'local' ? 'active' : ''}`}
                onClick={() => onSwitchVersion?.('local')}
                disabled={aiOptimizing}
              >
                本地周报
              </button>
              {(aiReport || decision.isTrustedAi) && (
                <button
                  type="button"
                  className={`weekly-version-tab ${activeVersion === 'ai' ? 'active' : ''}`}
                  onClick={() => onSwitchVersion?.('ai')}
                  disabled={aiOptimizing}
                >
                  {decision.sourceLabel === 'AI 优化版' ? 'AI优化版' : 'AI直接生成'}
                </button>
              )}
            </div>
          )}

          <div className="weekly-ai-result-actions">
            {!historyMode && (
              <button className="btn btn-primary" type="button" onClick={onAiOptimize} disabled={aiOptimizing}>
                {aiOptimizing ? 'AI生成中...' : activeVersion === 'ai' ? '重新AI优化' : 'AI优化矩阵周报'}
              </button>
            )}
            <button className="btn btn-secondary" type="button" onClick={copyReport}>复制文字</button>
            <button className="btn btn-secondary" type="button" onClick={onExport}>导出 Markdown</button>
            <button className="btn btn-secondary" type="button" onClick={() => window.print()}>导出 PDF</button>
            <button className="btn btn-outline" type="button" onClick={onBack}>{historyMode ? '返回报告历史' : '返回配置'}</button>
          </div>
          {actionStatus && <div className="weekly-ai-result-status" aria-live="polite">{actionStatus}</div>}
        </div>
      </header>}

      <div className="weekly-ai-decision-report">
        <div className="weekly-ai-decision-layout">
          <div className="weekly-ai-decision-main">
            <section className="weekly-ai-final-hero weekly-ai-section-hero">
              <div className="weekly-ai-grade-medal">
                <div className="weekly-ai-grade-circle">
                  <div className="weekly-ai-grade-core">
                    <b>{decision.statusMark}</b>
                    <strong>{decision.statusLabel}</strong>
                    <span>已读取数据，受证据约束。</span>
                  </div>
                </div>
                <div className="weekly-ai-orbit-card" aria-label="AI 研判罗盘">
                  <div className="weekly-ai-orbit-center">AI<br />研判<br />罗盘</div>
                  <div className="weekly-ai-orbit-node goal">Goal<br />复盘</div>
                  <div className="weekly-ai-orbit-node loop">Loop<br />校验</div>
                  <div className="weekly-ai-orbit-node evidence">Evidence<br />证据</div>
                  <div className="weekly-ai-orbit-node action">Action<br />动作</div>
                </div>
                <div className="weekly-ai-model-note">{decision.statusNote}</div>
              </div>

              <div className="weekly-ai-final-copy">
                <div className="weekly-ai-final-kicker">
                  <span className="weekly-ai-final-tag">本周主判断</span>
                  <span className="weekly-ai-final-source">{decision.sourceLabel}</span>
                </div>
                <h3>{decision.judgement}</h3>
                <div className="weekly-ai-reason-tags">
                  {decision.decisionTags.map((tag, index) => (
                    <span key={`${index}-${tag}`} className={index === decision.decisionTags.length - 1 ? 'warn' : ''}>{tag}</span>
                  ))}
                </div>
                <div className="weekly-ai-signal-strip">
                  {decision.signalItems.map(item => (
                    <div className="weekly-ai-signal-cell" key={item.label}>
                      <span>{item.label}</span>
                      <strong>{item.value}</strong>
                    </div>
                  ))}
                </div>
              </div>
            </section>

            <section className="weekly-ai-final-section weekly-ai-section-chain">
              <div className="weekly-ai-final-section-title">
                <div>
                  <h3>AI 判断链路</h3>
                  <p>把现象、根因、内容问题和验证方式放在同一条路径上。</p>
                </div>
                <span>{decision.facts.length} 条事实已引用</span>
              </div>
              <div className="weekly-ai-judgement-chain">
                {decision.chainCards.map((card, index) => (
                  <article className="weekly-ai-chain-card" key={card.title}>
                    <div className="weekly-ai-chain-index">{index + 1}</div>
                    <h4>{card.title}</h4>
                    <p>{card.text}</p>
                  </article>
                ))}
              </div>
              <MatrixEvidenceLimit limitations={decision.limitations} />
            </section>

            <section className="weekly-ai-final-section weekly-ai-section-resource">
              <div className="weekly-ai-final-section-title">
                <div>
                  <h3>资源取舍建议</h3>
                  <p>把 AI 的判断转成三类运营动作：优先排期、降低占比、小样本验证。</p>
                </div>
                <span>按现有证据排序</span>
              </div>
              <div className="weekly-ai-resource-grid">
                {decision.resources.map(card => (
                  <article className={`weekly-ai-resource-card ${card.tone}`} key={card.badge}>
                    <div className="weekly-ai-resource-badge">{card.badge}</div>
                    <h4>{card.title}</h4>
                    <p className="weekly-ai-resource-text">{card.text}</p>
                    <div className="weekly-ai-resource-meta">
                      <span>执行提示</span>
                      <p>{card.meta}</p>
                    </div>
                  </article>
                ))}
              </div>
              <MatrixEvidenceLimit limitations={decision.limitations} />
            </section>

            <section className="weekly-ai-final-section weekly-ai-section-structure">
              <div className="weekly-ai-final-section-title">
                <div>
                  <h3>正文结构建议</h3>
                  <p>只展示材料能力和可信校验允许形成的建议。</p>
                </div>
              </div>
              <div className="weekly-ai-structure-grid">
                <div className="weekly-ai-draft-panel">
                  <h4>建议改写顺序</h4>
                  {decision.structureSuggestions.map(card => (
                    <div className="weekly-ai-rewrite-block" key={card.title}>
                      <strong>{card.title}</strong>
                      {card.text}
                    </div>
                  ))}
                </div>
                <div className="weekly-ai-metric-panel">
                  <h4>矩阵事实指标</h4>
                  {decision.metricRows.map(row => (
                    <div className="weekly-ai-score-row" key={row.label}>
                      <span>{row.label}</span>
                      <div className="weekly-ai-score-bar">
                        {row.percent !== null && <i className={row.tone} style={{ width: `${row.percent}%` }} />}
                      </div>
                      <b>{row.value}</b>
                    </div>
                  ))}
                </div>
              </div>
              <MatrixEvidenceLimit limitations={decision.limitations} />
            </section>

            <section className="weekly-ai-final-section weekly-ai-section-experiments">
              <div className="weekly-ai-final-section-title">
                <div>
                  <h3>下周实验票据</h3>
                  <p>每张票据都能交给运营直接执行，结果用数据回收。</p>
                </div>
              </div>
              <div className="weekly-ai-experiment-grid">
                <div className="weekly-ai-experiment-head" aria-hidden="true">
                  <span>实验</span>
                  <span>执行动作</span>
                  <span>预期结果</span>
                  <span>验证指标</span>
                </div>
                {experimentRows.map(card => (
                  <article className="weekly-ai-experiment-card" key={`${card.label}-${card.action}`}>
                    <header><span>{card.label}</span></header>
                    <div className="weekly-ai-experiment-field action" data-label="执行动作">
                      <strong>执行动作</strong>
                      <p>{card.action}</p>
                    </div>
                    <div className="weekly-ai-experiment-field" data-label="预期结果">
                      <strong>预期结果</strong>
                      <p>{card.expected || '当前没有可靠的预期结果。'}</p>
                    </div>
                    <div className="weekly-ai-experiment-field metric" data-label="验证指标">
                      <strong>验证指标</strong>
                      <p>{card.metric || '当前没有通过校验的验证指标。'}</p>
                    </div>
                  </article>
                ))}
              </div>
              <MatrixEvidenceLimit limitations={decision.limitations} />
            </section>
          </div>

          <aside className="weekly-ai-final-sidebar">
            <section className="weekly-ai-side-panel">
              <h3>输出审计</h3>
              <div className="weekly-ai-audit-list">
                {decision.auditRows.map(row => (
                  <div className="weekly-ai-audit-item" key={row.title}>
                    <div>{row.mark}</div>
                    <p><strong>{row.title}</strong><span>{row.text}</span></p>
                  </div>
                ))}
              </div>
            </section>

            <section className="weekly-ai-side-panel">
              <h3>和本地周报的差异</h3>
              <div className="weekly-ai-diff-note">
                <div><strong>本地</strong><p>整理矩阵指标、账号表现和 TOP 内容事实。</p></div>
                <div><strong>AI</strong><p>只保留通过 P28F 校验的事实、推测和验证方向。</p></div>
                <div><strong>AI</strong><p>把验证方向填入资源建议和实验票据。</p></div>
                <div><strong>AI</strong><p>证据不足时保留模块并显示克制空状态。</p></div>
              </div>
            </section>

            <section className="weekly-ai-side-panel">
              <h3>AI 可信度</h3>
              {decision.confidenceRows.map(row => (
                <div className="weekly-ai-side-score" key={row.label}>
                  <span>{row.label}</span>
                  <div className="weekly-ai-score-bar" />
                  <b>{row.value}</b>
                </div>
              ))}
              <MatrixEvidenceLimit limitations={decision.limitations} />
            </section>
          </aside>
        </div>
      </div>
    </main>
  )
}
