import { normalizeInsightText } from './DashboardPresentation.jsx'

export default function DashboardActions({ items, nextAction, setPage }) {
  const focusCount = items.filter(item => item.level === 'P1' || item.level === 'P2').length
  return (
    <section className="dashboard-actions" aria-labelledby="dashboard-actions-title">
      <header className="dashboard-section-header">
        <div className="dashboard-section-heading">
          <h2 id="dashboard-actions-title">下周行动</h2>
          <span>{focusCount > 0 ? `${focusCount} 项重点 · ` : ''}{items.length} 条建议</span>
        </div>
      </header>
      {items.length === 0 ? (
        <div className="dashboard-actions-empty">
          <strong>当前数据不足以生成动作建议</strong>
          <span>继续观察趋势，积累更多样本后再来查看</span>
        </div>
      ) : (
        <>
          <div className="dashboard-priority-action">
            <small>本周优先动作</small>
            <span>{normalizeInsightText(nextAction)}</span>
          </div>
          <ol className="dashboard-action-columns" style={{ '--dashboard-action-count': items.length }}>
            {items.map((item, index) => (
              <li key={item.id} className="dashboard-action-column">
                <span className="dashboard-action-number" aria-hidden="true">{String(index + 1).padStart(2, '0')}</span>
                <strong>{item.title}</strong>
                <span className="dashboard-action-reason">{item.reason}</span>
                {item.actionType !== 'trend' && (
                  <button type="button" className="ui-link" onClick={() => {
                    if (item.actionType === 'analysis') setPage?.('analysis')
                    else if (item.actionType === 'notes') setPage?.('notes')
                  }}>{item.actionLabel} →</button>
                )}
              </li>
            ))}
          </ol>
        </>
      )}
    </section>
  )
}
