"""Same values check of a W5 + mid combined candidate (contract-mid-horizons §8 (c)), without the database.

    python -m model_lab.same_values --lab /audit --combined A_12_24_sparse --short W5_hl48_sparse \\
        --mid A_12_24 [--folds all] [--panel /audit/panel-2026-11] [--output reports/A_12_24_sparse/same_values.json]

For every fold the three candidates have (candidates/<name>/<recipe>-<cutoff>.joblib), it predicts the fold's test
rows that the combined candidate serves (count12 >= its min_count12) and compares, horizon by horizon:

| horizon | rows                           | the combined candidate must equal                                      |
|---------|--------------------------------|------------------------------------------------------------------------|
| 3, 6    | every served row               | --short (curve)                                                        |
| 12      | mid-eligible rows (count12>=3) | --short curve 12 if the combined serves "curve", --mid direct 12 if "direct" |
| 24      | mid-eligible rows              | --mid direct 24                                                        |

The values are compared as arrays (np.array_equal), not as report MAEs: a 12-month curve value is trained with
the sparse rows, so its scored rows differ from A_12_24's. "direct 12" of --mid is read through predict_sources,
because A_12_24 itself serves the curve 12 months by default. It also checks that the served output
(inference.predict_panel) of the combined candidate is NaN exactly on the sparse rows' mid horizons.

A fold a reference lacks (--short is a 5-fold joint_curve: F2018..F2020 have no artifact) is reported as skipped.
The exit code is 1 when any compared horizon differs. The report is written to --output (refused if it exists).
"""
import argparse
import json
from pathlib import Path

import numpy as np

from feature_registry import add_aliases
from inference import feature_table, predict_panel
from model_contract import SHORT_GROUP_MAX, SHORT_HORIZONS, artifact_horizon_sources, artifact_horizons, \
    eligibility_of, load_artifact
from model_lab.folds import fold_path, folds_for_horizons, select_folds
from model_lab.panel import load_panel, rejected_rows, with_extra

PANEL = "panel-2026-11"


def source_values(artifact, table):
    """{("curve" | "direct", horizon): (n,) log growth} the artifact's model can give on ``table``."""
    model = artifact["model"]
    model = model if callable(getattr(model, "predict_sources", None)) else getattr(model, "base", model)
    values = {}
    if callable(getattr(model, "predict_sources", None)):
        sources = model.predict_sources(table)
        for column, horizon in enumerate(SHORT_HORIZONS):
            values[("curve", horizon)] = np.asarray(sources["curve"], dtype=float)[:, column]
        for column, horizon in enumerate(model.mid_horizons):
            values[("direct", int(horizon))] = np.asarray(sources["direct"], dtype=float)[:, column]
        return values
    horizons = artifact_horizons(artifact)
    raw = np.asarray(model.predict(table, months=list(horizons)), dtype=float)
    sources = artifact_horizon_sources(artifact)
    for column, horizon in enumerate(horizons):
        values[(sources[str(horizon)], int(horizon))] = raw[:, column]
    return values


def compare_arrays(found, expected):
    equal = bool(np.array_equal(found, expected, equal_nan=True))
    both = np.isfinite(found) & np.isfinite(expected)
    gap = float(np.max(np.abs(found[both] - expected[both]))) if both.any() else 0.0
    return {"rows": int(len(found)), "equal": equal, "max_abs_diff": gap}


def check_fold(fold, frame, extras, artifacts):
    """The check of one fold; ``artifacts`` maps role ("combined", "short", "mid") to an artifact or None."""
    combined = artifacts["combined"]
    min_count12, mid_min_count12 = eligibility_of(combined)
    model = combined["model"]
    count12 = frame.count12.to_numpy(float)
    chosen = frame.month.between(fold.first, fold.last).to_numpy() & (count12 >= min_count12)
    chosen &= ~rejected_rows(frame, model.features, extras.missing)
    test = add_aliases(frame.loc[chosen].reset_index(drop=True))
    table = feature_table(model, test)
    mid_rows = test.count12.to_numpy(float) >= mid_min_count12
    served = predict_panel(model, test, require_finite=False)
    horizons = artifact_horizons(combined)
    mine = source_values(combined, table)
    sources = artifact_horizon_sources(combined)
    references = {}
    result = {"rows": int(len(test)), "sparse_rows": int((~mid_rows).sum()), "horizons": {}}
    for column, horizon in enumerate(horizons):
        short_group = horizon <= SHORT_GROUP_MAX
        rows = np.ones(len(test), dtype=bool) if short_group else mid_rows
        source = sources[str(horizon)]
        role = "short" if source == "curve" else "mid"
        item = {"source": source, "reference": role}
        served_ok = np.array_equal(served[rows, column], mine[(source, horizon)][rows])
        unserved_ok = bool(np.isnan(served[~rows, column]).all()) and bool(np.isfinite(served[rows, column]).all())
        item["served_matches_source"] = bool(served_ok)
        item["sparse_mid_is_nan"] = unserved_ok
        reference = artifacts[role]
        if reference is None:
            item.update({"skipped": f"--{role} has no artifact for {fold.name}"})
        else:
            if role not in references:
                references[role] = source_values(reference, feature_table(reference["model"], test))
            values = references[role]
            if (source, horizon) not in values:
                raise ValueError(f"--{role} gives no {source} {horizon}-month value for {fold.name}")
            else:
                item.update(compare_arrays(mine[(source, horizon)][rows], values[(source, horizon)][rows]))
        item["ok"] = bool(served_ok and unserved_ok and item.get("equal", True))
        result["horizons"][str(horizon)] = item
    return result


def optional_artifact(directory, fold):
    directory = Path(directory)
    if not any(directory.glob(f"*-{fold.cutoff}.joblib")):
        return None
    return load_artifact(fold_path(directory, fold))


def run(lab, combined, short, mid, folds="all", panel_directory=None, extra=None):
    """The report of the module docstring as a dict."""
    from model_lab.ensemble import member_extras

    lab = Path(lab)
    directory = {"combined": lab / "candidates" / combined, "short": lab / "candidates" / short,
                 "mid": lab / "candidates" / mid}
    for role, path in directory.items():
        if not path.is_dir():
            raise ValueError(f"No --{role} candidate directory: {path}")
    panel = load_panel(Path(panel_directory) if panel_directory else lab / PANEL)
    extra = list(extra) if extra else member_extras(lab, [combined, short, mid])
    frame, extras = with_extra(panel, extra or None)
    probe = None
    if folds == "all":
        for fold in folds_for_horizons((3, 6, 12, 24)):
            probe = optional_artifact(directory["combined"], fold)
            if probe is not None:
                break
        if probe is None:
            raise ValueError(f"No fold artifact in {directory['combined']}")
        chosen = list(folds_for_horizons(artifact_horizons(probe)))
    else:
        chosen = select_folds(folds)
    report = {"combined": combined, "short": short, "mid": mid, "panel": panel.info, "folds": {}}
    for fold in chosen:
        artifacts = {role: optional_artifact(path, fold) for role, path in directory.items()}
        if artifacts["combined"] is None:
            raise ValueError(f"{directory['combined']} has no artifact for {fold.name}")
        report["folds"][fold.name] = check_fold(fold, frame, extras, artifacts)
    report["passed"] = all(item["ok"] for fold in report["folds"].values() for item in fold["horizons"].values())
    return report


def lines(report):
    yield f"{report['combined']} vs short={report['short']}, mid={report['mid']}"
    for name, fold in report["folds"].items():
        for horizon, item in fold["horizons"].items():
            state = "skip" if "skipped" in item else ("같음" if item["ok"] else "다름")
            detail = item.get("skipped") or f"rows {item['rows']}, max |diff| {item['max_abs_diff']:.3g}"
            yield (f"  {name} {horizon:>2}m {item['source']:<6} vs --{item['reference']:<5} {state}: {detail}"
                   f" (served={item['served_matches_source']}, sparse mid NaN={item['sparse_mid_is_nan']})")
    yield f"판정: {'모두 같음' if report['passed'] else '다른 값 있음'}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lab", required=True, type=Path)
    parser.add_argument("--combined", required=True, help="the W5 + mid candidate, e.g. A_12_24_sparse")
    parser.add_argument("--short", required=True, help="the W5 candidate (3/6 months, curve 12), e.g. W5_hl48_sparse")
    parser.add_argument("--mid", required=True, help="the Plan A candidate (direct 12/24 months), e.g. A_12_24")
    parser.add_argument("--folds", default="all", help="all (the combined candidate's folds) or F2021,F2025")
    parser.add_argument("--panel", type=Path, help=f"default: <lab>/{PANEL}")
    parser.add_argument("--extra", nargs="+", type=Path, help="extra-feature CSVs (default: the run.json files)")
    parser.add_argument("--output", type=Path, help="default: <lab>/reports/<combined>/same_values.json")
    args = parser.parse_args(argv)
    output = args.output or args.lab / "reports" / args.combined / "same_values.json"
    if output.exists():
        parser.error(f"{output} exists; choose a new --output")
    try:
        if args.folds != "all":
            select_folds(args.folds)
        report = run(args.lab, args.combined, args.short, args.mid, args.folds, args.panel, args.extra)
    except ValueError as error:
        parser.error(str(error))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for line in lines(report):
        print(line)
    print(f"Saved {output}")
    if not report["passed"]:
        raise SystemExit(1)
    return report


if __name__ == "__main__":
    main()
