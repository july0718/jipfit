"""The experiment runner and its summary: spec building, reuse and refusal of trained candidates, district-level
and complex-level extra files together, and the summary table."""
import csv
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import joblib
import numpy as np
import pandas as pd

from feature_registry import BASE_SETS, FEATURE_GROUPS
from test_forecast_performance import installed, real_psycopg

AVAILABLE = installed("sklearn", "pyarrow") and real_psycopg()
FOLDS = "F2023,F2025"


class SpecTests(unittest.TestCase):
    def test_overrides_are_json_values_and_other_text_stays_text(self):
        from model_lab.experiment import parse_overrides

        self.assertEqual(parse_overrides(["half_life=36", "gap=4.5", "flag=true", "ids=[3, 6]", "mode=fast"]),
                         {"half_life": 36, "gap": 4.5, "flag": True, "ids": [3, 6], "mode": "fast"})
        with self.assertRaisesRegex(ValueError, "key=value"):
            parse_overrides(["half_life"])

    def test_features_are_the_base_the_groups_and_the_extra_names_without_repeats(self):
        from model_lab.experiment import experiment_features

        found = experiment_features("core-time", ["activity", "macro"], ["mood", "mortgage_rate"])
        self.assertEqual(found[:17], list(BASE_SETS["core-time"]))
        self.assertNotIn("time_index", found)
        self.assertEqual(found[17:], [*FEATURE_GROUPS["activity"], *FEATURE_GROUPS["macro"], "mood"])
        self.assertEqual(experiment_features("core", [], [])[-1], "district_apt_index_change_12m")

    def test_dropped_names_leave_the_list_and_unknown_ones_are_refused(self):
        from model_lab.experiment import experiment_features

        found = experiment_features("core-time", ["activity"], [], ["peer_n", "act_dong_trend6"])
        self.assertNotIn("peer_n", found)
        self.assertNotIn("act_dong_trend6", found)
        self.assertIn("act_seoul_count3", found)
        with self.assertRaises(ValueError):
            experiment_features("core-time", ["activity"], [], ["no_such_feature"])

    def test_the_spec_is_the_recipe_default_with_overrides_and_features(self):
        from model_lab.experiment import build_spec, default_spec

        spec = build_spec("joint_curve", "core-time", ["activity"], {"half_life": 36}, [])
        self.assertEqual({key: spec[key] for key in default_spec("joint_curve")},
                         {**default_spec("joint_curve"), "half_life": 36})
        self.assertEqual(len(spec["features"]), 17 + 12)

    def test_the_command_refuses_an_unknown_group_name_or_fold(self):
        from model_lab import experiment

        for arguments in (["--groups", "nothing"], ["--name", "../x"], ["--folds", "F1999"],
                          ["--spec-set", "oops"]):
            with self.subTest(arguments=arguments), self.assertRaises(SystemExit), \
                 redirect_stderr(StringIO()):
                experiment.main(["--lab", "unused", "--name", "E", *arguments] if "--name" not in arguments
                                else ["--lab", "unused", *arguments])


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class RunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import lab_fixtures

        cls.panel = lab_fixtures.fold_panel_directory()
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.lab = Path(cls.temp.name)
        cls.log = []
        cls.reports = {}
        cls.run_it("E1", base="core-time")      # Also trains the baseline.

    @classmethod
    def run_it(cls, name, groups=(), extra=(), overrides=None, base="core-time"):
        from model_lab.experiment import run

        cls.log.clear()
        report = run(cls.lab, name, "joint_curve", base, list(groups), list(extra), overrides or {}, FOLDS,
                     panel_directory=cls.panel, log=cls.log.append)
        cls.reports[name] = report
        return report

    def write_extras(self, directory):
        from model_lab.panel import load_panel

        frame = load_panel(self.panel).frame
        rng = np.random.default_rng(5)
        months = pd.period_range("2018-06", "2026-06", freq="M")
        district = pd.DataFrame([(code, str(month), f"{month}-01", rng.normal())
                                 for code in sorted(frame.district.unique()) for month in months],
                                columns=["district", "month", "available_at", "mood"])
        homes = frame[["complex_id", "area_group"]].drop_duplicates()
        complex_level = pd.DataFrame([(row.complex_id, row.area_group, str(month), f"{month}-01", rng.normal())
                                      for row in homes.itertuples() for month in months[::6]],
                                     columns=["complex_id", "area_group", "month", "available_at", "crowd"])
        paths = []
        for name, table, column in (("district", district, "mood"), ("complex", complex_level, "crowd")):
            path = Path(directory) / f"{name}.csv"
            table.to_csv(path, index=False)
            path.with_suffix(".features.json").write_text(json.dumps(
                {column: {"unit": "-", "asof": "release", "missing": "nan", "source": "synthetic"}}),
                encoding="utf-8")
            paths.append(path)
        return paths

    def test_the_baseline_and_the_candidate_are_trained_and_compared(self):
        for name in ("joint_curve", "E1"):
            self.assertEqual(sorted(path.name for path in (self.lab / "candidates" / name).glob("*.joblib")),
                             ["joint_curve-2023-04.joblib", "joint_curve-2025-04.joblib"])
        spec = json.loads((self.lab / "experiments/specs/E1.json").read_text(encoding="utf-8"))
        self.assertEqual(spec["features"], list(BASE_SETS["core-time"]))
        artifact = joblib.load(self.lab / "candidates/E1/joint_curve-2023-04.joblib")
        self.assertEqual(artifact["features"], spec["features"])
        report = self.reports["E1"]
        self.assertIn("headline", report)
        self.assertTrue((self.lab / "reports/E1/summary.csv").exists())
        with (self.lab / "experiments/ledger.csv").open(encoding="utf-8", newline="") as source:
            self.assertGreaterEqual(len(list(csv.DictReader(source))), 1)

    def test_a_trained_candidate_is_reused_when_the_spec_is_the_same_and_refused_when_it_differs(self):
        before = (self.lab / "candidates/E1/joint_curve-2023-04.joblib").stat().st_mtime_ns
        self.run_it("E1")
        self.assertTrue(any("건너뜁니다" in line for line in self.log))
        self.assertEqual((self.lab / "candidates/E1/joint_curve-2023-04.joblib").stat().st_mtime_ns, before)
        with self.assertRaisesRegex(ValueError, "different spec"):
            self.run_it("E1", overrides={"half_life": 36})
        with self.assertRaisesRegex(ValueError, "different spec"):
            self.run_it("E1", groups=["activity"])

    def test_a_candidate_that_opens_sparse_rows_is_also_compared_on_them(self):
        report = self.run_it("E_sparse", overrides={"eligibility": {"min_count12": 1}})
        self.assertEqual(sorted(report["sparse_verdict"]["horizons"]), ["3", "6"])
        self.assertTrue((self.lab / "reports/E_sparse/sparse.csv").exists())
        self.assertNotIn("sparse_verdict", self.reports["E1"])
        self.assertFalse((self.lab / "reports/E1/sparse.csv").exists())

    def test_district_and_complex_extra_files_are_joined_and_used_by_the_model(self):
        with TemporaryDirectory() as directory:
            paths = self.write_extras(directory)
            self.run_it("E2", extra=paths)
            spec = json.loads((self.lab / "experiments/specs/E2.json").read_text(encoding="utf-8"))
            self.assertEqual(spec["features"], [*BASE_SETS["core-time"], "mood", "crowd"])
            artifact = joblib.load(self.lab / "candidates/E2/joint_curve-2025-04.joblib")
            self.assertEqual(artifact["features"][-2:], ["mood", "crowd"])
            self.assertEqual(self.reports["E2"]["folds"], ["F2023", "F2025"])
            # Another file with the same name is another input: the candidate is not silently reused.
            changed = paths[0].with_name("district2.csv")
            changed.write_bytes(paths[0].read_bytes() + b"11110,2026-07,2026-07-01,0.5\n")
            changed.with_suffix(".features.json").write_bytes(paths[0].with_suffix(".features.json").read_bytes())
            with self.assertRaisesRegex(ValueError, "different spec or inputs"):
                self.run_it("E2", extra=[changed, paths[1]])

    def test_a_spec_override_is_recorded_and_every_comparison_adds_a_ledger_line(self):
        self.run_it("E3", overrides={"curvature_penalty": 0.5})
        spec = json.loads((self.lab / "experiments/specs/E3.json").read_text(encoding="utf-8"))
        self.assertEqual(spec["curvature_penalty"], 0.5)
        with (self.lab / "experiments/ledger.csv").open(encoding="utf-8", newline="") as source:
            self.assertGreaterEqual(len(list(csv.DictReader(source))), 2)

    def test_the_summary_has_a_line_per_experiment(self):
        from model_lab import summarize

        self.run_it("E1")
        output = StringIO()
        with redirect_stdout(output):
            table = summarize.main(["--lab", str(self.lab), "E1", "--detail"])
        self.assertEqual(table.experiment.tolist(), ["E1"])
        self.assertEqual(list(table.columns[:4]), ["experiment", "sel_d3", "sel_d6", "sel_d12"])
        self.assertTrue({"worst", "bias3", "reg_d12", "verdict"} <= set(table.columns))
        self.assertIn("F2025", output.getvalue())
        with self.assertRaisesRegex(ValueError, "expected one report"):
            summarize.summarize(self.lab, "E99")


class SummarizeTests(unittest.TestCase):
    def test_the_prefix_names_one_report_and_the_numbers_come_from_summary_csv(self):
        from model_lab import summarize

        rows = []
        for fold, base, cand in (("F2021", 10.0, 9.0), ("F2025", 5.0, 6.0), ("selection", 8.0, 7.0)):
            for model, mae, bias in (("baseline", base, 1.0), ("candidate", cand, -2.0), ("drift", 9.0, 0.0)):
                rows.append({"fold": fold, "horizon": 3, "model": model, "n": 10, "mae_pp": mae, "bias_pp": bias})
        with TemporaryDirectory() as directory:
            report = Path(directory) / "reports" / "E7_sample"
            report.mkdir(parents=True)
            pd.DataFrame(rows).to_csv(report / "summary.csv", index=False)
            (report / "report.json").write_text(json.dumps({"verdict": {"passed": False, "rules": {"a": True,
                                                                                                "b": False}}}),
                                                encoding="utf-8")
            line, wide = summarize.summarize(directory, "E7")
        self.assertEqual(line["experiment"], "E7_sample")
        self.assertAlmostEqual(line["sel_d3"], -1.0)
        self.assertEqual(line["worst"], "+1.00 (F2025 3m)")
        self.assertAlmostEqual(line["bias3"], 2.0)
        self.assertAlmostEqual(line["reg_d3"], 1.0)
        self.assertEqual(line["verdict"], "fail (fail: b)")
        self.assertEqual(len(wide), 3)

    def test_the_selection_is_pooled_by_rows_when_the_report_has_no_pooled_fold(self):
        from model_lab import summarize

        rows = []
        for fold, n, base, cand in (("F2021", 10, 10.0, 8.0), ("F2022", 30, 10.0, 12.0)):
            for model, mae in (("baseline", base), ("candidate", cand)):
                rows.append({"fold": fold, "horizon": 3, "model": model, "n": n, "mae_pp": mae, "bias_pp": 0.0})
        wide = summarize.fold_table(pd.DataFrame(rows))
        pooled = summarize.pooled_rows(wide)
        self.assertAlmostEqual(pooled.d_mae.iloc[0], (-2 * 10 + 2 * 30) / 40)

    def test_mid12_verdict_is_printed_as_a_one_line_note_when_present(self):
        from model_lab import summarize

        rows = [dict(fold=fold, horizon=12, model=model, n=10, mae_pp=8.0, bias_pp=0.0)
                for fold in ("F2021", "selection")
                for model in ("baseline", "candidate", "candidate_curve12", "candidate_direct12")]
        with TemporaryDirectory() as directory:
            report = Path(directory) / "reports" / "A_12_24"
            report.mkdir(parents=True)
            pd.DataFrame(rows).to_csv(report / "summary.csv", index=False)
            (report / "report.json").write_text(json.dumps({
                "verdict": {"passed": True, "rules": {"selection_combined": True}},
                "mid12_verdict": {"passed": False, "served": "curve",
                                  "combined": {"mae_pp_direct": 15.42, "mae_pp_curve": 15.17}},
            }), encoding="utf-8")
            out = StringIO()
            with redirect_stdout(out):
                summarize.main(["--lab", directory, "A_12_24"])
        self.assertIn("12개월 직접 vs 곡선: 불합격 (선정 합산 MAE 직접 15.42 / 곡선 15.17)", out.getvalue())


if __name__ == "__main__":
    unittest.main()
