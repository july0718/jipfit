"""평형 of trades and area groups, read from complex_unit_types (filled by supply_areas.py).

The API shows a 평형 only where the building register confirms it:
  - a trade has one when its exclusive area is a mapped housing type of its complex;
  - an area group has one 평형 only when every exclusive area traded in it is mapped: the 평형 of the
    largest supply area among the traded housing types (면적군 평형 = 공급면적 최대값의 평형).
Everything else stays null, and the screens show the exclusive area instead.
"""
PYEONG = 3.305785  # m² per 평


def pyeong(supply_area):
    """The 평형 people say: supply area in 평, rounded half up. None stays None."""
    return None if supply_area is None else int(float(supply_area) / PYEONG + 0.5)


# {(complex_id, area_group): (min supply, max supply)} for groups whose traded areas are all mapped.
# Only the maximum is shown; the minimum stays in the query for inspection.
# COLLATE "C" gives the same groups without the slow text sort of the locale (see complex_list.py).
GROUP_SUPPLY = """
    SELECT t.complex_id, t.area_group, min(u.supply_area) AS low, max(u.supply_area) AS high
    FROM (SELECT DISTINCT ON (complex_id COLLATE "C", area_group, round(area, 2))
                 complex_id, area_group, round(area, 2) AS area FROM trades
          WHERE NOT is_cancelled AND {where}) t
    LEFT JOIN complex_unit_types u ON u.complex_id = t.complex_id AND u.exclusive_area = t.area
    GROUP BY t.complex_id, t.area_group
    HAVING bool_and(u.complex_id IS NOT NULL)
"""


def group_pyeongs(db, where, params):
    """{(complex_id, area_group): (pyeong, pyeong)}: the 평형 of the largest supply area traded in the group, in
    both fields (pyeong_min/pyeong_max stay in the API for compatibility); where filters trades (no alias)."""
    return {(r["complex_id"], r["area_group"]): (pyeong(r["high"]), pyeong(r["high"]))
            for r in db.execute(GROUP_SUPPLY.format(where=where), params)}


def supply_statuses(db, where, params):
    """{complex_id: mapped | partial | rejected | unidentified}; complexes not checked yet are absent."""
    return {r["complex_id"]: r["status"]
            for r in db.execute(f"SELECT complex_id, status FROM complex_supply_checks WHERE {where}", params)}
