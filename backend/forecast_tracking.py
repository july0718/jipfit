"""Live forecast tracking: record the forecasts the site serves and score them once their results are known.

The daily updater runs both steps after the day's changes; a failed step returns a label that joins the
daily retry. Only aggregates of these tables leave the server (performance_report.py).
"""
from collections import defaultdict
from functools import lru_cache
import math

import numpy as np
import pandas as pd
import psycopg

from districts import DISTRICTS
from features import monthly_ppm, target_ppm, valid_trades
from inference import HORIZONS, forecast_many, indexed_reference_enabled, load_model, model_fingerprint


@lru_cache(maxsize=1)
def production_model():
    return load_model()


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
    rows = [row for row in rows if row["complex_id"].split(" ")[1] in codes]
    indexed = indexed_reference_enabled()
    values = []
    for row, result in zip(rows, forecast_many(model, rows), strict=True):
        area = result["representative_area"]
        served = [math.log(item["price_manwon"] / area) for item in result["forecasts"]]
        returns = [item["return_percent"] for item in result["forecasts"]]
        if not all(map(math.isfinite, (area, row["log_current"], *served, *returns))):
            raise ValueError("Non-finite forecast")
        values.append((result["as_of"], row["complex_id"], row["area_group"], codes[row["complex_id"].split(" ")[1]],
                       area, row["log_current"], *served, *returns, indexed,
                       fingerprint["sha256"], fingerprint["cutoff"]))
    with db.cursor() as cursor:
        cursor.executemany("""
            INSERT INTO forecast_snapshots(month, complex_id, area_group, district, representative_area,
                log_current, served_log_3, served_log_6, served_log_12, return_3, return_6, return_12,
                indexed_reference, model_sha256, model_cutoff)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (month, complex_id, area_group) DO UPDATE SET
                district = EXCLUDED.district, representative_area = EXCLUDED.representative_area,
                log_current = EXCLUDED.log_current, served_log_3 = EXCLUDED.served_log_3,
                served_log_6 = EXCLUDED.served_log_6, served_log_12 = EXCLUDED.served_log_12,
                return_3 = EXCLUDED.return_3, return_6 = EXCLUDED.return_6, return_12 = EXCLUDED.return_12,
                indexed_reference = EXCLUDED.indexed_reference, model_sha256 = EXCLUDED.model_sha256,
                model_cutoff = EXCLUDED.model_cutoff, updated_at = now()
        """, values)
        # A group that left this month's inputs (deleted, merged, no longer predictable) is no longer served.
        cursor.execute("""
            DELETE FROM forecast_snapshots s
            USING district_input_months d
            WHERE s.month = d.month AND split_part(s.complex_id, ' ', 2) = d.district
              AND NOT EXISTS (SELECT 1 FROM model_inputs m
                              JOIN area_groups a ON a.complex_id = m.complex_id AND a.area_group = m.area_group
                              WHERE m.month = s.month AND m.complex_id = s.complex_id
                                AND m.area_group = s.area_group)
        """)
    return len(values)


def actual_log_prices(db, complex_ids, end):
    """Realized log price per ㎡ of the target window ending in month ``end``, by (complex, area group).

    The same trade filters and medians as the training targets (train_seoul.read_trades, audit_panel).
    A group without a trade in the window has no entry.
    """
    rows = fetch(db, """
        SELECT t.complex_id, t.area_group, t.contract_date, t.area::float8 AS area,
               t.price_manwon::float8 AS price_manwon, c.built
        FROM trades t JOIN complexes c USING (complex_id)
        WHERE t.complex_id = ANY(%s::text[]) AND NOT t.is_cancelled
          AND t.contract_date >= %s AND t.contract_date < %s
          AND NOT EXISTS (SELECT 1 FROM complex_training_exclusions x
                          WHERE x.complex_id = t.complex_id AND t.contract_date >= x.exclude_from)
    """, (complex_ids, (end - 2).start_time.date(), (end + 1).start_time.date()))
    if not rows:
        return {}
    trades = pd.DataFrame(rows)
    dates = pd.to_datetime(trades.contract_date)
    valid = valid_trades(trades, dates)
    if not valid.any():
        return {}
    trades = trades.loc[valid].assign(period=dates.loc[valid].dt.to_period("M"))
    trades["ppm"] = trades.price_manwon / trades.area
    return np.log(target_ppm(monthly_ppm(trades), end)).dropna().to_dict()


def save_outcomes(db):
    """Score, once, every snapshot whose target is final: month + horizon + 2 <= the district's input month."""
    anchors = dict(db.execute("SELECT district, month FROM district_input_months").fetchall())
    saved = 0
    for code, name in DISTRICTS.items():
        if name not in anchors:
            continue
        asof = pd.Period(anchors[name], freq="M")
        for horizon in HORIZONS:
            pending = fetch(db, """
                SELECT s.month, s.complex_id, s.area_group, s.model_sha256, s.log_current,
                       s.served_log_3, s.served_log_6, s.served_log_12
                FROM forecast_snapshots s
                WHERE s.district = %s AND s.month <= %s
                  AND NOT EXISTS (SELECT 1 FROM forecast_outcomes o
                                  WHERE o.month = s.month AND o.complex_id = s.complex_id
                                    AND o.area_group = s.area_group AND o.horizon = %s)
                ORDER BY s.month, s.complex_id, s.area_group
            """, (code, str(asof - (horizon + 2)), horizon))
            months = defaultdict(list)
            for row in pending:
                months[row["month"]].append(row)
            for month, rows in months.items():
                actual = actual_log_prices(db, sorted({row["complex_id"] for row in rows}),
                                           pd.Period(month, freq="M") + horizon)
                values = []
                for row in rows:
                    realized = actual.get((row["complex_id"], row["area_group"]))
                    current = row["log_current"]
                    values.append((
                        month, row["complex_id"], row["area_group"], horizon, code, row["model_sha256"],
                        100 * math.expm1(row[f"served_log_{horizon}"] - current),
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
        with psycopg.connect(connect_timeout=8) as db:
            count = save_snapshots(db, production_model(), model_fingerprint())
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
