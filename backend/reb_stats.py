"""R-ONE (한국부동산원) demand/rent/buyer statistics and 청약통장 accounts for the sentiment features
(plan-model-env §2-2, §6-1).

  python reb_stats.py collect [--start 2012-01] [--end YYYY-MM] [--path reb_extra.csv] [--db]
  python reb_stats.py extra --output DIR [--path reb_extra.csv]

``collect`` stores normalized rows (district, month, metric, value, available_at) in backend/reb_extra.csv, the format
of macro_series (``--db`` also upserts them into district_monthly_indicators with macro_series.load_to_db). A zone
value is spread over the zone's districts; the subscription accounts of Seoul are stored under ``SEOUL``.
``extra`` writes the district-keyed experiment table sentiment.csv + sentiment.features.json (plan §3), one row per
district and observed month, from the same ``features_frame`` the operational provider uses.

Keys: REB_API_KEY (R-ONE) and MOLIT_SERVICE_KEY (data.go.kr / odcloud) from the environment or the repository .env.
They are never printed; error texts have them masked.

Publication rule: a value observed in month M is treated as available on the last day of month M+1.

R-ONE (GET https://www.reb.or.kr/r-one/openapi/SttsApiTblData.do, Type=json, pSize=1000, DTACYCLE_CD=MM, one
call per table and month with WRTTIME_IDTFR_ID=YYYYMM; a month without data answers INFO-200 and is skipped):
  A_2024_00076 / A_2024_00077  매매·전세 수급동향 (2012-07~). Item 지수. The region is CLS_FULLNM, e.g.
      "서울>강북지역>동북권". The five zones 도심권/동북권/서북권/서남권/동남권 must all be present in a month.
  A_2024_00055  월세가격지수_아파트 (2015-06~). Item 지수. CLS_FULLNM "서울>강북지역>동북권>광진구": the last part
      is the district name.
  A_2024_00609  매입자거주지별 아파트매매거래현황 (2006-01~; inspected 2026-12-01, 2,810 rows in a month, three
      pages). Different layout: the region is GRP_FULLNM ("서울", "서울>강남구"), the buyer category is CLS_NM and
      the ITM_NM is either 동(호) (number of transactions, UI 동(호)수) or 면적 (천㎡). Categories: 합계,
      관할시군구내 (buyer lives in the district), 관할시도내 (elsewhere in the same city/province), 관할시도외_서울
      (outside the province, living in Seoul: always 0 for a Seoul district) and 관할시도외_기타 (outside the
      province, not Seoul). For a Seoul district the buyers living outside Seoul are therefore 관할시도외_기타;
      ``buyers_outside_seoul`` stores 관할시도외_기타 + 관할시도외_서울 and ``buyers_total`` stores 합계, both
      counted in 동(호) (transactions, not area). Checked: 합계 = the four categories (강남구 2025-10: 260 = 117 + 100
      + 0 + 43).
Subscription accounts: https://api.odcloud.kr/api/ApplyhomeBnkbStatSvc/v1/getBnkbAcnutDpstStat filtered with
cond[SUBSCRPT_AREA_CODE::EQ]=100 (name URL-encoded; the filtered size is matchCount). A month's total is
RNK1_ACNUT_CO + RNK2_ACNUT_CO summed over every DPST_ITEM.
"""
import argparse
import calendar
from datetime import date
import json
import math
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd

from districts import DISTRICTS
import macro_series

ROOT = Path(__file__).resolve().parent
DEFAULT_CSV = ROOT / "reb_extra.csv"
SEOUL = macro_series.SEOUL

RONE_URL = "https://www.reb.or.kr/r-one/openapi/SttsApiTblData.do"
ODCLOUD_URL = "https://api.odcloud.kr/api/ApplyhomeBnkbStatSvc/v1/getBnkbAcnutDpstStat"
SEOUL_AREA_CODE = "100"
PAGE_SIZE = 1000

SALE_TABLE, JEONSE_TABLE, RENT_TABLE, BUYER_TABLE = "A_2024_00076", "A_2024_00077", "A_2024_00055", "A_2024_00609"
TABLE_START = {SALE_TABLE: "2012-07", JEONSE_TABLE: "2012-07", RENT_TABLE: "2015-06", BUYER_TABLE: "2006-01"}
SALE, JEONSE, RENT = "sale_supply_demand", "jeonse_supply_demand", "rent_index"
BUYERS_TOTAL, BUYERS_OUTSIDE, SUBSCRIPTIONS = "buyers_total", "buyers_outside_seoul", "subscription_accounts"
METRICS = (SALE, JEONSE, RENT, BUYERS_TOTAL, BUYERS_OUTSIDE, SUBSCRIPTIONS)

ZONES = {
    "도심권": ("11110", "11140", "11170"),
    "동북권": ("11200", "11215", "11230", "11260", "11290", "11305", "11320", "11350"),
    "서북권": ("11380", "11410", "11440"),
    "서남권": ("11470", "11500", "11530", "11545", "11560", "11590", "11620"),
    "동남권": ("11650", "11680", "11710", "11740"),
}
ZONE_OF = {code: zone for zone, codes in ZONES.items() for code in codes}
NAME_TO_CODE = {name: code for code, name in DISTRICTS.items()}
BUYER_TOTAL_CLASS = "합계"
BUYER_OUTSIDE_CLASSES = ("관할시도외_서울", "관할시도외_기타")
BUYER_COUNT_ITEM = "동(호)"

FEATURE_NAMES = (
    "sale_supply_demand", "sale_supply_demand_change_3m", "jeonse_supply_demand", "jeonse_supply_demand_change_3m",
    "district_rent_index_change_12m", "outsider_buy_share_6m", "subscription_accounts_yoy",
)
# name -> (unit, description); the extra-table declaration and the provider's FeatureDef share them.
FEATURE_INFO = {
    "sale_supply_demand": ("지수", "R-ONE 매매수급동향 지수(100=균형), 자치구가 속한 권역 값"),
    "sale_supply_demand_change_3m": ("pt", "매매수급동향 지수의 3개월 변화"),
    "jeonse_supply_demand": ("지수", "R-ONE 전세수급동향 지수(100=균형), 자치구가 속한 권역 값"),
    "jeonse_supply_demand_change_3m": ("pt", "전세수급동향 지수의 3개월 변화"),
    "district_rent_index_change_12m": ("log", "자치구 월세가격지수(아파트) 12개월 로그 변화율"),
    "outsider_buy_share_6m": ("비율", "자치구 아파트 매매 중 서울 이외 거주자 매입 비중(최근 6개월 거래 합)"),
    "subscription_accounts_yoy": ("%", "서울 청약통장 가입 계좌 수(1·2순위, 전 통장) 전년동월비"),
}
SOURCE = "R-ONE A_2024_00076/00077/00055/00609, 청약홈 ApplyhomeBnkbStatSvc"


def release_at(ym):
    """Observed month M -> the last day of M+1."""
    return macro_series.release_date(str(ym), 1, 31)


def mask(text, *secrets):
    text = str(text)
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]").replace(urllib.parse.quote(secret, safe=""), "[redacted]")
    return text


def load_env(path=None):
    """Keys from the environment, completed from the repository .env (not overriding the environment)."""
    path = Path(path) if path else ROOT.parent / ".env"
    found = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and re.fullmatch(r"[A-Z_]+", name.strip()):
                found[name.strip()] = value.strip().strip("\"'")
    return {**found, **{k: v for k, v in os.environ.items() if v}}


def fetch_json(url, secrets=()):
    """GET a JSON document with a few retries; errors never carry the URL or the keys."""
    last = None
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Jipfit/1.0"})
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.loads(response.read())
        except HTTPError as exc:
            last = f"HTTP {exc.code}"
        except URLError as exc:
            last = f"request failed ({type(exc.reason).__name__})"
        except (OSError, ValueError) as exc:
            last = f"request failed ({type(exc).__name__})"
        if attempt < 2:
            time.sleep(2 * (attempt + 1))
    raise ValueError(mask(f"R-ONE/odcloud: {last}", *secrets))


# --- R-ONE ---------------------------------------------------------------------------------------------------

def rone_rows(payload):
    """(rows, total count) of an SttsApiTblData response; INFO-200 (no data) is ([], 0), other codes raise."""
    if not isinstance(payload, dict):
        raise ValueError("R-ONE: unexpected response")
    if "SttsApiTblData" not in payload:
        code = (payload.get("RESULT") or {}).get("CODE", "unknown")
        if code == "INFO-200":
            return [], 0
        raise ValueError(f"R-ONE: error {code}")
    head, *rest = payload["SttsApiTblData"]
    entries = head.get("head", [])
    code = next((e["RESULT"].get("CODE") for e in entries if "RESULT" in e), "unknown")
    if code == "INFO-200":
        return [], 0
    if code != "INFO-000":
        raise ValueError(f"R-ONE: error {code}")
    total = next((int(e["list_total_count"]) for e in entries if "list_total_count" in e), 0)
    rows = [row for block in rest for row in block.get("row", [])]
    return rows, total


def rone_url(key, table, month, page):
    query = urllib.parse.urlencode({
        "KEY": key, "Type": "json", "pIndex": page, "pSize": PAGE_SIZE, "STATBL_ID": table,
        "DTACYCLE_CD": "MM", "WRTTIME_IDTFR_ID": month.replace("-", "")})
    return f"{RONE_URL}?{query}"


def fetch_rone_month(key, table, month, fetch=fetch_json):
    """Every row of one table and month; [] when the month is not published."""
    rows, page = [], 1
    while True:
        found, total = rone_rows(fetch(rone_url(key, table, month, page), (key,)))
        rows += found
        if not found or len(rows) >= total:
            return rows
        page += 1


def _numbers(rows):
    for row in rows:
        try:
            value = float(row["DTA_VAL"])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(value):
            yield row, value


def zone_values(rows):
    """{zone: value} of a 수급동향 month. All five zones must be present."""
    found = {}
    for row, value in _numbers(rows):
        parts = str(row.get("CLS_FULLNM") or "").split(">")
        if row.get("ITM_NM") == "지수" and len(parts) == 3 and parts[0] == "서울" and parts[2] in ZONES:
            found[parts[2]] = value
    missing = sorted(set(ZONES) - set(found))
    if missing:
        raise ValueError(f"R-ONE: zones missing from the response: {', '.join(missing)}")
    return found


def district_values(rows):
    """{district code: value} of a 자치구 지수 month (CLS_FULLNM ends with the district name)."""
    found = {}
    for row, value in _numbers(rows):
        parts = str(row.get("CLS_FULLNM") or "").split(">")
        code = NAME_TO_CODE.get(parts[-1]) if parts[0] == "서울" and len(parts) == 4 else None
        if code and row.get("ITM_NM") == "지수":
            found[code] = value
    return found


def buyer_values(rows):
    """{district code: (transactions in total, transactions by buyers living outside Seoul)}."""
    totals, outside = {}, {}
    for row, value in _numbers(rows):
        parts = str(row.get("GRP_FULLNM") or "").split(">")
        code = NAME_TO_CODE.get(parts[1]) if len(parts) == 2 and parts[0] == "서울" else None
        if not code or row.get("ITM_NM") != BUYER_COUNT_ITEM:
            continue
        if row.get("CLS_NM") == BUYER_TOTAL_CLASS:
            totals[code] = value
        elif row.get("CLS_NM") in BUYER_OUTSIDE_CLASSES:
            outside[code] = outside.get(code, 0.0) + value
    return {code: (totals[code], outside.get(code, 0.0)) for code in totals}


def month_rows(table, month, rows):
    """Normalized (district, month, metric, value, available_at) rows of one table month."""
    released = release_at(month)
    out = []
    if table in (SALE_TABLE, JEONSE_TABLE):
        metric = SALE if table == SALE_TABLE else JEONSE
        zones = zone_values(rows)
        out += [(code, month, metric, zones[ZONE_OF[code]], released) for code in DISTRICTS]
    elif table == RENT_TABLE:
        out += [(code, month, RENT, value, released) for code, value in district_values(rows).items()]
    elif table == BUYER_TABLE:
        for code, (total, outside) in buyer_values(rows).items():
            out += [(code, month, BUYERS_TOTAL, total, released), (code, month, BUYERS_OUTSIDE, outside, released)]
    else:
        raise ValueError(f"unknown table {table}")
    return out


def months_between(start, end):
    return [str(p) for p in pd.period_range(start, end, freq="M")]


def collect_rone(key, start, end, fetch=fetch_json, delay=0.1, progress=None):
    rows = []
    for table in (SALE_TABLE, JEONSE_TABLE, RENT_TABLE, BUYER_TABLE):
        first = max(start, TABLE_START[table])
        for month in (months_between(first, end) if first <= end else []):
            found = fetch_rone_month(key, table, month, fetch)
            if found:
                rows += month_rows(table, month, found)
            if delay:
                time.sleep(delay)
        if progress:
            progress(f"{table}: {len(rows):,} rows so far")
    return rows


# --- 청약통장 -------------------------------------------------------------------------------------------------

def odcloud_url(key, page):
    query = urllib.parse.urlencode({
        "serviceKey": key, "page": page, "perPage": PAGE_SIZE,
        "cond[SUBSCRPT_AREA_CODE::EQ]": SEOUL_AREA_CODE}, quote_via=urllib.parse.quote, safe="")
    return f"{ODCLOUD_URL}?{query}"


def subscription_rows(records, start=None, end=None):
    """Seoul accounts per month: RNK1 + RNK2 summed over every deposit item."""
    sums = {}
    for record in records:
        if str(record.get("SUBSCRPT_AREA_CODE")) != SEOUL_AREA_CODE:
            continue
        ym = str(record.get("DELNG_OCCRRNC_YM") or "")
        if not re.fullmatch(r"\d{6}", ym):
            continue
        month = f"{ym[:4]}-{ym[4:]}"
        if (start and month < start) or (end and month > end):
            continue
        try:
            count = float(record["RNK1_ACNUT_CO"]) + float(record["RNK2_ACNUT_CO"])
        except (KeyError, TypeError, ValueError):
            continue
        sums[month] = sums.get(month, 0.0) + count
    return [(SEOUL, month, SUBSCRIPTIONS, value, release_at(month)) for month, value in sorted(sums.items())]


def collect_subscriptions(key, start, end, fetch=fetch_json):
    records, page = [], 1
    while True:
        payload = fetch(odcloud_url(key, page), (key,))
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            raise ValueError("odcloud: unexpected response")
        records += data
        if not data or len(records) >= int(payload.get("matchCount", 0)):
            break
        page += 1
    rows = subscription_rows(records, start, end)
    if not rows:
        raise ValueError("odcloud: no subscription account rows for Seoul")
    return rows


def collect(env, start, end, fetch=fetch_json, delay=0.1, progress=None):
    reb, molit = env.get("REB_API_KEY"), env.get("MOLIT_SERVICE_KEY")
    if not reb or not molit:
        raise ValueError("REB_API_KEY and MOLIT_SERVICE_KEY are required")
    rows = collect_rone(reb, start, end, fetch, delay, progress)
    if not rows:
        raise ValueError("R-ONE returned no data")
    return rows + collect_subscriptions(molit, start, end, fetch)


def merge_rows(old, new):
    """Rows by (district, month, metric); a new row replaces the old one."""
    merged = {(d, m, k): (d, m, k, v, a) for d, m, k, v, a in old}
    merged.update({(d, m, k): (d, m, k, v, a) for d, m, k, v, a in new})
    return list(merged.values())


# --- Features (shared by the extra table and the provider) -----------------------------------------------------

def _wide(frame, metric, index, districts):
    part = frame[frame.metric == metric].drop_duplicates(["district", "period"], keep="last")
    table = part.pivot(index="period", columns="district", values="value")
    return table.reindex(index=index, columns=districts).astype(float)


def features_frame(rows, districts, months):
    """The seven sentiment features for each district and observed month.

    ``rows`` are (district, month, metric, value, available_at) tuples; ``districts`` the codes to report and
    ``months`` the observed months. A feature at observed month M uses only observations of months up to M, so
    it is available when M itself is (the last day of M+1). Missing inputs give NaN. Returns district, month
    ('YYYY-MM') and the FEATURE_NAMES columns, ordered by district and month.
    """
    districts = list(districts)
    months = pd.PeriodIndex([pd.Period(str(m), freq="M") for m in months], freq="M")
    frame = pd.DataFrame([(d, m, k, float(v)) for d, m, k, v, _ in rows if k in METRICS],
                         columns=["district", "month", "metric", "value"])
    if len(frame) and len(months):
        frame["period"] = pd.PeriodIndex(frame.month, freq="M")
        index = pd.period_range(min(frame.period.min(), months.min()) - 12, max(frame.period.max(), months.max()),
                                freq="M")
    else:
        frame["period"] = pd.PeriodIndex([], freq="M")
        index = pd.period_range("2000-01", "2000-02", freq="M")
    columns = [*districts, SEOUL]
    wide = {metric: _wide(frame, metric, index, columns) for metric in METRICS}
    with np.errstate(divide="ignore", invalid="ignore"):
        rent = wide[RENT].where(wide[RENT] > 0)
        out6 = wide[BUYERS_OUTSIDE].rolling(6, min_periods=6).sum()
        total6 = wide[BUYERS_TOTAL].rolling(6, min_periods=6).sum()
        accounts = wide[SUBSCRIPTIONS][SEOUL].where(lambda s: s > 0)
        yoy = (accounts / accounts.shift(12) - 1.0) * 100.0
        tables = {
            "sale_supply_demand": wide[SALE],
            "sale_supply_demand_change_3m": wide[SALE] - wide[SALE].shift(3),
            "jeonse_supply_demand": wide[JEONSE],
            "jeonse_supply_demand_change_3m": wide[JEONSE] - wide[JEONSE].shift(3),
            "district_rent_index_change_12m": np.log(rent / rent.shift(12)),
            "outsider_buy_share_6m": (out6 / total6.where(total6 > 0)),
        }
    result = pd.DataFrame({
        "district": np.repeat(districts, len(months)),
        "month": np.tile(months.astype(str), len(districts))})
    for name in FEATURE_NAMES:
        if name == "subscription_accounts_yoy":
            values = np.tile(yoy.reindex(months).to_numpy(float), len(districts))
        else:
            values = tables[name].reindex(index=months, columns=districts).to_numpy(float).T.reshape(-1)
        result[name] = values
    return result


def extra_frame(rows):
    """The §3 table: every district and observed month with at least one feature, plus available_at."""
    rows = [row for row in rows if row[2] in METRICS]
    if not rows:
        raise ValueError("No R-ONE rows: run collect first")
    observed = sorted({str(row[1]) for row in rows})
    months = months_between(observed[0], observed[-1])
    frame = features_frame(rows, list(DISTRICTS), months)
    frame = frame[frame[list(FEATURE_NAMES)].notna().any(axis=1)].copy()
    frame.insert(2, "available_at", [release_at(m).isoformat() for m in frame.month])
    return frame.reset_index(drop=True)


def declarations():
    return {name: {"unit": unit, "asof": "release", "missing": "nan", "source": SOURCE, "description": text}
            for name, (unit, text) in FEATURE_INFO.items()}


def write_extra(rows, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    frame = extra_frame(rows)
    path = output / "sentiment.csv"
    frame.to_csv(path, index=False, encoding="utf-8")
    path.with_suffix(".features.json").write_text(
        json.dumps(declarations(), ensure_ascii=False, indent=2), encoding="utf-8")
    return path, len(frame)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("collect", "extra"))
    parser.add_argument("--start", default="2012-01")
    parser.add_argument("--end", default=str(pd.Period(date.today(), freq="M") - 1))
    parser.add_argument("--path", default=str(DEFAULT_CSV))
    parser.add_argument("--db", action="store_true", help="collect: also upsert into district_monthly_indicators")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    for name in ("start", "end"):
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", getattr(args, name)):
            parser.error(f"--{name} must be YYYY-MM")
    if args.command == "extra":
        if not args.output:
            parser.error("extra requires --output")
        try:
            path, count = write_extra(macro_series.read_csv(args.path), args.output)
        except (OSError, ValueError) as exc:
            raise SystemExit(str(exc)) from None
        print(f"reb_stats: wrote {count:,} rows to {path}", flush=True)
        return 0
    env = load_env()
    try:
        rows = collect(env, args.start, args.end, progress=lambda text: print(text, flush=True))
    except ValueError as exc:
        raise SystemExit(mask(exc, env.get("REB_API_KEY"), env.get("MOLIT_SERVICE_KEY"))) from None
    if Path(args.path).exists():
        rows = merge_rows(macro_series.read_csv(args.path), rows)
    macro_series.write_csv(args.path, rows)
    print(f"reb_stats: wrote {len(rows):,} rows to {args.path}", flush=True)
    if args.db:
        import psycopg

        with psycopg.connect(connect_timeout=8) as db:
            macro_series.load_to_db(db, rows)
        print(f"reb_stats: loaded {len(rows):,} rows to district_monthly_indicators", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
