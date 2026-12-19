"""Import the aggregate CSVs of one April 2025 holdout evaluation for the performance screen.

  python import_backtest.py --prefix /audit/holdout-2025-04 --model /audit/seoul-2025-04.joblib --role official
  python import_backtest.py --prefix /audit/holdout-2025-04-trend --model /audit/seoul-2025-04.joblib --role trend

Reads only <prefix>-summary.csv, -district.csv and -month.csv and keeps the seoul and flat models. The three files must
agree (the district and month rows add up to the summary's counts) and an official run must come from the model the
published reference names.
The per-complex files next to them are never opened. Importing a role again replaces it.
"""
import argparse
from hashlib import file_digest
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import psycopg

from districts import DISTRICTS
from model_contract import ALL_HORIZONS
from price_metrics import OFFICIAL_MODEL_SHA
from seoul_reference import ASOF, CUTOFF, HORIZONS, TEST_MONTHS, check_file

ROOT = Path(__file__).resolve().parent
REFERENCE = ROOT.parent / "frontend/public/metadata/seoul-forecast-reference.json"
ROLES = ("official", "trend")
MODELS = ("seoul", "flat", "drift")
REQUIRED_MODELS = ("seoul", "flat")
COUNTS = ("eligible", "scored")
METRICS = ("mae_pp", "bias_pp", "direction_pct", "coverage_pct")
# The retrained official model must reproduce the published figures this closely.
TOLERANCE = 1e-6


def require(condition, message):
    if not condition:
        raise ValueError(message)


def model_identity(path):
    """SHA-256 of the evaluated artifact, which must be an April 2025 model."""
    with open(path, "rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    cutoff = joblib.load(path).get("cutoff")
    require(cutoff == CUTOFF, f"Model cutoff must be {CUTOFF}, got {cutoff}")
    return digest


def read_scope(path, key=None):
    """The seoul and flat rows of one aggregate CSV, checked; key is 'district', 'month' or None."""
    keys = ([key] if key else []) + ["horizon", "model"]
    frame = pd.read_csv(path, dtype={"district": str, "month": str, "model": str})
    missing = set(keys + list(COUNTS + METRICS)) - set(frame.columns)
    require(not missing, f"{path.name}: missing columns {sorted(missing)}")
    frame = frame.loc[frame.model.isin(MODELS), keys + list(COUNTS + METRICS)]
    require(not frame.empty, f"{path.name}: no seoul or flat rows")
    require(frame.horizon.isin(ALL_HORIZONS).all(), f"{path.name}: horizons must be in {list(ALL_HORIZONS)}")
    require(not frame.duplicated(keys).any(), f"{path.name}: duplicate rows")
    values = frame[list(COUNTS + METRICS)].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    require(np.isfinite(values).all(), f"{path.name}: missing or non-finite values")
    counts = frame[list(COUNTS)].to_numpy(dtype=float)
    require((counts == np.floor(counts)).all() and (counts >= 0).all(), f"{path.name}: counts must be whole numbers")
    require((frame.scored <= frame.eligible).all(), f"{path.name}: scored exceeds eligible")
    return frame


def expect_pairs(frame, name, horizons):
    found = set(zip(frame.horizon.astype(int), frame.model))
    expected = {(h, model) for h in horizons for model in REQUIRED_MODELS}
    require(expected <= found, f"{name}: expected seoul and flat for horizons {list(horizons)}")


def load_results(prefix):
    """Checked summary, district and month frames of one evaluation."""
    prefix = Path(prefix)
    path = lambda scope: prefix.parent / f"{prefix.name}-{scope}.csv"
    summary = read_scope(path("summary"))
    expect_pairs(summary, path("summary").name, HORIZONS)

    district = read_scope(path("district"), "district")
    found = set(district.district)
    require(found == set(DISTRICTS), f"{path('district').name}: expected all 25 districts, "
            f"missing {sorted(set(DISTRICTS) - found)}, unknown {sorted(map(str, found - set(DISTRICTS)))}")
    for code, rows in district.groupby("district"):
        expect_pairs(rows, f"{path('district').name} {code}", HORIZONS)

    month = read_scope(path("month"), "month")
    require(month.month.str.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", na=False).all(),
            f"{path('month').name}: months must be YYYY-MM")
    require(month.month.min() == TEST_MONTHS[0], f"{path('month').name}: test months must start in {TEST_MONTHS[0]}")
    for value, rows in month.groupby("month"):
        expect_pairs(rows, f"{path('month').name} {value}", sorted(set(rows.horizon.astype(int))))
    check_totals(summary, ((path("district").name, district), (path("month").name, month)), path("summary").name)
    return summary, district, month


def check_totals(summary, others, name):
    """Per horizon and model the summary's eligible and scored counts equal the sums of the district and the month
    rows: the three files then describe the same evaluation. Says which value of which file differs."""
    keys = ["horizon", "model"]
    expected = summary.assign(horizon=summary.horizon.astype(int)).set_index(keys)[list(COUNTS)]
    for other_name, frame in others:
        found = frame.assign(horizon=frame.horizon.astype(int)).groupby(keys)[list(COUNTS)].sum()
        for key in expected.index.union(found.index):
            for column in COUNTS:
                want = int(expected[column].get(key, 0)) if key in expected.index else None
                have = int(found[column].get(key, 0)) if key in found.index else None
                require(want == have, f"{other_name}: the {column} of {key[0]}m {key[1]} add up to {have}, "
                        f"but {name} says {want}")


def check_official(summary, month, reference_path, model_sha=None):
    """The official run was made by the model the published reference names (when ``model_sha`` is given), covers
    the published test months and reproduces the published Seoul figures."""
    published = check_file(reference_path)
    if model_sha is not None:
        require(published["model_sha256"] == model_sha,
                f"--model is not the model of the published reference ({Path(reference_path).name}); nothing was "
                f"imported.\n  --model sha256: {model_sha}\n  published:     {published['model_sha256']}")
    months = tuple(sorted(set(month.month)))
    require(months == TEST_MONTHS, f"Official test months must be exactly {TEST_MONTHS[0]}..{TEST_MONTHS[-1]}, "
            f"got {', '.join(months)}")
    expect_pairs(month, "official month results", HORIZONS)
    seoul = summary.loc[summary.model == "seoul"].set_index("horizon")
    differences = []
    for item in published["horizons"]:
        row = seoul.loc[item["months"]]
        if model_sha == OFFICIAL_MODEL_SHA:
            require(int(row["scored"]) == item["sample_count"], "Official scored count differs from reference")
            origins = month.loc[(month.model == "seoul") & (month.horizon == item["months"]), "month"]
            require(tuple(sorted(origins)) == TEST_MONTHS, "Missing official horizon origin")
            require(pd.Period(origins.max(), freq="M") + item["months"] + 2 <= pd.Period(ASOF, freq="M"),
                    "Immature official target")
        for key in ("mae_pp", "bias_pp"):
            if abs(float(row[key]) - item[key]) > TOLERANCE:
                differences.append(f"  {item['months']}m {key}: this run {float(row[key])!r}, "
                                   f"published {item[key]!r}")
    require(not differences, "The official results differ from the published reference "
            f"({Path(reference_path).name}); nothing was imported.\n" + "\n".join(differences))


def metric_rows(role, summary, district, month):
    rows = []
    for scope, frame in (("horizon", summary), ("district", district), ("month", month)):
        for record in frame.to_dict("records"):
            rows.append((role, scope, int(record["horizon"]), record.get("district", ""), record.get("month", ""),
                         record["model"], *(int(record[k]) for k in COUNTS), *(float(record[k]) for k in METRICS)))
    return rows


def import_run(db, role, model_sha, test_start, test_end, rows):
    """Replace one role in a single transaction."""
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(1121506)")
        db.execute((ROOT / "db/forecast_performance.sql").read_text(encoding="utf-8"))
        db.execute((ROOT / "db/long_horizon.sql").read_text(encoding="utf-8"))
        db.execute("DELETE FROM forecast_backtest_runs WHERE role=%s", (role,))
        db.execute("""
            INSERT INTO forecast_backtest_runs(role, model_sha256, model_cutoff, test_start, test_end, as_of)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (role, model_sha, CUTOFF, test_start, test_end, ASOF))
        with db.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO forecast_backtest_metrics(role, scope, horizon, district, month, model,
                    eligible, scored, mae_pp, bias_pp, direction_pct, coverage_pct)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, rows)


def run(db, prefix, model, role, reference=REFERENCE):
    require(role in ROLES, f"Unknown role: {role}")
    model_sha = model_identity(model)
    summary, district, month = load_results(prefix)
    if role == "official":
        check_official(summary, month, reference, model_sha)
    rows = metric_rows(role, summary, district, month)
    import_run(db, role, model_sha, month.month.min(), month.month.max(), rows)
    print(f"Imported {role}: {len(rows)} rows, test months {month.month.min()}..{month.month.max()}, "
          f"model {model_sha[:12]}")
    for record in summary.sort_values(["horizon", "model"], ascending=[True, False]).to_dict("records"):
        print(f"  {int(record['horizon']):>2}m {record['model']:<5} MAE {record['mae_pp']:.3f}%p "
              f"(scored {int(record['scored']):,})")
    return len(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--prefix", type=Path, required=True, help="--output-prefix of evaluate_seoul_holdout.py")
    parser.add_argument("--model", type=Path, required=True, help="The evaluated April 2025 model")
    parser.add_argument("--role", choices=ROLES, required=True)
    parser.add_argument("--reference", type=Path, default=REFERENCE,
                        help="Published reference JSON the official run is compared with")
    args = parser.parse_args(argv)
    try:
        if args.role == "official":
            require(args.reference.is_file(), f"Published reference not found: {args.reference}")
        with psycopg.connect(autocommit=True, connect_timeout=8) as db:
            run(db, args.prefix, args.model, args.role, args.reference)
    except (ValueError, FileNotFoundError) as exc:
        parser.exit(1, f"FAIL {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
