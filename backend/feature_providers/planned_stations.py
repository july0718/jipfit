"""Under-construction and approved rail station features as of anchor's first day (plan-long-horizon §2-3).

Leakage rule:
- Under-construction set: started_on <= anchor 1st AND (opened_on IS NULL OR opened_on > anchor 1st).
- Approved (not yet started) set: approved_on <= anchor 1st AND (started_on IS NULL OR started_on > anchor 1st)
  AND (opened_on IS NULL OR opened_on > anchor 1st).
- Months to open (`uc_months_to_open`): always computed from `initial_target_ym` (the target published at
  approval/start) so historical anchors never leak future delay announcements in `current_target_ym`.
  Values are clamped at >= 0 months.
"""
import numpy as np
import pandas as pd

from facilities import valid
from feature_providers.stations import RADIUS_M, distances
from feature_registry import FeatureDef


def _definition(name, unit, description):
    return FeatureDef(name, unit, description, kind="extra", asof="release", missing="nan")


FEATURES = [
    _definition("uc_station_dist_m", "m", "착공 확정 미개통 예정역 최단 직선거리"),
    _definition("uc_stations_1km", "개", "1km 이내 착공 확정 미개통 예정역 수"),
    _definition("uc_months_to_open", "개월", "1km 이내 착공 예정역의 초기 목표 개통월까지 최소 잔여 개월"),
    _definition("approved_station_dist_m", "m", "실시계획 승인 미착공 예정역 최단 직선거리"),
]
DIAGNOSTICS = ("uc_nearest_target_ym", "planned_station_missing")


def _empty(keys, reason):
    result = keys[["complex_id", "area_group"]].reset_index(drop=True)
    for definition in FEATURES:
        result[definition.name] = np.nan
    return result.assign(uc_nearest_target_ym=None, planned_station_missing=reason)


def _months_until(anchor_period, target_ym):
    if not target_ym:
        return None
    try:
        target = pd.Period(str(target_ym), freq="M")
    except ValueError:
        return None
    return float(max(0, target.ordinal - anchor_period.ordinal))


def compute_frame(complexes, planned_rows, keys, anchor):
    """complexes: {complex_id: (lat, lon)}; planned_rows: tuples of
    (name, line, latitude, longitude, approved_on, started_on, initial_target_ym, opened_on)."""
    anchor_period = pd.Period(anchor, freq="M")
    start = anchor_period.start_time.date()
    if not planned_rows:
        return _empty(keys, "no_planned_stations")

    uc_rows = [
        row for row in planned_rows
        if row[5] is not None and row[5] <= start and (row[7] is None or row[7] > start)
    ]
    approved_rows = [
        row for row in planned_rows
        if row[4] is not None and row[4] <= start
        and (row[5] is None or row[5] > start)
        and (row[7] is None or row[7] > start)
    ]
    if not uc_rows and not approved_rows:
        return _empty(keys, "no_active_planned")

    ids = list(dict.fromkeys(keys.complex_id))
    located = [cid for cid in ids if valid(*complexes.get(cid, (None, None)))]
    found = {}
    if located:
        c_lat = [complexes[cid][0] for cid in located]
        c_lon = [complexes[cid][1] for cid in located]
        uc_metres = (
            distances(c_lat, c_lon, [r[2] for r in uc_rows], [r[3] for r in uc_rows])
            if uc_rows else None
        )
        ap_metres = (
            distances(c_lat, c_lon, [r[2] for r in approved_rows], [r[3] for r in approved_rows])
            if approved_rows else None
        )
        for idx, cid in enumerate(located):
            uc_dist = np.nan
            uc_1km = 0.0
            uc_mto = np.nan
            nearest_target = None
            if uc_metres is not None:
                row_d = uc_metres[idx]
                nearest_i = int(np.argmin(row_d))
                uc_dist = float(row_d[nearest_i])
                nearest_target = uc_rows[nearest_i][6]
                near_indices = np.where(row_d <= RADIUS_M)[0]
                uc_1km = float(len(near_indices))
                rem = [_months_until(anchor_period, uc_rows[i][6]) for i in near_indices]
                rem = [v for v in rem if v is not None]
                if rem:
                    uc_mto = float(min(rem))
            ap_dist = float(np.min(ap_metres[idx])) if ap_metres is not None else np.nan
            found[cid] = {
                "uc_station_dist_m": uc_dist,
                "uc_stations_1km": uc_1km,
                "uc_months_to_open": uc_mto,
                "approved_station_dist_m": ap_dist,
                "uc_nearest_target_ym": nearest_target,
                "planned_station_missing": "ok",
            }

    result = _empty(keys, "no_coordinates")
    for column in result.columns.drop(["complex_id", "area_group"]):
        result[column] = [
            found[cid][column] if cid in found else value
            for cid, value in zip(result.complex_id, result[column])
        ]
    return result


def compute(db, keys, anchor):
    if not db.execute("SELECT to_regclass('facility_planned_stations')").fetchone()[0]:
        return _empty(keys, "no_table")
    complexes = {
        cid: (latitude, longitude)
        for cid, latitude, longitude in db.execute(
            "SELECT complex_id, latitude, longitude FROM complexes WHERE complex_id = ANY(%s::text[])",
            (list(dict.fromkeys(keys.complex_id)),),
        ).fetchall()
    }
    planned = db.execute(
        "SELECT name, line, latitude, longitude, approved_on, started_on, initial_target_ym, opened_on "
        "FROM facility_planned_stations"
    ).fetchall()
    return compute_frame(complexes, planned, keys, anchor)
