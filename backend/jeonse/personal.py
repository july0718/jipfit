"""Stage 4 read-only searches. All prices are in 만원, areas in exact m²."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from math import asin, cos, radians, sin, sqrt
from statistics import median

KST = timezone(timedelta(hours=9))
LIMIT = 12
COMFORT_RATIO = Decimal("0.90")
PRESENT = """
    SELECT c.complex_id, c.name, c.address, c.latitude, c.longitude,
           split_part(c.address, ' ', 2) AS district
    FROM public.complexes c JOIN public.complex_lifecycle_state l USING (complex_id)
    WHERE c.existence_status='현존' AND l.existence='present'
      AND l.pending_hold_code IS NULL AND l.pending_result_key IS NULL
"""


def _query(db, sql, args=()):
    from psycopg.rows import dict_row
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, args).fetchall()


def _number(value, *, zero=False):
    try:
        value = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("잘못된 수치") from None
    if not value.is_finite() or value < 0 or (not zero and value == 0):
        raise ValueError("잘못된 범위")
    return value


def _today():
    return datetime.now(KST).date()


def districts(db):
    return [row["district"] for row in _query(db, f"""
        WITH homes AS ({PRESENT})
        SELECT DISTINCT district FROM homes h WHERE district ~ '^[가-힣]+구$'
        AND EXISTS (SELECT 1 FROM public.rental_trades r
                    WHERE r.complex_id=h.complex_id AND contract_date <= %s)
        ORDER BY district
    """, (_today(),))]


def _check_district(district):
    if not isinstance(district, str) or not district.endswith("구") or len(district) < 2:
        raise ValueError("자치구를 확인하세요")


def homes(db, district):
    _check_district(district)
    rows = _query(db, f"""
        WITH homes AS ({PRESENT})
        SELECT complex_id, name, address, array_agg(DISTINCT area ORDER BY area) AS areas
        FROM homes h JOIN public.rental_trades r USING (complex_id)
        WHERE h.district=%s AND contract_date <= %s
        GROUP BY complex_id, name, address ORDER BY name, complex_id
    """, (district, _today()))
    for row in rows:
        row["areas"] = [format(area, "f") for area in row["areas"]]
    return rows


def _month(day):
    return day.year * 12 + day.month - 1


def _start(index):
    year, month = divmod(index, 12)
    return date(year, month + 1, 1)


def _stats(db, candidates, today):
    """One batch for exact pairs. KST t-11 through today and [t-25,t-22)."""
    if not candidates:
        return {}
    t = _month(today)
    start, history, end = _start(t - 11), _start(t - 25), _start(t - 22)
    rows = _query(db, """
        WITH wanted AS (
            SELECT * FROM unnest(%s::text[], %s::numeric[]) AS w(complex_id, area)
        )
        SELECT complex_id, area, contract_date, deposit_manwon AS amount, false AS sale
        FROM wanted JOIN public.rental_trades USING (complex_id, area)
        WHERE contract_kind='new' AND rental_type='jeonse'
          AND monthly_rent_manwon=0 AND deposit_manwon>0
          AND (contract_date BETWEEN %s AND %s OR
               (contract_date >= %s AND contract_date < %s))
        UNION ALL
        SELECT complex_id, area, contract_date, price_manwon, true
        FROM wanted JOIN public.trades USING (complex_id, area)
        WHERE NOT is_cancelled AND price_manwon>0 AND price_manwon<'Infinity'::numeric
          AND contract_date BETWEEN %s AND %s
    """, ([c["complex_id"] for c in candidates], [c["area"] for c in candidates],
          start, today, history, end, start, today))
    groups = defaultdict(lambda: ([], [], []))
    for row in rows:
        recent, past, sales = groups[row["complex_id"], row["area"]]
        target = sales if row["sale"] else past if row["contract_date"] < start else recent
        target.append((row["contract_date"], row["amount"]))
    return groups


def _item(home, groups, budget, distance=None):
    recent, past, sales = groups.get((home["complex_id"], home["area"]), ([], [], []))
    current, previous, sale = (median(v for _, v in rows) if rows else None
                               for rows in (recent, past, sales))
    ratio = change = None
    band = "자료 부족"
    if current is not None:
        band = "여유" if current <= budget * COMFORT_RATIO else "적정" if current <= budget else "도전"
        if previous:
            change = float(100 * (current - previous) / previous)
        if sale and abs(_month(max(recent)[0]) - _month(max(sales)[0])) <= 6:
            ratio = float(100 * current / sale)
    return dict(complex_id=home["complex_id"], name=home["name"], address=home["address"],
                area=format(home["area"], "f"), n=len(recent), band=band, ratio=ratio,
                median=float(current) if current is not None else None,
                previous=float(previous) if previous is not None else None,
                change=change, previous_n=len(past), sale_n=len(sales), distance_m=distance)


def search(db, district, budget, low, high, page=0):
    _check_district(district)
    budget, low, high = _number(budget), _number(low, zero=True), _number(high)
    if low >= high or type(page) is not int or page < 0:
        raise ValueError("면적 범위 또는 페이지를 확인하세요")
    today = _today()
    candidates = _query(db, f"""
        WITH homes AS ({PRESENT})
        SELECT DISTINCT complex_id, name, address, area
        FROM homes h JOIN public.rental_trades r USING (complex_id)
        WHERE h.district=%s AND area >= %s AND area < %s AND contract_date <= %s
        ORDER BY name, complex_id, area
    """, (district, low, high, today))
    selected = candidates[page * LIMIT:(page + 1) * LIMIT]
    stats = _stats(db, selected, today)
    return {"items": [_item(c, stats, budget) for c in selected], "total": len(candidates)}


def _distance(origin, other):
    coords = [row[key] for row in (origin, other) for key in ("latitude", "longitude")]
    if any(v is None or not -limit <= v <= limit for v, limit in zip(coords, (90, 180, 90, 180))):
        return None
    a, b, c, d = map(radians, coords)
    h = sin((c-a)/2)**2 + cos(a)*cos(c)*sin((d-b)/2)**2
    return 12742000 * asin(sqrt(min(1, h)))


def renewal(db, district, complex_id, area, deposit):
    _check_district(district)
    area, scenario = _number(area), _number(deposit) * Decimal("1.05")
    today = _today()
    # Include adjacent districts. Bounding box only prunes far-away Seoul homes.
    rows = _query(db, f"""
        WITH homes AS ({PRESENT}), origin AS (
            SELECT * FROM homes WHERE district=%s AND complex_id=%s
        )
        SELECT DISTINCT h.complex_id, h.name, h.address, h.latitude, h.longitude, r.area
        FROM homes h JOIN public.rental_trades r USING (complex_id) CROSS JOIN origin o
        WHERE r.contract_date <= %s AND (
            (h.complex_id=o.complex_id AND r.area=%s) OR
            (h.complex_id<>o.complex_id AND r.area BETWEEN %s AND %s
             AND abs(h.latitude-o.latitude)<=0.04 AND abs(h.longitude-o.longitude)<=0.05))
    """, (district, complex_id, today, area, area - 5, area + 5))
    origin = next((row for row in rows if row["complex_id"] == complex_id), None)
    if not origin:
        raise ValueError("현재 단지와 면적을 확인하세요")
    nearby = []
    for row in rows:
        distance = _distance(origin, row)
        if row is not origin and distance is not None and distance <= 3000:
            nearby.append((distance, row))
    nearby.sort(key=lambda p: (p[0], p[1]["complex_id"], abs(p[1]["area"] - area), p[1]["area"]))
    stats = _stats(db, [origin] + [row for _, row in nearby], today)
    alternatives = {}
    for distance, row in nearby:
        item = _item(row, stats, scenario, round(distance))
        if item["band"] in ("여유", "적정"):
            alternatives.setdefault(row["complex_id"], item)
            if len(alternatives) == LIMIT:
                break
    return {"current": _item(origin, stats, scenario), "scenario": float(scenario),
            "items": list(alternatives.values())}
