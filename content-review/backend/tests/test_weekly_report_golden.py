import json
import unittest
from pathlib import Path
from reports.document import build_document

FIXTURES = Path(__file__).resolve().parents[2] / 'tests' / 'fixtures'


class WeeklyReportGoldenTests(unittest.TestCase):
    def test_legacy_report_display_facts_and_final_markdown(self):
        cases=json.loads((FIXTURES/'weekly_report_cases.json').read_text())
        golden=json.loads((FIXTURES/'weekly_report_golden.json').read_text())
        golden_by_id={g['id']:g for g in golden}
        self.assertEqual(sorted(golden_by_id),sorted(c['id'] for c in cases))
        for c in cases:
            g=golden_by_id[c['id']]
            with self.subTest(case=c['id']):
                result=build_document(c['notes'],g['create']['accountScope']['accounts'][0],g['create']['period'],c['settings'])
                self.assertEqual(result, {k:g[k] for k in ('create','complete')})
