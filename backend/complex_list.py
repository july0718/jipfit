import json
from math import expm1, isfinite

from feature_registry import CORE_NAMES
from inference import confidence_tier, forecast_log_offset, load_model, predict_growth, report_unserved, servable
from model_contract import artifact_horizons
from public_forecast import PUBLIC_HORIZONS
from unit_types import group_pyeongs, pyeong, supply_statuses


def load_home_rows(db, *, district=None, include_sort=True, model=None):
    metadata = "c.name, c.address, c.built, c.latitude, c.longitude,"
    scope = (district, district)
    rows = db.execute(f"""
        SELECT c.complex_id, {metadata}
               a.area_group, a.representative_area,
               (m.complex_id IS NOT NULL) AS predictable,
               CASE WHEN m.complex_id IS NOT NULL THEN COALESCE(m.confidence_tier, 'high') ELSE NULL END AS confidence_tier,
               m.count12 AS input_count12, m.month AS input_month,
               COALESCE(ls.existence = 'demolished', FALSE) AS demolition_confirmed
        FROM complexes c JOIN area_groups a USING (complex_id)
        LEFT JOIN complex_lifecycle_state ls USING (complex_id)
        LEFT JOIN district_input_months d ON d.district=split_part(c.complex_id,' ',2)
        LEFT JOIN model_inputs m ON m.complex_id=c.complex_id AND m.area_group=a.area_group AND m.month=d.month
        WHERE (%s::text IS NULL OR split_part(c.complex_id, ' ', 2) = %s)
        ORDER BY c.name, c.complex_id, a.area_group
    """, scope).fetchall()
    for row in rows:
        if isinstance(row, dict):
            row["demolition_confirmed"] = bool(row.get("demolition_confirmed", False))
            count12 = row.pop("input_count12", None)
            month = row.pop("input_month", None)
            cutoff = getattr(model, "serving_cutoff", None)
            if cutoff and (not month or month < cutoff):
                row.update(predictable=False, confidence_tier=None)
            if row.get("confidence_tier") is not None:      # The same rule as the /api/predict response.
                row["confidence_tier"] = confidence_tier({"count12": count12,
                                                          "confidence_tier": row["confidence_tier"]})
    if not include_sort:
        return rows
    stats = {r["complex_id"]: r for r in db.execute("""
        SELECT complex_id, count(*) AS trade_count, max(contract_date) AS last_trade
        FROM trades
        WHERE NOT is_cancelled AND (%s::text IS NULL OR split_part(complex_id, ' ', 2) = %s)
        GROUP BY complex_id
    """, scope)}
    # The latest valid trade of each area group: its price, contract date and recorded exclusive area all
    # describe the same trade, so a marker never pairs one trade's price with another's date or area.
    # COLLATE "C" only speeds up the sort (5x on real data): it keeps one row per group, so the order of the
    # complexes does not matter, and the locale's text order is what made this query slow.
    last_trades = {(r["complex_id"], r["area_group"]): r for r in db.execute("""
        SELECT t.complex_id, t.area_group, t.price_manwon, t.contract_date, t.area, u.supply_area
        FROM (SELECT DISTINCT ON (t.complex_id COLLATE "C", t.area_group) t.*
              FROM trades t
              WHERE NOT t.is_cancelled AND (%s::text IS NULL OR split_part(t.complex_id, ' ', 2) = %s)
              ORDER BY t.complex_id COLLATE "C", t.area_group, t.contract_date DESC, t.trade_id DESC) t
        LEFT JOIN complex_unit_types u ON u.complex_id = t.complex_id AND u.exclusive_area = round(t.area, 2)
    """, scope)}
    district_filter = "(%s::text IS NULL OR split_part(complex_id, ' ', 2) = %s)"
    group_pyeong = group_pyeongs(db, district_filter, scope)
    statuses = supply_statuses(db, district_filter, scope)
    # The stored sequences and extra features are large: a column the model does not read is blanked in the
    # database (a no-op while it does not exist yet).
    features = getattr(model, "features", None)
    blanked = []
    if model is not None and getattr(model, "input_kind", None) != "sequence":
        blanked.append("sequence")
    if features is not None and set(features) <= CORE_NAMES:
        blanked.append("extra")
    blanked = json.dumps(dict.fromkeys(blanked))
    inputs = db.execute("""
        SELECT m.* FROM model_inputs i
        JOIN district_input_months d ON d.district=split_part(i.complex_id,' ',2) AND i.month=d.month
        CROSS JOIN LATERAL jsonb_populate_record(i, %s::jsonb) m
        WHERE (%s::text IS NULL OR d.district = %s)
        ORDER BY m.complex_id, m.area_group
    """, (blanked, *scope)).fetchall()
    # Expected change (%) per area group and horizon, from the same input month as /api/predict.
    returns = {}
    unserved = set()
    if inputs:
        active_model = model if model is not None else load_model()
        horizons = artifact_horizons(active_model)
        # A row without a required value has no forecast; the other area groups and complexes are served.
        cutoff = getattr(active_model, "serving_cutoff", None)
        candidates = [row for row in inputs if not cutoff or (row.get("month") or "") >= cutoff]
        served = servable(active_model, candidates)
        report_unserved("home list", active_model, candidates, served)
        unserved = ({(row["complex_id"], row["area_group"]) for row in inputs}
                    - {(row["complex_id"], row["area_group"]) for row in served})
        for row, rates in zip(served, predict_growth(active_model, served) if served else [], strict=True):
            returns[row["complex_id"], row["area_group"]] = {
                horizon: 100 * expm1(forecast_log_offset(row, horizon) + float(rate))
                for horizon, rate in zip(horizons, rates, strict=True)
                if horizon in PUBLIC_HORIZONS and isfinite(float(rate))
            }
    # sort_returns keeps its old meaning for existing clients: the smallest area group that has inputs.
    sort_returns = {}
    for (cid, _), value in sorted(returns.items()):
        sort_returns.setdefault(cid, value)
    for row in rows:
        cid = row["complex_id"]
        key = cid, row["area_group"]
        last = last_trades.get(key) or {}
        if key in unserved:
            # The row has an input but no forecast: it must not be listed as predictable.
            row["predictable"] = False
            row["confidence_tier"] = None
        price = last.get("price_manwon")
        priced = price is not None and isfinite(float(price))
        row["marker_price_manwon"] = price if priced else None
        row["last_contract_date"] = last.get("contract_date") if priced else None
        row["last_area"] = last.get("area") if priced else None
        row["last_supply_area"] = last.get("supply_area") if priced else None
        row["pyeong_min"], row["pyeong_max"] = group_pyeong.get(key, (None, None))
        # The marker names the same 평형 as its area group; without one, the latest trade's own.
        row["last_pyeong"] = row["pyeong_max"] if row["pyeong_max"] is not None else pyeong(row["last_supply_area"])
        row["supply_status"] = statuses.get(cid)
        stat = stats.get(cid, {})
        row.update(trade_count=stat.get("trade_count", 0), last_trade=stat.get("last_trade"),
                   returns=returns.get(key, {}), sort_returns=sort_returns.get(cid, {}))
    return rows
