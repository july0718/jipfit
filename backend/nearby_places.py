"""Display-only context for a forecast explanation, read from the facility tables.

One SELECT by complex_id reads complex_facilities.nearby and the oldest monthly refresh month of the
living-facility sources. A missing row, an unlocated complex or a database error returns None, so the
forecast and its explanation continue.
"""
import json

SEED_AS_OF = "2026-12-17"
SOURCE = ("서울 열린데이터광장 대규모점포·병원 인허가 및 주요 공원, 공공데이터포털 전국도시공원정보표준데이터"
          "(서울 1만㎡ 이상), 나이스 학원교습소정보(입시·검정 및 보습 학원)")
NOTE = "예측에 쓰지 않은 참고 정보"
NEARBY_SOURCES = ("marts", "hospitals", "parks", "academies")
QUERY = """
    SELECT cf.nearby,
           (SELECT min(fs.refreshed_month) FROM facility_sources fs
             WHERE fs.source IN ('marts', 'hospitals', 'parks', 'academies')) AS refreshed_month
    FROM complex_facilities cf
    WHERE cf.complex_id = %s
"""


def _fetch(complex_id):
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(row_factory=dict_row, connect_timeout=5) as db:
        return db.execute(QUERY, (complex_id,)).fetchone()


def nearby(complex_id):
    if not complex_id:
        return None
    try:
        row = _fetch(complex_id)
        if not row:
            return None
        item = row["nearby"]
        if isinstance(item, str):
            item = json.loads(item)
        if not isinstance(item, dict):
            return None
        return {**item, "source": SOURCE, "as_of": row["refreshed_month"] or SEED_AS_OF, "note": NOTE}
    except Exception:
        return None
