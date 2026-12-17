"""Candidate comparison over the evaluation folds: same rows for every model, fold cutoffs, the fixed verdict
rules, baseline reproduction and the ledger."""
from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
import shutil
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
        # Bias is judged as the mean over the selection folds of the per-fold |Bias|, not on the pooled value.
        self.assertEqual(rules(("selection", 12, "bias_pp", -9.0)), [])      # Pooled worse, folds equal.
        folds_better = [(f"F{year}", 12, "bias_pp", 0.1 if year % 2 else -0.1) for year in range(2021, 2025)]
        self.assertEqual(rules(*folds_better, ("selection", 12, "bias_pp", 9.0)), [])   # Folds better, pooled worse.
        self.assertEqual(rules(("F2021", 12, "bias_pp", 3.0)), ["selection_combined"])  # Pooled fine, one fold bad.
        self.assertEqual(rules(("F2021", 12, "bias_pp", 1.5), ("F2022", 12, "bias_pp", -0.1),
                               ("F2023", 12, "bias_pp", -0.1), ("F2024", 12, "bias_pp", -0.1)), [])   # 0.45 <= 0.5
        self.assertEqual(rules(("F2021", 3, "bias_pp", 1.0), ("F2022", 3, "bias_pp", 0.1),
                               ("F2023", 3, "bias_pp", 0.2), ("F2024", 3, "bias_pp", 0.3)), [])  # 0.4 <= 0.5
        self.assertEqual(rules(("F2022", 3, "mae_pp", 1.5)), [])
        self.assertEqual(rules(("F2022", 3, "mae_pp", 1.51)), ["selection_folds"])
        self.assertEqual(rules(("F2025", 12, "mae_pp", 1.51)), ["regression_fold"])
        # The regression fold gives no credit and its |Bias| is not judged.
        self.assertEqual(rules(("F2025", 12, "mae_pp", 0.1), ("F2025", 12, "bias_pp", 9.0)), [])
        worse = judge(summary_tables(district=1.2))
        self.assertTrue(worse["passed"])            # Reported, not judged.
        self.assertEqual(worse["worse_districts"][0]["district"], "11215")
        self.assertEqual(judge(summary_tables())["worse_districts"], [])
        # The regression fold's Bias change is reported per horizon.
        reported = judge(summary_tables([("F2025", 12, "bias_pp", 9.0)]))
        self.assertEqual(reported["regression_bias"]["12"], {"fold": "F2025", "baseline": -0.5, "candidate": 9.0,
                                                             "change_pp": 9.5})
        self.assertEqual(sorted(reported["regression_bias"]), ["12", "3", "6"])
        self.assertEqual(reported["selection_bias"]["12"]["fold_mean_abs_bias_baseline"], 0.5)
        self.assertEqual(reported["selection_bias"]["12"]["pooled_abs_bias_candidate"], 0.5)
        changes = [(f"F{year}", 12, "bias_pp", 0.25) for year in range(2021, 2025)]
        changes += [("selection", 3, "mae_pp", 0.5), ("selection", 12, "mae_pp", 0.75), ("F2025", 12, "mae_pp", 1.5)]
        self.assertEqual(headline(summary_tables(changes)),
                         "12개월 회차별 |Bias| 평균: 기준 0.500%p → 후보 0.250%p · "
                         "선정 합산 MAE 3/6/12: Δ-0.50/+0.00/-0.25%p · F2025 MAE Δ+0.00/+0.00/+0.50%p")


def eight_fold_tables(changes=()):
    """``summary_tables`` over the 8 folds with a 24-month row equal for both models (mid rules all pass)."""
    from model_lab.folds import ALL_FOLDS

    rows = [dict(fold=fold, horizon=h, model=m, mae_pp=1.0, bias_pp=0.5 if m == "candidate" else -0.5)
            for fold in [*(f.name for f in ALL_FOLDS), "selection"] for h in (3, 6, 12)
            for m in ("baseline", "candidate")]
    rows += [dict(fold=fold, horizon=24, model=m, mae_pp=2.0, bias_pp=0.0, cagr_bias_pp=0.0, cagr_mae_pp=1.0)
             for fold in [*(f.name for f in ALL_FOLDS if f.role == "selection"), "selection"]
             for m in ("baseline", "candidate", "flat", "drift")]
    table = pd.DataFrame(rows).set_index(["fold", "horizon", "model"])
    for fold, horizon, column, value in changes:
        table.loc[(fold, horizon, "candidate"), column] = value
    places = [dict(fold="selection", district="11215", horizon=3, model=m, mae_pp=1.0)
              for m in ("baseline", "candidate")]
    return {"summary": table.reset_index(), "district": pd.DataFrame(places)}


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class EightFoldShortRuleTests(unittest.TestCase):
    """Decision 12-17: with mid horizons the short per-fold limit is judged on F2021-F2025 only."""

    def verdict(self, *changes):
        from model_lab.compare_models import judge

        return judge(eight_fold_tables(changes), horizons=(3, 6, 12, 24))

    def failed(self, *changes):
        verdict = self.verdict(*changes)
        self.assertEqual(verdict["passed"], all(verdict["rules"].values()))
        return [name for name, ok in verdict["rules"].items() if not ok]

    def test_a_long_fold_short_worsening_is_recorded_not_judged(self):
        verdict = self.verdict(("F2018", 3, "mae_pp", 9.0))
        self.assertTrue(verdict["rules"]["selection_folds"])
        self.assertEqual(self.failed(("F2018", 3, "mae_pp", 9.0)), [])
        item = next(i for i in verdict["folds"] if i["fold"] == "F2018" and i["horizon"] == 3)
        self.assertEqual(item["judged"], False)
        self.assertFalse(item["ok"])
        self.assertEqual(sum(1 for i in verdict["folds"] if i["fold"] in ("F2018", "F2019", "F2020")), 9)
        self.assertTrue(all("judged" not in i for i in verdict["folds"] if i["fold"] >= "F2021"))

    def test_a_short_fold_worsening_still_fails(self):
        self.assertEqual(self.failed(("F2021", 3, "mae_pp", 1.51)), ["selection_folds"])
        self.assertEqual(self.failed(("F2025", 12, "mae_pp", 1.51)), ["regression_fold"])

    def test_mid_rules_are_unchanged(self):
        self.assertEqual(self.failed(("F2019", 24, "cagr_mae_pp", 1.76)), ["long_selection_folds"])
        self.assertEqual(self.failed(("selection", 24, "mae_pp", 2.1)), ["long_selection_combined"])

    def test_a_five_fold_comparison_is_judged_as_before(self):
        from model_lab.compare_models import judge

        verdict = judge(summary_tables([("F2022", 3, "mae_pp", 1.51)]))
        self.assertEqual([n for n, ok in verdict["rules"].items() if not ok], ["selection_folds"])
        self.assertTrue(all("judged" not in item for item in verdict["folds"]))


def with_coverage(tables, default=80.0, changes=()):
    """The tables where the candidate rows carry an 80% interval coverage: ``changes`` are (fold, horizon, value)."""
    summary = tables["summary"].copy()
    summary["coverage_80_pct"] = np.where(summary.model == "candidate", default, np.nan)
    for fold, horizon, value in changes:
        chosen = (summary.fold == fold) & (summary.horizon == horizon) & (summary.model == "candidate")
        summary.loc[chosen, "coverage_80_pct"] = value
    return {**tables, "summary": summary}


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class ShortCoverageTests(unittest.TestCase):
    def verdict(self, *changes, default=80.0, **options):
        from model_lab.compare_models import judge

        return judge(with_coverage(summary_tables(), default, changes), **options)

    def test_a_candidate_without_intervals_is_judged_as_before(self):
        from model_lab.compare_models import judge

        verdict = judge(summary_tables())
        self.assertNotIn("quantile_coverage", verdict["rules"])
        self.assertIsNone(verdict["coverage"])
        self.assertTrue(verdict["passed"])

    def test_the_pooled_and_each_fold_coverage_must_lie_in_the_range(self):
        good = self.verdict(default=75.0)
        self.assertTrue(good["rules"]["quantile_coverage"] and good["passed"])
        self.assertEqual(good["coverage"]["3"]["combined"], 75.0)
        self.assertEqual(sorted(good["coverage"]["3"]["folds"]), [fold.name for fold in FOLDS])
        for label, changes in (("pooled", [("selection", 6, 60.0)]), ("one fold", [("F2023", 12, 95.0)]),
                               ("regression fold", [("F2025", 3, 69.9)])):
            with self.subTest(label):
                bad = self.verdict(*changes)
                self.assertFalse(bad["rules"]["quantile_coverage"])
                self.assertFalse(bad["passed"])
        self.assertTrue(self.verdict(("F2021", 12, 70.0), ("F2022", 12, 90.0))["passed"])      # Edges are inside.

    def test_folds_without_an_interval_are_skipped(self):
        verdict = self.verdict(("F2021", 3, np.nan), ("F2022", 3, np.nan), ("F2021", 6, np.nan))
        self.assertTrue(verdict["passed"])
        self.assertEqual(sorted(verdict["coverage"]["3"]["folds"]), ["F2023", "F2024", "F2025"])

    def test_declared_quantiles_need_a_scored_interval(self):
        from model_lab.compare_models import judge

        self.assertFalse(judge(summary_tables(), quantiles_declared=True)["rules"]["quantile_coverage"])
        silent = [(name, horizon, np.nan) for name in ["selection", *(f.name for f in FOLDS)]
                  for horizon in (3, 6, 12)]
        verdict = self.verdict(*silent, quantiles_declared=True)
        self.assertFalse(verdict["rules"]["quantile_coverage"])
        self.assertFalse(verdict["passed"])
        self.assertTrue(self.verdict(quantiles_declared=True)["passed"])
        self.assertFalse(self.verdict(("F2024", 6, np.nan), ("F2024", 3, 50.0), quantiles_declared=True)["passed"])


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class SparseVerdictTests(unittest.TestCase):
    NORMAL = dict(mae_pp=2.0, bias_pp=-1.0)

    def verdict(self, changes=(), drop=(), none=False):
        from model_lab.compare_models import sparse_verdict

        summary = pd.DataFrame([dict(fold="selection", horizon=h, model="candidate", **self.NORMAL)
                                for h in (3, 6, 12)])
        rare = pd.DataFrame([dict(fold="selection", horizon=h, model="candidate", predicted=500, with_target=120,
                                  mae_pp=3.0, bias_pp=-2.0) for h in (3, 6, 12) if h not in drop])
        for horizon, column, value in changes:
            rare.loc[rare.horizon == horizon, column] = value
        return sparse_verdict(None if none else rare, summary, (3, 6, 12))

    def test_the_sparse_rows_are_judged_per_short_horizon(self):
        good = self.verdict()
        self.assertTrue(good["passed"])
        self.assertEqual((good["mae_ratio_limit"], good["min_rows"]), (1.5, 100))
        self.assertEqual(sorted(good["horizons"]), ["3", "6"])
        self.assertTrue(self.verdict([(6, "mae_pp", 3.0)])["passed"])                # Exactly 1.5 x is allowed.
        # 12m is a mid-group horizon and is not judged on sparse rows (contract §6-1).
        self.assertTrue(self.verdict([(12, "mae_pp", 99.0), (12, "bias_pp", 5.0)], drop=(12,))["passed"])
        for label, changes in (("MAE ratio", [(6, "mae_pp", 3.01)]), ("opposite Bias", [(6, "bias_pp", 0.2)]),
                               ("few rows", [(3, "with_target", 99)])):
            with self.subTest(label):
                bad = self.verdict(changes)
                self.assertFalse(bad["passed"])
                self.assertEqual([h for h, item in bad["horizons"].items() if not item["ok"]],
                                 [str(changes[0][0])])
        self.assertTrue(self.verdict([(3, "bias_pp", 0.0)])["passed"])               # Zero Bias fits either sign.
        self.assertTrue(self.verdict([(3, "bias_pp", 0.0), (3, "mae_pp", 1.0)])["passed"])

    def test_missing_sparse_rows_never_pass(self):
        self.assertFalse(self.verdict(drop=(6,))["passed"])
        self.assertFalse(self.verdict(none=True)["passed"])


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class Mid12VerdictTests(unittest.TestCase):
    """Contract §6-1, §6-2: 12-month direct vs curve verdict (mid12_verdict)."""

    def tables(self, changes=()):
        from model_lab.compare_models import CURVE12_MODEL, DIRECT12_MODEL

        base = summary_tables()
        summary = base["summary"]
        extra_rows = [
            dict(fold=fold, horizon=12, model=model, mae_pp=1.0,
                 bias_pp=0.5 if model == DIRECT12_MODEL else -0.5)
            for fold in [*(f.name for f in FOLDS), "selection"]
            for model in (CURVE12_MODEL, DIRECT12_MODEL)
        ]
        table = pd.concat([summary, pd.DataFrame(extra_rows)], ignore_index=True).set_index(
            ["fold", "horizon", "model"]
        ).sort_index()
        for fold, model, column, value in changes:
            table.loc[(fold, 12, model), column] = value
        return {**base, "summary": table.reset_index()}

    def test_absent_when_virtual_12_month_models_are_not_present(self):
        from model_lab.compare_models import judge_mid12

        self.assertIsNone(judge_mid12(summary_tables()))

    def test_mid12_verdict_follows_the_2_3_rules_and_contract_keys(self):
        from model_lab.compare_models import CURVE12_MODEL, DIRECT12_MODEL, judge_mid12

        verdict = judge_mid12(self.tables(), served="curve")
        self.assertEqual(set(verdict), {"passed", "served", "rules", "combined", "folds"})
        self.assertTrue(verdict["passed"])
        self.assertEqual(verdict["served"], "curve")
        self.assertEqual(verdict["rules"],
                         {"selection_combined": True, "selection_folds": True, "regression_fold": True})
        self.assertEqual(set(verdict["combined"]), {
            "mae_ok", "bias_ok", "mae_pp_direct", "mae_pp_curve",
            "fold_mean_abs_bias_direct", "fold_mean_abs_bias_curve",
        })
        self.assertEqual([item["fold"] for item in verdict["folds"]], [f.name for f in FOLDS])

        # Pooled MAE worse -> selection_combined fails.
        bad_mae = judge_mid12(self.tables([("selection", DIRECT12_MODEL, "mae_pp", 1.01)]))
        self.assertFalse(bad_mae["passed"])
        self.assertFalse(bad_mae["combined"]["mae_ok"])
        self.assertEqual([k for k, ok in bad_mae["rules"].items() if not ok], ["selection_combined"])

        # Per-fold |Bias| mean worse (pooled Bias ignored) -> selection_combined fails.
        bad_bias = judge_mid12(self.tables([("F2021", DIRECT12_MODEL, "bias_pp", 2.0),
                                            ("selection", DIRECT12_MODEL, "bias_pp", 0.0)]))
        self.assertFalse(bad_bias["passed"])
        self.assertFalse(bad_bias["combined"]["bias_ok"])

        # Single selection fold MAE worsening <= 0.5 passes, > 0.5 fails.
        self.assertTrue(judge_mid12(self.tables([("F2022", DIRECT12_MODEL, "mae_pp", 1.5)]))["passed"])
        bad_fold = judge_mid12(self.tables([("F2022", DIRECT12_MODEL, "mae_pp", 1.51)]))
        self.assertFalse(bad_fold["passed"])
        self.assertEqual([k for k, ok in bad_fold["rules"].items() if not ok], ["selection_folds"])

        # Regression fold F2025 MAE worsening <= 0.5 passes (even with big Bias), > 0.5 fails.
        self.assertTrue(judge_mid12(self.tables([("F2025", DIRECT12_MODEL, "mae_pp", 1.5),
                                                 ("F2025", DIRECT12_MODEL, "bias_pp", 9.0)]))["passed"])
        bad_reg = judge_mid12(self.tables([("F2025", DIRECT12_MODEL, "mae_pp", 1.51)]), served="direct")
        self.assertFalse(bad_reg["passed"])
        self.assertEqual(bad_reg["served"], "direct")
        self.assertEqual([k for k, ok in bad_reg["rules"].items() if not ok], ["regression_fold"])
        self.assertAlmostEqual(
            next(item for item in bad_reg["folds"] if item["fold"] == "F2025")["mae_change_pp"], 0.51
        )
        # Better than curve gives negative mae_change_pp.
        better = judge_mid12(self.tables([("F2021", CURVE12_MODEL, "mae_pp", 1.4)]))
        self.assertAlmostEqual(better["folds"][0]["mae_change_pp"], -0.4)


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class DecompositionTests(unittest.TestCase):
    def test_common_components_of_the_squared_error(self):
        from model_lab.compare_models import decomposition_table, score_rows, selection_common_share

        # y = 0 and baseline growth log(1 + e/100), so the errors are exactly 10, 30, -20 and 0.
        data = frame([("11215", "2025-04", 3, 0.0), ("11215", "2025-04", 3, 0.0),
                      ("11680", "2025-04", 3, 0.0), ("11215", "2025-05", 3, 0.0)])
        data = data.assign(complex_id=["a", "b", "c", "d"], dong=["x", "x", "y", "x"], area_group="59")
        growth = np.tile(np.log1p(np.array([0.1, 0.3, -0.2, 0.0]))[:, None], (1, 3))
        rows, _ = score_rows(data, {"baseline": growth}, BY_NAME["F2025"])
        self.assertEqual(list(rows[(rows.model == "baseline") & (rows.horizon == 3)].complex_id),
                         ["a", "b", "c", "d"])
        table = decomposition_table(rows).set_index(["fold", "horizon", "model"])
        found = table.loc[("F2025", 3, "baseline")]
        self.assertEqual(found.n, 4)
        self.assertAlmostEqual(found.mae_pp, 15.0)
        self.assertAlmostEqual(found.bias_pp, 5.0)
        # SSE 1400; (district x month) means 20, 20, -20, 0 -> 1200; month means 20/3 x3, 0 -> 400/3.
        self.assertAlmostEqual(found.share_district_month, 1200 / 1400)
        self.assertAlmostEqual(found.share_seoul_month, (400 / 3) / 1400)
        self.assertAlmostEqual(found.mae_left_district_month, 5.0)     # |10-20|, |30-20|, 0, 0
        self.assertAlmostEqual(found.mae_left_seoul_month,
                               (abs(10 - 20 / 3) + abs(30 - 20 / 3) + abs(-20 - 20 / 3) + 0) / 4)
        # The flat model (zero growth) is in the table too; the regression fold is not a selection fold.
        self.assertIn(("F2025", 3, "flat"), table.index)
        self.assertEqual(selection_common_share(decomposition_table(rows)), {})

    def test_the_selection_mean_pools_nothing(self):
        from model_lab.compare_models import selection_common_share

        table = pd.DataFrame({"fold": ["F2021", "F2022", "F2025", "F2021"], "horizon": [3, 3, 3, 12],
                              "model": ["candidate"] * 4, "share_district_month": [0.2, 0.6, 0.9, np.nan]})
        found = selection_common_share(table)
        self.assertAlmostEqual(found["3"]["candidate"], 0.4)
        self.assertIsNone(found["12"]["candidate"])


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


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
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
        self.assertEqual(report["blockers"], [])
        self.assertNotIn("sparse_verdict", report)
        self.assertNotIn("mid12_verdict", report)

    def panel_with_manifest(self, change):
        """A copy of the fold panel whose manifest ``change`` has edited (the manifest holds no own hash)."""
        target = self.directory / f"panel-{len(list(self.directory.glob('panel-*')))}"
        shutil.copytree(self.panel, target)
        manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
        change(manifest)
        (target / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return target

    def test_what_stops_a_promotion_is_listed_apart_from_the_other_warnings(self):
        from model_lab.compare_models import compare

        def lower(manifest):
            for fold in manifest["baseline"]["folds"].values():
                fold["metrics"][0]["mae_pp"] += 1.0

        def forget(manifest):
            manifest["baseline"]["folds"].pop("F2023")

        reproduction = compare(self.panel_with_manifest(lower), "all", self.baseline, self.baseline,
                               self.directory / "lower", ledger=self.ledger)
        self.assertEqual(reproduction["blockers"], ["기준선 MAE가 패널 기록과 다름"])
        self.assertIn("기준선 MAE가 패널 기록과 다름", reproduction["warnings"])
        unrecorded = compare(self.panel_with_manifest(forget), "all", self.baseline, self.baseline,
                             self.directory / "forget", ledger=self.ledger)
        self.assertEqual([text[:20] for text in unrecorded["blockers"]], ["패널에 기준 성능 기록이 없어 재현을"])
        self.assertIn("F2023", unrecorded["blockers"][0])
        other = stub_folds(self.directory / "other-baseline", "joint_curve", Shifted(0.0))
        spec = self.compare(self.baseline, baseline=other, name="spec")
        self.assertIn("기준선이 현행 JointCurve spec이 아님", spec["blockers"])
        trained = stub_folds(self.directory / "other-panel", "x", Shifted(0.01))
        other_panel = self.compare(trained, name="panel")
        self.assertEqual([text for text in other_panel["blockers"]], ["candidate은(는) 다른 패널로 학습한 산출물"])
        self.assertEqual(set(other_panel["blockers"]) - set(other_panel["warnings"]), set())

    def test_a_run_writes_the_reports_and_a_ledger_line(self):
        candidate = stub_folds(self.directory / "far", "far", Shifted(0.5))
        first = self.compare(candidate)
        second = self.compare(self.baseline, name="again")
        self.assertFalse(first["verdict"]["passed"])
        text = (self.directory / "report/report.json").read_text(encoding="utf-8")
        report = json.loads(text)
        self.assertEqual(list(report)[0], "headline")
        self.assertIn("12개월 회차별 |Bias| 평균", report["headline"])
        self.assertEqual([item["recipe"] for item in report["candidate"].values()], ["far"] * 5)
        self.assertEqual(report["panel"]["sha256"],
                         json.loads((self.panel / "manifest.json").read_text())["files"]["panel.parquet"])
        self.assertEqual(sorted(p.name for p in (self.directory / "report").glob("*.csv")),
                         ["built_band.csv", "count12.csv", "decomposition.csv", "district.csv",
                          "last_trade_band.csv", "month.csv", "price.csv", "price_band.csv", "price_by_band.csv",
                          "summary.csv"])
        self.assertFalse((self.directory / "report/predictions.parquet").exists())
        self.assertEqual(sorted(report["regression_bias"]), ["12", "3", "6"])
        self.assertEqual(sorted(report["verdict"]["regression_bias"]), ["12", "3", "6"])
        self.assertEqual(sorted(report["selection_common_share"]), ["12", "3", "6"])
        self.assertEqual(sorted(report["selection_common_share"]["3"]), ["baseline", "candidate", "drift", "flat"])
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

    def test_predictions_are_saved_only_on_request_and_decomposition_always(self):
        from model_lab.compare_models import PREDICTION_COLUMNS, compare

        candidate = stub_folds(self.directory / "shift", "shift", Shifted(0.02))
        report = compare(self.panel, "all", self.baseline, candidate, self.directory / "with",
                         ledger=self.ledger, save_predictions=True)
        saved = pd.read_parquet(self.directory / "with/predictions.parquet")
        self.assertEqual(list(saved.columns), list(PREDICTION_COLUMNS))
        self.assertEqual(list(PREDICTION_COLUMNS), ["fold", "horizon", "model", "complex_id", "area_group",
                                                    "month", "district", "dong", "count12", "y", "prediction"])
        self.assertEqual(set(saved.model), {"baseline", "candidate", "flat", "drift"})
        self.assertEqual(set(saved.fold), {fold.name for fold in FOLDS})
        chosen = saved[saved.model == "candidate"]
        np.testing.assert_allclose(chosen.prediction, 0.02)      # Log-return units.
        decomposition = pd.read_csv(self.directory / "with/decomposition.csv")
        self.assertEqual(list(decomposition.columns), [
            "fold", "horizon", "model", "n", "mae_pp", "bias_pp", "share_district_month", "mae_left_district_month",
            "share_seoul_month", "mae_left_seoul_month"])
        counts = saved.groupby(["fold", "horizon", "model"]).size()
        summary = pd.read_csv(self.directory / "with/summary.csv").set_index(["fold", "horizon", "model"])
        for _, row in decomposition.iterrows():
            self.assertEqual(row.n, counts[(row.fold, row.horizon, row.model)])
            self.assertAlmostEqual(row.mae_pp, summary.loc[(row.fold, row.horizon, row.model)].mae_pp)
        json.dumps(report["selection_common_share"], allow_nan=False)

    def test_sparse_rows_are_reported_apart_and_never_judged(self):
        from model_lab.panel import load_panel

        # Both open the sparse rows of the short group (min_count12 = 1 in the model's spec, as a real recipe
        # carries it): a model without one serves them nothing since the per-horizon serving mask (contract 3-3).
        opens = {"eligibility": {"min_count12": 1, "mid_min_count12": 3}}
        candidate_model, baseline_model = Shifted(0.01, silent_every=5), Shifted()
        candidate_model.spec = baseline_model.spec = opens
        candidate = stub_folds(self.directory / "flat", "flat", candidate_model, **opens)
        baseline = stub_folds(self.directory / "open_base", "joint_curve", baseline_model, **opens)
        plain = self.compare(candidate, name="plain", baseline=baseline)
        from model_lab.compare_models import compare

        report = compare(self.panel, "all", baseline, candidate, self.directory / "sparse",
                         ledger=self.ledger, include_sparse=True)
        self.assertEqual(report["metrics"], plain["metrics"])
        self.assertEqual(report["rows"], plain["rows"])
        self.assertEqual(report["verdict"], plain["verdict"])
        self.assertNotIn("sparse_verdict", plain)
        self.assertEqual(sorted(report["sparse_verdict"]), ["horizons", "mae_ratio_limit", "min_rows", "passed"])
        self.assertEqual(sorted(report["sparse_verdict"]["horizons"]), ["3", "6"])
        self.assertFalse((self.directory / "plain/sparse.csv").exists())
        table = pd.read_csv(self.directory / "sparse/sparse.csv").set_index(["fold", "horizon", "model"])
        self.assertEqual(sorted(table.index.get_level_values("horizon").unique()), [3, 6])
        frame = load_panel(self.panel).frame
        sparse = frame[~frame.eligible & frame.month.between("2023-04", "2023-09")]
        baseline = table.loc[("F2023", 6, "baseline")]
        self.assertEqual((baseline.predicted, baseline.with_target), (len(sparse), sparse.y6.notna().sum()))
        self.assertEqual(baseline.target_rate_pct, 100 * baseline.with_target / baseline.predicted)
        # The silent candidate predicts fewer rows; the rate's denominator is what it predicted.
        self.assertLess(table.loc[("F2023", 6, "candidate")].predicted, baseline.predicted)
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
        self.assertTrue(any("다른 패널" in text for text in report["blockers"]))     # The stub trains elsewhere.
        self.assertFalse(any("제외" in text for text in report["blockers"]))        # Dropped rows only warn.
        # Reproduction still uses every row the baseline answers.
        self.assertTrue(report["baseline_reproduction"]["matches"])


if __name__ == "__main__":
    unittest.main()
