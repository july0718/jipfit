"""Fetch official BOK ECOS (policy rate + mortgage rate) and KOSIS (Seoul 25-district apartment index).

  python fetch_macro.py [--refresh] [--district 11215] [--end-month YYYY-MM] [--write-audit-indexes]
  python fetch_macro.py --source ecos [--end-month YYYY-MM]

Requires ECOS_API_KEY and KOSIS_API_KEY (for the default official source) or ECOS_API_KEY (for --source ecos).
Request URLs carry API keys, so error messages only report exception types and status codes.
"""
from datetime import date
from pathlib import Path
import argparse
import calendar
import csv
import json
import math
import os
import sys
import urllib.parse
import urllib.request

from districts import DISTRICTS, GWANGJIN

ROOT = Path.cwd()
RETRIEVED_ON = date.today().isoformat()

# ECOS 722Y001 "한국은행 기준금리 및 여수신금리", item 0101000 "한국은행 기준금리", daily (D).
ECOS_POLICY_URL = (
    "https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/{start_row}/{end_row}/"
    "722Y001/D/{start}/{end}/0101000"
)
ECOS_POLICY_ITEM = "0101000"
ECOS_POLICY_START = "19990501"
ECOS_POLICY_PAGE = 10000

# ECOS 121Y006 "예금은행 대출금리(신규취급액 기준)", item BECBLA0302 "주택담보대출": monthly weighted average.
ECOS_URL = "https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/{limit}/121Y006/M/{start}/{end}/{item}"
ECOS_ITEM = "BECBLA0302"
ECOS_ITEM_NAME = "주택담보대출"
ECOS_FIRST_MONTH = "2006-01"
ECOS_ROWS = 1000
MORTGAGE_COLUMNS = ("mortgage_rate", "mortgage_rate_available_at")

# KOSIS (orgId=408, 한국부동산원 전국주택가격동향조사):
# - DT_40803_N0001: 2003-11 ~ 2025-03 (base 2021-06 = 100)
# - DT_30404_C012:  2021-06 ~ latest  (base 2026-06 = 100)
# Chained at 2021-06 so the entire 2003-11 ~ latest series uses the current KOSIS API precision.
KOSIS_PARAM_URL = "https://kosis.kr/openapi/Param/statisticsParameterData.do"
KOSIS_ORG_ID = "408"
KOSIS_SALE_LEGACY_TBL = "DT_40803_N0001"
KOSIS_SALE_CURRENT_TBL = "DT_30404_C012"
KOSIS_APT_OBJ_L1 = "01"
KOSIS_CHAIN_MONTH = "2021-06"
KOSIS_START_MONTH = "2003-11"

KOSIS_SEOUL_CODES = {
    "a7010101": "11110",  # 종로구
    "a7010102": "11140",  # 중구
    "a7010103": "11170",  # 용산구
    "a7010201": "11200",  # 성동구
    "a7010202": "11215",  # 광진구
    "a7010203": "11230",  # 동대문구
    "a7010204": "11260",  # 중랑구
    "a7010205": "11290",  # 성북구
    "a7010206": "11305",  # 강북구
    "a7010207": "11320",  # 도봉구
    "a7010208": "11350",  # 노원구
    "a7010301": "11380",  # 은평구
    "a7010302": "11410",  # 서대문구
    "a7010303": "11440",  # 마포구
    "a7020101": "11470",  # 양천구
    "a7020102": "11500",  # 강서구
    "a7020103": "11530",  # 구로구
    "a7020104": "11545",  # 금천구
    "a7020105": "11560",  # 영등포구
    "a7020106": "11590",  # 동작구
    "a7020107": "11620",  # 관악구
    "a7020201": "11650",  # 서초구
    "a7020202": "11680",  # 강남구
    "a7020203": "11710",  # 송파구
    "a7020204": "11740",  # 강동구
}


def month_range(start, end):
    year, month = start
    while (year, month) <= end:
        yield year, month
        month += 1
        if month == 13:
            month = 1
            year += 1


def next_month(year, month, day=1):
    year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return date(year, month, day)


def _month_end_yyyymmdd(end_month):
    year, month = map(int, end_month.split("-"))
    last_day = calendar.monthrange(year, month)[1]
    return f"{year:04d}{month:02d}{last_day:02d}"


def _fetch_json(url, label):
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Jipfit/1.0"})
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read())
    except Exception as exc:
        raise ValueError(f"{label} request failed ({type(exc).__name__})") from None


def ecos_policy_rate_events(key, end_month):
    """Return sorted [(effective_date, rate), ...] from ECOS 722Y001 daily base rate series."""
    end_ymd = _month_end_yyyymmdd(end_month)
    encoded_key = urllib.parse.quote(key, safe="")
    all_rows = []
    start_row = 1
    total = None
    while True:
        end_row = start_row + ECOS_POLICY_PAGE - 1
        url = ECOS_POLICY_URL.format(
            key=encoded_key,
            start_row=start_row,
            end_row=end_row,
            start=ECOS_POLICY_START,
            end=end_ymd,
        )
        document = _fetch_json(url, "ECOS policy rate")
        found = document.get("StatisticSearch")
        if not found:
            code = document.get("RESULT", {}).get("CODE", "unknown")
            raise ValueError(f"ECOS policy rate returned no data (code {code})")
        if total is None:
            total = int(found["list_total_count"])
        rows = found.get("row") or []
        all_rows.extend(rows)
        if not rows or len(all_rows) >= total:
            break
        start_row += len(rows)
        if start_row > 100000:
            raise ValueError("ECOS policy rate pagination stalled")
    if len(all_rows) != total:
        raise ValueError(f"ECOS policy rate returned {len(all_rows)} of {total} rows")

    daily = []
    for row in all_rows:
        if row.get("ITEM_CODE1") != ECOS_POLICY_ITEM:
            raise ValueError(f"ECOS policy rate returned unexpected item: {row.get('ITEM_CODE1')}")
        raw_val = row.get("DATA_VALUE")
        if raw_val in (None, ""):
            continue
        value = float(raw_val)
        if not math.isfinite(value) or not 0 <= value < 100:
            raise ValueError(f"ECOS returned an implausible policy rate for {row.get('TIME')}")
        t = str(row["TIME"])
        day = date(int(t[:4]), int(t[4:6]), int(t[6:8]))
        daily.append((day, value))
    daily.sort(key=lambda item: item[0])

    events = []
    last_rate = None
    for day, rate in daily:
        if last_rate is None or rate != last_rate:
            events.append((day, rate))
            last_rate = rate
    if len(events) < 10:
        raise ValueError("ECOS policy rate history has too few rate-change events.")
    return events


def _kosis_fetch_table(key, tbl_id, start_ym, end_ym, *, obj_l1=KOSIS_APT_OBJ_L1):
    """Fetch Seoul 25-district monthly values from a KOSIS 408 index table."""
    obj_l2 = "+".join(KOSIS_SEOUL_CODES)
    params = urllib.parse.urlencode({
        "method": "getList",
        "apiKey": key,
        "itmId": "ALL",
        "objL1": obj_l1,
        "objL2": obj_l2,
        "format": "json",
        "jsonVD": "Y",
        "prdSe": "M",
        "startPrdDe": start_ym.replace("-", ""),
        "endPrdDe": end_ym.replace("-", ""),
        "orgId": KOSIS_ORG_ID,
        "tblId": tbl_id,
    })
    document = _fetch_json(f"{KOSIS_PARAM_URL}?{params}", f"KOSIS {tbl_id}")
    if isinstance(document, dict) and document.get("err"):
        raise ValueError(f"KOSIS {tbl_id} error (code {document.get('err')})")
    if not isinstance(document, list):
        raise ValueError(f"KOSIS {tbl_id} returned unexpected payload")

    return parse_kosis_district_indexes(tbl_id, document)


def parse_kosis_district_indexes(tbl_id, document):
    by_district = {code: {} for code in DISTRICTS}
    for row in document:
        c2 = str(row.get("C2") or "")
        code = KOSIS_SEOUL_CODES.get(c2)
        if not code:
            continue
        name = str(row.get("C2_NM") or "").strip()
        expected = DISTRICTS[code]
        if name and expected not in (name, f"{name}구"):
            raise ValueError(f"KOSIS district mismatch for {c2}: got {name}, expected {expected}")
        raw_val = row.get("DT")
        if raw_val in (None, "", "-"):
            continue
        value = float(raw_val)
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"KOSIS {tbl_id} implausible value for {expected} {row.get('PRD_DE')}")
        prd = str(row["PRD_DE"])
        ym = f"{prd[:4]}-{prd[4:6]}"
        if ym in by_district[code]:
            raise ValueError(f"KOSIS {tbl_id}: duplicate district/month for {expected} {ym}")
        by_district[code][ym] = value
    return by_district


def chain_kosis_indexes(legacy_by_district, current_by_district, *, chain_month=KOSIS_CHAIN_MONTH):
    """Chain legacy index (up to chain_month) onto current index (from chain_month) per district."""
    result = {}
    for code, name in DISTRICTS.items():
        cur = dict(current_by_district.get(code) or {})
        leg = legacy_by_district.get(code) or {}
        if not cur:
            raise ValueError(f"Missing current KOSIS index series for {name}")
        if chain_month not in cur or chain_month not in leg:
            raise ValueError(f"Missing KOSIS chain month {chain_month} for {name}")
        scale = cur[chain_month] / leg[chain_month]
        combined = {}
        for ym, val in leg.items():
            if ym < chain_month:
                combined[ym] = val * scale
        combined.update(cur)
        if len(combined) < 120:
            raise ValueError(f"Insufficient {name} index history ({len(combined)} months).")
        result[code] = dict(sorted(combined.items()))
    return result


def kosis_seoul_indexes(key, end_month, *, legacy_tbl=KOSIS_SALE_LEGACY_TBL, current_tbl=KOSIS_SALE_CURRENT_TBL):
    """Fetch and chain Seoul 25-district monthly apartment indexes from 2003-11 to end_month."""
    legacy = _kosis_fetch_table(key, legacy_tbl, KOSIS_START_MONTH, KOSIS_CHAIN_MONTH)
    current = _kosis_fetch_table(key, current_tbl, KOSIS_CHAIN_MONTH, end_month)
    return chain_kosis_indexes(legacy, current)


def default_mortgage_release(month):
    """Assumed publication date when the real one is unknown: the last day of the following month."""
    year, number = map(int, month.split("-"))
    following = next_month(year, number)
    return date(
        following.year,
        following.month,
        calendar.monthrange(following.year, following.month)[1],
    ).isoformat()


def ecos_mortgage_rates(key, start, end):
    """{YYYY-MM: rate in % a year}. The request URL carries the key, so it never appears in an error."""
    url = ECOS_URL.format(
        key=urllib.parse.quote(key, safe=""),
        limit=ECOS_ROWS,
        item=ECOS_ITEM,
        start=start.replace("-", ""),
        end=end.replace("-", ""),
    )
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            document = json.loads(response.read())
    except Exception as exc:
        raise ValueError(f"ECOS request failed ({type(exc).__name__})") from None
    found = document.get("StatisticSearch")
    if not found:
        raise ValueError(f"ECOS returned no data (code {document.get('RESULT', {}).get('CODE', 'unknown')})")
    rows = found["row"]
    if int(found["list_total_count"]) != len(rows):
        raise ValueError("ECOS returned only part of the requested months")
    rates = {}
    for row in rows:
        if row.get("ITEM_CODE1") != ECOS_ITEM or ECOS_ITEM_NAME not in str(row.get("ITEM_NAME1")):
            raise ValueError(f"ECOS returned another series: {row.get('ITEM_CODE1')} {row.get('ITEM_NAME1')}")
        value = float(row["DATA_VALUE"])
        if not math.isfinite(value) or not 0 < value < 100:
            raise ValueError(f"ECOS returned an implausible rate for {row['TIME']}")
        rates[f"{row['TIME'][:4]}-{row['TIME'][4:6]}"] = value
    return rates


def read_macro_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames), list(reader)


def add_mortgage_rates(path, rates):
    """Put the rates into the file's existing reference months; a release date already recorded is kept.
    Returns (months filled, ECOS months the file has no row for)."""
    fields, rows = read_macro_rows(path)
    fields += [name for name in MORTGAGE_COLUMNS if name not in fields]
    filled = set()
    for row in rows:
        month = row["reference_month"][:7]
        if month in rates:
            row["mortgage_rate"] = rates[month]
            row["mortgage_rate_available_at"] = (
                row.get("mortgage_rate_available_at") or default_mortgage_release(month)
            )
            filled.add(month)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)
    return len(filled), sorted(set(rates) - filled)


def keep_mortgage_columns(path, rows):
    """Carry the mortgage columns of an existing file into the rewritten rows."""
    if not path.exists():
        return rows
    fields, old = read_macro_rows(path)
    if not set(MORTGAGE_COLUMNS) <= set(fields):
        return rows
    known = {row["reference_month"][:7]: {name: row[name] for name in MORTGAGE_COLUMNS} for row in old}
    blank = dict.fromkeys(MORTGAGE_COLUMNS, "")
    return [{**row, **known.get(row["reference_month"], blank)} for row in rows]


def write_seoul_audit_indexes(path, all_indexes):
    """Write wide CSV reference_month,<25 district codes> for seoul_audit_indexes.csv."""
    codes = list(DISTRICTS)
    months = sorted({ym for series in all_indexes.values() for ym in series})
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["reference_month", *codes])
        for ym in months:
            if all(ym in all_indexes[code] for code in codes):
                writer.writerow([ym, *(all_indexes[code][ym] for code in codes)])
    temporary.replace(path)
    return len(months)


def _load_or_fetch_official(ecos_key, kosis_key, end_month, *, refresh=False):
    cache_path = ROOT / "macro_api_cache.json"
    if not refresh and cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("end_month") == end_month and cached.get("districts") and cached.get("events"):
                events = [(date.fromisoformat(d), float(r)) for d, r in cached["events"]]
                return events, cached["districts"], cached.get("mortgage_rates") or {}
        except (OSError, ValueError, KeyError, TypeError):
            pass

    if not ecos_key:
        raise ValueError("Set ECOS_API_KEY to a Bank of Korea ECOS API key")
    if not kosis_key:
        raise ValueError("Set KOSIS_API_KEY to a Statistics Korea KOSIS API key")

    events = ecos_policy_rate_events(ecos_key, end_month)
    all_indexes = kosis_seoul_indexes(kosis_key, end_month)
    try:
        mortgage = ecos_mortgage_rates(ecos_key, ECOS_FIRST_MONTH, end_month)
    except ValueError as exc:
        print(f"ECOS mortgage rates unavailable ({exc}); continuing without them.", file=sys.stderr, flush=True)
        mortgage = {}
    cache_path.write_text(
        json.dumps(
            {
                "end_month": end_month,
                "events": [[d.isoformat(), r] for d, r in events],
                "districts": all_indexes,
                "mortgage_rates": mortgage,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return events, all_indexes, mortgage


def fetch_ecos(end_month):
    key = os.environ.get("ECOS_API_KEY")
    if not key:
        raise ValueError("Set ECOS_API_KEY to a Bank of Korea ECOS API key")
    path = ROOT / "macro_raw.csv"
    if not path.exists():
        raise ValueError(f"No macro_raw.csv in {ROOT}; run in the folder that holds it")
    filled, unmatched = add_mortgage_rates(path, ecos_mortgage_rates(key, ECOS_FIRST_MONTH, end_month))
    print(json.dumps({"mortgage_months": filled, "months_without_a_macro_row": unmatched}, ensure_ascii=False))


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--end-month", default="2026-10")
    parser.add_argument("--district", choices=DISTRICTS, default=GWANGJIN)
    parser.add_argument("--source", choices=("official", "ecos"), default="official")
    parser.add_argument("--write-audit-indexes", action="store_true")
    args = parser.parse_args(argv)
    ROOT.mkdir(parents=True, exist_ok=True)
    if args.source == "ecos":
        return fetch_ecos(args.end_month)

    ecos_key = os.environ.get("ECOS_API_KEY")
    kosis_key = os.environ.get("KOSIS_API_KEY")
    events, all_indexes, mortgage_rates = _load_or_fetch_official(
        ecos_key, kosis_key, args.end_month, refresh=args.refresh
    )
    indexes = {tuple(map(int, ym.split("-"))): val for ym, val in all_indexes[args.district].items()}

    with (ROOT / "policy_rate_events.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["effective_date", "policy_rate", "source"])
        writer.writerows((d.isoformat(), rate, "ECOS:722Y001/D/0101000") for d, rate in events)

    end = tuple(map(int, args.end_month.split("-")))
    first_index = min(indexes)
    last_index = max(indexes)
    rows = []
    for year, month in month_range(first_index, end):
        month_end = date(year, month, calendar.monthrange(year, month)[1])
        known_events = [(d, rate) for d, rate in events if d <= month_end]
        if not known_events:
            raise ValueError(f"No policy rate available at {month_end}.")
        effective, rate = known_events[-1]
        index = indexes.get((year, month))
        index_available = next_month(year, month, 15).isoformat() if index is not None else ""
        rows.append({
            "reference_month": f"{year:04}-{month:02}",
            "policy_rate": rate,
            "gwangjin_apt_index": index if index is not None else "",
            "policy_rate_available_at": next_month(year, month).isoformat(),
            "gwangjin_apt_index_available_at": index_available,
            "policy_rate_last_effective_at": effective.isoformat(),
        })
    macro_path = ROOT / "macro_raw.csv"
    rows = keep_mortgage_columns(macro_path, rows)
    with macro_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    if mortgage_rates:
        add_mortgage_rates(macro_path, mortgage_rates)

    if args.write_audit_indexes:
        write_seoul_audit_indexes(ROOT / "seoul_audit_indexes.csv", all_indexes)

    manifest = {
        "retrieved_on": RETRIEVED_ON,
        "scope": "Official ECOS (policy rate + mortgage rate) and KOSIS (Seoul 25-district apartment sale index).",
        "policy_rate": {
            "source": "ECOS StatisticSearch 722Y001/D/0101000",
            "method": "Month-end last effective rate extracted from daily ECOS base-rate series.",
            "events": len(events),
            "event_start": events[0][0].isoformat(),
            "event_end": events[-1][0].isoformat(),
            "availability_rule": "Month-end rate is conservatively usable from the first day of the following month.",
        },
        "gwangjin_apt_index": {
            "source": f"KOSIS orgId={KOSIS_ORG_ID} {KOSIS_SALE_LEGACY_TBL} chained to {KOSIS_SALE_CURRENT_TBL} at {KOSIS_CHAIN_MONTH}",
            "region_row": ["서울", DISTRICTS[args.district]],
            "start_month": "%04d-%02d" % first_index,
            "end_month": "%04d-%02d" % last_index,
            "observations": len(indexes),
        },
        "macro_rows": len(rows),
        "output_end_month": args.end_month,
    }
    (ROOT / "source_metadata.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "rows": len(rows),
                "index_observations": len(indexes),
                "index_start": manifest["gwangjin_apt_index"]["start_month"],
                "index_end": manifest["gwangjin_apt_index"]["end_month"],
                "mortgage_months": len(mortgage_rates),
                "latest_rows": rows[-3:],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
