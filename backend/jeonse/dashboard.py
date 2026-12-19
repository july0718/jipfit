"""Read-only, exact-area dashboard."""
from collections import defaultdict
from datetime import datetime, timedelta

from psycopg.rows import dict_row

from molit import area_group as group_for
from rentals import KST, _month, _month_start, _type_report


def report(db, complex_id, area_group, months, extra_areas=()):
    if months not in (6, 12):
        raise ValueError("지원하지 않는 조회 기간")
    today = datetime.now(KST).date()
    t = _month(today)
    start = _month_start(t - months + 1)
    # Current month through today only. Compare against t-25 through t-23.
    history_start = _month_start(t - 25)
    history_end = _month_start(t - 22) - timedelta(days=1)
    rentals, sales, history = defaultdict(list), defaultdict(list), defaultdict(list)
    with db.cursor(row_factory=dict_row) as cur:
        # The selected group anchors the UI only. Keep inactive areas selectable.
        areas = {row["area"] for row in cur.execute("""
            SELECT area FROM public.rental_trades
            WHERE complex_id = %s AND contract_date <= %s
            UNION
            SELECT area FROM public.trades
            WHERE complex_id = %s AND contract_date <= %s AND NOT is_cancelled
              AND area > 0 AND area < 'Infinity'::numeric
              AND price_manwon > 0 AND price_manwon < 'Infinity'::numeric
        """, (complex_id, today, complex_id, today))}
        areas.update(extra_areas)
        for row in cur.execute("""
            SELECT area, contract_date, floor, deposit_manwon, monthly_rent_manwon,
                   rental_type, contract_kind
            FROM public.rental_trades
            WHERE complex_id = %s AND contract_kind IN ('new', 'renewal')
              AND (contract_date BETWEEN %s AND %s
                   OR (contract_date BETWEEN %s AND %s
                       AND contract_kind = 'new' AND rental_type = 'jeonse'))
              AND ((rental_type = 'jeonse' AND monthly_rent_manwon = 0 AND deposit_manwon > 0)
                OR (rental_type = 'monthly' AND monthly_rent_manwon > 0 AND deposit_manwon >= 0))
            ORDER BY contract_date DESC, fingerprint
        """, (complex_id, start, today, history_start, history_end)):
            if history_start <= row["contract_date"] <= history_end:
                history[row["area"]].append(row["deposit_manwon"])
            else:
                rentals[row["area"]].append(row)
        for row in cur.execute("""
            SELECT area, contract_date, price_manwon FROM public.trades
            WHERE complex_id = %s AND contract_date BETWEEN %s AND %s AND NOT is_cancelled
              AND area > 0 AND area < 'Infinity'::numeric
              AND price_manwon > 0 AND price_manwon < 'Infinity'::numeric
            ORDER BY contract_date DESC
        """, (complex_id, start, today)):
            sales[row["area"]].append(row)

    types = []
    for area in sorted(areas):
        item = _type_report(area, rentals[area], sales[area], history[area])
        item.update(exclusive_m2=format(area, "f"), area_group=group_for(area))
        for metric, key in ((item["comparison"], "ratio_label"), (item["jeonse_change"], "label")):
            if metric[key] == "소표본 참고 (거래 1건)":
                metric[key] = "소표본 주의(N=1)"
        types.append(item)
    return {"complex_id": complex_id, "area_group": area_group, "months": months,
            "start_date": start.isoformat(), "end_date": today.isoformat(),
            "history_start_date": history_start.isoformat(), "history_end_date": history_end.isoformat(),
            "source": "국토교통부 실거래가", "types": types}
