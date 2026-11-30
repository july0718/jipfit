"""Candidate comparison over the evaluation folds: same rows for every model, fold cutoffs, the fixed verdict
rules, baseline reproduction and the ledger."""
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
from model_lab.folds import BY_NAME, FOLDS, SELECTION, Fold, select_folds
from test_forecast_performance import installed, real_psycopg

AVAILABLE = installed("sklearn", "pyarrow") and real_psycopg()
SPEC = Path(__file__).resolve().parent / "models/joint_curve.spec.json"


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


def stub_folds(directory, recipe, model, folds=FOLDS, **changes):
    """One stub artifact per fold in ``directory``."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for fold in folds:
        content = {"format": 2, "model": model, "model_version": f"{recipe}@{fold.cutoff}-20261201",
                   "recipe": recipe, "spec": {}, "features": model.features, "input_kind": "tabular",
                   "sequence": None, "scope": list(DISTRICTS), "cutoff": fold.cutoff,
                   "panel": {"asof": "2026-11", "sha256": "0" * 64},
                   "requires": {"numpy": model_contract.installed_version("numpy")},
                   "training": {"rows": 1, "tasks": {}}}
        joblib.dump({**content, **changes}, directory / f"{recipe}-{fold.cutoff}.joblib")
    return directory


class FoldTableTests(unittest.TestCase):
    def test_every_fold_follows_the_same_calendar(self):
        for fold in FOLDS:
            with self.subTest(fold=fold.name):
                cutoff = pd.Period(fold.cutoff, freq="M")
                self.assertEqual((fold.first, fold.last, fold.asof),
                                 (str(cutoff), str(cutoff + 5), str(cutoff + 19)))
                # The last 12-month target of the fold is known exactly at its as-of month.
                self.assertEqual(pd.Period(fold.last, freq="M") + 12 + 2, pd.Period(fold.asof, freq="M"))
        self.assertEqual([f.name for f in FOLDS if f.role == SELECTION], ["F2021", "F2022", "F2023", "F2024"])

    def test_folds_are_selected_by_role_or_name(self):
        self.assertEqual([f.name for f in select_folds("all")], [f.name for f in FOLDS])
        self.assertEqual([f.name for f in select_folds("regression")], ["F2025"])
        self.assertEqual([f.name for f in select_folds("F2025, F2022")], ["F2022", "F2025"])
        with self.assertRaisesRegex(ValueError, "Unknown fold F2017"):
            select_folds("F2017")

    @unittest.skipUnless(installed("sklearn") and real_psycopg(), "scikit-learn and psycopg are required")
    def test_the_regression_fold_is_the_official_holdout(self):
        import evaluate_seoul_holdout as official

        fold = BY_NAME["F2025"]
        self.assertEqual((fold.cutoff, fold.asof, fold.first, fold.last),
                         (str(official.CUTOFF), str(official.ASOF), str(official.TESTS[0]),
                          str(official.TESTS[-1])))


def frame(rows):
    """(district, month, count12, y3) rows; y6 and y12 repeat y3."""
    table = pd.DataFrame(rows, columns=["district", "month", "count12", "y3"])
    return table.assign(y6=table.y3, y12=table.y3, representative_area=50.0, log_current=7.0,
                        indexed_log_current=7.1, price_band=1 + table.index % 2, last_trade_band="0",
                        built_band="2010~")


def summary_tables(changes=(), district=0.9):
    """Metric tables where the candidate equals the baseline except for ``changes``:
    (fold, horizon, column, candidate value)."""
    rows = [dict(fold=fold, horizon=h, model=m, mae_pp=1.0, bias_pp=0.5 if m == "candidate" else -0.5)
            for fold in [*(f.name for f in FOLDS), "selection"] for h in (3, 6, 12)
            for m in ("baseline", "candidate")]
    table = pd.DataFrame(rows).set_index(["fold", "horizon", "model"])
    for fold, horizon, column, value in changes:
        table.loc[(fold, horizon, "candidate"), column] = value
    places = [dict(fold="selection", district="11215", horizon=3, model=m, mae_pp=v)
              for m, v in (("baseline", 1.0), ("candidate", 1.0 + district))]
    return {"summary": table.reset_index(), "district": pd.DataFrame(places)}


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class ScoreTests(unittest.TestCase):
    ROWS = [("11215", "2025-04", 3, 0.10), ("11215", "2025-05", 6, -0.20), ("11680", "2025-04", 13, 0.05),
            ("11680", "2025-09", 5, np.nan), ("11680", "2026-09", 12, 0.30)]

    def test_only_rows_every_model_answers_and_whose_target_is_known_are_scored(self):
        from model_lab.compare_models import metric_tables, score_rows

        base = np.zeros((5, 3))
        candidate = np.full((5, 3), 0.01)
        candidate[1] = np.nan
        rows, excluded = score_rows(frame(self.ROWS), {"baseline": base, "candidate": candidate}, BY_NAME["F2025"])
        tables = metric_tables(rows)
        summary = tables["summary"].set_index(["fold", "horizon", "model"])
        # Row 1 is unanswered, row 3 has no target, row 4 is not yet known for any horizon by 2026-11.
        self.assertEqual(set(summary.n), {2})
        self.assertEqual(excluded["3"], {"known": 3, "scored": 2, "unanswered": {"baseline": 0, "candidate": 1}})
        actual = 100 * np.expm1(np.array([0.10, 0.05]))
        for name, value in (("flat", 0.0), ("baseline", 0.0), ("candidate", 0.01)):
            error = 100 * np.expm1(value) - actual
            found = summary.loc[("F2025", 3, name)]
            self.assertAlmostEqual(found.mae_pp, np.abs(error).mean())
            self.assertAlmostEqual(found.bias_pp, error.mean())
            self.assertAlmostEqual(found.rmse_pp, np.sqrt((error ** 2).mean()))
            self.assertEqual(found.direction_pct, 100.0 if value else 0.0)
        self.assertEqual(sorted(tables["count12"].count12_bin.unique()), ["13+", "3-5"])
        self.assertEqual(sorted(tables["district"].district.unique()), ["11215", "11680"])
        # The regression fold is never pooled into the selection figures.
        self.assertEqual(set(tables["summary"].fold), {"F2025"})

    def test_the_fold_as_of_month_decides_which_targets_are_known(self):
        from model_lab.compare_models import score_rows

        fold = Fold("T", "2023-09", "2023-09", "2024-02", "2025-04", SELECTION)
        rows = [("11215", "2023-09", 3, 0.1), ("11215", "2024-02", 3, 0.1), ("11215", "2025-01", 3, 0.1)]
        found, excluded = score_rows(frame(rows), {"baseline": np.zeros((3, 3))}, fold)
        # 2025-01 + h + 2 > 2025-04 for every horizon.
        self.assertEqual({h: excluded[h]["scored"] for h in excluded}, {"3": 2, "6": 2, "12": 2})
        self.assertEqual(set(found.fold), {"T"})

    def test_breakdowns_add_up_to_the_summary_bias(self):
        from model_lab.compare_models import metric_tables, score_rows

        data = frame([("11215", "2025-04", 3, 0.1), ("11215", "2025-05", 6, -0.2), ("11680", "2025-04", 13, 0.3)])
        tables = metric_tables(score_rows(data, {"baseline": np.zeros((3, 3))}, BY_NAME["F2025"])[0])
        total = tables["summary"].set_index(["fold", "horizon", "model"]).bias_pp
        for name in ("district", "month", "count12", "price_band", "last_trade_band", "built_band"):
            with self.subTest(breakdown=name):
                parts = tables[name].groupby(["fold", "horizon", "model"])[["share", "bias_contribution_pp"]].sum()
                np.testing.assert_allclose(parts.share, 1.0)
                np.testing.assert_allclose(parts.bias_contribution_pp, total.loc[parts.index], atol=1e-12)
        self.assertNotIn("share", tables["summary"])

    def test_prices_are_decomposed_by_return_and_reference(self):
        from model_lab.compare_models import price_table, score_rows

        # Gangnam-gu keeps the original reference at 12 months, as the service does.
        data = frame([("11215", "2025-04", 3, 0.1), ("11680", "2025-04", 3, 0.1)])
        predictions = {"baseline": np.zeros((2, 3)), "candidate": np.full((2, 3), 0.1)}
        rows = score_rows(data, predictions, BY_NAME["F2025"])[0]
        table = price_table(rows).set_index(["fold", "horizon", "returns", "reference"])
        self.assertEqual(len(table), 3 * 2 * 2)
        realized = 50 * np.exp(7.0 + 0.1)

        def expected(growth, references):
            return np.mean([abs(50 * np.exp(reference + growth) - realized) for reference in references])

        for horizon, indexed in ((3, (7.1, 7.1)), (12, (7.1, 7.0))):
            for returns, growth in (("baseline", 0.0), ("candidate", 0.1)):
                for reference, values in (("original", (7.0, 7.0)), ("indexed", indexed)):
                    found = table.loc[("F2025", horizon, returns, reference)]
                    self.assertAlmostEqual(found.price_mae_manwon, expected(growth, values), places=8)
                    self.assertAlmostEqual(found.price_ape_pct, 100 * expected(growth, values) / realized,
                                           places=8)
        banded = price_table(rows, ("price_band",))
        self.assertEqual(sorted(banded.price_band.unique()), [1, 2])
        self.assertEqual(banded.n.sum(), table.n.sum())

    def test_selection_folds_are_pooled_by_row(self):
        from model_lab.compare_models import metric_tables, score_rows

        parts = []
        for name, months, value in (("F2021", ["2021-04"], 0.1), ("F2022", ["2022-04"] * 3, 0.0),
                                    ("F2025", ["2025-04"], 0.5)):
            data = frame([("11215", month, 3, value) for month in months])
            parts.append(score_rows(data, {"baseline": np.zeros((len(data), 3))}, BY_NAME[name])[0])
        summary = metric_tables(pd.concat(parts))["summary"].set_index(["fold", "horizon", "model"])
        pooled = summary.loc[("selection", 12, "baseline")]
        self.assertEqual(pooled.n, 4)
        self.assertAlmostEqual(pooled.mae_pp, 100 * np.expm1(0.1) / 4)

    def test_the_verdict_rules(self):
        from model_lab.compare_models import headline, judge

        def rules(*changes, **options):
            verdict = judge(summary_tables(changes, **options))
            self.assertEqual(verdict["passed"], all(verdict["rules"].values()))
            return [name for name, ok in verdict["rules"].items() if not ok]

        self.assertEqual(rules(), [])               # Equal counts as not worse.
        self.assertEqual(rules(("selection", 6, "mae_pp", 1.0001)), ["selection_combined"])
        self.assertEqual(rules(("selection", 12, "bias_pp", -0.51)), ["selection_combined"])
        self.assertEqual(rules(("F2022", 3, "mae_pp", 1.5)), [])
        self.assertEqual(rules(("F2022", 3, "mae_pp", 1.51)), ["selection_folds"])
        self.assertEqual(rules(("F2025", 12, "mae_pp", 1.51)), ["regression_fold"])
        # The regression fold gives no credit and its |Bias| is not judged.
        self.assertEqual(rules(("F2025", 12, "mae_pp", 0.1), ("F2025", 12, "bias_pp", 9.0)), [])
        worse = judge(summary_tables(district=1.2))
        self.assertTrue(worse["passed"])            # Reported, not judged.
        self.assertEqual(worse["worse_districts"][0]["district"], "11215")
        self.assertEqual(judge(summary_tables())["worse_districts"], [])
        self.assertEqual(headline(summary_tables([("selection", 12, "bias_pp", 0.25)])),
                         "12개월 |Bias| (선정 회차 합산): 기준 0.500%p → 후보 0.250%p (변화 -0.250%p)")


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class JsonRecordsTests(unittest.TestCase):
    def test_missing_metrics_become_null_so_the_report_is_valid_json(self):
        from model_lab.compare_models import json_records
        table = pd.DataFrame({"model": ["baseline", "candidate"], "mae_pp": [1.0, 2.0],
                              "coverage_80_pct": [np.nan, 80.0]})
        records = json_records(table)
        self.assertIsNone(records[0]["coverage_80_pct"])
        self.assertEqual(records[1]["coverage_80_pct"], 80.0)
        json.dumps(records, allow_nan=False)


class CompareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import lab_fixtures
        from model_lab import train_candidate

        cls.panel = lab_fixtures.fold_panel_directory()
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.baseline = Path(cls.temp.name) / "joint_curve"
        with redirect_stdout(StringIO()):
            train_candidate.main(["--panel", str(cls.panel), "--recipe", "joint_curve", "--spec", str(SPEC),
                                  "--folds", "all", "--output", str(cls.baseline)])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.ledger = self.directory / "ledger.csv"

    def compare(self, candidate, folds="all", name="report", baseline=None):
        from model_lab.compare_models import compare

        return compare(self.panel, folds, baseline or self.baseline, candidate, self.directory / name,
                       ledger=self.ledger)

    def ledger_rows(self):
        with self.ledger.open(encoding="utf-8", newline="") as source:
            return list(csv.DictReader(source))

    def test_the_export_recorded_every_fold_and_each_is_reproduced(self):
        manifest = json.loads((self.panel / "manifest.json").read_text(encoding="utf-8"))
        recorded = manifest["baseline"]["folds"]
        self.assertEqual(list(recorded), [fold.name for fold in FOLDS])
        for fold in FOLDS:
            self.assertEqual((recorded[fold.name]["cutoff"], [m["horizon"] for m in recorded[fold.name]["metrics"]]),
                             (fold.cutoff, [3, 6, 12]))
        self.assertEqual(sorted(p.name for p in self.baseline.iterdir()),
                         [f"joint_curve-{fold.cutoff}.joblib" for fold in FOLDS])
        report = self.compare(self.baseline)
        self.assertTrue(report["verdict"]["passed"])        # A model is never worse than itself.
        self.assertTrue(report["baseline_reproduction"]["matches"])
        self.assertEqual(list(report["baseline_reproduction"]["folds"]), [fold.name for fold in FOLDS])
        for horizons in report["baseline_reproduction"]["folds"].values():
            for item in horizons.values():
                self.assertLess(abs(item["difference_pp"]), 1e-9)
        self.assertEqual(report["warnings"], [])

    def test_a_run_writes_the_reports_and_a_ledger_line(self):
        candidate = stub_folds(self.directory / "far", "far", Shifted(0.5))
        first = self.compare(candidate)
        second = self.compare(self.baseline, name="again")
        self.assertFalse(first["verdict"]["passed"])
        text = (self.directory / "report/report.json").read_text(encoding="utf-8")
        report = json.loads(text)
        self.assertEqual(list(report)[0], "headline")
        self.assertIn("12개월 |Bias|", report["headline"])
        self.assertEqual([item["recipe"] for item in report["candidate"].values()], ["far"] * 5)
        self.assertEqual(report["panel"]["sha256"],
                         json.loads((self.panel / "manifest.json").read_text())["files"]["panel.parquet"])
        self.assertEqual(sorted(p.name for p in (self.directory / "report").glob("*.csv")),
                         ["built_band.csv", "count12.csv", "district.csv", "last_trade_band.csv", "month.csv",
                          "price.csv", "price_band.csv", "price_by_band.csv", "summary.csv"])
        summary = pd.read_csv(self.directory / "report/summary.csv")
        self.assertEqual(sorted(summary.fold.unique()), [*(f.name for f in FOLDS), "selection"])
        self.assertTrue(any("다른 패널" in warning for warning in report["warnings"]))
        lines = self.ledger_rows()
        every = ";".join(fold.name for fold in FOLDS)
        self.assertEqual([(line["recipe"], line["folds"], line["result"]) for line in lines],
                         [("far", every, "fail"), ("joint_curve", every, "pass")])
        self.assertEqual(lines[0]["candidate_sha256"], first["candidate_digest"])
        self.assertEqual(lines[1]["candidate_sha256"], second["candidate_digest"])
        self.assertNotEqual(first["candidate_digest"], second["candidate_digest"])
        with self.assertRaisesRegex(ValueError, "already holds a report"):
            self.compare(candidate)

    def test_sparse_rows_are_reported_apart_and_never_judged(self):
        from model_lab.panel import load_panel

        candidate = stub_folds(self.directory / "flat", "flat", Shifted(0.01, silent_every=5))
        plain = self.compare(candidate, name="plain")
        from model_lab.compare_models import compare

        report = compare(self.panel, "all", self.baseline, candidate, self.directory / "sparse",
                         ledger=self.ledger, include_sparse=True)
        self.assertEqual(report["metrics"], plain["metrics"])
        self.assertEqual(report["rows"], plain["rows"])
        self.assertEqual(report["verdict"], plain["verdict"])
        self.assertFalse((self.directory / "plain/sparse.csv").exists())
        table = pd.read_csv(self.directory / "sparse/sparse.csv").set_index(["fold", "horizon", "model"])
        frame = load_panel(self.panel).frame
        sparse = frame[~frame.eligible & frame.month.between("2023-04", "2023-09")]
        baseline = table.loc[("F2023", 12, "baseline")]
        self.assertEqual((baseline.predicted, baseline.with_target), (len(sparse), sparse.y12.notna().sum()))
        self.assertEqual(baseline.target_rate_pct, 100 * baseline.with_target / baseline.predicted)
        # The silent candidate predicts fewer rows; the rate's denominator is what it predicted.
        self.assertLess(table.loc[("F2023", 12, "candidate")].predicted, baseline.predicted)
        for column in ("mae_pp", "price_mae_manwon", "price_ape_pct"):
            self.assertGreater(baseline[column], 0)
        self.assertEqual(table.loc[("selection", 3, "baseline")].predicted,
                         sum(table.loc[(f"F{year}", 3, "baseline")].predicted for year in range(2021, 2025)))

    def test_part_of_the_folds_gives_no_verdict_but_is_recorded(self):
        report = self.compare(self.baseline, folds="selection", name="part")
        self.assertIsNone(report["verdict"])
        self.assertEqual(report["folds"], ["F2021", "F2022", "F2023", "F2024"])
        single = self.compare(self.baseline, folds="F2023", name="single")
        self.assertIsNone(single["verdict"])
        months = pd.read_csv(self.directory / "single/month.csv").query("fold == 'F2023'")
        self.assertEqual((months.month.min(), months.month.max()), ("2023-04", "2023-09"))
        self.assertEqual([(line["folds"], line["result"]) for line in self.ledger_rows()],
                         [("F2021;F2022;F2023;F2024", "-"), ("F2023", "-")])

    def test_each_fold_needs_one_artifact_of_one_model_at_its_cutoff(self):
        missing = stub_folds(self.directory / "missing", "x", Shifted(), folds=FOLDS[:4])
        with self.assertRaisesRegex(ValueError, "exactly one \\*-2025-04.joblib for F2025, found 0"):
            self.compare(missing)
        mixed = stub_folds(self.directory / "mixed", "x", Shifted(), folds=FOLDS[:4])
        stub_folds(mixed, "x", Shifted(), folds=FOLDS[4:], spec={"depth": 2})
        with self.assertRaisesRegex(ValueError, "candidate folds differ in spec"):
            self.compare(mixed)
        wrong = stub_folds(self.directory / "wrong", "x", Shifted())
        (wrong / "x-2021-04.joblib").write_bytes((wrong / "x-2022-04.joblib").read_bytes())
        with self.assertRaisesRegex(ValueError, "cutoff 2022-04; fold F2021 needs 2021-04"):
            self.compare(wrong)
        self.assertFalse(self.ledger.exists())

    def test_rows_a_model_cannot_answer_are_dropped_for_all_and_reported(self):
        report = self.compare(stub_folds(self.directory / "silent", "silent", Shifted(silent_every=4)))
        counts = report["rows"]["F2023"]["3"]
        self.assertGreater(counts["unanswered"]["candidate"], 0)
        self.assertEqual(counts["scored"], counts["known"] - counts["unanswered"]["candidate"])
        self.assertTrue(any("제외" in warning for warning in report["warnings"]))
        # Reproduction still uses every row the baseline answers.
        self.assertTrue(report["baseline_reproduction"]["matches"])


if __name__ == "__main__":
    unittest.main()
