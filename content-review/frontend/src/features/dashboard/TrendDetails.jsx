import { useState } from 'react'
import { Pagination } from '../../components/ui/index.js'
import { formatWholeNumber } from '../../utils/numberFormat.js'
import { trendMetricValue } from './trendSeries.js'

const percent = value => value == null ? '未提供' : `${value.toFixed(1)}%`

export default function TrendDetails({ rows, accounts, open, panelRef }) {
  const [page, setPage] = useState(1)
  const pageSize = 10
  const pageCount = Math.max(1, Math.ceil(rows.length / pageSize))
  const current = Math.min(page, pageCount)
  const multi = new Set(rows.map(row => row.account_id)).size > 1
  return <div ref={panelRef} id="dashboard-trend-details" className="trend-details" hidden={!open} role="region" aria-label="笔记明细">
    <div className="ui-table-wrap">
      <table className="ui-table">
        <caption className="sr-only">当前所选范围的全部笔记，按发布日期排序，每页10篇</caption>
        <thead><tr>{multi && <th>账号</th>}<th>发布时间</th><th className="trend-detail-note">笔记</th><th>观看量</th><th>互动量</th><th>互动率</th><th>封面点击率</th></tr></thead>
        <tbody>{rows.slice((current - 1) * pageSize, current * pageSize).map(row => <tr key={`${row.account_id}:${row.id}`}>
          {multi && <td className="trend-detail-account" data-label="账号" title={accounts.find(account => account.id === row.account_id)?.name}>{accounts.find(account => account.id === row.account_id)?.name || '未命名账号'}</td>}
          <td data-label="发布时间" title={row.publish_at?.replace('T', ' ').slice(0, 16) || row.week_date}>{row.publish_at?.replace('T', ' ').slice(0, 16) || row.week_date}</td>
          <td data-label="笔记" className="trend-detail-note" title={row.title || '未提供标题'}>{row.title || '未提供标题'}</td>
          <td data-label="观看量">{formatWholeNumber(row.views)}</td>
          <td data-label="互动量">{formatWholeNumber(trendMetricValue(row, 'total_interaction'))}</td>
          <td data-label="互动率">{percent(trendMetricValue(row, 'engagement_rate'))}</td>
          <td data-label="封面点击率">{percent(trendMetricValue(row, 'cover_click_rate'))}</td>
        </tr>)}</tbody>
      </table>
      {!rows.length && <p className="trend-details-empty">当前范围暂无笔记</p>}
    </div>
    <div className="trend-details-pager"><span>共 {rows.length} 篇</span><Pagination page={current} pageCount={pageCount} onChange={setPage} label="笔记明细翻页" /></div>
  </div>
}
