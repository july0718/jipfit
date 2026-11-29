"""Judge a candidate against a baseline on the same rows of one panel (plan-model-lab §7, §13-1).

    python -m model_lab.compare_models --panel DIR --folds all \\
        --baseline-dir candidates/joint_curve --candidate-dir candidates/x \\
        [--extra-features x.csv] [--include-sparse] --output reports/x

Each directory holds one ``<recipe>-<cutoff>.joblib`` per fold (train_candidate --folds). A verdict needs
every fold. Every run adds a line to model_lab/holdout-ledger.csv, which is committed with the pull request.
"""
import argparse
import csv
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

import numpy as np
import pandas as pd

from feature_registry import leak_warnings
from indexed_reference import uses_indexed_reference
from inference import predict_panel
from joint_model import HORIZONS
from model_contract import (CURRENT_JOINT_CURVE_SPEC, SAME_MODEL_KEYS, artifact_format, load_artifact,
                            model_version)
from model_lab.folds import FOLDS, REGRESSION, SELECTION, fold_path, select_folds
from model_lab.panel import file_sha256, load_panel, rejected_rows, with_extra, write_json

LEDGER = Path(__file__).resolve().with_name("holdout-ledger.csv")
LEDGER_COLUMNS = ("run_at", "candidate_sha256", "recipe", "folds", "result")
COMBINED = "selection"          # The pooled rows of the selection folds, next to the folds themselves.
REPRODUCTION_TOLERANCE_PP = 1e-3
MAE_LIMIT_PP = 0.5              # No fold and horizon may lose more than this.
DISTRICT_ALERT_PP = 1.0
COUNT_BINS = ("3-5", "6-12", "13+")
BREAKDOWNS = {"summary": [], "district": ["district"], "month": ["month"], "count12": ["count12_bin"],
              "price_band": ["price_band"], "last_trade_band": ["last_trade_band"], "built_band": ["built_band"]}
REFERENCES = ("original", "indexed")      # The current price the predicted growth is applied to.


def fold_rows(frame, fold, eligible=True):
    """Row positions of the fold's test months: the rows the service predicts, or the sparse ones."""
    return np.flatnonzero(frame.month.between(fold.first, fold.last).to_numpy()
                          & (frame.eligible.to_numpy(bool) == eligible))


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


def score_rows(frame, predictions, fold):
    """One error per scored row, horizon and model; and per horizon the rows left out.

    A row is scored when its target is known by the fold's as-of month and every model gives a finite value.
    """
    asof = pd.Period(fold.asof, freq="M")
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
            raise ValueError(f"{fold.name}: no row to score for {horizon} months")
        excluded[str(horizon)] = {
            "known": int(known.sum()), "scored": int(scored.sum()),
            "unanswered": {name: int((known & ~np.isfinite(p[:, j])).sum())
                           for name, p in predictions.items() if name != "flat"}}
        actual = 100 * np.expm1(y[scored])
        area, original, reference = price_inputs(frame, horizon)
        realized = area[scored] * np.exp(original[scored] + y[scored])
        for name, prediction in predictions.items():
            predicted = 100 * np.expm1(prediction[scored, j])
            prices = {}
            for label, current in zip(REFERENCES, (original, reference)):
                error = np.abs(area[scored] * np.exp(current[scored] + prediction[scored, j]) - realized)
                prices[f"price_error_{label}"] = error
                prices[f"price_rate_{label}"] = 100 * error / realized
            parts.append(pd.DataFrame({
                "fold": fold.name, "horizon": int(horizon), "model": name,
                "district": frame.district.to_numpy()[scored], "month": frame.month.to_numpy()[scored],
                "count12_bin": bins[scored],
                **{band: frame[band].to_numpy()[scored]
                   for band in ("price_band", "last_trade_band", "built_band")},
                "error": predicted - actual, "hit": np.sign(predicted) == np.sign(actual), **prices}))
    return pd.concat(parts, ignore_index=True), excluded


def price_inputs(frame, horizon):
    """(area, log_current, indexed reference as the service applies it) of panel rows for one horizon."""
    area = frame.representative_area.to_numpy(float)
    original = frame.log_current.to_numpy(float)
    indexed = frame.indexed_log_current.to_numpy(float)
    indexed = np.where(np.isfinite(indexed), indexed, original)
    corrected = np.array([uses_indexed_reference(code, int(horizon)) for code in frame.district])
    return area, original, np.where(corrected, indexed, original)


def sparse_rows(frame, predictions, fold):
    """One row per sparse test row a model predicts: whether its target is known, and its errors."""
    asof = pd.Period(fold.asof, freq="M")
    months = pd.PeriodIndex(frame.month, freq="M").asi8
    parts = []
    for j, horizon in enumerate(HORIZONS):
        y = frame[f"y{horizon}"].to_numpy(float)
        known = np.isfinite(y) & (months + int(horizon) + 2 <= asof.ordinal)
        area, original, reference = price_inputs(frame, horizon)
        realized = area * np.exp(original + y)
        for name, prediction in predictions.items():
            answered = np.isfinite(prediction[:, j])
            scored = known & answered
            price = area[scored] * np.exp(reference[scored] + prediction[scored, j])
            error = np.full(len(frame), np.nan)
            error[scored] = 100 * (np.expm1(prediction[scored, j]) - np.expm1(y[scored]))
            price_error = np.full(len(frame), np.nan)
            price_error[scored] = np.abs(price - realized[scored])
            parts.append(pd.DataFrame({
                "fold": fold.name, "horizon": int(horizon), "model": name, "known": scored,
                "error": error, "price_error": price_error,
                "price_rate": 100 * price_error / realized})[answered])
    return pd.concat(parts, ignore_index=True)


def sparse_table(rows):
    """Per fold, horizon and model: predictions given, the share with a known target, and the errors."""
    rows = with_pooled_selection(rows).assign(absolute=lambda r: r.error.abs())
    table = rows.groupby(["fold", "horizon", "model"], as_index=False).agg(
        predicted=("known", "size"), with_target=("known", "sum"), mae_pp=("absolute", "mean"),
        bias_pp=("error", "mean"), price_mae_manwon=("price_error", "mean"), price_ape_pct=("price_rate", "mean"))
    table.insert(5, "target_rate_pct", 100 * table.with_target / table.predicted)
    return table


def with_pooled_selection(rows):
    """The rows, followed by those of the selection folds again as fold ``selection``."""
    selection = {fold.name for fold in FOLDS if fold.role == SELECTION}
    pooled = rows[rows.fold.isin(selection)].assign(fold=COMBINED)
    return pd.concat([rows, pooled], ignore_index=True)


def price_table(rows, keys=()):
    """The 2 x 2 price decomposition (§13-4): {baseline, candidate} returns x {original, index-corrected}
    reference. The index correction covers what the service corrects (uses_indexed_reference)."""
    rows = with_pooled_selection(rows)
    rows = rows[rows.model.isin(("baseline", "candidate"))].rename(columns={"model": "returns"})
    parts = []
    for label in REFERENCES:
        grouped = rows.groupby(["fold", *keys, "horizon", "returns"], as_index=False).agg(
            n=(f"price_error_{label}", "size"), price_mae_manwon=(f"price_error_{label}", "mean"),
            price_ape_pct=(f"price_rate_{label}", "mean"))
        grouped.insert(len(keys) + 3, "reference", label)
        parts.append(grouped)
    return pd.concat(parts, ignore_index=True).sort_values(
        ["fold", *keys, "horizon", "returns", "reference"], ignore_index=True)


def metric_tables(rows):
    """One table per breakdown, per fold; the selection folds are also pooled as fold ``selection``.

    In a breakdown, ``share`` is the group's part of the fold's sample and ``bias_contribution_pp`` its part of
    the fold's Bias (group Bias x share); the contributions of a breakdown add up to the summary Bias."""
    rows = with_pooled_selection(rows)
    rows = rows.assign(absolute=rows.error.abs(), square=rows.error ** 2)
    tables = {}
    for table, keys in BREAKDOWNS.items():
        grouped = rows.groupby(["fold", *keys, "horizon", "model"], as_index=False, observed=True).agg(
            n=("error", "size"), mae_pp=("absolute", "mean"), bias_pp=("error", "mean"),
            rmse_pp=("square", "mean"), direction_pct=("hit", "mean"))
        grouped["rmse_pp"] = np.sqrt(grouped.rmse_pp)
        grouped["direction_pct"] *= 100
        if keys:
            grouped["share"] = grouped.n / grouped.groupby(["fold", "horizon", "model"]).n.transform("sum")
            grouped["bias_contribution_pp"] = grouped.bias_pp * grouped.share
        tables[table] = grouped
    return tables


def judge(tables):
    """The verdict fixed before looking (§13-1):
    1. pooled selection folds: every horizon's MAE and |Bias| are no worse;
    2. each selection fold: no horizon's MAE is worse by more than 0.5%p;
    3. the regression fold: the same 0.5%p limit.
    """
    summary = tables["summary"].set_index(["fold", "horizon", "model"])
    combined, limits = {}, []
    for horizon in HORIZONS:
        candidate = summary.loc[(COMBINED, horizon, "candidate")]
        baseline = summary.loc[(COMBINED, horizon, "baseline")]
        combined[str(horizon)] = {"mae_ok": bool(candidate.mae_pp <= baseline.mae_pp),
                                  "bias_ok": bool(abs(candidate.bias_pp) <= abs(baseline.bias_pp))}
    for fold in FOLDS:
        for horizon in HORIZONS:
            change = float(summary.loc[(fold.name, horizon, "candidate")].mae_pp
                           - summary.loc[(fold.name, horizon, "baseline")].mae_pp)
            limits.append({"fold": fold.name, "role": fold.role, "horizon": int(horizon),
                           "mae_change_pp": change, "ok": bool(change <= MAE_LIMIT_PP)})
    rules = {
        "selection_combined": all(all(checks.values()) for checks in combined.values()),
        "selection_folds": all(item["ok"] for item in limits if item["role"] == SELECTION),
        "regression_fold": all(item["ok"] for item in limits if item["role"] == REGRESSION),
    }
    district = tables["district"].query("fold == @COMBINED").pivot(
        index=["district", "horizon"], columns="model", values="mae_pp")
    change = district.candidate - district.baseline
    worse = [{"district": code, "horizon": int(horizon), "mae_change_pp": float(value)}
             for (code, horizon), value in change[change > DISTRICT_ALERT_PP].items()]
    return {"passed": all(rules.values()), "rules": rules, "combined": combined, "folds": limits,
            "worse_districts": worse}


def headline(tables):
    """The report's first line: how the 12-month |Bias| changed, the improvement sought first."""
    summary = tables["summary"].set_index(["fold", "horizon", "model"])
    present = list(dict.fromkeys(tables["summary"].fold))
    fold = COMBINED if COMBINED in present else present[0]
    scope = "선정 회차 합산" if fold == COMBINED else fold
    before = abs(summary.loc[(fold, 12, "baseline")].bias_pp)
    after = abs(summary.loc[(fold, 12, "candidate")].bias_pp)
    return f"12개월 |Bias| ({scope}): 기준 {before:.3f}%p → 후보 {after:.3f}%p (변화 {after - before:+.3f}%p)"


def reproduction(manifest, rows_by_fold):
    """Each fold baseline's own errors against the figures recorded when the panel was exported."""
    recorded = (manifest.get("baseline") or {}).get("folds", {})
    folds = {}
    for name, rows in rows_by_fold.items():
        if name not in recorded:
            continue
        found = rows[rows.model == "baseline"].assign(absolute=lambda r: r.error.abs()) \
            .groupby("horizon").absolute.mean()
        folds[name] = {str(item["horizon"]): {
            "manifest_mae_pp": item["mae_pp"], "measured_mae_pp": float(found[item["horizon"]]),
            "difference_pp": float(found[item["horizon"]] - item["mae_pp"])}
            for item in recorded[name]["metrics"]}
    if not folds:
        return None
    matches = all(abs(item["difference_pp"]) <= REPRODUCTION_TOLERANCE_PP
                  for horizons in folds.values() for item in horizons.values())
    return {"matches": matches, "tolerance_pp": REPRODUCTION_TOLERANCE_PP, "folds": folds}


def describe(path, artifact):
    return {"file": Path(path).name, "sha256": file_sha256(path), "model_version": model_version(artifact),
            "recipe": artifact.get("recipe"), "format": artifact_format(artifact),
            "cutoff": str(artifact["cutoff"])}


def load_folds(directory, folds, side):
    """{fold name: (path, artifact)}: one artifact per fold, all of the same model."""
    found = {}
    for fold in folds:
        path = fold_path(Path(directory), fold)
        artifact = load_artifact(path)
        if str(artifact["cutoff"]) != fold.cutoff:
            raise ValueError(f"The {side} artifact {path.name} has cutoff {artifact['cutoff']}; "
                             f"fold {fold.name} needs {fold.cutoff}")
        found[fold.name] = (path, artifact)
    first = next(iter(found.values()))[1]
    for name, (_, artifact) in found.items():
        different = [key for key in SAME_MODEL_KEYS if artifact.get(key) != first.get(key)]
        if different:
            raise ValueError(f"The {side} folds differ in {', '.join(different)} ({name}): "
                             "one model is judged across all folds")
    return found


def digest(artifacts):
    """One hash naming the whole set of fold artifacts."""
    lines = [f"{name}:{file_sha256(path)}" for name, (path, _) in artifacts.items()]
    return sha256("\n".join(lines).encode()).hexdigest()


def append_ledger(path, row):
    path = Path(path)
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=LEDGER_COLUMNS)
        if new:
            writer.writeheader()
        writer.writerow(row)


def compare(panel_directory, folds, baseline_dir, candidate_dir, output, extra_path=None, ledger=LEDGER,
            include_sparse=False):
    """Write the CSVs and report.json into ``output``; return the report."""
    folds = select_folds(folds) if isinstance(folds, str) else list(folds)
    output = Path(output)
    if (output / "report.json").exists():
        raise ValueError(f"Choose a new report directory: {output} already holds a report")
    sides = {"baseline": load_folds(baseline_dir, folds, "baseline"),
             "candidate": load_folds(candidate_dir, folds, "candidate")}
    panel = load_panel(panel_directory)
    late = [fold.name for fold in folds if panel.asof < pd.Period(fold.asof, freq="M")]
    if late:
        raise ValueError(f"The panel ({panel.asof}) ends before the as-of month of {', '.join(late)}")
    frame, extras = with_extra(panel, extra_path)

    warnings = list(extras.warnings)
    rows_by_fold, own_rows, excluded, sparse = {}, {}, {}, []
    for fold in folds:
        if include_sparse:
            positions = fold_rows(frame, fold, eligible=False)
            if len(positions):
                test = frame.iloc[positions].reset_index(drop=True)
                sparse.append(sparse_rows(test, {
                    side: predictions_for(artifacts[fold.name][1], test, panel.sequences.take(positions),
                                          extras.missing)
                    for side, artifacts in sides.items()}, fold))
            else:
                warnings.append(f"{fold.name}: 희소 면적군 행이 없음")
        positions = fold_rows(frame, fold)
        test = frame.iloc[positions].reset_index(drop=True)
        sequences = panel.sequences.take(positions)
        predictions = {side: predictions_for(artifacts[fold.name][1], test, sequences, extras.missing)
                       for side, artifacts in sides.items()}
        rows_by_fold[fold.name], excluded[fold.name] = score_rows(test, predictions, fold)
        # Reproduction looks at every row the baseline answers, whatever the candidate leaves out.
        own_rows[fold.name], _ = score_rows(test, {"baseline": predictions["baseline"]}, fold)
        for horizon, counts in excluded[fold.name].items():
            for side, count in counts["unanswered"].items():
                if count:
                    warnings.append(f"{fold.name} {horizon}개월: {side}이(가) 값을 내지 못한 {count}행을 "
                                    "모든 모델의 비교에서 제외")
    scored = pd.concat(rows_by_fold.values(), ignore_index=True)
    tables = metric_tables(scored)
    prices = {"price": price_table(scored), "price_by_band": price_table(scored, ("price_band",))}

    first = next(iter(sides["candidate"].values()))[1]
    used = [name for name in first["model"].features if name in extras.missing]
    for fold in folds:
        warnings += [f"{fold.name} {text}" for text in leak_warnings(frame, used, fold.cutoff)]
    for side, artifacts in sides.items():
        trained = {artifact.get("panel", {}).get("sha256") for _, artifact in artifacts.values()}
        if trained - {None, panel.sha256}:
            warnings.append(f"{side}은(는) 다른 패널로 학습한 산출물")
        if any(artifact.get("panel", {}).get("training_exclusions") is False for _, artifact in artifacts.values()):
            warnings.append(f"{side}은(는) 학습 제외를 적용하지 않은 패널로 학습함 (승격 불가)")
    if not panel.training_exclusions:
        warnings.append("학습 제외를 적용하지 않은 비교용 패널에서 평가")
    verdict = judge(tables) if {fold.name for fold in folds} == {fold.name for fold in FOLDS} else None
    repeated = reproduction(panel.manifest, own_rows)
    baseline = next(iter(sides["baseline"].values()))[1]
    if baseline.get("spec", getattr(baseline["model"], "spec", None)) != CURRENT_JOINT_CURVE_SPEC:
        warnings.append("기준선이 현행 JointCurve spec이 아님")
    recorded = (panel.manifest.get("baseline") or {}).get("folds", {})
    unrecorded = [fold.name for fold in folds if fold.name not in recorded]
    if unrecorded:
        warnings.append(f"패널에 기준 성능 기록이 없어 재현을 확인하지 못한 회차: {', '.join(unrecorded)}")
    if repeated and not repeated["matches"]:
        warnings.append("기준선 MAE가 패널 기록과 다름")
    report = {
        "headline": headline(tables),
        "folds": [fold.name for fold in folds],
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "panel": panel.info,
        **{side: {name: describe(path, artifact) for name, (path, artifact) in artifacts.items()}
           for side, artifacts in sides.items()},
        "candidate_digest": digest(sides["candidate"]),
        "metrics": tables["summary"].to_dict("records"), "rows": excluded, "verdict": verdict,
        "baseline_reproduction": repeated, "warnings": warnings,
    }
    output.mkdir(parents=True, exist_ok=True)
    tables = {**tables, **prices}
    if sparse:      # Reported apart: sparse rows are never part of the judged sample.
        tables["sparse"] = sparse_table(pd.concat(sparse, ignore_index=True))
    for name, table in tables.items():
        table.to_csv(output / f"{name}.csv", index=False)
    write_json(output / "report.json", report)
    result = "-" if verdict is None else "pass" if verdict["passed"] else "fail"
    append_ledger(ledger, {"run_at": report["run_at"], "candidate_sha256": report["candidate_digest"],
                           "recipe": first.get("recipe") or "format1", "folds": ";".join(report["folds"]),
                           "result": result})
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--panel", required=True, type=Path)
    parser.add_argument("--folds", default="all", help="selection, regression, all or F2023,F2025")
    parser.add_argument("--baseline-dir", required=True, type=Path)
    parser.add_argument("--candidate-dir", required=True, type=Path)
    parser.add_argument("--extra-features", type=Path)
    parser.add_argument("--include-sparse", action="store_true",
                        help="Also report the sparsely traded rows (sparse.csv); never judged")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    report = compare(args.panel, args.folds, args.baseline_dir, args.candidate_dir, args.output,
                     args.extra_features, ledger=LEDGER, include_sparse=args.include_sparse)
    print(report["headline"])
    print(pd.DataFrame(report["metrics"]).round(3).to_string(index=False))
    for warning in report["warnings"]:
        print(f"경고: {warning}")
    if report["baseline_reproduction"]:
        state = "통과" if report["baseline_reproduction"]["matches"] else "실패"
        print(f"기준선 재현 확인: {state}")
    if report["verdict"]:
        print(f"판정: {'합격' if report['verdict']['passed'] else '불합격'} {report['verdict']['rules']}")
        for item in report["verdict"]["worse_districts"]:
            print(f"  선정 합산 MAE 1%p 초과 악화: {item['district']} {item['horizon']}개월 "
                  f"(+{item['mae_change_pp']:.3f}%p)")
    else:
        print("판정 없음: 모든 회차를 실행해야 판정합니다.")
    print(f"Saved {args.output}")


if __name__ == "__main__":
    main()
