const list = value => Array.isArray(value) ? value : []
export const known = value => value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value))
export const formatLocalNumber = value => known(value) ? Number(value).toLocaleString('zh-CN', { maximumFractionDigits: 0 }) : '未提供'
export const formatLocalPercent = value => known(value) ? `${Number(value).toFixed(1)}%` : '未提供'
export const localIdentity = item => String(item?.accountId ?? item?.id ?? '')

// Edits use the server's saved block IDs. They must never be attached by index
// to newly derived sample actions, whose order and note identities can differ.
export function matrixLocalEdits(report = {}) {
  const edits = report.editedBlocks || {}
  const savedActions = list(report.nextActions)
  const hasActionEdits = savedActions.some((_, index) => ['title', 'description', 'example']
    .some(field => Object.hasOwn(edits, `action:local-action-${index}:${field}`)))
  const actionText = (index, field, fallback) => String(edits[`action:local-action-${index}:${field}`] ?? fallback ?? '')
  return {
    conclusion: Object.hasOwn(edits, 'conclusion') ? String(edits.conclusion ?? '') : null,
    actions: hasActionEdits ? savedActions.map((action, index) => ({
      kind: index,
      manual: true,
      stage: `行动 ${index + 1}`,
      target: ['title', 'description', 'example'].some(field => Object.hasOwn(edits, `action:local-action-${index}:${field}`)) ? '人工编辑' : '已保存建议',
      title: actionText(index, 'title', action.direction),
      what: actionText(index, 'description', action.description),
      result: actionText(index, 'example', action.example),
      why: '沿用已保存的行动文字；内容原因与执行效果仍需核对。',
      note: null,
    })) : null,
  }
}

function normalizedNote(note) {
  const likes = note.likes
  const saves = note.saves
  const comments = note.comments
  const hasParts = known(likes) && known(saves) && known(comments)
  const interactions = known(note.interactions) ? Number(note.interactions) : hasParts ? Number(likes) + Number(saves) + Number(comments) : null
  const engagement = known(note.engagement)
    ? Number(note.engagement)
    : interactions !== null && known(note.views) && Number(note.views) > 0
      ? interactions / Number(note.views) * 100
      : null
  return { ...note, interactions, engagement }
}

export function mergeMatrixNotes(report = {}, factsSnapshot = {}) {
  const notes = new Map()
  ;[
    ...list(factsSnapshot.noteSummaries),
    ...list(report.allNotes),
    ...list(report.problemNotes),
    ...list(report.topNotes),
  ].forEach((note, index) => {
    const id = String(note?.id ?? `missing-${index}`)
    const previous = notes.get(id) || {}
    notes.set(id, normalizedNote({
      ...previous,
      ...note,
      accountId: note.accountId ?? previous.accountId,
      accountName: note.accountName || previous.accountName || '未知账号',
    }))
  })
  return [...notes.values()].sort((a, b) => (known(b.views) ? Number(b.views) : -1) - (known(a.views) ? Number(a.views) : -1))
}

export function matrixAccounts(report = {}) {
  const seen = new Map()
  Object.values(report.accountTiers || {}).flatMap(list).forEach(account => {
    const id = localIdentity(account)
    if (id && seen.has(id)) return
    const noteCount = known(account.noteCount) ? Number(account.noteCount) : null
    const avgViews = known(account.avgViews)
      ? Number(account.avgViews)
      : known(account.totalViews) && noteCount > 0
        ? Number(account.totalViews) / noteCount
        : null
    seen.set(id || `unknown-${seen.size}`, { ...account, accountId: account.accountId ?? account.id, avgViews })
  })
  return [...seen.values()]
}

export function matrixScope(report, notes, accountId = 'all') {
  const accounts = matrixAccounts(report)
  const account = accounts.find(item => localIdentity(item) === String(accountId))
  const scopedNotes = notes.filter(note => String(accountId) === 'all' || String(note.accountId) === String(accountId))
  const baseline = String(accountId) === 'all' ? report.coreMetrics || {} : account || {}
  return {
    account,
    accounts,
    notes: scopedNotes,
    totalViews: baseline.totalViews,
    rate: baseline.avgEng,
    zeroNotes: scopedNotes.filter(note => known(note.views) && Number(note.views) > 0 && known(note.interactions) && Number(note.interactions) === 0),
    leader: scopedNotes.find(note => known(note.views)) || null,
    sampleCount: scopedNotes.length,
  }
}

export function isBalancedNote(note, account) {
  return Boolean(account && known(note.views) && known(note.engagement) && known(account.avgViews) && known(account.avgEng)
    && Number(note.views) > Number(account.avgViews) && Number(note.engagement) > Number(account.avgEng))
}

export function sortMatrixAccounts(accounts, metric, order = 'desc') {
  return accounts.slice().sort((a, b) => {
    const av = a[metric], bv = b[metric]
    if (!known(av)) return known(bv) ? 1 : 0
    if (!known(bv)) return -1
    return (order === 'asc' ? 1 : -1) * (Number(av) - Number(bv))
  })
}

export function sortMatrixNotes(notes, metric) {
  return notes.slice().sort((a, b) => !known(a[metric])
    ? known(b[metric]) ? 1 : 0
    : !known(b[metric]) ? -1 : Number(b[metric]) - Number(a[metric]) || String(a.id).localeCompare(String(b.id), 'zh-CN', { numeric: true }))
}

export function matrixNoteRank(notes, note, metric) {
  return notes.findIndex(item => known(note[metric]) && known(item[metric]) && Number(item[metric]) === Number(note[metric])) + 1
}

export function matrixChartScale(maximum) {
  if (maximum <= 0) return { ceiling: 1, ticks: [1, 0] }
  const raw = maximum / 5
  const magnitude = 10 ** Math.floor(Math.log10(raw))
  const multiplier = [1, 2, 2.5, 5, 10].find(value => value * magnitude >= raw) || 10
  const step = multiplier * magnitude
  const ceiling = Math.ceil(maximum * 1.08 / step) * step
  const intervals = Math.round(ceiling / step)
  return { ceiling, ticks: Array.from({ length: intervals + 1 }, (_, index) => Number((ceiling - index * step).toPrecision(12))) }
}

export function matrixNoteInterpretation(note, scope) {
  const account = scope.accounts.find(item => localIdentity(item) === String(note.accountId)) || {}
  const rate = note.engagement
  const readingAbove = known(note.views) && known(account.avgViews) && Number(note.views) > Number(account.avgViews)
  const rateAbove = known(rate) && known(account.avgEng) && Number(rate) > Number(account.avgEng)
  if (known(note.interactions) && Number(note.interactions) === 0 && known(note.views) && Number(note.views) > 0) return {
    badge: '有阅读，未记录互动',
    finding: `累计阅读 ${formatLocalNumber(note.views)}，点赞、收藏、评论均为 0。当前没有互动记录，需要单独复盘承接环节，不能仅凭这个结果判断正文质量。`,
    next: '先看收藏价值和可回答的问题是否清楚；下一篇同类内容只测试一个互动问题，记录评论与收藏变化。',
  }
  if (scope.leader?.id === note.id) return {
    badge: '本期阅读最高',
    finding: `这篇贡献当前范围 ${known(scope.totalViews) && scope.totalViews > 0 ? formatLocalPercent(note.views / scope.totalViews * 100) : '未提供'} 的阅读。${known(rate) && known(account.avgEng) ? `互动率 ${formatLocalPercent(rate)}，${rateAbove ? '高于' : '未高于'}本账号 ${formatLocalPercent(account.avgEng)} 的整体互动率。` : '缺少可比较的互动率。'}`,
    next: rateAbove ? '优先补齐这篇的正文与封面，提炼一条有原文依据的复用假设，再用同方向内容复测。' : '把选题带来的阅读和互动效果分开复盘；延续该方向时，只调整一个标题或互动变量。',
  }
  if (readingAbove && rateAbove) return {
    badge: '阅读与互动同时领先',
    finding: `阅读为本账号篇均阅读的 ${(note.views / account.avgViews).toFixed(1)} 倍；互动率 ${formatLocalPercent(rate)}，高于账号整体 ${formatLocalPercent(account.avgEng)}。这是值得优先拆解的样本。`,
    next: '保留这一选题方向，补齐原文与封面后再判断可复用的具体做法；小范围复测，确认表现能否重复。',
  }
  if (readingAbove && known(rate) && known(account.avgEng)) return {
    badge: '互动未跟上阅读',
    finding: `阅读 ${formatLocalNumber(note.views)} 高于账号篇均 ${formatLocalNumber(account.avgViews)}，但互动率 ${formatLocalPercent(rate)} 未高于账号 ${formatLocalPercent(account.avgEng)}。阅读和互动没有同时领先。`,
    next: '先明确这类内容希望带来收藏还是评论；下一篇只验证一项互动设计，避免同时更换选题和标题。',
  }
  return {
    badge: rateAbove ? '小样本继续观察' : '对照账号基线',
    finding: known(account.avgViews) && known(account.avgEng)
      ? `本篇阅读 ${formatLocalNumber(note.views)}、互动率 ${formatLocalPercent(rate)}；本账号篇均阅读 ${formatLocalNumber(account.avgViews)}、整体互动率 ${formatLocalPercent(account.avgEng)}。`
      : '当前缺少完整账号基线，只呈现已保存指标，不补写原因判断。',
    next: rateAbove ? '保留这类内容继续积累样本，别只按阅读高低淘汰选题。' : '先补齐正文和封面，再定位要验证的一个变量；当前数据不足以直接断言内容原因。',
  }
}

export function matrixActionPlan(report, notes) {
  const scope = matrixScope(report, notes, 'all')
  const balanced = scope.notes.filter(note => {
    const account = scope.accounts.find(item => localIdentity(item) === String(note.accountId))
    return isBalancedNote(note, account)
  }).sort((a, b) => Number(b.engagement) - Number(a.engagement) || Number(b.views) - Number(a.views))[0]
  const zeroGroups = scope.accounts.map(account => ({
    account,
    notes: scope.zeroNotes.filter(note => localIdentity(account) === String(note.accountId)),
  })).filter(group => group.notes.length).sort((a, b) => b.notes.length - a.notes.length)
  const group = zeroGroups[0]
  const actions = []
  if (group) actions.push({
    kind: 0,
    stage: '先核对',
    title: '先看有阅读却零互动的内容',
    target: group.account.name,
    note: group.notes[0],
    what: '从这类笔记中选 1 篇，补齐正文与封面，检查收藏价值或可回答的问题是否清楚。先定位要验证的环节，再调整内容方向。',
    why: `本期 ${scope.notes.length} 篇中有 ${scope.zeroNotes.length} 篇未记录互动，其中该账号 ${group.notes.length} 篇；账号互动率 ${formatLocalPercent(group.account.avgEng)}。`,
    result: '形成一个可核对的问题清单；现有材料无法解释的原因保留为待验证，不直接认定内容质量差。',
  })
  if (balanced) {
    const account = scope.accounts.find(item => localIdentity(item) === String(balanced.accountId))
    actions.push({
      kind: 1,
      stage: '再复盘',
      title: '拆解阅读和互动同时领先的样本',
      target: balanced.accountName,
      note: balanced,
      what: '补齐这篇原文与封面，记录选题问题、标题承诺和互动设计，把可能复用的做法写成一条有原文依据的假设。',
      why: `样本阅读 ${formatLocalNumber(balanced.views)}，高于账号篇均 ${formatLocalNumber(account.avgViews)}；互动率 ${formatLocalPercent(balanced.engagement)}，高于账号 ${formatLocalPercent(account.avgEng)}。`,
      result: '得到一条可复测的假设，再决定是否延续同类选题；不只凭阅读排名套用正文模板。',
    })
  }
  if (scope.leader) actions.push({
    kind: 2,
    stage: '小范围验证',
    title: '围绕阅读领先内容做一次单变量复测',
    target: scope.leader.accountName,
    note: scope.leader,
    what: '延续这篇的选题方向试 1 篇；标题或互动设计只改一项，避免同时更换多个变量。',
    why: `单篇阅读 ${formatLocalNumber(scope.leader.views)}，贡献全期 ${known(scope.totalViews) && scope.totalViews > 0 ? formatLocalPercent(scope.leader.views / scope.totalViews * 100) : '未提供'}；互动率 ${formatLocalPercent(scope.leader.engagement)}。`,
    result: '同时记录阅读、收藏、评论和互动率。下一周期核对阅读是否延续、互动是否改善，再决定是否加码。',
  })
  return actions
}
