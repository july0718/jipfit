"""One line per experiment from its comparison report (plan-model-env §5-2).

    python -m model_lab.summarize --lab /audit E1 E10 [--detail]

Columns: selection-pooled MAE change (candidate - baseline, %p) for each horizon, the worst single fold x horizon
change (with where it happened), the candidate's |Bias| averaged over the folds per horizon, the regression
fold's (F2025) MAE change per horizon and the fixed verdict. Negative changes are improvements. A report with
quantiles adds ``cov80``: the candidate's 80% interval coverage (%) over the pooled selection folds. ``--detail``
adds the fold x horizon table of every experiment.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from model_lab.folds import ALL_FOLDS, REGRESSION, SELECTION

POOLED = "selection"        # The pooled selection folds in summary.csv (compare_models.COMBINED).


def report_directory(lab, name):
    """``reports/<name>``, or the only ``reports/<name>_*`` (E10 for E10_no_time_activity_macro)."""
    reports = Path(lab) / "reports"
    if (reports / name / "summary.csv").exists():
        return reports / name
    found = sorted(path for path in reports.glob(f"{name}_*") if (path / "summary.csv").exists())
    if len(found) != 1:
        raise ValueError(f"{name}: expected one report in {reports} (reports/{name} or reports/{name}_*), "
                         f"found {len(found)}")
    return found[0]


def verdict_text(verdict):
    """``pass``/``fail`` with its rules, or ``-`` when the folds did not allow a verdict."""
    if not verdict:
        return "-"
    text = "pass" if verdict.get("passed") else "fail"
    rules = verdict.get("rules")
    if isinstance(rules, dict):
        failed = [str(rule) for rule, ok in rules.items() if not ok]
        if failed:
            text += f" (fail: {', '.join(failed)})"
    return text


def mid12_text(mid12):
    """One-line summary of ``mid12_verdict`` (contract §6-2), or None when absent."""
    if not mid12:
        return None
    state = "합격" if mid12.get("passed") else "불합격"
    combined = mid12.get("combined") or {}
    return (f"12개월 직접 vs 곡선: {state} "
            f"(선정 합산 MAE 직접 {combined['mae_pp_direct']:.2f} / 곡선 {combined['mae_pp_curve']:.2f})")


def fold_table(summary):
    """One row per fold x horizon: baseline and candidate MAE and Bias, and the MAE change."""
    table = summary[summary.model.isin(["baseline", "candidate"])]
    wide = table.pivot_table(index=["fold", "horizon"], columns="model", values=["mae_pp", "bias_pp", "n"])
    wide.columns = [f"{model}_{value.replace('_pp', '')}" for value, model in wide.columns]
    wide = wide.reset_index()
    wide["d_mae"] = wide.candidate_mae - wide.baseline_mae
    return wide


def pooled_rows(wide):
    """The selection folds pooled by row count, taken from the report or computed from its selection folds."""
    pooled = wide[wide.fold == POOLED]
    if len(pooled):
        return pooled
    names = {fold.name for fold in ALL_FOLDS if fold.role == SELECTION}
    parts = []
    for horizon, group in wide[wide.fold.isin(names)].groupby("horizon"):
        weights = group.candidate_n.to_numpy(float)
        if not weights.sum():
            continue
        row = {"fold": POOLED, "horizon": horizon}
        for column in ("baseline_mae", "candidate_mae", "baseline_bias", "candidate_bias"):
            row[column] = float(np.average(group[column], weights=weights))
        row["d_mae"] = row["candidate_mae"] - row["baseline_mae"]
        parts.append(row)
    return pd.DataFrame(parts, columns=wide.columns)


def summarize(lab, name):
    """The summary line of one experiment as a dict, and its fold x horizon table."""
    directory = report_directory(lab, name)
    table = pd.read_csv(directory / "summary.csv", dtype={"fold": str})
    wide = fold_table(table)
    report = json.loads((directory / "report.json").read_text(encoding="utf-8"))
    horizons = sorted(int(h) for h in wide.horizon.unique())
    folds = wide[wide.fold != POOLED]
    pooled = pooled_rows(wide).set_index("horizon")
    regression = {fold.name for fold in ALL_FOLDS if fold.role == REGRESSION}
    guard = folds[folds.fold.isin(regression)].set_index(["fold", "horizon"])
    row = {"experiment": directory.name}
    for horizon in horizons:
        row[f"sel_d{horizon}"] = pooled.d_mae.get(horizon, np.nan)
    worst = folds.loc[folds.d_mae.idxmax()] if folds.d_mae.notna().any() else None
    row["worst"] = "-" if worst is None else f"{worst.d_mae:+.2f} ({worst.fold} {int(worst.horizon)}m)"
    for horizon in horizons:
        row[f"bias{horizon}"] = folds[folds.horizon == horizon].candidate_bias.abs().mean()
    for horizon in horizons:
        values = guard.xs(horizon, level="horizon").d_mae if len(guard) else pd.Series(dtype=float)
        row[f"reg_d{horizon}"] = values.mean() if len(values) else np.nan
    row["verdict"] = verdict_text(report.get("verdict"))
    if "coverage_80_pct" in table:      # Only reports of models with quantiles carry it.
        pooled_coverage = table[(table.fold == POOLED) & (table.model == "candidate")].coverage_80_pct
        row["cov80"] = pooled_coverage.mean() if pooled_coverage.notna().any() else np.nan
    return row, wide


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lab", required=True, type=Path)
    parser.add_argument("--detail", action="store_true", help="also print the fold x horizon table")
    parser.add_argument("names", nargs="+")
    args = parser.parse_args(argv)
    rows, details, mid12_lines = [], {}, []
    for name in args.names:
        row, wide = summarize(args.lab, name)
        rows.append(row)
        details[row["experiment"]] = wide
        report = json.loads((report_directory(args.lab, name) / "report.json").read_text(encoding="utf-8"))
        line = mid12_text(report.get("mid12_verdict"))
        if line:
            mid12_lines.append((row["experiment"], line))
    table = pd.DataFrame(rows)
    print("sel_d = selection-pooled MAE change (%p, negative is better); worst = largest fold x horizon change; "
          "bias = candidate |Bias| mean over folds; reg_d = F2025 MAE change")
    print(table.round(2).to_string(index=False))
    for experiment_name, line in mid12_lines:
        print(line if len(args.names) == 1 else f"{experiment_name}: {line}")
    if args.detail:
        for name, wide in details.items():
            print(f"\n== {name}")
            print(wide.drop(columns=["baseline_n"], errors="ignore").round(2).to_string(index=False))
    return table


if __name__ == "__main__":
    main()
