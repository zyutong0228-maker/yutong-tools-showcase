import { useAsyncResource } from '../../application/useAsyncResource.js'
import { isPhase3 } from '../../api'
import { useState, useMemo, useRef } from 'react'
import './AccountPage.css'
import { getAccounts, getNotes, mutateJson, requestKeys } from '../../application/services'
import {
  Button,
  Dialog,
  Drawer,
  EmptyState,
  Field,
  MoreMenu,
  PageHeader,
  SearchInput,
  Skeleton,
  Spinner,
  StatusDot,
  TextInput,
  useToast,
} from '../../components/ui/index.js'
import {
  countMissingPublishDate,
  formatDateKey,
  getLatestPublishDateAnchor,
  getPublishDate,
  getRecentDateWindow,
  isDateInWindow,
} from '../../utils/dateRange'
import { formatWholeNumber } from '../../utils/numberFormat'
import { AGGREGATED_ENGAGEMENT_LABEL, aggregateMetrics, getAccountPeriodStatus } from '../../utils/businessRules'

const STATUS_TONE_BY_KEY = {
  high: 'good',
  low: 'warn',
}

function AccountPage({ setPage, onAccountsChanged }) {
  const toast = useToast()
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [drawerMode, setDrawerMode] = useState('') // 'add' | 'edit'
  const [drawerAccount, setDrawerAccount] = useState(null)

  const [newName, setNewName] = useState('')
  const [newXhsId, setNewXhsId] = useState('')
  const [editName, setEditName] = useState('')
  const [editXhsId, setEditXhsId] = useState('')
  const editNameInputRef = useRef(null)

  const [searchQuery, setSearchQuery] = useState('')

  const [confirmOpen, setConfirmOpen] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState(null)

  const accountResource = useAsyncResource(requestKeys.accounts(), getAccounts)
  const notesResource = useAsyncResource(requestKeys.notes({ limit: 5000 }), options => getNotes({ limit: 5000 }, options))
  const accounts = useMemo(() => accountResource.data || [], [accountResource.data])
  const loading = accountResource.status === 'loading'
  const notesLoading = notesResource.status === 'loading'
  const notesError = notesResource.error ? '笔记数据加载失败：' + notesResource.error.message : ''
  const notesMap = useMemo(() => {
    const map = {}
    for (const note of notesResource.data || []) (map[note.account_id] ||= []).push(note)
    return map
  }, [notesResource.data])
  const syncAccountLists = async (options) => {
    await accountResource.reload()
    await onAccountsChanged?.(options)
  }

  const allNotes = useMemo(() => Object.values(notesMap).flat(), [notesMap])
  const dateAnchor = useMemo(() => getLatestPublishDateAnchor(allNotes), [allNotes])
  const recent7dWindow = useMemo(() => getRecentDateWindow(dateAnchor, 7), [dateAnchor])
  const dateAnchorLabel = formatDateKey(dateAnchor)
  const missingPublishDateCount = useMemo(() => countMissingPublishDate(allNotes), [allNotes])

  const computeAccountStats = (accountId) => {
    const notes = notesMap[accountId] || []
    if (notes.length === 0) {
      return { noteCount: 0, totalViews: 0, avgEngagement: null, lastPublish: '-', views7d: 0, notes7d: 0 }
    }
    const totalViews = notes.reduce((s, n) => s + (n.views || 0), 0)
    const lastPublish = notes
      .map(n => getPublishDate(n))
      .filter(Boolean)
      .sort((a, b) => b.getTime() - a.getTime())[0]

    const notes7dArr = notes.filter(n => isDateInWindow(getPublishDate(n), recent7dWindow))
    const avgEngagement = aggregateMetrics(notes7dArr, 1).engagement_rate
    const views7d = notes7dArr.reduce((s, n) => s + (n.views || 0), 0)
    const notes7d = notes7dArr.length

    return { noteCount: notes.length, totalViews, avgEngagement, lastPublish: formatDateKey(lastPublish) || '-', views7d, notes7d }
  }

  const formatNumber = (n) => formatWholeNumber(n)

  const accountStats = accounts.map(acc => ({
    ...acc,
    stats: computeAccountStats(acc.id),
  }))
  const normalizedSearch = searchQuery.trim().toLowerCase()
  const visibleAccountStats = normalizedSearch
    ? accountStats.filter(acc => (
      acc.name?.toLowerCase().includes(normalizedSearch) ||
      acc.xhs_id?.toLowerCase().includes(normalizedSearch)
    ))
    : accountStats

  const totalNotes = accountStats.reduce((s, a) => s + a.stats.noteCount, 0)
  const totalViews7d = accountStats.reduce((s, a) => s + a.stats.views7d, 0)
  const recentNotes = allNotes.filter(note => isDateInWindow(getPublishDate(note), recent7dWindow))
  const avgEngagementAll = aggregateMetrics(recentNotes, 1).engagement_rate

  const openDrawer = (mode, account = null) => {
    setDrawerMode(mode)
    setDrawerAccount(account)
    if (mode === 'add') {
      setNewName('')
      setNewXhsId('')
    } else if (mode === 'edit' && account) {
      setEditName(account.name)
      setEditXhsId(account.xhs_id || '')
    }
    setDrawerOpen(true)
  }

  const closeDrawer = () => {
    setDrawerOpen(false)
    setDrawerMode('')
    setDrawerAccount(null)
  }

  const handleDrawerCreate = async () => {
    if (!newName.trim()) {
      toast({ message: '请输入账号名称', tone: 'err' })
      return
    }
    try {
      const created = await mutateJson('/api/accounts', {
        method: 'POST', body: { name: newName.trim(), xhs_id: newXhsId.trim() }, mutation: 'account_change',
      })
      setNewName('')
      setNewXhsId('')
      await syncAccountLists({ selectAccountId: created.id })
      toast('账号创建成功')
      closeDrawer()
    } catch {
      toast({ message: '网络错误', tone: 'err' })
    }
  }

  const handleDrawerUpdate = async () => {
    if (!drawerAccount) return
    try {
      await mutateJson(`/api/accounts/${drawerAccount.id}`, {
        method: 'PUT', body: { name: editName.trim(), xhs_id: editXhsId.trim() }, mutation: 'account_change', accountId: drawerAccount.id,
      })
      await syncAccountLists()
      toast('账号更新成功')
      closeDrawer()
    } catch {
      toast({ message: '网络错误', tone: 'err' })
    }
  }

  const handleDrawerDelete = () => {
    if (!drawerAccount) return
    setDeleteTarget(drawerAccount)
    setConfirmOpen(true)
  }

  const closeDeleteConfirm = () => {
    setConfirmOpen(false)
    setDeleteTarget(null)
  }

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return
    setConfirmOpen(false)
    try {
      await mutateJson(`/api/accounts/${deleteTarget.id}`, { method: 'DELETE', mutation: 'account_change', accountId: deleteTarget.id })
      await syncAccountLists()
      toast(isPhase3() ? '账号已移除，可在空间设置恢复' : '账号已删除')
      closeDrawer()
    } catch {
      toast({ message: '网络错误', tone: 'err' })
    }
  }

  const goToDashboard = (accId) => {
    setPage?.('dashboard', { accountId: accId })
  }

  const goToImport = (accId) => {
    setPage?.('import', { accountId: accId })
  }

  const goToWeekly = (accId) => {
    setPage?.('import', { accountId: accId, tab: 'weekly' })
  }

  const drawerTitle = {
    add: '新增账号',
    edit: drawerAccount ? `编辑账号：${drawerAccount.name}` : '编辑账号',
  }[drawerMode] || ''

  const accountOverviewMetrics = [
    {
      label: '账号数',
      value: accounts.length,
      icon: (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M16 21v-2a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v2" />
          <circle cx="9.5" cy="7" r="4" />
          <path d="M22 21v-2a4 4 0 0 0-3-3.87" />
          <path d="M16 3.13a4 4 0 0 1 0 7.75" />
        </svg>
      ),
    },
    {
      label: '总笔记数',
      value: formatNumber(totalNotes),
      icon: (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
          <path d="M14 2v6h6" />
          <path d="M8 13h8" />
          <path d="M8 17h6" />
        </svg>
      ),
    },
    {
      label: '近 7 天观看',
      value: formatNumber(totalViews7d),
      icon: (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6-10-6-10-6Z" />
          <circle cx="12" cy="12" r="3" />
        </svg>
      ),
    },
    {
      label: AGGREGATED_ENGAGEMENT_LABEL,
      value: avgEngagementAll === null ? '暂无数据' : `${avgEngagementAll.toFixed(1)}%`,
      icon: (
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.6l-1-1a5.5 5.5 0 0 0-7.8 7.8l1 1L12 21l7.8-7.6 1-1a5.5 5.5 0 0 0 0-7.8Z" />
        </svg>
      ),
    },
  ]

  return (
    <div className="accounts-page">
      <PageHeader
        title="矩阵账号"
        actions={(
          <div className="accounts-header-tools">
            <SearchInput
              className="accounts-search-input"
              placeholder="搜索账号名称或小红书号"
              aria-label="搜索账号名称或小红书号"
              value={searchQuery}
              onChange={e => setSearchQuery(e.target.value)}
            />
            <Button variant="primary" onClick={() => openDrawer('add')}>新增账号</Button>
          </div>
        )}
      />

      <div className={`accounts-meta${notesError ? ' accounts-meta--error' : ''}`}>
        {notesLoading && (
          <span className="accounts-meta-item">
            <Spinner label="笔记数据加载中" />
            笔记数据加载中…
          </span>
        )}
        {notesError && <span className="accounts-meta-item">{notesError}</span>}
        {!notesLoading && !notesError && (
          <span className="accounts-meta-item">
            {dateAnchorLabel ? `当前数据期截至 ${dateAnchorLabel}` : '当前暂无有效发布日期'}
            {missingPublishDateCount > 0 && ` · ${missingPublishDateCount} 篇缺少发布日期，未纳入近 7 天统计`}
          </span>
        )}
      </div>

      <section className="accounts-metrics" aria-label="矩阵账号指标">
        {accountOverviewMetrics.map(metric => (
          <article key={metric.label} className="accounts-kpi-card">
            <span className="accounts-kpi-icon" aria-hidden="true">{metric.icon}</span>
            <div className="accounts-kpi-body">
              <span className="accounts-kpi-label">{metric.label}</span>
              <span className="accounts-kpi-value">{metric.value}</span>
            </div>
          </article>
        ))}
      </section>

      <section className="accounts-table-card" aria-label="矩阵账号列表">
        {loading ? (
          <div className="accounts-table-skeleton" aria-busy="true" aria-label="矩阵账号加载中">
            <Skeleton height={14} />
            {[0, 1, 2].map(row => <Skeleton key={row} height={42} />)}
          </div>
        ) : accounts.length === 0 ? (
          <EmptyState
            kind="noAccount"
            plain
            title="暂无账号"
            description="点击上方「新增账号」添加您的第一个小红书账号"
          />
        ) : visibleAccountStats.length === 0 ? (
          <EmptyState
            kind="noResult"
            plain
            title="未找到匹配账号"
            description="换个账号名称或小红书号试试"
          />
        ) : (
          <div className="accounts-table-wrap">
            <table className="ui-table accounts-table">
              <thead>
                <tr>
                  <th>账号</th>
                  <th>笔记数</th>
                  <th>近7天表现</th>
                  <th>{AGGREGATED_ENGAGEMENT_LABEL}</th>
                  <th>状态</th>
                  <th>最近发布</th>
                  <th className="ui-table__action accounts-col-action">操作</th>
                </tr>
              </thead>
              <tbody>
                {visibleAccountStats.map(acc => {
                  const eng = acc.stats.avgEngagement
                  const hasRecent = acc.stats.notes7d > 0
                  const accountStatus = getAccountPeriodStatus({
                    noteCount: acc.stats.notes7d,
                    views: acc.stats.views7d,
                    engagementRate: eng,
                  })

                  let perfDisplay
                  if (acc.stats.views7d === 0) {
                    if (!hasRecent) {
                      perfDisplay = <span className="accounts-muted-text">无近期发布</span>
                    } else {
                      perfDisplay = <span className="accounts-warn-text">暂无观看</span>
                    }
                  } else {
                    perfDisplay = (
                      <div className="accounts-performance">
                        <span className="accounts-performance-value">{formatNumber(acc.stats.views7d)}</span>
                        <span className="accounts-performance-note">近7天 {acc.stats.notes7d} 篇</span>
                      </div>
                    )
                  }

                  return (
                    <tr key={acc.id}>
                      <td>
                        <div className="accounts-account-cell">
                          <span className="accounts-account-name" title={acc.name}>{acc.name}</span>
                          <span className="accounts-account-id">小红书号：{acc.xhs_id || '-'}</span>
                        </div>
                      </td>
                      <td>{acc.stats.noteCount}</td>
                      <td>{perfDisplay}</td>
                      <td>
                        <span className={eng === null ? 'accounts-muted-text' : 'accounts-engagement'}>
                          {eng === null ? '暂无数据' : `${eng.toFixed(1)}%`}
                        </span>
                      </td>
                      <td>
                        <StatusDot tone={STATUS_TONE_BY_KEY[accountStatus.key] || 'neutral'}>{accountStatus.label}</StatusDot>
                      </td>
                      <td><span className="accounts-date">{acc.stats.lastPublish}</span></td>
                      <td className="ui-table__action accounts-col-action">
                        <div className="accounts-actions">
                          <Button variant="primary" size="sm" onClick={() => goToDashboard(acc.id)}>看板</Button>
                          <Button variant="secondary" size="sm" onClick={() => goToImport(acc.id)}>导入</Button>
                          <MoreMenu
                            items={[
                              { key: 'weekly', label: '周数据', onSelect: () => goToWeekly(acc.id) },
                              { key: 'edit', label: '编辑', onSelect: () => openDrawer('edit', acc) },
                            ]}
                          />
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <div className="accounts-status-legend">
        <StatusDot tone="good"><strong>本期高互动</strong>：当前周期互动率 ≥ 3%</StatusDot>
        <StatusDot><strong>本期常规</strong>：当前周期互动率 ≥ 2% 且 &lt; 3%</StatusDot>
        <StatusDot tone="warn"><strong>本期低互动</strong>：当前周期互动率 &lt; 2%</StatusDot>
        <StatusDot><strong>待激活</strong>：暂无近期发布或观看</StatusDot>
      </div>

      <Drawer
        open={drawerOpen}
        title={drawerTitle}
        onClose={closeDrawer}
        busy={confirmOpen}
        initialFocusRef={drawerMode === 'edit' ? editNameInputRef : undefined}
        footer={(drawerMode === 'add' || drawerMode === 'edit') ? (
          <>
            <Button variant="secondary" onClick={closeDrawer}>取消</Button>
            <Button variant="primary" onClick={drawerMode === 'add' ? handleDrawerCreate : handleDrawerUpdate}>
              {drawerMode === 'add' ? '添加账号' : '保存'}
            </Button>
          </>
        ) : null}
      >
        <div className="accounts-drawer-body">
          {drawerMode === 'add' && (
            <>
              <Field label="账号名称">
                <TextInput
                  type="text"
                  placeholder="如：示例账号A"
                  value={newName}
                  onChange={e => setNewName(e.target.value)}
                />
              </Field>
              <Field label="小红书 ID（选填）">
                <TextInput
                  type="text"
                  placeholder="如：demo_account_a"
                  value={newXhsId}
                  onChange={e => setNewXhsId(e.target.value)}
                />
              </Field>
            </>
          )}

          {drawerMode === 'edit' && drawerAccount && (
            <>
              <Field label="账号名称">
                <TextInput
                  ref={editNameInputRef}
                  type="text"
                  value={editName}
                  onChange={e => setEditName(e.target.value)}
                />
              </Field>
              <Field label="小红书 ID（选填）">
                <TextInput
                  type="text"
                  value={editXhsId}
                  onChange={e => setEditXhsId(e.target.value)}
                />
              </Field>
              <div className="accounts-danger-zone">
                <p>{isPhase3() ? '移除后可在空间设置中恢复，历史报告仍保留。' : '删除账号将同时清除该账号的所有笔记和周数据，此操作不可恢复。'}</p>
                <div>
                  <Button variant="danger" onClick={handleDrawerDelete}>
                    {isPhase3() ? '移除账号' : '删除账号'}
                  </Button>
                </div>
              </div>
            </>
          )}
        </div>
      </Drawer>

      <Dialog
        open={confirmOpen}
        title={isPhase3() ? '确认移除账号' : '确认删除账号'}
        description={isPhase3() ? '移除后可以恢复，已有报告不受影响。' : '删除后将移除该账号及相关数据，请谨慎操作。'}
        onClose={closeDeleteConfirm}
        actions={(
          <>
            <Button variant="secondary" onClick={closeDeleteConfirm}>取消</Button>
            <Button variant="danger" onClick={handleConfirmDelete}>
              {isPhase3() ? '确认移除' : '确认删除'}
            </Button>
          </>
        )}
      >
        <div
          className="accounts-delete-summary"
          style={{
            padding: '10px 12px',
            background: 'var(--ui-bg)',
            borderRadius: 'var(--ui-radius-md)',
            display: 'flex',
            flexDirection: 'column',
            gap: 4,
            fontSize: 12.5,
          }}
        >
          <div><strong>{isPhase3() ? '将移除：' : '将删除：'}{deleteTarget?.name || ''}</strong></div>
          <div>如果只是暂时不使用，建议先保留账号数据。</div>
        </div>
      </Dialog>
    </div>
  )
}

export default AccountPage
