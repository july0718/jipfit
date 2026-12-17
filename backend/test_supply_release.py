"""Supply statistics are usable from their actual release date (plan 2구간 D1)."""
from datetime import date
import math
from pathlib import Path
import unittest
from unittest.mock import patch

import pandas as pd

from feature_providers import supply_pipeline
import macro_series

ROOT = Path(__file__).resolve().parent
KEYS = pd.DataFrame({"complex_id": ["서울특별시 광진구 구의동|1|현대"], "area_group": [84]})
# 1구간 W2⑤: 서울 미분양 2024-12 (957호) was released on 2025-02-05, after the old fixed rule's 2025-02-01.
W2_CASE = {("unsold", "2024-11"): date(2024, 12, 31), ("unsold", "2024-12"): date(2025, 2, 5)}


class ReleaseTable(unittest.TestCase):
    def test_the_table_lists_every_supply_metric_with_iso_dates_and_an_estimate_flag(self):
        table = pd.read_csv(ROOT / "supply_release_dates.csv", dtype=str)
        self.assertEqual(list(table.columns), ["metric", "month", "released_on", "estimated", "source"])
        self.assertEqual(set(table.metric), {metric for metric, *_ in macro_series.KOSIS_SUPPLY_TABLES})
        self.assertFalse(table.duplicated(["metric", "month"]).any())
        self.assertTrue(set(table.estimated) <= {"0", "1"})
        released = pd.to_datetime(table.released_on, format="%Y-%m-%d")
        months = pd.PeriodIndex(table.month, freq="M")
        self.assertTrue((released > months.to_timestamp(how="end")).all())     # Never before the month ends.
        estimated = table.estimated == "1"
        self.assertTrue((released[estimated] == (months[estimated] + 3).to_timestamp()).all())
        self.assertEqual(macro_series.read_supply_releases()[("unsold", "2024-12")], date(2025, 2, 5))

    def test_a_listed_month_uses_its_release_and_another_the_three_month_fallback(self):
        with patch.dict(macro_series.SUPPLY_RELEASES, W2_CASE, clear=True):
            self.assertEqual(macro_series.supply_release_date("unsold", "2024-12"), date(2025, 2, 5))
            self.assertEqual(macro_series.supply_release_date("unsold", "2025-01"), date(2025, 4, 1))
            self.assertEqual(macro_series.supply_window_end("unsold", date(2025, 2, 1)), "2024-11")
            self.assertEqual(macro_series.supply_window_end("unsold", date(2025, 3, 1)), "2024-12")
            # Without the table the fallback is three months: at 2025-03-01 the latest month is 2024-12.
            self.assertEqual(macro_series.supply_window_end("starts", date(2025, 3, 1)), "2024-12")


class ReleaseAvailability(unittest.TestCase):
    def rows(self):
        # Stored under the old fixed two-month rule (available on the 1st of the second month after).
        return [("SEOUL", "2024-11", "unsold", 931.0, date(2025, 1, 1)),
                ("SEOUL", "2024-12", "unsold", 957.0, date(2025, 2, 1)),
                ("SEOUL", "2024-12", "households", 100000.0, date(2025, 1, 15))]

    def test_a_late_release_is_held_back_even_when_stored_with_the_old_date(self):
        with patch.dict(macro_series.SUPPLY_RELEASES, W2_CASE, clear=True):
            february = supply_pipeline.compute_frame({}, self.rows(), None, KEYS, "2025-02")
            march = supply_pipeline.compute_frame({}, self.rows(), None, KEYS, "2025-03")
        self.assertEqual(february.seoul_unsold_log.iloc[0], math.log1p(931))
        self.assertEqual(march.seoul_unsold_log.iloc[0], math.log1p(957))

    def test_rolling_totals_end_at_the_latest_released_month(self):
        rows = [("SEOUL", "2024-12", "households", 120000.0, date(2025, 1, 15))]
        rows += [("SEOUL", str(m), "starts", 100.0, date(2020, 1, 1)) for m in pd.period_range("2023-01", "2025-01", freq="M")]
        schedule = {("starts", str(m)): (m + 1).to_timestamp(how="end").date()
                    for m in pd.period_range("2023-01", "2025-01", freq="M")}
        schedule[("starts", "2025-01")] = date(2025, 3, 5)     # Late: still unknown on 2025-03-01.
        with patch.dict(macro_series.SUPPLY_RELEASES, schedule, clear=True):
            self.assertEqual(macro_series.supply_window_end("starts", date(2025, 3, 1)), "2024-12")
            out = supply_pipeline.compute_frame({}, rows, None, KEYS, "2025-03")
        self.assertAlmostEqual(out.seoul_starts_12m_ratio.iloc[0], 1200 / 120000)


class ServedModelUnchanged(unittest.TestCase):
    """The served model (W2_hl48) uses no supply feature, so the release dates change none of its forecasts."""

    def test_the_served_artifact_has_no_supply_feature(self):
        try:
            import joblib
            artifact = joblib.load(ROOT / "joint_model.joblib")
        except Exception as error:      # noqa: BLE001 - scikit-learn missing locally
            self.skipTest(f"cannot load the served artifact: {error}")
        supply = {definition.name for definition in supply_pipeline.FEATURES}
        self.assertTrue(supply)
        self.assertFalse(set(artifact["features"]) & supply)
        self.assertFalse({"seoul_unsold", "metro_unsold", "starts", "permits"} & set(artifact["features"]))


if __name__ == "__main__":
    unittest.main()
