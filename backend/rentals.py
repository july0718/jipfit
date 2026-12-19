"""Read-only contract statistics, independent of sale forecasts."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import median

from database import connect


KST = timezone(timedelta(hours=9))
FORMULA = "중앙값(100 × 12 × 월세 / (신규 전세 중앙값 − 보증금))"


def _month(day):
    return day.year * 12 + day.month - 1


def _summary(values):
    return {"n": len(values), "min": min(values, default=None),
            "median": median(values) if values else None, "max": max(values, default=None)}


def _recent(rows):
    # Rows are newest first. Renewals must never displace the latest ten new contracts.
    counts = defaultdict(int)
    recent = []
    for row in rows:
        kind = row["contract_kind"]
        if counts[kind] >= 10:
            continue
        counts[kind] += 1
        recent.append({"month": row["contract_date"].isoformat()[:7],
                       **{key: row[key] for key in ("area", "floor", "deposit_manwon",
                                                    "monthly_rent_manwon", "contract_kind", "rental_type")}})
    return recent


def _ratio_label(ratio):
    if ratio is None:
        return None
    if ratio >= 80:
        return "고전세가율 높음"
    return "고전세가율 주의" if ratio >= 70 else "일반 구간"


def _change_label(change):
    if change is None:
        return None
    if change <= -10:
        return "역전세 압력 높음"
    return "하락 주의" if change <= -5 else None


def _sample_label(value, left_n, right_n, classify):
    if value is None or min(left_n, right_n) < 1:
        return None
    if min(left_n, right_n) == 1:
        return "소표본 참고 (거래 1건)"
    return classify(value)


def ratio_label(ratio, jeonse_n, sale_n):
    return _sample_label(ratio, jeonse_n, sale_n, _ratio_label)


def change_label(change, current_n, previous_n):
    return _sample_label(change, current_n, previous_n, _change_label)


def _jeonse_change(current, history):
    previous = median(history) if history else None
    valid = current["n"] > 0 and previous is not None and previous > 0
    difference = current["median"] - previous if valid else None
    change = 100 * difference / previous if valid else None
    return {"status": "ok" if valid else "자료 부족", "previous_median_manwon": previous,
            "current_n": current["n"], "previous_n": len(history), "change_pct": change,
            "difference_manwon": difference, "absolute_difference_manwon": abs(difference) if valid else None,
            "label": change_label(change, current["n"], len(history))}


def _type_report(area, rentals, sales, history=()):
    jeonse = [r for r in rentals if r["rental_type"] == "jeonse"]
    monthly = [r for r in rentals if r["rental_type"] == "monthly"]
    new_j = [r for r in jeonse if r["contract_kind"] == "new"]
    new_m = [r for r in monthly if r["contract_kind"] == "new"]
    deposits = _summary([r["deposit_manwon"] for r in new_j])
    j = deposits["median"]
    s = median(r["price_manwon"] for r in sales) if sales else None
    # Compare contract months, including exactly six months in either direction.
    latest_j = _month(new_j[0]["contract_date"]) if new_j else None
    comparable = (latest_j is not None and s is not None
                  and abs(latest_j - _month(sales[0]["contract_date"])) <= 6)
    ratio = 100 * j / s if comparable else None
    bands = defaultdict(list)
    rates = []
    for row in new_m:
        deposit, rent = row["deposit_manwon"], row["monthly_rent_manwon"]
        lower = int(deposit // 5000) * 5000
        bands[lower].append(rent)
        if latest_j is not None and abs(latest_j - _month(row["contract_date"])) <= 6 and j > deposit:
            rates.append(1200 * rent / (j - deposit))
    convertible = len(new_j) >= 3 and bool(rates)
    return {
        "area": area,
        "jeonse": {**deposits, "recent": _recent(jeonse)},
        "monthly": {"n": len(new_m), "recent": _recent(monthly),
                    "bands": [{"lower": low, "upper": low + 5000, **_summary(values)}
                              for low, values in sorted(bands.items())]},
        "sale": {"n": len(sales), "median": s},
        "comparison": {"status": "ok" if comparable else "자료 부족",
                       "ratio_pct": ratio, "ratio_label": ratio_label(ratio, len(new_j), len(sales)),
                       "gap_manwon": s - j if comparable else None},
        "jeonse_change": _jeonse_change(deposits, history),
        "conversion": {"status": "ok" if convertible else "자료 부족",
                       "rate_pct": median(rates) if convertible else None,
                       "jeonse_n": len(new_j), "monthly_n": len(rates), "formula": FORMULA},
    }


def _month_start(index):
    year, month = divmod(index, 12)
    return date(year, month + 1, 1)


def rental_report(complex_id, area_group, months):
    # Current KST month counts as one. Never read contracts beyond today's date.
    today = datetime.now(KST).date()
    t = _month(today)
    start = _month_start(t - months + 1)
    # Three complete months centered on t-24, independent of the current selection.
    history_start = _month_start(t - 25)
    history_end = _month_start(t - 22) - timedelta(days=1)
    report = {"complex_id": complex_id, "area_group": area_group, "months": months,
              "start_date": start.isoformat(), "end_date": today.isoformat(),
              "history_start_date": history_start.isoformat(), "history_end_date": history_end.isoformat(),
              "source": "국토교통부 실거래가", "types": []}
    params = (complex_id, area_group, start, today)
    rentals, sales, history = defaultdict(list), defaultdict(list), defaultdict(list)
    with connect() as db:
        if db.execute("SELECT to_regclass('rental_trades') IS NOT NULL AS ready").fetchone()["ready"]:
            for row in db.execute("""
                SELECT round(area, 2) AS area, contract_date, floor, deposit_manwon,
                       monthly_rent_manwon, rental_type, contract_kind
                FROM rental_trades
                WHERE complex_id = %s AND area_group = %s
                  AND (contract_date BETWEEN %s AND %s
                       OR (contract_date BETWEEN %s AND %s AND contract_kind = 'new' AND rental_type = 'jeonse'))
                  AND contract_kind IN ('new', 'renewal')
                  AND ((rental_type = 'jeonse' AND monthly_rent_manwon = 0 AND deposit_manwon > 0)
                    OR (rental_type = 'monthly' AND monthly_rent_manwon > 0 AND deposit_manwon >= 0))
                ORDER BY contract_date DESC, fingerprint
            """, (*params, history_start, history_end)):
                if history_start <= row["contract_date"] <= history_end:
                    history[row["area"]].append(row["deposit_manwon"])
                else:
                    rentals[row["area"]].append(row)
        for row in db.execute("""
            SELECT round(area, 2) AS area, contract_date, price_manwon
            FROM trades
            WHERE complex_id = %s AND area_group = %s AND contract_date BETWEEN %s AND %s
              AND NOT is_cancelled AND price_manwon > 0 AND price_manwon < 'Infinity'::numeric
            ORDER BY contract_date DESC
        """, params):
            sales[row["area"]].append(row)
    report["types"] = [_type_report(area, rentals[area], sales[area], history[area])
                       for area in sorted(rentals.keys() | sales.keys() | history.keys())]
    return report
