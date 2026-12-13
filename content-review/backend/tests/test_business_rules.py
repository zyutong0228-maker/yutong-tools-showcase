import json
import unittest
from pathlib import Path

from business_rules import (
    aggregate_metrics,
    engagement_rate,
    has_continuous_weekly_comparison,
    interaction_count,
    note_cover_click_rate_percent,
    rank_top_content,
    weekly_cover_click_rate_percent,
)


FIXTURE_PATH = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "business_rule_cases.json"


class BusinessRulesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    def test_shared_metric_cases(self):
        for case in self.fixture["metric_cases"]:
            with self.subTest(case=case["id"]):
                self.assertEqual(interaction_count(case["record"]), case["interaction_count"])
                self.assertEqual(engagement_rate(case["record"]), case["engagement_rate"])

    def test_shared_weighted_aggregate_case(self):
        case = self.fixture["aggregate_case"]
        result = aggregate_metrics(case["records"])
        self.assertEqual(result["total_views"], case["total_views"])
        self.assertEqual(result["total_interactions"], case["total_interactions"])
        self.assertEqual(result["engagement_rate"], case["engagement_rate"])
        self.assertEqual(result["sample_size"], case["sample_size"])
        self.assertEqual(result["evidence_note_ids"], [201, 202])

    def test_percentage_contracts_remain_field_specific(self):
        self.assertEqual(note_cover_click_rate_percent(0.158), 15.8)
        self.assertEqual(weekly_cover_click_rate_percent(0.158), 0.158)
        self.assertIsNone(note_cover_click_rate_percent(None))
        self.assertIsNone(weekly_cover_click_rate_percent(None))

    def test_top_ranking_does_not_create_viral_items(self):
        case = self.fixture["ranking_case"]
        ranked = rank_top_content(case["records"], metric="views", limit=2)
        self.assertEqual([item["id"] for item in ranked], case["top_ids"])
        self.assertEqual(case["viral_ids"], [])

    def test_weekly_comparison_requires_five_to_nine_days(self):
        self.assertTrue(has_continuous_weekly_comparison(
            {"week_date": "2026-07-06"}, {"week_date": "2026-07-01"}
        ))
        self.assertTrue(has_continuous_weekly_comparison(
            {"week_date": "2026-07-10"}, {"week_date": "2026-07-01"}
        ))
        self.assertFalse(has_continuous_weekly_comparison(
            {"week_date": "2026-08-28"}, {"week_date": "2026-07-01"}
        ))


if __name__ == "__main__":
    unittest.main()
