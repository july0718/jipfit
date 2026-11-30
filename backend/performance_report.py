"""The body of GET /api/performance: stored aggregates only, never a per-complex value and no model run."""
import pandas as pd

from districts import DISTRICTS
from inference import HORIZONS
from model_contract import ALL_HORIZONS


def backtest_run(db, role):
    return db.execute("""
        SELECT model_sha256, model_cutoff, test_start, test_end, as_of, imported_at
        FROM forecast_backtest_runs WHERE role = %s
    """, (role,)).fetchone()


def backtest_metrics(db, role, scope):
    return db.execute("""
        SELECT district, month, horizon, model, eligible, scored, mae_pp, bias_pp, direction_pct, coverage_pct
        FROM forecast_backtest_metrics WHERE role = %s AND scope = %s
        ORDER BY district, month, horizon, model DESC
    """, (role, scope)).fetchall()


def without(row, *keys):
    return {key: value for key, value in row.items() if key not in keys}


def backtest(db):
    official = backtest_run(db, "official")
    if official is not None:
        official["by_horizon"] = [without(row, "district", "month")
                                  for row in backtest_metrics(db, "official", "horizon")]
        official["by_district"] = [
            {"district": row["district"], "name": DISTRICTS.get(row["district"], row["district"]),
             **without(row, "district", "month")}
            for row in backtest_metrics(db, "official", "district")]
    trend = backtest_run(db, "trend")
    if trend is not None:
        trend["by_month"] = [without(row, "district") for row in backtest_metrics(db, "trend", "month")]
    return {"official": official, "trend": trend}


def live(db):
    totals = db.execute("""
        SELECT min(month) AS first_month, max(month) AS latest_month, count(*) AS snapshot_rows
        FROM forecast_snapshots
    """).fetchone()
    # Report horizons actually observed in snapshots/outcomes (defaulting to 3, 6, 12m).
    active_horizons = {
        int(row["horizon"])
        for row in db.execute("""
            SELECT DISTINCT horizon FROM forecast_snapshot_horizons
            UNION SELECT DISTINCT horizon FROM forecast_outcomes
        """).fetchall()
    }
    horizons = tuple(h for h in ALL_HORIZONS if h in HORIZONS or h in active_horizons)
    values_sql = ", ".join(f"({int(h)})" for h in horizons)
    # Each model is reported on its own, so figures from before and after a replacement never mix.
    by_horizon = db.execute(f"""
        WITH models AS (
            SELECT model_sha256, min(month) AS first_month FROM (
                SELECT model_sha256, month FROM forecast_snapshots
                UNION ALL SELECT model_sha256, month FROM forecast_outcomes
            ) AS served GROUP BY model_sha256
        )
        SELECT h.horizon, m.model_sha256, count(DISTINCT o.month) AS months,
               count(o.month) AS eligible, count(o.actual_pct) AS scored,
               avg(abs(o.predicted_pct - o.actual_pct)) AS mae_pp,
               avg(o.predicted_pct - o.actual_pct) AS bias_pp,
               (100 * avg(CASE WHEN o.actual_pct IS NULL THEN NULL
                               WHEN sign(o.predicted_pct) = sign(o.actual_pct) THEN 1
                               ELSE 0 END))::float8 AS direction_pct,
               (100.0 * count(o.actual_pct) / NULLIF(count(o.month), 0))::float8 AS coverage_pct,
               avg(abs(o.actual_pct)) AS flat_mae_pp
        FROM models m
        CROSS JOIN (VALUES {values_sql}) AS h(horizon)
        LEFT JOIN forecast_outcomes o ON o.model_sha256 = m.model_sha256 AND o.horizon = h.horizon
        GROUP BY h.horizon, m.model_sha256, m.first_month
        ORDER BY h.horizon, m.first_month, m.model_sha256
    """).fetchall()
    scored = {row["horizon"] for row in db.execute("SELECT DISTINCT horizon FROM forecast_outcomes").fetchall()}
    first = totals["first_month"]
    # The first month's result is final two months after its target month.
    next_result = {str(h): str(pd.Period(first, freq="M") + h + 2)
                   for h in horizons if h not in scored} if first else {}
    return {**totals, "by_horizon": by_horizon, "next_result": next_result}


def load_performance(db, current_model):
    """db returns rows as dicts (database.connect)."""
    return {"backtest": backtest(db), "live": live(db), "current_model": current_model}
