"""Validate, collect, and import publication-dated Seoul redevelopment snapshots.

  python redevelopment.py report
  python redevelopment.py probe
  python redevelopment.py collect [--published-on YYYY-MM-DD] [--force] [--dry-run]
  python redevelopment.py snapshot --file verified.csv --published-on YYYY-MM-DD [--apply]

Snapshot mode validates a reconciled UTF-8 CSV. Its publication date is the earliest
date on which all supplied fields can be used, including households and completion
status. A partial snapshot does not establish supply of zero outside its verified rows.
"""
import argparse
import csv
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import psycopg
from psycopg.types.json import Jsonb

from automatic_metadata import NAVER_URL, address_key
from facilities import valid

KST = timezone(timedelta(hours=9))
SEOUL_API_URL = "http://openapi.seoul.go.kr:8088"
DEFAULT_SERVICE = "TbSeoulRedevStatus"

SNAPSHOT_SQL = """CREATE TABLE IF NOT EXISTS redevelopment_project_snapshots (
    published_on date PRIMARY KEY,
    complete_coverage boolean NOT NULL,
    projects jsonb NOT NULL CHECK (jsonb_typeof(projects) = 'array')
)"""

GEOCODE_CACHE_SQL = """CREATE TABLE IF NOT EXISTS redevelopment_geocode_cache (
    address_key text PRIMARY KEY,
    latitude double precision NOT NULL,
    longitude double precision NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
)"""

SNAPSHOT_COLUMNS = (
    "project_id", "dong", "name", "latitude", "longitude", "planned_households",
    "project_approved_on", "management_disposal_on", "completed_on",
    "completion_status", "source",
)


def read_snapshot(path, published_on):
    """Read a reconciled export whose fields were all available on the supplied date."""
    projects = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if (len(reader.fieldnames or ()) != len(SNAPSHOT_COLUMNS)
                or set(reader.fieldnames or ()) != set(SNAPSHOT_COLUMNS)):
            raise ValueError("snapshot CSV columns must be: " + ", ".join(SNAPSHOT_COLUMNS))
        for number, raw in enumerate(reader, 2):
            try:
                if None in raw or None in raw.values():
                    raise ValueError
                row = {key: value.strip() for key, value in raw.items()}
                project_id = row["project_id"]
                if not project_id or project_id in projects or not row["name"] or not row["source"]:
                    raise ValueError
                lat, lon = float(row["latitude"]), float(row["longitude"])
                households = _parse_int(row["planned_households"])
                if not valid(lat, lon) or not households:
                    raise ValueError
                for field in ("project_approved_on", "management_disposal_on", "completed_on"):
                    value = date.fromisoformat(row[field]) if row[field] else None
                    if value is not None and value > published_on:
                        raise ValueError
                    row[field] = value.isoformat() if value else None
                approved = [row[field] for field in ("project_approved_on", "management_disposal_on")
                            if row[field]]
                completed = row["completed_on"]
                if (not approved or row["completion_status"] not in {"active", "completed"}
                        or (row["completion_status"] == "completed") != bool(completed)
                        or (completed and completed < max(approved))):
                    raise ValueError
            except ValueError:
                raise ValueError(f"invalid or duplicate snapshot project at CSV row {number}") from None
            row.update(latitude=lat, longitude=lon, planned_households=households)
            projects[project_id] = row
    if not projects:
        raise ValueError("snapshot contains no verified projects")
    return [projects[project_id] for project_id in sorted(projects)]


def store_snapshot(db, published_on, projects, *, complete_coverage=False):
    """Insert once per publication date. Accept identical retries without overwriting history."""
    with db.transaction():
        db.execute(SNAPSHOT_SQL)
        inserted = db.execute(
            "INSERT INTO redevelopment_project_snapshots VALUES (%s, %s, %s) "
            "ON CONFLICT (published_on) DO NOTHING RETURNING published_on",
            (published_on, complete_coverage, Jsonb(projects)),
        ).fetchone()
        if inserted is None:
            current = db.execute(
                "SELECT complete_coverage, projects FROM redevelopment_project_snapshots "
                "WHERE published_on = %s", (published_on,),
            ).fetchone()
            if current != (complete_coverage, projects):
                raise ValueError("a different snapshot already exists for this publication date")

def _parse_int(value):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", text):
        return None
    return int(text.replace(",", ""))


def _parse_date(value, published_on=None):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    m = re.fullmatch(r"(\d{4})[-./]?(\d{2})[-./]?(\d{2})", text)
    if not m:
        return None
    try:
        parsed = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    if published_on is not None and parsed > published_on:
        return None
    return parsed


def _first_text(row, *keys):
    for key in keys:
        val = row.get(key)
        if val is None:
            continue
        text = " ".join(str(val).split())
        if text:
            return text
    return ""


def _parse_float(value):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


# TbSeoulRedevStatus gives the district apart and a lot address like "문래동3가8-2" or "목2동523-45번지일대".
_LOT_DONG = re.compile(r"([가-힣]+(?:\d+가|\d*동)?)\s*(.*)")


def _seoul_lot(row):
    """(dong, "서울특별시 <구> <동> <지번>") of a TbSeoulRedevStatus row, or ("", "") for other shapes."""
    gu, lot = _first_text(row, "DISTRICT"), _first_text(row, "JIBUN_ADDR")
    if not (gu.endswith("구") and lot):
        return "", ""
    lot = lot.replace(" ", "").removeprefix("서울특별시").removeprefix("서울시").removeprefix(gu)
    matched = _LOT_DONG.fullmatch(lot)
    if not matched:
        return "", ""
    dong, number = matched.groups()
    number = re.sub(r"(번지)?(일대|일원|외\d*필지)?$", "", number)
    return dong, " ".join(part for part in ("서울특별시", gu, dong, number) if part)


def _row_address(row):
    seoul = _seoul_lot(row)[1]
    if seoul:
        return seoul
    addr = _first_text(
        row, "ADDR", "REP_ADDR", "LOC_ADDR", "LCTN_ADDR",
        "JIBUN_ADDR", "ROAD_ADDR", "ADDRESS", "address",
    )
    if addr:
        return addr
    gu = _first_text(row, "GU_NM", "SGG_NM", "SIGUNGU_NM", "CGG_NM", "gu")
    dong = _first_text(row, "BJDONG_NM", "DONG_NM", "EMD_NM", "ADONG_NM", "dong")
    jibun = _first_text(row, "JIBUN", "LOT_NO", "BUNJI")
    return " ".join(part for part in (gu, dong, jibun) if part)


def _service_name(service=None):
    return (service or os.environ.get("JIPFIT_SEOUL_REDEV_SERVICE") or DEFAULT_SERVICE).strip()


def _http_get_json(url, headers=None, *, timeout=20):
    try:
        req = Request(url, headers=headers or {})
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError(f"HTTP error {exc.code}") from None
    except (URLError, OSError, UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError(f"HTTP request failed ({type(exc).__name__})") from None


def _request_seoul_page(api_key, service, start, end):
    encoded_key = quote(api_key, safe="")
    url = f"{SEOUL_API_URL}/{encoded_key}/json/{service}/{start}/{end}/"
    data = _http_get_json(url)
    if not isinstance(data, dict):
        raise RuntimeError("Seoul Open API returned non-object payload")
    root_result = data.get("RESULT")
    if isinstance(root_result, dict):
        code = str(root_result.get("CODE") or "")
        if code == "INFO-200":
            return 0, []
        if code and code != "INFO-000":
            raise RuntimeError(f"Seoul Open API error ({code})")
    body = data.get(service)
    if not isinstance(body, dict):
        raise RuntimeError(f"Seoul Open API missing service block ({service})")
    result = body.get("RESULT") or {}
    code = str(result.get("CODE") or "")
    if code == "INFO-200":
        return 0, []
    if code and code != "INFO-000":
        raise RuntimeError(f"Seoul Open API error ({code})")
    total = int(body.get("list_total_count") or 0)
    records = body.get("row") or []
    if not isinstance(records, list):
        raise RuntimeError("Seoul Open API row block is not a list")
    return total, records


def fetch_seoul_redevelopment(api_key, *, service=None, max_rows=20000):
    """Fetch Seoul redevelopment project rows via Open API in 1,000-row pages."""
    if not api_key:
        raise RuntimeError("SEOUL_DATA_API_KEY not configured")
    svc = _service_name(service)
    rows = []
    start = 1
    page_size = 1000
    total = None
    while len(rows) < max_rows:
        end = min(start + page_size - 1, max_rows)
        page_total, records = _request_seoul_page(api_key, svc, start, end)
        if total is None:
            total = page_total
        if not records:
            break
        rows.extend(records)
        if start + len(records) - 1 >= total:
            break
        start += len(records)
    return rows[:max_rows]


def _inline_point(row):
    lat = _parse_float(_first_text(row, "LAT", "YCRD", "WGS84_Y", "Y", "latitude"))
    lon = _parse_float(_first_text(row, "LON", "LNG", "XCRD", "WGS84_X", "X", "longitude"))
    return (lat, lon) if valid(lat, lon) else None


def _approved_fields(row, published_on):
    households = _parse_int(_first_text(
        row, "HSHLD_CNT", "PLAN_HSHLD_CNT", "TOT_HSHLD_CNT",
        "BUILD_HSHLD_CNT", "SUP_HSHLD_CNT", "HSHLD_CO", "PLND_HSHLD_CNT",
        "TOT_BUILT_HOUSEHOLDS", "planned_households",
    ))
    project_approved = _parse_date(_first_text(
        row, "BIZ_APPR_YMD", "BSNS_APPR_YMD", "IMPL_APPR_YMD",
        "SGG_APPR_YMD", "PRJCT_APPR_YMD", "BIZ_IMPL_YMD",
        # TbSeoulRedevStatus: the first approval is when the plan became known; later ones are amendments.
        "BIZ_IMPLEMENTATION_INIT_YMD", "BIZ_IMPLEMENTATION_LAST_YMD", "project_approved_on",
    ), published_on)
    management_disposal = _parse_date(_first_text(
        row, "MGMT_DISP_YMD", "MNG_DISP_YMD", "DISP_APPR_YMD",
        "MNGMNT_DSPSL_YMD", "MGMT_DISPOSITION_INIT_YMD", "MGMT_DISPOSITION_LAST_YMD",
        "management_disposal_on",
    ), published_on)
    if not households or households <= 0 or (project_approved is None and management_disposal is None):
        return None
    return households, project_approved, management_disposal


def _project_identity(row):
    name = _first_text(row, "CAFE_NM", "BIZ_NM", "ZONE_NM", "REDEV_NM", "BSNS_NM", "NAME", "name")
    dong = _first_text(row, "BJDONG_NM", "DONG_NM", "EMD_NM", "ADONG_NM", "dong") or _seoul_lot(row)[0]
    addr = _row_address(row)
    project_id = _first_text(
        row, "CAFE_ID", "BIZ_CD", "ZONE_CD", "REDEV_CD", "CODE",
        "MNG_NO", "BSNS_PK", "BSNS_CD", "ID", "project_id",
    )
    if not project_id:
        project_id = "seoul-" + sha256(f"{dong}|{name}|{addr}".encode("utf-8")).hexdigest()[:16]
    return project_id, name, dong, addr


def geocode_addresses(db, addresses, naver_id, naver_secret, *, persist=True):
    """Resolve Seoul addresses to (lat, lon) using redevelopment_geocode_cache and Naver Geocode API."""
    norm_to_originals = {}
    for addr in addresses:
        key = address_key(addr)
        if key:
            norm_to_originals.setdefault(key, []).append(addr)
    if not norm_to_originals:
        return {}

    keys = sorted(norm_to_originals)
    can_read_cache = True
    if persist:
        with db.transaction():
            db.execute(GEOCODE_CACHE_SQL)
    else:
        reg = db.execute("SELECT to_regclass('redevelopment_geocode_cache')").fetchone()
        can_read_cache = bool(reg and (reg["to_regclass"] if isinstance(reg, dict) else reg[0]))

    cached_rows = (
        db.execute(
            "SELECT address_key, latitude, longitude FROM redevelopment_geocode_cache WHERE address_key = ANY(%s)",
            (keys,),
        ).fetchall()
        if can_read_cache
        else []
    )
    resolved = {}
    for row in cached_rows:
        if isinstance(row, dict):
            k, lat, lon = row["address_key"], row["latitude"], row["longitude"]
        else:
            k, lat, lon = row[0], row[1], row[2]
        if valid(lat, lon):
            resolved[k] = (float(lat), float(lon))

    missing = [k for k in keys if k not in resolved]
    if missing and naver_id and naver_secret:
        headers = {
            "X-NCP-APIGW-API-KEY-ID": naver_id,
            "X-NCP-APIGW-API-KEY": naver_secret,
            "Accept": "application/json",
        }
        to_store = []
        for k in missing:
            query = f"서울특별시 {k}" if not k.startswith("서울") else k
            url = f"{NAVER_URL}?{urlencode({'query': query})}"
            try:
                payload = _http_get_json(url, headers=headers, timeout=15)
            except RuntimeError:
                continue
            if not isinstance(payload, dict) or payload.get("status") != "OK":
                continue
            for item in payload.get("addresses") or []:
                lat = _parse_float(item.get("y"))
                lon = _parse_float(item.get("x"))
                if valid(lat, lon):
                    resolved[k] = (lat, lon)
                    to_store.append((k, lat, lon))
                    break
        if to_store and persist:
            with db.transaction():
                with db.cursor() as cur:
                    cur.executemany(
                        "INSERT INTO redevelopment_geocode_cache(address_key, latitude, longitude, updated_at) "
                        "VALUES (%s, %s, %s, now()) "
                        "ON CONFLICT (address_key) DO UPDATE "
                        "SET latitude = EXCLUDED.latitude, longitude = EXCLUDED.longitude, updated_at = now()",
                        to_store,
                    )

    result = {}
    for k, point in resolved.items():
        result[k] = point
        for orig in norm_to_originals.get(k, ()):
            result[orig] = point
    return result


def normalize_api_projects(raw_rows, published_on, coords_by_addr, *, service_label=None):
    """Normalize Seoul Open API rows into SNAPSHOT_COLUMNS dicts and determine complete_coverage."""
    label = _service_name(service_label)
    source = f"seoul_openapi:{label}"
    coords_by_addr = coords_by_addr or {}
    eligible_ids = set()
    projects = {}

    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        approved_info = _approved_fields(row, published_on)
        if approved_info is None:
            continue
        households, project_approved, management_disposal = approved_info
        project_id, name, dong, addr = _project_identity(row)
        if not name:
            continue

        eligible_ids.add(project_id)
        point = coords_by_addr.get(addr) or coords_by_addr.get(address_key(addr)) or _inline_point(row)
        if point is None or not valid(point[0], point[1]):
            continue

        approved_dates = [d for d in (project_approved, management_disposal) if d is not None]
        completed = _parse_date(_first_text(
            row, "CMPL_YMD", "COMP_YMD", "USE_APPR_YMD", "CMPLTN_YMD", "completed_on",
        ), published_on)
        if completed is not None and completed >= max(approved_dates):
            completion_status = "completed"
            completed_str = completed.isoformat()
        else:
            completion_status = "active"
            completed_str = None

        projects[project_id] = {
            "project_id": project_id,
            "dong": dong,
            "name": name,
            "latitude": float(point[0]),
            "longitude": float(point[1]),
            "planned_households": households,
            "project_approved_on": project_approved.isoformat() if project_approved else None,
            "management_disposal_on": management_disposal.isoformat() if management_disposal else None,
            "completed_on": completed_str,
            "completion_status": completion_status,
            "source": source,
        }

    ordered = [projects[pid] for pid in sorted(projects)]
    eligible = len(eligible_ids)
    complete_coverage = eligible >= 50 and (len(ordered) / eligible) >= 0.95
    return ordered, complete_coverage


def collect_monthly(today=None, *, force=False, dry_run=False, service=None):
    """Collect Seoul redevelopment Open API data and store a monthly snapshot."""
    published_on = today or datetime.now(KST).date()
    api_key = (os.environ.get("SEOUL_DATA_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("SEOUL_DATA_API_KEY not configured")
    svc = _service_name(service)
    naver_id = (os.environ.get("NAVER_MAPS_API_KEY_ID") or "").strip()
    naver_secret = (os.environ.get("NAVER_MAPS_API_KEY") or "").strip()

    with psycopg.connect(autocommit=True, connect_timeout=8) as db:
        has_snapshot_table = True
        if not dry_run:
            with db.transaction():
                db.execute(SNAPSHOT_SQL)
        else:
            reg = db.execute("SELECT to_regclass('redevelopment_project_snapshots')").fetchone()
            has_snapshot_table = bool(reg and (reg["to_regclass"] if isinstance(reg, dict) else reg[0]))
        if not force and has_snapshot_table:
            existing = db.execute(
                "SELECT published_on FROM redevelopment_project_snapshots "
                "WHERE to_char(published_on, 'YYYY-MM') = to_char(%s::date, 'YYYY-MM') "
                "AND complete_coverage = true LIMIT 1",
                (published_on,),
            ).fetchone()
            if existing:
                existing_day = existing[0] if not isinstance(existing, dict) else existing["published_on"]
                return {
                    "published_on": published_on.isoformat(),
                    "skipped": True,
                    "existing_published_on": existing_day.isoformat(),
                    "applied": False,
                }
        raw_rows = fetch_seoul_redevelopment(api_key, service=svc)
        addresses = [
            addr
            for row in raw_rows
            if isinstance(row, dict)
            and _approved_fields(row, published_on) is not None
            and _inline_point(row) is None
            for _, name, _, addr in (_project_identity(row),)
            if name and addr
        ]
        coords = geocode_addresses(db, addresses, naver_id, naver_secret, persist=not dry_run)
        projects, complete = normalize_api_projects(raw_rows, published_on, coords, service_label=svc)
        if not projects:
            raise RuntimeError("no valid redevelopment projects collected")
        if not dry_run:
            store_snapshot(db, published_on, projects, complete_coverage=complete)
    return {
        "published_on": published_on.isoformat(),
        "projects": len(projects),
        "complete_coverage": complete,
        "applied": not dry_run,
        "skipped": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("report", "snapshot", "collect", "probe"))
    parser.add_argument("--file", type=Path)
    parser.add_argument("--published-on", type=date.fromisoformat)
    parser.add_argument("--apply", action="store_true", help="Write a verified snapshot to the explicit snapshot DSN")
    parser.add_argument("--complete-coverage", action="store_true", help="Assert that the snapshot covers the entire reporting area")
    parser.add_argument("--force", action="store_true", help="Collect even if a complete snapshot already exists this month")
    parser.add_argument("--dry-run", action="store_true", help="Collect and normalize without writing to the database")
    args = parser.parse_args(argv)
    if args.command == "snapshot":
        if args.file is None or args.published_on is None:
            parser.error("snapshot requires --file and --published-on")
        try:
            projects = read_snapshot(args.file, args.published_on)
            if args.apply:
                dsn = os.environ.get("JIPFIT_REDEVELOPMENT_SNAPSHOT_DSN")
                if not dsn:
                    parser.error("--apply requires JIPFIT_REDEVELOPMENT_SNAPSHOT_DSN")
                with psycopg.connect(dsn, connect_timeout=8) as db:
                    store_snapshot(db, args.published_on, projects, complete_coverage=args.complete_coverage)
        except (OSError, ValueError) as exc:
            raise SystemExit(str(exc)) from None
        except psycopg.Error as exc:
            raise SystemExit(f"snapshot database error ({exc.sqlstate or type(exc).__name__})") from None
        print(json.dumps({"published_on": args.published_on.isoformat(), "projects": len(projects),
                          "complete_coverage": args.complete_coverage, "applied": args.apply}))
        return 0
    if args.command == "probe":
        api_key = (os.environ.get("SEOUL_DATA_API_KEY") or "").strip()
        if not api_key:
            raise SystemExit("SEOUL_DATA_API_KEY not configured")
        svc = _service_name()
        try:
            total, sample_rows = _request_seoul_page(api_key, svc, 1, 5)
        except RuntimeError as exc:
            raise SystemExit(str(exc)) from None
        sample_keys = sorted({k for row in sample_rows if isinstance(row, dict) for k in row.keys()})
        parsed, _ = normalize_api_projects(sample_rows, datetime.now(KST).date(), {}, service_label=svc)
        print(json.dumps({
            "service": svc,
            "list_total_count": total,
            "sample_count": len(sample_rows),
            "sample_keys": sample_keys,
            "parsed_with_inline_coords": len(parsed),
        }, ensure_ascii=False))
        return 0
    if args.command == "collect":
        if args.file or args.apply or args.complete_coverage:
            parser.error("snapshot options require the snapshot command")
        try:
            result = collect_monthly(args.published_on, force=args.force, dry_run=args.dry_run)
        except (OSError, RuntimeError, ValueError) as exc:
            raise SystemExit(str(exc)) from None
        except psycopg.Error as exc:
            raise SystemExit(f"collect database error ({exc.sqlstate or type(exc).__name__})") from None
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.file or args.published_on or args.apply or args.complete_coverage or args.force or args.dry_run:
        parser.error("snapshot/collect options cannot be used with report")
    with psycopg.connect(connect_timeout=8) as db:
        if not db.execute("SELECT to_regclass('redevelopment_projects')").fetchone()[0]:
            print("redevelopment_projects: table not created yet")
        else:
            total, located = db.execute(
                "SELECT count(*), count(latitude) FROM redevelopment_projects"
            ).fetchone()
            print(f"redevelopment_projects: {total:,} total, {located:,} geocoded")
        if not db.execute("SELECT to_regclass('redevelopment_project_snapshots')").fetchone()[0]:
            print("redevelopment_project_snapshots: table not created yet")
        else:
            count = db.execute("SELECT count(*) FROM redevelopment_project_snapshots").fetchone()[0]
            latest = db.execute(
                "SELECT published_on, complete_coverage, jsonb_array_length(projects) "
                "FROM redevelopment_project_snapshots ORDER BY published_on DESC LIMIT 1"
            ).fetchone()
            if latest:
                print(
                    f"redevelopment_project_snapshots: {count:,} snapshots, "
                    f"latest={latest[0].isoformat()}, projects={latest[2]:,}, complete_coverage={latest[1]}"
                )
            else:
                print("redevelopment_project_snapshots: 0 snapshots")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
