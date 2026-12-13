// Only presentation text is editable. Metrics, identity, evidence and trust remain immutable.
export function applySingleReportEdits(model, edits = {}) {
  const text = (key, original) => typeof edits?.[key] === 'string' ? edits[key] : original
  const note = item => ({ ...item, editedFields: Object.keys(edits).filter(key => key.startsWith(`note:${item.id}:`)).map(key => key.split(':').at(-1)), ...Object.fromEntries(
    ['dataAnalysis', 'contentAnalysis', 'followUp', 'problemAnalysis', 'suggestion', 'rewrite']
      .map(field => [field, text(`note:${item.id}:${field}`, item[field])]),
  ) })
  return {
    ...model,
    conclusion: text('conclusion', model.conclusion),
    keyDataSummary: text('keyDataSummary', model.keyDataSummary),
    articles: (model.articles || []).map(note),
    topContent: { ...model.topContent, items: model.topContent.items.map(note) },
    problemContent: { ...model.problemContent, items: model.problemContent.items.map(note) },
    actions: { ...model.actions, items: model.actions.items.map(item => ({
      ...item,
      title: text(`action:${item.id}:title`, item.title),
      description: text(`action:${item.id}:description`, item.description),
      example: text(`action:${item.id}:example`, item.example),
    })) },
    opportunities: { ...model.opportunities, items: model.opportunities.items.map((item, index) => ({
      ...item, text: text(`opportunity:${index}`, item.text),
    })) },
  }
}

export function formatSingleMetric(value) {
  return value == null || value === '' || !Number.isFinite(Number(value)) ? '暂无数据' : Number(value).toLocaleString('zh-CN')
}

export function sortSingleArticles(articles, order = 'default') {
  const result = [...articles]
  if (order !== 'desc' && order !== 'asc') return result
  const hasViews = note => typeof note.views === 'number' && Number.isFinite(note.views) && note.views >= 0
  return result.sort((a, b) => {
    const aKnown = hasViews(a)
    const bKnown = hasViews(b)
    if (aKnown !== bKnown) return aKnown ? -1 : 1
    if (!aKnown) return 0
    return order === 'desc' ? b.views - a.views : a.views - b.views
  })
}

export function singleReviewSummary(note, model) {
  const averageValue = model.overview.secondary.find(item => item.label === '平均阅读数')?.value
  const average = averageValue == null || averageValue === '' ? NaN : Number(String(averageValue).replaceAll(',', ''))
  const comparable = note.views != null && Number.isFinite(average) && average > 0
  const heading = comparable
    ? note.views < average ? '阅读低于本期均值，先检查观察时长。' : '阅读达到或高于本期均值，保留为后续对照。'
    : '当前数据不足，暂不比较阅读表现。'
  const rate = note.views > 0 && note.interactions != null ? `${(note.interactions / note.views * 100).toFixed(1)}%` : '暂无数据'
  return { heading, context: `${comparable ? `本期平均阅读为 ${formatSingleMetric(Math.round(average))}。` : ''}本篇互动率为 ${rate}。先核对发布时间与观察时长，再判断是否需要调整内容。`, reason: comparable && note.views < average ? `阅读低于本期平均 ${formatSingleMetric(Math.round(average))}，建议进一步检查。` : '进入候选集合只表示需要核对，不能直接认定内容质量差。' }
}

export function singleTextLead(value) {
  return String(value || '').replace(/^(已证实事实|待验证方向|待验证假设)：/, '').split(/[；\n]/)[0].trim()
}

export function singleInsightPresentation(conclusion) {
  const paragraphs = String(conclusion || '').split(/\n\s*\n/).map(part => part.trim()).filter(Boolean)
  const markedIndex = paragraphs.findIndex(part => part.startsWith('AI策略判断：'))
  const index = Math.max(0, markedIndex)
  const lead = (paragraphs[index] || '').replace(/^AI策略判断：/, '')
  const short = [...lead].length <= 40 && !/[；\n]/.test(lead)
  const context = paragraphs.filter((_, i) => i !== index)
  return {
    headline: short && lead ? lead : '',
    analysis: short ? [] : [lead].filter(Boolean),
    background: context.filter(part => !part.startsWith('下周优先验证：')),
    nextSteps: context.filter(part => part.startsWith('下周优先验证：')).map(part => part.replace(/^下周优先验证：/, '')),
  }
}

export function singleMaterialSummary(note) {
  const hint = note.materialHint || ''
  if (/材料等级 M0\b/.test(hint)) return '目前仅有标题与指标，正文和封面待补。'
  if (/材料等级 M3\b/.test(hint)) return '正文图片识别尚未完成，暂不判断正文结构。'
  return '分析范围以已确认的材料为准，完整材料依据见展开内容。'
}

export function singleEvidencePresentation(model) {
  const metrics = [...(model.overview?.primary || []), ...(model.overview?.secondary || [])]
  const metric = (...labels) => metrics.find(item => labels.includes(item.label))
  const summary = String(model.keyDataSummary || '')
  const articles = model.articles || []
  const number = value => {
    if (value == null || String(value).trim() === '') return null
    const parsed = Number(String(value).replaceAll(',', '').replace(/\s*篇$/, ''))
    return Number.isFinite(parsed) ? parsed : null
  }
  const count = metric('发布笔记数') || metric('可用笔记')
  const countNumber = number(count?.value)
  const usable = metric('可用笔记')
  const sameCount = count?.label === '发布笔记数' && countNumber != null && number(usable?.value) === countNumber
  const savedText = value => value == null || value === '' ? '暂无数据' : String(value)
  const rows = [
    ['count', count?.label || '发布笔记数', count?.value, '当前报告纳入统计的笔记', '笔记数量的统计范围', '按报告所选周期纳入笔记。', '这是当前报告统计范围内的笔记数量，不代表账号的全部历史笔记。'],
    ['views', '累计阅读', metric('累计阅读')?.value, '所选笔记的阅读合计', '累计阅读怎么算', '所选笔记已记录阅读数的合计。', '范围由笔记发布日期决定，累计值不代表所选周期新增的阅读。'],
    ['interactions', '累计互动', metric('累计互动')?.value, '点赞、收藏、评论合计', '累计互动怎么算', '纳入统计样本的点赞、收藏和评论合计。', model.serverOwned ? '沿用已保存报告的已知互动合计；缺少必要互动指标的笔记不按零补齐。分享不计入该项。' : '沿用报告生成时的互动合计；缺失值不在此补算。分享不计入该项。'],
    ['average', '平均阅读数', metric('平均阅读数')?.value, '按本期样本计算', '平均阅读数怎么算', model.serverOwned ? '已知阅读数合计 ÷ 有阅读指标的笔记数。' : '沿用该历史报告生成时保存的平均阅读数。', '用于描述所选周期的样本，不代表账号长期平均水平；此处不重新计算或补齐缺失数据。'],
    ['engagement', metric('互动率', '加权互动率')?.label || '互动率', metric('互动率', '加权互动率')?.value, '总互动 ÷ 总阅读', '互动率怎么算', '总互动 ÷ 同组样本的总阅读 × 100%。', '沿用现有加权口径：仅在阅读数大于0且点赞、收藏、评论齐全的样本内计算，不把每篇互动率直接取平均。此样本可能与全部阅读或互动合计的覆盖范围不同。'],
    ['cover', '封面点击率', metric('封面点击率')?.value, '符合条件笔记的均值', '封面点击率怎么算', '符合条件笔记的封面点击率取平均。', '沿用现有口径：阅读量不少于5，且封面点击率在有效范围内。该值是指标事实，不能单独证明封面好坏。'],
  ]
  const cards = rows.map(([id, label, value, foot, title, formula, note]) => ({ id, label, value: savedText(value), foot, title, formula, note }))
  const coveredLabels = new Set(rows.map(row => row[1]))
  if (sameCount) coveredLabels.add('可用笔记')
  metrics.forEach((item, index) => {
    if (coveredLabels.has(item.label)) return
    coveredLabels.add(item.label)
    cards.push({ id: 'saved-' + index, label: item.label, value: savedText(item.value), foot: '报告中保存的指标', title: item.label + '的统计说明', formula: '沿用本报告保存值。', note: '该历史指标未提供进一步的计算说明，不在此推断或重算。' })
  })
  const savedSaves = summary.match(/(?:已知收藏合计|收藏)\s*([\d,]+(?:\.\d+)?)/)?.[1]
  if (savedSaves != null) {
    const completeInteractions = model.hasCompleteArticleSnapshot && articles.length && articles.every(note => note.views > 0 && note.interactions != null)
    cards.find(item => item.id === 'interactions').foot = (completeInteractions ? '含' : summary.includes('已知收藏合计') ? '已知' : '') + '收藏 ' + savedSaves
  }
  const coverage = (key, label) => {
    const match = summary.match(new RegExp(label + '\\s*(\\d+)\\s*\\/\\s*(\\d+)'))
    if (model.hasCompleteArticleSnapshot && articles.length && articles.every(note => typeof note.materialEvidence?.[key] === 'boolean')) {
      return { label, count: articles.filter(note => note.materialEvidence[key]).length, total: articles.length }
    }
    return { label, count: match ? Number(match[1]) : null, total: match ? Number(match[2]) : null }
  }
  const material = [coverage('hasEffectiveBody', '可靠正文'), coverage('hasReliableCover', '可靠封面')]
  return {
    cards, material,
    scope: model.hasCompleteArticleSnapshot ? '本期发布的笔记' : '历史报告已保存的笔记，未补入当前内容库数据',
    materialNote: material.every(item => item.count != null && item.total > 0)
      ? material.some(item => item.count < item.total) ? '正文或封面材料尚不完整，缺少对应材料时不确认内容或视觉原因。上述指标仍可作为数据事实查看。' : '正文和封面材料覆盖完整；有材料不等于原因已经得到验证，内容或视觉原因仍需结合实际证据判断。'
      : '该历史报告未保存完整的材料覆盖数量，不按零推断。判断范围仍以原报告的材料依据和限制为准。',
  }
}

export function singleNoteAnalysisSections(note, field) {
  const text = String(note[field] || '').trim()
  const plain = [{ label: '', text: text || '当前材料不足，暂无可确认的分析。' }]
  if (note.editedFields?.includes(field)) return plain
  // Saved AI supplements start on their own line. Keep their complete prose
  // together, including quoted local labels, so an inference never becomes a fact.
  const aiMarkers = [...text.matchAll(/^(AI核验补充|AI合理推测|AI待验证方向)：/gm)]
  if (aiMarkers.length) {
    const baseline = text.slice(0, aiMarkers[0].index).trim()
    return [
      ...(baseline ? singleNoteAnalysisSections({ ...note, [field]: baseline }, field) : []),
      ...aiMarkers.map((match, index) => ({ label: match[1], text: text.slice(match.index + match[0].length, aiMarkers[index + 1]?.index).trim() })),
    ]
  }
  const markers = [...text.matchAll(/(已证实事实|材料不足|材料状态|正文观察|封面材料|OCR 状态|待验证假设|待验证方向)：/g)]
  if (markers[0]?.index !== 0) return plain
  const labels = {
    已证实事实: field === 'dataAnalysis' ? '数据事实' : '内容观察',
    材料不足: '材料缺口',
    'OCR 状态': '识别状态',
  }
  return markers.map((match, index) => ({
    label: labels[match[1]] || match[1],
    text: text.slice(match.index + match[0].length, markers[index + 1]?.index).trim()
      .replace(/。(?=账号平均阅读)/g, '。\n'),
  }))
}

export function singleAiNotePresentation(note) {
  const content = singleNoteAnalysisSections(note, 'contentAnalysis')
  const followUp = singleNoteAnalysisSections(note, 'followUp').map(section => ({
    ...section,
    // Only split the generated action format. AI prose and manual edits stay intact.
    steps: section.label === '待验证方向'
      ? section.text.split(section.text.startsWith('保留标题文本候选，') ? /[，；\n]+/ : /[；\n]+/).map(text => text.trim()).filter(Boolean) : [],
  }))
  const evidence = singleNoteAnalysisSections(note, 'dataAnalysis').flatMap(section => {
    if (section.label !== '数据事实') return [{ ...section, label: section.label || '原始判断' }]
    const comparison = section.text.indexOf('账号平均阅读')
    return comparison < 0 ? [{ label: '本篇数据', text: section.text }] : [
      { label: '本篇数据', text: section.text.slice(0, comparison).trim() },
      { label: '本期对照', text: section.text.slice(comparison).trim() },
    ].filter(item => item.text)
  })
  const rewrite = String(note.rewrite || '').trim()
  const isTitleMethod = !note.editedFields?.includes('rewrite') && rewrite.startsWith('标题候选：围绕《')
    && rewrite.includes('保留原主题，只测试一个可识别的文本变量')
  return { content, followUp, evidence, isTitleMethod }
}

export function singleCandidatePresentation(note, model) {
  const metrics = [...(model.overview?.primary || []), ...(model.overview?.secondary || [])]
  const savedMetric = labels => metrics.find(item => labels.includes(item.label))?.value ?? '暂无数据'
  const analysis = String(note.problemAnalysis || '').trim()
  const edited = note.editedFields || []
  const markers = edited.includes('problemAnalysis') ? [] : [...analysis.matchAll(/(已证实事实|材料不足|材料状态|待验证假设)：/g)]
  // Only organize the known generated format. Older or manually edited prose stays intact.
  const structured = markers[0]?.index === 0 && markers[0][1] === '已证实事实'
  const sections = structured ? markers.map((match, index) => ({
    label: match[1],
    text: analysis.slice(match.index + match[0].length, markers[index + 1]?.index).trim(),
  })) : []
  const material = sections.find(item => item.label === '材料不足' || item.label === '材料状态')
  const suggestion = String(note.suggestion || '').trim()
  const steps = !edited.includes('suggestion') && suggestion.startsWith('待验证方向：')
    ? suggestion.replace(/^待验证方向：/, '').split(/[；\n]+/).map(text => text.trim()).filter(Boolean)
    : []
  const rate = note.views > 0 && note.interactions != null
    ? `${(note.interactions / note.views * 100).toFixed(1)}%` : '暂无数据'
  return {
    averageViews: savedMetric(['平均阅读数']),
    engagement: rate,
    averageEngagement: savedMetric(['互动率', '加权互动率']),
    materialLabel: material?.label === '材料不足' ? '材料缺口' : '材料状态',
    materialText: material?.text || singleMaterialSummary(note),
    firstAction: singleTextLead(suggestion) || '先核对材料与观察时长。',
    evidenceSections: structured ? sections.filter(item => item !== material).map(item => ({
      label: item.label === '已证实事实' ? '完整数据' : item.label === '待验证假设' ? '判断边界' : item.label,
      text: item.label === '已证实事实' ? item.text.replace(/^本篇进入当前周期候选问题内容集合。/, '').replace(/。(?=账号平均阅读)/g, '。\n') : item.text,
    })).filter(item => item.text) : [{ label: '原始判断', text: analysis || '当前材料不足，暂无可确认的分析。' }],
    followUpSteps: steps.slice(1),
    suggestionText: steps.length ? '' : suggestion,
  }
}

export function buildSingleViewMarkdown(model) {
  const settings = model.settings || {}
  const lines = [`# ${model.accountName} 运营周报`, `周期：${model.periodLabel}`, `版本：${model.mode === 'ai' ? 'AI 版' : '本地版'}`]
  const section = (heading, value) => lines.push(`## ${heading}`, value || '暂无可确认的分析。')
  section(model.mode === 'ai' ? '本周洞察' : '本期复盘', model.conclusion)
  section('关键数据与数据依据', model.keyDataSummary)
  lines.push([...model.overview.primary, ...model.overview.secondary].map(metric => `${metric.label}：${metric.value}`).join(' · '))
  if (settings.includeNotes !== false || settings.includeDetail !== false) {
    section('本期内容表现', model.hasCompleteArticleSnapshot ? `本期全部 ${model.articles.length} 篇。` : '旧历史只包含已保存文章，未补入当前内容库数据。')
    model.articles.forEach(note => {
      lines.push(`### ${note.title}`, `${note.publishDate || '日期未记录'} · 阅读 ${formatSingleMetric(note.views)} · 互动 ${formatSingleMetric(note.interactions)}${note.isTop ? ' · TOP 内容' : ''}`)
      if (settings.includeDetail !== false) {
        for (const [key, label] of [['dataAnalysis', '数据判断'], ['contentAnalysis', '关注点'], ['followUp', '下一篇建议'], ['rewrite', '选题方向']]) {
          if (note[key]) lines.push(`**${label}**：${note[key]}`)
        }
        if (note.materialHint) lines.push(`材料提示：${note.materialHint}`)
      }
    })
  }
  if (settings.includeProblemNotes !== false) {
    section('候选问题内容', model.problemContent.items.length ? '进入候选集合只表示需要核对，不直接认定内容质量差。' : model.problemContent.empty)
    model.problemContent.items.forEach(note => {
      lines.push(`### ${note.title}`, note.metrics)
      if (settings.includeDetail !== false) lines.push(note.problemAnalysis, note.suggestion, note.rewrite)
    })
  }
  if (settings.includeActions !== false) {
    section('下周计划', model.actions.items.length ? '' : model.actions.empty)
    model.actions.items.forEach(action => lines.push(`### ${action.title}`, `要做什么：${action.description}`, `看什么结果：${action.example || '待补充指标'}`))
  }
  if (model.mode === 'ai' && settings.includeDetail !== false && model.opportunities.items.length) {
    section('选题方向', model.opportunities.items.map(item => item.text).join('\n\n'))
  }
  if (model.limitations.length) section('证据限制', model.limitations.join('；'))
  return `${lines.filter(Boolean).join('\n\n')}\n`
}

export function readingShare(articles) {
  if (!articles.length || articles.some(note => note.views == null)) return null
  const total = articles.reduce((sum, note) => sum + note.views, 0)
  if (total <= 0) return null
  const leaders = [...articles].sort((a, b) => b.views - a.views).slice(0, Math.min(2, articles.length))
  const leading = leaders.reduce((sum, note) => sum + note.views, 0)
  return { total, leading, count: leaders.length, percent: Math.round(leading / total * 100) }
}
