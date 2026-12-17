"""W7 lab tools (plan-w7-mid24 §B3, §B5): a 24-month baseline made with --train-only, a mid_direct candidate
compared with it over all eight folds, and the conformal wrapper of that candidate."""
from contextlib import redirect_stderr
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from test_forecast_performance import installed, real_psycopg

AVAILABLE = installed("sklearn", "pyarrow") and real_psycopg()
EIGHT = ["F2018", "F2019", "F2020", "F2021", "F2022", "F2023", "F2024", "F2025"]


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class MidToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import lab_fixtures
        from model_lab.experiment import run

        cls.panel = lab_fixtures.mid_fold_panel_directory()
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.lab = Path(cls.temp.name)
        cls.log = []
        common = dict(panel_directory=cls.panel, log=cls.log.append)
        cls.drift = run(cls.lab, "B_drift", "mid_direct", "core", [], [], {"mid_method": "drift"}, "all",
                        train_only=True, **common)
        cls.report = run(cls.lab, "M1", "mid_direct", "core", [], [], {}, "all", baseline="B_drift", **common)

    def test_train_only_makes_eight_fold_artifacts_and_no_report(self):
        self.assertIsNone(self.drift)
        self.assertEqual(len(list((self.lab / "candidates/B_drift").glob("*.joblib"))), 8)
        self.assertFalse((self.lab / "reports/B_drift").exists())
        self.assertFalse((self.lab / "candidates/joint_curve").exists())
        self.assertTrue(any("8개 회차" in line for line in self.log))

    def test_the_candidate_is_judged_on_eight_folds_against_the_named_baseline(self):
        self.assertEqual(self.report["folds"], EIGHT)
        self.assertIn("long_selection_combined", self.report["verdict"]["rules"])
        self.assertIn("24", self.report["verdict"]["combined"])
        self.assertNotIn("mid12_verdict", self.report)
        # B24_drift is the accepted 24-month baseline, and the long folds need no recorded baseline figures.
        self.assertFalse([text for text in self.report["blockers"] if "spec" in text or "기준 성능 기록" in text])
        self.assertEqual(set(self.report["baseline_reproduction"]["folds"]),
                         {"F2021", "F2022", "F2023", "F2024", "F2025"})
        self.assertTrue(self.report["baseline_reproduction"]["matches"])
        from model_lab.panel import file_sha256

        drift = {file_sha256(path) for path in (self.lab / "candidates/B_drift").glob("*.joblib")}
        self.assertEqual({item["sha256"] for item in self.report["baseline"].values()}, drift)

    def test_an_unknown_baseline_is_refused(self):
        from model_lab import experiment

        with self.assertRaisesRegex(ValueError, "--train-only"):
            experiment.run(self.lab, "M9", "mid_direct", "core", [], [], {}, "all", panel_directory=self.panel,
                           baseline="nothing", log=lambda *_: None)
        self.assertFalse((self.lab / "candidates/M9").exists())
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            experiment.main(["--lab", str(self.lab), "--name", "M9", "--recipe", "mid_direct",
                             "--baseline", "nothing", "--panel", str(self.panel)])

    def test_chosen_folds_short_of_eight_only_warn(self):
        from model_lab.experiment import recipe_folds

        log = []
        self.assertEqual([fold.name for fold in recipe_folds("mid_direct", "F2023", log.append)], ["F2023"])
        self.assertTrue(any("경고" in line for line in log))
        self.assertEqual(len(recipe_folds("joint_curve", "all", log.append)), 5)

    def test_conformal_wraps_the_candidate_on_eight_folds_against_the_named_baseline(self):
        from model_lab.conformal import run

        report = run(self.lab, "M1_conf", "M1", 50, self.panel, log=lambda *_: None, baseline="B_drift")
        self.assertEqual(report["folds"], EIGHT)
        coverage = pd.read_csv(self.lab / "reports/M1_conf/coverage_by_fold.csv")
        self.assertIn(24, set(coverage.horizon))
        record = json.loads((self.lab / "reports/M1_conf/conformal.json").read_text(encoding="utf-8"))
        self.assertEqual(record["folds"], EIGHT)
        self.assertTrue({"F2018", "F2019"} <= set(record["no_interval"]))
        spec = json.loads((self.lab / "experiments/specs/M1_conf.json").read_text(encoding="utf-8"))
        self.assertEqual(spec, {"recipe": "conformal", "base": "M1", "baseline": "B_drift"})
        with self.assertRaisesRegex(ValueError, "No baseline"):
            run(self.lab, "M1_conf2", "M1", 50, self.panel, log=lambda *_: None, baseline="nothing")
        self.check_served_intervals()

    # §B5: the service paths with a (3, 6, 12, 24) artifact.
    def last_fold(self, name="M1"):
        return sorted((self.lab / "candidates" / name).glob("*-2025-04.joblib"))[0]

    def served_rows(self, count=5):
        from model_lab.panel import load_panel

        frame = load_panel(self.panel).frame
        rows = frame[(frame.month == "2025-06") & frame.eligible].head(count)
        return [{**row, "representative_area": float(row["representative_area"])}
                for row in rows.to_dict("records")]

    def check_served_intervals(self):
        from inference import forecast_many
        from model_contract import load_artifact

        artifact = load_artifact(self.last_fold("M1_conf"))
        for result in forecast_many(artifact["model"], self.served_rows()):
            last = result["forecasts"][-1]
            self.assertEqual(last["months"], 24)
            self.assertLess(last["low_return_percent"], last["high_return_percent"])

    def test_the_api_answer_has_four_horizons_with_a_mid_24_month_cagr(self):
        from inference import forecast_many
        from model_contract import load_artifact

        artifact = load_artifact(self.last_fold())
        for result in forecast_many(artifact["model"], self.served_rows()):
            self.assertEqual([item["months"] for item in result["forecasts"]], [3, 6, 12, 24])
            last = result["forecasts"][-1]
            self.assertEqual(last["horizon_group"], "mid")
            self.assertIsNotNone(last["cagr_percent"])
            self.assertNotIn("low_return_percent", last)

    def test_golden_cases_recorded_with_the_artifact_check_out(self):
        from model_lab.check_golden import check_offline
        from model_lab.golden import answer
        from model_lab.panel import file_sha256

        path = self.last_fold()
        model = __import__("model_contract").load_artifact(path)["model"]
        row = self.served_rows(1)[0]
        growth, expected = answer(model, row, False)
        self.assertEqual(len(growth), 4)
        golden = self.lab / "golden.json"
        golden.write_text(json.dumps({
            "format": 1, "as_of": "2025-06", "indexed_reference": False,
            "artifact": {"sha256": file_sha256(path), "model_version": "x"},
            "cases": [{"kind": "normal", "complex_id": row["complex_id"], "area_group": row["area_group"],
                       "input": row, "growth": growth, "expected": expected},
                      {"kind": "unpredictable", "complex_id": "x", "area_group": 60}]},
            ensure_ascii=False, default=float), encoding="utf-8")
        self.assertTrue(check_offline(path, golden)["same_artifact"])

    def test_promotion_needs_the_eight_fold_report(self):
        from model_lab.promote_model import Refused, check_artifacts

        report = json.loads((self.lab / "reports/M1/report.json").read_text(encoding="utf-8"))
        short = self.lab / "short_report.json"
        short.write_text(json.dumps({**report, "folds": report["folds"][3:]}), encoding="utf-8")
        with self.assertRaisesRegex(Refused, "does not judge every fold"):
            check_artifacts(self.last_fold(), self.lab / "candidates/M1", short)
        passed = self.lab / "passed_report.json"
        passed.write_text(json.dumps({**report, "verdict": {**report["verdict"], "passed": True},
                                      "blockers": []}), encoding="utf-8")
        try:
            check_artifacts(self.last_fold(), self.lab / "candidates/M1", passed)
        except Refused as refused:      # The fixture covers every fold; only the panel scope may differ.
            self.assertNotIn("fold", str(refused))

    # §B4: the explanation adds up on every horizon.
    def test_the_explanation_adds_up_on_all_four_horizons(self):
        from contextlib import redirect_stdout

        import explain
        from model_lab import explain_baseline, explain_panel, train_candidate

        spec = self.lab / "calibrated.json"
        spec.write_text(json.dumps({"iterations": 20, "half_life": 48, "recent_short_calibration": .5}),
                        encoding="utf-8")
        model = self.lab / "mid_calibrated.joblib"
        baseline = self.lab / "mid_baseline.json"
        output = self.lab / "mid_contributions.csv"
        with redirect_stdout(StringIO()):
            train_candidate.main(["--panel", str(self.panel), "--recipe", "mid_direct", "--spec", str(spec),
                                  "--cutoff", "2025-06", "--output", str(model)])
            explain_baseline.main(["--model", str(model), "--panel", str(self.panel), "--output", str(baseline)])
            explain_panel.main(["--model", str(model), "--baseline", str(baseline), "--panel", str(self.panel),
                                "--months", "2025-06", "--output", str(output)])
        table = pd.read_csv(output)
        self.assertEqual(sorted(table.horizon.unique()), [3, 6, 12, 24])
        self.assertLessEqual(table.sum_error.abs().max(), explain.SUM_TOLERANCE)
        self.assertTrue(table.loc[table.horizon < 24, "correction"].ne(0).any())
        self.assertTrue(table.loc[table.horizon == 24, "correction"].eq(0).all())

    def test_plan_a_candidate_writes_mid12_verdict_and_12m_virtual_models_only(self):
        from model_lab.experiment import run

        lines = []
        report = run(self.lab, "A_12_24", "mid_direct", "core", [], [],
                     {"mid_horizons": [12, 24], "iterations": 15}, "all",
                     panel_directory=self.panel, baseline="B_drift", log=lines.append)
        self.assertIn("mid12_verdict", report)
        mid12 = report["mid12_verdict"]
        self.assertEqual(set(mid12), {"passed", "served", "rules", "combined", "folds"})
        self.assertEqual(mid12["served"], "curve")
        self.assertEqual([item["fold"] for item in mid12["folds"]], EIGHT)
        summary = pd.read_csv(self.lab / "reports/A_12_24/summary.csv")
        virtual = summary[summary.model.isin(["candidate_curve12", "candidate_direct12"])]
        self.assertEqual(set(virtual.horizon), {12})
        self.assertTrue(any("12개월 직접 vs 곡선:" in line for line in lines))


if __name__ == "__main__":
    unittest.main()
