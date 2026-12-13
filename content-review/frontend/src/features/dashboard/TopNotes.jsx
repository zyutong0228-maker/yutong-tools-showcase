import { useState } from 'react'
import { nullableNumber, rankTopContent, noteCoverClickRatePercent } from '../../utils/businessRules.js'
import { formatWholeNumber, formatPercentageValue } from '../../utils/numberFormat.js'
import { formatDashboardDate } from '../../utils/dashboardKpiSemantics.js'
import { Button, Tabs, tabPanelProps } from '../../components/ui/index.js'
import './TopNotes.css'

const metrics = [
  { key: 'views', label: '阅读' },
  { key: 'cover_click_rate', label: '封面点击率' },
  { key: 'saves', label: '收藏' },
  { key: 'comments', label: '评论' },
]
const columns = [{ key: 'views', label: '阅读' }, { key: 'cover_click_rate', label: '封面点击率' }, { key: 'likes', label: '点赞' }, { key: 'saves', label: '收藏' }, { key: 'comments', label: '评论' }]

export default function TopNotes({ notes = [], setPage }) {
  const [metric, setMetric] = useState('views')
  const label = metrics.find(item => item.key === metric).label
  const ranked = rankTopContent(notes, { metric, limit: 3 })
  const validCount = notes.filter(note => nullableNumber(note[metric]) !== null).length
  const maximum = nullableNumber(ranked[0]?.[metric]) || 0
  const openNote = note => setPage?.('analysis', { noteId: note.id })

  return (
    <section className="tn-panel" aria-labelledby="tn-heading">
      <header className="tn-header">
        <div className="tn-heading-line"><h2 id="tn-heading">TOP 笔记</h2><span className="tn-count">共 {notes.length} 篇</span></div>
        {setPage && <Button size="sm" onClick={() => setPage('notes')}>打开内容库</Button>}
      </header>
      <Tabs
        idPrefix="dashboard-top-notes"
        label="TOP 笔记排序指标"
        value={metric}
        onChange={setMetric}
        tabs={metrics.map(item => ({ value: item.key, label: `${item.label}榜` }))}
      />
      <div className="tn-results" aria-live="polite" {...tabPanelProps('dashboard-top-notes', metric)}>
        {ranked.length ? <div className="ui-table-wrap"><table className="ui-table">
          <caption className="sr-only">{label}榜，本周前 {ranked.length} 篇</caption>
          <thead><tr><th className="tn-rank-column">排名</th><th className="tn-note-column">笔记</th>{columns.map(column => <th key={column.key} className={column.key === metric ? 'is-active' : ''}>{column.label}</th>)}<th className="ui-table__action"><span className="sr-only">操作</span></th></tr></thead>
          <tbody>{ranked.map((note, index) => {
            const value = nullableNumber(note[metric])
            const tied = notes.filter(item => nullableNumber(item[metric]) === value).length > 1
            const rank = ranked.findIndex(item => nullableNumber(item[metric]) === value) + 1
            return <tr key={note.id ?? index}>
              <td className="tn-rank-column" aria-label={`${tied ? '并列' : ''}第 ${rank} 名`}><strong>{String(rank).padStart(2, '0')}</strong>{tied && <small>并列</small>}</td>
              <td className="tn-note-column"><span className="ui-table__title">{setPage && note.id != null ? <button type="button" className="tn-title-button" onClick={() => openNote(note)}>{note.title || '未命名笔记'}</button> : note.title || '未命名笔记'}<small>{formatDashboardDate(note.publish_date) || '日期待补充'}</small></span></td>
              {columns.map(column => {
                const columnValue = nullableNumber(note[column.key])
                const ratio = column.key === metric && maximum > 0 && columnValue != null ? Math.max(0, columnValue / maximum * 100) : 0
                return <td key={column.key} className={column.key === metric ? 'is-active' : ''}>
                  {column.key === 'cover_click_rate' ? formatPercentageValue(noteCoverClickRatePercent(note[column.key])) : formatWholeNumber(note[column.key])}
                  {column.key === metric && <span className="tn-ratio-track" aria-hidden="true"><i style={{ width: `${ratio}%` }} /></span>}
                </td>
              })}
              <td className="ui-table__action">{setPage && note.id != null && <Button variant="go" aria-label={`单篇诊断：${note.title || '未命名笔记'}`} onClick={() => openNote(note)}>单篇诊断</Button>}</td>
            </tr>
          })}</tbody>
        </table></div> : <div className="tn-empty"><strong>{notes.length ? `暂无可排序的${label}数据` : '这个数据期还没有笔记'}</strong><p>{notes.length ? '补充对应指标后，即可查看榜单。' : '导入笔记数据后，在这里找到值得复盘的内容。'}</p></div>}
      </div>
      {validCount < notes.length && <footer className="tn-footer">{notes.length - validCount} 篇缺少{label}数据，未参与排序</footer>}
    </section>
  )
}
