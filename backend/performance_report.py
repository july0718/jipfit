"""The body of GET /api/performance: stored aggregates only, never a per-complex value and no model run."""
import pandas as pd

from districts import DISTRICTS
from public_forecast import PUBLIC_HORIZONS


def backtest_run(db, role):
    return db.execute("""
        SELECT model_sha256, model_cutoff, test_start, test_end, as_of, imported_at
        FROM forecast_backtest_runs WHERE role = %s
    """, (role,)).fetchone()


def backtest_metrics(db, role, scope):
    rows = db.execute("""
        SELECT m.district, m.month, m.horizon, m.model, m.eligible, m.scored, m.mae_pp, m.bias_pp,
               m.direction_pct, m.coverage_pct, p.price_mape_pct, p.price_medape_pct, p.price_n
        FROM forecast_backtest_metrics m JOIN forecast_backtest_runs r USING (role)
        LEFT JOIN forecast_official_prices p
          ON m.role = 'official' AND m.scope = 'horizon' AND m.model = 'seoul'
         AND (r.model_sha256, r.model_cutoff, r.test_start, r.test_end, r.as_of)
           = (p.model_sha256, p.model_cutoff, p.test_start, p.test_end, p.as_of)
         AND m.horizon = p.horizon AND m.scored = p.price_n AND m.eligible = p.eligible
         AND abs(m.mae_pp - p.mae_pp) < 1e-9 AND abs(m.bias_pp - p.bias_pp) < 1e-9
        WHERE m.role = %s AND m.scope = %s AND m.horizon IN (3,6,12)
        ORDER BY m.district, m.month, m.horizon, m.model DESC
    """, (role, scope)).fetchall()
    result = []
    for row in rows:
        if row["horizon"] not in PUBLIC_HORIZONS:
            continue
        if (role, scope, row["model"]) == ("official", "horizon", "seoul"):
            row.update(price_n=row.get("price_n") or 0, price_status="ok" if row.get("price_n") else "insufficient",
                       interval80_n=0, interval80_coverage_pct=None)
        else:
            row = without(row, "price_n", "price_mape_pct", "price_medape_pct")
        result.append(row)
    return result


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


# Same lag as forecast_tracking. Never infer results from future snapshots.
# Use the stored evaluation month if a district no longer has model inputs.
def live(db):
    totals = db.execute("""
        SELECT min(month) AS first_month, max(month) AS latest_month, count(*) AS snapshot_rows
        FROM forecast_snapshots s
        WHERE served_log_3 IS NOT NULL OR served_log_6 IS NOT NULL OR served_log_12 IS NOT NULL
           OR EXISTS (SELECT FROM forecast_snapshot_horizons h WHERE h.horizon IN (3,6,12)
                      AND (s.month,s.complex_id,s.area_group) = (h.month,h.complex_id,h.area_group))
    """).fetchone()
    rows = db.execute("""
        WITH issued AS (
            SELECT s.model_sha256, s.month, s.complex_id, s.area_group, h.horizon,
                   s.indexed_reference, q.low_pct, q.high_pct, q.return_pct
            FROM forecast_snapshots s
            CROSS JOIN LATERAL (VALUES (3,s.served_log_3),(6,s.served_log_6),(12,s.served_log_12))
                AS h(horizon,served_log)
            LEFT JOIN forecast_snapshot_horizons q
              ON (q.month,q.complex_id,q.area_group,q.horizon) = (s.month,s.complex_id,s.area_group,h.horizon)
            WHERE h.served_log IS NOT NULL OR q.served_log IS NOT NULL
        ), pairs AS (
            SELECT month, complex_id, area_group, model_sha256, horizon,
                   i.low_pct, i.high_pct, i.return_pct, i.indexed_reference,
                   o.predicted_pct, o.actual_pct, o.evaluated_at
            FROM issued i FULL JOIN (SELECT * FROM forecast_outcomes WHERE horizon IN (3,6,12)) o
              USING (month, complex_id, area_group, model_sha256, horizon)
        ), dated AS (
            SELECT p.*, d.month AS district_month,
                   to_char(evaluated_at AT TIME ZONE 'Asia/Seoul','YYYY-MM') AS evaluated_month,
                   to_char(to_date(p.month,'YYYY-MM') + make_interval(months => horizon + 2),'YYYY-MM') AS due
            FROM pairs p LEFT JOIN district_input_months d ON d.district = split_part(p.complex_id,' ',2)
        ), checked AS (
            SELECT *, coalesce(district_month, evaluated_month) AS as_of,
                   -- A later district update cannot legitimize a premature evaluation.
                   evaluated_month IS NOT NULL AND due <= evaluated_month
                       AND (district_month IS NULL OR due <= district_month) AS final,
                   predicted_pct > '-Infinity' AND predicted_pct < 'Infinity'
                   AND actual_pct > -100 AND actual_pct < 'Infinity' AS valid
            FROM dated
        ), errors AS (
            SELECT *,
                   CASE WHEN final AND valid THEN
                       100 * abs(predicted_pct - actual_pct) / (100 + actual_pct)
                   END AS ape,
                   -- Issued intervals may use an indexed reference while outcomes
                   -- use log_current. Convert actual to the issued percentage base.
                   CASE WHEN final AND valid AND low_pct > '-Infinity' AND high_pct < 'Infinity'
                             AND low_pct <= high_pct AND return_pct > -100 AND return_pct < 'Infinity'
                             AND predicted_pct > -100 THEN
                       (CASE WHEN indexed_reference AND return_pct <> predicted_pct THEN
                            (100 + actual_pct)::numeric * (100 + return_pct)::numeric
                            / (100 + predicted_pct)::numeric - 100
                        ELSE actual_pct::numeric END) BETWEEN low_pct::numeric AND high_pct::numeric
                   END AS included
            FROM checked
        ), models AS (
            SELECT model_sha256, min(month) AS first_month FROM errors GROUP BY model_sha256
        )
        SELECT h.horizon, m.model_sha256,
               count(DISTINCT o.month) FILTER (WHERE final) AS months,
               count(*) FILTER (WHERE final) AS eligible,
               count(*) FILTER (WHERE final AND valid) AS scored,
               avg(abs(o.predicted_pct - o.actual_pct)) FILTER (WHERE final AND valid) AS mae_pp,
               avg(o.predicted_pct - o.actual_pct) FILTER (WHERE final AND valid) AS bias_pp,
               (100 * avg((sign(o.predicted_pct) = sign(o.actual_pct))::int)
                    FILTER (WHERE final AND valid))::float8 AS direction_pct,
               (100.0 * count(*) FILTER (WHERE final AND valid)
                    / NULLIF(count(*) FILTER (WHERE final), 0))::float8 AS coverage_pct,
               avg(abs(o.actual_pct)) FILTER (WHERE final AND valid) AS flat_mae_pp,
               coalesce(min(o.month) FILTER (WHERE final), min(o.month)) AS price_start,
               coalesce(max(o.month) FILTER (WHERE final), max(o.month)) AS price_end,
               max(as_of) AS price_as_of, count(ape) AS price_n,
               CASE WHEN count(ape)>0 THEN 'ok' WHEN bool_or(final) THEN 'insufficient'
                    ELSE 'pending' END AS price_status,
               avg(ape)::float8 AS price_mape_pct,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY ape::float8) AS price_medape_pct,
               count(*) FILTER (WHERE final AND actual_pct IS NULL) AS price_missing_n,
               count(*) FILTER (WHERE NOT final) AS price_immature_n,
               count(*) FILTER (WHERE final AND actual_pct IS NOT NULL AND NOT valid) AS price_invalid_n,
               0 AS price_duplicate_n, -- both source primary keys enforce uniqueness
               count(included) AS interval80_n, (100 * avg(included::int))::float8 AS interval80_coverage_pct
        FROM models m CROSS JOIN (VALUES (3),(6),(12)) AS h(horizon)
        LEFT JOIN errors o ON o.model_sha256 = m.model_sha256 AND o.horizon = h.horizon
        GROUP BY h.horizon, m.model_sha256, m.first_month
        ORDER BY h.horizon, m.first_month, m.model_sha256
    """).fetchall()
    by_horizon = [r for r in rows if r["horizon"] in PUBLIC_HORIZONS]
    scored = {r["horizon"] for r in by_horizon if r["eligible"]}
    first = totals["first_month"]
    next_result = {str(h): str(pd.Period(first, freq="M") + h + 2)
                   for h in PUBLIC_HORIZONS if h not in scored} if first else {}
    return {**totals, "by_horizon": by_horizon, "next_result": next_result}


def load_performance(db, current_model):
    """db returns rows as dicts (database.connect)."""
    return {"backtest": backtest(db), "live": live(db), "current_model": current_model}
