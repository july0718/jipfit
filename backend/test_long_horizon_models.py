"""Tests for Step 4: 7-horizon contract, 6m index-aligned targets, folds, drift, spline_curve & hierarchical_gbm."""
import math
import unittest

import numpy as np
import pandas as pd

import features
import inference
from model_contract import ALL_HORIZONS, QUANTILES, SHORT_HORIZONS, artifact_horizons, horizon_group
from model_lab.compare_models import drift_monthly_rate
from model_lab.folds import ALL_FOLDS, SHORT_FOLDS, folds_for_horizons, select_folds
from models.hierarchical_gbm import HierarchicalGBMRecipe
from models.registry import RECIPES
from models.spline_curve import SplineCurveRecipe


def _synthetic_training_table(n=120):
    rng = np.random.default_rng(7)
    months = [f"{2010 + (i // 12):04d}-{(i % 12) + 1:02d}" for i in range(n)]
    df = pd.DataFrame({
        "complex_id": [f"서울특별시 광진구 구의동|{i % 10}|단지{i % 10}" for i in range(n)],
        "area_group": [84] * n,
        "month": months,
        "area_group_f": 84.0,
        "built": 2005.0,
        "age": 15.0 + rng.normal(0, 3, n),
        "log_current": 6.5 + rng.normal(0, 0.1, n),
        "count6": 5.0,
        "count12": 10.0,
        "momentum6": rng.normal(0.02, 0.03, n),
        "momentum12": rng.normal(0.04, 0.05, n),
        "volatility": 0.03,
        "months_since_trade": 0.0,
        "floor_known": 8.0,
        "time_index": np.arange(n, dtype=float),
        "month_sin": np.sin(2 * np.pi * (np.arange(n) % 12) / 12.0),
        "month_cos": np.cos(2 * np.pi * (np.arange(n) % 12) / 12.0),
        "policy_rate": 2.5 + rng.normal(0, 0.5, n),
        "policy_rate_change_3m": rng.normal(0, 0.1, n),
        "district_apt_index_change_3m": rng.normal(0.01, 0.02, n),
        "district_apt_index_change_12m": rng.normal(0.04, 0.04, n),
    })
    feat_cols = list(SplineCurveRecipe.default_features)
    y = np.column_stack([
        0.003 * h + 0.2 * df["momentum6"].to_numpy() * (h / 12.0) + rng.normal(0, 0.01 * math.sqrt(h), n)
        for h in ALL_HORIZONS
    ])
    avail = pd.PeriodIndex(df.month, freq="M").asi8[:, None] + np.array(ALL_HORIZONS) + 2
    return df, feat_cols, y, avail


class LongHorizonStep4Tests(unittest.TestCase):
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

    def test_spline_curve_and_hierarchical_gbm_fit_predict_and_quantiles(self):
        self.assertIn("spline_curve", RECIPES)
        self.assertIn("hierarchical_gbm", RECIPES)
        df, feat_cols, y, avail = _synthetic_training_table(140)
        cutoff = pd.Period("2026-11", freq="M")

        spline = SplineCurveRecipe({"horizons": list(ALL_HORIZONS), "half_life": 36}, feat_cols)
        spline.fit(df, y, avail, cutoff)
        sp_pred = spline.predict(df.head(5))
        self.assertEqual(sp_pred.shape, (5, 7))
        self.assertTrue(np.isfinite(sp_pred).all())

        hgbm = HierarchicalGBMRecipe({"horizons": list(ALL_HORIZONS), "max_iter": 15, "min_samples_leaf": 5}, feat_cols)
        hgbm.fit(df, y, avail, cutoff)
        q_pred = hgbm.predict_quantiles(df.head(5))
        self.assertEqual(q_pred.shape, (5, 7, 3))
        self.assertTrue(np.isfinite(q_pred).all())
        self.assertTrue(np.all(q_pred[:, :, 0] <= q_pred[:, :, 1] + 1e-9))
        self.assertTrue(np.all(q_pred[:, :, 1] <= q_pred[:, :, 2] + 1e-9))

        # Check inference response for 7-horizon quantile model
        row = df.iloc[0].to_dict()
        row["representative_area"] = 84.5
        row["indexed_log_current"] = row["log_current"]
        row["confidence_tier"] = "medium"
        out = inference.forecast(hgbm, row)
        self.assertEqual([f["months"] for f in out["forecasts"]], list(ALL_HORIZONS))
        self.assertEqual(out["confidence_tier"], "medium")
        self.assertEqual(out["forecasts"][0]["horizon_group"], "short")
        self.assertIsNone(out["forecasts"][0]["cagr_percent"])
        self.assertEqual(out["forecasts"][-1]["horizon_group"], "long")
        self.assertIsNotNone(out["forecasts"][-1]["cagr_percent"])
        self.assertIn("low_price_manwon", out["forecasts"][-1])
        self.assertIn("high_price_manwon", out["forecasts"][-1])

    def test_shipped_format1_model_stays_3_horizons(self):
        model = inference.load_model()
        self.assertEqual(artifact_horizons(model), SHORT_HORIZONS)
        self.assertEqual(horizon_group(3), "short")
        self.assertEqual(horizon_group(24), "mid")
        self.assertEqual(horizon_group(60), "long")


if __name__ == "__main__":
    unittest.main()
