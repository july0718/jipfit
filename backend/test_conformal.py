"""Walk-forward conformal intervals (plan-model-support 묶음 C): synthetic residuals and stub models only."""
from contextlib import redirect_stderr, redirect_stdout
import csv
import json
from io import StringIO
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import joblib
import numpy as np
import pandas as pd

import model_contract
from model_lab.conformal import (ConformalModel, build_artifact, embargo_counts, fold_offsets, known_residuals,
                                 no_interval_reason, pooled_offsets)
from model_lab.folds import SHORT_FOLDS
from test_forecast_performance import installed, real_psycopg

AVAILABLE = installed("sklearn", "pyarrow") and real_psycopg()
NAMES = ["F2021", "F2022", "F2023", "F2024", "F2025"]
HORIZONS = (3, 6, 12)
BACKEND = Path(__file__).resolve().parent


class Ramp:
    """A stand-in fitted model (module level, so joblib can store it): growth = count12 * months / 1000."""
    input_kind = "tabular"
    features = ["count12"]

    def predict(self, table, months=(3, 6, 12), sequence=None):
        return np.outer(table.count12.to_numpy(float), np.asarray(months, dtype=float)) / 1000


class Tampered(ConformalModel):
    """A wrapper that breaks the rule: its point prediction is not the base's."""

    def predict(self, table, months, sequence=None):
        return super().predict(table, months, sequence) + 1e-9


def residual_table(rows=420, seed=3):
    """Five folds x three horizons of residuals from a known distribution (mean moves with the fold); every fold's
    rows are spread over its six real test months (``rows`` per fold and horizon)."""
    rng = np.random.default_rng(seed)
    parts = []
    for k, fold in enumerate(SHORT_FOLDS):
        first = pd.Period(fold.first, freq="M")
        months = [str(first + i % 6) for i in range(rows)]
        for h in HORIZONS:
            parts.append(pd.DataFrame({"fold": fold.name, "horizon": h, "month": months,
                                       "residual": rng.normal(0.01 * (k + 1) * h, 0.02 * h, rows)}))
    return pd.concat(parts, ignore_index=True)


def is_known(table, cutoff):
    """A slow reference of the embargo rule, one Period at a time: month + h + 2 <= cutoff."""
    cutoff = pd.Period(cutoff, freq="M")
    return np.array([pd.Period(month, freq="M") + int(h) + 2 <= cutoff
                     for month, h in zip(table.month, table.horizon)], dtype=bool)


def before(table, position):
    """The rows of the folds before position ``position`` of SHORT_FOLDS."""
    return table.fold.isin(NAMES[:position])


def base_artifact(model=None, cutoff="2023-04"):
    model = model or Ramp()
    return {"format": 2, "model": model, "model_version": f"ramp@{cutoff}-20261201", "recipe": "ramp",
            "spec": {"k": 1}, "features": list(model.features), "input_kind": "tabular", "sequence": None,
            "scope": ["11215"], "cutoff": cutoff, "panel": {"asof": "2026-11", "sha256": "0" * 64},
            "requires": {"numpy": model_contract.installed_version("numpy")}, "training": {"rows": 1, "tasks": {}}}


class OffsetTests(unittest.TestCase):
    ROWS = 420     # Per fold and horizon: 70 on each of the six test months.

    def test_known_residuals_apply_the_training_maturity_rule(self):
        table = pd.DataFrame({"month": ["2021-11", "2021-12", "2021-04", "2021-04"], "horizon": [3, 3, 12, 12],
                              "residual": [1.0, 2.0, 3.0, 4.0]})
        # month + h + 2 <= cutoff: 2021-11 + 5 = 2022-04 is known at 2022-04, 2021-12 + 5 is not; 2021-04 + 14 = 2022-06.
        self.assertEqual(list(known_residuals(table, "2022-04").residual), [1.0])
        self.assertEqual(list(known_residuals(table, "2022-05").residual), [1.0, 2.0])      # 2021-12 + 5 = 2022-05
        self.assertEqual(list(known_residuals(table, "2022-06").residual), [1.0, 2.0, 3.0, 4.0])
        self.assertEqual(len(known_residuals(table.iloc[:0], "2022-06")), 0)
        # The rows keep their index and values (a view of the table, nothing recomputed).
        self.assertEqual(list(known_residuals(table, "2022-04").index), [0])

    def test_a_fold_interval_uses_only_the_known_residuals_of_earlier_folds(self):
        residuals = residual_table()
        found = fold_offsets(residuals, SHORT_FOLDS, HORIZONS, 50)
        for position, fold in enumerate(SHORT_FOLDS):
            if found[fold.name] is None:
                continue
            for horizon in HORIZONS:
                rows = residuals[before(residuals, position) & (residuals.horizon == horizon)]
                known = rows[is_known(rows, fold.cutoff)].residual
                low, high = np.quantile(known, [0.1, 0.9])
                item = found[fold.name][horizon]
                with self.subTest(fold=fold.name, horizon=horizon):
                    self.assertEqual((item["a"], item["b"], item["n"]), (low, high, len(known)))

    def test_on_the_real_schedule_only_the_last_three_folds_have_an_interval(self):
        residuals = residual_table()
        found = fold_offsets(residuals, SHORT_FOLDS, HORIZONS, 50)
        self.assertEqual([name for name in NAMES if found[name] is None], ["F2021", "F2022"])
        counts = embargo_counts(residuals, SHORT_FOLDS, HORIZONS)
        # F2021 has no earlier fold; F2022 has F2021's rows but none of the 12-month ones is known at 2022-04.
        self.assertEqual(no_interval_reason(counts["F2021"], 50), "앞선 회차 없음")
        self.assertEqual(counts["F2022"][12], {"available": self.ROWS, "embargoed": self.ROWS, "used": 0})
        reason = no_interval_reason(counts["F2022"], 50)
        self.assertIn("12개월 잔차 0행 < 50", reason)
        self.assertNotIn("3개월", reason)             # F2022 has enough known 3- and 6-month rows.
        self.assertEqual(counts["F2022"][3]["used"], self.ROWS)
        self.assertEqual(counts["F2022"][6]["used"], self.ROWS * 5 // 6)      # 2021-04..08: five of six months.
        for name in ("F2023", "F2024", "F2025"):
            self.assertIsNone(no_interval_reason(counts[name], 50))
            self.assertEqual(sorted(found[name]), list(HORIZONS))

    def test_one_short_horizon_removes_the_whole_fold_interval(self):
        # F2022 could give 3- and 6-month offsets, but compare_models needs every horizon of a fold.
        found = fold_offsets(residual_table(), SHORT_FOLDS, HORIZONS, 50)
        self.assertIsNone(found["F2022"])

    def test_the_twelve_month_sample_of_f2023_is_f2021_alone(self):
        residuals = residual_table()
        found = fold_offsets(residuals, SHORT_FOLDS, HORIZONS, 50)
        counts = embargo_counts(residuals, SHORT_FOLDS, HORIZONS)
        f2021 = residuals[(residuals.fold == "F2021") & (residuals.horizon == 12)].residual
        self.assertEqual(found["F2023"][12]["n"], len(f2021))
        self.assertEqual(found["F2023"][12]["a"], np.quantile(f2021, 0.1))
        self.assertEqual(counts["F2023"][12], {"available": 2 * self.ROWS, "embargoed": self.ROWS, "used": self.ROWS})
        # F2022's 12-month rows are all blocked: changing them leaves F2023 as it is.
        changed = residuals.copy()
        changed.loc[(changed.fold == "F2022") & (changed.horizon == 12), "residual"] += 9.0
        self.assertEqual(fold_offsets(changed, SHORT_FOLDS, HORIZONS, 50)["F2023"], found["F2023"])

    def test_rows_not_yet_known_at_a_folds_cutoff_do_not_change_its_interval_but_known_rows_do(self):
        residuals = residual_table()
        found = fold_offsets(residuals, SHORT_FOLDS, HORIZONS, 50)
        for position, fold in enumerate(SHORT_FOLDS):
            if found[fold.name] is None:
                continue
            earlier = before(residuals, position)
            known = is_known(residuals, fold.cutoff)
            with self.subTest(fold=fold.name):
                blocked = residuals.copy()
                blocked.loc[earlier & ~known, "residual"] += 9.0
                self.assertTrue((earlier & ~known).any())
                self.assertEqual(fold_offsets(blocked, SHORT_FOLDS, HORIZONS, 50)[fold.name], found[fold.name])
                for horizon in HORIZONS:
                    moved = residuals.copy()
                    moved.loc[earlier & known & (residuals.horizon == horizon), "residual"] += 9.0
                    again = fold_offsets(moved, SHORT_FOLDS, HORIZONS, 50)[fold.name]
                    self.assertNotEqual(again[horizon], found[fold.name][horizon])
                    for other in set(HORIZONS) - {horizon}:
                        self.assertEqual(again[other], found[fold.name][other])

    def test_changing_a_folds_own_or_later_residuals_does_not_change_its_interval(self):
        residuals = residual_table()
        found = fold_offsets(residuals, SHORT_FOLDS, HORIZONS, 50)
        for position in range(len(NAMES)):
            with self.subTest(fold=NAMES[position]):
                changed = residuals.copy()
                changed.loc[changed.fold.isin(NAMES[position:]), "residual"] += 9.0
                again = fold_offsets(changed, SHORT_FOLDS, HORIZONS, 50)
                for earlier in NAMES[:position + 1]:
                    self.assertEqual(again[earlier], found[earlier])

    def test_too_few_known_residuals_leave_a_fold_without_an_interval_instead_of_stopping(self):
        residuals = residual_table()
        # F2023's 12-month sample is exactly F2021's 420 rows: enough at 420, one short at 421.
        self.assertIsNotNone(fold_offsets(residuals, SHORT_FOLDS, HORIZONS, 420)["F2023"])
        short = fold_offsets(residuals, SHORT_FOLDS, HORIZONS, 421)
        self.assertIsNone(short["F2023"])
        self.assertIsNotNone(short["F2024"])
        counts = embargo_counts(residuals, SHORT_FOLDS, HORIZONS)
        self.assertEqual(no_interval_reason(counts["F2023"], 421), "학습 시점까지 알려진 12개월 잔차 420행 < 421")
        # The pooled step still refuses a horizon that is too thin (the --final path).
        with self.assertRaisesRegex(ValueError, "only 40 residuals for 3 months"):
            pooled_offsets(residual_table(rows=8), (3,), 50, "x")
        with self.assertRaisesRegex(ValueError, "only 0 residuals for 24 months"):
            pooled_offsets(residuals, (3, 24), 1, "x")

    def test_offsets_flag_the_ones_that_do_not_surround_zero(self):
        residuals = pd.DataFrame({"fold": "F2021", "horizon": 3, "residual": np.linspace(0.01, 0.05, 100)})
        item = pooled_offsets(residuals, (3,), 10, "x")[3]
        self.assertTrue(item["clipped"] and item["a"] > 0)
        centred = pd.DataFrame({"fold": "F2021", "horizon": 3, "residual": np.linspace(-0.05, 0.05, 100)})
        self.assertFalse(pooled_offsets(centred, (3,), 10, "x")[3]["clipped"])


class ModelTests(unittest.TestCase):
    TABLE = pd.DataFrame({"count12": [3.0, 8.0, 20.0, 5.0]})
    OFFSETS = {3: (-0.02, 0.03), 6: (-0.04, 0.05), 12: (-0.08, 0.09)}

    def test_the_point_prediction_is_exactly_the_bases(self):
        base = Ramp()
        wrapped = ConformalModel(base, self.OFFSETS)
        for months in (HORIZONS, (3,), (12, 6)):
            self.assertTrue(np.array_equal(wrapped.predict(self.TABLE, months=months),
                                           base.predict(self.TABLE, months=months)))
        self.assertEqual((wrapped.features, wrapped.input_kind, wrapped.horizons, wrapped.sequence),
                         (["count12"], "tabular", (3, 6, 12), None))

    def test_quantiles_are_shaped_ordered_and_offset_from_the_point_prediction(self):
        wrapped = ConformalModel(Ramp(), self.OFFSETS)
        found = wrapped.predict_quantiles(self.TABLE, months=HORIZONS)
        self.assertEqual(found.shape, (4, 3, 3))
        self.assertEqual(wrapped.quantiles, (0.1, 0.5, 0.9))
        growth = wrapped.predict(self.TABLE, months=HORIZONS)
        np.testing.assert_array_equal(found[:, :, 1], growth)
        for j, horizon in enumerate(HORIZONS):
            np.testing.assert_allclose(found[:, j, 0], growth[:, j] + self.OFFSETS[horizon][0])
            np.testing.assert_allclose(found[:, j, 2], growth[:, j] + self.OFFSETS[horizon][1])
        self.assertTrue(np.all(found[:, :, 0] <= found[:, :, 1]) and np.all(found[:, :, 1] <= found[:, :, 2]))
        self.assertEqual(wrapped.predict_quantiles(self.TABLE, months=(12,)).shape, (4, 1, 3))

    def test_offsets_that_do_not_surround_zero_still_give_ordered_quantiles(self):
        wrapped = ConformalModel(Ramp(), {3: (0.02, 0.04), 6: (-0.05, -0.01), 12: (-0.1, 0.1)})
        found = wrapped.predict_quantiles(self.TABLE, months=HORIZONS)
        self.assertTrue(np.all(found[:, :, 0] <= found[:, :, 1]) and np.all(found[:, :, 1] <= found[:, :, 2]))
        growth = wrapped.predict(self.TABLE, months=HORIZONS)
        np.testing.assert_allclose(found[:, 0, 0], growth[:, 0])            # Lower offset capped at 0.
        np.testing.assert_allclose(found[:, 0, 2], growth[:, 0] + 0.04)
        np.testing.assert_allclose(found[:, 1, 2], growth[:, 1])            # Upper offset floored at 0.

    def test_a_horizon_without_an_offset_is_refused(self):
        wrapped = ConformalModel(Ramp(), {3: (-0.01, 0.01), 6: (-0.01, 0.01)})
        with self.assertRaisesRegex(ValueError, r"No conformal offset for the horizon\(s\) \[12\]"):
            wrapped.predict_quantiles(self.TABLE, months=HORIZONS)

    def test_a_wrapper_without_intervals_has_no_quantiles(self):
        wrapped = ConformalModel(Ramp(), None)
        self.assertIsNone(wrapped.quantiles)
        self.assertIsNone(model_contract.artifact_quantiles(wrapped))
        self.assertTrue(np.array_equal(wrapped.predict(self.TABLE, months=HORIZONS),
                                       Ramp().predict(self.TABLE, months=HORIZONS)))
        with self.assertRaisesRegex(ValueError, "no interval offsets"):
            wrapped.predict_quantiles(self.TABLE, months=HORIZONS)


class ArtifactTests(unittest.TestCase):
    def test_the_artifact_survives_joblib_and_passes_the_contract(self):
        intervals = {h: {"a": a, "b": b, "n": 400, "clipped": False} for h, (a, b) in ModelTests.OFFSETS.items()}
        artifact = build_artifact(base_artifact(), {h: (v["a"], v["b"]) for h, v in intervals.items()}, "B", intervals)
        self.assertEqual((artifact["recipe"], artifact["quantiles"], artifact["cutoff"]), ("conformal", [0.1, 0.5, 0.9],
                                                                                          "2023-04"))
        self.assertEqual(artifact["requires"], base_artifact()["requires"])
        self.assertEqual(artifact["training"]["intervals"]["3"]["n"], 400)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "conformal-2023-04.joblib"
            joblib.dump(artifact, path)
            loaded = model_contract.load_artifact(path)
        model = loaded["model"]
        self.assertEqual(type(model).__module__, "model_lab.conformal")    # Loadable by the service.
        self.assertEqual(model_contract.artifact_quantiles(loaded), (0.1, 0.5, 0.9))
        self.assertEqual(model_contract.artifact_horizons(loaded), (3, 6, 12))
        self.assertEqual(model.predict_quantiles(pd.DataFrame({"count12": [5.0]}), months=HORIZONS).shape, (1, 3, 3))

    def test_the_first_fold_artifact_has_no_quantiles_but_is_valid(self):
        artifact = build_artifact(base_artifact(cutoff="2021-04"), None, "B")
        self.assertNotIn("quantiles", artifact)
        self.assertIsNone(artifact["training"]["intervals"])
        self.assertIsNone(model_contract.artifact_quantiles(artifact))
        model_contract.validate_artifact(artifact)

    def test_the_folds_of_one_run_are_one_model(self):
        # compare_models judges one model across folds: the spec must not hold per-fold offsets.
        first = build_artifact(base_artifact(cutoff="2021-04"), None, "B")
        later = build_artifact(base_artifact(cutoff="2022-04"), {3: (-0.1, 0.1), 6: (-0.1, 0.1), 12: (-0.1, 0.1)}, "B")
        for key in model_contract.SAME_MODEL_KEYS:
            self.assertEqual(first[key], later[key])

    def test_only_a_format_2_artifact_can_be_wrapped(self):
        with self.assertRaisesRegex(ValueError, "format 2"):
            build_artifact({"cutoff": "2021-04"}, None, "B")

    def test_horizon_sources_follow_the_base_artifact(self):
        base = {**base_artifact(), "horizons": [3, 6, 12, 24],
                "horizon_sources": {"3": "curve", "6": "curve", "12": "direct", "24": "direct"}}
        base["model"].horizons = (3, 6, 12, 24)
        wrapped = build_artifact(base, {3: (-0.1, 0.1), 6: (-0.1, 0.1), 12: (-0.1, 0.1), 24: (-0.2, 0.2)}, "B")
        self.assertEqual(wrapped["horizon_sources"], base["horizon_sources"])
        self.assertEqual(wrapped["model"].horizon_sources, base["horizon_sources"])


class SparseRamp(Ramp):
    """A W5 + mid base: 3/6/12/24 months, short horizons open from one trade, mid ones from three."""
    horizons = (3, 6, 12, 24)
    spec = {"eligibility": {"min_count12": 1, "mid_min_count12": 3}}


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class CombinedBaseTests(unittest.TestCase):
    """Contract-mid-horizons §3-2 and §7-2: a wrapped combined candidate keeps its sparse rows' short horizons,
    drops their mid ones, and no sparse row's mid residual enters an interval."""

    TABLE = pd.DataFrame({"count12": [1.0, 2.0, 3.0, 8.0]})

    def test_the_wrapper_keeps_the_base_eligibility_when_served(self):
        from inference import predict_panel, predict_quantiles_panel

        offsets = {3: (-0.01, 0.01), 6: (-0.02, 0.02), 12: (-0.03, 0.03), 24: (-0.05, 0.05)}
        base = {**base_artifact(SparseRamp()), "horizons": [3, 6, 12, 24],
                "eligibility": dict(SparseRamp.spec["eligibility"])}
        wrapped = build_artifact(base, offsets, "B")
        self.assertEqual(wrapped["eligibility"], base["eligibility"])
        growth = predict_panel(wrapped["model"], self.TABLE, require_finite=False)
        self.assertTrue(np.isfinite(growth[:, :2]).all())
        self.assertTrue(np.isnan(growth[:2, 2:]).all())
        self.assertTrue(np.isfinite(growth[2:, 2:]).all())
        np.testing.assert_array_equal(growth[2:], predict_panel(SparseRamp(), self.TABLE.iloc[2:]))
        quantiles = predict_quantiles_panel(wrapped["model"], self.TABLE)
        self.assertEqual(quantiles.shape, (4, 4, 3))
        self.assertTrue(np.isnan(quantiles[:2, 2:]).all())
        self.assertTrue(np.isfinite(quantiles[2:]).all())

    def test_mid12_comparison_reads_both_sources_through_the_wrapper(self):
        from model_lab.compare_models import CURVE12_MODEL, DIRECT12_MODEL, mid12_predictions_for

        class DualRamp(SparseRamp):
            mid_horizons = (12, 24)
            spec = {**SparseRamp.spec, "mid_horizons": [12, 24]}

            def predict_sources(self, table):
                return {"curve": self.predict(table), "direct": self.predict(table, self.mid_horizons) + 1}

        base = DualRamp()
        values = mid12_predictions_for(ConformalModel(base), self.TABLE, {})
        curve = base.predict(self.TABLE)[:, 2]
        np.testing.assert_array_equal(values[CURVE12_MODEL], curve)
        np.testing.assert_array_equal(values[DIRECT12_MODEL], curve + 1)

    def test_no_sparse_row_enters_the_residuals(self):
        import lab_fixtures
        from model_lab.conformal import fold_residuals
        from model_lab.folds import BY_NAME
        from model_lab.panel import load_panel, with_extra

        panel = load_panel(lab_fixtures.mid_fold_panel_directory())
        frame, extras = with_extra(panel, None)
        folds = [BY_NAME["F2021"], BY_NAME["F2022"]]
        artifacts = {fold.name: (None, {**base_artifact(SparseRamp(), fold.cutoff), "horizons": [3, 6, 12, 24]})
                     for fold in folds}
        residuals, tests = fold_residuals(frame, panel.sequences, extras, panel, folds, artifacts, (3, 6, 12, 24))
        keys = frame.assign(month=frame.month.astype(str)).set_index(["complex_id", "month"]).count12
        used = keys.loc[list(zip(residuals.complex_id, residuals.month))].to_numpy(float)
        self.assertGreater(len(residuals), 0)
        self.assertTrue((used >= 3).all())
        self.assertEqual(set(residuals.horizon), {3, 6, 12, 24})
        for _, _, answered in tests.values():
            self.assertTrue(answered.all())


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class PointCheckTests(unittest.TestCase):
    def test_a_changed_point_prediction_stops_the_tool(self):
        from model_lab.conformal import check_point_predictions
        from sequence_inputs import SequenceBatch

        rows = 250
        table = pd.DataFrame({"count12": np.arange(rows, dtype=float) % 17 + 3})
        sequences = SequenceBatch(np.zeros((rows, 2, 1), dtype=np.float32), np.ones((rows, 2), dtype=bool), ["c"])
        base = base_artifact()
        good = build_artifact(base, ModelTests.OFFSETS, "B")
        answered = np.ones(rows, dtype=bool)
        self.assertEqual(check_point_predictions(base, good, table, sequences, {}, answered), 100)
        self.assertEqual(check_point_predictions(base, good, table.head(30), sequences.take(slice(0, 30)), {},
                                                 answered[:30]), 30)
        bad = build_artifact(base, ModelTests.OFFSETS, "B")
        bad["model"] = Tampered(base["model"], ModelTests.OFFSETS)
        with self.assertRaisesRegex(ValueError, "changes the point predictions"):
            check_point_predictions(base, bad, table, sequences, {}, answered)
        with self.assertRaisesRegex(ValueError, "No row"):
            check_point_predictions(base, good, table, sequences, {}, np.zeros(rows, dtype=bool))

    def test_the_wrapped_artifact_goes_through_the_serving_quantile_adapter(self):
        from inference import run_model_quantiles

        wrapped = build_artifact(base_artifact(), ModelTests.OFFSETS, "B")["model"]
        table = pd.DataFrame({"count12": [3.0, 9.0]})
        self.assertEqual(run_model_quantiles(wrapped, table).shape, (2, 3, 3))
        self.assertIsNone(run_model_quantiles(build_artifact(base_artifact(), None, "B")["model"], table))


class CommandLineTests(unittest.TestCase):
    def main(self, *arguments):
        from model_lab import conformal

        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            conformal.main(list(arguments))

    def test_help_and_bad_arguments(self):
        with self.assertRaises(SystemExit) as stopped:
            self.main("--help")
        self.assertEqual(stopped.exception.code, 0)
        for arguments in (("--lab", "x", "--name", "W6"),                                   # --base missing
                          ("--lab", "x", "--name", "a b", "--base", "B"),                   # bad name
                          ("--lab", "x", "--name", "W6", "--base", "B", "--min-rows", "0"),
                          ("--lab", "x", "--name", "W6", "--base", "B", "--min-rows", "many")):
            with self.subTest(arguments=arguments), self.assertRaises(SystemExit) as stopped:
                self.main(*arguments)
            self.assertEqual(stopped.exception.code, 2)

    @unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
    def test_a_missing_base_or_report_is_an_argument_error(self):
        with TemporaryDirectory() as directory, self.assertRaises(SystemExit) as stopped:
            self.main("--lab", directory, "--name", "W6", "--base", "NOPE")
        self.assertEqual(stopped.exception.code, 2)
        with TemporaryDirectory() as directory, self.assertRaises(SystemExit) as stopped:
            self.main("--lab", directory, "--name", "W6", "--base", "NOPE", "--final")
        self.assertEqual(stopped.exception.code, 2)

    def test_the_module_runs_as_a_script(self):
        done = subprocess.run([sys.executable, "-m", "model_lab.conformal", "--help"], cwd=BACKEND,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("--min-rows", done.stdout)


def make_lab(directory, shift=0.01):
    """A lab folder whose base candidate (every fold, plus a service artifact) and baseline are stub models."""
    from model_lab.folds import FOLDS, Fold, SELECTION
    from test_compare_models import Shifted, stub_folds

    lab = Path(directory)
    stub_folds(lab / "candidates" / "joint_curve", "joint_curve", Shifted(0.0))
    stub_folds(lab / "candidates" / "BASE", "base", Shifted(shift))
    service = Fold("S", "2026-11", "2026-11", "2026-11", "2026-11", SELECTION)
    stub_folds(lab / "candidates", "BASE", Shifted(shift), folds=[service])      # The service file BASE-2026-11
    path = lab / "candidates" / "BASE-2026-11.joblib"
    joblib.dump({**joblib.load(path), "recipe": "base"}, path)       # Same model as the fold files.
    return lab, [fold.name for fold in FOLDS]


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class RunTests(unittest.TestCase):
    MIN_ROWS = 50

    @classmethod
    def setUpClass(cls):
        import lab_fixtures

        cls.panel = lab_fixtures.fold_panel_directory()

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lab, self.names = make_lab(temp.name)

    def run_tool(self, name="W6", **options):
        from model_lab.conformal import run

        log = []
        return run(self.lab, name, "BASE", self.MIN_ROWS, self.panel, log=log.append, **options), log

    def test_a_run_writes_residuals_wrappers_report_coverage_and_a_ledger_line(self):
        from model_lab.folds import FOLDS

        report, log = self.run_tool()
        reports = self.lab / "reports" / "W6"
        residuals = pd.read_parquet(reports / "residuals.parquet")
        self.assertEqual(list(residuals.columns), ["fold", "horizon", "complex_id", "area_group", "month",
                                                   "district", "y", "prediction", "residual"])
        self.assertEqual(sorted(residuals.fold.unique()), self.names)
        np.testing.assert_allclose(residuals.residual, residuals.y - residuals.prediction)
        np.testing.assert_allclose(residuals.prediction, 0.01)
        self.assertEqual(sorted(p.name for p in (self.lab / "candidates/W6").iterdir()),
                         [f"conformal-{fold.cutoff}.joblib" for fold in FOLDS])
        record = json.loads((reports / "conformal.json").read_text(encoding="utf-8"))
        self.assertEqual(record["judged_folds"], self.names[2:])
        self.assertIsNone(record["intervals"]["F2021"])
        self.assertIsNone(record["intervals"]["F2022"])
        self.assertEqual(record["point_check_rows"], {name: 100 for name in self.names})
        # Fold k's offsets come from the saved residuals of the folds before it that were known at its cutoff.
        for position in range(2, 5):
            fold = SHORT_FOLDS[position]
            for horizon in (3, 6, 12):
                rows = residuals[before(residuals, position) & (residuals.horizon == horizon)]
                known = rows[is_known(rows, fold.cutoff)].residual
                found = record["intervals"][fold.name][str(horizon)]
                self.assertAlmostEqual(found["a"], np.quantile(known, 0.1), places=12)
                self.assertEqual(found["n"], len(known))
                counts = record["embargo_rows"][fold.name][str(horizon)]
                self.assertEqual(counts, {"available": len(rows), "embargoed": len(rows) - len(known),
                                          "used": len(known)})
        # F2023's 12-month interval rests on F2021 alone; F2022's 12-month rows are all embargoed.
        f2021 = residuals[(residuals.fold == "F2021") & (residuals.horizon == 12)]
        self.assertEqual(record["intervals"]["F2023"]["12"]["n"], len(f2021))
        self.assertEqual(record["embargo_rows"]["F2022"]["12"]["used"], 0)
        self.assertEqual(record["no_interval"]["F2021"], "앞선 회차 없음")
        self.assertIn(f"12개월 잔차 0행 < {self.MIN_ROWS}", record["no_interval"]["F2022"])
        self.assertIn("month + h + 2 <= cutoff", record["embargo"])
        self.assertIn("F2021, F2022", record["note"])
        # The residual table itself is not cut by the embargo: every test row of every fold is there.
        self.assertTrue((residuals.groupby("fold").size() > 0).all())
        self.assertEqual({fold: sum(record["residuals"][fold].values()) for fold in self.names},
                         residuals.groupby("fold").size().to_dict())
        # The verdict report and the ledger line exist; F2021 and F2022 have no coverage, the others do.
        self.assertIn("verdict", report)
        summary = pd.read_csv(reports / "summary.csv", dtype={"fold": str}).set_index(["fold", "horizon", "model"])
        for fold in self.names[:2]:
            self.assertTrue(np.isnan(summary.loc[(fold, 3, "candidate"), "coverage_80_pct"]))
        for fold in self.names[2:]:
            self.assertTrue(np.isfinite(summary.loc[(fold, 3, "candidate"), "coverage_80_pct"]))
        coverage = pd.read_csv(reports / "coverage_by_fold.csv", dtype={"fold": str})
        self.assertEqual(list(coverage.columns), ["fold", "horizon", "n", "coverage_80_pct"])
        self.assertFalse({"F2021", "F2022"} & set(coverage.fold))
        self.assertIn("F2023-F2025", set(coverage.fold))
        with (self.lab / "experiments/ledger.csv").open(encoding="utf-8", newline="") as source:
            lines = list(csv.DictReader(source))
        self.assertEqual([(line["recipe"], line["folds"]) for line in lines], [("conformal", ";".join(self.names))])
        self.assertTrue(any("점 예측 100행 동일" in line for line in log))
        self.assertTrue(any(line.startswith("  F2022:") and "구간 없음(학습 시점까지 알려진" in line
                            and f"12개월 잔차 0행 < {self.MIN_ROWS}" in line for line in log))
        self.assertTrue(any("회차 F2023, F2024, F2025만 구간이 있습니다 (구간 없음: F2021, F2022)" in line
                            for line in log))

    def test_the_coverage_compare_measures_is_the_share_of_residuals_inside_the_offsets(self):
        self.run_tool()
        reports = self.lab / "reports" / "W6"
        residuals = pd.read_parquet(reports / "residuals.parquet")
        record = json.loads((reports / "conformal.json").read_text(encoding="utf-8"))
        summary = pd.read_csv(reports / "summary.csv", dtype={"fold": str}).set_index(["fold", "horizon", "model"])
        for fold in self.names[2:]:
            for horizon in (3, 6, 12):
                item = record["intervals"][fold][str(horizon)]
                own = residuals[(residuals.fold == fold) & (residuals.horizon == horizon)].residual
                inside = ((own >= min(item["a"], 0)) & (own <= max(item["b"], 0))).mean() * 100
                self.assertAlmostEqual(summary.loc[(fold, horizon, "candidate"), "coverage_80_pct"], inside, places=9)
        # Pooled over the folds that have an interval, weighted by rows.
        coverage = pd.read_csv(reports / "coverage_by_fold.csv", dtype={"fold": str})
        pooled = coverage[(coverage.fold == "F2023-F2025") & (coverage.horizon == 3)].iloc[0]
        parts = coverage[(coverage.fold.isin(self.names[2:])) & (coverage.horizon == 3)]
        self.assertAlmostEqual(pooled.coverage_80_pct, np.average(parts.coverage_80_pct, weights=parts.n))

    def test_a_biased_base_still_gives_ordered_quantiles_through_the_whole_comparison(self):
        # y - 0.5 is below zero everywhere, so the upper offsets are negative and get floored at zero.
        from shutil import rmtree

        rmtree(self.lab)
        self.lab, _ = make_lab(self.lab, shift=0.5)
        self.run_tool()
        record = json.loads((self.lab / "reports/W6/conformal.json").read_text(encoding="utf-8"))
        self.assertTrue(all(item["clipped"] for item in record["intervals"]["F2023"].values()))
        summary = pd.read_csv(self.lab / "reports/W6/summary.csv", dtype={"fold": str})
        self.assertTrue(summary[(summary.model == "candidate") & (summary.fold == "F2023")].coverage_80_pct.notna().all())

    def test_too_few_residuals_stop_before_anything_is_written(self):
        from model_lab.conformal import run

        with self.assertRaisesRegex(ValueError, r"Only 0 fold\(s\) can have an interval, 2 are needed"):
            run(self.lab, "W6", "BASE", 10 ** 9, self.panel, log=lambda *_: None)
        self.assertFalse((self.lab / "candidates/W6").exists())
        self.assertFalse((self.lab / "candidates/W6.partial").exists())
        self.assertFalse((self.lab / "reports/W6").exists())
        self.assertFalse((self.lab / "experiments/ledger.csv").exists())
        self.assertFalse((self.lab / "experiments/specs/W6.json").exists())

    def test_a_single_judgeable_fold_stops_before_anything_is_written(self):
        from model_lab.conformal import run

        # F2025's 12-month sample (F2021..F2023) is the only one that reaches this size; F2024's is one fold less.
        residuals = pd.read_parquet(self._residuals_of_a_run())
        rows = len(residuals[(residuals.fold == "F2021") & (residuals.horizon == 12)])
        in_f2024 = len(residuals[residuals.fold.isin(["F2021", "F2022"]) & (residuals.horizon == 12)])
        in_f2025 = len(residuals[residuals.fold.isin(["F2021", "F2022", "F2023"]) & (residuals.horizon == 12)])
        self.assertTrue(rows < in_f2024 < in_f2025)
        with self.assertRaisesRegex(ValueError, r"Only 1 fold\(s\) can have an interval.*F2024: 학습 시점까지 알려진"):
            run(self.lab, "W7", "BASE", in_f2024 + 1, self.panel, log=lambda *_: None)
        self.assertFalse((self.lab / "candidates/W7").exists())
        self.assertFalse((self.lab / "reports/W7").exists())

    def _residuals_of_a_run(self):
        self.run_tool("W5")
        return self.lab / "reports/W5/residuals.parquet"

    def test_a_name_is_used_once_and_the_base_must_exist(self):
        from model_lab.conformal import run

        self.run_tool()
        with self.assertRaisesRegex(ValueError, "choose a new --name"):
            self.run_tool()
        with self.assertRaisesRegex(ValueError, "No base candidate directory"):
            run(self.lab, "W7", "NOPE", self.MIN_ROWS, self.panel, log=lambda *_: None)

    def test_the_final_artifact_wraps_the_service_artifact_with_every_folds_residuals(self):
        from model_lab.conformal import run_final

        with self.assertRaisesRegex(ValueError, "run the tool without --final first"):
            run_final(self.lab, "W6", "OTHER", self.MIN_ROWS, self.panel, log=lambda *_: None)
        self.run_tool()
        output = run_final(self.lab, "W6", "BASE", self.MIN_ROWS, self.panel, log=lambda *_: None)
        self.assertEqual(output, self.lab / "candidates/W6-2026-11.joblib")
        artifact = model_contract.load_artifact(output)
        residuals = pd.read_parquet(self.lab / "reports/W6/residuals.parquet")
        self.assertEqual(artifact["cutoff"], "2026-11")
        for horizon in (3, 6, 12):
            own = residuals[residuals.horizon == horizon].residual
            found = artifact["training"]["intervals"][str(horizon)]
            self.assertEqual((found["n"], found["a"], found["b"]), (len(own), *np.quantile(own, [0.1, 0.9])))
        table = pd.DataFrame({"count12": [5.0, 9.0]})
        np.testing.assert_array_equal(artifact["model"].predict(table, months=HORIZONS),
                                      np.full((2, 3), 0.01))
        self.assertEqual(artifact["model"].predict_quantiles(table, months=HORIZONS).shape, (2, 3, 3))
        record = json.loads((self.lab / "reports/W6/conformal.json").read_text(encoding="utf-8"))
        self.assertEqual(record["final"]["file"], "W6-2026-11.joblib")
        self.assertEqual(record["judged_folds"], self.names[2:])        # The fold run's record is kept.
        # Promotion compares service and fold artifacts on these keys.
        fold = model_contract.load_artifact(self.lab / "candidates/W6/conformal-2025-04.joblib")
        for key in model_contract.SAME_MODEL_KEYS:
            self.assertEqual(artifact[key], fold[key])
        with self.assertRaisesRegex(ValueError, "already exists"):
            run_final(self.lab, "W6", "BASE", self.MIN_ROWS, self.panel, log=lambda *_: None)

    def test_the_final_interval_ignores_rows_that_are_known_only_after_the_service_cutoff(self):
        from model_lab.conformal import run_final

        self.run_tool()
        path = self.lab / "reports/W6/residuals.parquet"
        residuals = pd.read_parquet(path)
        # Move some 12-month rows to a month whose target is known after 2026-11 (2026-05 + 14 = 2027-07) and
        # give them an absurd residual. Every other row is known by the service cutoff.
        late = (residuals.fold == "F2025") & (residuals.horizon == 12) & (residuals.month == "2025-09")
        self.assertTrue(late.any())
        expected = residuals[~late & (residuals.horizon == 12)].residual
        residuals.loc[late, "month"] = "2026-05"
        residuals.loc[late, "residual"] = 99.0
        residuals.to_parquet(path, index=False)
        output = run_final(self.lab, "W6", "BASE", self.MIN_ROWS, self.panel, log=lambda *_: None)
        found = model_contract.load_artifact(output)["training"]["intervals"]
        self.assertEqual((found["12"]["n"], found["12"]["a"], found["12"]["b"]),
                         (len(expected), *np.quantile(expected, [0.1, 0.9])))
        self.assertLess(found["12"]["b"], 1.0)
        record = json.loads((self.lab / "reports/W6/conformal.json").read_text(encoding="utf-8"))
        self.assertEqual(record["final"]["embargoed"], {"3": 0, "6": 0, "12": int(late.sum())})
        self.assertEqual(record["final"]["service_cutoff"], "2026-11")
        # Too few known rows for a horizon still stops --final (every horizon needs an interval).
        output.unlink()
        with self.assertRaisesRegex(ValueError, "only .* residuals for 12 months"):
            run_final(self.lab, "W6", "BASE", len(expected) + 1, self.panel, log=lambda *_: None)
        self.assertFalse(output.exists())

    def test_the_final_step_needs_exactly_one_service_artifact(self):
        from model_lab.conformal import run_final

        self.run_tool()
        with self.assertRaisesRegex(ValueError, "exactly one service artifact"):
            run_final(self.lab, "W6", "OTHER", self.MIN_ROWS, self.panel, log=lambda *_: None)

    def test_summarize_shows_the_coverage_column_only_for_reports_that_have_it(self):
        from model_lab.summarize import summarize

        self.run_tool()
        row, _ = summarize(self.lab, "W6")
        self.assertTrue(0 <= row["cov80"] <= 100)
        plain = self.lab / "reports/PLAIN"
        plain.mkdir(parents=True)
        pd.DataFrame([dict(fold=fold, horizon=3, model=model, mae_pp=1.0, bias_pp=0.1, n=5)
                      for fold in ("F2021", "selection") for model in ("baseline", "candidate")]
                     ).to_csv(plain / "summary.csv", index=False)
        (plain / "report.json").write_text("{}", encoding="utf-8")
        self.assertNotIn("cov80", summarize(self.lab, "PLAIN")[0])

    def test_run_as_a_script_writes_artifacts_the_service_can_load(self):
        done = subprocess.run([sys.executable, "-m", "model_lab.conformal", "--lab", str(self.lab),
                               "--name", "W6", "--base", "BASE", "--panel", str(self.panel),
                               "--min-rows", str(self.MIN_ROWS)],
                              cwd=BACKEND, capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        loaded = joblib.load(self.lab / "candidates/W6/conformal-2024-04.joblib")     # Not __main__.ConformalModel.
        self.assertEqual(type(loaded["model"]).__module__, "model_lab.conformal")
        self.assertIn("판정", done.stdout)


if __name__ == "__main__":
    unittest.main()
