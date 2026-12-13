import NoteDetailPanel from './NoteDetailPanel.jsx'
import { getNoteAccountRouteIds, resolveNoteAccountSelection } from './noteAccountSelection.js'
import { isPhase3 } from '../../api'
import { useState, useEffect, useRef } from 'react'
import './NotesPage.css'
import {
  Button,
  Checkbox,
  Dialog,
  Drawer,
  EmptyState,
  Icon,
  PageHeader,
  Pagination,
  SearchInput,
  SegmentedControl,
  Select,
  Skeleton,
  TextInput,
  useToast,
} from '../../components/ui'
import { getNotes, mutateJson, requestKeys } from '../../application/services'
import { useAsyncResource } from '../../application/useAsyncResource'
import { formatCoverClickRate, getCoverClickRateValue, getDateShortcutRange } from '../../utils/noteMetrics'
import { classifyContent } from '../../utils/businessRules'
import { buildPerformanceTags } from '../../utils/noteDetailAnalysis.js'
import {
  DATA_DISPLAY,
  formatMetricValue,
  formatPercentageValue,
  getDataCompletenessStatus,
  toMetricNumber,
} from '../../utils/numberFormat'

const SORTABLE_HEADERS = [
  { key: 'views', label: '阅读', colClass: 'col-num' },
  { key: 'likes', label: '点赞', colClass: 'col-num' },
  { key: 'saves', label: '收藏', colClass: 'col-num' },
  { key: 'comments', label: '评论', colClass: 'col-num' },
  { key: 'engagement', label: '互动率', colClass: 'col-rate' },
  { key: 'cover_click_rate', label: '封面点击率', colClass: 'col-rate' },
  { key: 'publish_date', label: '发布时间', colClass: 'col-date' },
]

const DATE_SHORTCUTS = [
  { key: 'all', label: '全部' },
  { key: '7', label: '近7天', days: 7 },
  { key: '14', label: '近14天', days: 14 },
  { key: '30', label: '近30天', days: 30 },
  { key: 'custom', label: '自定义' },
]

const DATE_SHORTCUT_OPTIONS = DATE_SHORTCUTS.map(opt => ({ value: opt.key, label: opt.label }))

const PAGE_SIZE_OPTIONS = [
  { value: 10, label: '10 条' },
  { value: 20, label: '20 条' },
  { value: 50, label: '50 条' },
  { value: 'all', label: '全部' },
]

function NotesPage({ accountId, accounts, setPage, dataVersion = 0, routeState, onRouteStateChange }) {
  const initialSort = routeState?.sort || 'views'
  const toast = useToast()
  const [notes, setNotes] = useState([])
  const [sortBy, setSortBy] = useState(initialSort.replace(/-asc$/, ''))
  const [sortOrder, setSortOrder] = useState(initialSort.endsWith('-asc') ? 'asc' : 'desc')
  const [search, setSearch] = useState(routeState?.query || '')
  const [dateStart, setDateStart] = useState(routeState?.from || '')
  const [dateEnd, setDateEnd] = useState(routeState?.to || '')
  const [dateShortcut, setDateShortcut] = useState(() => routeState?.period === 'all' ? 'all' : routeState?.period === 'custom' ? 'custom' : String(Number.parseInt(routeState?.period || '0', 10)))
  const [noteAccounts, setNoteAccounts] = useState([])
  const [selectedNote, setSelectedNote] = useState(null)
  const [currentPage, setCurrentPage] = useState(routeState?.page || 1)
  const [pageSize, setPageSize] = useState(10)
  const [deleteConfirmNote, setDeleteConfirmNote] = useState(null)
  const [deleteError, setDeleteError] = useState('')
  const [deletingNoteId, setDeletingNoteId] = useState(null)
  const [accountPickerOpen, setAccountPickerOpen] = useState(false)
  const accountPickerRef = useRef(null)
  const notesRequestParams = { accountIds: noteAccounts, sort: sortBy, limit: 500 }
  const notesResource = useAsyncResource(
    noteAccounts.length ? requestKeys.notes(notesRequestParams) : null,
    ({ signal, force }) => getNotes({ sort: sortBy, limit: 500 }, { signal, force }),
    dataVersion,
  )
  const loading = notesResource.status === 'loading'

  useEffect(() => {
    setCurrentPage(1)
  }, [search, dateStart, dateEnd, sortBy, sortOrder, noteAccounts])

  useEffect(() => {
    if (accounts.length === 0) return
    const nextNoteAccounts = resolveNoteAccountSelection({ accountId, routeAccountIds: routeState?.accountIds, accounts })
    if (nextNoteAccounts.length !== noteAccounts.length || nextNoteAccounts.some((id, index) => id !== noteAccounts[index])) {
      setNoteAccounts(nextNoteAccounts)
    }
  }, [accountId, accounts, routeState?.accountIds])

  // 账号多选面板:点击面板外部收起
  useEffect(() => {
    if (!accountPickerOpen) return
    const onMouseDown = (event) => {
      if (accountPickerRef.current && !accountPickerRef.current.contains(event.target)) {
        setAccountPickerOpen(false)
      }
    }
    document.addEventListener('mousedown', onMouseDown)
    return () => document.removeEventListener('mousedown', onMouseDown)
  }, [accountPickerOpen])

  useEffect(() => {
    if (!noteAccounts.length) {
      setNotes([])
      return
    }
    if (notesResource.status === 'success' || notesResource.status === 'empty') {
      setNotes((notesResource.data || []).filter(note => noteAccounts.includes(note.account_id)))
    }
  }, [noteAccounts, notesResource.data, notesResource.status])

  useEffect(() => {
    if (!routeState) return
    const routeSort = routeState.sort || 'views'
    setSortBy(routeSort.replace(/-asc$/, ''))
    setSortOrder(routeSort.endsWith('-asc') ? 'asc' : 'desc')
    setSearch(routeState.query || '')
    setCurrentPage(routeState.page || 1)
    if (routeState.period === 'all') {
      setDateShortcut('all')
      setDateStart('')
      setDateEnd('')
    } else if (routeState.period === 'custom') {
      setDateShortcut('custom')
      setDateStart(routeState.from || '')
      setDateEnd(routeState.to || '')
    } else {
      const days = Number.parseInt(routeState.period, 10)
      setDateShortcut(String(days))
      const range = getDateShortcutRange(notes, days)
      setDateStart(range.start)
      setDateEnd(range.end)
    }
    if (routeState.noteId) {
      setSelectedNote(notes.find(note => Number(note.id) === Number(routeState.noteId)) || null)
    } else {
      setSelectedNote(null)
    }
  }, [notes, routeState])

  const filtered = notes.filter(n => {
    const matchSearch = (n.title || '').toLowerCase().includes(search.toLowerCase())
    const pd = n.publish_date || ''
    const matchStart = !dateStart || pd >= dateStart
    const matchEnd = !dateEnd || pd <= dateEnd
    return matchSearch && matchStart && matchEnd
  })

  const getEngagementValue = (note) => {
    const status = getDataCompletenessStatus(note, ['views', 'likes', 'saves', 'comments'])
    if (!status.complete) return null
    const views = toMetricNumber(note.views)
    const likes = toMetricNumber(note.likes)
    const saves = toMetricNumber(note.saves)
    const comments = toMetricNumber(note.comments)
    if (views === null || likes === null || saves === null || comments === null) return null
    if (views === 0) return 0
    return Math.min(((likes + saves + comments) / views) * 100, 100)
  }

  const getEngagement = (note) => {
    const status = getDataCompletenessStatus(note, ['views', 'likes', 'saves', 'comments'])
    if (status.missingFields.length > 0) return DATA_DISPLAY.notImported
    if (status.invalidFields.length > 0) return DATA_DISPLAY.invalid
    if (status.emptyFields.length > 0) return DATA_DISPLAY.incomplete
    const value = getEngagementValue(note)
    if (value === null) return DATA_DISPLAY.missing
    return formatPercentageValue(value, { normalizePercent: false })
  }

  const sorted = [...filtered].sort((a, b) => {
    let av, bv
    switch (sortBy) {
      case 'likes': av = a.likes || 0; bv = b.likes || 0; break
      case 'saves': av = a.saves || 0; bv = b.saves || 0; break
      case 'comments': av = a.comments || 0; bv = b.comments || 0; break
      case 'publish_date': av = a.publish_at || a.publish_date || ''; bv = b.publish_at || b.publish_date || ''; break
      case 'cover_click_rate':
        av = getCoverClickRateValue(a) ?? 0
        bv = getCoverClickRateValue(b) ?? 0
        break
      case 'engagement':
        av = getEngagementValue(a) ?? 0
        bv = getEngagementValue(b) ?? 0
        break
      default: av = a.views || 0; bv = b.views || 0
    }
    if (sortBy === 'publish_date') {
      return sortOrder === 'asc' ? av.localeCompare(bv) : bv.localeCompare(av)
    }
    return sortOrder === 'asc' ? av - bv : bv - av
  })

  const formatNum = (value, record, field) => formatMetricValue(value, { record, field })

  const formatPublishTime = note => {
    if (!note?.publish_date) return '-'
    const time = note.publish_at?.slice(11, 16)
    return time ? `${note.publish_date.slice(0, 10)} ${time}` : note.publish_date.slice(0, 10)
  }

  // 列表「发布时间」列拆成日期/时间两行展示,取值口径与 formatPublishTime 一致
  const formatPublishDateParts = note => {
    if (!note?.publish_date) return { date: '-', time: '' }
    const time = note.publish_at?.slice(11, 16)
    return { date: note.publish_date.slice(0, 10), time: time || '' }
  }

  const contentClassification = classifyContent(filtered, { topLimit: 5, topMetric: 'views' })
  const containsNote = (list, note) => list.some(item => Number(item.id) === Number(note.id))
  const noteDiagnoses = {}
  filtered.forEach(note => {
    const tags = buildPerformanceTags(note, {
      isViral: containsNote(contentClassification.viral, note),
      isTop: containsNote(contentClassification.top, note),
      isProblem: containsNote(contentClassification.problem_items, note),
    })
    noteDiagnoses[note.id] = { visible: tags, allTags: tags, extraCount: 0 }
  })

  const getNoteTags = (noteId) => noteDiagnoses[noteId]?.visible || []

  const sifted = sorted

  const isAll = pageSize === 'all'
  const totalItems = sifted.length
  const totalPages = isAll ? 1 : (totalItems > 0 ? Math.ceil(totalItems / pageSize) : 1)
  const safePage = isAll ? 1 : Math.min(Math.max(currentPage, 1), totalPages)
  const startIndex = isAll ? 0 : (safePage - 1) * pageSize
  const endIndex = isAll ? totalItems : Math.min(startIndex + pageSize, totalItems)
  const paginatedData = sifted.slice(startIndex, endIndex)

  useEffect(() => {
    if (pageSize !== 'all') {
      const totalItems = sifted.length
      const tp = totalItems > 0 ? Math.ceil(totalItems / pageSize) : 1
      if (currentPage > tp) {
        setCurrentPage(Math.max(tp, 1))
      }
    }
  }, [sifted.length, pageSize, currentPage])

  const parseNoteContentSections = (content) => {
    const empty = {
      pageDescription: '',
      hashtags: '',
      coverOcr: '',
      bodyOcr: '',
      collectStatus: '',
      plainContent: '',
      imageUrls: [],
      coverUrl: '',
      hasStructuredSections: false,
      contentType: '未识别',
      completeness: '无内容'
    }
    if (!content || !content.trim()) return empty

    const isMeaningless = (text) => {
      if (!text) return true
      const t = text.trim()
      const bad = ['[未执行]', '未执行', '[识别失败]', '识别失败', 'OCR失败', '无']
      return bad.includes(t) || t === ''
    }

    const extractSection = (text, name) => {
      const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
      const regex = new RegExp(`【${escaped}】\\s*([\\s\\S]*?)(?=\\s*【|$)`, '')
      const m = text.match(regex)
      return m ? m[1].trim() : ''
    }

    const extractBodyOcr = (text) => {
      const m = text.match(/【正文图片 OCR】\s*([\s\S]*?)(?=\s*【采集状态】|$)/)
      return m ? m[1].trim() : ''
    }

    const hasStructured = /【页面描述】|【话题标签】|【封面 OCR】|【正文图片 OCR】|【采集状态】/.test(content)

    if (!hasStructured) {
      const hashtagOnly = content.match(/^(#[^#\s]+(\s+#[^#\s]+)*)$/)
      if (hashtagOnly) {
        return { ...empty, hashtags: content.trim(), plainContent: content.trim(), contentType: '纯标签', completeness: '仅标签' }
      }
      const imgUrls = [...(content.match(/https?:\/\/[^\s"<>]+\.(jpg|jpeg|png|gif|webp)/gi) || [])]
      const ct = content.length > 200 ? '普通长文' : '普通短文'
      return { ...empty, plainContent: content.trim(), imageUrls: imgUrls, contentType: ct, completeness: '完整' }
    }

    const pageDesc = extractSection(content, '页面描述')
    const hashtags = extractSection(content, '话题标签')
    const coverOcr = extractSection(content, '封面 OCR')
    const bodyOcr = extractBodyOcr(content)
    const collectStatus = extractSection(content, '采集状态')

    const pd = isMeaningless(pageDesc) ? '' : pageDesc
    const ht = isMeaningless(hashtags) ? '' : hashtags
    const co = isMeaningless(coverOcr) ? '' : coverOcr
    const bo = isMeaningless(bodyOcr) ? '' : bodyOcr
    const cs = isMeaningless(collectStatus) ? '' : collectStatus

    let contentType = '普通图文'
    let completeness = '完整'

    if (pd && bo) {
      contentType = '混合长文'
      completeness = '完整'
    } else if (bo && !pd) {
      contentType = '纯图片长文'
      completeness = bo ? 'OCR正文可用' : '不完整'
    } else if (pd && !bo) {
      contentType = '普通图文'
      completeness = ht ? '基本完整' : '基本完整'
    }

    if (!pd && !bo && !ht && !co) {
      contentType = '未识别'
      completeness = '无有效内容'
    } else if (!pd && !bo && ht) {
      contentType = '纯标签'
      completeness = '仅标签'
    } else if (bo && !pd && !ht) {
      contentType = '纯图片长文'
      completeness = 'OCR正文可用'
    }

    const imgUrls = [...(content.match(/https?:\/\/[^\s"<>]+\.(jpg|jpeg|png|gif|webp)/gi) || [])]

    return {
      pageDescription: pd,
      hashtags: ht,
      coverOcr: co,
      bodyOcr: bo,
      collectStatus: cs,
      plainContent: content.trim(),
      imageUrls: imgUrls,
      coverUrl: '',
      hasStructuredSections: true,
      contentType,
      completeness
    }
  }

  const toggleSort = (field) => {
    const nextOrder = sortBy === field && sortOrder === 'desc' ? 'asc' : 'desc'
    if (sortBy === field) {
      setSortOrder(nextOrder)
    } else {
      setSortBy(field)
      setSortOrder('desc')
    }
    onRouteStateChange?.({ sort: nextOrder === 'asc' ? `${field}-asc` : field, page: 1 }, { replace: false })
  }

  // 账号多选:只改内容库勾选和网址，不切换全局当前账号
  const accountPickerLabel = (() => {
    if (accounts.length === 0 || noteAccounts.length >= accounts.length) return '全部账号'
    if (noteAccounts.length <= 2) {
      return accounts.filter(a => noteAccounts.includes(Number(a.id))).map(a => a.name).join('、')
    }
    return `已选 ${noteAccounts.length} 个账号`
  })()

  const updateNoteAccounts = (nextAccountIds) => {
    const normalizedIds = [...new Set(nextAccountIds.map(Number))].sort((a, b) => a - b)
    setNoteAccounts(normalizedIds)
    onRouteStateChange?.({ accountIds: getNoteAccountRouteIds(normalizedIds, accountId) }, { replace: true })
  }

  const toggleNoteAccount = (id) => {
    const numId = Number(id)
    if (numId === Number(accountId)) return
    if (noteAccounts.includes(numId)) {
      if (noteAccounts.length <= 1) return
      updateNoteAccounts(noteAccounts.filter(pid => pid !== numId))
    } else {
      updateNoteAccounts([...noteAccounts, numId])
    }
  }

  const selectAllNoteAccounts = () => {
    updateNoteAccounts(accounts.map(a => Number(a.id)))
  }

  // 有当前账号时清空只留当前账号，否则保留第一个账号
  const clearNoteAccounts = () => {
    if (accounts.length > 0) updateNoteAccounts([Number(accountId || accounts[0].id)])
  }

  const resetFilters = () => {
    setSearch('')
    setDateStart('')
    setDateEnd('')
    setDateShortcut('all')
    const normalizedIds = accountId ? [Number(accountId)] : accounts.map(a => Number(a.id)).sort((a, b) => a - b)
    setNoteAccounts(normalizedIds)
    onRouteStateChange?.({ period: 'all', from: '', to: '', query: '', page: 1, accountIds: getNoteAccountRouteIds(normalizedIds, accountId) }, { replace: true })
  }

  const handleCustomDateStart = (value) => {
    setDateShortcut('custom')
    setDateStart(value)
    if (value && dateEnd && value <= dateEnd) onRouteStateChange?.({ period: 'custom', from: value, to: dateEnd, page: 1 }, { replace: true })
  }

  const handleCustomDateEnd = (value) => {
    setDateShortcut('custom')
    setDateEnd(value)
    if (dateStart && value && dateStart <= value) onRouteStateChange?.({ period: 'custom', from: dateStart, to: value, page: 1 }, { replace: true })
  }

  const handleDeleteNote = async (note) => {
    setDeleteError('')
    setDeletingNoteId(note.id)
    try {
      await mutateJson(`/api/notes/${note.id}`, { method: 'DELETE', mutation: 'note_delete', accountId: note.account_id })
      setNotes(prev => prev.filter(n => n.id !== note.id))
      if (selectedNote?.id === note.id) setSelectedNote(null)
      if (routeState?.noteId === note.id) onRouteStateChange?.({ noteId: null }, { replace: true })
      setDeleteConfirmNote(null)
      toast(isPhase3() ? '笔记已移除，可在空间设置恢复' : '笔记已删除')
    } catch (err) {
      setDeleteError(err.message || '删除失败，请稍后重试')
    } finally {
      setDeletingNoteId(null)
    }
  }

  const applyDateShortcut = (option) => {
    setDateShortcut(option.key)
    if (option.key === 'all') {
      setDateStart('')
      setDateEnd('')
      onRouteStateChange?.({ period: 'all', from: '', to: '', page: 1 }, { replace: true })
      return
    }
    if (option.key === 'custom') return
    const range = getDateShortcutRange(notes, option.days)
    setDateStart(range.start)
    setDateEnd(range.end)
    onRouteStateChange?.({ period: `${option.days}d`, from: '', to: '', page: 1 }, { replace: true })
  }

  const openNote = (note) => {
    setSelectedNote(note)
    onRouteStateChange?.({ noteId: note.id })
  }

  const closeNote = () => {
    setSelectedNote(null)
    onRouteStateChange?.({ noteId: null }, { replace: true })
  }

  const changePage = (page) => {
    setCurrentPage(page)
    onRouteStateChange?.({ page }, { replace: false })
  }

  if (loading) {
    return (
      <div className="notes-page-v2">
        <PageHeader title="内容库" />
        <div className="notes-skeletons" aria-busy="true" aria-label="加载笔记中">
          <Skeleton height={78} />
          <div className="notes-table-panel notes-skeleton-panel">
            {Array.from({ length: 8 }, (_, idx) => (
              <div key={idx} className="notes-skeleton-row">
                <Skeleton width={34} height={28} />
                <Skeleton height={14} />
                <Skeleton height={14} />
                <Skeleton height={14} />
                <Skeleton height={14} />
                <Skeleton height={14} />
              </div>
            ))}
          </div>
        </div>
      </div>
    )
  }

  if (notesResource.status === 'error') {
    return (
      <div className="notes-page-v2">
        <PageHeader title="内容库" />
        <EmptyState
          kind="error"
          title="数据加载失败"
          description={notesResource.error?.userMessage || '请稍后重试'}
          action={<Button variant="secondary" onClick={() => notesResource.reload()}>重新加载</Button>}
        />
      </div>
    )
  }

  const noteLinkMissing = routeState?.hasNoteParam && routeState.noteId && !notes.some(note => Number(note.id) === Number(routeState.noteId))
  if (noteLinkMissing) {
    return (
      <div className="notes-page-v2">
        <PageHeader title="内容库" />
        <EmptyState
          kind="missing"
          title="找不到该笔记"
          description="笔记可能已删除，或不属于当前账号。"
          action={<Button variant="secondary" onClick={closeNote}>返回内容库</Button>}
        />
      </div>
    )
  }

  return (
    <div className="notes-page-v2">
      <PageHeader title="内容库" meta={`${filtered.length} 篇笔记`} />

      <div className="notes-filters">
        <div className="notes-filter-main">
          <div className="notes-search">
            <SearchInput
              placeholder="搜索笔记标题"
              aria-label="搜索笔记标题"
              value={search}
              onChange={e => { setSearch(e.target.value); onRouteStateChange?.({ query: e.target.value, page: 1 }, { replace: true }) }}
            />
          </div>
          <div className="notes-filter-actions">
            {accounts.length > 1 && (
              <div className="notes-account-picker" ref={accountPickerRef}>
                <button
                  type="button"
                  className="ui-select__trigger notes-account-trigger"
                  aria-expanded={accountPickerOpen}
                  aria-haspopup="true"
                  onClick={() => setAccountPickerOpen(v => !v)}
                  title={accountPickerLabel}
                >
                  <span className="ui-select__value">{accountPickerLabel}</span>
                  <Icon name="chevronDown" className="ui-select__chevron" />
                </button>
                {accountPickerOpen && (
                  <div className="notes-account-menu">
                    <div className="notes-account-actions">
                      <button type="button" className="ui-link" onClick={selectAllNoteAccounts}>全选</button>
                      <button type="button" className="ui-link" onClick={clearNoteAccounts} title={accountId ? '清空后只保留当前账号' : '清空后保底保留第一个账号'}>清空</button>
                    </div>
                    <div className="notes-account-list">
                      {accounts.map(account => {
                        const checked = noteAccounts.includes(Number(account.id))
                        const isCurrentAccount = Number(account.id) === Number(accountId)
                        const isLastSelected = checked && noteAccounts.length <= 1
                        return (
                          <div
                            key={account.id}
                            className={`notes-account-item${isCurrentAccount || isLastSelected ? ' is-disabled' : ''}`}
                            title={isCurrentAccount ? '当前账号' : isLastSelected ? '至少保留一个账号' : undefined}
                          >
                            <Checkbox
                              label={<span className="notes-account-name">{account.name}</span>}
                              checked={checked}
                              disabled={isCurrentAccount || isLastSelected}
                              onChange={() => toggleNoteAccount(account.id)}
                            />
                          </div>
                        )
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}
            <Button variant="text" onClick={resetFilters}>重置</Button>
          </div>
        </div>

        <div className="notes-date-row">
          <span className="notes-date-label">发布时间</span>
          <SegmentedControl
            options={DATE_SHORTCUT_OPTIONS}
            value={dateShortcut}
            onChange={key => {
              const option = DATE_SHORTCUTS.find(item => item.key === key)
              if (option) applyDateShortcut(option)
            }}
            label="发布时间"
          />
          <div className="notes-custom-date" aria-label="自定义发布时间范围">
            <TextInput
              type="date"
              aria-label="开始日期"
              value={dateStart}
              onChange={e => handleCustomDateStart(e.target.value)}
              onInput={e => handleCustomDateStart(e.target.value)}
            />
            <span>至</span>
            <TextInput
              type="date"
              aria-label="结束日期"
              value={dateEnd}
              onChange={e => handleCustomDateEnd(e.target.value)}
              onInput={e => handleCustomDateEnd(e.target.value)}
            />
          </div>
        </div>
      </div>

      {sifted.length === 0 ? (
        <EmptyState
          kind={notes.length === 0 ? 'noData' : 'noResult'}
          title={notes.length === 0 ? '该账号暂无笔记数据' : '当前筛选下暂无匹配笔记'}
          description={notes.length === 0
            ? '请确认是否已在「数据导入」中选择该账号导入，或切换到全部账号查看。'
            : '可切换筛选条件或调整时间范围'}
        />
      ) : (
        <div className="notes-table-panel">
          <div className="notes-table-wrap">
            <table className="ui-table notes-table">
              <thead>
                <tr>
                  <th className="col-cover">封面</th>
                  <th className="col-title">标题</th>
                  <th className="col-account">账号</th>
                  {SORTABLE_HEADERS.map(h => {
                    const isSorted = sortBy === h.key
                    const ariaSort = isSorted ? (sortOrder === 'asc' ? 'ascending' : 'descending') : 'none'
                    return (
                      <th key={h.key} className={h.colClass} aria-sort={ariaSort}>
                        <button type="button" className="ui-table__sort" onClick={() => toggleSort(h.key)}>
                          {h.label}
                          {isSorted && (
                            <span className="notes-sort-arrow" aria-label={sortOrder === 'asc' ? '升序' : '降序'}>
                              {sortOrder === 'asc' ? '▲' : '▼'}
                            </span>
                          )}
                        </button>
                      </th>
                    )
                  })}
                  <th className="col-action">操作</th>
                </tr>
              </thead>
              <tbody>
                {paginatedData.map(note => {
                  const engagement = getEngagement(note)
                  const publishParts = formatPublishDateParts(note)
                  const isSelected = selectedNote?.id === note.id
                  return (
                    <tr
                      key={note.id}
                      onClick={() => openNote(note)}
                      aria-selected={isSelected ? 'true' : undefined}
                    >
                      <td className="col-cover">
                        <span className={`notes-cover${note.cover_url ? '' : ' notes-cover--empty'}`}>
                          {note.cover_url && (
                            <img src={note.cover_url} alt="" onError={e => { e.target.style.display = 'none' }} />
                          )}
                        </span>
                      </td>
                      <td className="col-title">
                        <span className="notes-title-text" title={note.title || '无标题'}>
                          {note.title || '无标题'}
                        </span>
                      </td>
                      <td className="col-account">
                        <span className="notes-account-text">{note.account_name}</span>
                      </td>
                      <td className="col-num">{formatNum(note.views, note, 'views')}</td>
                      <td className="col-num">{formatNum(note.likes, note, 'likes')}</td>
                      <td className="col-num">{formatNum(note.saves, note, 'saves')}</td>
                      <td className="col-num">{formatNum(note.comments, note, 'comments')}</td>
                      <td className="col-rate">{engagement}</td>
                      <td className="col-rate">{formatCoverClickRate(note)}</td>
                      <td className="col-date">
                        <span className="notes-date-line">{publishParts.date}</span>
                        {publishParts.time && <span className="notes-time-line">{publishParts.time}</span>}
                      </td>
                      <td className="col-action">
                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={e => { e.stopPropagation(); openNote(note) }}
                        >
                          查看
                        </Button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          {totalItems > 0 && (
            <div className="notes-pagination">
              <span className="notes-pagination-info">
                共 {totalItems} 条，当前显示 {Math.min(startIndex + 1, totalItems)}-{endIndex} 条
              </span>
              <div className="notes-pager-wrap">
                <div className="notes-page-size">
                  <span>每页</span>
                  <Select
                    options={PAGE_SIZE_OPTIONS}
                    value={pageSize}
                    onChange={val => {
                      setPageSize(val)
                      changePage(1)
                    }}
                    aria-label="每页条数"
                  />
                </div>
                {!isAll && totalPages > 1 && (
                  <Pagination
                    page={safePage}
                    pageCount={totalPages}
                    onChange={changePage}
                    label="内容库翻页"
                  />
                )}
              </div>
            </div>
          )}
        </div>
      )}

      <Drawer
        open={Boolean(selectedNote)}
        title={selectedNote?.title || '无标题'}
        onClose={closeNote}
        busy={Boolean(deleteConfirmNote)}
      >
        {selectedNote && (
          <NoteDetailPanel
            getNoteTags={getNoteTags}
            getEngagement={getEngagement}
            parseNoteContentSections={parseNoteContentSections}
            formatPublishTime={formatPublishTime}
            formatNum={formatNum}
            note={selectedNote}
            onDelete={setDeleteConfirmNote}
            setPage={setPage}
          />
        )}
      </Drawer>

      <Dialog
        open={Boolean(deleteConfirmNote)}
        title={isPhase3() ? '确认移除' : '确认删除'}
        busy={Boolean(deletingNoteId)}
        onClose={() => {
          if (deletingNoteId) return
          setDeleteConfirmNote(null)
          setDeleteError('')
        }}
        actions={(
          <>
            <Button
              variant="secondary"
              disabled={Boolean(deletingNoteId)}
              onClick={() => { setDeleteConfirmNote(null); setDeleteError('') }}
            >
              取消
            </Button>
            <Button
              variant="danger"
              loading={Boolean(deletingNoteId)}
              loadingText="处理中…"
              disabled={Boolean(deletingNoteId)}
              onClick={() => handleDeleteNote(deleteConfirmNote)}
            >
              {isPhase3() ? '确认移除' : '确认删除'}
            </Button>
          </>
        )}
      >
        {deleteConfirmNote && (
          <>
            <p className="notes-dialog-note">「{deleteConfirmNote.title || '无标题'}」</p>
            <p className="notes-dialog-hint">
              {isPhase3() ? '移除后可在空间设置中恢复，是否确认？' : '删除后不可恢复，是否确认？'}
            </p>
            {deleteError && <p className="notes-dialog-error" role="alert">{deleteError}</p>}
          </>
        )}
      </Dialog>
    </div>
  )
}

export default NotesPage
