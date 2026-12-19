"""Manual public rental snapshots. No writes to the research or sale tables.

python rental_ingest.py init
python rental_ingest.py publish --district 11215 --start 2026-01 --end 2026-12
python rental_ingest.py refresh --district 11215 --start 2026-01 --end 2026-12 [--limit N]

publish uses the stored original snapshot (possibly stale). Use refresh for
corrections and withdrawals. Both replace complete district-months only.
"""
import argparse
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re

import pandas as pd
import psycopg

import rent_trades as source
from molit import area_group

SCHEMA = Path(__file__).with_name("db") / "rental_trades.sql"
AMOUNT = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?")
CANCEL_FIELDS = ("cdealType", "cdealDay", "cdealDate", "cancelYn", "cancelDate",
                 "cancelDay", "cancelType", "canceled", "cancelled", "해제여부", "해제사유발생일")


def ensure_schema(db):
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(%s)", (source.LOCK,))
        db.execute(SCHEMA.read_text(encoding="utf-8"))


def contract_kind(raw):
    right = "".join(raw.get("useRRRight", "").split()).upper()
    kind = raw.get("contractType", "")
    if right in {"갱신요구권사용", "갱신요구권행사", "사용", "행사", "Y", "1", "O", "○", "TRUE"} or kind == "갱신":
        return "renewal"
    if right in {"", "-", "갱신요구권미사용", "갱신요구권미행사", "미사용", "미행사", "N", "0", "X", "FALSE"} and kind == "신규":
        return "new"
    return "unknown"


def clean_month(records, district, month, today, link):
    """Keep exact source areas. The KST cut-off is today (observation, lag 0)."""
    result = {}
    cancelled = set()
    for raw in records:
        raw = {k: str(v).strip() if v is not None else "" for k, v in raw.items()}
        if not all(AMOUNT.fullmatch(raw.get(k, "")) for k in ("deposit", "monthlyRent")):
            continue
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", raw.get("excluUseAr") or raw.get("exclUseAr", "")):
            continue
        try:
            row = source.parse_fields(raw, district, month)
        except (source.RentResponseError, OverflowError):
            continue
        _, dong, lot, name, day, area, floor, deposit, rent, _, _ = row
        if day > today or (not deposit and not rent) or area > 2**31 - 1:
            continue
        if floor is not None and not -2**31 <= floor < 2**31:
            continue
        year = raw.get("buildYear", "")
        cid = link(dong, lot, name, day, int(year) if re.fullmatch("[0-9]{4}", year) else None)
        if not cid:
            continue
        kind = contract_kind(raw)
        key = (district, cid, day.isoformat(), floor, kind,
               *(value.as_integer_ratio() for value in (area, deposit, rent)))
        fingerprint = sha256(json.dumps(key).encode()).hexdigest()
        if any(raw.get(k, "").upper() not in {"", "-", "N", "0", "FALSE"} for k in CANCEL_FIELDS):
            cancelled.add(fingerprint)
            result.pop(fingerprint, None)
            continue
        if fingerprint in cancelled:
            continue
        result[fingerprint] = (district, cid, area_group(area), area, day, floor, deposit, rent,
                               "monthly" if rent else "jeonse", kind, fingerprint)
    return list(result.values())


def fetch_month(client, district, month):
    """Reject inconsistent pagination or wrong responses before touching any published rows."""
    records = []
    seen_pages = set()
    expected = None
    page = 1
    while True:
        items, total = client.page(district, month, page, verify_page=True)
        if expected is None:
            expected = total
        if total != expected or len(records) + len(items) > total or (not items and total):
            raise source.RentResponseError("Inconsistent rent pages")
        batch = []
        for item in items:
            raw = {node.tag: (node.text or "").strip() for node in item}
            required = {"sggCd", "dealYear", "dealMonth", "dealDay", "umdNm", "aptNm", "jibun",
                        "deposit", "monthlyRent"}
            if len(raw) != len(item) or not required <= raw.keys() or not ("excluUseAr" in raw or "exclUseAr" in raw):
                raise source.RentResponseError("Unexpected rent fields")
            if raw["sggCd"] != district or raw["dealYear"] + raw["dealMonth"].zfill(2) != month:
                raise source.RentResponseError("Unexpected district or month")
            batch.append(raw)
        signature = tuple(sorted(tuple(sorted(row.items())) for row in batch))
        if signature in seen_pages:
            raise source.RentResponseError("Repeated rent page")
        seen_pages.add(signature)
        records.extend(batch)
        if len(records) == total:
            if records and not any(row["jibun"] and row["umdNm"] and row["aptNm"] for row in records):
                raise source.RentResponseError("Missing rent identities")
            return records
        page += 1


def publish_month(db, district, month, today, records=None):
    """With records=None, reconcile the stored collection under its writer lock."""
    if district not in source.DISTRICTS or not source.FIRST_MONTH <= month <= pd.Period(today, freq="M"):
        raise ValueError("Invalid district or month")
    bounds = (district, month.start_time.date(), (month + 1).start_time.date())
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(%s)", (source.LOCK,))
        if records is None:
            count = db.execute("SELECT rows FROM rent_collections WHERE district=%s AND month=%s",
                               bounds[:2]).fetchone()
            records = [raw for raw, in db.execute(
                "SELECT raw FROM rent_trades WHERE district=%s AND contract_date >= %s AND contract_date < %s",
                bounds).fetchall()]
            if not count or count[0] != len(records):
                raise ValueError("Missing or incomplete rent collection")
        rows = clean_month(records, district, month.strftime("%Y%m"), today, source.linker(db, district))
        db.execute("DELETE FROM rental_trades WHERE district=%s AND contract_date >= %s AND contract_date < %s",
                   bounds)
        with db.cursor() as cursor:
            cursor.executemany("""INSERT INTO rental_trades
                (district, complex_id, area_group, area, contract_date, floor, deposit_manwon,
                 monthly_rent_manwon, rental_type, contract_kind, fingerprint)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", rows)
        return len(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    for command in ("refresh", "publish"):
        sub = commands.add_parser(command)
        sub.add_argument("--district", choices=source.DISTRICTS, required=True)
        sub.add_argument("--start", required=True, type=lambda s: pd.Period(s, freq="M"))
        sub.add_argument("--end", required=True, type=lambda s: pd.Period(s, freq="M"))
        if command == "refresh":
            sub.add_argument("--limit", type=int)
    args = parser.parse_args(argv)
    today = datetime.now(source.KST).date()
    if args.command != "init" and not source.FIRST_MONTH <= args.start <= args.end <= pd.Period(today, freq="M"):
        parser.error("Invalid month range")
    client = None
    if args.command == "refresh":
        if today.day == 1:
            parser.error("No manual collection on the 1st")
        if not os.environ.get("MOLIT_SERVICE_KEY"):
            parser.error("MOLIT_SERVICE_KEY is required")
        client = source.Client(os.environ["MOLIT_SERVICE_KEY"], args.limit)
    try:
        with psycopg.connect(connect_timeout=8, autocommit=True) as db:
            if args.command == "init":
                ensure_schema(db)
                return
            for month in pd.period_range(args.start, args.end, freq="M"):
                records = fetch_month(client, args.district, month.strftime("%Y%m")) if client else None
                n = publish_month(db, args.district, month, today, records)
                print(f"{args.district} {month}: {n} published", flush=True)
    except Exception as exc:
        parser.exit(1, f"Rental ingestion stopped ({type(exc).__name__})\n")


if __name__ == "__main__":
    main()
