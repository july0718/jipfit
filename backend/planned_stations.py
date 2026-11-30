"""Planned and under-construction rail stations (plan-long-horizon §2-1).

  python planned_stations.py load           # create facility_planned_stations and load facilities_seed/planned_stations.json
  python planned_stations.py report         # report counts by status, needs_review, and opening-date consistency
  python planned_stations.py check-notices  # query Seoul Open Data tvvWcmBoardB0277New for new rail notices (read-only)

Request URLs carry API keys, so error messages only report exception types.
"""
import argparse
from collections import Counter
from datetime import date
import json
import os
from pathlib import Path
import re
from urllib.parse import quote
from urllib.request import Request, urlopen

import psycopg

from facilities import valid
from station_openings import normalize, read_seed as read_opening_seed

ROOT = Path(__file__).resolve().parent
SEED = ROOT / "facilities_seed" / "planned_stations.json"
VALID_STATUSES = ("opened", "under_construction", "plan_approved", "approved")
YM_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
NOTICE_KEYWORDS = ("도시철도", "광역철도", "실시계획", "지하철", "GTX", "경전철", "복선전철", "노선")

TABLE_SQL = """CREATE TABLE IF NOT EXISTS facility_planned_stations (
    name text NOT NULL,
    line text NOT NULL,
    legacy_line_alias text,
    is_provisional_name boolean NOT NULL DEFAULT false,
    status text NOT NULL,
    district_or_city text,
    latitude double precision NOT NULL,
    longitude double precision NOT NULL,
    approved_on date,
    started_on date,
    initial_target_ym text,
    current_target_ym text,
    opened_on date,
    approval_notice text,
    coord_source text,
    source text NOT NULL,
    PRIMARY KEY (name, line)
)"""


def _parse_date(value, field, number):
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ValueError(f"Row {number}: invalid {field} {value!r}") from None


def _parse_ym(value, field, number):
    if value in (None, ""):
        return None
    text = str(value).strip()
    if not YM_RE.fullmatch(text):
        raise ValueError(f"Row {number}: invalid {field} {value!r} (expected YYYY-MM)")
    return text


def read_seed(path=SEED):
    """Read and validate facilities_seed/planned_stations.json; return (rows, document)."""
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = []
    seen = set()
    for number, item in enumerate(document.get("rows") or [], start=1):
        name = str(item.get("name") or "").strip()
        line = str(item.get("line") or "").strip()
        status = str(item.get("status") or "").strip()
        source = str(item.get("source") or "").strip()
        if not (name and line and source):
            raise ValueError(f"Row {number}: name, line and source are required")
        if status not in VALID_STATUSES:
            raise ValueError(f"Row {number}: unexpected status {status!r}")
        try:
            lat = float(item["latitude"])
            lon = float(item["longitude"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"Row {number}: missing or invalid coordinates") from None
        if not valid(lat, lon):
            raise ValueError(f"Row {number}: coordinates out of metro bounds ({lat}, {lon})")
        key = (normalize(name), normalize(line))
        if key in seen:
            raise ValueError(f"Row {number}: duplicate planned station {name} {line}")
        seen.add(key)
        approved_on = _parse_date(item.get("approved_on"), "approved_on", number)
        started_on = _parse_date(item.get("started_on"), "started_on", number)
        opened_on = _parse_date(item.get("opened_on"), "opened_on", number)
        initial_target_ym = _parse_ym(item.get("initial_target_ym"), "initial_target_ym", number)
        current_target_ym = _parse_ym(item.get("current_target_ym"), "current_target_ym", number)
        if status == "opened" and opened_on is None:
            raise ValueError(f"Row {number}: opened station {name} {line} lacks opened_on")
        if status == "under_construction" and started_on is None:
            raise ValueError(f"Row {number}: under_construction station {name} {line} lacks started_on")
        rows.append((
            name,
            line,
            item.get("legacy_line_alias"),
            bool(item.get("is_provisional_name", False)),
            status,
            item.get("district_or_city"),
            lat,
            lon,
            approved_on,
            started_on,
            initial_target_ym,
            current_target_ym,
            opened_on,
            item.get("approval_notice"),
            item.get("coord_source"),
            source,
        ))
    return rows, document


def load(db, path=None):
    """Create facility_planned_stations and replace all rows from the seed."""
    rows, _ = read_seed(path or SEED)
    with db.transaction():
        db.execute(TABLE_SQL)
        db.execute("DELETE FROM facility_planned_stations")
        if rows:
            marks = ", ".join(["%s"] * 16)
            with db.cursor() as cursor:
                cursor.executemany(f"INSERT INTO facility_planned_stations VALUES ({marks})", rows)
    return len(rows)


def check_consistency(path=SEED, openings_path=None):
    """Return summary dict of status counts, needs_review count, and opened_on mismatches vs station_openings."""
    rows, document = read_seed(path)
    counts = Counter(row[4] for row in rows)
    needs_review = document.get("needs_review") or []
    opening_rows = read_opening_seed(openings_path) if openings_path else read_opening_seed()
    opening_dates = {(normalize(name), normalize(line)): opened for name, line, opened, _ in opening_rows}
    date_mismatches = []
    unmatched_in_openings = []
    for row in rows:
        name, line, legacy, _, status, *_rest = row
        opened_on = row[12]
        if status != "opened":
            continue
        candidates = [(normalize(name), normalize(line))]
        if legacy:
            candidates.append((normalize(name), normalize(legacy)))
        matched_date = next((opening_dates[k] for k in candidates if k in opening_dates), None)
        if matched_date is None:
            unmatched_in_openings.append({"name": name, "line": line})
        elif matched_date != opened_on:
            date_mismatches.append({
                "name": name,
                "line": line,
                "planned": str(opened_on),
                "station_openings": str(matched_date),
            })
    return {
        "total": len(rows),
        "by_status": dict(counts),
        "needs_review": len(needs_review),
        "date_mismatches": date_mismatches,
        "unmatched_in_openings": unmatched_in_openings,
    }


def fetch_rail_notice_candidates(key, *, limit=100):
    """Query Seoul Open Data tvvWcmBoardB0277New for urban-planning notices mentioning rail keywords."""
    encoded_key = quote(key, safe="")
    url = f"http://openapi.seoul.go.kr:8088/{encoded_key}/json/tvvWcmBoardB0277New/1/{int(limit)}/"
    try:
        request = Request(url, headers={"User-Agent": "Jipfit/1.0"})
        with urlopen(request, timeout=30) as response:
            document = json.loads(response.read())
    except Exception as exc:
        raise ValueError(f"Seoul notice API request failed ({type(exc).__name__})") from None
    body = document.get("tvvWcmBoardB0277New")
    if not isinstance(body, dict):
        code = document.get("RESULT", {}).get("CODE", "unknown")
        raise ValueError(f"Seoul notice API returned no data (code {code})")
    candidates = []
    for row in body.get("row") or []:
        title = str(row.get("TITLE") or row.get("SJ") or row.get("NTT_SJ") or "").strip()
        if any(keyword in title for keyword in NOTICE_KEYWORDS):
            candidates.append({
                "title": title,
                "date": str(row.get("REG_DATE") or row.get("NTCE_DE") or row.get("WRITNG_DE") or "").strip(),
                "dept": str(row.get("DEPT_NM") or row.get("CHRG_DEPT_NM") or "").strip(),
            })
    return candidates


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("load", "report", "check-notices"))
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args(argv)
    if args.command == "check-notices":
        key = os.environ.get("SEOUL_DATA_API_KEY")
        if not key:
            raise SystemExit("Set SEOUL_DATA_API_KEY to query Seoul urban-planning notices")
        candidates = fetch_rail_notice_candidates(key, limit=args.limit)
        print(f"Rail notice candidates (read-only, seed untouched): {len(candidates)}")
        for item in candidates:
            print(f"  [{item['date']}] {item['title']} ({item['dept']})")
        return 0
    if args.command == "load":
        with psycopg.connect(connect_timeout=8) as db:
            count = load(db)
        print(f"Planned stations: {count} rows loaded")
    summary = check_consistency()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
