import math
import unittest

from district_summary import INDEX_SQL, average_return, build_summaries, jeonse_changes, log_percent, month_before
from districts import DISTRICTS


class DistrictSummaryTest(unittest.TestCase):
    def test_log_percent(self):
        self.assertEqual(log_percent(math.log(1.1)), 10.0)
        self.assertEqual(log_percent(math.log(0.95)), -5.0)
        self.assertIsNone(log_percent(None))
        self.assertIsNone(log_percent(float("nan")))

    def test_average_return_is_the_plain_mean_of_served_forecasts(self):
        rows = [{"predictable": True, "returns": {"3": 1.0, "12": 10.0}}, {"predictable": True, "returns": {12: 5.0}},
                {"predictable": True, "returns": {"3": 2.0}}, {"predictable": False, "returns": {"12": 90.0}},
                {"predictable": True, "returns": {"12": float("nan")}}, {"predictable": False}]
        self.assertEqual(average_return(rows, 12), 7.5)
        self.assertIsNone(average_return([], 12))
        self.assertIsNone(average_return(rows, 24))

    def test_month_before_crosses_years(self):
        self.assertEqual(month_before("2026-10", 12), "2025-10")
        self.assertEqual(month_before("2026-02", 3), "2025-11")

    def test_jeonse_change_uses_latest_month_and_needs_the_year_before(self):
        rows = [{"code": "11215", "month": "2025-10", "value": 100.0},
                {"code": "11215", "month": "2026-09", "value": 102.0},
                {"code": "11215", "month": "2026-10", "value": 103.0},
                {"code": "11200", "month": "2026-10", "value": 101.0},
                {"code": "99999", "month": "2026-10", "value": 50.0}]
        changes = jeonse_changes(rows)
        self.assertEqual(changes["광진구"], ("2026-10", 3.0))
        self.assertEqual(changes["성동구"], ("2026-10", None))
        self.assertEqual(set(changes), {"광진구", "성동구"})

    def test_every_district_has_a_summary(self):
        summaries = build_summaries(
            [{"name": "광진구", "month": "2026-12", "change_3m": math.log(1.02), "change_12m": math.log(1.1)}],
            [],
            [{"name": "광진구", "trades_1y": 120, "trades_3y": 400}])
        self.assertEqual(set(summaries), set(DISTRICTS.values()))
        self.assertEqual(summaries["광진구"], {
            "index_month": "2026-12", "apt_index_change_3m": 2.0, "apt_index_change_12m": 10.0,
            "jeonse_month": None, "jeonse_index_change_12m": None, "trades_1y": 120, "trades_3y": 400})
        self.assertEqual(summaries["강남구"]["trades_3y"], 0)
        self.assertIsNone(summaries["강남구"]["apt_index_change_12m"])

    def test_districts_with_different_index_months_both_get_a_summary(self):
        summaries = build_summaries(
            [{"name": "광진구", "month": "2026-12", "change_3m": math.log(1.02), "change_12m": math.log(1.1)},
             {"name": "성동구", "month": "2026-11", "change_3m": math.log(1.01), "change_12m": math.log(1.05)}],
            [], [])
        self.assertEqual(summaries["광진구"]["index_month"], "2026-12")
        self.assertEqual(summaries["성동구"]["index_month"], "2026-11")
        self.assertEqual(summaries["성동구"]["apt_index_change_12m"], 5.0)

    def test_index_query_uses_each_districts_served_month(self):
        self.assertIn("district_input_months", INDEX_SQL)
        self.assertNotIn("max(month) FROM model_inputs", INDEX_SQL)


if __name__ == "__main__":
    unittest.main()
