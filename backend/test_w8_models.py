"""W8 algorithm comparison tools: joint_curve engines (B9), the lstm recipe (B10) and the averaging ensemble (B11)."""
from contextlib import redirect_stderr
from importlib import util
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import joblib
import numpy as np
import pandas as pd

from test_forecast_performance import installed, real_psycopg

AVAILABLE = installed("sklearn", "pyarrow") and real_psycopg()
TORCH = util.find_spec("torch") is not None
FOLDS = "F2023,F2025"
ROOT = Path(__file__).resolve().parent


def synthetic(n=900, seed=0):
    """Rows over 2016-2024 with two features and 3/6/12-month labels driven by them."""
    rng = np.random.default_rng(seed)
    months = pd.period_range("2016-01", "2024-06", freq="M")
    month = months[rng.integers(0, len(months), n)]
    table = pd.DataFrame({"complex_id": rng.integers(0, 50, n), "area_group": 1,
                          "month": month.astype(str), "a": rng.normal(size=n), "b": rng.normal(size=n)})
    table.loc[rng.random(n) < 0.05, "b"] = np.nan
    slope = 0.01 * np.nan_to_num(table.b.to_numpy()) + 0.02 * table.a.to_numpy()
    y = np.column_stack([slope * h / 12 + rng.normal(0, 0.005, n) for h in (3, 6, 12)])
    available = month.asi8[:, None] + np.array([3, 6, 12]) + 2
    return table, y, available


class Constant:
    """A fitted stand-in member (module level, so joblib can store it)."""
    input_kind = "tabular"

    def __init__(self, features, value):
        self.features, self.value = list(features), value

    def predict(self, table, months=(3, 6, 12)):
        assert list(table.columns) == self.features
        return np.full((len(table), len(months)), self.value)


def member_artifact(features, value, requires=None, cutoff="2023-04", sha="p"):
    from model_contract import installed_version

    return {"format": 2, "model": Constant(features, value), "model_version": "c", "recipe": "joint_curve",
            "spec": {"v": value}, "features": list(features), "input_kind": "tabular", "sequence": None,
            "horizons": [3, 6, 12], "scope": ["11215", "11680"], "cutoff": cutoff, "panel": {"sha256": sha},
            "requires": requires or {"numpy": installed_version("numpy")}, "training": {"rows": 1}}


class EngineTests(unittest.TestCase):
    def test_the_default_engine_is_the_production_head_and_unknown_engines_are_refused(self):
        from sklearn.ensemble import HistGradientBoostingRegressor

        from joint_model import make_head
        from models.joint_curve import JointCurveRecipe

        head = make_head({})
        self.assertIsInstance(head, HistGradientBoostingRegressor)
        self.assertEqual((head.max_iter, head.max_leaf_nodes, head.random_state), (150, 7, 42))
        self.assertEqual(JointCurveRecipe({}, ["a"]).packages, JointCurveRecipe.packages)
        with self.assertRaisesRegex(ValueError, "Unknown engine"):
            JointCurveRecipe({"engine": "forest"}, ["a"])

    def test_a_boosting_engine_is_a_required_package_of_the_artifact(self):
        from models.joint_curve import JointCurveRecipe

        for engine in ("lightgbm", "catboost", "xgboost"):
            with self.subTest(engine=engine):
                self.assertEqual(JointCurveRecipe({"engine": engine}, ["a"]).packages[-1], engine)

    def test_every_installed_engine_fits_and_predicts_the_curve(self):
        from models.joint_curve import JointCurveRecipe

        table, y, available = synthetic()
        for engine in ("hgb", "lightgbm", "catboost", "xgboost"):
            if engine != "hgb" and util.find_spec(engine) is None:
                continue
            with self.subTest(engine=engine):
                model = JointCurveRecipe({"engine": engine, "iterations": 40, "half_life": 48}, ["a", "b"])
                model.fit(table, y, available, pd.Period("2024-12", freq="M"))
                growth = model.predict(table.head(30))
                self.assertEqual(growth.shape, (30, 3))
                self.assertTrue(np.isfinite(growth).all())
                self.assertGreater(np.corrcoef(growth[:, 2], y[:30, 2])[0, 1], 0.5)


class EnsembleTests(unittest.TestCase):
    def test_the_prediction_is_the_weighted_mean_of_the_members_on_their_own_columns(self):
        from model_lab.ensemble import EnsembleModel

        model = EnsembleModel([Constant(["a", "b"], 0.1), Constant(["b", "c"], 0.4)], [3, 1])
        self.assertEqual(model.features, ["a", "b", "c"])
        table = pd.DataFrame({"a": [1.0, 2.0], "b": [0.0, 1.0], "c": [5.0, 6.0]})
        np.testing.assert_allclose(model.predict(table, (3, 6, 12)), np.full((2, 3), 0.175))

    def test_the_artifact_merges_requirements_and_refuses_mismatched_members(self):
        from model_lab.ensemble import build_artifact

        artifact = build_artifact([member_artifact(["a"], 0.1), member_artifact(["b"], 0.2)], ["X", "Y"], [1, 1])
        self.assertEqual((artifact["recipe"], artifact["features"], artifact["spec"]["members"]),
                         ("ensemble", ["a", "b"], ["X", "Y"]))
        for other, message in ((member_artifact(["b"], 0.2, cutoff="2025-04"), "cutoff"),
                               (member_artifact(["b"], 0.2, sha="q"), "panels"),
                               (member_artifact(["b"], 0.2, requires={"numpy": "0.0"}), "numpy")):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                build_artifact([member_artifact(["a"], 0.1), other], ["X", "Y"], [1, 1])

    def test_the_command_needs_two_different_members(self):
        from model_lab import ensemble

        for members in (["A"], ["A", "A"]):
            with self.subTest(members=members), self.assertRaises(SystemExit), redirect_stderr(StringIO()):
                ensemble.main(["--lab", "unused", "--name", "M", "--members", *members])


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class EnsembleRunTests(unittest.TestCase):
    def test_an_ensemble_of_two_experiments_is_compared_and_summarized(self):
        import lab_fixtures
        from model_lab.ensemble import run as ensemble
        from model_lab.experiment import run
        from model_lab.summarize import summarize

        panel = lab_fixtures.fold_panel_directory()
        with TemporaryDirectory() as directory:
            lab, log = Path(directory), []
            for name, overrides in (("E1", {}), ("E2", {"half_life": 24})):
                run(lab, name, "joint_curve", "core-time", [], [], overrides, FOLDS, panel_directory=panel,
                    log=log.append)
            report = ensemble(lab, "M", ["E1", "E2"], None, FOLDS, panel_directory=panel, log=log.append)
            self.assertIn("headline", report)
            artifact = joblib.load(lab / "candidates/M/ensemble-2023-04.joblib")
            self.assertEqual(artifact["spec"]["members"], ["E1", "E2"])
            one = joblib.load(lab / "candidates/E1/joint_curve-2023-04.joblib")["model"]
            two = joblib.load(lab / "candidates/E2/joint_curve-2023-04.joblib")["model"]
            from model_lab.panel import load_panel

            rows = load_panel(panel).frame.head(20)
            np.testing.assert_allclose(artifact["model"].predict(rows[artifact["features"]], (3, 6, 12)),
                                       (one.predict(rows[one.features]) + two.predict(rows[two.features])) / 2)
            self.assertEqual(summarize(lab, "M")[0]["experiment"], "M")
            ensemble(lab, "M", ["E1", "E2"], None, FOLDS, panel_directory=panel, log=log.append)   # Reused.
            with self.assertRaisesRegex(ValueError, "other members"):
                ensemble(lab, "M", ["E2", "E1"], None, FOLDS, panel_directory=panel, log=log.append)


@unittest.skipUnless(TORCH, "torch is required (requirements-model.txt or requirements-gpu.txt)")
class LSTMTests(unittest.TestCase):
    def test_it_learns_from_the_sequence_and_the_table_and_survives_joblib(self):
        from models.lstm import LSTMRecipe
        from sequence_inputs import SequenceBatch

        table, y, available = synthetic(n=1200)
        rng = np.random.default_rng(1)
        values = rng.normal(size=(len(table), 18, 2)).astype(np.float32)
        values[:, -1, 0] = table.a.to_numpy()
        values[rng.random(values.shape) < 0.1] = np.nan
        batch = SequenceBatch(values, rng.random((len(table), 18)) < 0.5, ["x", "z"])
        model = LSTMRecipe({"epochs": 15, "hidden": 16, "batch": 256, "device": "cpu"}, ["b"])
        model.fit(table, y, available, pd.Period("2024-12", freq="M"), sequence=batch)
        self.assertGreaterEqual(model.best_epoch_, 1)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "m.joblib"
            joblib.dump(model, path)
            loaded = joblib.load(path)
        growth = loaded.predict(table.head(200), (3, 6, 12), sequence=batch.take(slice(0, 200)))
        self.assertEqual(growth.shape, (200, 3))
        self.assertTrue(np.isfinite(growth).all())
        self.assertGreater(np.corrcoef(growth[:, 2], y[:200, 2])[0, 1], 0.3)
        with self.assertRaisesRegex(ValueError, "predicts"):
            loaded.predict(table.head(2), (3, 6), sequence=batch.take(slice(0, 2)))
        with self.assertRaisesRegex(ValueError, "Unknown lstm spec"):
            LSTMRecipe({"hiden": 3}, ["b"])


@unittest.skipUnless(TORCH, "torch is required (requirements-model.txt or requirements-gpu.txt)")
class LSTMInnerValidationTests(unittest.TestCase):
    """The early stopping split uses nothing the validation months or later targets could leak."""
    CUTOFF = pd.Period("2024-12", freq="M")

    def data(self, n=900):
        from sequence_inputs import SequenceBatch

        table, y, available = synthetic(n=n)
        rng = np.random.default_rng(3)
        values = rng.normal(size=(len(table), 18, 2)).astype(np.float32)
        values[rng.random(values.shape) < 0.1] = np.nan
        batch = SequenceBatch(values, rng.random((len(table), 18)) < 0.5, ["x", "z"])
        y = np.where(available <= self.CUTOFF.ordinal, y, np.nan)         # What is known at the cutoff.
        return table, y, available, batch

    def fit(self, table, y, available, batch, **spec):
        from models.lstm import LSTMRecipe

        model = LSTMRecipe({"epochs": 3, "hidden": 8, "batch": 256, "device": "cpu", **spec}, ["b"])
        return model.fit(table, y, available, self.CUTOFF, sequence=batch)

    def test_the_default_leaves_a_mature_validation_target_for_every_horizon(self):
        from models.lstm import DEFAULTS

        self.assertEqual(DEFAULTS["valid_months"], 16)
        self.assertEqual(json.loads((ROOT / "models/lstm.spec.json").read_text(encoding="utf-8"))["valid_months"], 16)
        table, y, available, batch = self.data()
        model = self.fit(table, y, available, batch)
        self.assertEqual(sorted(model.validation_rows_by_horizon_), ["12", "3", "6"])
        counts = model.validation_rows_by_horizon_
        self.assertTrue(all(count > 0 for count in counts.values()))
        self.assertLess(counts["12"], counts["3"])          # The 12-month targets mature last.

    def test_a_validation_without_a_mature_12_month_target_stops_the_fit(self):
        table, y, available, batch = self.data()
        with self.assertRaisesRegex(ValueError, "no mature validation target for the 12m horizon; raise valid_months"):
            self.fit(table, y, available, batch, valid_months=12)
        self.fit(table, y, available, batch, valid_months=16)

    def test_the_standardization_ignores_the_validation_rows(self):
        table, y, available, batch = self.data()
        first_valid = (self.CUTOFF - 16).ordinal
        inside = pd.PeriodIndex(table.month, freq="M").asi8 >= first_valid
        shifted = table.assign(b=np.where(inside, table.b + 100.0, table.b))
        moved = type(batch)(np.where(inside[:, None, None], batch.values + 50.0, batch.values), batch.mask,
                            batch.channels)
        plain, other = self.fit(table, y, available, batch), self.fit(shifted, y, available, moved)
        for name in ("seq_mean_", "seq_scale_", "tab_mean_", "tab_scale_"):
            np.testing.assert_array_equal(getattr(plain, name), getattr(other, name))
        self.assertTrue(np.isfinite(plain.tab_mean_).all() and abs(float(plain.tab_mean_[0])) < 1.0)

    def test_a_training_target_that_matures_after_the_first_validation_month_does_not_count(self):
        table, y, available, batch = self.data()
        first_valid = (self.CUTOFF - 16).ordinal
        months = pd.PeriodIndex(table.month, freq="M").asi8
        late = (months < first_valid)[:, None] & (available > first_valid) & np.isfinite(y)
        self.assertTrue(late.any())
        garbage = np.where(late, 5.0, y)
        plain, other = self.fit(table, y, available, batch), self.fit(table, garbage, available, batch)
        self.assertEqual(plain.validation_rows_by_horizon_, other.validation_rows_by_horizon_)
        for key, value in plain.weights_.items():
            np.testing.assert_array_equal(value, other.weights_[key])


if __name__ == "__main__":
    unittest.main()
