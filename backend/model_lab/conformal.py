"""Walk-forward split-conformal 80% intervals around a trained candidate (W6, plan-model-support 묶음 C).

    python -m model_lab.conformal --lab /audit --name W6_hl48 --base W2_hl48 [--min-rows 200]
    python -m model_lab.conformal --lab /audit --name W6_hl48 --base W2_hl48 --final

No retraining. For every fold the base candidate (candidates/<base>/<recipe>-<cutoff>.joblib) predicts the fold's
test rows (the rows model_lab.compare_models scores) and the residuals r = y - prediction (log growth, per horizon)
are saved to reports/<name>/residuals.parquet. The interval of fold k uses the residuals of the folds BEFORE k only
(never its own, which would leak the test): per horizon h the 10% and 90% quantiles a_h, b_h of those residuals,
q10 = prediction + a_h, q50 = prediction, q90 = prediction + b_h. The first fold has no earlier residuals, so it is
only wrapped (no quantiles) and the interval is judged on the later folds. A horizon with fewer than --min-rows
earlier residuals stops the run. The offsets are recorded in reports/<name>/conformal.json.

It then writes candidates/<name>/conformal-<cutoff>.joblib, compares <name> with the baseline exactly as
model_lab.experiment does (verdict report, ledger line) and writes reports/<name>/coverage_by_fold.csv.

--final (after the run above) wraps the base's service artifact (the one file candidates/<base>-<cutoff>.joblib)
with a_h, b_h from the residuals of ALL folds and writes candidates/<name>-<cutoff>.joblib, the file to promote.

The point prediction is never changed: before anything is written the tool compares predict() of the base and of
the wrapper on 100 random rows of each fold and stops on any difference.
"""
import argparse
from datetime import date
from pathlib import Path
import re

import numpy as np

from model_contract import (FORMAT, QUANTILES, SAME_MODEL_KEYS, artifact_format, artifact_horizons, load_artifact,
                            validate_artifact)

# Heavy tools (pandas, the panel, compare_models, ...) are imported inside the functions: the production service
# unpickles ConformalModel from this module and must not pull them in.

METHOD = "walk_forward_split_conformal"
DEFAULT_MIN_ROWS = 200
CHECK_ROWS = 100
LOWER, UPPER = QUANTILES[0], QUANTILES[2]
RESIDUAL_COLUMNS = ("fold", "horizon", "complex_id", "area_group", "month", "district", "y", "prediction",
                    "residual")


class ConformalModel:
    """A fitted model plus per-horizon residual offsets. predict() is the base's, untouched.

    ``offsets`` is {horizon: (a, b)}, the 10% and 90% residual quantiles, or None for a wrapper without intervals
    (``quantiles`` is then None and predict_quantiles refuses). The lower offset is capped at 0 and the upper one
    floored at 0 when applied, so q10 <= q50 <= q90 holds even if the earlier residuals were all of one sign.
    """

    def __init__(self, base, offsets=None):
        self.base = base
        self.features = list(base.features)
        self.input_kind = getattr(base, "input_kind", "tabular")
        self.horizons = tuple(artifact_horizons(base))
        self.sequence = getattr(base, "sequence", None)
        self.offsets = None if not offsets else {int(h): (float(a), float(b)) for h, (a, b) in offsets.items()}
        self.quantiles = QUANTILES if self.offsets else None

    def predict(self, table, months, sequence=None):
        if self.input_kind == "sequence":
            return self.base.predict(table, months, sequence=sequence)
        return self.base.predict(table, months=months)

    def predict_quantiles(self, table, months, sequence=None):
        """(len(table), len(months), 3): q10, q50, q90 log growth."""
        if self.offsets is None:
            raise ValueError("This wrapper has no interval offsets")
        months = [int(month) for month in months]
        lacking = [month for month in months if month not in self.offsets]
        if lacking:
            raise ValueError(f"No conformal offset for the horizon(s) {lacking}")
        growth = np.asarray(self.predict(table, months, sequence=sequence), dtype=float)
        lower = np.array([min(self.offsets[month][0], 0.0) for month in months])
        upper = np.array([max(self.offsets[month][1], 0.0) for month in months])
        return np.stack([growth + lower, growth, growth + upper], axis=2)


def pooled_offsets(residuals, horizons, min_rows, label):
    """{horizon: {"a", "b", "n"}} from the residual rows of the given table; every horizon needs ``min_rows``."""
    found = {}
    for horizon in horizons:
        values = residuals.loc[residuals.horizon == int(horizon), "residual"].to_numpy(float)
        values = values[np.isfinite(values)]
        if len(values) < min_rows:
            raise ValueError(f"{label}: only {len(values)} residuals for {int(horizon)} months "
                             f"(--min-rows {min_rows}); no interval is made")
        a, b = np.quantile(values, [LOWER, UPPER])
        found[int(horizon)] = {"a": float(a), "b": float(b), "n": int(len(values)),
                               "clipped": bool(a > 0 or b < 0)}
    return found


def fold_offsets(residuals, fold_names, horizons, min_rows):
    """{fold: None | {horizon: {"a", "b", "n"}}}: a fold's offsets come from the folds before it only."""
    result = {}
    for position, fold in enumerate(fold_names):
        if position == 0:
            result[fold] = None
            continue
        earlier = residuals[residuals.fold.isin(fold_names[:position])]
        result[fold] = pooled_offsets(earlier, horizons, min_rows, f"{fold}(앞선 회차 {', '.join(fold_names[:position])})")
    return result


def build_artifact(base, offsets, base_name, intervals=None, today=None):
    """The wrapper artifact of one base artifact. ``offsets`` {h: (a, b)} or None; ``intervals`` is recorded."""
    if artifact_format(base) != FORMAT:
        raise ValueError("Only a format 2 artifact can be wrapped")
    model = ConformalModel(base["model"], offsets)
    artifact = {
        "format": FORMAT, "model": model,
        "model_version": f"conformal@{base['cutoff']}-{(today or date.today()):%Y%m%d}",
        "recipe": "conformal",
        "spec": {"method": METHOD, "base_recipe": base["recipe"], "base_spec": base["spec"]},
        "features": list(model.features), "input_kind": model.input_kind,
        "sequence": model.sequence if model.input_kind == "sequence" else None,
        "horizons": list(model.horizons), "scope": list(base["scope"]), "cutoff": str(base["cutoff"]),
        "panel": dict(base["panel"]), "requires": dict(base["requires"]),
        "training": {"base": base_name, "base_training": base["training"],
                     "intervals": None if intervals is None else {str(h): dict(v) for h, v in intervals.items()}},
    }
    if model.quantiles is not None:
        artifact["quantiles"] = list(QUANTILES)
    if base.get("eligibility") is not None:
        artifact["eligibility"] = dict(base["eligibility"])
    return validate_artifact(artifact)


def as_offsets(intervals):
    return None if intervals is None else {h: (item["a"], item["b"]) for h, item in intervals.items()}


def check_point_predictions(base, wrapped, test, sequences, missing, answered, seed=0, count=CHECK_ROWS):
    """Stop unless base and wrapper give the very same point predictions on up to ``count`` random answered rows."""
    from model_lab.compare_models import predictions_for

    usable = np.flatnonzero(answered)
    if not len(usable):
        raise ValueError("No row the base model answers to check the point predictions on")
    chosen = np.sort(np.random.default_rng(seed).choice(usable, min(count, len(usable)), replace=False))
    sample, batch = test.iloc[chosen].reset_index(drop=True), sequences.take(chosen)
    before = predictions_for(base, sample, batch, missing)
    after = predictions_for(wrapped, sample, batch, missing)
    if not np.array_equal(before, after, equal_nan=True):
        raise ValueError("The wrapper changes the point predictions of the base model; stopped")
    return int(len(chosen))


def fold_residuals(frame, sequences, extras, panel, folds, artifacts, horizons):
    """(residual table, {fold: (test rows, sequences, answered mask)}) of the rows compare_models scores."""
    import pandas as pd

    from model_lab.compare_models import fold_rows, predictions_for, score_rows

    parts, tests = [], {}
    for fold in folds:
        positions = fold_rows(frame, fold)
        test = frame.iloc[positions].reset_index(drop=True)
        batch = sequences.take(positions)
        prediction = predictions_for(artifacts[fold.name][1], test, batch, extras.missing)
        tests[fold.name] = (test, batch, np.isfinite(prediction).all(axis=1))
        rows, _ = score_rows(test, {"candidate": prediction}, fold, horizons=horizons, panel_asof=panel.asof)
        rows = rows[rows.model == "candidate"].reset_index(drop=True)
        table = pd.DataFrame({
            "fold": rows.fold.to_numpy(), "horizon": rows.horizon.to_numpy(int),
            "complex_id": rows.complex_id, "area_group": rows.area_group, "month": rows.month.astype(str),
            "district": rows.district, "y": rows.y.to_numpy(float), "prediction": rows.prediction.to_numpy(float)})
        for column in ("complex_id", "area_group"):
            table[column] = table[column].map(
                lambda v: None if v is None or (isinstance(v, float) and np.isnan(v)) else str(v))
        table["residual"] = table.y - table.prediction
        parts.append(table.loc[:, list(RESIDUAL_COLUMNS)])
    return pd.concat(parts, ignore_index=True), tests


def coverage_table(summary, with_intervals):
    """Per fold and horizon the candidate's 80% coverage, then the pooled rows of the folds with intervals."""
    import pandas as pd

    candidate = summary[(summary.model == "candidate") & summary.fold.isin(with_intervals)]
    table = candidate.loc[:, ["fold", "horizon", "n", "coverage_80_pct"]].copy()
    pooled = []
    for horizon, group in candidate.dropna(subset=["coverage_80_pct"]).groupby("horizon"):
        weight = group.n.to_numpy(float)
        pooled.append({"fold": f"{with_intervals[0]}-{with_intervals[-1]}", "horizon": horizon,
                       "n": int(weight.sum()),
                       "coverage_80_pct": float(np.average(group.coverage_80_pct, weights=weight))})
    return pd.concat([table, pd.DataFrame(pooled, columns=table.columns)], ignore_index=True)


def lab_setup(lab, base, panel_directory):
    """(lab, panel dir, base dir, folds, base artifacts per fold, panel, frame, extras, extra paths)."""
    from model_lab.compare_models import load_folds
    from model_lab.ensemble import member_extras
    from model_lab.experiment import PANEL
    from model_lab.folds import SHORT_FOLDS, fold_path, folds_for_horizons
    from model_lab.panel import load_panel, with_extra
    import pandas as pd

    lab = Path(lab)
    panel_directory = Path(panel_directory) if panel_directory else lab / PANEL
    base_directory = lab / "candidates" / base
    if not base_directory.is_dir():
        raise ValueError(f"No base candidate directory: {base_directory}")
    probe = load_artifact(fold_path(base_directory, SHORT_FOLDS[0]))
    horizons = artifact_horizons(probe)
    folds = list(folds_for_horizons(horizons))
    artifacts = load_folds(base_directory, folds, "base")
    panel = load_panel(panel_directory)
    late = [fold.name for fold in folds if panel.asof < pd.Period(fold.asof, freq="M")]
    if late:
        raise ValueError(f"The panel ({panel.asof}) ends before the as-of month of {', '.join(late)}")
    extra = member_extras(lab, [base])
    frame, extras = with_extra(panel, extra or None)
    return lab, panel_directory, folds, horizons, artifacts, panel, frame, extras, extra


def run(lab, name, base, min_rows=DEFAULT_MIN_ROWS, panel_directory=None, log=print):
    """Residuals, per-fold wrappers and their comparison. Returns the report."""
    from model_lab.compare_models import compare
    from model_lab.experiment import BASELINE, write_json
    from model_lab.summarize import verdict_text
    from model_lab.train_candidate import save_artifact
    import pandas as pd
    import shutil

    lab = Path(lab)
    output = lab / "candidates" / name
    report_directory = lab / "reports" / name
    if output.exists() or (report_directory / "report.json").exists():
        raise ValueError(f"{name} already has candidates or a report; choose a new --name")
    lab, panel_directory, folds, horizons, artifacts, panel, frame, extras, extra = lab_setup(
        lab, base, panel_directory)
    log(f"{name}: {base}의 {len(folds)}개 회차 시험 행을 예측해 잔차를 만듭니다 (재학습 없음).")
    residuals, tests = fold_residuals(frame, panel.sequences, extras, panel, folds, artifacts, horizons)
    names = [fold.name for fold in folds]
    offsets = fold_offsets(residuals, names, horizons, min_rows)

    partial = output.with_name(output.name + ".partial")
    if partial.exists():
        shutil.rmtree(partial)
    checked = {}
    for fold in folds:
        base_artifact = artifacts[fold.name][1]
        wrapped = build_artifact(base_artifact, as_offsets(offsets[fold.name]), base, offsets[fold.name])
        test, batch, answered = tests[fold.name]
        checked[fold.name] = check_point_predictions(base_artifact, wrapped, test, batch, extras.missing, answered)
        save_artifact(wrapped, partial / f"conformal-{fold.cutoff}.joblib")
        state = "구간 없음(앞선 회차 없음)" if offsets[fold.name] is None else \
            f"구간 {', '.join(f'{h}m {v['a']:+.4f}/{v['b']:+.4f}(n={v['n']})' for h, v in offsets[fold.name].items())}"
        log(f"  {fold.name}: 점 예측 {checked[fold.name]}행 동일, {state}")

    report_directory.mkdir(parents=True, exist_ok=True)
    residuals.to_parquet(report_directory / "residuals.parquet", index=False)
    with_intervals = [fold for fold in names if offsets[fold] is not None]
    write_json(report_directory / "conformal.json", {
        "method": METHOD, "name": name, "base": base, "quantiles": list(QUANTILES), "min_rows": int(min_rows),
        "folds": names, "judged_folds": with_intervals,
        "note": f"{names[0]} has no earlier folds, so it has no interval; the interval is judged on "
                f"{', '.join(with_intervals)}",
        "residuals": {fold: {str(int(h)): int(n) for h, n in group.groupby("horizon").size().items()}
                      for fold, group in residuals.groupby("fold")},
        "point_check_rows": checked, "intervals": offsets})
    partial.rename(output)
    spec_path = lab / "experiments" / "specs" / f"{name}.json"
    write_json(spec_path, {"recipe": "conformal", "base": base})
    write_json(spec_path.with_suffix(".run.json"), {"recipe": "conformal", "base": base,
                                                    "extra": [{"path": str(path)} for path in extra]})
    report = compare(panel_directory, folds, lab / "candidates" / BASELINE, output, report_directory,
                     extra or None, ledger=lab / "experiments" / "ledger.csv")
    summary = pd.read_csv(report_directory / "summary.csv", dtype={"fold": str})
    coverage = coverage_table(summary, with_intervals)
    coverage.to_csv(report_directory / "coverage_by_fold.csv", index=False)
    log(f"== {name}: {base} + 컨포멀 구간")
    log(report["headline"])
    log(f"판정: {verdict_text(report.get('verdict'))}")
    log(f"80% 구간 포함률(%): 회차 {', '.join(with_intervals)}만 구간이 있습니다 ({names[0]}는 구간 없음).")
    log(coverage.round(1).to_string(index=False))
    return report


def run_final(lab, name, base, min_rows=DEFAULT_MIN_ROWS, panel_directory=None, log=print):
    """The service artifact wrapped with the offsets of every fold's residuals."""
    import pandas as pd

    from model_lab.compare_models import fold_rows, predictions_for
    from model_lab.experiment import read_json, write_json
    from model_lab.train_candidate import save_artifact

    lab = Path(lab)
    report_directory = lab / "reports" / name
    residual_path = report_directory / "residuals.parquet"
    if not residual_path.exists():
        raise ValueError(f"{residual_path} is missing: run the tool without --final first")
    found = sorted((lab / "candidates").glob(f"{base}-*.joblib"))
    if len(found) != 1:
        raise ValueError(f"--final needs exactly one service artifact {lab / 'candidates'}/{base}-<cutoff>.joblib, "
                         f"found {len(found)}")
    lab, panel_directory, folds, horizons, artifacts, panel, frame, extras, _ = lab_setup(
        lab, base, panel_directory)
    service = load_artifact(found[0])
    first = next(iter(artifacts.values()))[1]
    different = [key for key in SAME_MODEL_KEYS if service[key] != first[key]]
    if different:
        raise ValueError(f"The service artifact differs from the {base} fold artifacts in: {', '.join(different)}")
    output = lab / "candidates" / f"{name}-{service['cutoff']}.joblib"
    if output.exists():
        raise ValueError(f"{output} already exists; choose a new --name")
    residuals = pd.read_parquet(residual_path)
    names = [fold.name for fold in folds]
    if set(residuals.fold) != set(names):
        raise ValueError(f"{residual_path.name} holds the folds {sorted(set(residuals.fold))}, expected {names}")
    intervals = pooled_offsets(residuals, horizons, min_rows, "final(전체 회차)")
    wrapped = build_artifact(service, as_offsets(intervals), base, intervals)
    last = folds[-1]
    positions = fold_rows(frame, last)
    test, batch = frame.iloc[positions].reset_index(drop=True), panel.sequences.take(positions)
    answered = np.isfinite(predictions_for(service, test, batch, extras.missing)).all(axis=1)
    checked = check_point_predictions(service, wrapped, test, batch, extras.missing, answered)
    save_artifact(wrapped, output)
    path = report_directory / "conformal.json"
    record = read_json(path) if path.exists() else {}
    record["final"] = {"file": output.name, "folds": names, "point_check_rows": checked,
                       "intervals": {str(h): v for h, v in intervals.items()}}
    write_json(path, record)
    log(f"{name}: 서비스 산출물 {output} (전체 {len(names)}개 회차 잔차, 점 예측 {checked}행 동일)")
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lab", required=True, type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--final", action="store_true",
                        help="wrap the base service artifact with the residuals of all folds (after the first run)")
    parser.add_argument("--min-rows", type=int, default=DEFAULT_MIN_ROWS,
                        help="fewest residuals per horizon an interval may rest on (default %(default)s)")
    parser.add_argument("--panel", type=Path, help="default: <lab>/panel-2026-11")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", args.name):
        parser.error("--name may hold letters, digits, _ . - only")
    if args.min_rows < 1:
        parser.error("--min-rows must be 1 or more")
    try:
        if args.final:
            return run_final(args.lab, args.name, args.base, args.min_rows, args.panel)
        return run(args.lab, args.name, args.base, args.min_rows, args.panel)
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    # Import the module under its own name so that ConformalModel is pickled as model_lab.conformal.ConformalModel
    # (a class defined in __main__ could not be loaded by the service).
    from model_lab.conformal import main as _main

    _main()
