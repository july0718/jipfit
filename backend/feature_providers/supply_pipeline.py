"""Housing supply pipeline & nearby urban renewal supply pressure features (plan-long-horizon §2-3).

Leakage rules:
- All monthly supply indicators strictly filter `available_at <= anchor 1st`, where a supply metric's availability is
  the later of the stored date and its actual release date (macro_series.supply_release_date, plan 2구간 D1), so
  rows stored under the old fixed two-month rule are held back too.
- Rolling totals end at the latest reference month released by the anchor under the release table.
- Verified renewal snapshots are selected by their publication date at each anchor.
  Without a published snapshot, the renewal feature is missing.
- Nearby approved urban renewal projects (`redev_approved_1km_hh`) strictly filter
  `(project_approved_on <= anchor 1st OR management_disposal_on <= anchor 1st)` AND
  `(completed_on IS NULL OR completed_on > anchor 1st)`, and ALWAYS exclude the target
  complex itself (distance <= 75m or matching normalized dong + project name) so own-complex
  status can never leak.
"""
from datetime import date
from functools import partial
import math
import numpy as np
import pandas as pd

from facilities import valid
from feature_providers.stations import RADIUS_M, distances
from feature_registry import FeatureDef
from macro_series import KOSIS_SUPPLY_TABLES, read_indicators, supply_release_date, supply_window_end

SELF_EXCLUDE_M = 75.0
SUPPLY_METRICS = {metric for metric, *_ in KOSIS_SUPPLY_TABLES}


def _definition(name, unit, description):
    return FeatureDef(name, unit, description, kind="extra", asof="release", missing="nan")


FEATURES = [
    _definition("seoul_starts_12m_ratio", "비율", "서울 최근 12개월 누적 착공 호수 대비 총세대수 비율"),
    _definition("seoul_starts_36m_ratio", "비율", "서울 최근 36개월 누적 착공 호수 대비 총세대수 비율"),
    _definition("metro_starts_24m_ratio", "비율", "수도권 최근 24개월 누적 착공 호수 대비 서울 총세대수 비율"),
    _definition("metro_permits_36m_ratio", "비율", "수도권 최근 36개월 누적 인허가 호수 대비 서울 총세대수 비율"),
    _definition("seoul_unsold_log", "log", "서울 공표 미분양 주택 수의 로그값"),
    _definition("metro_unsold_change_6m", "비율", "수도권 미분양 주택 수의 6개월 변화율"),
    _definition("redev_approved_1km_hh", "세대", "반경 1km 이내 인가 완료 외부 정비사업 예정 세대수 합"),
]
DIAGNOSTICS = ("supply_missing",)


def _empty(keys, reason):
    result = keys[["complex_id", "area_group"]].reset_index(drop=True)
    for definition in FEATURES:
        result[definition.name] = np.nan
    return result.assign(supply_missing=reason)


def _available(metric, ym, stored):
    """A supply value is usable from its actual release date even when stored with an earlier one."""
    return max(stored, supply_release_date(metric, ym)) if metric in SUPPLY_METRICS else stored


def _latest_series(indicator_rows, district, metric, start_date):
    """Return sorted [(month_str, value)] for rows available by start_date."""
    items = [
        (ym, float(val))
        for d, ym, m, val, avail in indicator_rows
        if d == district and m == metric and _available(m, ym, avail) <= start_date
        and val is not None and math.isfinite(float(val))
    ]
    items.sort(key=lambda x: x[0])
    return items


def _rolling_sum(series, months, *, end):
    """Sum the consecutive reference months through the scheduled end, preserving gaps."""
    values = dict(series)
    expected = pd.period_range(end=end, periods=months, freq="M").astype(str)
    return float(sum(values.get(month, np.nan) for month in expected))


def compute_frame(complexes, indicator_rows, renewal_rows, keys, anchor, *, complete_coverage=True):
    """Pure computation from already-fetched rows for testing and DB reuse."""
    anchor_month = pd.Period(anchor, freq="M")
    start = anchor_month.start_time.date()
    if not indicator_rows and not renewal_rows:
        return _empty(keys, "no_data")

    seoul_hh_series = _latest_series(indicator_rows, "SEOUL", "households", start)
    seoul_hh = seoul_hh_series[-1][1] if seoul_hh_series and seoul_hh_series[-1][1] > 0 else np.nan

    seoul_starts = _latest_series(indicator_rows, "SEOUL", "starts", start)
    metro_starts = _latest_series(indicator_rows, "METRO", "starts", start)
    metro_permits = _latest_series(indicator_rows, "METRO", "permits", start)
    seoul_unsold = _latest_series(indicator_rows, "SEOUL", "unsold", start)
    metro_unsold = _latest_series(indicator_rows, "METRO", "unsold", start)

    starts_end, permits_end = supply_window_end("starts", start), supply_window_end("permits", start)
    s12 = _rolling_sum(seoul_starts, 12, end=starts_end) / seoul_hh if math.isfinite(seoul_hh) else np.nan
    s36 = _rolling_sum(seoul_starts, 36, end=starts_end) / seoul_hh if math.isfinite(seoul_hh) else np.nan
    m24 = _rolling_sum(metro_starts, 24, end=starts_end) / seoul_hh if math.isfinite(seoul_hh) else np.nan
    mp36 = _rolling_sum(metro_permits, 36, end=permits_end) / seoul_hh if math.isfinite(seoul_hh) else np.nan
    s_unsold = math.log1p(max(0.0, seoul_unsold[-1][1])) if seoul_unsold else np.nan
    m_unsold_chg = np.nan
    if metro_unsold:
        latest, value = metro_unsold[-1]
        previous = dict(metro_unsold).get(str(pd.Period(latest, freq="M") - 6))
        if previous is not None and previous > 0:
            m_unsold_chg = (value - previous) / previous

    # Active external renewal projects: approved (project_approved_on or management_disposal_on <= start)
    # and not yet completed (completed_on IS NULL or completed_on > start).
    active_projects = []
    for row in renewal_rows or ():
        dong, name, lat, lon, hh, proj_app, mgmt_disp, comp = row
        if not valid(lat, lon) or hh is None or hh <= 0:
            continue
        approved = (proj_app is not None and proj_app <= start) or (mgmt_disp is not None and mgmt_disp <= start)
        not_done = comp is None or comp > start
        if approved and not_done:
            active_projects.append((str(dong or "").strip(), str(name or "").strip(), float(lat), float(lon), float(hh)))

    ids = list(dict.fromkeys(keys.complex_id))
    located = [cid for cid in ids if valid(*complexes.get(cid, (None, None))[:2])]
    nearby_hh = {}
    if located and active_projects:
        c_lat = [complexes[cid][0] for cid in located]
        c_lon = [complexes[cid][1] for cid in located]
        p_lat = [p[2] for p in active_projects]
        p_lon = [p[3] for p in active_projects]
        metres = distances(c_lat, c_lon, p_lat, p_lon)
        for i, cid in enumerate(located):
            parts = cid.split("|")
            c_name = parts[2].strip() if len(parts) >= 3 else ""
            total = 0.0
            for j, (p_dong, p_name, _, _, p_hh) in enumerate(active_projects):
                d = float(metres[i, j])
                if d <= SELF_EXCLUDE_M:
                    continue
                if c_name and p_name and (c_name in p_name or p_name in c_name) and d <= 250.0:
                    continue
                if d <= RADIUS_M:
                    total += p_hh
            nearby_hh[cid] = total
    elif located and renewal_rows is not None:
        for cid in located:
            nearby_hh[cid] = 0.0

    result = keys[["complex_id", "area_group"]].reset_index(drop=True)
    result["seoul_starts_12m_ratio"] = s12
    result["seoul_starts_36m_ratio"] = s36
    result["metro_starts_24m_ratio"] = m24
    result["metro_permits_36m_ratio"] = mp36
    result["seoul_unsold_log"] = s_unsold
    result["metro_unsold_change_6m"] = m_unsold_chg
    result["redev_approved_1km_hh"] = [
        nearby_hh[cid] if cid in nearby_hh and (complete_coverage or nearby_hh[cid] > 0) else np.nan
        for cid in result.complex_id
    ]
    result["supply_missing"] = "ok" if complete_coverage else "redev_partial"
    return result


def _snapshot_frame(complexes, supply_rows, snapshots, keys, anchor):
    cutoff = pd.Period(anchor, freq="M").start_time.date()
    for published_on, complete_coverage, rows in snapshots:
        if published_on <= cutoff:
            return compute_frame(complexes, supply_rows, rows, keys, anchor,
                                 complete_coverage=complete_coverage)
    return compute_frame(complexes, supply_rows, None, keys, anchor).assign(supply_missing="redev_unpublished")


def _snapshot_rows(projects):
    return [
        (row["dong"], row["name"], row["latitude"], row["longitude"], row["planned_households"],
         *(date.fromisoformat(row[field]) if row[field] else None
           for field in ("project_approved_on", "management_disposal_on", "completed_on")))
        for row in projects
    ]


def prepare_panel(db, keys, *, indicator_rows):
    has_snapshots = db is not None and db.execute(
        "SELECT to_regclass('redevelopment_project_snapshots')"
    ).fetchone()[0]
    if not has_snapshots and indicator_rows is None:
        return _no_table
    supply_rows = [row for row in indicator_rows or () if row[0] in ("SEOUL", "METRO")]
    if not has_snapshots:
        return partial(_snapshot_frame, {}, supply_rows, ())
    snapshots = [
        (published_on, complete_coverage, _snapshot_rows(projects))
        for published_on, complete_coverage, projects in db.execute(
            "SELECT published_on, complete_coverage, projects "
            "FROM redevelopment_project_snapshots ORDER BY published_on DESC"
        ).fetchall()
    ]
    complexes = {}
    if snapshots:
        complexes = {
            cid: (lat, lon)
            for cid, lat, lon in db.execute(
                "SELECT complex_id, latitude, longitude FROM complexes WHERE complex_id = ANY(%s::text[])",
                (list(dict.fromkeys(keys.complex_id)),),
            ).fetchall()
        }
    return partial(_snapshot_frame, complexes, supply_rows, snapshots)


def _no_table(keys, anchor):
    return _empty(keys, "no_table")


def compute(db, keys, anchor):
    return prepare_panel(db, keys, indicator_rows=read_indicators(db))(keys, anchor)
