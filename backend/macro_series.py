"""Collect national (ECOS) and district/metro (KOSIS) long-horizon macro/supply indicators (plan-long-horizon §2-2).

  python macro_series.py refresh [--end-month YYYY-MM] [--csv-only]
  python macro_series.py load [--path macro_extra.csv]
  python macro_series.py probe --table TABLE_ID --end-month YYYY-MM

Stores normalized rows (district, month, metric, value, available_at) in backend/macro_extra.csv
and PostgreSQL table district_monthly_indicators. Never prints API keys or request URLs on error.
"""
import argparse
import calendar
import csv
from datetime import date
import json
import math
import os
import re
import time
from urllib.error import HTTPError, URLError
from pathlib import Path
import urllib.parse
import urllib.request
from xml.etree import ElementTree

import psycopg

from districts import DISTRICTS
from fetch_macro import (
    KOSIS_APT_OBJ_L1,
    KOSIS_CHAIN_MONTH,
    KOSIS_ORG_ID,
    KOSIS_PARAM_URL,
    KOSIS_START_MONTH,
    KOSIS_SEOUL_CODES,
    parse_kosis_district_indexes,
    chain_kosis_indexes,
    next_month,
)

ROOT = Path(__file__).resolve().parent
DEFAULT_CSV = ROOT / "macro_extra.csv"
NATIONAL = "KR"
SEOUL = "SEOUL"
METRO = "METRO"

TABLE_SQL = """CREATE TABLE IF NOT EXISTS district_monthly_indicators (
    district text NOT NULL,
    month text NOT NULL,
    metric text NOT NULL,
    value double precision NOT NULL,
    available_at date NOT NULL,
    PRIMARY KEY (district, month, metric)
)"""

# ECOS monthly series: (metric, stat_code, item_code, lag_months, release_day)
# Government bond yields come from the monthly table (817Y002 is daily only), M2 from the current table
# (101Y003 ends in 2004-09), and housing_csi is 주택가격전망CSI of all households (published from 2013-01).
ECOS_SERIES = (
    ("cpi", "901Y009", "0", 1, 5),
    ("ktb3y", "721Y001", "5020000", 1, 1),
    ("ktb10y", "721Y001", "5050000", 1, 1),
    ("m2", "161Y005", "BBHS00", 2, 20),
    ("housing_csi", "511Y002", "FMFB/99988", 1, 1),
)
ECOS_SERIES_URL = (
    "https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/1000/"
    "{stat_code}/M/{start}/{end}/{item_code}"
)

# KOSIS jeonse index tables (chaining identical to sale index in fetch_macro.py)
KOSIS_JEONSE_LEGACY_TBL = "DT_40803_N0002"
KOSIS_JEONSE_CURRENT_TBL = "DT_30404_C013"

# KOSIS housing supply & households tables
KOSIS_JEONSE_ITEM = "sales"

KOSIS_LIMIT_WAIT = 60       # Code 40: more than 200 calls within a minute.
KOSIS_LIMIT_RETRIES = 3

# Supply statistics become usable on their actual release date (plan 2구간 D1): the MOLIT press release of the
# reference month, listed per metric and month in supply_release_dates.csv. A month the table does not list (a month
# released after the table was made, or one no release was found for) is assumed released on the 1st of the third
# month after it, which is later than any release seen (the latest found was the 5th of the second month).
SUPPLY_RELEASE_FILE = ROOT / "supply_release_dates.csv"
SUPPLY_FALLBACK_LAG_MONTHS = 3
KOSIS_SUPPLY_TABLES = (
    ("permits", "116", "DT_MLTM_1946", "2007-01"),
    ("starts", "116", "DT_MLTM_5386", "2011-01"),
    ("completions", "116", "DT_MLTM_5372", "2010-01"),
    ("unsold", "116", "DT_MLTM_2082", "2006-01"),
    ("unsold_completed", "116", "DT_MLTM_5328", "2007-01"),
)
# DT_MLTM_1946 is published as 월별 누계 (year-to-date); the other supply tables are monthly or stocks.
KOSIS_CUMULATIVE = ("permits",)
# Item, region level, and classification selectors in the API's order.
# Each region selector lists Seoul, Incheon, and Gyeonggi in that order.
KOSIS_SUPPLY_SELECTIONS = {
    "DT_MLTM_1946": ("13103871089T1", 3, (
        "13102871089A.0001", "13102871089B.0001", "13102871089C.0002+13102871089C.0003+13102871089C.0004",
    )),
    "DT_MLTM_5386": ("13103766971T1", 3, (
        "13102766971A.0001", "13102766971B.0001", "13102766971C.0002+13102766971C.0003+13102766971C.0004",
    )),
    "DT_MLTM_5372": ("13103766972T1", 3, (
        "13102766972A.0001", "13102766972B.0001", "13102766972C.0002+13102766972C.0003+13102766972C.0004",
    )),
    "DT_MLTM_2082": ("13103871087T1", 1, (
        "13102871087A.0002+13102871087A.0005+13102871087A.0009", "13102871087B.0001",
    )),
    # The monthly response uses this city/county total for each metro province.
    "DT_MLTM_5328": ("13103871088T1", 1, (
        "13102871088A.0002+13102871088A.0006+13102871088A.0010", "13102871088B.0002",
        "13102871088C.0001", "13102871088D.0001",
    )),
}
KOSIS_HOUSEHOLDS_ORG = "101"
KOSIS_HOUSEHOLDS_TBL = "DT_1B040B3"
KOSIS_HOUSEHOLDS_ITEM = "T1"
KOSIS_HOUSEHOLDS_SEOUL = "11"
KOSIS_HOUSEHOLDS_REGIONS = "+".join((KOSIS_HOUSEHOLDS_SEOUL, *sorted(DISTRICTS)))


def read_supply_releases(path=None):
    """{(metric, YYYY-MM): release date} from the supply release table (rows marked estimated included)."""
    path = Path(path or SUPPLY_RELEASE_FILE)
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as source:
        return {(row["metric"], row["month"]): date.fromisoformat(row["released_on"]) for row in csv.DictReader(source)}


SUPPLY_RELEASES = read_supply_releases()


def supply_release_date(metric, ym, releases=None):
    """The day the supply value of ``metric`` for reference month YYYY-MM was released: the table's date, else
    the 1st of the month SUPPLY_FALLBACK_LAG_MONTHS later."""
    found = (SUPPLY_RELEASES if releases is None else releases).get((metric, ym))
    return found or release_date(ym, SUPPLY_FALLBACK_LAG_MONTHS, 1)


def supply_window_end(metric, on, releases=None):
    """The latest reference month of ``metric`` released by date ``on`` under the release table: the end of a
    rolling total at an anchor whose first day is ``on``. Months after it are not yet known; a released month that
    was not collected makes the total missing (it is not replaced by an older one)."""
    month = f"{on.year:04d}-{on.month:02d}"
    for _ in range(SUPPLY_FALLBACK_LAG_MONTHS + 12):
        month = month_offset(month, -1)
        if supply_release_date(metric, month, releases) <= on:
            return month
    raise ValueError(f"No {metric} month is released by {on}")


def release_date(ym, lag_months, day):
    """Conservative release date for reference month YYYY-MM."""
    year, month = map(int, ym.split("-"))
    for _ in range(lag_months):
        nxt = next_month(year, month, 1)
        year, month = nxt.year, nxt.month
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day, last))


def _fetch_payload(url, label):
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Jipfit/1.0"})
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read()
            status = response.status
            content_type = response.headers.get_content_type()
            redirected = response.geturl() != request.full_url
    except HTTPError as exc:
        raise ValueError(f"{label}: HTTP {exc.code}") from None
    except URLError as exc:
        reason = type(exc.reason).__name__
        errno = getattr(exc.reason, "errno", None)
        raise ValueError(f"{label} request failed ({reason}, errno={errno})") from None
    except (OSError, ValueError) as exc:
        raise ValueError(f"{label} request failed ({type(exc).__name__})") from None

    return body, status, content_type, redirected


def _fetch_json(url, label):
    body, status, content_type, redirected = _fetch_payload(url, label)
    try:
        return json.loads(body)
    except (json.JSONDecodeError, UnicodeError) as exc:
        prefix = body.removeprefix(b"\xef\xbb\xbf").lstrip().lower()
        shape = "unrecognized"
        if not prefix:
            shape = "empty"
        elif prefix.startswith((b"<!doctype html", b"<html")) or content_type == "text/html":
            shape = "HTML"
        elif prefix.startswith(b"<"):
            shape = "XML/markup"
        elif prefix.startswith((b"{", b"[")):
            shape = "malformed JSON"
        media_type = content_type if content_type in (
            "application/json", "application/xml", "text/xml", "text/html", "text/plain",
        ) else "other"
        if isinstance(exc, json.JSONDecodeError):
            position = f"line={exc.lineno}, column={exc.colno}, char={exc.pos}"
        else:
            position = f"invalid text encoding at byte {exc.start}"
        raise ValueError(
            f"{label}: expected JSON, received {shape} "
            f"(HTTP {status}, type={media_type}, bytes={len(body)}, redirected={redirected}, {position})"
        ) from None


def _fetch_kosis_metadata_xml(url, label):
    body, status, _, _ = _fetch_payload(url, label)
    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError as exc:
        line, column = exc.position
        raise ValueError(f"{label}: invalid XML (HTTP {status}, bytes={len(body)}, line={line}, column={column})") from None

    names = {"objid": "OBJ_ID", "objnm": "OBJ_NM", "itmid": "ITM_ID", "itmnm": "ITM_NM",
             "upitmid": "UP_ITM_ID", "unitnm": "UNIT_NM"}
    rows = []
    for node in root.iter():
        fields = {}
        for child in node:
            tag = child.tag.rsplit("}", 1)[-1].replace("_", "").lower()
            if tag in names:
                fields[names[tag]] = child.text or ""
            elif tag == "err" and (child.text or "").strip().isdigit():
                raise ValueError(f"{label}: API error (code {child.text.strip()})")
        if "ITM_ID" in fields or "OBJ_ID" in fields:
            rows.append(fields)
    if not rows:
        raise ValueError(f"{label}: XML contains no classification or item rows (HTTP {status}, bytes={len(body)})")
    return rows


def fetch_ecos_series(key, stat_code, item_code, start_month, end_month):
    """Return {YYYY-MM: float} for one ECOS monthly series."""
    url = ECOS_SERIES_URL.format(
        key=urllib.parse.quote(key, safe=""),
        stat_code=stat_code,
        item_code=item_code,
        start=start_month.replace("-", ""),
        end=end_month.replace("-", ""),
    )
    document = _fetch_json(url, f"ECOS {stat_code}")
    found = document.get("StatisticSearch")
    if not found:
        code = document.get("RESULT", {}).get("CODE", "unknown")
        raise ValueError(f"ECOS {stat_code} returned no data (code {code})")
    out = {}
    for row in found.get("row") or []:
        raw = row.get("DATA_VALUE")
        if raw in (None, ""):
            continue
        value = float(raw)
        if not math.isfinite(value):
            continue
        t = str(row["TIME"])
        out[f"{t[:4]}-{t[4:6]}"] = value
    return out


class KosisCellLimit(ValueError):
    """KOSIS code 31: the selected data exceeds the request's cell limit."""


def month_offset(month, offset):
    year, number = map(int, month.split("-"))
    year, number = divmod(year * 12 + number - 1 + offset, 12)
    return f"{year:04d}-{number + 1:02d}"


def _kosis_fetch_raw(key, org_id, tbl_id, start_ym, end_ym, *, item="ALL",
                     obj_l1="ALL", obj_l2="ALL", obj_l3=None, obj_l4=None):
    levels = (obj_l1, obj_l2, obj_l3, obj_l4)
    params = urllib.parse.urlencode({
        "method": "getList",
        "apiKey": key,
        "itmId": item,
        **{f"objL{level}": selection for level, selection in enumerate(levels, 1) if selection is not None},
        "format": "json",
        "jsonVD": "Y",
        "prdSe": "M",
        "startPrdDe": start_ym.replace("-", ""),
        "endPrdDe": end_ym.replace("-", ""),
        "orgId": org_id,
        "tblId": tbl_id,
    })
    label = f"KOSIS {org_id}/{tbl_id} {start_ym}..{end_ym}"
    for attempt in range(KOSIS_LIMIT_RETRIES + 1):
        document = _fetch_json(f"{KOSIS_PARAM_URL}?{params}", label)
        limited = isinstance(document, dict) and str(document.get("err") or "") == "40"
        if not limited or attempt == KOSIS_LIMIT_RETRIES:
            break
        print(f"{label}: calls per minute exceeded, waiting {KOSIS_LIMIT_WAIT} seconds", flush=True)
        time.sleep(KOSIS_LIMIT_WAIT)
    if isinstance(document, dict):
        code = str(document.get("err") or "")
        if code == "30":  # No data for this window; the full series must still contain observations.
            return []
        if code == "31":
            raise KosisCellLimit(f"{label}: cell limit (code 31)")
        raise ValueError(f"{label}: API error (code {code if code.isdecimal() else 'unknown'})")
    if not isinstance(document, list):
        raise ValueError(f"{label}: unexpected payload")
    for row in document:
        period = str(row.get("PRD_DE", "")) if isinstance(row, dict) else ""
        if not re.fullmatch(r"\d{4}(0[1-9]|1[0-2])", period) or not (
            start_ym <= f"{period[:4]}-{period[4:]}" <= end_ym
        ) or row.get("PRD_SE", "M") != "M" or "DT" not in row:
            raise ValueError(f"{label}: invalid monthly observation schema")
    return document


def _kosis_windows(key, org, table, start, end, *, months_per_request=3, **selectors):
    def fetch(first, last, count):
        try:
            yield from _kosis_fetch_raw(key, org, table, first, last, **selectors)
        except KosisCellLimit:
            if count <= 1:
                raise
            half = count // 2
            boundary = month_offset(first, half)
            yield from fetch(first, month_offset(boundary, -1), half)
            yield from fetch(boundary, last, count - half)

    while start <= end:
        last = min(end, month_offset(start, months_per_request - 1))
        year, month = map(int, start.split("-"))
        last_year, last_month = map(int, last.split("-"))
        yield from fetch(start, last, (last_year - year) * 12 + last_month - month + 1)
        start = month_offset(last, 1)


def fetch_kosis_jeonse_indexes(key, end_month):
    """Return district series chained at the shared legacy/current reference month."""
    def fetch(table, first, last):
        label = f"KOSIS {KOSIS_ORG_ID}/{table} {first}..{last}"
        records = _kosis_windows(
            key, KOSIS_ORG_ID, table, first, last, months_per_request=24,
            item=KOSIS_JEONSE_ITEM, obj_l1=KOSIS_APT_OBJ_L1, obj_l2="+".join(KOSIS_SEOUL_CODES),
        )
        try:
            return parse_kosis_district_indexes(table, records)
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"{label}: {exc}") from None

    legacy = fetch(KOSIS_JEONSE_LEGACY_TBL, KOSIS_START_MONTH, KOSIS_CHAIN_MONTH)
    current = fetch(KOSIS_JEONSE_CURRENT_TBL, KOSIS_CHAIN_MONTH, end_month)
    try:
        return chain_kosis_indexes(legacy, current)
    except ValueError as exc:
        raise ValueError(f"KOSIS {KOSIS_JEONSE_LEGACY_TBL}/{KOSIS_JEONSE_CURRENT_TBL} "
                         f"{KOSIS_START_MONTH}..{end_month}: {exc}") from None


def supply_selectors(table):
    item, _, dimensions = KOSIS_SUPPLY_SELECTIONS[table]
    return {"item": item, **{f"obj_l{level}": selection for level, selection in enumerate(dimensions, 1)}}


def extract_metro_supply(records, table=None):
    """Aggregate SEOUL and METRO (서울+경기+인천) monthly totals from KOSIS housing supply rows."""
    components = {}
    regions = {"서울": SEOUL, "서울특별시": SEOUL, "경기": "경기", "경기도": "경기",
               "인천": "인천", "인천광역시": "인천"}
    expected = KOSIS_SUPPLY_SELECTIONS.get(table)
    if expected:
        item, region_level, dimensions = expected
        selectors = tuple(set(selection.split("+")) for selection in dimensions)
        region_codes = dict(zip(dimensions[region_level - 1].split("+"), (SEOUL, "인천", "경기"), strict=True))
    for row in records:
        if expected:
            if row.get("ITM_ID") != item or any(
                row.get(f"C{level}") not in selection for level, selection in enumerate(selectors, 1)
            ):
                raise ValueError("unexpected supply item or classification")
            code = region_codes[row[f"C{region_level}"]]
        else:
            region = str(row.get("C1_NM") or row.get("C2_NM") or "").strip()
            sub = str(row.get("C2_NM") or "").strip()
            if sub and sub not in ("계", "합계", "총계", "전체", region):
                continue
            code = regions.get(region)
        raw = row.get("DT")
        if raw in (None, "", "-"):
            continue
        try:
            val = float(raw)
        except ValueError:
            continue
        if not math.isfinite(val):
            continue
        prd = str(row.get("PRD_DE") or "")
        if len(prd) < 6:
            continue
        ym = f"{prd[:4]}-{prd[4:6]}"
        if code:
            parts = components.setdefault(ym, {})
            if code in parts:
                raise ValueError(f"duplicate supply region/month: {code} {ym}")
            parts[code] = val
    seoul = {ym: parts[SEOUL] for ym, parts in components.items() if SEOUL in parts}
    metro = {ym: sum(parts.values()) for ym, parts in components.items() if len(parts) == 3}
    return seoul, metro


def monthly_from_cumulative(series):
    """Monthly values of a year-to-date series. A month whose predecessor in the same year is missing is left
    out. A downward revision of the total stays as a negative month, so sums still match the published totals."""
    out = {}
    for ym, value in series.items():
        if ym.endswith("-01"):
            out[ym] = value
        elif month_offset(ym, -1) in series:
            out[ym] = value - series[month_offset(ym, -1)]
    return out


def extract_seoul_households(records):
    """Extract {district_code: {YYYY-MM: float}} and SEOUL total from KOSIS resident households rows."""
    by_district = {}
    for row in records:
        region = str(row.get("C1") or "").strip()
        code = SEOUL if region == KOSIS_HOUSEHOLDS_SEOUL else region
        if (code != SEOUL and code not in DISTRICTS) or row.get("ITM_ID") != KOSIS_HOUSEHOLDS_ITEM:
            continue
        raw = row.get("DT")
        if raw in (None, "", "-"):
            continue
        try:
            val = float(raw)
        except ValueError:
            continue
        if not math.isfinite(val) or val <= 0:
            continue
        prd = str(row.get("PRD_DE") or "")
        if len(prd) < 6:
            continue
        ym = f"{prd[:4]}-{prd[4:6]}"
        series = by_district.setdefault(code, {})
        if ym in series:
            raise ValueError(f"duplicate household region/month: {code} {ym}")
        series[ym] = val
    return by_district


def collect_all(ecos_key, kosis_key, end_month="2026-10"):
    """Return a complete collection or raise before publishing any rows."""
    if not ecos_key or not kosis_key:
        raise ValueError("ECOS_API_KEY and KOSIS_API_KEY are required")
    rows = []

    def add(series, district, metric, lag, day):
        rows.extend((district, ym, metric, val, release_date(ym, lag, day))
                    for ym, val in sorted(series.items()))

    for metric, stat_code, item_code, lag, day in ECOS_SERIES:
        start = "2004-01"
        label = f"ECOS {stat_code}/{item_code} ({metric}) {start}..{end_month}"
        try:
            series = fetch_ecos_series(ecos_key, stat_code, item_code, start, end_month)
        except (ValueError, KeyError, TypeError) as exc:
            # Error details are built locally by the fetcher. Never forward parser input values.
            reason = str(exc) if str(exc).startswith(f"ECOS {stat_code} ") else "invalid observation schema"
            raise ValueError(f"{label}: {reason}") from None
        if not series:
            raise ValueError(f"{label}: zero valid observations")
        add(series, NATIONAL, metric, lag, day)

    for code, series in fetch_kosis_jeonse_indexes(kosis_key, end_month).items():
        add(series, code, "jeonse_index", 1, 31)

    for metric, org, table, start in KOSIS_SUPPLY_TABLES:
        label = f"KOSIS {org}/{table} ({metric}) {start}..{end_month}"
        try:
            recs = _kosis_windows(kosis_key, org, table, start, end_month, **supply_selectors(table))
            seoul, metro = extract_metro_supply(recs, table)
        except ValueError as exc:
            raise ValueError(f"{label}: {exc}") from None
        if metric in KOSIS_CUMULATIVE:
            seoul, metro = monthly_from_cumulative(seoul), monthly_from_cumulative(metro)
        if not seoul or not metro:
            raise ValueError(f"{label}: zero valid observations for {'SEOUL' if not seoul else 'METRO'}")
        for district, series in ((SEOUL, seoul), (METRO, metro)):
            rows.extend((district, ym, metric, val, supply_release_date(metric, ym))
                        for ym, val in sorted(series.items()))

    start = "2008-01"
    org, table = KOSIS_HOUSEHOLDS_ORG, KOSIS_HOUSEHOLDS_TBL
    label = f"KOSIS {org}/{table} (households) {start}..{end_month}"
    try:
        households = extract_seoul_households(_kosis_windows(
            kosis_key, org, table, start, end_month, item=KOSIS_HOUSEHOLDS_ITEM,
            obj_l1=KOSIS_HOUSEHOLDS_REGIONS, obj_l2=None,
        ))
    except ValueError as exc:
        raise ValueError(f"{label}: {exc}") from None
    missing = {SEOUL, *DISTRICTS} - households.keys()
    if missing:
        raise ValueError(f"{label}: zero valid observations for {', '.join(sorted(missing))}")
    for district, series in households.items():
        add(series, district, "households", 1, 15)
    return rows


def write_csv(path, rows):
    path = Path(path)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["district", "month", "metric", "value", "available_at"])
        for district, ym, metric, val, avail in sorted(rows):
            avail_str = avail.isoformat() if isinstance(avail, date) else str(avail)
            writer.writerow([district, ym, metric, val, avail_str])
    tmp.replace(path)
    return len(rows)


def read_csv(path=DEFAULT_CSV):
    rows = []
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            rows.append((
                row["district"],
                row["month"],
                row["metric"],
                float(row["value"]),
                date.fromisoformat(row["available_at"]),
            ))
    return rows


def read_indicators(db):
    """The indicator table, or None when the table is absent."""
    if db is None or not db.execute("SELECT to_regclass('district_monthly_indicators')").fetchone()[0]:
        return None
    return db.execute(
        "SELECT district, month, metric, value, available_at FROM district_monthly_indicators"
    ).fetchall()


def load_to_db(db, rows):
    with db.transaction():
        db.execute(TABLE_SQL)
        if rows:
            with db.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO district_monthly_indicators(district, month, metric, value, available_at)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (district, month, metric) DO UPDATE
                    SET value = EXCLUDED.value, available_at = EXCLUDED.available_at
                    """,
                    rows,
                )
    return len(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("refresh", "load", "probe"))
    parser.add_argument("--table")
    parser.add_argument("--item")
    parser.add_argument("--metadata", action="store_true", help="Probe KOSIS classification and item metadata")
    parser.add_argument("--metadata-format", choices=("json", "xml"), help="Response format for --metadata")
    parser.add_argument("--obj-l1")
    parser.add_argument("--obj-l2", help="Second classification selector; pass OMIT to omit it")
    parser.add_argument("--obj-l3")
    parser.add_argument("--obj-l4")
    parser.add_argument("--end-month", default="2026-10")
    parser.add_argument("--path", default=str(DEFAULT_CSV))
    parser.add_argument("--csv-only", action="store_true")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", args.end_month):
        parser.error("--end-month must be YYYY-MM")
    if args.metadata_format and (args.command != "probe" or not args.metadata):
        parser.error("--metadata-format requires probe --metadata")
    if args.command == "probe":
        jeonse = {KOSIS_JEONSE_LEGACY_TBL, KOSIS_JEONSE_CURRENT_TBL}
        tables = {table: KOSIS_ORG_ID for table in jeonse}
        tables.update({table: org for _, org, table, _ in KOSIS_SUPPLY_TABLES})
        tables[KOSIS_HOUSEHOLDS_TBL] = KOSIS_HOUSEHOLDS_ORG
        key = os.environ.get("KOSIS_API_KEY")
        if args.table not in tables or not key:
            parser.error("probe requires KOSIS_API_KEY and a supported --table")
        if args.metadata:
            response_format = args.metadata_format or "json"
            params = urllib.parse.urlencode({
                "method": "getMeta", "type": "ITM", "apiKey": key, "orgId": tables[args.table],
                "tblId": args.table, "format": response_format,
                **({"content": "json"} if response_format == "json" else {}),
            })
            fetch_metadata = _fetch_kosis_metadata_xml if response_format == "xml" else _fetch_json
            try:
                metadata = fetch_metadata(f"https://kosis.kr/openapi/statisticsData.do?{params}",
                                          f"KOSIS {args.table} metadata")
            except ValueError as exc:
                raise SystemExit(str(exc)) from None
            if not isinstance(metadata, list) or not metadata:
                status = str(metadata.get("err", "")) if isinstance(metadata, dict) else ""
                raise SystemExit(f"KOSIS {args.table} metadata unavailable (code {status if status.isdecimal() else 'unknown'})")
            fields = ("OBJ_ID", "OBJ_NM", "ITM_ID", "ITM_NM", "UP_ITM_ID", "UNIT_NM")
            print(f"{args.table} metadata: {len(metadata)} rows")
            seen = set()
            for row in metadata:
                if not isinstance(row, dict):
                    continue
                values = {field: row[field] for field in fields if field in row}
                item = str(values.get("ITM_NM", ""))
                if values.get("UP_ITM_ID") and item not in DISTRICTS.values() and not re.search(
                    r"서울|인천|경기|(?:^계$)|합계|총계|세대수|착공|준공|인허가|미분양", item
                ):
                    continue
                rendered = json.dumps(values, ensure_ascii=False)
                if rendered not in seen:
                    print(rendered.replace(key, "[redacted]"))
                    seen.add(rendered)
            return 0
        if args.table in jeonse:
            options = {"item": KOSIS_JEONSE_ITEM, "obj_l1": KOSIS_APT_OBJ_L1,
                       "obj_l2": "+".join(KOSIS_SEOUL_CODES)}
        elif args.table == KOSIS_HOUSEHOLDS_TBL:
            options = {"item": KOSIS_HOUSEHOLDS_ITEM, "obj_l1": KOSIS_HOUSEHOLDS_REGIONS, "obj_l2": None}
        else:
            options = supply_selectors(args.table)
        for name in ("item", "obj_l1", "obj_l2", "obj_l3", "obj_l4"):
            value = getattr(args, name)
            if value is not None:
                options[name] = None if name.startswith("obj_l") and value == "OMIT" else value
        try:
            records = _kosis_fetch_raw(
                key, tables[args.table], args.table, args.end_month, args.end_month, **options,
            )
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
        fields = ("ITM_ID", "ITM_NM", "UNIT_NM", "C1", "C1_NM", "C2", "C2_NM", "C3", "C3_NM", "C4", "C4_NM",
                  "PRD_SE", "PRD_DE", "DT")
        finite = sum(bool(re.fullmatch(r"-?\d+(?:\.\d+)?", str(row["DT"]))) for row in records)
        print(f"{args.table} {args.end_month}: {len(records)} rows, {finite} numeric observations")
        print("fields: " + ", ".join(sorted({field for row in records for field in row})))
        regional = [row for row in records if any(
            re.search("서울|경기|인천|" + "|".join(DISTRICTS.values()), str(row.get(f"C{level}_NM", "")))
            for level in range(1, 4)
        )]
        # Show provincial totals first so a large city does not hide the other metro components.
        sample = regional or records
        sample = sorted(sample, key=lambda row: row.get("C2_NM") not in ("계", "합계", "총계"))
        for row in sample[:30]:
            print(json.dumps({field: row[field] for field in fields if field in row}, ensure_ascii=False))
        return 0
    if args.command == "refresh":
        try:
            rows = collect_all(os.environ.get("ECOS_API_KEY"), os.environ.get("KOSIS_API_KEY"), args.end_month)
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
        write_csv(args.path, rows)
        print(f"macro_series: wrote {len(rows):,} rows to {args.path}", flush=True)
        if not args.csv_only and rows:
            with psycopg.connect(connect_timeout=8) as db:
                load_to_db(db, rows)
            print(f"macro_series: loaded {len(rows):,} rows to district_monthly_indicators", flush=True)
        return 0
    rows = read_csv(args.path)
    with psycopg.connect(connect_timeout=8) as db:
        count = load_to_db(db, rows)
    print(f"macro_series: loaded {count:,} rows from {args.path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
