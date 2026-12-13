function formatEngagementValue(value) {
  return value == null || value === '' ? '暂无数据' : `${Number(value).toFixed(1)}%`
}

function formatMetricValue(value) {
  return value == null || value === '' ? '暂无数据' : value
}

export function buildSingleReportMarkdown(report, {
  accountName = '运营',
  periodLabel = '',
  versionLabel = '本地周报',
  settings = {},
} = {}) {
  if (!report) return ''
  const {
    includeNotes = true,
    includeProblemNotes = true,
    includeDetail = true,
    includeActions = true,
  } = settings
  let markdown = `# ${accountName || '运营'} 运营周报\n\n`
  markdown += `周期：${periodLabel}\n\n`
  markdown += `版本：${versionLabel}\n\n`
  markdown += `## 一、周期结论\n\n${report.conclusion}\n\n`
  markdown += `## 二、关键数据\n\n${report.keyData.summary}\n\n`
  if (includeNotes) {
    markdown += '## 三、TOP 内容复盘\n\n'
    report.topNotes.forEach(note => {
      markdown += `### 《${note.title}》\n\n`
      if (includeDetail) {
        markdown += `1. **数据判断**：${note.dataAnalysis}\n\n`
        markdown += `2. **内容判断**：${note.contentAnalysis}\n\n`
        markdown += `3. **后续动作**：${note.followUp}\n\n`
      } else {
        markdown += `阅读${formatMetricValue(note.views)} · 赞${formatMetricValue(note.likes)} · 藏${formatMetricValue(note.saves)} · 互动率${formatEngagementValue(note.engagement)}\n\n`
      }
    })
  }
  if (includeProblemNotes) {
    markdown += '## 四、问题内容\n\n'
    report.problemNotes.forEach(note => {
      markdown += `### 《${note.title}》\n\n`
      if (includeDetail) {
        markdown += `1. **问题判断**：${note.problemAnalysis}\n\n`
        markdown += `2. **修改建议**：${note.suggestion}\n\n`
        markdown += `3. **可改写方向**：${note.rewrite}\n\n`
      } else {
        markdown += `阅读${formatMetricValue(note.views)} · 赞${formatMetricValue(note.likes)} · 藏${formatMetricValue(note.saves)}\n\n`
      }
    })
  }
  if (includeActions) {
    markdown += '## 五、后续计划\n\n'
    report.nextActions.forEach(action => {
      markdown += `**方向**：${action.direction}\n\n`
      markdown += `${action.description}\n\n`
      markdown += `**示例**：${action.example}\n\n`
    })
  }
  return `${markdown.trim()}\n`
}
