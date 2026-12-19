"""Read-only market summary per district for /api/districts.

Reads model_inputs (district apartment index changes), district_monthly_indicators (jeonse index) and trades
(counts). Writes nothing, so model inputs, forecasts and the backtest records are untouched.
"""
import math

from districts import DISTRICTS

# One index value per district and month; the column keeps its legacy name. Each district uses its own served
# month, so a district whose refresh is ahead of or behind the others still gets its summary.
INDEX_SQL = """
    SELECT split_part(m.complex_id, ' ', 2) AS name, m.month,
           max(m.gwangjin_apt_index_change_3m) AS change_3m, max(m.gwangjin_apt_index_change_12m) AS change_12m
    FROM model_inputs m
    JOIN district_input_months d ON d.district = split_part(m.complex_id, ' ', 2) AND d.month = m.month
    GROUP BY 1, 2
"""

JEONSE_SQL = """
    SELECT district AS code, month, value FROM district_monthly_indicators
    WHERE metric = 'jeonse_index' AND value > 0
"""

TRADES_SQL = """
    SELECT split_part(complex_id, ' ', 2) AS name,
           count(*) FILTER (WHERE contract_date >= current_date - interval '1 year') AS trades_1y,
           count(*) AS trades_3y
    FROM trades
    WHERE NOT is_cancelled AND price_manwon > 0 AND contract_date >= current_date - interval '3 years'
    GROUP BY 1
"""


def log_percent(value):
    """A log change as a percent (0.0953 → 10.0), or None when missing."""
    if value is None or not math.isfinite(float(value)):
        return None
    return round((math.exp(float(value)) - 1) * 100, 2)


def month_before(month, months):
    year, mon = map(int, month.split("-"))
    total = year * 12 + mon - 1 - months
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def jeonse_changes(rows):
    """{district name: (latest month, 12-month change in percent or None)} from jeonse index rows keyed by code."""
    series = {}
    for row in rows:
        name = DISTRICTS.get(str(row["code"]))
        if name:
            series.setdefault(name, {})[row["month"]] = float(row["value"])
    result = {}
    for name, values in series.items():
        latest = max(values)
        before = values.get(month_before(latest, 12))
        change = round((values[latest] / before - 1) * 100, 2) if before else None
        result[name] = (latest, change)
    return result


def build_summaries(index_rows, jeonse_rows, trade_rows):
    """{district name: summary} for every district; values without data are None, counts without trades 0."""
    index = {row["name"]: row for row in index_rows}
    jeonse = jeonse_changes(jeonse_rows)
    trades = {row["name"]: row for row in trade_rows}
    summaries = {}
    for name in DISTRICTS.values():
        row = index.get(name) or {}
        jeonse_month, jeonse_change = jeonse.get(name, (None, None))
        counts = trades.get(name) or {}
        summaries[name] = {
            "index_month": row.get("month"),
            "apt_index_change_3m": log_percent(row.get("change_3m")),
            "apt_index_change_12m": log_percent(row.get("change_12m")),
            "jeonse_month": jeonse_month,
            "jeonse_index_change_12m": jeonse_change,
            "trades_1y": int(counts.get("trades_1y") or 0),
            "trades_3y": int(counts.get("trades_3y") or 0),
        }
    return summaries


def average_return(rows, months):
    """The plain mean of the served forecasts (%) for this many months over complex area groups, or None."""
    values = []
    for row in rows:
        returns = row.get("returns") or {}
        value = returns.get(months, returns.get(str(months)))
        if row.get("predictable") and value is not None and math.isfinite(float(value)):
            values.append(float(value))
    return round(sum(values) / len(values), 2) if values else None


def district_summaries(db):
    """Runs on a dict-row connection (database.connect)."""
    has_jeonse = db.execute(
        "SELECT to_regclass('district_monthly_indicators') IS NOT NULL AS ok").fetchone()["ok"]
    return build_summaries(db.execute(INDEX_SQL).fetchall(),
                           db.execute(JEONSE_SQL).fetchall() if has_jeonse else [],
                           db.execute(TRADES_SQL).fetchall())
