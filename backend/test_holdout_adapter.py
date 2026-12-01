"""The official holdout evaluation takes format 1 and format 2 (tabular, extra and sequence) models.

That a format 1 run keeps its recorded results is checked by test_forecast_performance.HoldoutEvaluationTests.
"""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import joblib
import numpy as np
import pandas as pd

from districts import DISTRICTS
import feature_registry
import model_contract
import sequence_inputs
from test_forecast_performance import (FlatBaseline, NoDatabase, csv_path, holdout_trades, installed,
                                       real_psycopg)


def growth(value, rows):
    return np.column_stack([value * h for h in (3, 6, 12)]) if np.ndim(value) else \
        np.full((rows, 3), 1.0) * [value * h for h in (3, 6, 12)]


class OldFormat:
    spec, features = {}, ["log_current"]

    def predict(self, table):
        return growth(table.log_current.to_numpy() * 0.001, len(table))


class Tabular:
    input_kind = "tabular"
    features = ["log_current"]

    def predict(self, table, months=(3, 6, 12), sequence=None):
        return growth(table.log_current.to_numpy() * 0.001, len(table))


class FromSequence:
    """The same figure, read from the sequence: the last window month's price relative to the current one."""
    input_kind = "sequence"
    features = ["log_current"]
    sequence = sequence_inputs.describe()

    def predict(self, table, months=(3, 6, 12), sequence=None):
        if len(sequence) != len(table):
            raise AssertionError("misaligned")
        return growth(sequence.values[:, -1, 0].astype(float), len(table))


class FromColumns:
    """Reads what FromSequence reads, from a column the provider computes."""
    input_kind = "tabular"
    features = ["last_rel_price"]

    def predict(self, table, months=(3, 6, 12), sequence=None):
        return growth(table.last_rel_price.to_numpy(), len(table))


def artifact(model, **changes):
    if not hasattr(model, "input_kind"):
        return {"model": model, "scope": list(DISTRICTS), "cutoff": "2025-04"}
    return {"format": 2, "model": model, "model_version": "stub@2025-04-20261201", "recipe": "stub", "spec": {},
            "features": model.features, "input_kind": model.input_kind,
            "sequence": getattr(model, "sequence", None), "scope": list(DISTRICTS), "cutoff": "2025-04",
            "panel": {"asof": "2026-11", "sha256": "0" * 64},
            "requires": {"numpy": model_contract.installed_version("numpy")},
            "training": {"rows": 1, "tasks": {}}, **changes}


@unittest.skipUnless(installed("sklearn") and real_psycopg(), "scikit-learn and psycopg are required")
class HoldoutAdapterTests(unittest.TestCase):
    def setUp(self):
        import evaluate_seoul_holdout

        self.module = evaluate_seoul_holdout
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.trained = []

    def run_model(self, name, content, providers=()):
        path = self.temp / f"{name}.joblib"
        joblib.dump(content, path)
        prefix = self.temp / name / "holdout"

        def train(*args):
            self.trained.append(args)
            return FlatBaseline()

        with patch.object(self.module.psycopg, "connect", lambda **kw: NoDatabase()), \
             patch.object(self.module, "read_trades", lambda db, code, district, cutoff:
                          holdout_trades(code, district, cutoff)), \
             patch.object(self.module, "train", train), \
             patch.object(self.module, "load_providers", lambda: list(providers)), \
             patch.object(self.module, "TRADE_START", pd.Period("2022-01", freq="M")), \
             patch("sys.argv", ["evaluate_seoul_holdout.py", "--model", str(path), "--output-prefix", str(prefix)]), \
             redirect_stdout(StringIO()):
            self.module.main()
        return pd.read_csv(csv_path(prefix, "summary")).query("model == 'seoul'").reset_index(drop=True)

    def test_format_2_is_scored_like_format_1(self):
        old = self.run_model("old", artifact(OldFormat()))
        new = self.run_model("new", artifact(Tabular()))
        pd.testing.assert_frame_equal(new, old)

    def test_the_comparison_model_always_uses_the_current_recipe(self):
        self.run_model("old", artifact(OldFormat()))
        name, _, cutoff, spec, features = self.trained[0]
        self.assertEqual((name, str(cutoff)), ("gwangjin_2025", "2025-04"))
        self.assertEqual(spec, model_contract.CURRENT_JOINT_CURVE_SPEC)
        self.assertEqual(features, list(model_contract.CURRENT_JOINT_CURVE_FEATURES))

    def test_sequence_and_provider_inputs_reach_the_model_row_by_row(self):
        from features import window_monthly

        definition = feature_registry.FeatureDef("last_rel_price", "log", "stub", kind="extra", missing="nan")

        def compute(db, keys, anchor):
            code = next(c for c, name in DISTRICTS.items() if name == keys.complex_id.iloc[0].split(" ")[1])
            _, monthly = window_monthly(holdout_trades(code, DISTRICTS[code], pd.Period("2026-11", freq="M")),
                                        anchor)
            prices = monthly.ppm.unstack(level=2)
            current = prices.iloc[:, -6:].median(axis=1)
            value = np.log(prices.iloc[:, -1]) - np.log(current)
            return value.rename("last_rel_price").reset_index()

        provider = SimpleNamespace(__name__="stub", FEATURES=[definition], compute=compute)
        columns = self.run_model("columns", artifact(FromColumns()), providers=[provider])
        sequence = self.run_model("sequence", artifact(FromSequence()))
        pd.testing.assert_frame_equal(sequence, columns, check_exact=False, rtol=1e-5)

    def test_refusals(self):
        with self.assertRaisesRegex(ValueError, "No operational provider for: last_rel_price"):
            self.run_model("columns", artifact(FromColumns()))
        with self.assertRaisesRegex(ValueError, "numpy needs 0.0.1"):
            self.run_model("versions", artifact(Tabular(), requires={"numpy": "0.0.1"}))


if __name__ == "__main__":
    unittest.main()
