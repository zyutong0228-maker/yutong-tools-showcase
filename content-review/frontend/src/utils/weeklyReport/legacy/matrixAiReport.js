// Historical v1 Markdown only. New serverOwned documents bypass this adapter.
export function parseMatrixAiMarkdown(markdown) {
  if (!markdown) return null
  const result = {
    conclusion: '',
    coreMetrics: {},
    topNotes: [],
    contentOpportunities: [],
    nextActions: [],
  }
  const sections = []
  let current = null
  markdown.split('\n').forEach(line => {
    const h2 = line.match(/^##\s+(.*)/)
    const h3 = line.match(/^###\s+(.*)/)
    if (h2) {
      current = { level: 2, title: h2[1].trim(), lines: [] }
      sections.push(current)
    } else if (h3 && current) {
      current = { level: 3, title: h3[1].trim(), lines: [], parent: current }
      sections.push(current)
    } else if (current) {
      current.lines.push(line)
    }
  })
  const findSection = titles => sections.find(section => titles.some(title => section.title.includes(title)))
  const conclusionSection = findSection(['整体诊断', '整体结论', '周期结论', '核心结论'])
  if (conclusionSection) {
    result.conclusion = conclusionSection.lines.filter(line => line.trim()).join('\n').replace(/\*\*/g, '').trim()
  }
  const coreSection = findSection(['核心指标', '关键数据'])
  if (coreSection) {
    coreSection.lines.forEach(line => {
      const match = line.match(/[-*]?\s*([^：:]+)[:：]\s*(.+)/)
      if (!match) return
      const key = match[1].trim()
      const value = match[2].trim()
      if (key.includes('账号')) result.coreMetrics.accountCountText = value
      if (key.includes('发布') || key.includes('笔记')) result.coreMetrics.totalNotesText = value
      if (key.includes('阅读') || key.includes('观看') || key.includes('浏览')) result.coreMetrics.totalViewsText = value
      if (key.includes('互动')) result.coreMetrics.totalEngText = value
      if (key.includes('互动率')) result.coreMetrics.avgEngText = value
      if (key.includes('爆款')) result.coreMetrics.topNotesCountText = value
    })
  }
  const topSection = findSection(['爆款来源', '爆款内容', 'TOP', '热门内容'])
  if (topSection) {
    result.topNotes = topSection.lines.filter(line => line.trim().startsWith('-') || /^\d+\./.test(line.trim())).map(line => {
      const text = line.replace(/^[-\d.\s]+/, '').replace(/\*\*/g, '').trim()
      const titleMatch = text.match(/《(.+?)》/)
      const accountMatch = text.match(/(?:账号|来自)[@\s]*([^：:：,，\s]+)/)
      const viewsMatch = text.match(/阅读[\s]*([\d,]+)/)
      return {
        title: titleMatch ? titleMatch[1] : text,
        accountName: accountMatch ? accountMatch[1] : '',
        views: viewsMatch ? parseInt(viewsMatch[1].replace(/,/g, ''), 10) : null,
        text,
      }
    })
  }
  const actionSection = findSection(['下周动作', '后续计划', '下周重点', '行动建议'])
  if (actionSection) {
    let currentAction = null
    actionSection.lines.forEach(line => {
      const bold = line.match(/\*\*(.+?)\*\*/)
      if (bold) {
        currentAction = { direction: bold[1].replace(/[:：]/g, '').trim(), description: '', example: '' }
        result.nextActions.push(currentAction)
      } else if (currentAction && line.trim()) {
        const exampleMatch = line.match(/(?:举例|示例|预期)[:：]\s*(.+)/)
        if (exampleMatch) currentAction.example = exampleMatch[1].trim()
        else currentAction.description += `${currentAction.description ? '\n' : ''}${line.trim()}`
      }
    })
  }
  const opportunitySection = findSection(['内容机会', '机会点', '增长机会'])
  if (opportunitySection) {
    result.contentOpportunities = opportunitySection.lines.filter(line => line.trim().startsWith('-') || /^\d+\./.test(line.trim())).map(line => {
      const text = line.replace(/^[-\d.\s]+/, '').replace(/\*\*/g, '').trim()
      const accountMatch = text.match(/^([^：:,，]+?)(?:：|:|,|，)/)
      return {
        accountName: accountMatch ? accountMatch[1].trim() : '',
        direction: text,
        description: text,
      }
    })
  }
  return result
}

export function mergeMatrixReportWithAi(localReport, aiParsed) {
  if (!aiParsed) return localReport
  const merged = { ...localReport }
  if (aiParsed.conclusion) merged.conclusion = aiParsed.conclusion
  if (aiParsed.nextActions?.length > 0) {
    merged.nextActions = aiParsed.nextActions
      .filter(action => typeof action?.direction === 'string' && action.direction.trim())
      .map(action => ({
        direction: action.direction,
        description: action.description || '',
        example: action.example || '',
      }))
  }
  if (aiParsed.contentOpportunities?.length > 0) {
    merged.contentOpportunities = aiParsed.contentOpportunities.map(opportunity => ({
      accountName: opportunity.accountName || '',
      direction: opportunity.direction || '',
      note: null,
    }))
  }
  return merged
}

function trustedAccountNames(report) {
  const tiers = report?.accountTiers || {}
  const accounts = Object.values(tiers).flat()
  return new Map(accounts.map(account => [
    String(account?.accountId ?? account?.id ?? ''),
    account?.name || '',
  ]))
}

export function mergeMatrixReportWithTrustedAi(localReport, aiTrust) {
  if (!localReport || aiTrust?.trustRulesVersion !== 'p28f-v1') return localReport
  const acceptedClaims = Array.isArray(aiTrust?.trust?.acceptedClaims)
    ? aiTrust.trust.acceptedClaims.filter(claim => (
      claim
      && typeof claim.text === 'string'
      && ['fact', 'inference', 'verification'].includes(claim.claimType)
    ))
    : []
  if (!acceptedClaims.length) return localReport

  const accountNames = trustedAccountNames(localReport)
  const inference = acceptedClaims.find(claim => claim.claimType === 'inference')
  const fact = acceptedClaims.find(claim => claim.claimType === 'fact')
  const verificationClaims = acceptedClaims.filter(claim => claim.claimType === 'verification')
  const verificationByText = new Map(verificationClaims.map(claim => [claim.text, claim]))
  const structuredActions = Array.isArray(aiTrust?.structured?.nextActions)
    ? aiTrust.structured.nextActions
    : []
  const nextActions = structuredActions
    .filter(action => verificationByText.has(action?.action))
    .map(action => ({
      direction: action.priority || '待验证',
      description: action.action,
      example: action.expectedOutcome || '',
    }))
  const contentOpportunities = verificationClaims.map(claim => ({
    accountName: accountNames.get(String(claim.accountId ?? '')) || '',
    direction: claim.text,
    note: null,
  }))

  return {
    ...localReport,
    conclusion: inference?.text || fact?.text || localReport.conclusion,
    contentOpportunities,
    nextActions,
  }
}
