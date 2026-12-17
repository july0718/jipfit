"""Train a candidate artifact (format 2) from an exported panel, without the database.

    python -m model_lab.train_candidate --panel DIR --recipe joint_curve --spec models/joint_curve.spec.json \\
        --folds all [--extra-features x.csv] --output candidates/x
    python -m model_lab.train_candidate ... --cutoff 2026-11 --output candidates/x-2026-11.joblib

--folds trains one artifact per evaluation fold into the output directory (<recipe>-<cutoff>.joblib);
--cutoff trains a single artifact, e.g. the one to serve.

The spec file holds the recipe's settings. An optional "features" list in it chooses the table columns; without
it the recipe's default features and every column of --extra-features are used.
"""
import argparse
from datetime import date
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from districts import DISTRICTS
from feature_registry import CORE_NAMES, leak_warnings
from inference import MODEL_PATH, predict_panel
from joint_model import HORIZONS, available_mask
from model_contract import (FORMAT, artifact_horizon_sources, artifact_horizons, artifact_quantiles, check_spec,
                            eligibility_of, installed_version, validate_artifact)
from model_lab.folds import artifact_name, select_folds
from model_lab.panel import load_panel, rejected_rows, with_extra
from models.registry import RECIPES

TARGETS = [f"y{horizon}" for horizon in HORIZONS]


def build_artifact(frame, sequences, extras, panel_info, recipe_name, spec, cutoff, today=None):
    """Fit ``recipe_name`` on the rows whose targets are known by ``cutoff``; return the artifact.

    The recipe sees the rows' keys, months and features, and only the targets already usable at the cutoff.
    """
    cutoff = pd.Period(cutoff, freq="M")
    if cutoff > pd.Period(panel_info["asof"], freq="M"):
        raise ValueError(f"The panel ({panel_info['asof']}) ends before the cutoff {cutoff}")
    if recipe_name not in RECIPES:
        raise ValueError(f"Unknown recipe {recipe_name}; known: {', '.join(RECIPES)}")
    recipe = RECIPES[recipe_name]
    spec = dict(spec)
    chosen = spec.pop("features", None)
    features = list(chosen) if chosen else [*recipe.default_features,
                                            *(n for n in extras.added if n not in recipe.default_features)]
    unknown = [name for name in features
               if name not in frame or (name not in CORE_NAMES and name not in extras.missing)]
    if unknown:
        raise ValueError(f"Not a feature of this panel: {', '.join(unknown)}")
    if len(set(features)) != len(features):
        raise ValueError("A feature is listed twice")
    check_spec(recipe_name, spec)
    model = recipe(spec, features)
    horizons = artifact_horizons(model)
    target_cols = [f"y{h}" for h in horizons]
    missing_targets = [c for c in target_cols if c not in frame]
    if missing_targets:
        raise ValueError(f"The panel lacks targets: {', '.join(missing_targets)}")
    fit_horizons = tuple(int(h) for h in getattr(model, "fit_target_horizons", horizons))
    fit_cols = [f"y{h}" for h in fit_horizons]
    available = pd.PeriodIndex(frame.month, freq="M").asi8[:, None] + np.array(fit_horizons) + 2
    y = frame[fit_cols].to_numpy(float)
    eligibility_spec = spec.get("eligibility")
    min_count12, mid_min_count12 = eligibility_of({"format": FORMAT, "eligibility": eligibility_spec, "model": model})
    short_rows = ((frame.count12.to_numpy(float) >= min_count12) if min_count12 == 1
                  else frame.eligible.to_numpy(bool))
    mid_rows = (frame.eligible.to_numpy(bool) if mid_min_count12 == 3
                else (frame.count12.to_numpy(float) >= mid_min_count12))
    col_eligible = np.column_stack([
        short_rows if (j < len(horizons) and int(h) <= 12) else mid_rows
        for j, h in enumerate(fit_horizons)
    ])
    y_masked = np.where(col_eligible, y, np.nan)
    mature = available_mask(frame, y_masked, available, cutoff)
    keep = mature.any(axis=1) & ~rejected_rows(frame, features, extras.missing)
    if not keep.any():
        raise ValueError("No training row has a target known by the cutoff")
    columns = list(dict.fromkeys(["complex_id", "area_group", "month", *features]))
    table = frame.loc[keep, columns].reset_index(drop=True)
    batch = sequences.take(keep) if recipe.input_kind == "sequence" else None
    labels = np.where(mature, y_masked, np.nan)[keep]
    model = model.fit(table, labels, available[keep], cutoff, sequence=batch) or model
    description = None
    if recipe.input_kind == "sequence":
        description = {"months": int(batch.values.shape[1]), "channels": list(batch.channels)}
        model.sequence = description
    predict_panel(model, table.head(5), None if batch is None else batch.take(slice(0, 5)))
    requires = {package: installed_version(package) for package in getattr(model, "packages", recipe.packages)}
    training = {"rows": int(keep.sum()),
                "tasks": {str(h): int(mature[keep, j].sum()) for j, h in enumerate(horizons)}}
    direct_tasks = getattr(model, "direct_tasks_", None)
    if direct_tasks is not None:
        training["direct_tasks"] = dict(direct_tasks)
    artifact = {
        "format": FORMAT, "model": model,
        "model_version": f"{recipe_name}@{cutoff}-{(today or date.today()):%Y%m%d}",
        "recipe": recipe_name, "spec": spec, "features": features, "input_kind": recipe.input_kind,
        "sequence": description,
        "horizons": list(horizons),
        "horizon_sources": artifact_horizon_sources(model),
        "scope": [code for code in DISTRICTS if code in set(frame.district)],
        "cutoff": str(cutoff), "panel": dict(panel_info), "requires": requires,
        "training": training,
    }
    quantiles = artifact_quantiles(model)
    if quantiles is not None:
        artifact["quantiles"] = list(quantiles)
    if eligibility_spec is not None:
        artifact["eligibility"] = dict(eligibility_spec)
    return validate_artifact(artifact)


def output_problem(output):
    output = Path(output).resolve()
    if output == MODEL_PATH.resolve() or output.exists():
        return "Choose a new candidate artifact path."
    return None


def save_artifact(artifact, output):
    output = Path(output).resolve()
    problem = output_problem(output)
    if problem:
        raise ValueError(problem)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    joblib.dump(artifact, temporary)
    temporary.replace(output)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--panel", required=True, type=Path)
    parser.add_argument("--recipe", required=True, choices=sorted(RECIPES))
    parser.add_argument("--spec", required=True, type=Path)
    when = parser.add_mutually_exclusive_group(required=True)
    when.add_argument("--cutoff", type=lambda value: pd.Period(value, freq="M"))
    when.add_argument("--folds", help="selection, regression, all or F2023,F2025")
    parser.add_argument("--extra-features", type=Path)
    parser.add_argument("--output", required=True, type=Path,
                        help="The artifact file with --cutoff, a directory with --folds")
    args = parser.parse_args(argv)
    if args.cutoff is not None:
        jobs = [(args.cutoff, args.output)]
    else:
        try:
            folds = select_folds(args.folds)
        except ValueError as error:
            parser.error(str(error))
        jobs = [(pd.Period(fold.cutoff, freq="M"), args.output / artifact_name(args.recipe, fold))
                for fold in folds]
    for _, output in jobs:        # Refuse before the first of several trainings.
        if output_problem(output):
            parser.error(output_problem(output))
    spec = json.loads(args.spec.read_text(encoding="utf-8-sig"))
    panel = load_panel(args.panel)
    frame, extras = with_extra(panel, args.extra_features)
    for warning in extras.warnings:
        print(f"경고: {warning}", flush=True)
    if not panel.training_exclusions:
        print("경고: 학습 제외를 적용하지 않은 비교용 패널입니다. 이 산출물은 승격할 수 없습니다.", flush=True)
    for cutoff, output in jobs:
        artifact = build_artifact(frame, panel.sequences, extras, panel.info, args.recipe, spec, cutoff)
        used = [name for name in artifact["features"] if name in extras.missing]
        for warning in leak_warnings(frame, used, cutoff):
            print(f"경고: {warning}", flush=True)
        save_artifact(artifact, output)
        training = artifact["training"]
        print(f"Saved {output}: {artifact['model_version']}, {training['rows']:,} fitted rows, "
              f"{training['tasks']}", flush=True)


if __name__ == "__main__":
    main()
