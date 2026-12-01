"""MOLIT Building Ledger (BldRgstHubService) collector for physical complex attributes (plan-long-horizon §2-2).

  python building_ledger.py collect [--limit N] [--force]
  python building_ledger.py report
  python building_ledger.py probe   # Read-only, Seoul Gwangjin-gu Guui-dong 631-1

Fetches floor-area ratio (vl_rat), building coverage ratio (bc_rat), site area (plat_area_sqm),
gross floor area (tot_area_sqm), households (hhld_cnt), and building count (main_bld_cnt)
into complex_building_info. Resumable; never prints MOLIT_SERVICE_KEY or request URLs on error.
"""
import argparse
import json
import math
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import psycopg
from psycopg.rows import dict_row

from supply_areas import data_dir, parcels

TABLE_SQL = """CREATE TABLE IF NOT EXISTS complex_building_info (
    complex_id text PRIMARY KEY,
    plat_area_sqm double precision,
    tot_area_sqm double precision,
    bc_rat double precision,
    vl_rat double precision,
    hhld_cnt integer,
    main_bld_cnt integer,
    fetched_at timestamptz NOT NULL DEFAULT now()
)"""

RECAP_URL = "https://apis.data.go.kr/1613000/BldRgstHubService/getBrRecapTitleInfo"
TITLE_URL = "https://apis.data.go.kr/1613000/BldRgstHubService/getBrTitleInfo"


def _to_float(value):
    if value in (None, ""):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) and parsed > 0 else None


def _to_int(value):
    val = _to_float(value)
    return int(round(val)) if val is not None else None


def _query_hub(url, service_key, *, num_rows=100, **parcel):
    params = urlencode({
        "serviceKey": service_key,
        **parcel,
        "numOfRows": num_rows,
        "pageNo": 1,
        "_type": "json",
    })
    try:
        req = Request(f"{url}?{params}", headers={"User-Agent": "Jipfit/1.0"})
        with urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read())
    except Exception as exc:
        raise ValueError(f"BldRgstHubService request failed ({type(exc).__name__})") from None
    response = data.get("response") or {}
    code = str((response.get("header") or {}).get("resultCode") or "")
    if code not in ("0", "00"):
        raise ValueError(f"BldRgstHubService status {code if code.isdecimal() else 'unknown'}")
    items = ((response.get("body") or {}).get("items") or {}).get("item")
    if not items:
        return []
    return items if isinstance(items, list) else [items]


def summarize_ledger_items(recap_items, title_items=()):
    """Extract (plat_area_sqm, tot_area_sqm, bc_rat, vl_rat, hhld_cnt, main_bld_cnt) from API items."""
    if recap_items:
        best = max(recap_items, key=lambda item: _to_float(item.get("totArea")) or 0.0)
        return (
            _to_float(best.get("platArea")),
            _to_float(best.get("totArea")),
            _to_float(best.get("bcRat")),
            _to_float(best.get("vlRat")),
            _to_int(best.get("hhldCnt")),
            _to_int(best.get("mainBldCnt")),
        )
    if not title_items:
        return None
    plat = max((_to_float(i.get("platArea")) or 0.0 for i in title_items), default=0.0) or None
    tot = sum(_to_float(i.get("totArea")) or 0.0 for i in title_items) or None
    bc_vals = [_to_float(i.get("bcRat")) for i in title_items if _to_float(i.get("bcRat"))]
    vl_vals = [_to_float(i.get("vlRat")) for i in title_items if _to_float(i.get("vlRat"))]
    hhld = sum(_to_int(i.get("hhldCnt")) or 0 for i in title_items) or None
    return (
        plat,
        tot,
        (sum(bc_vals) / len(bc_vals)) if bc_vals else None,
        (sum(vl_vals) / len(vl_vals)) if vl_vals else None,
        hhld,
        len(title_items),
    )


def fetch_complex_building(service_key, parcel):
    recap = _query_hub(RECAP_URL, service_key, **parcel)
    if recap:
        return summarize_ledger_items(recap)
    titles = _query_hub(TITLE_URL, service_key, **parcel)
    return summarize_ledger_items((), titles)


def collect(db, service_key, *, limit=None, force=False):
    with db.transaction():
        db.execute(TABLE_SQL)
        where = "" if force else "LEFT JOIN complex_building_info b USING (complex_id) WHERE b.complex_id IS NULL"
        sql = f"""
            SELECT c.complex_id, c.address
            FROM complexes c
            {where}
            ORDER BY c.complex_id
        """
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        with db.cursor(row_factory=dict_row) as cursor:
            targets = cursor.execute(sql).fetchall()

    found = parcels(targets, data_dir() / "reference")
    saved = failed = empty = 0
    for cid, parcel in found.items():
        try:
            summary = fetch_complex_building(service_key, parcel)
        except ValueError as exc:
            failed += 1
            print(f"building_ledger {cid}: {exc}", flush=True)
            continue
        if summary is None:
            empty += 1
            continue
        with db.transaction():
            db.execute(
                """
                INSERT INTO complex_building_info(
                    complex_id, plat_area_sqm, tot_area_sqm, bc_rat, vl_rat, hhld_cnt, main_bld_cnt, fetched_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, now())
                ON CONFLICT (complex_id) DO UPDATE SET
                    plat_area_sqm = EXCLUDED.plat_area_sqm, tot_area_sqm = EXCLUDED.tot_area_sqm,
                    bc_rat = EXCLUDED.bc_rat, vl_rat = EXCLUDED.vl_rat,
                    hhld_cnt = EXCLUDED.hhld_cnt, main_bld_cnt = EXCLUDED.main_bld_cnt,
                    fetched_at = now()
                """,
                (cid, *summary),
            )
        saved += 1
    print(f"building_ledger: {len(targets) - len(found):,} unmatched parcels, "
          f"{empty:,} empty responses, {failed:,} failed requests", flush=True)
    return saved


def probe_guui_parcel(service_key):
    parcel = {"sigunguCd": "11215", "bjdongCd": "10300", "platGbCd": "0", "bun": "0631", "ji": "0001"}
    rows = _query_hub(RECAP_URL, service_key, num_rows=1, **parcel)
    response = []
    for row in rows:
        fields = {}
        for key, expected in parcel.items():
            value = str(row.get(key, "")).strip()
            fields[key] = value.zfill(len(expected)) if value.isascii() and value.isdecimal() else None
        response.append(fields)
    matched = bool(response) and all(row == parcel for row in response)
    print(json.dumps({"api_status": "success", "request": parcel, "response": response, "parcel_match": matched}))
    return 0 if matched else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("collect", "report", "probe"))
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "probe":
        key = os.environ.get("MOLIT_SERVICE_KEY")
        if not key:
            parser.error("probe requires MOLIT_SERVICE_KEY")
        try:
            return probe_guui_parcel(key)
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
    with psycopg.connect(connect_timeout=8) as db:
        if args.command == "collect":
            key = os.environ.get("MOLIT_SERVICE_KEY")
            if not key:
                raise SystemExit("Set MOLIT_SERVICE_KEY to collect complex_building_info")
            saved = collect(db, key, limit=args.limit, force=args.force)
            print(f"building_ledger: saved {saved:,} complexes", flush=True)
        if not db.execute("SELECT to_regclass('complex_building_info')").fetchone()[0]:
            print("complex_building_info: table not created yet")
            return 0
        total, with_vl = db.execute(
            "SELECT count(*), count(vl_rat) FROM complex_building_info"
        ).fetchone()
        print(f"complex_building_info: {total:,} total, {with_vl:,} with vl_rat")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
