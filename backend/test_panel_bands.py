"""Panel grouping columns (§13-3) and the price decomposition against the official holdout evaluation (§13-4)."""
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

from test_forecast_performance import HoldoutModel, csv_path, installed, real_psycopg, run_holdout

AVAILABLE = installed("sklearn", "pyarrow") and real_psycopg()


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class BandTests(unittest.TestCase):
    def frame(self, rows):
        frame = pd.DataFrame(rows, columns=["month", "log_current", "eligible", "months_since_trade", "built"])
        frame["complex_id"] = "서울특별시 성동구 성수동1가|1|단지"
        return frame

    def test_price_bands_are_quintiles_of_the_eligible_rows_of_each_month(self):
        from model_lab.export_panel import add_bands

        first = [("2025-01", float(value), True, 0, 2000) for value in range(1, 11)]
        # Sparse rows do not move the boundaries: 1.5, 2.8, ..., 8.2 for the values 1..10.
        sparse = [("2025-01", value, False, 0, 2000) for value in (-50.0, 2.8, 2.81, 99.0)]
        second = [("2025-02", float(value), True, 0, 2000) for value in (100, 200, 300, 400, 500)]
        frame = add_bands(self.frame(first + sparse + second))
        self.assertEqual(frame.price_band.tolist()[:10], [1, 1, 2, 2, 3, 3, 4, 4, 5, 5])
        self.assertEqual(frame.price_band.tolist()[10:14], [1, 1, 2, 5])     # A boundary value stays low.
        self.assertEqual(frame.price_band.tolist()[14:], [1, 2, 3, 4, 5])

    def test_the_other_bands_follow_their_boundaries(self):
        from model_lab.export_panel import add_bands

        rows = [("2025-01", 7.0, True, since, built) for since, built in
                ((0, 1980), (1, 1989), (2, 1990), (3, 1999), (5, 2000), (6, 2009), (11, 2010), (0, 2024))]
        frame = add_bands(self.frame(rows))
        self.assertEqual(frame.last_trade_band.tolist(), ["0", "1-2", "1-2", "3-5", "3-5", "6+", "6+", "0"])
        self.assertEqual(frame.built_band.tolist(), ["~1989", "~1989", "1990-99", "1990-99", "2000-09",
                                                     "2000-09", "2010~", "2010~"])
        self.assertEqual(set(frame.dong), {"성수동1가"})


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class OfficialPriceTests(unittest.TestCase):
    def test_the_decomposition_matches_the_official_price_figures(self):
        import evaluate_seoul_holdout
        import lab_fixtures
        from model_lab.compare_models import fold_rows, predictions_for, price_table, score_rows
        from model_lab.folds import BY_NAME
        from model_lab.panel import load_panel

        with TemporaryDirectory() as directory:
            prefix = run_holdout(evaluate_seoul_holdout, directory, "official")
            official = pd.read_csv(csv_path(prefix, "price-overall")).set_index("horizon")
        panel = load_panel(lab_fixtures.panel_directory())
        fold = BY_NAME["F2025"]
        positions = fold_rows(panel.frame, fold)
        test = panel.frame.iloc[positions].reset_index(drop=True)
        found = predictions_for({"model": HoldoutModel()}, test, panel.sequences.take(positions), {})
        rows, _ = score_rows(test, {"baseline": found, "candidate": found}, fold)
        table = price_table(rows).query("fold == 'F2025' and returns == 'candidate'") \
            .set_index(["horizon", "reference"])
        for horizon in (3, 6, 12):
            with self.subTest(horizon=horizon):
                expected = official.loc[horizon]
                original, indexed = table.loc[(horizon, "original")], table.loc[(horizon, "indexed")]
                self.assertEqual((original.n, indexed.n), (expected.n, expected.n))
                np.testing.assert_allclose(original.price_mae_manwon, expected.base_mae_manwon, rtol=1e-10)
                np.testing.assert_allclose(indexed.price_mae_manwon, expected.indexed_mae_manwon, rtol=1e-10)
                self.assertNotAlmostEqual(original.price_mae_manwon, indexed.price_mae_manwon, places=3)


if __name__ == "__main__":
    unittest.main()
