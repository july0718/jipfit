import json
import math
import os
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

import inference
import main
import sale_range24 as ranges


class SaleRangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = ranges.REPORT.parent / "model_lab/golden_cases.json"
        cls.case = json.loads(path.read_text(encoding="utf-8"))["cases"][0]
        cls.row = cls.case["input"]

    def test_hash_checked_before_deserialization(self):
        with patch.object(ranges, "MODEL") as model, patch.object(ranges.joblib, "load") as load:
            model.read_bytes.return_value = b"changed"
            with self.assertRaisesRegex(ValueError, "approval mismatch"):
                ranges._load.__wrapped__()
            load.assert_not_called()

    def test_supply_as_of_and_eligibility(self):
        model, report = ranges._load()
        supply = report["supply_features"]
        self.assertEqual(len(supply), 6)
        extra = {name.removeprefix("sup_"): 1.5 for name in supply}
        row = dict(self.row, extra=extra, count12=3)
        sealed = ranges._prepare(row, report)
        self.assertEqual({k: sealed[k] for k in supply}, supply)
        extra["seoul_unsold_log"] = math.nan
        later = ranges._prepare(dict(row, month="2027-01"), report)
        for name, value in supply.items():
            self.assertEqual(later[name], value if name == "sup_seoul_unsold_log" else 1.5)
        with patch.object(model, "predict", wraps=model.predict) as predict:
            result = ranges.sale_ranges([dict(self.row, month="2026-11", area_group=45),
                                         dict(self.row, count12=2, area_group=60),
                                         dict(self.row, count12=None, area_group=75),
                                         dict(self.row, count12=3), dict(self.row, area_group=85)])
            self.assertEqual(set(result), {self.row["area_group"], 85})
            predict.assert_called_once()
            self.assertEqual(predict.call_args.kwargs, {"months": [24]})
            self.assertEqual(len(predict.call_args.args[0]), 2)

    @patch.dict(os.environ, {"JIPFIT_INDEXED_REFERENCE": "1"})
    def test_golden_prediction_and_complex(self):
        row = self.row
        params = {k: row[k] for k in ("complex_id", "area_group")}
        db = MagicMock()
        db.execute.return_value.fetchone.side_effect = [row, {"complex_id": row["complex_id"]}, {"ts": None}, row]
        db.execute.return_value.fetchall.side_effect = [
            [{"area_group": row["area_group"]}, {"area_group": 85}], [row], [],
        ]
        with (patch.object(main, "connect") as connect,
              patch.object(main, "group_pyeongs", return_value={}),
              patch.object(main, "supply_statuses", return_value={}),
              patch.object(main.app.state, "model", inference.load_model(), create=True)):
            connect.return_value.__enter__.return_value = db
            client = TestClient(main.app)
            response = client.get("/api/predict", params=params)
            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual([f["months"] for f in body["forecasts"]], [3, 6, 12])
            for actual, expected in zip(body["forecasts"], self.case["expected"]["forecasts"], strict=True):
                for key in ("price_manwon", "return_percent"):
                    self.assertAlmostEqual(actual[key], expected[key])
            interval = body["range_24"]
            self.assertEqual(set(interval), {"months", "as_of", "low_price_manwon", "high_price_manwon",
                                             "low_return_percent", "high_return_percent", "coverage_pct",
                                             "validation_n"})
            _, report = ranges._load()
            self.assertEqual((interval["months"], interval["as_of"]), (24, row["month"]))
            self.assertEqual((interval["coverage_pct"], interval["validation_n"]),
                             (report["coverage_pct"], report["n"]))
            self.assertLess(interval["low_price_manwon"], interval["high_price_manwon"])
            for side in ("low", "high"):
                factor = 1 + interval[f"{side}_return_percent"] / 100
                self.assertAlmostEqual(interval[f"{side}_price_manwon"], body["reference_price_manwon"] * factor)
            detail = client.get("/api/complex", params={"complex_id": row["complex_id"]}).json()
            self.assertEqual([group["range_24"] for group in detail["area_groups"]], [interval, None])
            with patch.object(ranges, "_load", side_effect=ValueError):
                fallback = client.get("/api/predict", params=params).json()
            self.assertIsNone(fallback["range_24"])
            self.assertEqual(fallback["forecasts"], body["forecasts"])
