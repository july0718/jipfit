"""Public facility catalogs and the facility summary of every complex.

  python facilities.py refresh [--dry-run]    # fetch the public catalogs, then recompute
  python facilities.py sync                   # recompute complex_facilities from the stored catalogs

The catalogs start from the snapshot in facilities_seed/ and are replaced source by source from the public
data. Request URLs carry the API keys, so only exception types are printed.
"""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta, timezone
import io
import json
import math
import os
from pathlib import Path
import re
import time
import unicodedata
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import numpy as np
import psycopg

ROOT = Path(__file__).resolve().parent
SEED = ROOT / "facilities_seed"
KST = timezone(timedelta(hours=9))
LOCK = 1121507  # One replacement of the catalogs or of complex_facilities at a time.
NEARBY_SOURCES = ("marts", "hospitals", "parks", "academies")
SOURCES = ("apartments", "stations", "schools", "marts", "hospitals", "parks", "academies")
CATALOGS = {
    "apartments": ("facility_apartments", ("gu", "dong", "name", "latitude", "longitude", "households", "parking")),
    "stations": ("facility_stations", ("seq", "name", "lines", "latitude", "longitude")),
    "schools": ("facility_schools", ("seq", "name", "level", "address", "latitude", "longitude")),
}
NEARBY_CATALOGS = {
    "marts": ("facility_marts", ("seq", "name", "kind", "address", "latitude", "longitude")),
    "hospitals": ("facility_hospitals", ("seq", "name", "address", "latitude", "longitude")),
    "parks": ("facility_parks", ("seq", "name", "area_m2", "latitude", "longitude")),
    "academies": ("facility_academies", ("seq", "address", "latitude", "longitude")),
}
ALL_CATALOGS = {**CATALOGS, **NEARBY_CATALOGS}
ANCHORS = ("facility_school_anchors", ("name", "level", "address", "latitude", "longitude"))
KEYS = {"apartments": "SEOUL_DATA_API_KEY", "stations": "TDATA_SUBWAY_API_KEY", "schools": "NEIS_API_KEY",
        "marts": "SEOUL_DATA_API_KEY", "hospitals": "SEOUL_DATA_API_KEY", "parks": "SEOUL_DATA_API_KEY",
        "academies": "NEIS_API_KEY"}
LEVELS = ("초등학교", "중학교", "고등학교")
# Same-name station rows this close are one transfer station (서울역's platforms span 510 m); 신촌's
# 2호선 and 경의중앙선 stations, 715 m apart, have no transfer and stay separate.
TRANSFER_METRES = 600
EARTH = 6371008.8
RADIANS = math.pi / 180
NAVER_URL = "https://maps.apigw.ntruss.com/map-geocode/v2/geocode"
GEOCODE_INTERVAL_SEC = 0.205

# Living-facility selection, copied from jipfit-model-lab/scripts/X8_amenity/build_x8_amenity.py
# (prepare_marts, prepare_hospitals, prepare_parks, prepare_academies).
SSM_OR_NON_MART_EXCLUDE = re.compile(
    r"익스프레스|에브리데이|노브랜드|GS\s*THE\s*FRESH|지에스더프레시|하이마트|"
    r"영풍문고|세운상가|미소종합유통|현대화유통기업|건강백화점",
    re.IGNORECASE,
)
MART_DEPT_BRAND_INCLUDE = re.compile(
    r"이마트|트레이더스|홈플러스|롯데마트|코스트코|하나로마트|농협유통|킴스클럽|"
    r"롯데백화점|롯데쇼핑.*관악점|신세계백화점|\(주\)신세계\s*타임스퀘어점|하우스오브신세계|"
    r"현대백화점|THE\s*HYUNDAI\s*SEOUL|갤러리아백화점|아이파크.*백화점|엔씨백화점|NC구로점|NC백화점|"
    r"뉴코아백화점|이랜드리테일\s*(?:강남점|강서점)|행복한백화점|건영옴니백화점",
    re.IGNORECASE,
)
ROAD_BLDG_RE = re.compile(
    r"^((?:서울특별시|경기도|인천광역시)\s+\S+(?:시\s+\S+구|시|구|군)\s+\S+(?:대로|로|길)\s*(?:지하\s*)?\d+(?:-\d+)?)\b"
)
PARK_AREA_RE = re.compile(r"([\d,]+(?:\.\d+)?)\s*(?:㎡|㎥|m²|m2|제곱미터)")
_last_geocode_at = 0.0


def distance(lat, lon, y, x):
    """Straight-line (haversine) distance in metres."""
    a = (math.sin((y - lat) * RADIANS / 2) ** 2
         + math.cos(lat * RADIANS) * math.cos(y * RADIANS) * math.sin((x - lon) * RADIANS / 2) ** 2)
    return 2 * EARTH * math.asin(math.sqrt(min(1, a)))


def whole_metres(value):
    """Round halves up like JavaScript Math.round; Python's round() would round them to even."""
    return math.floor(value + 0.5)


def valid(lat, lon):
    return lat is not None and lon is not None and 37 <= lat <= 38.5 and 126 <= lon <= 128


def simple(name, dong):
    """Apartment name reduced for matching: no separators, no trailing '아파트', no leading dong name."""
    text = re.sub(r"[\s﻿·._-]", "", unicodedata.normalize("NFKC", name).lower()).removesuffix("아파트")
    prefix = dong.removesuffix("동")
    if len(prefix) >= 2 and text.startswith(prefix):
        text = text[len(prefix):]
    return text


def nearest(lat, lon, records):
    """[name, kind, metres, latitude, longitude] of the closest record; the earlier one wins a tie."""
    best, metres = None, math.inf
    for name, kind, y, x in records:
        found = distance(lat, lon, y, x)
        if found < metres:
            best, metres = (name, kind, y, x), found
    return [best[0], best[1], whole_metres(metres), best[2], best[3]] if best else None


def compute_facilities(complexes, catalog):
    """Facility summary of each complex, keyed by complex_id.

    complexes: dicts with complex_id, name, address, latitude and longitude. catalog: rows in source order,
    apartments [gu, dong, name, latitude, longitude, households, parking], stations [name, lines, latitude,
    longitude] and schools [name, level, address, latitude, longitude].
    """
    apartments = catalog["apartments"]
    by_name = defaultdict(list)
    for index, (gu, dong, name, *_) in enumerate(apartments):
        by_name[gu, dong, simple(name, dong)].append(index)
    stations = catalog["stations"]
    schools = [[(name, kind, y, x) for name, kind, _, y, x in catalog["schools"] if kind == level]
               for level in LEVELS]

    candidates, uses = {}, Counter()
    for home in complexes:
        words = re.split(r"\s+", home["address"])
        lat, lon = home["latitude"], home["longitude"]
        if len(words) < 3 or not words[2] or not valid(lat, lon):
            continue
        gu, dong = words[1], words[2]
        hits = [index for index in by_name.get((gu, dong, simple(home["name"], dong)), ())
                if distance(lat, lon, apartments[index][3], apartments[index][4]) <= 350]
        # An apartment is linked only when a single complex of the district (from complex_id) points at it.
        district = tuple(home["complex_id"].split(" ")[1:2])
        uses.update((district, index) for index in hits)
        if len(hits) == 1:
            candidates[home["complex_id"]] = (district, hits[0])

    nearby, result = {}, {}
    for home in complexes:
        key = candidates.get(home["complex_id"])
        households = parking = None
        if key and uses[key] == 1:
            count, spaces = apartments[key[1]][5:7]
            if count is not None and count > 0:
                households = count
                if isinstance(spaces, int) and spaces >= 0:
                    parking = spaces / count
        station = found = None
        lat, lon = home["latitude"], home["longitude"]
        if valid(lat, lon):
            if (lat, lon) not in nearby:
                nearby[lat, lon] = (nearest(lat, lon, stations),
                                    [row for row in (nearest(lat, lon, records) for records in schools) if row])
            station, found = nearby[lat, lon]
        result[home["complex_id"]] = {"households": households, "parking": parking,
                                      "station": station, "schools": found}
    return result


def _nearby_distances(origin, points):
    """Vectorized haversine in metres, exactly as the former build_nearby_places.py."""
    lat, lon = origin
    y, x = points
    a = np.sin((lat - y) / 2) ** 2 + np.cos(lat) * np.cos(y) * np.sin((lon - x) / 2) ** 2
    return 2 * 6_371_008.8 * np.arcsin(np.sqrt(a))


def _nearby_points(rows, latitude, longitude):
    return np.radians([(float(row[latitude]), float(row[longitude])) for row in rows]).reshape(-1, 2).T


def load_park_exclusions():
    """(name, latitude, longitude) rows people excluded from the park catalog (e.g. a wrong coordinate)."""
    try:
        document = json.loads((SEED / "park_exclusions.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {(item["name"], float(item["latitude"]), float(item["longitude"]))
            for item in document.get("excluded", [])}


def _nearby_nearest(origin, rows, points, latitude, longitude):
    if not rows:
        return None
    metres = _nearby_distances(origin, points)
    index = int(metres.argmin())
    row = rows[index]
    return {"name": row[0], "distance_m": round(float(metres[index])),
            "latitude": float(row[latitude]), "longitude": float(row[longitude])}


def compute_nearby(complexes, catalog, exclusions=None):
    """Nearest mart, hospital and park plus the academy count within 1 km for every complex.

    catalog rows are in stored source order: marts [name, kind, address, latitude, longitude],
    hospitals [name, address, latitude, longitude], parks [name, area_m2, latitude, longitude] and
    academies [address, latitude, longitude]. The distance formula, Earth radius, Python round() and
    first-row tie rule match the former build_nearby_places.py. A complex without usable coordinates
    has no entry (NULL in complex_facilities.nearby).
    """
    if exclusions is None:
        exclusions = load_park_exclusions()
    parks = [row for row in catalog.get("parks", [])
             if (row[0], float(row[2]), float(row[3])) not in exclusions]
    prepared = {}
    for kind, (rows, latitude, longitude) in {
        "mart": (catalog.get("marts", []), 3, 4),
        "hospital": (catalog.get("hospitals", []), 2, 3),
        "park": (parks, 2, 3),
    }.items():
        prepared[kind] = (rows, _nearby_points(rows, latitude, longitude), latitude, longitude)
    academies = _nearby_points(catalog.get("academies", []), 1, 2)
    result = {}
    for home in complexes:
        lat, lon = home["latitude"], home["longitude"]
        if not valid(lat, lon):
            result[home["complex_id"]] = None
            continue
        origin = np.radians([lat, lon])
        item = {kind: _nearby_nearest(origin, rows, points, latitude, longitude)
                for kind, (rows, points, latitude, longitude) in prepared.items()}
        item["academy_count_1km"] = int(np.count_nonzero(_nearby_distances(origin, academies) <= 1000))
        result[home["complex_id"]] = item
    return result


def _request(url, fields=None, referer=None, headers=None, timeout=40):
    merged = {"User-Agent": "Jipfit/1.0"}
    if referer:
        merged["Referer"] = referer
    if headers:
        merged.update(headers)
    request = Request(url, data=urlencode(fields).encode() if fields else None, headers=merged)
    with urlopen(request, timeout=timeout) as response:
        return response.read()


def normalize_query_address(addr, gu_hint=""):
    """Normalize a Korean road/lot address for Naver Geocoding, as the X8 prepare_* helpers do."""
    s = str(addr or "").strip()
    if not s or s == "호":
        return ""
    s = re.sub(r"\([^)]*\)", " ", s)
    s = s.split("(")[0].split(",")[0]
    s = re.sub(r"-0\b", "", s)
    s = re.sub(r"(\d+)\s*번지\s*(\d+)\s*호", r"\1-\2", s)
    s = re.sub(r"(\d+)\s*번지", r"\1", s)
    s = re.sub(r"\b(\d+)\s*호\b", r"\1", s)
    s = " ".join(s.split())
    s = re.sub(r"^서울시\s+", "서울특별시 ", s)
    s = re.sub(r"^서울\s+", "서울특별시 ", s)
    # Collapse accidental space between road stem and N길 (e.g. '화곡로 13길' -> '화곡로13길')
    s = re.sub(r"(\S+(?:대로|로))\s+(\d+[가-하]?길)\b", r"\1\2", s)

    if gu_hint:
        has_gu = bool(re.search(r"\S+구\b", s))
        if s.startswith("서울특별시 ") and not has_gu:
            s = s.replace("서울특별시 ", f"서울특별시 {gu_hint} ", 1)
        elif not s.startswith(("서울", "경기", "인천")) and not has_gu:
            s = f"서울특별시 {gu_hint} {s}"
        elif not s.startswith(("서울", "경기", "인천")) and has_gu:
            s = f"서울특별시 {s}"

    m = ROAD_BLDG_RE.match(s)
    if m:
        return " ".join(m.group(1).split())
    return s


def _mart_kind(name, biz_type):
    """The two kinds shown for a large store: a department store or a hypermarket."""
    if biz_type == "백화점" or "백화점" in name or "이랜드리테일" in name:
        return "백화점"
    return "대형마트"


def _park_area(value):
    match = PARK_AREA_RE.search(str(value or "").replace(" ", ""))
    if not match:
        return None
    return float(match.group(1).replace(",", ""))


def _naver_geocode(address, key_id, key_secret):
    """The building/lot point Naver Geocoding returns for one address, or None when unresolved."""
    global _last_geocode_at
    now = time.monotonic()
    if _last_geocode_at and now - _last_geocode_at < GEOCODE_INTERVAL_SEC:
        time.sleep(GEOCODE_INTERVAL_SEC - (now - _last_geocode_at))
    _last_geocode_at = time.monotonic()
    url = f"{NAVER_URL}?{urlencode({'query': address})}"
    headers = {
        "X-NCP-APIGW-API-KEY-ID": key_id,
        "X-NCP-APIGW-API-KEY": key_secret,
        "Accept": "application/json",
    }
    try:
        payload = json.loads(_request(url, headers=headers, timeout=20))
    except HTTPError as exc:
        if exc.code in (400, 404, 422):
            return None
        raise
    if not isinstance(payload, dict) or payload.get("status") != "OK":
        return None
    for candidate in payload.get("addresses") or []:
        elements = {kind: (element.get("longName") or "").strip()
                    for element in (candidate.get("addressElements") or [])
                    for kind in (element.get("types") or [])}
        # Reject administrative-area-only centroid fallbacks; require a building or lot number.
        if not (elements.get("BUILDING_NUMBER") or elements.get("LAND_NUMBER")):
            continue
        try:
            lat, lon = float(candidate["y"]), float(candidate["x"])
        except (KeyError, TypeError, ValueError):
            continue
        if valid(lat, lon):
            return lat, lon
    return None


def _checked_month(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return f"{value:%Y-%m}"
    return str(value)[:7]


def geocode_addresses(db, addresses, today, *, dry_run=False, state=None):
    """Resolve normalized addresses with the facility_geocode cache, then Naver for new or retried ones.

    Successful cache rows are reused without an API call. A failed row is skipped for the rest of its
    checked month (the facility is left out that month) and tried again in a later month. New attempts
    are written to facility_geocode unless dry_run. state keeps one refresh's lookups in memory.
    """
    state = state if state is not None else {}
    cache = state.setdefault("cache", {})
    requested = list(dict.fromkeys(str(address).strip() for address in addresses if str(address or "").strip()))
    missing = [address for address in requested if address not in cache]
    if missing:
        rows = db.execute(
            "SELECT address, latitude, longitude, status, checked_at FROM facility_geocode "
            "WHERE address = ANY(%s)", (missing,)).fetchall()
        for row in rows:
            if isinstance(row, dict):
                address, lat, lon, status, checked = (
                    row["address"], row["latitude"], row["longitude"], row["status"], row["checked_at"])
            else:
                address, lat, lon, status, checked = row
            cache[address] = (status, lat, lon, _checked_month(checked))
        for address in missing:
            cache.setdefault(address, None)

    month = f"{today:%Y-%m}"
    resolved, pending = {}, []
    for address in requested:
        entry = cache.get(address)
        if entry is not None:
            status, lat, lon, checked = entry
            if status == "ok" and valid(lat, lon):
                resolved[address] = (float(lat), float(lon))
                continue
            if status == "failed" and checked == month:
                continue
        pending.append(address)
    if not pending:
        return resolved

    key_id = (os.environ.get("NAVER_MAPS_API_KEY_ID") or "").strip()
    key_secret = (os.environ.get("NAVER_MAPS_API_KEY") or "").strip()
    if not (key_id and key_secret):
        if not state.get("geocode_skip_reported"):
            print("Facilities geocoding skipped (Naver credentials not configured)", flush=True)
            state["geocode_skip_reported"] = True
        return resolved
    checked_at = datetime(today.year, today.month, today.day, 12, tzinfo=KST)
    updates = []
    for address in pending:
        point = _naver_geocode(address, key_id, key_secret)
        if point:
            resolved[address] = point
            updates.append((address, point[0], point[1], "ok", checked_at))
            cache[address] = ("ok", point[0], point[1], month)
        else:
            updates.append((address, None, None, "failed", checked_at))
            cache[address] = ("failed", None, None, month)
    if updates and not dry_run:
        with db.transaction():
            with db.cursor() as cur:
                cur.executemany("""
                    INSERT INTO facility_geocode(address, latitude, longitude, status, checked_at)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (address) DO UPDATE SET latitude = EXCLUDED.latitude,
                        longitude = EXCLUDED.longitude, status = EXCLUDED.status, checked_at = EXCLUDED.checked_at
                """, updates)
    return resolved


def _address_resolver(today, *, dry_run=False):
    """A geocode(addresses) callable for the new-source fetch helpers, with one refresh-wide lookup state."""
    state = {}

    def resolve(addresses):
        with psycopg.connect(connect_timeout=8) as db:
            return geocode_addresses(db, addresses, today, dry_run=dry_run, state=state)

    return resolve


def _coordinates(lat, lon):
    try:
        lat, lon = float(lat), float(lon)
    except (ValueError, TypeError):
        return None
    return (lat, lon) if valid(lat, lon) else None


def _count(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value >= 0 and value.is_integer() else None
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    if text.isdecimal():
        return int(text)
    try:
        parsed = float(text)
    except ValueError:
        return None
    return int(parsed) if math.isfinite(parsed) and parsed >= 0 and parsed.is_integer() else None


def _first_text(record, *keys):
    for name in keys:
        value = record.get(name)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def fetch_apartments(key):
    """(source label, rows) of the Seoul apartment complex catalog via OpenAptInfo JSON API."""
    from urllib.parse import quote

    encoded_key = quote(key, safe="")
    rows = []
    start = 1
    page_size = 1000
    total = None
    while True:
        end = start + page_size - 1
        url = f"http://openapi.seoul.go.kr:8088/{encoded_key}/json/OpenAptInfo/{start}/{end}/"
        data = json.loads(_request(url))
        body = data.get("OpenAptInfo")
        if not isinstance(body, dict) or "row" not in body:
            raise ValueError("unexpected OpenAptInfo response")
        if total is None:
            total = int(body.get("list_total_count") or 0)
        records = body.get("row") or []
        for r in records:
            xy = _coordinates(
                r.get("YCRD") if r.get("YCRD") not in (None, "") else r.get("WGS84_Y", r.get("LAT")),
                r.get("XCRD") if r.get("XCRD") not in (None, "") else r.get("WGS84_X", r.get("LOT")),
            )
            gu = _first_text(r, "SGG_ADDR", "GU_NM", "LCTN_SIGUNGU_NM")
            dong = _first_text(r, "EMD_ADDR", "DONG_NM", "LCTN_EMD_NM")
            name = _first_text(r, "APT_NM", "K_APT_NM")
            kind = _first_text(r, "CMPX_CLSF", "BLDG_TY")
            if xy and gu and dong and name and "오피스텔" not in kind:
                households = _count(r.get("TNOHSH") if r.get("TNOHSH") not in (None, "")
                                    else r.get("DAESU", r.get("TOT_HSHLD_CNT")))
                parking = _count(r.get("PRK_CNTOM") if r.get("PRK_CNTOM") not in (None, "")
                                 else r.get("PARK_CNT", r.get("TOT_PKNG_CNT")))
                rows.append([gu, dong, name, *xy, households, parking])
        if not records or start + len(records) - 1 >= total:
            break
        start += len(records)
        if start > 50000:
            raise ValueError("OpenAptInfo pagination stalled")
    return "서울시 공동주택 아파트 정보 OpenAptInfo", rows


def transfer_lines(rows):
    """[name, lines, lat, lon] rows, each labelled with every line of its transfer station.

    The source has one row per line platform, with its own coordinates. Same-name rows linked by steps of at
    most TRANSFER_METRES form one station; each row keeps its coordinates, so distances stay per platform.
    """
    parent = list(range(len(rows)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_name = defaultdict(list)
    for i, (name, _, y, x) in enumerate(rows):
        for j in by_name[name]:
            if distance(y, x, rows[j][2], rows[j][3]) <= TRANSFER_METRES:
                parent[root(i)] = root(j)
        by_name[name].append(i)
    lines = defaultdict(set)
    for i, row in enumerate(rows):
        lines[root(i)].update(row[1])
    return [[name, "·".join(sorted(lines[root(i)])), y, x] for i, (name, _, y, x) in enumerate(rows)]


def _supplemental_stations():
    """Supplemental private/regional stations absent from Seoul T-Data."""
    path = SEED / "supplemental_stations.json"
    if not path.exists():
        return []
    document = json.loads(path.read_text(encoding="utf-8"))
    return document.get("rows", [])


def merge_supplemental_stations(rows_map, supplemental):
    """Merge supplemental stations into {(name, lat, lon): set(lines)} without dropping existing platforms."""
    merged = {key: set(lines) for key, lines in rows_map.items()}
    for item in supplemental:
        name = item.get("name")
        line = item.get("line")
        xy = _coordinates(item.get("latitude"), item.get("longitude"))
        if not (name and line and xy):
            continue
        # If an existing same-name platform is within TRANSFER_METRES, add the line to that platform
        # rather than introducing a duplicate coordinate row; otherwise add the new station platform.
        nearest_key = None
        nearest_dist = math.inf
        for key in merged:
            if key[0] == name:
                dist = distance(xy[0], xy[1], key[1], key[2])
                if dist <= TRANSFER_METRES and dist < nearest_dist:
                    nearest_key, nearest_dist = key, dist
        if nearest_key is not None:
            merged[nearest_key].add(line)
        else:
            merged.setdefault((name, xy[0], xy[1]), set()).add(line)
    return merged


def fetch_stations(key, *, supplemental=None):
    """(source label, rows) of the subway station coordinates, lines merged per transfer station."""
    url = "https://t-data.seoul.go.kr/apig/apiman-gateway/tapi/TaimsKsccDvSubwayStationGeom/1.0?"
    rows = {}
    start = 1
    while True:
        data = json.loads(_request(url + urlencode({"apikey": key, "startRow": start, "rowCnt": 500})))
        if not isinstance(data, list):
            raise ValueError("unexpected station response")
        before = len(rows)
        for r in data:
            xy = _coordinates(r["convY"], r["convX"])
            if xy and r["stnKrNm"] and r["lineNm"]:
                rows.setdefault((r["stnKrNm"], *xy), set()).add(r["lineNm"])
        if len(data) < 500:
            break
        if len(rows) == before or start > 10000:
            raise ValueError("station pagination stalled")
        start += len(data)
    extra = _supplemental_stations() if supplemental is None else supplemental
    if extra:
        rows = merge_supplemental_stations(rows, extra)
    return ("서울 교통빅데이터플랫폼 지하철역 좌표정보",
            transfer_lines([[name, lines, y, x] for (name, y, x), lines in rows.items()]))


def fetch_schools(key, anchors):
    """(source label, rows) of the NEIS school list; anchors [name, level, address, lat, lon] give coordinates."""
    def identity(name, level, address):
        return (name.strip(), level, re.sub(r"\s+", "", address.split("(")[0]))

    coordinates = {identity(n, k, a): (y, x) for n, k, a, y, x in anchors}
    url = "https://open.neis.go.kr/hub/schoolInfo?"
    page = 1
    rows = []
    processed = 0
    while True:
        data = json.loads(_request(url + urlencode(
            {"KEY": key, "Type": "json", "ATPT_OFCDC_SC_CODE": "B10", "pIndex": page, "pSize": 500})))
        result = data["schoolInfo"]
        total = result[0]["head"][0]["list_total_count"]
        records = result[1]["row"]
        for r in records:
            n, k, a = r["SCHUL_NM"], r["SCHUL_KND_SC_NM"], r["ORG_RDNMA"]
            xy = coordinates.get(identity(n, k, a or ""))
            if xy:
                rows.append([n, k, a, *xy])
        processed += len(records)
        if processed == total:
            break
        if not records or processed > total:
            raise ValueError("incomplete school catalog")
        page += 1
    return "나이스 서울 학교 명부 · 기존 도로명주소 일치 좌표", rows


def _localdata_rows(key, service):
    """All rows of one Seoul open-data service (LOCALDATA_*), 1,000 rows per call."""
    encoded = quote(key, safe="")
    rows, start, total = [], 1, None
    while True:
        end = start + 999
        url = f"http://openapi.seoul.go.kr:8088/{encoded}/json/{service}/{start}/{end}/"
        data = json.loads(_request(url))
        body = data.get(service) if isinstance(data, dict) else None
        if not isinstance(body, dict) or "row" not in body:
            raise ValueError(f"unexpected {service} response")
        if total is None:
            total = int(body.get("list_total_count") or 0)
        part = body.get("row") or []
        if isinstance(part, dict):
            part = [part]
        rows.extend(part)
        if not part or start + len(part) - 1 >= total:
            break
        start += len(part)
        if start > 100000:
            raise ValueError(f"{service} pagination stalled")
    return rows


def fetch_marts(key, geocode=None):
    """(source label, rows) of open 대형마트·백화점 from LOCALDATA_082501, X8 prepare_marts rules.

    geocode(addresses) maps normalized addresses to (lat, lon); a facility whose addresses do not
    resolve is left out of this month's rows.
    """
    raw = _localdata_rows(key, "LOCALDATA_082501")
    selected = []
    for r in raw:
        if r.get("SALS_STTS_CD") != "01" or r.get("DTL_SALS_STTS_NM") == "영업개시전":
            continue
        if r.get("STOR_SE_NM") == "준대규모점포":
            continue
        name = str(r.get("BPLC_NM") or "").strip()
        if SSM_OR_NON_MART_EXCLUDE.search(name):
            continue
        biz = str(r.get("BZSTAT_SE_NM") or "").strip()
        store = str(r.get("STOR_SE_NM") or "").strip()
        if (store == "대규모점포" and biz in ("대형마트", "백화점")) or (
                biz != "전문점" and MART_DEPT_BRAND_INCLUDE.search(name)):
            selected.append((r, normalize_query_address(r.get("ROAD_NM_ADDR")),
                             normalize_query_address(r.get("LOTNO_ADDR"))))
    points = {}
    if geocode:
        points.update(geocode(list(dict.fromkeys(qr for _, qr, _ in selected if qr))) or {})
        fallbacks = [ql for _, qr, ql in selected if (not qr or qr not in points) and ql]
        if fallbacks:
            points.update(geocode(list(dict.fromkeys(fallbacks))) or {})
    rows = []
    for r, qr, ql in selected:
        point = points.get(qr) if qr else None
        if point is None and ql:
            point = points.get(ql)
        if point is None:
            continue
        biz = str(r.get("BZSTAT_SE_NM") or "").strip()
        name = str(r.get("BPLC_NM") or "").strip()
        rows.append([name, _mart_kind(name, biz), qr or ql, float(point[0]), float(point[1])])
    return "서울 열린데이터광장 대규모점포 인허가 LOCALDATA_082501", rows


def fetch_hospitals(key, geocode=None):
    """(source label, rows) of open 종합병원 from LOCALDATA_010101, X8 prepare_hospitals rules."""
    raw = _localdata_rows(key, "LOCALDATA_010101")
    selected = [(r, normalize_query_address(r.get("RDNWHLADDR")),
                 normalize_query_address(r.get("SITEWHLADDR")))
                for r in raw if r.get("TRDSTATEGBN") == "01" and r.get("UPTAENM") == "종합병원"]
    points = {}
    if geocode:
        points.update(geocode(list(dict.fromkeys(qr for _, qr, _ in selected if qr))) or {})
        fallbacks = [ql for _, qr, ql in selected if (not qr or qr not in points) and ql]
        if fallbacks:
            points.update(geocode(list(dict.fromkeys(fallbacks))) or {})
    rows = []
    for r, qr, ql in selected:
        point = points.get(qr) if qr else None
        if point is None and ql:
            point = points.get(ql)
        if point is None:
            continue
        rows.append([str(r.get("BPLCNM") or "").strip(), qr or ql,
                     float(point[0]), float(point[1])])
    return "서울 열린데이터광장 병원 인허가 LOCALDATA_010101", rows


def fetch_parks(key, geocode=None):
    """(source label, rows) of Seoul major parks from SearchParkInfoService, X8 prepare_parks rules.

    Only the Seoul major park source is fetched monthly. The nationwide standard dataset stays in the
    bundled seed (the fixed prefix of parks.json), and refresh_sources joins the two.
    """
    encoded = quote(key, safe="")
    data = json.loads(_request(
        f"http://openapi.seoul.go.kr:8088/{encoded}/json/SearchParkInfoService/1/500/"))
    body = data.get("SearchParkInfoService") if isinstance(data, dict) else None
    if not isinstance(body, dict):
        raise ValueError("unexpected SearchParkInfoService response")
    records = body.get("row") or []
    if isinstance(records, dict):
        records = [records]
    rows, missing = [], []
    for r in records:
        area = _park_area(r.get("AREA"))
        if area is None:
            continue
        if area < 10000.0:
            continue
        point = _coordinates(r.get("YCRD"), r.get("XCRD"))
        if point is not None:
            rows.append([str(r.get("PARK_NM") or "").strip(), area, point[0], point[1]])
        else:
            query = normalize_query_address(r.get("PARK_ADDR"), str(r.get("RGN") or ""))
            missing.append((r, area, query))
    if missing and geocode:
        points = geocode(list(dict.fromkeys(query for _, _, query in missing if query))) or {}
        for r, area, query in missing:
            point = points.get(query)
            if point is not None:
                rows.append([str(r.get("PARK_NM") or "").strip(), area, float(point[0]), float(point[1])])
    return "서울시 주요 공원 SearchParkInfoService (표준데이터는 씨앗 유지)", rows


def fetch_academies(key, geocode=None):
    """(source label, rows) of Seoul academies from NEIS acaInsTiInfo, X8 prepare_academies rules.

    Names are not kept: rows are [address, latitude, longitude] only.
    """
    url = "https://open.neis.go.kr/hub/acaInsTiInfo?"
    raw, page, processed = [], 1, 0
    while True:
        data = json.loads(_request(url + urlencode(
            {"KEY": key, "Type": "json", "ATPT_OFCDC_SC_CODE": "B10", "pIndex": page, "pSize": 1000})))
        result = data["acaInsTiInfo"]
        total = int(result[0]["head"][0]["list_total_count"])
        records = result[1].get("row") or []
        raw.extend(records)
        processed += len(records)
        if processed >= total:
            break
        if not records or processed > total:
            raise ValueError("incomplete academy catalog")
        page += 1
    selected = [r for r in raw
                if r.get("ACA_INSTI_SC_NM") == "학원" and r.get("REG_STTUS_NM") == "개원"
                and r.get("REALM_SC_NM") == "입시.검정 및 보습"]
    items = []
    for r in selected:
        raw_address = str(r.get("FA_RDNMA") or "").strip()
        gu = str(r.get("ADMST_ZONE_NM") or "").strip()
        primary = normalize_query_address(raw_address, gu)
        fallback = " ".join(re.sub(r"\([^)]*\)", " ", raw_address).split(",")[0].split())
        items.append((primary, fallback))
    points = {}
    if geocode:
        points.update(geocode(list(dict.fromkeys(q1 for q1, _ in items if q1))) or {})
        fallbacks = [q2 for q1, q2 in items if (not q1 or q1 not in points) and q2 and q2 != q1]
        if fallbacks:
            points.update(geocode(list(dict.fromkeys(fallbacks))) or {})
    rows = []
    for q1, q2 in items:
        point = points.get(q1) if q1 else None
        if point is None and q2 and q2 != q1:
            point = points.get(q2)
        if point is None:
            continue
        rows.append([q1 or q2, float(point[0]), float(point[1])])
    return "나이스 학원교습소정보 acaInsTiInfo", rows


def _lock(db):
    db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))


def _row_count(db, table):
    return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def _read(db, table, columns, order=""):
    return [list(row) for row in db.execute(f"SELECT {', '.join(columns)} FROM {table}{order}").fetchall()]


def _insert(db, table, columns, rows):
    marks = ", ".join(["%s"] * len(columns))
    with db.cursor() as cur:
        cur.executemany(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})", rows)


def _replace_catalog(db, source, rows, label, month):
    """Swap one source's rows (numbered in their given order) and record where they came from."""
    table, columns = ALL_CATALOGS[source]
    db.execute(f"DELETE FROM {table}")
    _insert(db, table, columns,
            [(seq, *row) for seq, row in enumerate(rows)] if columns[0] == "seq" else [tuple(row) for row in rows])
    db.execute("""
        INSERT INTO facility_sources(source, label, row_count, refreshed_month) VALUES (%s, %s, %s, %s)
        ON CONFLICT (source) DO UPDATE SET label = EXCLUDED.label, row_count = EXCLUDED.row_count,
            refreshed_month = EXCLUDED.refreshed_month, updated_at = clock_timestamp()
    """, (source, label, len(rows), month))


def _seed(name):
    return json.loads((SEED / f"{name}.json").read_text(encoding="utf-8"))


def standard_park_rows():
    """The fixed standard-dataset prefix of the bundled park seed, kept every month."""
    document = _seed("parks")
    fixed = int(document.get("fixed_rows", 0))
    return [list(row) for row in document["rows"][:fixed]]


def ensure_facilities(db, *, compute=True):
    """Load the bundled snapshot into empty catalog tables, then compute complex_facilities if it is empty.

    Called when the updater starts, before the daily sync, and by the commands below. The snapshot is
    committed before the computation, so a failed computation is repeated by the daily sync. compute=False
    leaves the computation to a caller that runs the sync anyway.
    """
    with db.transaction():
        _lock(db)
        for source in SOURCES:
            if not _row_count(db, ALL_CATALOGS[source][0]):
                document = _seed(source)
                _replace_catalog(db, source, document["rows"], document["source"], None)
                print(f"Facilities seed {source}: {len(document['rows']):,}", flush=True)
        table, columns = ANCHORS
        if not _row_count(db, table):
            _insert(db, table, columns, [tuple(row) for row in _seed("school-anchors")])
        if not _row_count(db, "facility_geocode"):
            document = _seed("geocode")
            _insert(db, "facility_geocode", ("address", "latitude", "longitude", "status", "checked_at"),
                    [tuple(row) for row in document["rows"]])
            print(f"Facilities seed geocode: {len(document['rows']):,}", flush=True)
        computed = _row_count(db, "complex_facilities")
    if compute and not computed:
        sync_complex_facilities(db)


def load_catalog(db):
    """The stored catalogs in the shape compute_facilities takes; stations and schools in source order."""
    return {source: _read(db, table, [c for c in columns if c != "seq"],
                          " ORDER BY seq" if "seq" in columns else "")
            for source, (table, columns) in CATALOGS.items()}


def load_nearby_catalog(db):
    """The stored living facility catalogs in source order (seq), without the seq column."""
    return {source: _read(db, table, [c for c in columns if c != "seq"], " ORDER BY seq")
            for source, (table, columns) in NEARBY_CATALOGS.items()}


def sync_complex_facilities(db):
    """Replace complex_facilities from the stored catalogs in one transaction; return the number of complexes."""
    with db.transaction():
        _lock(db)
        catalog = load_catalog(db)
        if not all(catalog.values()):
            raise ValueError("facility catalog is empty")
        fields = ("complex_id", "name", "address", "latitude", "longitude")
        complexes = [dict(zip(fields, row)) for row in _read(db, "complexes", fields, " ORDER BY complex_id")]
        computed = compute_facilities(complexes, catalog)
        nearby = compute_nearby(complexes, load_nearby_catalog(db))
        for complex_id, item in computed.items():
            item["nearby"] = nearby.get(complex_id)

        def encoded(value):
            return None if value is None else json.dumps(value, ensure_ascii=False)

        db.execute("DELETE FROM complex_facilities")
        with db.cursor() as cur:
            cur.executemany("""
                INSERT INTO complex_facilities(complex_id, households, parking, station, schools, nearby)
                VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb)
            """, [(complex_id, item["households"], item["parking"], encoded(item["station"]),
                   encoded(item["schools"]), encoded(item["nearby"]))
                  for complex_id, item in computed.items()])
    print(f"Facilities sync: {len(computed):,} complexes", flush=True)
    return len(computed)


def refresh_sources(today, *, dry_run=False):
    """Replace each catalog from its public source and return the names that failed.

    A source already refreshed this month and a source without its API key are left alone. A result under
    70% of the stored rows is rejected. If anything changed, complex_facilities is recomputed ("sync" in the
    returned list means that step failed). dry_run only fetches and counts.
    """
    month = f"{today:%Y-%m}"
    failed, report, changed = [], [], False
    for source in SOURCES:
        try:
            with psycopg.connect(connect_timeout=8) as db:
                if db.execute("SELECT 1 FROM facility_sources WHERE source = %s AND refreshed_month = %s",
                              (source, month)).fetchone():
                    report.append(f"{source} already refreshed")
                    continue
                anchors = _read(db, *ANCHORS) if source == "schools" else None
            variable = KEYS.get(source)
            key = os.environ.get(variable) if variable else None
            if variable and not key:
                print(f"Facilities {source}: skipped ({variable} not configured)", flush=True)
                report.append(f"{source} skipped")
                continue
            # The download runs outside any transaction.
            if source == "apartments":
                label, rows = fetch_apartments(key)
            elif source == "stations":
                label, rows = fetch_stations(key)
            elif source == "schools":
                label, rows = fetch_schools(key, anchors)
            else:
                resolve = _address_resolver(today, dry_run=dry_run)
                if source == "marts":
                    label, rows = fetch_marts(key, resolve)
                elif source == "hospitals":
                    label, rows = fetch_hospitals(key, resolve)
                elif source == "parks":
                    label, rows = fetch_parks(key, resolve)
                    rows = standard_park_rows() + rows
                else:
                    label, rows = fetch_academies(key, resolve)
            with psycopg.connect(connect_timeout=8) as db:
                if not dry_run:
                    _lock(db)
                current = _row_count(db, ALL_CATALOGS[source][0])
                if not rows or len(rows) < 0.70 * current:
                    print(f"Facilities {source}: received {len(rows):,} rows, stored {current:,}", flush=True)
                    raise ValueError("incomplete catalog")
                if dry_run:
                    report.append(f"{source} {len(rows):,} (stored {current:,})")
                    continue
                _replace_catalog(db, source, rows, f"{label} · 조회 {today.isoformat()}", month)
            changed = True
            report.append(f"{source} {len(rows):,}")
        except Exception as exc:
            print(f"Facilities {source}: previous data retained ({type(exc).__name__})", flush=True)
            report.append(f"{source} failed")
            failed.append(source)
    print(f"Facilities {month}{' dry-run' if dry_run else ''}: {' / '.join(report)}", flush=True)
    if changed:
        try:
            with psycopg.connect(connect_timeout=8) as db:
                sync_complex_facilities(db)
        except Exception as exc:
            print(f"Facilities sync failed ({type(exc).__name__})", flush=True)
            failed.append("sync")
    return failed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    refresh_command = commands.add_parser("refresh", help="fetch the public catalogs and recompute")
    refresh_command.add_argument("--dry-run", action="store_true", help="fetch and count only; nothing is written")
    commands.add_parser("sync", help="recompute complex_facilities from the stored catalogs")
    args = parser.parse_args(argv)
    dry = args.command == "refresh" and args.dry_run
    try:
        if not dry:
            from refresh import ensure_schema  # refresh imports this module.

            ensure_schema()
            with psycopg.connect(connect_timeout=8) as db:
                ensure_facilities(db)
        if args.command == "sync":
            with psycopg.connect(connect_timeout=8) as db:
                sync_complex_facilities(db)
            return 0
        return 1 if refresh_sources(datetime.now(KST).date(), dry_run=dry) else 0
    except Exception as exc:
        print(f"Facilities {args.command} failed ({type(exc).__name__}).", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
