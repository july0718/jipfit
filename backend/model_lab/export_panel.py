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
from feature_registry import (CORE_FEATURES, add_aliases, compute_extra, load_providers, provider_definitions,
                              provider_diagnostics)
from feature_providers import long_macro, supply_pipeline
from features import MIN_COUNT12, input_eligibility, input_month_range, valid_trades
from joint_model import HORIZONS
from macro_features import load_monthly_macro
from macro_series import read_indicators
from model_contract import ALL_HORIZONS, CURRENT_JOINT_CURVE_SPEC
from model_lab import compare_models, train_candidate
from model_lab.folds import FOLDS
from model_lab.panel import (COVERAGE_FILE, ELIGIBILITY_FILE, MANIFEST_FILE, PANEL_FILE, SEQUENCE_FILE, Extras,
                             file_sha256, write_json)
from sequence_inputs import build_sequences, concat
import train_seoul

ROOT = Path(__file__).resolve().parent.parent
TARGETS = tuple(f"y{horizon}" for horizon in ALL_HORIZONS)
REASONS = ("ok", "count_lt3", "no_recent_price", "both")
BANDS = ("price_band", "last_trade_band", "built_band")


def district_macro_files(directory, indexes=None):
    """Each district's macro CSV, built as train_seoul.py builds it."""
    rates = pd.read_csv(ROOT / "macro_raw.csv", index_col="reference_month")
    if indexes is None:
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


def dong_of(complex_id):
    """The 법정동 of "서울특별시 {자치구} {법정동}|지번|단지명"."""
    return complex_id.split("|")[0].split(" ", 2)[2]


def district_eligibility(trades, code, months):
    """Per anchor month, why each traded group of the district has or lacks a model input."""
    parts = []
    for month in months:
        first, last = input_month_range(month)
        window = trades.loc[trades.period.between(first, last)]
        parts.append(input_eligibility(window, month))
    found = pd.concat(parts, ignore_index=True)
    return found.assign(district=code, dong=found.complex_id.map(dong_of))


def coverage_table(eligibility, month):
    """The anchor month's groups per district: how many get a model input, and why the others do not."""
    latest = eligibility[eligibility.month == str(month)]
    counts = pd.crosstab(latest.district, latest.reason).reindex(
        index=list(DISTRICTS), columns=list(REASONS), fill_value=0)
    counts.insert(0, "total", counts.sum(axis=1))
    counts["provided_pct"] = 100 * counts.ok / counts.total.where(counts.total > 0)
    counts.insert(0, "month", str(month))
    return counts.rename_axis(index="district", columns=None).reset_index()


def excluded_trades(db, code, asof):
    """The district's trades that train_seoul.read_trades leaves out for complex_training_exclusions, with the
    same other filters."""
    cursor = db.execute("""
        SELECT t.complex_id, t.area_group, t.contract_date, t.area::float8 AS area,
               t.floor, t.price_manwon::float8 AS price_manwon, c.built
        FROM trades t JOIN complexes c USING (complex_id)
        WHERE split_part(t.complex_id, ' ', 2) = %s AND NOT t.is_cancelled
          AND t.contract_date >= %s AND t.contract_date < %s
          AND EXISTS (SELECT 1 FROM complex_training_exclusions x
                      WHERE x.complex_id = t.complex_id AND t.contract_date >= x.exclude_from)
        """, (DISTRICTS[code], train_seoul.TRADE_START.start_time.date(), (asof - 1).start_time.date()))
    rows = pd.DataFrame(cursor.fetchall(), columns=[column.name for column in cursor.description])
    dates = pd.to_datetime(rows.contract_date)
    rows = rows.loc[valid_trades(rows, dates)].copy()
    rows["period"] = dates.loc[rows.index].dt.to_period("M")
    return rows


def district_panel(db, code, asof, macro_path, origins, trades):
    """One district's table rows (inputs and targets), their sequences and its eligibility."""
    coverage, _ = load_monthly_macro(macro_path, origins)
    if not coverage.macro_complete.all():
        missing = coverage.loc[~coverage.macro_complete, "month"].tolist()
        raise ValueError(f"{code}: incomplete macro data for {', '.join(missing)}")
    # One build covers both: the minimum only decides which rows exist, never their values.
    rows = audit_panel(trades, macro_path, origins, min_count12=1, horizons=ALL_HORIZONS)
    rows["eligible"] = rows.count12 >= MIN_COUNT12
    availability = pd.PeriodIndex(rows.month, freq="M").asi8[:, None] + np.array(ALL_HORIZONS) + 2
    mature = np.isfinite(rows[list(TARGETS)].to_numpy(float)) & (availability <= asof.ordinal)
    mature &= rows.eligible.to_numpy()[:, None]
    checkable = np.array([origins[0].ordinal + int(h) + 2 <= asof.ordinal for h in ALL_HORIZONS])
    if checkable.any() and not mature[:, checkable].any(axis=0).all():
        raise ValueError(f"{code}: missing mature targets for one or more horizons")
    # Eligibility also covers the months after the last origin, up to the as-of month itself.
    eligibility = district_eligibility(trades, code, pd.period_range(origins[0], asof, freq="M"))
    return (rows.assign(district=code), build_sequences(trades, origins, macro_path, rows), eligibility)


def price_bands(frame):
    """1..5: the quintile of log_current among all Seoul eligible rows of the same anchor month. A value on a
    boundary belongs to the lower band; sparse rows are placed on the eligible rows' boundaries."""
    bands = pd.Series(0, index=frame.index, dtype="int64")
    for _, rows in frame.groupby("month", sort=False):
        reference = rows.log_current[rows.eligible] if rows.eligible.any() else rows.log_current
        edges = np.quantile(reference.to_numpy(float), [0.2, 0.4, 0.6, 0.8])
        bands[rows.index] = np.searchsorted(edges, rows.log_current.to_numpy(float), side="left") + 1
    return bands


def add_bands(frame):
    """Grouping columns for error breakdowns (§13-3). They are reported on, never model features."""
    months = frame.months_since_trade
    built = frame.built
    return frame.assign(
        dong=frame.complex_id.map(dong_of),
        price_band=price_bands(frame),
        last_trade_band=np.select([months <= 0, months <= 2, months <= 5], ["0", "1-2", "3-5"], "6+"),
        built_band=np.select([built <= 1989, built <= 1999, built <= 2009], ["~1989", "1990-99", "2000-09"],
                             "2010~"))


def panel_columns(frame, extras, diagnostics=()):
    """Fixed column order and types; every aliased feature under both names. Provider diagnostics are kept as
    they are (texts and numbers)."""
    frame = add_bands(add_aliases(frame).reset_index(drop=True))
    features = [name for d in CORE_FEATURES for name in (d.legacy_name, d.name)
                if name and name != "area_group"]
    targets = [t for t in TARGETS if t in frame.columns]
    numbers = [*features, "representative_area", "indexed_log_current", *targets, *extras]
    frame = frame[["complex_id", "area_group", "month", "district", "dong", "eligible", *numbers, *BANDS,
                   *diagnostics]]
    return frame.astype({**{name: "float64" for name in numbers}, "area_group": "int64"})


def provider_columns(db, frame, origins, providers, *, sale_indexes=None):
    """The operational extra features, computed one anchor month at a time for all districts together."""
    prepared = {}
    keys = frame[["complex_id", "area_group"]].drop_duplicates()
    shared_providers = (long_macro, supply_pipeline)
    indicators = read_indicators(db) if any(provider in providers for provider in shared_providers) else None
    for provider in providers:
        if hasattr(provider, "prepare_panel"):
            options = {"indicator_rows": indicators} if provider in shared_providers else {}
            if provider is long_macro:
                options["sale_indexes"] = sale_indexes
            prepared[id(provider)] = provider.prepare_panel(db, keys, **options)
    parts = []
    for origin in origins:
        month = frame.loc[frame.month == str(origin)]
        parts.append(compute_extra(db, month, origin, providers, prepared=prepared).set_index(month.index))
        if origin.month == 12 or origin == origins[-1]:
            print(f"Extra features through {origin}", flush=True)
    return pd.concat(parts)


def build_panel(db, asof, macro_paths, providers, exclusions=True, *, sale_indexes=None):
    """(frame, sequences, eligibility, origins, standard). With ``exclusions`` false the frame keeps the trades
    of complex_training_exclusions, and ``standard`` is what the usual panel's rows and sequences would be
    (without extra features); otherwise it is None."""
    first = train_seoul.TRADE_START + 19      # All districts start with the full 18-month history window.
    origins = pd.period_range(first, asof - (int(HORIZONS.min()) + 2), freq="M")
    if not len(origins):
        raise ValueError("The as-of month is too early for a mature target")
    check_backfill(db)
    frames, batches, eligibility, usual, removed = [], [], [], [], {}
    for code in DISTRICTS:
        print(f"{code}: building inputs for {origins[0]} to {origins[-1]}", flush=True)
        trades = train_seoul.read_trades(db, code, DISTRICTS[code], asof)
        if not exclusions:
            kept = excluded_trades(db, code, asof)
            if len(kept):
                removed[code] = len(kept)
                # Only a district with excluded trades differs between the two panels.
                usual.append(district_panel(db, code, asof, macro_paths[code], origins, trades.copy())[:2])
                trades = pd.concat([trades, kept], ignore_index=True)
        rows, sequences, eligible = district_panel(db, code, asof, macro_paths[code], origins, trades)
        if not exclusions and code not in removed:
            usual.append((rows, sequences))
        print(f"{code}: {int(rows.eligible.sum()):,} input rows, {int((~rows.eligible).sum()):,} sparse rows",
              flush=True)
        frames.append(rows)
        batches.append(sequences)
        eligibility.append(eligible)
    extras = list(provider_definitions(providers))
    diagnostics = provider_diagnostics(providers)
    frame = pd.concat(frames, ignore_index=True)
    if providers:
        frame = frame.join(provider_columns(db, frame, origins, providers, sale_indexes=sale_indexes))
    standard = None
    if not exclusions:
        standard = (panel_columns(pd.concat([rows for rows, _ in usual], ignore_index=True), []),
                    concat([sequences for _, sequences in usual]), removed)
    return (panel_columns(frame, extras, diagnostics), concat(batches), pd.concat(eligibility, ignore_index=True),
            origins, standard)


def exclusion_effect(frame, baseline, standard, standard_baseline, removed):
    """What training and judging without the exclusions changes for the current recipe (§13-7)."""
    folds = {}
    for name, found in (baseline or {}).get("folds", {}).items():
        usual = {item["horizon"]: item for item in standard_baseline["folds"][name]["metrics"]}
        folds[name] = [{
            "horizon": item["horizon"],
            **{f"{key}_without_exclusions": item[key] for key in ("n", "mae_pp", "bias_pp")},
            **{f"{key}_with_exclusions": usual[item["horizon"]][key] for key in ("n", "mae_pp", "bias_pp")},
            "mae_change_pp": item["mae_pp"] - usual[item["horizon"]]["mae_pp"],
        } for item in found["metrics"]]
    return {"excluded_trades": removed, "rows_with_exclusions": int(standard.eligible.sum()),
            "rows_without_exclusions": int(frame.eligible.sum()), "folds": folds,
            "note": "Each panel is trained and judged on its own rows. Operational extra features keep the "
                    "exclusions in both."}


def baseline_performance(frame, sequences, asof, panel_sha256, exclusions=True):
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
            frame, sequences, Extras({}, [], []),
            {"asof": str(asof), "sha256": panel_sha256, "training_exclusions": exclusions}, "joint_curve",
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


def export(db, asof, output, exclusions=True):
    """Write the panel of ``asof`` into the new directory ``output`` and return its manifest.

    ``exclusions=False`` writes a comparison panel that keeps the excluded trades; its artifacts are never
    promoted."""
    output = Path(output).resolve()
    if output.exists():
        raise ValueError(f"Choose a new output directory: {output} exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    providers = load_providers()
    definitions = provider_definitions(providers)
    staging = Path(tempfile.mkdtemp(prefix=output.name + ".", dir=output.parent))
    try:
        (staging / "macro").mkdir()
        indexes = pd.read_csv(ROOT / "seoul_audit_indexes.csv", index_col="reference_month")
        macro_paths = district_macro_files(staging / "macro", indexes)
        sale_indexes = long_macro.sale_index_series(indexes.reset_index())
        frame, sequences, eligibility, origins, standard = build_panel(
            db, asof, macro_paths, providers, exclusions, sale_indexes=sale_indexes)
        frame.to_parquet(staging / PANEL_FILE, index=False)
        np.savez_compressed(staging / SEQUENCE_FILE, values=sequences.values, mask=sequences.mask,
                            channels=np.array(sequences.channels), row_id=np.arange(len(frame)))
        eligibility.to_parquet(staging / ELIGIBILITY_FILE, index=False)
        coverage_table(eligibility, asof).to_csv(staging / COVERAGE_FILE, index=False)
        files = [PANEL_FILE, SEQUENCE_FILE, ELIGIBILITY_FILE, COVERAGE_FILE,
                 *(f"macro/{path.name}" for path in macro_paths.values())]
        hashes = {name: file_sha256(staging / name) for name in files}
        baseline = baseline_performance(frame, sequences, asof, hashes[PANEL_FILE], exclusions)
        effect = None
        if standard:
            usual, usual_sequences, removed = standard
            effect = exclusion_effect(frame, baseline, usual,
                                      baseline_performance(usual, usual_sequences, asof, None), removed)
        manifest = {
            "format": 1, "asof": str(asof), "git_commit": git_commit(),
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "trade_start": str(train_seoul.TRADE_START), "first_origin": str(origins[0]),
            "last_origin": str(origins[-1]), "rows": len(frame), "districts": list(DISTRICTS),
            "extra_features": {name: {"unit": d.unit, "asof": d.asof, "missing": d.missing,
                                      "description": d.description} for name, d in definitions.items()},
            "files": hashes,
            "training_exclusions": exclusions,
            "baseline": baseline,
            **({"exclusion_effect": effect} if effect else {}),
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
    parser.add_argument("--without-training-exclusions", action="store_true",
                        help="A comparison panel that keeps the trades complex_training_exclusions removes")
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error("Choose a new output directory.")
    with psycopg.connect(connect_timeout=8) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        manifest = export(db, args.asof, args.output, not args.without_training_exclusions)
    print(f"Saved {args.output}: {manifest['rows']:,} rows, as of {manifest['asof']}", flush=True)


if __name__ == "__main__":
    main()
