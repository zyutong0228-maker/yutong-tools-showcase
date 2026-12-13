const known = value => typeof value === 'number' && Number.isFinite(value) && value >= 0

export function judgementParagraphs(value) {
  const paragraphs = String(value || '').split(/\n+/).map(line => line.trim()).filter(Boolean)
  if (paragraphs.length !== 1 || paragraphs[0].length < 60) return paragraphs
  const end = paragraphs[0].indexOf('。') + 1
  return end > 15 && paragraphs[0].length - end > 15
    ? [paragraphs[0].slice(0, end), paragraphs[0].slice(end)] : paragraphs
}

// Presentation only: compare frozen aggregates, never today's notes or account-tier labels.
export function matrixOverviewJudgement(accounts, totalNotes, coverage = {}) {
  const rows = accounts.map(account => ({
    id: account.id, name: account.name, noteCount: account.noteCount,
    avgViews: account.avgViews, avgEng: account.avgEng,
  }))
  const complete = rows.length > 1 && rows.every(row => known(row.noteCount) && row.noteCount > 0 && known(row.avgViews) && known(row.avgEng))
  const missing = ['views', 'likes', 'saves', 'comments'].some(key => known(coverage?.[key]) && known(totalNotes) && coverage[key] < totalNotes)
    || (known(totalNotes) && rows.reduce((sum, row) => sum + (known(row.noteCount) ? row.noteCount : 0), 0) !== totalNotes)
  const base = { rows, kind: '矩阵数据综合判断' }
  if (!complete || missing) return { ...base, paragraphs: [
    '当前保存的账号指标不足以完整比较矩阵的阅读规模与互动效率。',
    '先核对各账号的发布量和指标覆盖，再确定优先复盘的样本，不据此推断内容原因。',
  ], basis: '仅使用本报告保存的账号指标，缺失值不补算。' }
  const reading = rows.map(row => Math.round(row.avgViews * 10) / 10)
  const engagement = rows.map(row => Math.round(row.avgEng * 100) / 100)
  const maxReading = Math.max(...reading), maxEngagement = Math.max(...engagement)
  const readingVaries = Math.min(...reading) < maxReading
  const engagementVaries = Math.min(...engagement) < maxEngagement
  const sharedLeader = rows.some((_, i) => reading[i] === maxReading && engagement[i] === maxEngagement)
  let paragraphs
  if (readingVaries && engagementVaries && !sharedLeader) paragraphs = [
    '本期矩阵的阅读优势与互动优势分散在不同账号，高阅读并不同时对应最高互动率。',
    '下周应分别验证高阅读与高互动样本，优先核对低互动账号，避免只凭阅读量决定内容复用。',
  ]
  else if (readingVaries && engagementVaries) paragraphs = [
    '本期矩阵中，有账号的篇均阅读与互动率同时领先，阅读规模和互动效率呈现一致优势。',
    '优先核对领先账号的表现是否覆盖多篇笔记，再与其他账号比较，验证可复用的内容做法。',
  ]
  else if (readingVaries) paragraphs = [
    '本期矩阵的篇均阅读存在差异，但互动率尚未拉开差距，阅读规模不能替代互动效率判断。',
    '先拆解高阅读样本的来源，再用同口径互动指标验证内容复用效果。',
  ]
  else if (engagementVaries) paragraphs = [
    '本期矩阵的篇均阅读接近，互动率却存在差异，账号间更值得关注的是互动效率。',
    '优先对比高互动与低互动样本，补齐材料后验证差异，不仅按阅读量选择复用内容。',
  ]
  else paragraphs = [
    '本期矩阵的篇均阅读与互动率尚未拉开差距，仅凭这两项指标不足以确定优先复用的账号。',
    '先核对逐篇分布与材料，再选择有代表性的样本进行验证。',
  ]
  const equalVolume = rows.every(row => row.noteCount === rows[0].noteCount)
  return { ...base, paragraphs, basis: equalVolume
    ? `同口径比较${rows.length}个有数据账号：各发布${rows[0].noteCount}篇。`
    : `比较${rows.length}个有数据账号的篇均阅读与互动率，避免直接用发布量不同的总阅读排名。` }
}
