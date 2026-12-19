"""Live forecast tracking: record the forecasts the site serves and score them once their results are known.

The daily updater runs both steps after the day's changes; a failed step returns a label that joins the
daily retry. Only aggregates of these tables leave the server (performance_report.py).
"""
from collections import defaultdict
from functools import lru_cache
import math
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg

from districts import DISTRICTS
from features import horizon_target_ppm, monthly_ppm, target_ppm, valid_trades
from inference import HORIZONS, forecast_many, indexed_reference_enabled, load_model, model_fingerprint, report_unserved, servable
from model_contract import ALL_HORIZONS
from inference import approved_bytes

ROOT = Path(__file__).resolve().parent


def production_model():
    approved_bytes()
    return _cached_model()


@lru_cache(maxsize=1)
def _cached_model():
    return load_model()


@lru_cache(maxsize=1)
def _district_index_series():
    path = ROOT / "seoul_audit_indexes.csv"
    if not path.exists():
        return {}
    df = pd.read_csv(path, encoding="utf-8-sig")
    months = pd.PeriodIndex(df["reference_month"].astype(str).str[:7], freq="M")
    out = {}
    for code in DISTRICTS:
        if code in df.columns:
            vals = pd.to_numeric(df[code], errors="coerce")
            ok = vals.notna() & (vals > 0)
            out[code] = pd.Series(vals[ok].to_numpy(float), index=months[ok]).sort_index()
    return out


def fetch(db, query, params=None):
    cursor = db.execute(query, params)
    columns = [column.name for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def save_snapshots(db, model, fingerprint):
    """Upsert what the API serves now: each district's current input month. Earlier months stay as they were."""
    codes = {name: code for code, name in DISTRICTS.items()}
    rows = fetch(db, """
        SELECT m.*, a.representative_area
        FROM district_input_months d
        JOIN model_inputs m ON m.month = d.month AND split_part(m.complex_id, ' ', 2) = d.district
        JOIN area_groups a ON a.complex_id = m.complex_id AND a.area_group = m.area_group
        ORDER BY m.complex_id, m.area_group
    """)
    # Only serving models carry the approved cutoff. Leave older records untouched.
    cutoff = getattr(model, "serving_cutoff", "")
    rows = [row for row in rows if row["complex_id"].split(" ")[1] in codes
            and (row.get("month") or "") >= cutoff]
    # A row without a required value leaves no snapshot; the others are saved.
    candidates = rows
    rows = servable(model, candidates)
    report_unserved("snapshots", model, candidates, rows)
    kept = {(row["complex_id"], row["area_group"]) for row in rows}
    rejected = [(row["month"], row["complex_id"], row["area_group"]) for row in candidates
                if (row["complex_id"], row["area_group"]) not in kept]
    indexed = indexed_reference_enabled()
    header_values = []
    horizon_values = []
    for row, result in zip(rows, forecast_many(model, rows), strict=True):
        area = result["representative_area"]
        by_h = {int(item["months"]): item for item in result["forecasts"]}
        served_by_h = {h: math.log(item["price_manwon"] / area) for h, item in by_h.items()}
        returns_by_h = {h: item["return_percent"] for h, item in by_h.items()}
        if not all(map(math.isfinite, (area, row["log_current"], *served_by_h.values(), *returns_by_h.values()))):
            raise ValueError("Non-finite forecast")
        header_values.append((
            result["as_of"], row["complex_id"], row["area_group"], codes[row["complex_id"].split(" ")[1]],
            area, row["log_current"],
            served_by_h.get(3), served_by_h.get(6), served_by_h.get(12),
            returns_by_h.get(3), returns_by_h.get(6), returns_by_h.get(12),
            indexed, result.get("confidence_tier") or "high",
            fingerprint["sha256"], fingerprint["cutoff"],
        ))
        for h, item in by_h.items():
            horizon_values.append((
                result["as_of"], row["complex_id"], row["area_group"], h,
                served_by_h[h], returns_by_h[h],
                item.get("low_return_percent"), item.get("high_return_percent"),
            ))
    with db.cursor() as cursor:
        cursor.executemany("""
            INSERT INTO forecast_snapshots(month, complex_id, area_group, district, representative_area,
                log_current, served_log_3, served_log_6, served_log_12, return_3, return_6, return_12,
                indexed_reference, confidence_tier, model_sha256, model_cutoff)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (month, complex_id, area_group) DO UPDATE SET
                district = EXCLUDED.district, representative_area = EXCLUDED.representative_area,
                log_current = EXCLUDED.log_current, served_log_3 = EXCLUDED.served_log_3,
                served_log_6 = EXCLUDED.served_log_6, served_log_12 = EXCLUDED.served_log_12,
                return_3 = EXCLUDED.return_3, return_6 = EXCLUDED.return_6, return_12 = EXCLUDED.return_12,
                indexed_reference = EXCLUDED.indexed_reference, confidence_tier = EXCLUDED.confidence_tier,
                model_sha256 = EXCLUDED.model_sha256, model_cutoff = EXCLUDED.model_cutoff, updated_at = now()
        """, header_values)
        if horizon_values:
            cursor.executemany("""
                INSERT INTO forecast_snapshot_horizons(
                    month, complex_id, area_group, horizon, served_log, return_pct, low_pct, high_pct
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (month, complex_id, area_group, horizon) DO UPDATE SET
                    served_log = EXCLUDED.served_log, return_pct = EXCLUDED.return_pct,
                    low_pct = EXCLUDED.low_pct, high_pct = EXCLUDED.high_pct
            """, horizon_values)
        # A horizon a group saved just now is no longer given must not stay under it (an earlier run of the same
        # month by a model with more horizons, or a sparse group that now gets no mid-group horizon: contract-mid-
        # horizons §3-1). Each group keeps exactly its own horizons; one statement for all; scored outcomes stay.
        if header_values:
            cursor.execute("""
                DELETE FROM forecast_snapshot_horizons h
                USING unnest(%s::text[], %s::text[], %s::int[]) AS saved(month, complex_id, area_group)
                WHERE h.month = saved.month AND h.complex_id = saved.complex_id AND h.area_group = saved.area_group
                  AND NOT EXISTS (
                      SELECT 1 FROM unnest(%s::text[], %s::text[], %s::int[], %s::int[])
                                    AS kept(month, complex_id, area_group, horizon)
                      WHERE kept.month = h.month AND kept.complex_id = h.complex_id
                        AND kept.area_group = h.area_group AND kept.horizon = h.horizon)
            """, ([row[0] for row in header_values], [row[1] for row in header_values],
                  [row[2] for row in header_values], *([row[i] for row in horizon_values] for i in range(4))))
        # A group that left this month's inputs (deleted, merged, no longer predictable) is no longer served.
        cursor.execute("""
            DELETE FROM forecast_snapshots s
            USING district_input_months d
            WHERE s.month = d.month AND split_part(s.complex_id, ' ', 2) = d.district
              AND s.month >= %s
              AND NOT EXISTS (SELECT 1 FROM model_inputs m
                              JOIN area_groups a ON a.complex_id = m.complex_id AND a.area_group = m.area_group
                              WHERE m.month = s.month AND m.complex_id = s.complex_id
                                AND m.area_group = s.area_group)
        """, (cutoff,))
        # A row that is still in the inputs but cannot be served now (e.g. a required value is empty) must not keep
        # the snapshot an earlier run of the same month saved for it.
        if rejected:
            cursor.executemany("DELETE FROM forecast_snapshots WHERE month = %s AND complex_id = %s AND area_group = %s",
                               rejected)
    return len(header_values)


def actual_log_prices(db, complex_ids, end, *, horizon=None, district=None):
    """Realized log price per ㎡ of the target window ending in month ``end``, by (complex, area group).

    For h <= 12 (or horizon=None): 3-month window [end-2, end] median (identical to target_ppm).
    For h > 12 (24, 36, 48, 60): 6-month district-index-aligned window [end-5, end] (horizon_target_ppm).
    """
    window_span = 5 if (horizon is not None and int(horizon) > 12) else 2
    rows = fetch(db, """
        SELECT t.complex_id, t.area_group, t.contract_date, t.area::float8 AS area,
               t.price_manwon::float8 AS price_manwon, c.built
        FROM trades t JOIN complexes c USING (complex_id)
        WHERE t.complex_id = ANY(%s::text[]) AND NOT t.is_cancelled
          AND t.contract_date >= %s AND t.contract_date < %s
          AND NOT EXISTS (SELECT 1 FROM complex_training_exclusions x
                          WHERE x.complex_id = t.complex_id AND t.contract_date >= x.exclude_from)
    """, (complex_ids, (end - window_span).start_time.date(), (end + 1).start_time.date()))
    if not rows:
        return {}
    trades = pd.DataFrame(rows)
    dates = pd.to_datetime(trades.contract_date)
    valid = valid_trades(trades, dates)
    if not valid.any():
        return {}
    trades = trades.loc[valid].assign(period=dates.loc[valid].dt.to_period("M"))
    trades["ppm"] = trades.price_manwon / trades.area
    monthly = monthly_ppm(trades)
    if horizon is not None and int(horizon) > 12:
        idx = _district_index_series().get(district) if district else None
        ppm = horizon_target_ppm(monthly, end - int(horizon), int(horizon), idx)
    else:
        ppm = target_ppm(monthly, end)
    return np.log(ppm).dropna().to_dict()


def save_outcomes(db):
    """Score, once, every snapshot whose target is final: month + horizon + 2 <= the district's input month."""
    anchors = dict(db.execute("SELECT district, month FROM district_input_months").fetchall())
    saved = 0
    for code, name in DISTRICTS.items():
        if name not in anchors:
            continue
        asof = pd.Period(anchors[name], freq="M")
        for horizon in ALL_HORIZONS:
            pending = fetch(db, """
                SELECT s.month, s.complex_id, s.area_group, s.model_sha256, s.log_current,
                       COALESCE(
                           h.served_log,
                           CASE %s WHEN 3 THEN s.served_log_3 WHEN 6 THEN s.served_log_6 WHEN 12 THEN s.served_log_12 END
                       ) AS served_log
                FROM forecast_snapshots s
                LEFT JOIN forecast_snapshot_horizons h
                  ON h.month = s.month AND h.complex_id = s.complex_id AND h.area_group = s.area_group
                 AND h.horizon = %s
                WHERE s.district = %s AND s.month <= %s
                  AND COALESCE(
                          h.served_log,
                          CASE %s WHEN 3 THEN s.served_log_3 WHEN 6 THEN s.served_log_6 WHEN 12 THEN s.served_log_12 END
                      ) IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM forecast_outcomes o
                                  WHERE o.month = s.month AND o.complex_id = s.complex_id
                                    AND o.area_group = s.area_group AND o.horizon = %s)
                ORDER BY s.month, s.complex_id, s.area_group
            """, (horizon, horizon, code, str(asof - (horizon + 2)), horizon, horizon))
            months = defaultdict(list)
            for row in pending:
                months[row["month"]].append(row)
            for month, rows in months.items():
                actual = actual_log_prices(
                    db,
                    sorted({row["complex_id"] for row in rows}),
                    pd.Period(month, freq="M") + horizon,
                    horizon=horizon,
                    district=code,
                )
                values = []
                for row in rows:
                    realized = actual.get((row["complex_id"], row["area_group"]))
                    current = row["log_current"]
                    values.append((
                        month, row["complex_id"], row["area_group"], horizon, code, row["model_sha256"],
                        100 * math.expm1(row["served_log"] - current),
                        None if realized is None else 100 * math.expm1(realized - current),
                    ))
                with db.cursor() as cursor:
                    cursor.executemany("""
                        INSERT INTO forecast_outcomes(month, complex_id, area_group, horizon, district,
                            model_sha256, predicted_pct, actual_pct)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (month, complex_id, area_group, horizon) DO NOTHING
                    """, values)
                saved += len(values)
    return saved


def snapshot_forecasts():
    """Record today's served forecasts; a failure joins the daily retry."""
    try:
        model, fingerprint = production_model(), model_fingerprint()
        with psycopg.connect(connect_timeout=8) as db:
            # Existing long rows share the mutable snapshot header and cascade on deletion.
            # Never overwrite that header or remove a research row on a production refresh.
            if db.execute("""
                SELECT 1 FROM forecast_snapshot_horizons h
                JOIN district_input_months d ON d.month = h.month
                    AND d.district = split_part(h.complex_id, ' ', 2)
                WHERE h.horizon NOT IN (3, 6, 12) LIMIT 1
            """).fetchone():
                raise ValueError("Existing research snapshot requires review")
            count = save_snapshots(db, model, fingerprint)
            approved_bytes()  # Roll back if the artifact changed while computing the batch.
        print(f"Forecast snapshot: {count} area groups.", flush=True)
        return []
    except Exception as exc:
        print(f"Forecast snapshot deferred ({type(exc).__name__}).", flush=True)
        return ["forecast:snapshot"]


def evaluate_forecast_outcomes():
    """Score the snapshots whose results became final; a failure joins the daily retry."""
    try:
        with psycopg.connect(connect_timeout=8) as db:
            count = save_outcomes(db)
        if count:
            print(f"Forecast outcomes: {count} scored rows added.", flush=True)
        return []
    except Exception as exc:
        print(f"Forecast outcomes deferred ({type(exc).__name__}).", flush=True)
        return ["forecast:outcomes"]
