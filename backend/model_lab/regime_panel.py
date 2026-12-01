"""District x month panel for regime (long-horizon index) studies (plan-model-env §5-4).

    python -m model_lab.regime_panel --panel DIR --output regime.parquet [--extra x.csv ...]

One row per (district, month) of the panel. Targets ``ry{h}`` = ln(I[m+h] / I[m-2]) for h in 3, 6, 12, 24, 36,
48, 60, where I is the district index ``gwangjin_apt_index`` of ``macro/<district>.csv``. The index of month m+h
is usable from month m+h+2, so a target is empty when m+h+2 is after the panel's as-of month (or the index is
missing). Features are the panel columns that have one value per (district, month) - macro, district index
changes, ``act_seoul_*``, ``act_district_*``, district-level extra files - plus ``log_current_median`` and
``n_rows`` as the only complex-level summaries. Output is parquet or csv by the file suffix.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from feature_registry import FEATURE_GROUPS
from model_lab.panel import load_panel, with_extra

HORIZONS = (3, 6, 12, 24, 36, 48, 60)
INDEX_COLUMN = "gwangjin_apt_index"
KEYS = ["district", "month"]
# Columns that describe a complex, a dong or a row; they never become district features, even when a tiny
# panel happens to give them one value per district and month.
SINGLE_UNIT = {"complex_id", "area_group", "built", "age", "log_current", "count6", "count12", "momentum6",
               "momentum12", "volatility", "months_since_trade", "floor_known", "indexed_log_current",
               "representative_area", "eligible", "dong", "price_band", "last_trade_band", "built_band",
               "confidence_tier", "extra", "sequence", "row_id", "jeonse_ratio", "jeonse_n", "jeonse_ratio_dong",
               "act_dong_count_change", "act_dong_trend6", "peer_trend6", "peer_n",
               *FEATURE_GROUPS["complex"]}
TARGET_NAMES = {f"y{h}" for h in (3, 6, 12, 24, 36, 48, 60)}


def index_series(panel_directory, district):
    """The district index by month ordinal."""
    path = Path(panel_directory) / "macro" / f"{district}.csv"
    if not path.exists():
        raise ValueError(f"No macro file for district {district}: {path}")
    macro = pd.read_csv(path, dtype={"reference_month": str})
    if INDEX_COLUMN not in macro:
        raise ValueError(f"{path} has no {INDEX_COLUMN} column")
    ordinals = pd.PeriodIndex(macro.reference_month, freq="M").asi8
    return pd.Series(macro[INDEX_COLUMN].to_numpy(float), index=ordinals)


def regime_targets(table, panel_directory, asof):
    """``ry{h}`` columns for the (district, month) rows of ``table``."""
    ordinal = pd.PeriodIndex(table.month, freq="M").asi8
    targets = {f"ry{h}": np.full(len(table), np.nan) for h in HORIZONS}
    for district, positions in table.groupby("district").indices.items():
        series = index_series(panel_directory, district)
        anchor = ordinal[positions]
        before = series.reindex(anchor - 2).to_numpy(float)
        for horizon in HORIZONS:
            later = series.reindex(anchor + horizon).to_numpy(float)
            usable = (anchor + horizon + 2 <= asof.ordinal) & (before > 0) & (later > 0)
            values = np.full(len(positions), np.nan)
            values[usable] = np.log(later[usable] / before[usable])
            targets[f"ry{horizon}"][positions] = values
    return pd.DataFrame(targets, index=table.index)


def district_columns(frame, extra_names=()):
    """Numeric panel columns with at most one value per (district, month), and the names left out."""
    candidates = [name for name in frame.columns
                  if name not in KEYS and name not in SINGLE_UNIT and name not in TARGET_NAMES
                  and pd.api.types.is_numeric_dtype(frame[name]) and not pd.api.types.is_bool_dtype(frame[name])]
    if not candidates:
        return [], []
    distinct = frame.groupby(KEYS)[candidates].nunique(dropna=True).max()
    kept = [name for name in candidates if distinct[name] <= 1]
    return kept, [name for name in extra_names if name not in kept]


def build_regime_panel(panel_directory, extra=None):
    """The regime table and the warnings to report."""
    panel = load_panel(panel_directory)
    frame, extras = with_extra(panel, extra)
    kept, dropped = district_columns(frame, extras.added)
    grouped = frame.groupby(KEYS, sort=True)
    table = grouped[kept].first() if kept else pd.DataFrame(index=grouped.size().index)
    table.insert(0, "n_rows", grouped.size())
    table.insert(1, "log_current_median", grouped.log_current.median())
    table = table.reset_index()
    table = pd.concat([table, regime_targets(table, panel_directory, panel.asof)], axis=1)
    warnings = list(extras.warnings)
    warnings += [f"{name}: varies within a district and month, left out" for name in dropped]
    return table, warnings


def write_table(table, output):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.suffix == ".parquet":
        table.to_parquet(output, index=False)
    else:
        table.to_csv(output, index=False, encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--panel", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--extra", nargs="+", action="extend", type=Path, default=[])
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error(f"{args.output} already exists")
    table, warnings = build_regime_panel(args.panel, args.extra or None)
    for warning in warnings:
        print(f"경고: {warning}", flush=True)
    write_table(table, args.output)
    print(f"Saved {args.output}: {len(table):,} rows, {len(table.columns)} columns", flush=True)
    return table


if __name__ == "__main__":
    main()
