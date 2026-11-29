"""Judge a candidate against a baseline on the same rows of one panel (plan-model-lab §7).

    python -m model_lab.compare_models --panel DIR --stage holdout \\
        --baseline candidates/joint_curve-2025-04.joblib --candidate candidates/x-2025-04.joblib \\
        [--extra-features x.csv] --output reports/x-holdout

``tune`` is for repeated experiments and never looks at a holdout target. Every ``holdout`` run adds a line to
model_lab/holdout-ledger.csv, which is committed with the pull request.
"""
import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from feature_registry import leak_warnings
from inference import predict_panel
from joint_model import HORIZONS
from model_contract import CURRENT_JOINT_CURVE_SPEC, artifact_format, load_artifact, model_version
from model_lab.panel import file_sha256, load_panel, rejected_rows, with_extra, write_json

LEDGER = Path(__file__).resolve().with_name("holdout-ledger.csv")
LEDGER_COLUMNS = ("run_at", "candidate_sha256", "recipe", "result")
STAGES = {
    # cutoff the artifacts must be trained at, test anchor months, month by which targets count as known
    "tune": {"cutoff": "2023-09", "months": ("2023-09", "2024-02"), "asof": "2025-04"},
    "holdout": {"cutoff": "2025-04", "months": ("2025-04", "2025-09"), "asof": "2026-11"},
}
REPRODUCTION_TOLERANCE_PP = 1e-3
DISTRICT_ALERT_PP = 1.0
COUNT_BINS = ("3-5", "6-12", "13+")
BREAKDOWNS = {"summary": [], "district": ["district"], "month": ["month"], "count12": ["count12_bin"]}


def stage_rows(frame, stage):
    """Row positions of the stage's test months."""
    first, last = STAGES[stage]["months"]
    return np.flatnonzero(frame.month.between(first, last).to_numpy())


def predictions_for(artifact, frame, sequences, missing):
    """Log growth per row; NaN where the model has no required value."""
    model = artifact["model"]
    usable = ~rejected_rows(frame, model.features, missing) if hasattr(model, "input_kind") else \
        np.ones(len(frame), dtype=bool)
    result = np.full((len(frame), len(HORIZONS)), np.nan)
    if usable.any():
        batch = sequences.take(usable) if getattr(model, "input_kind", "tabular") == "sequence" else None
        result[usable] = predict_panel(model, frame.loc[usable], batch, require_finite=False)
    return result


def score(frame, predictions, stage):
    """Errors on the rows every model answers and whose target is known by the stage's as-of month.

    Returns (tables, excluded): one metric table per breakdown, and per horizon the number of rows with a known
    target that were left out because a model gave no finite value.
    """
    asof = pd.Period(STAGES[stage]["asof"], freq="M")
    months = pd.PeriodIndex(frame.month, freq="M").asi8
    count12 = frame.count12.to_numpy(float)
    bins = np.select([count12 <= 5, count12 <= 12], COUNT_BINS[:2], COUNT_BINS[2])
    predictions = {**predictions, "flat": np.zeros((len(frame), len(HORIZONS)))}
    parts, excluded = [], {}
    for j, horizon in enumerate(HORIZONS):
        y = frame[f"y{horizon}"].to_numpy(float)
        known = np.isfinite(y) & (months + int(horizon) + 2 <= asof.ordinal)
        answered = np.logical_and.reduce([np.isfinite(p[:, j]) for p in predictions.values()])
        scored = known & answered
        if not scored.any():
            raise ValueError(f"No row to score for {horizon} months")
        excluded[str(horizon)] = {
            "known": int(known.sum()), "scored": int(scored.sum()),
            "unanswered": {name: int((known & ~np.isfinite(p[:, j])).sum())
                           for name, p in predictions.items() if name != "flat"}}
        actual = 100 * np.expm1(y[scored])
        for name, prediction in predictions.items():
            predicted = 100 * np.expm1(prediction[scored, j])
            parts.append(pd.DataFrame({
                "horizon": int(horizon), "model": name,
                "district": frame.district.to_numpy()[scored], "month": frame.month.to_numpy()[scored],
                "count12_bin": bins[scored], "error": predicted - actual,
                "hit": np.sign(predicted) == np.sign(actual)}))
    rows = pd.concat(parts, ignore_index=True)
    rows["absolute"], rows["square"] = rows.error.abs(), rows.error ** 2
    tables = {}
    for table, keys in BREAKDOWNS.items():
        grouped = rows.groupby([*keys, "horizon", "model"], as_index=False).agg(
            n=("error", "size"), mae_pp=("absolute", "mean"), bias_pp=("error", "mean"),
            rmse_pp=("square", "mean"), direction_pct=("hit", "mean"))
        grouped["rmse_pp"] = np.sqrt(grouped.rmse_pp)
        grouped["direction_pct"] *= 100
        tables[table] = grouped
    return tables, excluded


def judge(tables):
    """Pass: for every horizon, MAE and |Bias| of the candidate are no worse than the baseline's."""
    summary = tables["summary"].set_index(["horizon", "model"])
    horizons = {}
    for horizon in HORIZONS:
        candidate, baseline = summary.loc[(horizon, "candidate")], summary.loc[(horizon, "baseline")]
        horizons[str(horizon)] = {"mae_ok": bool(candidate.mae_pp <= baseline.mae_pp),
                                  "bias_ok": bool(abs(candidate.bias_pp) <= abs(baseline.bias_pp))}
    district = tables["district"].pivot(index=["district", "horizon"], columns="model", values="mae_pp")
    change = district.candidate - district.baseline
    worse = [{"district": code, "horizon": int(horizon), "mae_change_pp": float(value)}
             for (code, horizon), value in change[change > DISTRICT_ALERT_PP].items()]
    passed = all(all(checks.values()) for checks in horizons.values())
    return {"passed": passed, "horizons": horizons, "worse_districts": worse}


def reproduction(manifest, baseline, frame, stage):
    """The baseline's own errors against the figures recorded when the panel was exported."""
    recorded = manifest.get("baseline")
    if stage != "holdout" or not recorded:
        return None
    tables, _ = score(frame, {"baseline": baseline}, stage)
    found = tables["summary"].query("model == 'baseline'").set_index("horizon").mae_pp
    horizons = {str(item["horizon"]): {"manifest_mae_pp": item["mae_pp"],
                                       "measured_mae_pp": float(found[item["horizon"]]),
                                       "difference_pp": float(found[item["horizon"]] - item["mae_pp"])}
                for item in recorded["metrics"]}
    matches = all(abs(h["difference_pp"]) <= REPRODUCTION_TOLERANCE_PP for h in horizons.values())
    return {"matches": matches, "tolerance_pp": REPRODUCTION_TOLERANCE_PP, "horizons": horizons}


def describe(path, artifact):
    return {"file": Path(path).name, "sha256": file_sha256(path), "model_version": model_version(artifact),
            "recipe": artifact.get("recipe"), "format": artifact_format(artifact),
            "cutoff": str(artifact["cutoff"])}


def append_ledger(path, row):
    path = Path(path)
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=LEDGER_COLUMNS)
        if new:
            writer.writeheader()
        writer.writerow(row)


def compare(panel_directory, stage, baseline_path, candidate_path, output, extra_path=None, ledger=LEDGER):
    """Write the four CSVs and report.json into ``output``; return the report."""
    rules = STAGES[stage]
    output = Path(output)
    if (output / "report.json").exists():
        raise ValueError(f"Choose a new report directory: {output} already holds a report")
    paths = {"baseline": Path(baseline_path), "candidate": Path(candidate_path)}
    artifacts = {name: load_artifact(path) for name, path in paths.items()}
    for name, artifact in artifacts.items():
        if str(artifact["cutoff"]) != rules["cutoff"]:
            raise ValueError(f"The {name} cutoff is {artifact['cutoff']}; stage {stage} needs {rules['cutoff']}")
    panel = load_panel(panel_directory)
    if panel.asof < pd.Period(rules["asof"], freq="M"):
        raise ValueError(f"The panel ({panel.asof}) ends before the stage's as-of month {rules['asof']}")
    frame, extras = with_extra(panel, extra_path)
    positions = stage_rows(frame, stage)
    test = frame.iloc[positions].reset_index(drop=True)
    sequences = panel.sequences.take(positions)
    predictions = {name: predictions_for(artifact, test, sequences, extras.missing)
                   for name, artifact in artifacts.items()}
    tables, excluded = score(test, predictions, stage)

    warnings = list(extras.warnings)
    candidate = artifacts["candidate"]["model"]
    used = [name for name in candidate.features if name in extras.missing]
    warnings += leak_warnings(frame, used, rules["cutoff"])
    for horizon, counts in excluded.items():
        for name, count in counts["unanswered"].items():
            if count:
                warnings.append(f"{horizon}개월: {name}이(가) 값을 내지 못한 {count}행을 모든 모델의 비교에서 제외")
    for name, artifact in artifacts.items():
        trained = artifact.get("panel", {}).get("sha256")
        if trained and trained != panel.sha256:
            warnings.append(f"{name}은(는) 다른 패널로 학습한 산출물")
    verdict = judge(tables) if stage == "holdout" else None
    repeated = reproduction(panel.manifest, predictions["baseline"], test, stage)
    if stage == "holdout":
        recorded = panel.manifest.get("baseline")
        if not recorded:
            warnings.append("패널에 기준 성능 기록이 없어 기준선 재현을 확인하지 못함")
        else:
            baseline = artifacts["baseline"]
            if baseline.get("spec", getattr(baseline["model"], "spec", None)) != CURRENT_JOINT_CURVE_SPEC:
                warnings.append("기준선이 현행 JointCurve spec이 아님")
            if not repeated["matches"]:
                warnings.append("기준선 MAE가 패널 기록과 다름")
    report = {
        "stage": stage, "cutoff": rules["cutoff"], "test_months": list(rules["months"]), "asof": rules["asof"],
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "panel": {"asof": str(panel.asof), "sha256": panel.sha256},
        **{name: describe(paths[name], artifact) for name, artifact in artifacts.items()},
        "metrics": tables["summary"].to_dict("records"), "rows": excluded, "verdict": verdict,
        "baseline_reproduction": repeated, "warnings": warnings,
    }
    output.mkdir(parents=True, exist_ok=True)
    for name, table in tables.items():
        table.to_csv(output / f"{name}.csv", index=False)
    write_json(output / "report.json", report)
    if stage == "holdout":
        append_ledger(ledger, {"run_at": report["run_at"], "candidate_sha256": report["candidate"]["sha256"],
                               "recipe": report["candidate"]["recipe"] or "format1",
                               "result": "pass" if verdict["passed"] else "fail"})
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--panel", required=True, type=Path)
    parser.add_argument("--stage", required=True, choices=list(STAGES))
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--extra-features", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    report = compare(args.panel, args.stage, args.baseline, args.candidate, args.output, args.extra_features,
                     ledger=LEDGER)
    print(pd.DataFrame(report["metrics"]).round(3).to_string(index=False))
    for warning in report["warnings"]:
        print(f"경고: {warning}")
    if report["baseline_reproduction"]:
        state = "통과" if report["baseline_reproduction"]["matches"] else "실패"
        print(f"기준선 재현 확인: {state}")
    if report["verdict"]:
        print(f"판정: {'합격' if report['verdict']['passed'] else '불합격'}")
        for item in report["verdict"]["worse_districts"]:
            print(f"  MAE 1%p 초과 악화: {item['district']} {item['horizon']}개월 "
                  f"(+{item['mae_change_pp']:.3f}%p)")
    print(f"Saved {args.output}")


if __name__ == "__main__":
    main()
