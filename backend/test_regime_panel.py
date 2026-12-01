"""The district x month regime panel: index targets and when they are usable, and only district-level columns."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

from districts import DISTRICTS
from test_forecast_performance import installed

AVAILABLE = installed("sklearn", "pyarrow")
FIRST = pd.Period("2003-01", freq="M")
LAST = pd.Period("2026-11", freq="M")


def rate_of(code):
    """Monthly log growth of the synthetic index of a district."""
    return 0.001 * (list(DISTRICTS).index(code) + 1)


def write_macro(directory):
    (Path(directory) / "macro").mkdir()
    months = pd.period_range(FIRST, LAST, freq="M")
    for code in DISTRICTS:
        index = 100 * np.exp(rate_of(code) * (months.asi8 - FIRST.ordinal))
        pd.DataFrame({"reference_month": months.astype(str), "gwangjin_apt_index": index}).to_csv(
            Path(directory) / "macro" / f"{code}.csv", index=False)


@unittest.skipUnless(AVAILABLE, "scikit-learn and pyarrow are required")
class RegimePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import lab_fixtures
        from model_lab import export_panel
        from model_lab.regime_panel import build_regime_panel

        frame = export_panel.panel_columns(lab_fixtures.fold_frame(), [])
        ordinal = pd.PeriodIndex(frame.month, freq="M").asi8
        number = frame.district.astype(int)
        frame["act_district_count3"] = (number % 97 + ordinal % 13).astype(float)    # One value per district-month.
        frame["complex_noise"] = np.random.default_rng(3).normal(size=len(frame))      # Varies between complexes.
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.frame = frame
        cls.directory = lab_fixtures.write_panel(Path(cls.temp.name) / "panel", frame)
        write_macro(cls.directory)
        cls.table, cls.warnings = build_regime_panel(cls.directory)

    def row(self, district, month):
        found = self.table[(self.table.district == district) & (self.table.month == month)]
        self.assertEqual(len(found), 1)
        return found.iloc[0]

    def test_one_row_per_district_and_panel_month(self):
        months = self.frame.month.nunique()
        self.assertEqual(len(self.table), len(DISTRICTS) * months)
        self.assertFalse(self.table.duplicated(["district", "month"]).any())
        self.assertEqual(set(self.table.month), set(self.frame.month))

    def test_the_target_is_the_log_index_change_from_two_months_before(self):
        for code in ("11215", "11110"):
            row = self.row(code, "2019-01")
            for horizon in (3, 6, 12, 24, 36, 48, 60):
                with self.subTest(code=code, horizon=horizon):
                    self.assertAlmostEqual(row[f"ry{horizon}"], rate_of(code) * (horizon + 2), places=9)

    def test_a_target_is_empty_until_the_index_of_its_month_is_usable_two_months_later(self):
        # The panel ends 2026-11: a target of month m and horizon h needs m + h + 2 <= 2026-11.
        self.assertFalse(np.isnan(self.row("11215", "2026-06").ry3))        # 2026-06 + 3 + 2 = 2026-11
        self.assertTrue(np.isnan(self.row("11215", "2026-06").ry6))
        self.assertFalse(np.isnan(self.row("11215", "2025-09").ry12))       # 2025-09 + 12 + 2 = 2026-11
        self.assertTrue(np.isnan(self.row("11215", "2025-10").ry12))
        self.assertTrue(np.isnan(self.row("11215", "2022-01").ry60))        # 2022-01 + 62 = 2027-03
        self.assertFalse(np.isnan(self.row("11215", "2021-09").ry60))       # 2021-09 + 62 = 2026-11

    def test_only_district_level_columns_are_features(self):
        columns = set(self.table.columns)
        self.assertIn("act_district_count3", columns)
        expected = self.frame.groupby(["district", "month"]).act_district_count3.first()
        row = self.row("11200", "2024-05")
        self.assertEqual(row.act_district_count3, expected[("11200", "2024-05")])
        for name in ("complex_noise", "momentum6", "momentum12", "count12", "count6", "log_current", "complex_id",
                     "area_group", "built", "eligible", "indexed_log_current", "y3", "y6", "y12"):
            self.assertNotIn(name, columns)
        self.assertTrue({"n_rows", "log_current_median"} <= columns)

    def test_the_complex_columns_are_summarised_by_row_count_and_median_price(self):
        group = self.frame[(self.frame.district == "11200") & (self.frame.month == "2024-05")]
        row = self.row("11200", "2024-05")
        self.assertEqual(row.n_rows, len(group))
        self.assertAlmostEqual(row.log_current_median, group.log_current.median())

    def test_a_district_level_extra_file_becomes_a_feature(self):
        from model_lab.regime_panel import build_regime_panel

        months = pd.period_range("2018-01", "2026-11", freq="M")
        rows = [(code, str(month), f"{month}-01", float(month.ordinal)) for code in DISTRICTS for month in months]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sentiment.csv"
            pd.DataFrame(rows, columns=["district", "month", "available_at", "mood"]).to_csv(path, index=False)
            path.with_suffix(".features.json").write_text(json.dumps(
                {"mood": {"unit": "-", "asof": "release", "missing": "nan", "source": "test"}}), encoding="utf-8")
            table, _ = build_regime_panel(self.directory, [path])
        found = table[(table.district == "11200") & (table.month == "2024-05")].iloc[0]
        self.assertEqual(found.mood, float(pd.Period("2024-05", freq="M").ordinal))

    def test_the_command_writes_a_csv_and_refuses_to_overwrite(self):
        from model_lab import regime_panel

        with TemporaryDirectory() as directory:
            output = Path(directory) / "regime.csv"
            with redirect_stdout(StringIO()):
                regime_panel.main(["--panel", str(self.directory), "--output", str(output)])
            written = pd.read_csv(output, dtype={"district": str})
            self.assertEqual(len(written), len(self.table))
            with self.assertRaises(SystemExit), redirect_stdout(StringIO()):
                regime_panel.main(["--panel", str(self.directory), "--output", str(output)])

    def test_a_missing_macro_file_is_refused(self):
        from model_lab.regime_panel import regime_targets

        with TemporaryDirectory() as directory:
            table = pd.DataFrame({"district": ["11215"], "month": ["2024-01"]})
            with self.assertRaisesRegex(ValueError, "No macro file"):
                regime_targets(table, directory, LAST)


if __name__ == "__main__":
    unittest.main()
