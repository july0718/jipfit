"""Factor contributions of a model's panel predictions (plan NEW-모델-설명기능 X2), without the database.

    python -m model_lab.explain_panel --model /audit/candidates/W2_hl48-2026-12.joblib \\
        --baseline /audit/reports/explain_W2_hl48/model_explain_baseline.json --panel /audit/panel-2026-12 \\
        --months 2026-12 --output /audit/reports/explain_W2_hl48/contributions-2026-12.csv

--months takes months and ranges (2022-06,2023-01:2023-12); the default is the panel's last month. Only rows the
artifact serves are explained (eligible, or count12 >= 1 for a min_count12=1 artifact), and only the horizons it
serves them: a sparse row has no line for the mid-group horizons (12, 24; contract-mid-horizons §3).

The CSV has one line per row and horizon: keys, ``reference`` (the baseline row's prediction without the model
correction), one column per factor, ``correction`` (the joint curve's bias_), ``prediction``, ``actual`` (the
panel target when known), ``sum_error`` (reference + factors + correction - prediction; stops above 1e-9) and the
index columns of the regime label. All values are log growth. The tool prints the mean |contribution| per factor
(global importance) and the mean contribution.
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from explain import (SUM_TOLERANCE, ExplanationUnavailable, factors, group_shapley, model_correction,
                     read_baseline, regime)
from feature_registry import add_aliases
from inference import feature_table, run_model, served_horizons
from model_contract import artifact_horizons, eligibility_of
from model_lab.explain_baseline import load_artifact
from model_lab.panel import load_panel, with_extra

KEYS = ["complex_id", "district", "area_group", "month"]
INDEX = ["district_apt_index_change_3m", "district_apt_index_change_12m"]


def parse_months(text):
    months = []
    for part in filter(None, (piece.strip() for piece in text.split(","))):
        start, _, end = part.partition(":")
        months += [str(month) for month in pd.period_range(start, end or start, freq="M")]
    return months


def served_rows(frame, artifact):
    min_count12, _ = eligibility_of(artifact)
    return frame.count12.to_numpy(float) >= 1 if min_count12 == 1 else frame.eligible.to_numpy(bool)


def explain_panel(model, frame, baseline):
    """The long table of the module docstring for every row of ``frame``."""
    horizons = artifact_horizons(model)
    table = feature_table(model, frame)
    groups = factors(model.features)
    # The model's raw output, as explain.explain_rows takes it: a coalition grid carries the baseline's count12,
    # so the served-horizon mask is applied to each row's own lines below, never inside the Shapley sums.
    def predict(grid):
        return np.asarray(run_model(model, grid), dtype=float)

    reference, contributions = group_shapley(predict, table, baseline, groups)
    prediction = predict(table)
    given = served_horizons(model, frame.count12.to_numpy(float) if "count12" in frame
                            else np.full(len(frame), np.nan))
    correction = model_correction(model, horizons)
    keys = frame[[name for name in KEYS if name in frame]].reset_index(drop=True)
    index = frame.reindex(columns=INDEX).reset_index(drop=True)
    parts = []
    for position, months in enumerate(horizons):
        part = keys.assign(horizon=int(months), reference=reference[:, position] - correction[position])
        for slot, (key, _, _) in enumerate(groups):
            part[key] = contributions[:, slot, position]
        part["correction"] = correction[position]
        part["prediction"] = prediction[:, position]
        target = f"y{months}"
        part["actual"] = frame[target].to_numpy(float) if target in frame else np.nan
        part["sum_error"] = (part.reference + part[[key for key, _, _ in groups]].sum(axis=1) + part.correction
                             - part.prediction)
        part[INDEX] = index.to_numpy(float)
        part["regime"] = [regime(short, long) for short, long in index.to_numpy(float)]
        parts.append(part[given[:, position]])
    return pd.concat(parts, ignore_index=True), [key for key, _, _ in groups]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path, help="model_lab.explain_baseline output")
    parser.add_argument("--panel", required=True, type=Path)
    parser.add_argument("--extra-features", type=Path, action="append", default=[])
    parser.add_argument("--months", help="e.g. 2026-12 or 2022-01:2022-12,2023-06 (default: the last month)")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error(f"{args.output} exists; choose a new path")
    artifact, model, sha256 = load_artifact(args.model)
    if getattr(model, "input_kind", "tabular") != "tabular":
        parser.error("Only a tabular model can be explained")
    try:
        baseline = read_baseline(args.baseline, sha256, model.features)
    except ExplanationUnavailable as error:
        parser.error(str(error))
    frame, _ = with_extra(load_panel(args.panel), args.extra_features)
    frame = add_aliases(frame)
    months = parse_months(args.months) if args.months else [str(frame.month.max())]
    chosen = frame.loc[frame.month.astype(str).isin(months) & served_rows(frame, artifact)].reset_index(drop=True)
    if chosen.empty:
        parser.error(f"No served panel row in {', '.join(months)}")
    result, keys = explain_panel(model, chosen, baseline)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(args.output, index=False, encoding="utf-8-sig")
    worst = float(result.sum_error.abs().max())
    print(f"Saved {args.output}: {len(chosen):,} rows x {result.horizon.nunique()} horizons, "
          f"months {', '.join(sorted(set(chosen.month.astype(str))))}", flush=True)
    importance = result.groupby("horizon")[keys].agg(lambda column: column.abs().mean()).T
    mean = result.groupby("horizon")[keys + ["correction"]].mean().T
    with pd.option_context("display.float_format", "{:+.4f}".format, "display.width", 160):
        print("\n평균 |기여|(log, 전역 요인 중요도)", importance, "\n평균 기여(log)", mean, sep="\n", flush=True)
    print(f"\n합 일치: 최대 |오차| {worst:.2e} (허용 {SUM_TOLERANCE:.0e})", flush=True)
    if not worst <= SUM_TOLERANCE:
        print("합 일치 실패: 기여도 합이 예측값과 맞지 않습니다.", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
