"""Station access as of the anchor (plan-model-lab §13-6): only station lines opened by the anchor's first day.

Complex coordinates and facility_stations give the places; facility_station_openings (station_openings.py)
gives the dates. A station line without a date is left out and counted in station_unknown_1km. Without the
openings table, or without any usable date, the features are empty. The current model uses none of them.
"""
import numpy as np
import pandas as pd

from facilities import EARTH, RADIANS, valid
from feature_registry import FeatureDef
from station_openings import normalize, station_lines

RADIUS_M = 1000
NEW_MONTHS = 24


def _definition(name, unit, description):
    return FeatureDef(name, unit, description, kind="extra", asof="release", missing="nan")


FEATURES = [
    _definition("station_dist_m", "m", "가장 가까운 개통 역까지의 직선거리"),
    _definition("stations_1km", "개", "1km 안의 개통 역 수"),
    _definition("lines_1km", "개", "1km 안 개통 역의 노선 수"),
    _definition("new_station_1km_24m", "0/1", "최근 24개월 안에 1km 안에서 새로 개통한 역·노선이 있음"),
]
# Opening date of the nearest station, station lines within 1 km left out for lack of a date, and why the
# features are missing ("ok" when they are not).
DIAGNOSTICS = ("station_opened_on", "station_unknown_1km", "station_missing")


def distances(latitudes, longitudes, station_latitudes, station_longitudes):
    """Haversine metres from every complex (rows) to every station (columns); facilities.distance in bulk."""
    lat = np.asarray(latitudes, dtype=float)[:, None] * RADIANS
    lon = np.asarray(longitudes, dtype=float)[:, None] * RADIANS
    y = np.asarray(station_latitudes, dtype=float)[None, :] * RADIANS
    x = np.asarray(station_longitudes, dtype=float)[None, :] * RADIANS
    a = np.sin((y - lat) / 2) ** 2 + np.cos(lat) * np.cos(y) * np.sin((x - lon) / 2) ** 2
    return 2 * EARTH * np.arcsin(np.sqrt(np.minimum(1, a)))


def _empty(keys, reason):
    result = keys[["complex_id", "area_group"]].reset_index(drop=True)
    for definition in FEATURES:
        result[definition.name] = np.nan
    return result.assign(station_opened_on=None, station_unknown_1km=np.nan, station_missing=reason)


def compute_frame(complexes, stations, openings, keys, anchor):
    """complexes: {complex_id: (latitude, longitude)}; stations: (name, lines, latitude, longitude) rows;
    openings: (name, line, opened_on) rows."""
    start = pd.Period(anchor, freq="M").start_time.date()
    recent = (pd.Period(anchor, freq="M") - NEW_MONTHS).start_time.date()
    dates = {(normalize(name), normalize(line)): opened for name, line, opened in openings}
    lines = station_lines(stations)
    opened = [(position, line, dates[name, line]) for position, name, line in lines
              if (name, line) in dates and dates[name, line] <= start]
    if not opened:
        return _empty(keys, "no_openings")
    open_stations = sorted({position for position, _, _ in opened})
    ids = list(dict.fromkeys(keys.complex_id))
    located = [cid for cid in ids if valid(*complexes.get(cid, (None, None)))]
    found = {}
    if located:
        metres = distances([complexes[cid][0] for cid in located], [complexes[cid][1] for cid in located],
                           [row[2] for row in stations], [row[3] for row in stations])
        unknown = [position for position, name, line in lines if (name, line) not in dates]
        for number, cid in enumerate(located):
            row = metres[number]
            nearest = min(open_stations, key=lambda position: (row[position], position))
            near = {position for position in open_stations if row[position] <= RADIUS_M}
            near_lines = [(line, when) for position, line, when in opened if position in near]
            found[cid] = {
                "station_dist_m": float(row[nearest]), "stations_1km": float(len(near)),
                "lines_1km": float(len({line for line, _ in near_lines})),
                "new_station_1km_24m": float(any(when > recent for _, when in near_lines)),
                "station_opened_on": str(min(when for position, _, when in opened if position == nearest)),
                "station_unknown_1km": float(sum(row[position] <= RADIUS_M for position in unknown)),
                "station_missing": "ok"}
    result = _empty(keys, "no_coordinates")
    for column in result.columns.drop(["complex_id", "area_group"]):
        result[column] = [found[cid][column] if cid in found else value
                          for cid, value in zip(result.complex_id, result[column])]
    return result


def compute(db, keys, anchor):
    tables = db.execute("SELECT to_regclass('facility_stations'), to_regclass('facility_station_openings')") \
        .fetchone()
    if not all(tables):
        return _empty(keys, "no_table")
    complexes = {cid: (latitude, longitude) for cid, latitude, longitude in db.execute(
        "SELECT complex_id, latitude, longitude FROM complexes WHERE complex_id = ANY(%s::text[])",
        (list(dict.fromkeys(keys.complex_id)),)).fetchall()}
    stations = db.execute(
        "SELECT name, lines, latitude, longitude FROM facility_stations ORDER BY seq").fetchall()
    openings = db.execute("SELECT name, line, opened_on FROM facility_station_openings").fetchall()
    return compute_frame(complexes, stations, openings, keys, anchor)
