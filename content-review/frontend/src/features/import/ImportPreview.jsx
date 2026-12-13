import { Banner, Button, Checkbox, Spinner, StatusDot } from '../../components/ui'
import { actionReasonText, fieldErrorText } from './importReasonText.js'

export default function ImportPreview({ preview, mode, checked, setChecked, importing, onReset, excelOptions = {}, onConfirm }) {
  if (!preview) return null
  const summary = preview.summary || {}
  const items = preview.items || []
  const isExcel = mode === 'excel'
  const isText = mode === 'text' || mode === 'content'
  const hasWarnings = items.some(it => it.warnings?.length > 0)
  const hasErrors = items.some(it => it.field_errors?.length > 0)
  const { overwrite: excelOverwrite, setOverwrite: setExcelOverwrite, loading: excelLoading, recalcStatus: excelRecalcStatus } = excelOptions
  const totalCount = preview?.summary?.total_count || 0
  const confirmableCount = (summary.insert_count || 0) + (summary.update_count || 0)
  const canConfirm = totalCount > 0 && confirmableCount > 0

  const coverStatusLabel = {
    empty: '无封面',
    invalid_url: '链接无效',
    valid_url: '有封面链接',
    xhs_cdn_warning: '小红书 CDN 风险',
  }

  const coverStatusClass = {
    empty: 'neutral',
    invalid_url: 'bad',
    valid_url: 'good',
    xhs_cdn_warning: 'warn',
  }

  const rowStatusClass = {
    insert: 'insert',
    update: 'update',
    skip: 'skip',
    review: 'review',
    valid: 'insert',
    warning: 'review',
    error: 'error',
    duplicate: 'review',
    supplement: 'update',
  }

  const rowStatusLabel = {
    insert: '新增',
    update: '更新',
    skip: '跳过',
    review: '待确认',
    valid: '新增',
    warning: '注意',
    error: '异常',
    duplicate: '重复',
    supplement: '补充',
  }

  const dateStatusLabel = {
    valid: '日期有效',
    inferred: '年份已按可靠锚点推断',
    review: '日期待确认',
    missing: '日期待确认',
    invalid: '日期无效',
  }

  const stats = [
    { key: 'insert', label: '新增', value: summary.insert_count ?? summary.valid_count ?? 0 },
    { key: 'update', label: '更新', value: summary.update_count || 0 },
    { key: 'skip', label: '跳过', value: summary.skip_count ?? summary.skipped_count ?? 0 },
    { key: 'error', label: '异常', value: summary.error_count || 0 },
    { key: 'review', label: '待确认', value: summary.review_count || 0 },
  ]

  return (
    <div className="import-preview-section">
      <div className="import-preview-header">
        <div>
          <h3 className="import-preview-title">导入预览</h3>
          <p className="import-preview-subtitle">
            目标账号：<strong>{preview.account?.name}</strong>
          </p>
        </div>
        <Button variant="secondary" size="sm" onClick={onReset}>重新上传</Button>
      </div>

      <div className="import-preview-stats">
        {stats.map(stat => (
          <div key={stat.key} className="import-stat-card">
            <span className="import-stat-label">
              <span className={`import-stat-dot import-stat-dot--${stat.key}`} />
              {stat.label}
            </span>
            <span className={`import-stat-value${stat.value === 0 ? ' is-zero' : ''}`}>
              {stat.value} <span className="import-stat-unit">条</span>
            </span>
          </div>
        ))}
      </div>

      {(summary.missing_date_count || 0) > 0 && (
        <Banner tone="warn">
          <span><strong>注意：</strong>本次有 {summary.missing_date_count} 条记录的发布日期缺失或待确认。可导入的正文、封面和图片材料仍可保存，补充真实日期前不会进入近 7 天、周报、趋势等时间范围统计。</span>
        </Banner>
      )}

      {isExcel && excelRecalcStatus === 'loading' && (
        <div className="import-preview-soft-hint">
          <Spinner label="正在重新计算预览" />
          <span>正在按当前选项重新计算预览...</span>
        </div>
      )}
      {isExcel && excelRecalcStatus === 'success' && (
        <div className="import-preview-soft-hint is-success">
          <StatusDot tone="good">已按当前选项更新预览</StatusDot>
        </div>
      )}

      <div className="import-preview-table-card">
        <div className="import-preview-table-wrap ui-table-wrap">
          <table className={`ui-table import-preview-table${hasWarnings ? '' : ' pv-no-warnings'}${hasErrors ? ' pv-has-errors' : ' pv-no-errors'}`}>
            <colgroup>
              <col className="import-col-w-rownum" />
              <col className="import-col-w-title" />
              <col className="import-col-w-date" />
              <col className="import-col-w-cover" />
              <col className="import-col-w-errors" />
              <col className="import-col-w-status" />
            </colgroup>
            <thead>
              <tr>
                <th>行号</th>
                <th>标题</th>
                <th>发布时间</th>
                <th>封面状态</th>
                <th>错误详情</th>
                <th>计划动作</th>
              </tr>
            </thead>
            <tbody>
              {items.length === 0 ? (
                <tr>
                  <td className="import-preview-empty-cell" colSpan="6">暂无可预览数据</td>
                </tr>
              ) : items.map((it, idx) => {
                const action = it.planned_action || it.row_status
                const actionReason = actionReasonText(action, it.warnings)
                return (
                  <tr key={idx}>
                    <td>{it.row_number || '-'}</td>
                    <td className="import-col-title" title={it.title}>
                      <span className="import-col-title-text">{it.title || '-'}</span>
                      {isText && (
                        <div className="import-col-subtext">
                          正文：{it.body_status === 'present' ? '已识别' : '缺失'}
                          {it.content_excerpt ? `，${it.content_excerpt}` : ''}
                          {`；图片 URL：${it.image_url_count || 0} 个`}
                        </div>
                      )}
                    </td>
                    <td className={`import-col-date ${!it.publish_date ? 'is-missing' : ''}`}>
                      <div>{it.publish_date ? it.publish_date : '未识别'}</div>
                      {isText && (
                        <div className="import-col-subtext">
                          {dateStatusLabel[it.date_status] || '日期状态待确认'}
                          {it.publish_location ? `，地区：${it.publish_location}` : ''}
                          {!it.enters_date_statistics ? '，暂不进入时间统计' : ''}
                        </div>
                      )}
                    </td>
                    <td className="import-col-cover">
                      {it.cover_status ? (
                        <span className={`import-cover-status import-cover-status--${coverStatusClass[it.cover_status] || 'neutral'}`}>
                          {coverStatusLabel[it.cover_status] || it.cover_status}
                        </span>
                      ) : '—'}
                      {isText && (it.body_image_page_count ?? it.body_image_url_count) > 0 && (
                        <div className="import-col-subtext">正文图片 {it.body_image_page_count ?? it.body_image_url_count} 张</div>
                      )}
                    </td>
                    <td className="import-col-errors">
                      {it.field_errors?.length > 0
                        ? it.field_errors.map((error, errorIndex) => (
                          <div key={errorIndex} className="import-field-error">
                            {fieldErrorText(error)}
                          </div>
                        ))
                        : '-'}
                    </td>
                    <td className="import-col-status">
                      <span className={`import-row-status import-row-status--${rowStatusClass[action] || 'skip'}`}>
                        {rowStatusLabel[action] || action}
                      </span>
                      {actionReason && <div className="import-action-reason">{actionReason}</div>}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
        <div className="import-preview-more">已展示本次解析的全部记录，计划动作将按当前预览执行。</div>
      </div>

      {!canConfirm && (
        <div className="import-preview-empty-error">
          <Banner tone="err">
            <div>
              <div>未解析到可导入笔记，请检查文本格式。</div>
              {isText && (
                <div className="import-preview-empty-guide">请使用油猴脚本导出的完整格式，必须包含 ---笔记START---、标题、正文、封面、---笔记END---。</div>
              )}
            </div>
          </Banner>
        </div>
      )}

      {canConfirm && (
        <div className="import-preview-footer">
          <div className="import-preview-footer-info">
            <div className="import-preview-account-hint">
              目标账号：<strong>{preview.account?.name}</strong>
            </div>
            {(summary.missing_date_count || 0) > 0 && (
              <div className="import-preview-footer-warning">
                {summary.missing_date_count} 条记录的日期待确认，材料可保存，当前不会进入近 7 天、周报、趋势统计
              </div>
            )}
          </div>
          <div className="import-preview-footer-actions">
            <div className="import-preview-footer-checkboxes">
              {isExcel && (
                <div className="import-preview-overwrite-wrap">
                  <Checkbox
                    className="import-checkbox-row"
                    label="更新已存在笔记的数据"
                    checked={excelOverwrite}
                    onChange={e => setExcelOverwrite(e.target.checked)}
                    disabled={excelLoading}
                  />
                  <span className="import-overwrite-hint">仅在确认 Excel 数据更准确时开启</span>
                </div>
              )}
              <Checkbox
                className="import-checkbox-row"
                label="已核对，确认导入"
                checked={checked}
                onChange={e => setChecked(e.target.checked)}
              />
            </div>
            <Button
              variant="primary"
              loading={importing}
              loadingText="导入中..."
              onClick={onConfirm}
              disabled={!checked || totalCount === 0 || importing}
            >
              确认导入
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}
