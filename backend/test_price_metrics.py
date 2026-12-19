from pathlib import Path
import unittest
from unittest.mock import MagicMock

from price_metrics import OFFICIAL_MODEL_SHA, official_prices, price_ape, return_ape
from seoul_reference import check_file
from performance_report import load_performance

BACKEND = Path(__file__).resolve().parent
PREFIX = BACKEND.parents[1] / "jipfit-audit/w2-holdout-2025-04"


class PriceMetricsTests(unittest.TestCase):
    def test_same_origin(self):
        for pred, actual in ((120, 80), (90, 112), (90, 90)):
            self.assertAlmostEqual(price_ape(pred, actual), return_ape(pred - 100, actual - 100))
        for invalid in (0, -1, float("nan"), float("inf"), -float("inf")):
            self.assertIsNone(price_ape(23, invalid))
            self.assertIsNone(return_ape(20, invalid - 100))

    def test_public_rows_even_with_unfiltered_cursor(self):
        db = MagicMock()
        db.execute.return_value.fetchone.return_value = {"first_month": "2025-01"}
        db.execute.return_value.fetchall.return_value = [
            dict(horizon=h, model="seoul", district="11110", eligible=0) for h in (3, 24, 36, 48, 60)
        ]
        body = load_performance(db, {})
        for rows in (body["backtest"]["official"]["by_horizon"], body["backtest"]["official"]["by_district"],
                     body["backtest"]["trend"]["by_month"], body["live"]["by_horizon"]):
            self.assertEqual([r["horizon"] for r in rows], [3])
        self.assertEqual(set(body["live"]["next_result"]), {"3", "6", "12"})

    def test_approved_offline_totals(self):
        published = BACKEND.parent / "frontend/public/metadata/seoul-forecast-reference.json"
        reference = check_file(published)
        sql = (BACKEND / "db/forecast_performance.sql").read_text(encoding="utf8")
        self.assertEqual(reference["model_sha256"], OFFICIAL_MODEL_SHA)
        self.assertIn(OFFICIAL_MODEL_SHA, sql)
        for h in reference["horizons"]:
            self.assertIn(f"({h['months']}, 30717, {h['sample_count']},", sql)
        # The per-origin rows are deliberately outside the public checkout.
        if not PREFIX.with_name(PREFIX.name + "-seoul-residuals.csv").exists():
            return
        rows = official_prices(PREFIX, published)
        self.assertEqual([r["price_n"] for r in rows], [23255, 21901, 22051])
        self.assertEqual([r["missing"] for r in rows], [7462, 8816, 8666])
        for row in rows:
            self.assertIn(f"{row['price_mape_pct']}, {row['price_medape_pct']}", sql)
