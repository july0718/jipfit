"""Model contract: format 1 keeps loading and predicting as before, format 2 is checked before use.

Cases that need scikit-learn or FastAPI are skipped without them.
"""
import importlib.util
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import joblib
import numpy as np
import pandas as pd

from districts import DISTRICTS
import inference
import model_contract

ROOT = Path(__file__).resolve().parent
FLAG = "JIPFIT_INDEXED_REFERENCE"


def installed(*names):
    def found(name):
        try:
            return importlib.util.find_spec(name) is not None
        except ValueError:  # A stand-in module installed by another test has no spec.
            return False
    return all(found(name) for name in names)


class StubPredictor:
    """Module level, so joblib can store it. Growth depends on log_current and the horizon only."""
    input_kind = "tabular"

    def __init__(self, features=("area_group", "log_current")):
        self.features = list(features)

    def predict(self, table, months=(3, 6, 12), sequence=None):
        return np.column_stack([0.001 * table.log_current.to_numpy() * month for month in months])


class FixedOutput:
    features = ["log_current"]

    def __init__(self, output):
        self.output = output

    def predict(self, table, months=(3, 6, 12)):
        return self.output


def format_2(model=None, **changes):
    model = model or StubPredictor()
    return {"format": 2, "model": model, "model_version": "stub@2026-11-20261201", "recipe": "stub", "spec": {},
            "features": list(model.features), "input_kind": "tabular", "sequence": None, "scope": list(DISTRICTS),
            "cutoff": "2026-11", "panel": {"asof": "2026-11", "sha256": "0" * 64},
            "requires": {"numpy": model_contract.installed_version("numpy")}, "training": {"rows": 1, "tasks": {}},
            **changes}


def gwangjin_rows(*positions):
    inputs = pd.read_csv(ROOT / "db/gwangjin/inputs.csv", encoding="utf-8-sig")
    rows = inputs.astype(object).where(inputs.notna(), None).to_dict("records")
    for row in rows:
        row["representative_area"] = float(row["area_group"])
    return [rows[position] for position in positions] if positions else rows


@unittest.skipUnless(installed("sklearn"), "scikit-learn is required")
class FormatOneTests(unittest.TestCase):
    # inference.predict_growth of the production artifact at f1c0388, before the contract existed.
    RECORDED = {
        0: ("서울특별시 광진구 광장동|105|워커힐현대빌", 135,
            [-0.01691193921117625, -0.030236684321888432, -0.07081992171295942]),
        57: ("서울특별시 광진구 자양동|227-7|더샵스타시티", 165,
             [0.001219471822698306, 0.0020660155729759623, 0.004327704110677139]),
    }

    def setUp(self):
        from test_forecast_performance import legacy_model

        legacy_model(self)      # The format 1 model these values were recorded with (in service until W3).

    def test_the_production_artifact_loads_and_predicts_as_before(self):
        artifact = joblib.load(inference.MODEL_PATH)
        self.assertEqual(model_contract.artifact_format(artifact), 1)
        model = inference.load_model()
        self.assertEqual(type(model).__name__, "JointCurve")
        self.assertEqual(model.features, list(model_contract.CURRENT_JOINT_CURVE_FEATURES))
        self.assertEqual(model.spec, model_contract.CURRENT_JOINT_CURVE_SPEC)
        for position, (cid, group, expected) in self.RECORDED.items():
            row, = gwangjin_rows(position)
            self.assertEqual((row["complex_id"], row["area_group"]), (cid, group))
            np.testing.assert_allclose(inference.predict_growth(model, [row])[0], expected, rtol=1e-10)

    def test_the_adapter_changes_no_prediction(self):
        model = inference.load_model()
        rows = gwangjin_rows()
        direct = model.predict(pd.DataFrame(rows, columns=model.features, dtype=float), months=(3, 6, 12))
        np.testing.assert_array_equal(inference.predict_growth(model, rows), direct)

    def test_the_version_is_derived_from_the_cutoff(self):
        inference.model_fingerprint.cache_clear()
        self.assertEqual(inference.model_fingerprint()["model_version"], "joint_curve_allhistory@2026-11")


class FormatTwoTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "model.joblib"
        inference.model_fingerprint.cache_clear()
        self.addCleanup(inference.model_fingerprint.cache_clear)

    def load(self, artifact):
        joblib.dump(artifact, self.path)
        with patch.object(inference, "MODEL_PATH", self.path):
            return inference.load_model(), inference.model_fingerprint()

    def test_a_matching_artifact_loads(self):
        model, fingerprint = self.load(format_2())
        self.assertIsInstance(model, StubPredictor)
        self.assertEqual((fingerprint["model_version"], fingerprint["cutoff"]), ("stub@2026-11-20261201", "2026-11"))

    def refused(self, pattern, artifact):
        with self.assertRaisesRegex(ValueError, pattern):
            self.load(artifact)

    def test_a_different_or_missing_library_version_stops_the_start(self):
        self.refused("numpy needs 0.0.1", format_2(requires={"numpy": "0.0.1"}))
        self.refused("no-such-package needs 1.0, installed none", format_2(requires={"no-such-package": "1.0"}))
        self.refused("exact versions", format_2(requires={}))

    def test_an_artifact_must_agree_with_its_model(self):
        broken = format_2()
        del broken["panel"]
        self.refused("lacks: panel", broken)
        self.refused("Unknown model artifact format", format_2(format=3))
        self.refused("features do not match", format_2(features=["log_current"]))
        self.refused("input_kind", format_2(input_kind="sequence"))
        self.refused("must not describe a sequence", format_2(sequence={"months": 18, "channels": ["x"]}))
        self.refused("25 Seoul districts", format_2(scope=["11215"]))


class OutputCheckTests(unittest.TestCase):
    ROWS = [{"log_current": 7.0}, {"log_current": 6.5}]

    def test_non_finite_output_raises(self):
        for bad in (np.nan, np.inf):
            output = np.zeros((2, 3))
            output[1, 2] = bad
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "non-finite"):
                inference.predict_growth(FixedOutput(output), self.ROWS)

    def test_a_wrong_shape_raises(self):
        with self.assertRaisesRegex(ValueError, "must be 2 x 3"):
            inference.predict_growth(FixedOutput(np.zeros((2, 2))), self.ROWS)


class RecipeTests(unittest.TestCase):
    @unittest.skipUnless(installed("sklearn"), "scikit-learn is required")
    def test_the_registry_offers_the_current_algorithm(self):
        from joint_model import JointCurve
        from models.registry import RECIPES

        recipe = RECIPES["joint_curve"]
        self.assertTrue(issubclass(recipe, JointCurve))
        self.assertEqual(recipe.input_kind, "tabular")


@unittest.skipUnless(installed("fastapi", "sklearn", "psycopg"), "FastAPI, scikit-learn and psycopg are required")
class PredictResponseTests(unittest.TestCase):
    def setUp(self):
        from test_forecast_performance import legacy_model

        legacy_model(self)      # db/gwangjin inputs have no extra features.

    def test_only_model_version_is_added_to_the_response(self):
        import main

        row, = gwangjin_rows(0)

        class OneRow:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, *args):
                return self

            def fetchone(self):
                return row

        inference.model_fingerprint.cache_clear()
        main.app.state.model = inference.load_model()
        main.app.state.explain_baseline = None
        with patch.object(main, "connect", OneRow), patch.dict(os.environ, {FLAG: "0"}):
            response = main.predict(row["complex_id"], row["area_group"], row["month"])
            served = inference.forecast(main.app.state.model, row)
        self.assertEqual(set(response) - set(served), {"calculated_at", "model_version", "explanation"})
        self.assertIsNone(response["explanation"])      # No baseline file for this model.
        # With a baseline row the route adds the explanation of every served horizon (X4).
        model = main.app.state.model
        main.app.state.explain_baseline = inference.feature_table(model, [row]).to_numpy(float)[0] * 0.9
        with patch.object(main, "connect", OneRow), patch.dict(os.environ, {FLAG: "0"}):
            explained = main.predict(row["complex_id"], row["area_group"], row["month"])["explanation"]
        main.app.state.explain_baseline = None
        self.assertEqual([item["months"] for item in explained["horizons"]],
                         [item["months"] for item in served["forecasts"]])
        for item, forecast in zip(explained["horizons"], served["forecasts"], strict=True):
            self.assertAlmostEqual(item["return_percent"], forecast["return_percent"], places=9)
            self.assertTrue(item["sentences"][-1].startswith("그래서 예상 변화율은"))
        self.assertEqual(response["model_version"], "joint_curve_allhistory@2026-11")
        self.assertEqual({key: response[key] for key in served}, served)
        self.assertTrue(all(math.isfinite(item["price_manwon"]) for item in response["forecasts"]))

    def test_a_month_inside_the_training_period_is_not_recalculated(self):
        import main
        from fastapi import HTTPException

        row, = gwangjin_rows(0)
        inference.model_fingerprint.cache_clear()
        main.app.state.model = inference.load_model()
        cutoff = inference.model_fingerprint()["cutoff"]
        before = str(pd.Period(cutoff, freq="M") - 1)

        class Untouched:
            def __enter__(self):
                raise AssertionError("The database is not read for a refused month")

            def __exit__(self, *args):
                return False

        with patch.object(main, "connect", Untouched):
            with self.assertRaises(HTTPException) as refused:
                main.predict(row["complex_id"], row["area_group"], before)
        self.assertEqual((refused.exception.status_code, refused.exception.detail),
                         (404, "이 달은 현재 예측 모델의 학습 기간 안이라 과거 예측을 다시 계산하지 않습니다."))


if __name__ == "__main__":
    unittest.main()
