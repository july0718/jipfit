"""Candidate comparison: same rows for every model, stage cutoffs, the pass rule and the holdout ledger."""
from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import joblib
import numpy as np
import pandas as pd

from districts import DISTRICTS
import model_contract
from test_forecast_performance import installed, real_psycopg

AVAILABLE = installed("sklearn", "pyarrow") and real_psycopg()


class Shifted:
    """Growth = shift (per horizon) for every row; optionally NaN for every n-th row."""
    input_kind = "tabular"
    features = ["count12"]

    def __init__(self, shift=0.0, silent_every=None):
        self.shift, self.silent_every = shift, silent_every

    def predict(self, table, months=(3, 6, 12), sequence=None):
        growth = np.full((len(table), 3), self.shift)
        if self.silent_every:
            growth[::self.silent_every] = np.nan
        return growth


def frame(rows):
    """(district, month, count12, y3) rows; y6 and y12 repeat y3."""
    table = pd.DataFrame(rows, columns=["district", "month", "count12", "y3"])
    return table.assign(y6=table.y3, y12=table.y3)


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class ScoreTests(unittest.TestCase):
    ROWS = [("11215", "2025-04", 3, 0.10), ("11215", "2025-05", 6, -0.20), ("11680", "2025-04", 13, 0.05),
            ("11680", "2025-09", 5, np.nan), ("11680", "2026-09", 12, 0.30)]

    def test_only_rows_every_model_answers_and_whose_target_is_known_are_scored(self):
        from model_lab.compare_models import score

        base = np.zeros((5, 3))
        candidate = np.full((5, 3), 0.01)
        candidate[1] = np.nan
        tables, excluded = score(frame(self.ROWS), {"baseline": base, "candidate": candidate}, "holdout")
        summary = tables["summary"].set_index(["horizon", "model"])
        # Row 1 is unanswered, row 3 has no target, row 4 is not yet known for any horizon by 2026-11.
        self.assertEqual(set(summary.n), {2})
        self.assertEqual(excluded["3"], {"known": 3, "scored": 2, "unanswered": {"baseline": 0, "candidate": 1}})
        actual = 100 * np.expm1(np.array([0.10, 0.05]))
        for name, value in (("flat", 0.0), ("baseline", 0.0), ("candidate", 0.01)):
            error = 100 * np.expm1(value) - actual
            found = summary.loc[(3, name)]
            self.assertAlmostEqual(found.mae_pp, np.abs(error).mean())
            self.assertAlmostEqual(found.bias_pp, error.mean())
            self.assertAlmostEqual(found.rmse_pp, np.sqrt((error ** 2).mean()))
            self.assertEqual(found.direction_pct, 100.0 if value else 0.0)
        bins = tables["count12"]
        self.assertEqual(sorted(bins.count12_bin.unique()), ["13+", "3-5"])
        self.assertEqual(sorted(tables["district"].district.unique()), ["11215", "11680"])
        self.assertEqual(sorted(tables["month"].month.unique()), ["2025-04"])

    def test_the_stage_as_of_month_decides_which_targets_are_known(self):
        from model_lab.compare_models import score

        rows = [("11215", "2023-09", 3, 0.1), ("11215", "2024-02", 3, 0.1), ("11215", "2025-01", 3, 0.1)]
        tables, _ = score(frame(rows), {"baseline": np.zeros((3, 3))}, "tune")
        counts = tables["summary"].query("model == 'baseline'").set_index("horizon").n.to_dict()
        # 2025-01 + h + 2 > 2025-04 for every horizon.
        self.assertEqual(counts, {3: 2, 6: 2, 12: 2})

    def test_the_candidate_must_not_be_worse_in_any_horizon(self):
        from model_lab.compare_models import judge

        def tables(candidate_mae=(1, 1, 1), candidate_bias=(0.5, -0.5, 0.5), district=0.9):
            summary = [dict(horizon=h, model=m, mae_pp=mae, bias_pp=bias)
                       for i, h in enumerate((3, 6, 12))
                       for m, mae, bias in (("baseline", 1.0, -0.5), ("candidate", candidate_mae[i],
                                                                      candidate_bias[i]))]
            places = [dict(district="11215", horizon=3, model=m, mae_pp=v)
                      for m, v in (("baseline", 1.0), ("candidate", 1.0 + district))]
            return {"summary": pd.DataFrame(summary), "district": pd.DataFrame(places)}

        self.assertTrue(judge(tables())["passed"])          # Equal counts as not worse.
        self.assertFalse(judge(tables(candidate_mae=(1, 1.0001, 1)))["passed"])
        self.assertFalse(judge(tables(candidate_bias=(0.5, -0.5, -0.51)))["passed"])
        worse = judge(tables(district=1.2))
        self.assertTrue(worse["passed"])                    # Reported, not judged.
        self.assertEqual(worse["worse_districts"][0]["district"], "11215")
        self.assertEqual(judge(tables(district=0.9))["worse_districts"], [])


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class CompareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import lab_fixtures
        from model_lab import train_candidate

        cls.panel = lab_fixtures.panel_directory()
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.baseline = Path(cls.temp.name) / "joint_curve-2025-04.joblib"
        spec = Path(__file__).resolve().parent / "models/joint_curve.spec.json"
        with redirect_stdout(StringIO()):
            train_candidate.main(["--panel", str(cls.panel), "--recipe", "joint_curve", "--spec", str(spec),
                                  "--cutoff", "2025-04", "--output", str(cls.baseline)])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.ledger = self.directory / "ledger.csv"

    def artifact(self, name, model, cutoff="2025-04"):
        path = self.directory / f"{name}.joblib"
        joblib.dump({"format": 2, "model": model, "model_version": f"{name}@{cutoff}-20261201", "recipe": name,
                     "spec": {}, "features": model.features, "input_kind": "tabular", "sequence": None,
                     "scope": list(DISTRICTS), "cutoff": cutoff, "panel": {"asof": "2026-11", "sha256": "0" * 64},
                     "requires": {"numpy": model_contract.installed_version("numpy")},
                     "training": {"rows": 1, "tasks": {}}}, path)
        return path

    def compare(self, candidate, stage="holdout", name="report", baseline=None):
        from model_lab.compare_models import compare

        return compare(self.panel, stage, baseline or self.baseline, candidate, self.directory / name,
                       ledger=self.ledger)

    def test_the_export_recorded_the_baseline_and_it_is_reproduced(self):
        manifest = json.loads((self.panel / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual((manifest["baseline"]["recipe"], manifest["baseline"]["cutoff"]),
                         ("joint_curve", "2025-04"))
        self.assertEqual([m["horizon"] for m in manifest["baseline"]["metrics"]], [3, 6, 12])
        report = self.compare(self.baseline)
        self.assertTrue(report["verdict"]["passed"])        # A model is never worse than itself.
        self.assertTrue(report["baseline_reproduction"]["matches"])
        for item in report["baseline_reproduction"]["horizons"].values():
            self.assertLess(abs(item["difference_pp"]), 1e-9)
        self.assertEqual(report["warnings"], [])

    def test_a_holdout_run_writes_the_reports_and_a_ledger_line(self):
        candidate = self.artifact("far", Shifted(0.5))
        first = self.compare(candidate)
        second = self.compare(self.baseline, name="again")
        self.assertFalse(first["verdict"]["passed"])
        report = json.loads((self.directory / "report/report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["candidate"]["recipe"], "far")
        self.assertEqual(report["panel"]["sha256"],
                         json.loads((self.panel / "manifest.json").read_text())["files"]["panel.parquet"])
        self.assertEqual(sorted(p.name for p in (self.directory / "report").glob("*.csv")),
                         ["count12.csv", "district.csv", "month.csv", "summary.csv"])
        self.assertTrue(any("다른 패널" in warning for warning in report["warnings"]))
        with self.ledger.open(encoding="utf-8", newline="") as source:
            lines = list(csv.DictReader(source))
        self.assertEqual([(line["recipe"], line["result"]) for line in lines],
                         [("far", "fail"), ("joint_curve", "pass")])
        self.assertEqual(lines[0]["candidate_sha256"], first["candidate"]["sha256"])
        self.assertEqual(lines[1]["candidate_sha256"], second["candidate"]["sha256"])
        with self.assertRaisesRegex(ValueError, "already holds a report"):
            self.compare(candidate)

    def test_each_stage_needs_its_cutoff_and_tuning_gives_no_verdict(self):
        with self.assertRaisesRegex(ValueError, "stage tune needs 2023-09"):
            self.compare(self.baseline, stage="tune")
        old = self.artifact("old", Shifted(), cutoff="2023-09")
        with self.assertRaisesRegex(ValueError, "candidate cutoff is 2023-09"):
            self.compare(old)
        report = self.compare(old, stage="tune", baseline=old, name="tune")
        self.assertIsNone(report["verdict"])
        self.assertIsNone(report["baseline_reproduction"])
        self.assertFalse(self.ledger.exists())
        months = pd.read_csv(self.directory / "tune/month.csv")
        self.assertEqual((months.month.min(), months.month.max()), ("2023-09", "2024-02"))

    def test_rows_a_model_cannot_answer_are_dropped_for_all_and_reported(self):
        report = self.compare(self.artifact("silent", Shifted(silent_every=4)))
        counts = report["rows"]["3"]
        self.assertGreater(counts["unanswered"]["candidate"], 0)
        self.assertEqual(counts["scored"], counts["known"] - counts["unanswered"]["candidate"])
        self.assertTrue(any("제외" in warning for warning in report["warnings"]))
        # Reproduction still uses every row the baseline answers.
        self.assertTrue(report["baseline_reproduction"]["matches"])


if __name__ == "__main__":
    unittest.main()
