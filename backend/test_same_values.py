"""model_lab.same_values (contract-mid-horizons §8 (c)): the combined candidate's values against W5 and Plan A,
fold by fold, as arrays."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_forecast_performance import installed, real_psycopg

AVAILABLE = installed("sklearn", "pyarrow") and real_psycopg()
FOLDS = "F2021,F2025"
COMMON = {"iterations": 10, "half_life": 48}
OPEN = {"eligibility": {"min_count12": 1, "mid_min_count12": 3}}
CANDIDATES = {
    "W5": ("joint_curve", {**COMMON, **OPEN}),
    "W2": ("joint_curve", COMMON),
    "A": ("mid_direct", {**COMMON, "mid_horizons": [12, 24]}),
    "AS": ("mid_direct", {**COMMON, "mid_horizons": [12, 24], **OPEN}),
    "ASD": ("mid_direct", {**COMMON, "mid_horizons": [12, 24], "mid12_source": "direct", **OPEN}),
}


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class SameValuesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import lab_fixtures
        from model_lab.folds import artifact_name, select_folds
        from model_lab.panel import load_panel, with_extra
        from model_lab.train_candidate import build_artifact, save_artifact

        cls.panel_dir = lab_fixtures.mid_fold_panel_directory()
        panel = load_panel(cls.panel_dir)
        frame, extras = with_extra(panel, None)
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.lab = Path(cls.temp.name)
        for name, (recipe, spec) in CANDIDATES.items():
            for fold in select_folds(FOLDS):
                artifact = build_artifact(frame, panel.sequences, extras, panel.info, recipe, spec, fold.cutoff)
                save_artifact(artifact, cls.lab / "candidates" / name / artifact_name(recipe, fold))

    def run_tool(self, combined, short, mid, folds=FOLDS):
        from model_lab.same_values import run

        return run(self.lab, combined, short, mid, folds, self.panel_dir)

    def test_a_combined_candidate_equals_w5_and_plan_a(self):
        for combined, twelve in (("AS", "curve"), ("ASD", "direct")):
            with self.subTest(combined=combined):
                report = self.run_tool(combined, "W5", "A")
                self.assertTrue(report["passed"])
                self.assertEqual(sorted(report["folds"]), ["F2021", "F2025"])
                for fold in report["folds"].values():
                    self.assertGreater(fold["sparse_rows"], 0)
                    self.assertEqual(sorted(fold["horizons"], key=int), ["3", "6", "12", "24"])
                    item = fold["horizons"]["12"]
                    self.assertEqual((item["source"], item["reference"]),
                                     (twelve, "short" if twelve == "curve" else "mid"))
                    self.assertTrue(all(h["sparse_mid_is_nan"] and h["served_matches_source"]
                                        for h in fold["horizons"].values()))

    def test_another_short_model_is_caught(self):
        report = self.run_tool("AS", "W2", "A")
        self.assertFalse(report["passed"])
        bad = {h for fold in report["folds"].values() for h, item in fold["horizons"].items() if not item["ok"]}
        self.assertTrue({"3", "6"} <= bad)
        self.assertNotIn("24", bad)

    def test_a_missing_reference_fold_is_skipped_and_a_missing_combined_fold_is_refused(self):
        import shutil

        partial = self.lab / "candidates" / "W5_part"
        shutil.copytree(self.lab / "candidates" / "W5", partial)
        (partial / "joint_curve-2025-04.joblib").unlink()
        report = self.run_tool("AS", "W5_part", "A")
        self.assertTrue(report["passed"])
        self.assertIn("skipped", report["folds"]["F2025"]["horizons"]["3"])
        with self.assertRaisesRegex(ValueError, "has no artifact for F2018"):
            self.run_tool("AS", "W5", "A", folds="all")

    def test_an_incompatible_or_ambiguous_reference_is_not_a_missing_fold(self):
        import shutil

        with self.assertRaisesRegex(ValueError, "no direct 24-month"):
            self.run_tool("AS", "W5", "W5", folds="F2021")
        duplicate = self.lab / "candidates" / "duplicate"
        duplicate.mkdir()
        for name in ("one", "two"):
            shutil.copyfile(self.lab / "candidates/W5/joint_curve-2021-04.joblib",
                            duplicate / f"{name}-2021-04.joblib")
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.run_tool("AS", "duplicate", "A", folds="F2021")

    def test_the_command_writes_the_report_and_exits_1_on_a_difference(self):
        from model_lab.same_values import main

        output = self.lab / "same.json"
        with redirect_stdout(StringIO()) as printed:
            main(["--lab", str(self.lab), "--combined", "AS", "--short", "W5", "--mid", "A", "--folds", FOLDS,
                  "--panel", str(self.panel_dir), "--output", str(output)])
        self.assertIn("모두 같음", printed.getvalue())
        self.assertTrue(json.loads(output.read_text(encoding="utf-8"))["passed"])
        with self.assertRaises(SystemExit) as stopped, redirect_stdout(StringIO()):
            main(["--lab", str(self.lab), "--combined", "AS", "--short", "W2", "--mid", "A", "--folds", FOLDS,
                  "--panel", str(self.panel_dir), "--output", str(self.lab / "different.json")])
        self.assertEqual(stopped.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
