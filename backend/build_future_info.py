"""Build data/future_info.json, the "확정된 미래 정보(참고)" snapshot: facts, not forecasts (2구간 기획).

    python build_future_info.py export   # read-only: complexes and the latest renewal snapshot from the database
    python build_future_info.py          # data/future_info_sources/ + facilities_seed/planned_stations.json

For every complex:
- ``stations``: planned stations (not yet opened) within 1 km: line, name, straight-line distance, planned opening
  month, from facilities_seed/planned_stations.json.
- ``projects``: approved and not completed urban renewal projects within 1 km: name, stage, households, distance,
  from the latest ``redevelopment_project_snapshots`` row, the source of the ``redev_approved_1km_hh`` feature, with
  the same rules (approved by the snapshot date, the complex's own project excluded).
A complex without usable coordinates is null. The snapshot is static (shipped in the image, like
school_reference.json); test_future_info checks that it is rebuilt exactly from the sources.
"""
import argparse
import csv
from datetime import date
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "data" / "future_info.json"
SOURCES = ROOT / "data" / "future_info_sources"
STATIONS = ROOT / "facilities_seed" / "planned_stations.json"
RADIUS_M = 1000.0
SELF_EXCLUDE_M = 75.0       # feature_providers.supply_pipeline: a project this close is the complex itself
SAME_NAME_M = 250.0         # ... or one sharing its name this close
STATION_STATUS = {"under_construction": "공사 중", "plan_approved": "실시계획 승인"}


def valid(lat, lon):
    """facilities.valid without its database import."""
    return lat is not None and lon is not None and 37 <= lat <= 38.5 and 126 <= lon <= 128


def distance_m(lat1, lon1, lat2, lon2):
    """Haversine metres, as feature_providers.stations.distances."""
    from math import asin, cos, radians, sin, sqrt
    y1, x1, y2, x2 = map(radians, (lat1, lon1, lat2, lon2))
    a = sin((y2 - y1) / 2) ** 2 + cos(y1) * cos(y2) * sin((x2 - x1) / 2) ** 2
    return 2 * 6_371_008.8 * asin(sqrt(min(1.0, a)))


def number(text):
    return float(text) if text not in (None, "") else None


def planned_stations(seed):
    rows = [row for row in seed["rows"] if row["status"] in STATION_STATUS and not row["opened_on"]
            and valid(row["latitude"], row["longitude"])]
    return [{"line": row["line"], "name": row["name"] + (" (가칭)" if row["is_provisional_name"] else ""),
             "status": STATION_STATUS[row["status"]], "opening": row["current_target_ym"],
             "latitude": row["latitude"], "longitude": row["longitude"]} for row in rows]


def approved_projects(snapshot):
    """Projects counted by redev_approved_1km_hh on the snapshot date."""
    on = date.fromisoformat(snapshot["published_on"])
    day = lambda text: date.fromisoformat(text) if text else None
    projects = []
    for row in snapshot["projects"]:
        approved, disposal, completed = (day(row[k]) for k in
                                         ("project_approved_on", "management_disposal_on", "completed_on"))
        households = row["planned_households"]
        if not valid(row["latitude"], row["longitude"]) or not households or households <= 0:
            continue
        if not ((approved and approved <= on) or (disposal and disposal <= on)) or (completed and completed <= on):
            continue
        stage = (f"관리처분인가 {disposal.isoformat()}" if disposal and disposal <= on
                 else f"사업시행인가 {approved.isoformat()}")
        projects.append({"name": str(row["name"]).strip(), "dong": str(row["dong"] or "").strip(), "stage": stage,
                         "households": int(households), "latitude": row["latitude"],
                         "longitude": row["longitude"]})
    return projects


def build(sources=SOURCES, stations_path=STATIONS):
    seed = json.loads(Path(stations_path).read_text(encoding="utf-8"))
    snapshot = json.loads((Path(sources) / "redevelopment_snapshot.json").read_text(encoding="utf-8"))
    stations, projects = planned_stations(seed), approved_projects(snapshot)
    complexes = {}
    with (Path(sources) / "complexes.csv").open(encoding="utf-8", newline="") as source:
        for row in csv.DictReader(source):
            key, lat, lon = row["complex_id"], number(row["latitude"]), number(row["longitude"])
            if not valid(lat, lon):
                complexes[key] = None
                continue
            own_name = key.split("|")[2].strip() if key.count("|") >= 2 else ""
            near_stations, near_projects = [], []
            for station in stations:
                metres = distance_m(lat, lon, station["latitude"], station["longitude"])
                if metres <= RADIUS_M:
                    near_stations.append({"line": station["line"], "name": station["name"],
                                          "status": station["status"], "opening": station["opening"],
                                          "distance_m": round(metres)})
            for project in projects:
                metres = distance_m(lat, lon, project["latitude"], project["longitude"])
                same = own_name and (own_name in project["name"] or project["name"] in own_name)
                if metres <= SELF_EXCLUDE_M or (same and metres <= SAME_NAME_M) or metres > RADIUS_M:
                    continue
                near_projects.append({"name": project["name"], "stage": project["stage"],
                                      "households": project["households"], "distance_m": round(metres)})
            complexes[key] = {
                "stations": sorted(near_stations, key=lambda s: (s["distance_m"], s["line"], s["name"])),
                "projects": sorted(near_projects, key=lambda p: (p["distance_m"], p["name"])),
            }
    return {
        "sources": {
            "stations": f"국토교통부·국가철도공단·서울시 실시계획 승인 고시 등(개통 예정 역 자료 기준일 {seed['as_of']})",
            "projects": f"서울시 정비사업 현황(TbSeoulRedevStatus) {snapshot['published_on']} 기준, 사업시행·관리처분인가 사업",
        },
        "as_of": {"stations": seed["as_of"], "projects": snapshot["published_on"]},
        "radius_m": int(RADIUS_M),
        "complexes": complexes,
    }


def dumps(snapshot):
    return json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"


def export(sources=SOURCES):
    """Read-only copy of the database rows the snapshot is built from (run where the database is reachable)."""
    from database import connect

    sources = Path(sources)
    sources.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.execute("SET TRANSACTION READ ONLY")
        complexes = db.execute("SELECT complex_id, latitude, longitude FROM complexes ORDER BY complex_id").fetchall()
        published_on, complete, projects = db.execute(
            "SELECT published_on, complete_coverage, projects FROM redevelopment_project_snapshots "
            "ORDER BY published_on DESC LIMIT 1").fetchone()
    with (sources / "complexes.csv").open("w", encoding="utf-8", newline="") as target:
        writer = csv.writer(target, lineterminator="\n")
        writer.writerow(("complex_id", "latitude", "longitude"))
        writer.writerows(complexes)
    (sources / "redevelopment_snapshot.json").write_text(json.dumps(
        {"published_on": published_on.isoformat(), "complete_coverage": complete, "projects": projects},
        ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", choices=("build", "export"), default="build")
    if parser.parse_args().command == "export":
        export()
    OUTPUT.parent.mkdir(exist_ok=True)
    OUTPUT.write_text(dumps(build()), encoding="utf-8", newline="\n")
