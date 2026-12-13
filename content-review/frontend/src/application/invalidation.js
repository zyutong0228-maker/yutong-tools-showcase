export const CACHE_TAGS = Object.freeze({
  ACCOUNTS: 'accounts', DASHBOARD: 'dashboard', NOTES: 'notes', DIAGNOSIS: 'diagnosis', WEEKLY: 'weekly',
  WEEKLY_REPORT: 'weekly_report', MATRIX: 'matrix', NOTE_DETAIL: 'note_detail', CONTENT_ANALYSIS: 'content_analysis',
  REPORT_LIST: 'report_list', REPORT_DETAIL: 'report_detail',
})

const RULES = {
  note_import: [CACHE_TAGS.DASHBOARD, CACHE_TAGS.NOTES, CACHE_TAGS.DIAGNOSIS, CACHE_TAGS.WEEKLY_REPORT, CACHE_TAGS.MATRIX],
  weekly_import: [CACHE_TAGS.DASHBOARD, CACHE_TAGS.WEEKLY, CACHE_TAGS.WEEKLY_REPORT, CACHE_TAGS.MATRIX],
  note_content_update: [CACHE_TAGS.NOTES, CACHE_TAGS.NOTE_DETAIL, CACHE_TAGS.DIAGNOSIS, CACHE_TAGS.CONTENT_ANALYSIS, CACHE_TAGS.WEEKLY_REPORT],
  note_delete: [CACHE_TAGS.NOTES, CACHE_TAGS.DASHBOARD, CACHE_TAGS.WEEKLY_REPORT, CACHE_TAGS.MATRIX, CACHE_TAGS.DIAGNOSIS],
  account_change: [CACHE_TAGS.ACCOUNTS, CACHE_TAGS.MATRIX],
  report_create: [CACHE_TAGS.REPORT_LIST],
  report_complete: [CACHE_TAGS.REPORT_LIST, CACHE_TAGS.REPORT_DETAIL],
  report_fail: [CACHE_TAGS.REPORT_LIST, CACHE_TAGS.REPORT_DETAIL],
  report_archive: [CACHE_TAGS.REPORT_LIST, CACHE_TAGS.REPORT_DETAIL],
  report_restore: [CACHE_TAGS.REPORT_LIST, CACHE_TAGS.REPORT_DETAIL],
}

export function invalidateAfterMutation(cache, mutation, { accountId = null, reportId = null, success = false } = {}) {
  if (!success || !RULES[mutation]) return
  const scope = {}
  if (accountId != null) scope.accountId = accountId
  if (reportId != null) scope.reportId = reportId
  cache.invalidateTags(RULES[mutation], scope)
}
