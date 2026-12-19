"""Apartment jeonse and monthly rent contracts (plan-model-lab §13-6), for model experiments. Run by hand.

  python rent_trades.py collect [--start YYYY-MM] [--end YYYY-MM] [--district CODE] [--limit N]
  python rent_trades.py sync       # link the stored contracts to complexes
  python rent_trades.py report     # collected months and the share of contracts linked to a complex

collect reads the MOLIT API (RTMSDataSvcAptRent) one district and contract month at a time with
MOLIT_SERVICE_KEY, whose account must have applied for this API; its daily quota may be shared with the other
public-data calls. It stops at the quota or at --limit calls and continues from there on the next run: a
collected district-month is not read again. It refuses to run on the 1st (the monthly existence check).
The commands create the tables rent_trades and rent_collections; nothing else does.
"""
import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import os
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen
from xml.etree import ElementTree as ET

import pandas as pd
import psycopg

from districts import DISTRICTS
from lifecycle_check import sources
from refresh import _conflicts_with_demolition, _match_period_decision, resolve_decisions

ENDPOINT = "https://apis.data.go.kr/1613000/RTMSDataSvcAptRent/getRTMSDataSvcAptRent"
KST = timezone(timedelta(hours=9))
FIRST_MONTH = pd.Period("2011-01", freq="M")
PAGE_SIZE = 1000
QUOTA_CODE = "22"       # LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR
MAX_NO_AREA = 10        # Contracts without an area tolerated in a small district-month.
LOCK = 1121509          # One collection or linking at a time (1121508 is the supply sync's).
TABLES_SQL = (
    """CREATE TABLE IF NOT EXISTS rent_trades (
        district text NOT NULL, dong text NOT NULL, jibun text NOT NULL, name text NOT NULL, complex_id text,
        contract_date date NOT NULL, area numeric NOT NULL, floor integer, deposit_manwon numeric NOT NULL,
        monthly_rent_manwon numeric NOT NULL, contract_kind text, raw jsonb NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS rent_trades_district_date_idx ON rent_trades (district, contract_date)",
    "CREATE INDEX IF NOT EXISTS rent_trades_complex_idx ON rent_trades (complex_id)",
    """CREATE TABLE IF NOT EXISTS rent_collections (
        district text NOT NULL, month date NOT NULL, rows integer NOT NULL,
        collected_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (district, month))""",
)
COLUMNS = ("district", "dong", "jibun", "name", "contract_date", "area", "floor", "deposit_manwon",
           "monthly_rent_manwon", "contract_kind", "raw")


class QuotaExceeded(RuntimeError):
    pass


class RentResponseError(ValueError):
    """A rejected or malformed answer, safe to print: it never holds the request URL."""


def ensure_tables(db):
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
        for statement in TABLES_SQL:
            db.execute(statement)


def parse_row(item, district, month):
    """One <item> as a rent_trades row. An unexpected shape raises instead of storing a guess."""
    row = {node.tag: (node.text or "").strip() for node in item}
    return parse_fields(row, district, month)


def parse_fields(row, district, month):
    """Parse the original fields from XML or the unchanged rent_trades.raw document."""
    try:
        # The area element is excluUseAr in the sale API; exclUseAr also appears in published examples.
        area = Decimal(row.get("excluUseAr") or row["exclUseAr"])
        day = date(int(row["dealYear"]), int(row["dealMonth"]), int(row["dealDay"]))
        deposit = Decimal(row["deposit"].replace(",", ""))
        monthly = Decimal(row["monthlyRent"].replace(",", "") or "0")
        dong, name = row["umdNm"], row["aptNm"]
        if not dong or not name or row["sggCd"] != district or day.strftime("%Y%m") != month:
            raise ValueError("location or month mismatch")
        if area <= 0 or deposit < 0 or monthly < 0:
            raise ValueError("invalid amounts")
        floor = int(row["floor"]) if row.get("floor") else None
    except (KeyError, ValueError, InvalidOperation) as exc:
        raise RentResponseError(f"Unreadable rent row ({type(exc).__name__}: {exc})") from None
    return (district, dong, row.get("jibun", ""), name, day, area, floor, deposit, monthly,
            row.get("contractType") or None, json.dumps(row, ensure_ascii=False))


def lacks_area(item):
    """The API sends a few contracts with an empty area element. A missing element is an unexpected shape."""
    node = item.find("excluUseAr")
    return node is not None and not (node.text or "").strip()


def parse_page(content, *, expected_page=None):
    """(items, total count) of one response page."""
    root = ET.fromstring(content)
    # The portal answers key and quota problems in its own envelope.
    code = root.findtext("header/resultCode") or root.findtext("cmmMsgHeader/returnReasonCode")
    if (code or "").strip() == QUOTA_CODE:
        raise QuotaExceeded("Daily call quota reached (portal 22)")
    if code not in {"000", "00", "0000"}:
        raise RentResponseError(f"MOLIT rent response error (code {code})")
    if expected_page is not None:
        numbers = root.findall("body/pageNo")
        if len(numbers) != 1 or (numbers[0].text or "").strip() != str(expected_page):
            raise RentResponseError("Unexpected rent page number")
        if len(root.findall("body/totalCount")) != 1:
            raise RentResponseError("Unexpected rent total count")
    return root.findall("body/items/item"), int(root.findtext("body/totalCount"))


class Client:
    """Pages of the API within a call budget, paced like every other public API (lifecycle_check.sources)."""

    def __init__(self, key, limit=None):
        self.key, self.limit, self.calls = key, limit, 0

    def page(self, district, month, number, *, verify_page=False):
        query = urlencode(dict(serviceKey=self.key, LAWD_CD=district, DEAL_YMD=month, pageNo=number,
                               numOfRows=PAGE_SIZE))

        def send():
            if self.limit is not None and self.calls >= self.limit:
                raise QuotaExceeded(f"Call limit of this run reached ({self.limit})")
            self.calls += 1
            with urlopen(ENDPOINT + "?" + query, timeout=45) as response:
                return parse_page(response.read(), expected_page=number if verify_page else None)

        try:
            # Public refresh (verified pages) stops immediately. Keep research pacing unchanged.
            return sources.paced_call("RTMSDataSvcAptRent", send,
                                      lambda exc: not verify_page and isinstance(exc, HTTPError) and exc.code == 429)
        except HTTPError as exc:
            if exc.code == 429:
                raise QuotaExceeded("Daily call quota reached (HTTP 429)") from None
            raise RentResponseError(f"MOLIT rent request failed (HTTP {exc.code})") from None
        except (QuotaExceeded, RentResponseError):
            raise
        except Exception as exc:        # The URL carries the key: keep only the type.
            raise RentResponseError(f"MOLIT rent request failed ({type(exc).__name__})") from None

    def month(self, district, month):
        """Every row of one district and contract month (YYYYMM). A contract without an area cannot be used and
        is left out; more than MAX_NO_AREA and 5% of a month means the answer changed, so the month fails."""
        rows, seen, number = [], 0, 1
        while True:
            items, total = self.page(district, month, number)
            seen += len(items)
            rows.extend(parse_row(item, district, month) for item in items if not lacks_area(item))
            if seen == total:
                skipped = seen - len(rows)
                if skipped > max(MAX_NO_AREA, seen // 20):
                    raise RentResponseError(f"Unreadable rent rows: {skipped} of {seen} have no area")
                if skipped:
                    print(f"{district} {month}: {skipped} contracts without an area left out", flush=True)
                return rows
            if not items or seen > total:
                raise RentResponseError(f"Inconsistent rent pages: {seen} rows of {total}")
            number += 1


def store_month(db, district, month, rows):
    """Replace one district-month and mark it collected, in one transaction."""
    first = month.start_time.date()
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
        db.execute("DELETE FROM rent_trades WHERE district = %s AND contract_date >= %s AND contract_date < %s",
                   (district, first, (month + 1).start_time.date()))
        with db.cursor() as cursor:
            cursor.executemany(f"INSERT INTO rent_trades({', '.join(COLUMNS)}) VALUES "
                               "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)", rows)
        db.execute("""INSERT INTO rent_collections(district, month, rows) VALUES (%s, %s, %s)
            ON CONFLICT (district, month) DO UPDATE SET rows = EXCLUDED.rows, collected_at = now()""",
                   (district, first, len(rows)))


def pending_months(db, districts, start, end):
    done = {(district, month) for district, month in
            db.execute("SELECT district, month FROM rent_collections").fetchall()}
    return [(district, month) for month in pd.period_range(start, end, freq="M")
            for district in districts if (district, month.start_time.date()) not in done]


def collect(db, client, districts, start, end):
    """Collect the missing district-months until done or out of calls; returns how many remain."""
    jobs = pending_months(db, districts, start, end)
    for position, (district, month) in enumerate(jobs):
        try:
            rows = client.month(district, month.strftime("%Y%m"))
        except QuotaExceeded as exc:
            remaining = len(jobs) - position
            print(f"{exc}. {position} district-months collected, {remaining} remain; run again to continue.",
                  flush=True)
            return remaining
        store_month(db, district, month, rows)
        print(f"{district} {month}: {len(rows):,} contracts", flush=True)
    print(f"Collected {len(jobs)} district-months with {client.calls} calls; nothing remains.", flush=True)
    return 0


def linker(db, district):
    """complex_id of a rent row, by the rules sale rows follow: the same id built from the address, lot and
    name; reviewed period and identity decisions; no complex built after the contract or demolished by then."""
    name = DISTRICTS[district]
    built = dict(db.execute("SELECT complex_id, built FROM complexes WHERE split_part(complex_id, ' ', 2) = %s",
                            (name,)).fetchall())
    decisions = dict(db.execute(
        "SELECT source_id, target_id FROM refresh_identity_decisions WHERE district = %s", (district,)).fetchall())
    aliases, _, _ = resolve_decisions(decisions, set(built))
    periods = defaultdict(list)
    for source, year, valid_from, valid_to, target in db.execute("""
            SELECT source_id, built, valid_from, valid_to, target_id FROM refresh_identity_period_decisions
            WHERE district = %s ORDER BY decision_id""", (district,)).fetchall():
        periods[source].append({"built": year, "valid_from": valid_from, "valid_to": valid_to,
                                "target_id": target})
    lifecycle = {cid: tuple(rest) for cid, *rest in db.execute("""
        SELECT complex_id, existence, as_of, effective_date, effective_precision FROM complex_lifecycle_state
        WHERE split_part(complex_id, ' ', 2) = %s""", (name,)).fetchall()}

    def link(dong, jibun, apartment, contract_date, build_year):
        if not jibun:
            return None
        source = f"서울특별시 {name} {dong}|{jibun}|{apartment}"
        rule = _match_period_decision(periods.get(source, []), contract_date, build_year)
        target = rule["target_id"] if rule else aliases.get(source, source)
        if target not in built or built[target] > contract_date.year \
                or _conflicts_with_demolition(target, contract_date, lifecycle):
            return None
        return target

    return link


def sync(db, districts=tuple(DISTRICTS)):
    """Recompute complex_id of every stored contract; returns (contracts, linked)."""
    total = linked = 0
    for district in districts:
        with db.transaction():
            db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
            link = linker(db, district)
            keys = db.execute("""
                SELECT dong, jibun, name, contract_date, raw ->> 'buildYear', complex_id, count(*)
                FROM rent_trades WHERE district = %s
                GROUP BY 1, 2, 3, 4, 5, 6""", (district,)).fetchall()
            changes = []
            for dong, jibun, apartment, day, year, current, count in keys:
                year_number = int(year) if year and year.isdigit() else None
                found = link(dong, jibun, apartment, day, year_number)
                total += count
                linked += count if found else 0
                if found != current:
                    changes.append((found, district, dong, jibun, apartment, day, year, current))
            with db.cursor() as cursor:
                cursor.executemany("""
                    UPDATE rent_trades SET complex_id = %s
                    WHERE district = %s AND dong = %s AND jibun = %s AND name = %s AND contract_date = %s
                      AND raw ->> 'buildYear' IS NOT DISTINCT FROM %s::text
                      AND complex_id IS NOT DISTINCT FROM %s::text""", changes)
    return total, linked


def report(db):
    months = db.execute("""
        SELECT count(*), count(DISTINCT district), min(month), max(month), coalesce(sum(rows), 0)
        FROM rent_collections""").fetchone()
    print(f"Collected district-months: {months[0]} ({months[1]} districts, {months[2]} .. {months[3]}), "
          f"{months[4]:,} contracts")
    for label, expression in (("district", "district"), ("year", "extract(year FROM contract_date)::int")):
        print(f"Linked share by {label} (jeonse = no monthly rent):")
        for key, total, linked, jeonse in db.execute(f"""
                SELECT {expression}, count(*), count(complex_id),
                       count(*) FILTER (WHERE monthly_rent_manwon = 0)
                FROM rent_trades GROUP BY 1 ORDER BY 1""").fetchall():
            print(f"  {key}: {linked:,}/{total:,} ({100 * linked / total:.1f}%), jeonse {jeonse:,}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("collect", "sync", "report"))
    month = lambda value: pd.Period(value, freq="M")
    parser.add_argument("--start", type=month, default=FIRST_MONTH)
    parser.add_argument("--end", type=month, help="Default: two months ago, whose reports are complete")
    parser.add_argument("--district", choices=list(DISTRICTS), action="append")
    parser.add_argument("--limit", type=int, help="Most API calls of this run")
    args = parser.parse_args(argv)
    today = datetime.now(KST).date()
    end = args.end or pd.Period(today, freq="M") - 2
    districts = args.district or list(DISTRICTS)
    if args.command == "collect":
        if today.day == 1:
            parser.error("No manual collection on the 1st: the monthly existence check uses the quota.")
        if args.start < FIRST_MONTH or end < args.start or end >= pd.Period(today, freq="M"):
            parser.error(f"Choose months from {FIRST_MONTH} to last month.")
        if not os.environ.get("MOLIT_SERVICE_KEY"):
            parser.error("MOLIT_SERVICE_KEY is required")
    with psycopg.connect(connect_timeout=8, autocommit=True) as db:
        ensure_tables(db)
        if args.command == "collect":
            collect(db, Client(os.environ["MOLIT_SERVICE_KEY"], args.limit), districts, args.start, end)
        elif args.command == "sync":
            total, linked = sync(db, districts)
            print(f"Linked {linked:,} of {total:,} contracts to a complex.")
        else:
            report(db)


if __name__ == "__main__":
    main()
