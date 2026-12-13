import json
import math
import unittest
from datetime import date

import numpy as np
import pandas as pd

from data_contract import json_safe_raw_value, parse_nonnegative_integer, parse_percentage, parse_publish_date, summarize_actions


class DataContractTests(unittest.TestCase):
    def test_raw_excel_values_are_strict_json_safe(self):
        values = {
            "empty": json_safe_raw_value(""),
            "nan": json_safe_raw_value(float("nan")),
            "nat": json_safe_raw_value(pd.NaT),
            "numpy_integer": json_safe_raw_value(np.int64(-1)),
            "numpy_float": json_safe_raw_value(np.float64(1.5)),
            "positive_infinity": json_safe_raw_value(math.inf),
            "negative_infinity": json_safe_raw_value(np.float64(-math.inf)),
        }
        self.assertIsNone(values["empty"])
        self.assertIsNone(values["nan"])
        self.assertIsNone(values["nat"])
        self.assertEqual(values["numpy_integer"], -1)
        self.assertEqual(values["numpy_float"], 1.5)
        self.assertEqual(values["positive_infinity"], "Infinity")
        self.assertEqual(values["negative_infinity"], "-Infinity")
        json.dumps(values, allow_nan=False)

    def test_count_formats_and_null_semantics(self):
        self.assertEqual(parse_nonnegative_integer("1,234").value, 1234)
        self.assertEqual(parse_nonnegative_integer("1.2万").value, 12000)
        self.assertEqual(parse_nonnegative_integer(0).value, 0)
        self.assertEqual(parse_nonnegative_integer("").state, "missing")
        self.assertEqual(parse_nonnegative_integer("随便写").state, "invalid")

    def test_note_cover_click_rate_fraction_contract(self):
        cases = {
            "15.8%": 0.158,
            0.158: 0.158,
            15.8: 0.158,
            "0.158%": 0.00158,
            0: 0,
            "100%": 1,
            1: 1,
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertAlmostEqual(
                    parse_percentage(raw, field_contract="note_cover_click_rate_fraction").value,
                    expected,
                )
        self.assertEqual(
            parse_percentage("", field_contract="note_cover_click_rate_fraction").state,
            "missing",
        )

    def test_weekly_percent_points_contract_remains_separate(self):
        self.assertAlmostEqual(parse_percentage("15.8%", field_contract="percent_points").value, 15.8)
        self.assertAlmostEqual(parse_percentage(0.158, field_contract="percent_points").value, 15.8)

    def test_partial_date_requires_anchor_and_avoids_future(self):
        self.assertEqual(parse_publish_date("12-31").state, "review")
        result = parse_publish_date("12-31", date(2026, 7, 11))
        self.assertIsNone(result.value)
        self.assertEqual(result.state, "review")
        nearby = parse_publish_date("07-02", date(2026, 7, 11))
        self.assertEqual(nearby.value, "2026-07-02")
        self.assertEqual(nearby.state, "inferred")

    def test_action_summary_matches_rows(self):
        items = [{"planned_action": action} for action in ("insert", "update", "skip", "error", "review", "insert")]
        summary = summarize_actions(items)
        self.assertEqual(summary["insert_count"], 2)
        self.assertEqual(sum(value for key, value in summary.items() if key.endswith("_count") and key != "total_count"), 6)


if __name__ == "__main__":
    unittest.main()
