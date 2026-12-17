"""Training from the panel: parity with train_seoul.py, no future labels, extras and sequences."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import joblib
import numpy as np
import pandas as pd

from test_forecast_performance import installed, real_psycopg

ROOT = Path(__file__).resolve().parent
SPEC = ROOT / "models/joint_curve.spec.json"
AVAILABLE = installed("sklearn", "pyarrow") and real_psycopg()


class SpyRecipe:
    """Records what a recipe is given (module level, so joblib can store it)."""
    input_kind = "tabular"
    packages = ("numpy",)
    default_features = ("log_current", "district_apt_index_change_3m")

    def __init__(self, spec, features):
        self.spec, self.features = spec, features

    def fit(self, table, y, available, cutoff, sequence=None):
        self.seen = dict(table=table, y=y, available=available, cutoff=cutoff, sequence=sequence)
        return self

    def predict(self, table, months=(3, 6, 12), sequence=None):
        return np.zeros((len(table), 3))


class SequenceSpy(SpyRecipe):
    input_kind = "sequence"

    def predict(self, table, months=(3, 6, 12), sequence=None):
        return np.column_stack([np.nan_to_num(sequence.values[:, -1, 1]) * 0.001 * m for m in months])


def stored_without_the_training_data(model):
    del model.seen


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class ParityTests(unittest.TestCase):
    def test_the_panel_candidate_equals_train_seoul(self):
        import lab_fixtures
        from model_lab import train_candidate
        from model_lab.panel import load_panel
        from inference import predict_panel
        import train_seoul

        with TemporaryDirectory() as directory:
            seoul, candidate = Path(directory) / "seoul.joblib", Path(directory) / "candidate.joblib"
            with lab_fixtures.synthetic_source(), redirect_stdout(StringIO()), \
                 patch.object(train_seoul.psycopg, "connect", lambda **kw: lab_fixtures.BackfilledDatabase()), \
                 patch("sys.argv", ["train_seoul.py", "--cutoff", "2025-04", "--output", str(seoul)]):
                train_seoul.main()
            with redirect_stdout(StringIO()):
                train_candidate.main(["--panel", str(lab_fixtures.panel_directory()), "--recipe", "joint_curve",
                                      "--spec", str(SPEC), "--cutoff", "2025-04", "--output", str(candidate)])
            old, new = joblib.load(seoul)["model"], joblib.load(candidate)
        frame = load_panel(lab_fixtures.panel_directory()).frame
        expected = old.predict(frame)
        found = predict_panel(new["model"], frame)
        self.assertGreater(np.ptp(expected[:, 0]), 1e-4)     # The comparison is not of constants.
        np.testing.assert_allclose(found, expected, rtol=0, atol=1e-9)
        model = new["model"]
        self.assertEqual((model.training_rows_, model.training_tasks_), (old.training_rows_, old.training_tasks_))
        self.assertEqual((new["training"]["rows"], new["training"]["tasks"]),
                         (old.training_rows_, old.training_tasks_))
        self.assertEqual(new["features"][-2:], ["district_apt_index_change_3m", "district_apt_index_change_12m"])
        self.assertEqual((new["format"], new["recipe"], new["cutoff"], len(new["scope"])),
                         (2, "joint_curve", "2025-04", 25))
        self.assertEqual(new["model_version"], f"joint_curve@2025-04-{date.today():%Y%m%d}")
        self.assertEqual(set(new["requires"]), {"numpy", "scikit-learn", "joblib", "scipy"})
        self.assertEqual(new["panel"]["asof"], "2026-11")


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class BuildArtifactTests(unittest.TestCase):
    def setUp(self):
        import lab_fixtures
        from model_lab import train_candidate
        from model_lab.panel import load_panel
        from models.registry import RECIPES

        self.module = train_candidate
        self.panel = load_panel(lab_fixtures.panel_directory())
        patcher = patch.dict(RECIPES, {"spy": SpyRecipe, "spy_sequence": SequenceSpy})
        patcher.start()
        self.addCleanup(patcher.stop)

    def build(self, recipe="spy", spec=None, cutoff="2025-04", path=None):
        from model_lab.panel import with_extra

        frame, extras = with_extra(self.panel, path)
        info = {"asof": str(self.panel.asof), "sha256": self.panel.sha256}
        return self.module.build_artifact(frame, self.panel.sequences, extras, info, recipe, spec or {}, cutoff)

    def test_a_recipe_never_sees_a_label_from_the_future(self):
        artifact = self.build()
        seen = artifact["model"].seen
        cutoff = pd.Period("2025-04", freq="M")
        self.assertEqual(seen["cutoff"], cutoff)
        self.assertEqual(list(seen["table"].columns),
                         ["complex_id", "area_group", "month", "log_current", "district_apt_index_change_3m"])
        known = np.isfinite(seen["y"])
        self.assertTrue(known.any(axis=1).all())
        self.assertTrue((seen["available"][known] <= cutoff.ordinal).all())
        months = pd.PeriodIndex(seen["table"].month, freq="M")
        self.assertEqual(str(months.max()), "2024-11")
        self.assertIsNone(seen["sequence"])
        self.assertEqual(artifact["training"]["rows"], len(seen["table"]))

    def test_sparse_rows_are_not_trained_on(self):
        import lab_fixtures
        from model_lab.panel import load_panel

        self.panel = load_panel(lab_fixtures.fold_panel_directory())
        self.assertFalse(self.panel.frame.eligible.all())
        seen = self.build()["model"].seen["table"]
        frame = self.panel.frame.set_index(["complex_id", "area_group", "month"])
        keys = pd.MultiIndex.from_frame(seen[["complex_id", "area_group", "month"]])
        self.assertTrue(frame.loc[keys].eligible.all())
        known = frame[(frame.index.get_level_values("month") <= "2024-11") & frame.eligible]
        self.assertEqual(len(seen), len(known))

    def test_targets_and_unknown_columns_are_not_features(self):
        for features in (["y12"], ["representative_area"], ["no_such_column"]):
            with self.subTest(features=features), self.assertRaisesRegex(ValueError, "Not a feature"):
                self.build(spec={"features": features})
        with self.assertRaisesRegex(ValueError, "ends before the cutoff"):
            self.build(cutoff="2026-12")

    def extra_file(self, directory, missing):
        frame = self.panel.frame
        table = frame[["complex_id", "area_group", "month"]].assign(extra_value=np.arange(len(frame), dtype=float))
        table.loc[table.index % 2 == 0, "extra_value"] = np.nan
        path = Path(directory) / "extra.csv"
        table.to_csv(path, index=False)
        path.with_suffix(".features.json").write_text(json.dumps(
            {"extra_value": {"unit": "-", "asof": "window", "missing": missing, "source": "test"}}),
            encoding="utf-8")
        return path

    def test_extra_features_join_the_defaults_and_reject_rows_when_declared(self):
        with TemporaryDirectory() as directory:
            kept = self.build(path=self.extra_file(directory, "nan"))
            dropped = self.build(path=self.extra_file(directory, "reject_row"))
        self.assertEqual(kept["features"], [*SpyRecipe.default_features, "extra_value"])
        self.assertTrue(kept["model"].seen["table"].extra_value.isna().any())
        self.assertFalse(dropped["model"].seen["table"].extra_value.isna().any())
        self.assertLess(dropped["training"]["rows"], kept["training"]["rows"])

    def test_release_and_static_files_join_the_exported_panel(self):
        frame = self.panel.frame
        keys = frame[["complex_id", "area_group", "month"]]
        released = keys.assign(published_value=np.arange(len(frame), dtype=float),
                               available_at=pd.PeriodIndex(keys.month, freq="M").to_timestamp().strftime("%Y-%m-%d"))
        static = frame[["complex_id"]].drop_duplicates().assign(built_copy=2000.0)
        with TemporaryDirectory() as directory:
            for name, table, declared in (
                    ("released", released, {"published_value": {"asof": "release"}}),
                    ("static", static, {"built_copy": {"asof": "static", "attribute": "built_year"}})):
                path = Path(directory) / f"{name}.csv"
                table.to_csv(path, index=False, encoding="utf-8-sig")
                for entry in declared.values():
                    entry.update(unit="-", missing="nan", source="test")
                path.with_suffix(".features.json").write_text(json.dumps(declared), encoding="utf-8")
                seen = self.build(path=path)["model"].seen["table"]
                column = next(iter(declared))
                expected = keys.assign(value=table[column].to_numpy() if name == "released" else 2000.0)
                merged = seen.merge(expected, on=["complex_id", "area_group", "month"], validate="one_to_one")
                np.testing.assert_array_equal(merged[column], merged.value)

    def test_a_sequence_recipe_gets_its_rows_and_is_served_from_stored_sequences(self):
        from sequence_inputs import CHANNELS, to_records
        import inference

        artifact = self.build("spy_sequence")
        model = artifact["model"]
        seen = model.seen
        self.assertEqual(artifact["sequence"], {"months": 18, "channels": list(CHANNELS)})
        self.assertEqual(len(seen["sequence"]), len(seen["table"]))
        frame = self.panel.frame.set_index(["complex_id", "area_group", "month"])
        keys = pd.MultiIndex.from_frame(seen["table"][["complex_id", "area_group", "month"]])
        positions = frame.index.get_indexer(keys)
        np.testing.assert_array_equal(seen["sequence"].values, self.panel.sequences.values[positions])
        stored_without_the_training_data(model)
        row = self.panel.frame.iloc[0].to_dict()
        row["sequence"] = to_records(self.panel.sequences.take([0]))[0]
        growth = inference.predict_growth(model, [row])
        self.assertAlmostEqual(growth[0, 0], 0.003 * self.panel.sequences.values[0, -1, 1])

    def test_folds_write_one_artifact_per_cutoff(self):
        import lab_fixtures

        with TemporaryDirectory() as directory:
            output = Path(directory) / "candidates"
            spec = Path(directory) / "spec.json"
            spec.write_text("{}", encoding="utf-8")
            with redirect_stdout(StringIO()):
                self.module.main(["--panel", str(lab_fixtures.fold_panel_directory()), "--recipe", "spy",
                                  "--spec", str(spec), "--folds", "F2022,F2025", "--output", str(output)])
            self.assertEqual(sorted(p.name for p in output.iterdir()),
                             ["spy-2022-04.joblib", "spy-2025-04.joblib"])
            self.assertEqual(joblib.load(output / "spy-2022-04.joblib")["cutoff"], "2022-04")
            # One existing file refuses the whole run, before the panel is even read.
            (output / "joint_curve-2025-04.joblib").write_bytes(b"x")
            with redirect_stderr(StringIO()), patch.object(self.module, "load_panel") as loaded, \
                 self.assertRaises(SystemExit):
                self.module.main(["--panel", directory, "--recipe", "joint_curve", "--spec", str(SPEC),
                                  "--folds", "all", "--output", str(output)])
            loaded.assert_not_called()
            self.assertFalse((output / "joint_curve-2021-04.joblib").exists())
        for arguments in (["--cutoff", "2025-04", "--folds", "all"], [], ["--folds", "F1999"]):
            with self.subTest(arguments=arguments), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                self.module.main(["--panel", "x", "--recipe", "joint_curve", "--spec", str(SPEC),
                                  "--output", "y", *arguments])

    def test_the_command_never_overwrites_a_model(self):
        import inference

        with TemporaryDirectory() as directory:
            existing = Path(directory) / "there.joblib"
            existing.write_bytes(b"x")
            for output in (existing, inference.MODEL_PATH):
                with self.subTest(output=output), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                    self.module.main(["--panel", directory, "--recipe", "joint_curve", "--spec", str(SPEC),
                                      "--cutoff", "2025-04", "--output", str(output)])
            self.assertEqual(existing.read_bytes(), b"x")

    def test_the_spec_file_is_the_current_spec(self):
        from model_contract import CURRENT_JOINT_CURVE_SPEC

        self.assertEqual(json.loads(SPEC.read_text(encoding="utf-8")), CURRENT_JOINT_CURVE_SPEC)

    def test_mid_direct_records_horizon_sources_and_masks_sparse_rows_out_of_direct_tasks(self):
        import lab_fixtures
        from model_lab.panel import load_panel

        self.panel = load_panel(lab_fixtures.mid_fold_panel_directory())
        base_spec = {"iterations": 10, "half_life": 48, "mid_horizons": [12, 24], "mid12_source": "direct"}
        normal = self.build("mid_direct", spec=base_spec, cutoff="2021-04")
        self.assertEqual(normal["horizon_sources"],
                         {"3": "curve", "6": "curve", "12": "direct", "24": "direct"})
        self.assertEqual(set(normal["training"]["direct_tasks"]), {"12", "24"})

        opened = self.build("mid_direct", spec={
            **base_spec, "eligibility": {"min_count12": 1, "mid_min_count12": 3}
        }, cutoff="2021-04")
        # Curve 12m sees the sparse rows too, while direct 12m and 24m see only mid-eligible rows.
        self.assertGreater(opened["training"]["tasks"]["12"], normal["training"]["tasks"]["12"])
        self.assertEqual(opened["training"]["direct_tasks"], normal["training"]["direct_tasks"])
        self.assertEqual(opened["training"]["tasks"]["24"], normal["training"]["tasks"]["24"])

    def test_contract_8c_combined_direct_values_equal_and_sparse_mid_is_nan(self):
        """Contract §8 (c): min_count12=1 vs 3 give the same direct 12/24-month HGBs (same rows, same order), the
        combined short curve equals a W5 joint curve, and the served sparse rows' mid horizons are NaN."""
        import lab_fixtures
        from inference import feature_table, predict_panel
        from model_lab.panel import load_panel

        self.panel = load_panel(lab_fixtures.mid_fold_panel_directory())
        frame = self.panel.frame
        test = frame[frame.month.between("2021-04", "2021-09")].reset_index(drop=True)
        sparse = (test.count12 < 3).to_numpy()
        self.assertTrue(sparse.any() and (~sparse).any())
        common = {"iterations": 10, "half_life": 48}
        opening = {"eligibility": {"min_count12": 1, "mid_min_count12": 3}}
        for source in ("curve", "direct"):
            with self.subTest(mid12_source=source):
                spec = {**common, "mid_horizons": [12, 24], **({"mid12_source": "direct"} if source == "direct"
                                                                else {})}
                plan_a = self.build("mid_direct", spec=spec, cutoff="2021-04")
                combined = self.build("mid_direct", spec={**spec, **opening}, cutoff="2021-04")
                w5 = self.build("joint_curve", spec={**common, **opening}, cutoff="2021-04")
                table = feature_table(combined["model"], test)
                mine, theirs = combined["model"].predict_sources(table), plan_a["model"].predict_sources(table)
                self.assertTrue(np.array_equal(mine["direct"], theirs["direct"]))
                w5_raw = w5["model"].predict(table, months=[3, 6, 12])
                self.assertTrue(np.array_equal(mine["curve"], w5_raw))

                served = predict_panel(combined["model"], test, require_finite=False)
                self.assertTrue(np.isfinite(served[:, :2]).all())              # 3, 6 months: every row.
                self.assertTrue(np.isnan(served[sparse][:, 2:]).all())          # 12, 24 months: none sparse.
                self.assertTrue(np.isfinite(served[~sparse][:, 2:]).all())
                self.assertTrue(np.array_equal(served[:, :2], w5_raw[:, :2]))
                twelve = w5_raw[:, 2] if source == "curve" else theirs["direct"][:, 0]
                self.assertTrue(np.array_equal(served[~sparse, 2], twelve[~sparse]))
                self.assertTrue(np.array_equal(served[~sparse, 3], theirs["direct"][~sparse, 1]))
                self.assertEqual(combined["horizon_sources"]["12"], source)


if __name__ == "__main__":
    unittest.main()
