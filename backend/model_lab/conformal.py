"""Walk-forward split-conformal 80% intervals around a trained candidate (W6, plan-model-support 묶음 C).

    python -m model_lab.conformal --lab /audit --name W6_hl48 --base W2_hl48 [--min-rows 200]
    python -m model_lab.conformal --lab /audit --name W6_hl48 --base W2_hl48 --final

No retraining. For every fold the base candidate (candidates/<base>/<recipe>-<cutoff>.joblib) predicts the fold's
test rows (the rows model_lab.compare_models scores) and the residuals r = y - prediction (log growth, per horizon)
are saved to reports/<name>/residuals.parquet (every row, nothing is dropped there). The interval of fold k uses
the residuals of the folds BEFORE k only (never its own, which would leak the test), and of those only the rows
whose target was already known at the training time of fold k: the training maturity rule of model_lab.folds,
month + h + 2 <= cutoff_k (the embargo). Per horizon h the 10% and 90% quantiles a_h, b_h of those residuals give
q10 = prediction + a_h, q50 = prediction, q90 = prediction + b_h.

So F2021 (no earlier fold) and F2022 (its 12-month targets are not known yet at 2022-04) have no interval: a fold
with any horizon short of --min-rows known residuals is only wrapped (no quantiles), because the comparison needs
every horizon of a fold to carry quantiles. The interval is judged, and coverage_by_fold.csv pooled, on the folds
that have one (F2023..F2025 on the real schedule); fewer than two such folds stops the run before anything is
written. The offsets, the rows used and the rows embargoed per fold and horizon are recorded in
reports/<name>/conformal.json.

It then writes candidates/<name>/conformal-<cutoff>.joblib, compares <name> with the baseline exactly as
model_lab.experiment does (verdict report, ledger line) and writes reports/<name>/coverage_by_fold.csv.

--final (after the run above) wraps the base's service artifact (the one file candidates/<base>-<cutoff>.joblib)
with a_h, b_h from the residuals of ALL folds whose target is known at the service cutoff (same rule) and writes
candidates/<name>-<cutoff>.joblib, the file to promote. Every horizon needs --min-rows of them here.

The point prediction is never changed: before anything is written the tool compares predict() of the base and of
the wrapper on 100 random rows of each fold and stops on any difference.
"""
import argparse
from datetime import date
from pathlib import Path
import re

import numpy as np

from model_contract import (FORMAT, QUANTILES, SAME_MODEL_KEYS, artifact_format, artifact_horizon_sources,
                            artifact_horizons, load_artifact, validate_artifact)

# Heavy tools (pandas, the panel, compare_models, ...) are imported inside the functions: the production service
# unpickles ConformalModel from this module and must not pull them in.

METHOD = "walk_forward_split_conformal"
DEFAULT_MIN_ROWS = 200
MIN_JUDGED_FOLDS = 2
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

    def __init__(self, base, offsets=None, horizon_sources=None):
        self.base = base
        self.features = list(base.features)
        self.input_kind = getattr(base, "input_kind", "tabular")
        self.horizons = tuple(artifact_horizons(base))
        self.sequence = getattr(base, "sequence", None)
        self.offsets = None if not offsets else {int(h): (float(a), float(b)) for h, (a, b) in offsets.items()}
        self.quantiles = QUANTILES if self.offsets else None
        self._horizon_sources = dict(horizon_sources) if horizon_sources is not None else None

    @property
    def spec(self):
        """The base model's spec: inference.served_horizons reads its ``eligibility`` (a W5 + mid base keeps its
        sparse rows' short horizons and drops their mid ones, contract-mid-horizons §3-2)."""
        spec = getattr(self.base, "spec", None)
        return spec if isinstance(spec, dict) else {}

    @property
    def horizon_sources(self):
        if getattr(self, "_horizon_sources", None) is not None:
            return dict(self._horizon_sources)
        return artifact_horizon_sources(self.base)

    @property
    def short_model(self):
        from joint_model import JointCurve

        if isinstance(self.base, JointCurve):
            return self.base
        return getattr(self.base, "short_model", None)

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


def known_residuals(residuals, cutoff):
    """The residual rows whose target is known at ``cutoff``: month + horizon + 2 <= cutoff (the maturity rule of
    the training data in model_lab.folds), so nothing a model trained at ``cutoff`` could not have seen is used."""
    import pandas as pd

    months = pd.PeriodIndex(residuals.month, freq="M").asi8
    known = months + residuals.horizon.to_numpy(int) + 2 <= pd.Period(cutoff, freq="M").ordinal
    return residuals[known]


def embargo_counts(residuals, folds, horizons):
    """{fold: {horizon: {"available", "embargoed", "used"}}}: rows of the earlier folds, the ones not yet known at
    the fold's cutoff, and the finite known ones an interval would rest on."""
    counts = {}
    for position, fold in enumerate(folds):
        earlier = residuals[residuals.fold.isin([item.name for item in folds[:position]])]
        known = known_residuals(earlier, fold.cutoff)
        counts[fold.name] = {}
        for horizon in horizons:
            available = int((earlier.horizon == int(horizon)).sum())
            used = int(np.isfinite(known.loc[known.horizon == int(horizon), "residual"].to_numpy(float)).sum())
            counts[fold.name][int(horizon)] = {
                "available": available, "embargoed": available - int((known.horizon == int(horizon)).sum()),
                "used": used}
    return counts


def no_interval_reason(counts, min_rows):
    """Why a fold has no interval (None when it has one); ``counts`` is the fold's entry of embargo_counts."""
    if not any(item["available"] for item in counts.values()):
        return "앞선 회차 없음"
    short = {horizon: item["used"] for horizon, item in counts.items() if item["used"] < min_rows}
    if not short:
        return None
    return (f"학습 시점까지 알려진 {', '.join(f'{h}개월 잔차 {n}행' for h, n in short.items())} < {min_rows}")


def fold_offsets(residuals, folds, horizons, min_rows):
    """{fold name: None | {horizon: {"a", "b", "n", "clipped"}}} for the ``Fold`` objects in time order.

    A fold's offsets come from the residuals of the folds before it that were known at its cutoff. A fold with
    any horizon short of ``min_rows`` of them gets None (no interval; the reason is in embargo_counts and
    no_interval_reason): compare_models needs quantiles for every horizon of a fold or for none."""
    counts = embargo_counts(residuals, folds, horizons)
    result = {}
    for position, fold in enumerate(folds):
        if no_interval_reason(counts[fold.name], min_rows):
            result[fold.name] = None
            continue
        earlier = residuals[residuals.fold.isin([item.name for item in folds[:position]])]
        result[fold.name] = pooled_offsets(known_residuals(earlier, fold.cutoff), horizons, min_rows, fold.name)
    return result


def build_artifact(base, offsets, base_name, intervals=None, today=None):
    """The wrapper artifact of one base artifact. ``offsets`` {h: (a, b)} or None; ``intervals`` is recorded."""
    if artifact_format(base) != FORMAT:
        raise ValueError("Only a format 2 artifact can be wrapped")
    sources = artifact_horizon_sources(base)
    model = ConformalModel(base["model"], offsets, horizon_sources=sources)
    artifact = {
        "format": FORMAT, "model": model,
        "model_version": f"conformal@{base['cutoff']}-{(today or date.today()):%Y%m%d}",
        "recipe": "conformal",
        "spec": {"method": METHOD, "base_recipe": base["recipe"], "base_spec": base["spec"]},
        "features": list(model.features), "input_kind": model.input_kind,
        "sequence": model.sequence if model.input_kind == "sequence" else None,
        "horizons": list(model.horizons), "horizon_sources": sources,
        "scope": list(base["scope"]), "cutoff": str(base["cutoff"]),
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
        tests[fold.name] = (test, batch, np.isfinite(prediction).any(axis=1))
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


def run(lab, name, base, min_rows=DEFAULT_MIN_ROWS, panel_directory=None, log=print, baseline=None):
    """Residuals, per-fold wrappers and their comparison with ``candidates/<baseline>`` (default joint_curve; W7
    compares a 24-month base with a 24-month baseline). Returns the report."""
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
    baseline_directory = lab / "candidates" / (baseline or BASELINE)
    if not baseline_directory.is_dir():
        raise ValueError(f"No baseline candidate directory: {baseline_directory} (the tool trains no baseline)")
    lab, panel_directory, folds, horizons, artifacts, panel, frame, extras, extra = lab_setup(
        lab, base, panel_directory)
    log(f"{name}: {base}의 {len(folds)}개 회차 시험 행을 예측해 잔차를 만듭니다 (재학습 없음).")
    residuals, tests = fold_residuals(frame, panel.sequences, extras, panel, folds, artifacts, horizons)
    names = [fold.name for fold in folds]
    counts = embargo_counts(residuals, folds, horizons)
    reasons = {fold: no_interval_reason(counts[fold], min_rows) for fold in names}
    offsets = fold_offsets(residuals, folds, horizons, min_rows)
    with_intervals = [fold for fold in names if offsets[fold] is not None]
    without = [fold for fold in names if offsets[fold] is None]
    if len(with_intervals) < MIN_JUDGED_FOLDS:
        raise ValueError(
            f"Only {len(with_intervals)} fold(s) can have an interval, {MIN_JUDGED_FOLDS} are needed to judge it "
            f"(--min-rows {min_rows}); nothing is written. "
            + "; ".join(f"{fold}: {reasons[fold]}" for fold in without))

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
        state = f"구간 없음({reasons[fold.name]})" if offsets[fold.name] is None else \
            f"구간 {', '.join(f'{h}m {v['a']:+.4f}/{v['b']:+.4f}(n={v['n']})' for h, v in offsets[fold.name].items())}"
        log(f"  {fold.name}: 점 예측 {checked[fold.name]}행 동일, {state}")

    report_directory.mkdir(parents=True, exist_ok=True)
    residuals.to_parquet(report_directory / "residuals.parquet", index=False)
    write_json(report_directory / "conformal.json", {
        "method": METHOD, "name": name, "base": base, "quantiles": list(QUANTILES), "min_rows": int(min_rows),
        "embargo": "a residual row counts for fold k only when month + h + 2 <= cutoff of k "
                   "(the training maturity rule)",
        "folds": names, "judged_folds": with_intervals, "no_interval": {fold: reasons[fold] for fold in without},
        "note": f"{', '.join(without)} have no interval (no earlier fold, or too few residuals known at their "
                f"cutoff); the interval is judged on {', '.join(with_intervals)}",
        "embargo_rows": {fold: {str(h): item for h, item in counts[fold].items()} for fold in names},
        "residuals": {fold: {str(int(h)): int(n) for h, n in group.groupby("horizon").size().items()}
                      for fold, group in residuals.groupby("fold")},
        "point_check_rows": checked, "intervals": offsets})
    partial.rename(output)
    spec_path = lab / "experiments" / "specs" / f"{name}.json"
    # The default baseline leaves the records as they were; another one is recorded.
    named = {"baseline": baseline} if baseline and baseline != BASELINE else {}
    write_json(spec_path, {"recipe": "conformal", "base": base, **named})
    write_json(spec_path.with_suffix(".run.json"), {"recipe": "conformal", "base": base, **named,
                                                    "extra": [{"path": str(path)} for path in extra]})
    # A base that opens sparse rows keeps them open, so its promotion needs the sparse verdict as well.
    opens_sparse = any((artifact.get("eligibility") or {}).get("min_count12") == 1
                       for _, artifact in artifacts.values())
    report = compare(panel_directory, folds, baseline_directory, output, report_directory,
                     extra or None, ledger=lab / "experiments" / "ledger.csv", include_sparse=opens_sparse)
    summary = pd.read_csv(report_directory / "summary.csv", dtype={"fold": str})
    coverage = coverage_table(summary, with_intervals)
    coverage.to_csv(report_directory / "coverage_by_fold.csv", index=False)
    log(f"== {name}: {base} + 컨포멀 구간")
    log(report["headline"])
    log(f"판정: {verdict_text(report.get('verdict'))}")
    log(f"80% 구간 포함률(%): 회차 {', '.join(with_intervals)}만 구간이 있습니다 (구간 없음: {', '.join(without)}).")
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
    known = known_residuals(residuals, service["cutoff"])
    intervals = pooled_offsets(known, horizons, min_rows, f"final(전체 회차, {service['cutoff']}까지 알려진 잔차)")
    wrapped = build_artifact(service, as_offsets(intervals), base, intervals)
    last = folds[-1]
    positions = fold_rows(frame, last)
    test, batch = frame.iloc[positions].reset_index(drop=True), panel.sequences.take(positions)
    answered = np.isfinite(predictions_for(service, test, batch, extras.missing)).any(axis=1)
    checked = check_point_predictions(service, wrapped, test, batch, extras.missing, answered)
    save_artifact(wrapped, output)
    path = report_directory / "conformal.json"
    record = read_json(path) if path.exists() else {}
    record["final"] = {"file": output.name, "folds": names, "point_check_rows": checked,
                       "service_cutoff": str(service["cutoff"]),
                       "embargoed": {str(int(h)): int((residuals.horizon == int(h)).sum()
                                                      - (known.horizon == int(h)).sum()) for h in horizons},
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
    parser.add_argument("--baseline", default="joint_curve",
                        help="candidates/<NAME> the wrapped base is compared with (default %(default)s)")
    args = parser.parse_args(argv)
    for value in (args.name, args.baseline):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
            parser.error("--name and --baseline may hold letters, digits, _ . - only")
    if args.min_rows < 1:
        parser.error("--min-rows must be 1 or more")
    try:
        if args.final:
            return run_final(args.lab, args.name, args.base, args.min_rows, args.panel)
        return run(args.lab, args.name, args.base, args.min_rows, args.panel, baseline=args.baseline)
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    # Import the module under its own name so that ConformalModel is pickled as model_lab.conformal.ConformalModel
    # (a class defined in __main__ could not be loaded by the service).
    from model_lab.conformal import main as _main

    _main()
