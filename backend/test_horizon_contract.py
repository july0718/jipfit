"""Tests for the shared horizon contract: 6m index-aligned targets, folds, drift, the shipped 3-horizon guard,
and the registered recipes."""
import unittest

import pandas as pd

import features
import inference
from model_contract import ALL_HORIZONS, MID24_HORIZONS, SHORT_HORIZONS, artifact_horizons, horizon_group
from model_lab.compare_models import drift_monthly_rate
from model_lab.folds import ALL_FOLDS, SHORT_FOLDS, folds_for_horizons, select_folds
from models.registry import RECIPES


class HorizonContractTests(unittest.TestCase):
    def test_horizon_target_ppm_uses_3m_for_short_and_6m_index_aligned_for_long(self):
        periods = pd.period_range("2020-01", "2025-12", freq="M")
        monthly = pd.DataFrame(index=pd.MultiIndex.from_tuples([("C1", 84)]), columns=periods, dtype=float)
        # Put a trade only at 2021-10 (origin=2020-01, h=24 -> target=2022-01, 6m window=[2021-08..2022-01]).
        monthly.loc[("C1", 84), pd.Period("2021-10", freq="M")] = 1000.0
        index_series = pd.Series(
            {pd.Period("2021-10", freq="M"): 100.0, pd.Period("2022-01", freq="M"): 110.0}
        )
        # Short h=12 has no trades in [2020-11..2021-01] -> NaN.
        short_val = features.horizon_target_ppm(monthly, pd.Period("2020-01", freq="M"), 12, index_series)
        self.assertTrue(pd.isna(short_val.iloc[0]))
        # Long h=24 aligns 1000 * (110 / 100) = 1100!
        long_val = features.horizon_target_ppm(monthly, pd.Period("2020-01", freq="M"), 24, index_series)
        self.assertAlmostEqual(long_val.iloc[0], 1100.0)

    def test_folds_and_drift_baseline(self):
        self.assertEqual([f.name for f in select_folds("all_long")], [f.name for f in ALL_FOLDS])
        self.assertEqual([f.name for f in select_folds("short_selection")], ["F2021", "F2022", "F2023", "F2024"])
        self.assertEqual([f.name for f in select_folds("long_selection")],
                         ["F2018", "F2019", "F2020", "F2021", "F2022", "F2023", "F2024"])
        self.assertEqual(folds_for_horizons(SHORT_HORIZONS), SHORT_FOLDS)
        self.assertEqual(folds_for_horizons(ALL_HORIZONS), ALL_FOLDS)

        panel = pd.DataFrame({"month": ["2019-01", "2020-01"], "y12": [0.12, 0.99], "eligible": [True, True]})
        # Only 2019-01 is mature by 2020-04 (2019-01 + 14 = 2020-03 <= 2020-04; 2020-01 + 14 = 2021-03 > 2020-04).
        self.assertAlmostEqual(drift_monthly_rate(panel, "2020-04"), 0.01)

    def test_shipped_format1_model_stays_3_horizons(self):
        model = inference.load_model()
        self.assertEqual(artifact_horizons(model), SHORT_HORIZONS)
        # contract-mid-horizons §5: 3, 6 short; 12, 24 mid; past 24 long.
        self.assertEqual([horizon_group(h) for h in (3, 6, 12, 24, 36, 60)],
                         ["short", "short", "mid", "mid", "long", "long"])

    def test_mid24_horizon_set_is_allowed_and_others_are_not(self):
        self.assertEqual(artifact_horizons({"format": 2, "horizons": [3, 6, 12, 24]}), MID24_HORIZONS)
        self.assertEqual(artifact_horizons({"format": 2, "horizons": list(ALL_HORIZONS)}), ALL_HORIZONS)
        for refused in ([3, 6, 12, 24, 36], [24], [3, 6, 24]):
            with self.subTest(horizons=refused), self.assertRaises(ValueError):
                artifact_horizons({"format": 2, "horizons": refused})
        self.assertEqual(artifact_horizons({"cutoff": "2026-11"}), SHORT_HORIZONS)     # Format 1.

    def test_registry_has_joint_curve_lstm_and_mid_direct(self):
        self.assertEqual(sorted(RECIPES), ["joint_curve", "lstm", "mid_direct"])


if __name__ == "__main__":
    unittest.main()
