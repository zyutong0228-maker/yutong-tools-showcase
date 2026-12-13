import test from 'node:test'
import assert from 'node:assert/strict'
import { frozenGolden } from '../../../../tests/fixtures/build_weekly_report_golden.mjs'
import { buildSingleReportViewModelFromSnapshot } from './singleReportViewModel.js'
import { buildSingleViewMarkdown } from './singleReportPresentation.js'

test('frozen v1 snapshots retain their original full article export after builder retirement', () => {
  for (const item of frozenGolden()) {
    const report = { ...item.create, ...item.complete }
    assert.equal(buildSingleViewMarkdown(buildSingleReportViewModelFromSnapshot(report)), item.complete.contentSnapshot.markdown, item.id)
  }
})
