"""Export the training panel of the 25 districts, so models are trained and judged without the database.

    python -m model_lab.export_panel --asof 2026-11 --output /audit/panel-2026-11

The database is read once, in one read-only transaction, with the filters of train_seoul.py.
"""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import numpy as np
import pandas as pd
import psycopg

from districts import DISTRICTS, GWANGJIN
from evaluate_districts import audit_panel
from feature_registry import CORE_FEATURES, add_aliases, compute_extra, load_providers, provider_definitions
from joint_model import HORIZONS
from macro_features import load_monthly_macro
from model_contract import CURRENT_JOINT_CURVE_SPEC
from model_lab import compare_models, train_candidate
from model_lab.folds import FOLDS
from model_lab.panel import MANIFEST_FILE, PANEL_FILE, SEQUENCE_FILE, Extras, file_sha256, write_json
from sequence_inputs import build_sequences, concat
import train_seoul

ROOT = Path(__file__).resolve().parent.parent
TARGETS = tuple(f"y{horizon}" for horizon in HORIZONS)


def district_macro_files(directory):
    """Each district's macro CSV, built as train_seoul.py builds it."""
    rates = pd.read_csv(ROOT / "macro_raw.csv", index_col="reference_month")
    indexes = pd.read_csv(ROOT / "seoul_audit_indexes.csv", index_col="reference_month")
    paths = {}
    for code in DISTRICTS:
        macro = rates.copy()
        macro["gwangjin_apt_index"] = indexes[code]
        paths[code] = Path(directory) / f"{code}.csv"
        macro.to_csv(paths[code])
    return paths


def check_backfill(db):
    months = dict(db.execute("""
        SELECT district, count(*) FROM trade_history_imports
        WHERE month >= '2006-01-01' AND month < '2025-04-01'
        GROUP BY district
        """).fetchall())
    incomplete = [code for code in DISTRICTS
                  if code != GWANGJIN and months.get(code) != train_seoul.EXPECTED_BACKFILL_MONTHS]
    if incomplete:
        raise ValueError(f"Incomplete historical import: {', '.join(incomplete)}")


def district_panel(db, code, asof, macro_path, origins, providers):
    """One district's table rows (inputs and targets) and their sequences."""
    coverage, _ = load_monthly_macro(macro_path, origins)
    if not coverage.macro_complete.all():
        missing = coverage.loc[~coverage.macro_complete, "month"].tolist()
        raise ValueError(f"{code}: incomplete macro data for {', '.join(missing)}")
    trades = train_seoul.read_trades(db, code, DISTRICTS[code], asof)
    rows = audit_panel(trades, macro_path, origins)
    availability = pd.PeriodIndex(rows.month, freq="M").asi8[:, None] + HORIZONS + 2
    mature = np.isfinite(rows[list(TARGETS)].to_numpy(float)) & (availability <= asof.ordinal)
    if not mature.any(axis=0).all():
        raise ValueError(f"{code}: missing mature targets for one or more horizons")
    if providers:
        parts = []
        for origin in origins:
            month = rows.loc[rows.month == str(origin)]
            parts.append(compute_extra(db, month, origin, providers).set_index(month.index))
        rows = rows.join(pd.concat(parts))
    return rows.assign(district=code), build_sequences(trades, origins, macro_path, rows)


def panel_columns(frame, extras):
    """Fixed column order and types; every aliased feature under both names."""
    frame = add_aliases(frame)
    features = [name for d in CORE_FEATURES for name in (d.legacy_name, d.name)
                if name and name != "area_group"]
    numbers = [*features, "representative_area", "indexed_log_current", *TARGETS, *extras]
    frame = frame[["complex_id", "area_group", "month", "district", *numbers]]
    return frame.astype({**{name: "float64" for name in numbers}, "area_group": "int64"})


def build_panel(db, asof, macro_paths, providers):
    first = train_seoul.TRADE_START + 19      # All districts start with the full 18-month history window.
    origins = pd.period_range(first, asof - (int(HORIZONS.min()) + 2), freq="M")
    if not len(origins):
        raise ValueError("The as-of month is too early for a mature target")
    check_backfill(db)
    frames, batches = [], []
    for code in DISTRICTS:
        print(f"{code}: building inputs for {origins[0]} to {origins[-1]}", flush=True)
        rows, sequences = district_panel(db, code, asof, macro_paths[code], origins, providers)
        print(f"{code}: {len(rows):,} input rows", flush=True)
        frames.append(rows)
        batches.append(sequences)
    extras = list(provider_definitions(providers))
    return panel_columns(pd.concat(frames, ignore_index=True), extras), concat(batches), origins


def baseline_performance(frame, sequences, asof, panel_sha256):
    """The current recipe's errors on each fold this panel supports: the figures candidates are held against
    (§7-3, §13-1). None when it supports no fold."""
    first = pd.Period(frame.month.min(), freq="M")
    folds = {}
    for fold in FOLDS:
        cutoff = pd.Period(fold.cutoff, freq="M")
        if asof < pd.Period(fold.asof, freq="M") or first > cutoff - (int(HORIZONS.min()) + 2):
            continue
        print(f"Measuring the current recipe on {fold.name}", flush=True)
        artifact = train_candidate.build_artifact(
            frame, sequences, Extras({}, [], []), {"asof": str(asof), "sha256": panel_sha256}, "joint_curve",
            CURRENT_JOINT_CURVE_SPEC, cutoff)
        positions = compare_models.fold_rows(frame, fold)
        test = frame.iloc[positions].reset_index(drop=True)
        predictions = compare_models.predictions_for(artifact, test, sequences.take(positions), {})
        rows, _ = compare_models.score_rows(test, {"baseline": predictions}, fold)
        summary = compare_models.metric_tables(rows)["summary"]
        metrics = summary[(summary.model == "baseline") & (summary.fold == fold.name)]
        folds[fold.name] = {"cutoff": fold.cutoff, "asof": fold.asof, "months": [fold.first, fold.last],
                            "requires": artifact["requires"], "training": artifact["training"],
                            "metrics": metrics.drop(columns=["fold", "model"]).to_dict("records")}
    if not folds:
        return None
    return {"recipe": "joint_curve", "spec": CURRENT_JOINT_CURVE_SPEC, "folds": folds}


def git_commit():
    """The checked-out commit; inside an image without git, pass it in JIPFIT_GIT_COMMIT."""
    if os.getenv("JIPFIT_GIT_COMMIT"):
        return os.environ["JIPFIT_GIT_COMMIT"]
    try:
        found = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return found.stdout.strip()


def export(db, asof, output):
    """Write the panel of ``asof`` into the new directory ``output`` and return its manifest."""
    output = Path(output).resolve()
    if output.exists():
        raise ValueError(f"Choose a new output directory: {output} exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    providers = load_providers()
    definitions = provider_definitions(providers)
    staging = Path(tempfile.mkdtemp(prefix=output.name + ".", dir=output.parent))
    try:
        (staging / "macro").mkdir()
        macro_paths = district_macro_files(staging / "macro")
        frame, sequences, origins = build_panel(db, asof, macro_paths, providers)
        frame.to_parquet(staging / PANEL_FILE, index=False)
        np.savez_compressed(staging / SEQUENCE_FILE, values=sequences.values, mask=sequences.mask,
                            channels=np.array(sequences.channels), row_id=np.arange(len(frame)))
        files = [PANEL_FILE, SEQUENCE_FILE, *(f"macro/{path.name}" for path in macro_paths.values())]
        hashes = {name: file_sha256(staging / name) for name in files}
        baseline = baseline_performance(frame, sequences, asof, hashes[PANEL_FILE])
        manifest = {
            "format": 1, "asof": str(asof), "git_commit": git_commit(),
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "trade_start": str(train_seoul.TRADE_START), "first_origin": str(origins[0]),
            "last_origin": str(origins[-1]), "rows": len(frame), "districts": list(DISTRICTS),
            "extra_features": {name: {"unit": d.unit, "asof": d.asof, "missing": d.missing,
                                      "description": d.description} for name, d in definitions.items()},
            "files": hashes,
            "baseline": baseline,
        }
        write_json(staging / MANIFEST_FILE, manifest)
        staging.chmod(0o755)    # mkdtemp is private; the shared folder copy must be readable.
        staging.replace(output)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--asof", required=True, type=lambda value: pd.Period(value, freq="M"))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error("Choose a new output directory.")
    with psycopg.connect(connect_timeout=8) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        manifest = export(db, args.asof, args.output)
    print(f"Saved {args.output}: {manifest['rows']:,} rows, as of {manifest['asof']}", flush=True)


if __name__ == "__main__":
    main()
