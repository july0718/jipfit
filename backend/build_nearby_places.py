"""Run python build_nearby_places.py to rebuild display-only distances from local CSVs."""
import csv
from pathlib import Path

import numpy as np

from build_future_info import SOURCES as FUTURE_SOURCES, dumps, number, valid

SOURCES = Path(__file__).resolve().parent / "data" / "nearby_sources"
OUTPUT = SOURCES.parent / "nearby_places.json"
AS_OF = "2026-12-17"
SOURCE = ("서울 열린데이터광장 대규모점포·병원 인허가 및 주요 공원, 공공데이터포털 전국도시공원정보표준데이터"
          "(서울 1만㎡ 이상), 나이스 학원교습소정보(입시·검정 및 보습 학원)")


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def coordinates(rows):
    return np.radians([(float(r["latitude"]), float(r["longitude"])) for r in rows]).reshape(-1, 2).T


def distances(origin, points):
    """Vectorized Haversine in metres with the same radius as build_future_info."""
    lat, lon = origin
    y, x = points
    a = np.sin((lat - y) / 2) ** 2 + np.cos(lat) * np.cos(y) * np.sin((lon - x) / 2) ** 2
    return 2 * 6_371_008.8 * np.arcsin(np.sqrt(a))


def nearest(origin, rows, points):
    if not rows:
        return None
    metres = distances(origin, points)
    index = metres.argmin()
    row = rows[index]
    return {"name": row["name"], "distance_m": round(float(metres[index])),
            "latitude": float(row["latitude"]), "longitude": float(row["longitude"])}


def build(sources=SOURCES, complexes_path=FUTURE_SOURCES / "complexes.csv"):
    places = {}
    for kind in ("mart", "hospital", "park"):
        rows = read_csv(sources / f"{kind}s.csv")
        if kind == "park":
            # See nearby_sources/README.md for the inconsistent seoul_major 39 latitude.
            rows = [r for r in rows if (r["name"], r["latitude"], r["longitude"]) !=
                    ("답십리근린공원", "37.507396", "127.0626512")]
        places[kind] = rows, coordinates(rows)
    academies = coordinates(read_csv(sources / "academies.csv"))
    complexes = {}
    for row in read_csv(complexes_path):
        key = row["complex_id"]
        lat, lon = number(row["latitude"]), number(row["longitude"])
        if not valid(lat, lon):
            complexes[key] = None
            continue
        origin = np.radians([lat, lon])
        item = {kind: nearest(origin, *data) for kind, data in places.items()}
        item["academy_count_1km"] = int(np.count_nonzero(distances(origin, academies) <= 1000))
        complexes[key] = item
    return {"as_of": AS_OF, "source": SOURCE, "complexes": complexes}


if __name__ == "__main__":
    OUTPUT.write_text(dumps(build()), encoding="utf-8", newline="\n")
