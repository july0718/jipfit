"""Regime-age features of the district index: definitions, short history, release rule, panel CLI."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

import feature_registry
from feature_providers import regime_age


def series(values, start="2015-01"):
    return pd.Series(np.asarray(values, float), index=pd.period_range(start, periods=len(values), freq="M"))


def macro_file(path, values, start="2015-01", release_day=15):
    months = pd.period_range(start, periods=len(values), freq="M")
    frame = pd.DataFrame({"reference_month": months.astype(str), "policy_rate": 2.0, "gwangjin_apt_index": values})
    frame["gwangjin_apt_index_available_at"] = [
        (m + 1).to_timestamp().replace(day=release_day).date().isoformat() for m in months]
    frame.to_csv(path, index=False)
    return path


def released_after_a_month(value):
    return pd.Series((value.index + 1).to_timestamp() + pd.Timedelta(days=14), index=value.index)


class DefinitionTests(unittest.TestCase):
    def test_rising_index(self):
        last = regime_age.features_by_month(series(100 * np.exp(0.01 * np.arange(100)))).iloc[-1]
        self.assertAlmostEqual(last.district_index_change_24m, 0.24)
        self.assertAlmostEqual(last.index_drawdown_60m, 0.0)
        self.assertEqual(last.months_since_index_peak, 0)
        self.assertEqual(last.months_since_index_trough, 59)
        self.assertAlmostEqual(last.index_accel_12m, 0.0)

    def test_peak_then_decline(self):
        log = np.concatenate([0.01 * np.arange(81), 0.8 - 0.02 * np.arange(1, 20)])   # peak at k = 80, 100 months
        frame = regime_age.features_by_month(series(100 * np.exp(log)))
        t = 90
        row = frame.iloc[t]
        self.assertEqual(row.months_since_index_peak, 10)
        self.assertAlmostEqual(row.index_drawdown_60m, log[t] - log[80])
        self.assertEqual(row.months_since_index_trough, 59)          # the window starts at its lowest point k = 31
        self.assertAlmostEqual(row.district_index_change_24m, log[t] - log[t - 24])
        self.assertAlmostEqual(row.index_accel_12m, (log[t] - log[t - 12]) - (log[t - 12] - log[t - 24]))

    def test_trough_and_ties_use_the_latest_month(self):
        values = [100.0] * 70
        values[50] = 80.0
        row = regime_age.features_by_month(series(values)).iloc[69]
        self.assertEqual(row.months_since_index_trough, 19)
        self.assertEqual(row.months_since_index_peak, 0)

    def test_less_than_60_months_is_nan_for_window_features(self):
        last = regime_age.features_by_month(series(100 * np.exp(0.01 * np.arange(59)))).iloc[-1]
        for name in ("index_drawdown_60m", "months_since_index_peak", "months_since_index_trough"):
            self.assertTrue(math.isnan(last[name]), name)
        self.assertAlmostEqual(last.district_index_change_24m, 0.24)
        self.assertTrue(regime_age.features_by_month(series([100.0] * 20)).isna().all().all())

    def test_a_gap_inside_the_window_gives_nan(self):
        values = 100 * np.exp(0.01 * np.arange(80))
        values[60] = np.nan
        frame = regime_age.features_by_month(series(values))
        self.assertTrue(math.isnan(frame.iloc[79].index_drawdown_60m))
        self.assertFalse(math.isnan(frame.iloc[79].district_index_change_24m))
        self.assertTrue(frame.iloc[60].isna().all())


class ReleaseTests(unittest.TestCase):
    def test_only_released_months_are_used(self):
        value = series(100 * np.exp(0.01 * np.arange(80)))
        found = regime_age.values_at(value, released_after_a_month(value), "2021-06")
        # Anchor 2021-06: 2021-04 was released on 2021-05-15, 2021-05 only on 2021-06-15.
        self.assertEqual(found["regime_age_source_month"], "2021-04")
        self.assertEqual(found["regime_age_missing"], "ok")
        self.assertAlmostEqual(found["district_index_change_24m"], 0.24)
        self.assertEqual(found["months_since_index_peak"], 0)

    def test_not_published_and_stale(self):
        value = series(100 * np.exp(0.01 * np.arange(80)))
        released = released_after_a_month(value)
        self.assertEqual(regime_age.values_at(value, released, "2015-01")["regime_age_missing"], "not_published")
        stale = regime_age.values_at(value, released, "2023-01")
        self.assertEqual(stale["regime_age_missing"], "stale")
        self.assertTrue(math.isnan(stale["district_index_change_24m"]))

    def test_short_history_is_flagged(self):
        value = series(100 * np.exp(0.01 * np.arange(40)))
        found = regime_age.values_at(value, released_after_a_month(value), "2018-06")
        self.assertEqual(found["regime_age_missing"], "short_history")
        self.assertTrue(math.isnan(found["index_drawdown_60m"]))

    def test_provider_reads_the_macro_path(self):
        keys = pd.DataFrame({"complex_id": ["서울특별시 광진구 a|1|x", "서울특별시 광진구 b|1|y"], "area_group": [3, 4]})
        with TemporaryDirectory() as raw:
            path = macro_file(Path(raw) / "11215.csv", 100 * np.exp(0.01 * np.arange(100)))
            found = regime_age.compute(None, keys, "2022-06", macro_path=path)
            missing = regime_age.compute(None, keys, "2022-06", macro_path=Path(raw) / "none.csv")
        self.assertEqual(list(found.columns), ["complex_id", "area_group", *regime_age.NAMES, *regime_age.DIAGNOSTICS])
        self.assertTrue((found.regime_age_missing == "ok").all())
        self.assertAlmostEqual(found.district_index_change_24m[1], 0.24)
        self.assertTrue((missing.regime_age_missing == "no_source").all())
        self.assertTrue(missing[list(regime_age.NAMES)].isna().all().all())

    def test_registry_accepts_the_definitions(self):
        feature_registry.provider_definitions([regime_age])


class PanelCliTests(unittest.TestCase):
    def test_panel_to_district_table(self):
        with TemporaryDirectory() as raw:
            panel, output = Path(raw) / "panel", Path(raw) / "out"
            (panel / "macro").mkdir(parents=True)
            macro_file(panel / "macro" / "11215.csv", 100 * np.exp(0.01 * np.arange(90)))
            macro_file(panel / "macro" / "11680.csv", 100 * np.exp(-0.01 * np.arange(90)), release_day=20)
            (panel / "macro" / "notes.csv").write_text("x\n1\n", encoding="utf-8")
            self.assertEqual(regime_age.main(["--panel", str(panel), "--output", str(output)]), 0)
            frame, declared = feature_registry.read_extra(output / "regime_age.csv")
            written = json.loads((output / "regime_age.features.json").read_text(encoding="utf-8"))
        self.assertEqual(written, declared)
        self.assertEqual(list(frame.columns), ["district", "month", "available_at", *regime_age.NAMES])
        self.assertEqual(set(frame.district.astype(str)), {"11215", "11680"})
        row = frame[(frame.district.astype(str) == "11680") & (frame.month == "2022-06")].iloc[0]
        self.assertEqual(row.available_at, "2022-07-20")
        self.assertAlmostEqual(row.district_index_change_24m, -0.24)
        self.assertEqual(row.months_since_index_peak, 59)
        self.assertEqual(row.months_since_index_trough, 0)
        released = pd.to_datetime(frame.available_at)
        self.assertTrue((released > pd.PeriodIndex(frame.month, freq="M").to_timestamp()).all())
        self.assertTrue(all(d["asof"] == "release" for d in declared.values()))


if __name__ == "__main__":
    unittest.main()
