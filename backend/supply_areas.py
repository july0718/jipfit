"""Supply area (공급면적) and 평형 of each housing type, from the building register's exclusive/common areas.

  python supply_areas.py collect [--limit N]   fetch registers into the cache; resumable, stops at the daily quota
  python supply_areas.py sync                  rebuild complex_unit_types and complex_supply_checks from the cache
  python supply_areas.py report                how many complexes and trades the stored mapping covers

The register (BldRgstHubService/getBrExposPubuseAreaInfo) lists, for every unit, its exclusive area and its
shares of the common spaces. A housing type is the set of dwellings with the same exclusive area (to 0.01 m²),
which is exactly the area the MOLIT trade records carry, so a trade's type is found by an exact match.

  supply area = exclusive area + the common shares that belong to the dwelling itself
                (main purpose 아파트/공동주택, and a label naming no parking, plant, office or amenity space)

The mapping is kept only where the register supports it (see judge()). Old registers often hold no separate
common shares, so their "supply" would equal the exclusive area; such complexes are rejected, never guessed.

The daily trade refresh (refresh.py) calls daily_run right after the new trades are in: it fetches only the
complexes traded in the last RECENT_DAYS that are not cached yet (a new complex, typically), retries those the
register could not identify a month ago, and syncs, so a new complex's trades come with their 평형 the same day.
The first fill of all Seoul is a manual `collect` (resumable over days, stops at the daily quota) and `sync`.

  JIPFIT_LIFECYCLE_DATA   data folder; the cache is <data>/supply, 법정동 codes come from <data>/reference
  JIPFIT_SUPPLY_AUTO      0 turns the daily step off (default 1)
  JIPFIT_SUPPLY_MINUTES   longest the daily step fetches (default 20)
"""
import argparse
import os
import re
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from lifecycle_check import sources
from lifecycle_check.sources import SourceError, cached, fetch
from lifecycle_check.targets import dong_codes, parse
from unit_types import PYEONG

ROOT = Path(__file__).resolve().parent
SERVICE = "expos_area"
sources.SERVICES.setdefault(SERVICE, "BldRgstHubService/getBrExposPubuseAreaInfo")

HOME = {"아파트", "공동주택", "다세대주택", "연립주택"}
NOT_DWELLING = re.compile(r"주차|관리|기계|전기|보일러|주민|경로|어린이|창고|연도|MDF|방재|발전|사무|경비|쓰레기|수영|"
                          r"피트니스|도서|까페|카페|회의|게스트|문주|화장실|옥탑|지하|기타|공동시설|부대|복리")
# A type is mapped only when its supply/exclusive ratio is in this range: below it the register holds no
# common shares, above it the shares include spaces that are not sold with the dwelling.
RATIO_MIN, RATIO_MAX = 1.05, 1.65
SPREAD_MAX = 1.0  # 평: the dwellings of one type may differ this much in supply area and still share a 평형.
TRADES_PER_UNIT_MAX = 10  # More valid trades than this per dwelling of a type means the type is not real.
QUOTA_CODES = ("응답 코드 22", "응답 코드 LIMITED")


def data_dir():
    return Path(os.environ.get("JIPFIT_LIFECYCLE_DATA") or ROOT.parent / "lifecycle-data")


def parcels(complexes, reference):
    """{complex_id: register query} for every complex whose lot can be identified."""
    codes, conflicts = dong_codes(reference)
    found = {}
    for complex_ in complexes:
        parcel, reason = parse(complex_, codes, conflicts)
        if not reason:
            found[complex_["complex_id"]] = parcel
    return found


def unit_types(rows):
    """{exclusive area: [supply area of each dwelling]} from one parcel's register rows."""
    units = defaultdict(lambda: {"exclusive": 0.0, "common": 0.0, "home": False})
    for row in rows:
        key = row.get("mgmBldrgstPk") or (row.get("dongNm"), row.get("hoNm"))
        unit = units[key]
        try:
            area = float(row.get("area") or 0)
        except ValueError:
            continue
        purpose = (row.get("mainPurpsCdNm") or "").strip()
        label = (row.get("etcPurps") or "").strip()
        if (row.get("exposPubuseGbCdNm") or "").strip() == "전유":
            unit["exclusive"] += area
            unit["home"] |= purpose in HOME
        elif purpose in HOME and not NOT_DWELLING.search(label):
            unit["common"] += area
    types = defaultdict(list)
    for unit in units.values():
        if unit["home"] and unit["exclusive"] > 0:
            types[round(unit["exclusive"], 2)].append(unit["exclusive"] + unit["common"])
    return types


def judge(types, trade_counts):
    """(status, reason, [(exclusive, supply, units)]) of one complex.

    trade_counts: {exclusive area: valid trades}. A type without a plausible supply area is left out, so its
    trades show the exclusive area instead. The status says how many trades the kept types cover: mapped
    (all), partial (at least half) or rejected (fewer, e.g. a register without separate common shares).
    """
    if not types:
        return "unidentified", "전유공용면적 없음", []
    kept, problems = [], []
    for exclusive, supplies in sorted(types.items()):
        supply = statistics.median(supplies)
        ratio = supply / exclusive
        spread = (max(supplies) - min(supplies)) / PYEONG
        traded = trade_counts.get(exclusive, 0)
        if not RATIO_MIN <= ratio <= RATIO_MAX:
            problem = f"{exclusive}㎡ 공급/전용 {ratio:.2f}"
        elif spread > SPREAD_MAX:
            problem = f"{exclusive}㎡ 공급면적 편차 {spread:.1f}평"
        elif traded > TRADES_PER_UNIT_MAX * len(supplies):
            problem = f"{exclusive}㎡ 거래 {traded}건 / {len(supplies)}세대"
        else:
            kept.append((exclusive, round(supply, 2), len(supplies)))
            continue
        if traded:
            problems.append(problem)
    missing = sorted(area for area, count in trade_counts.items() if count and area not in types)
    if missing:
        problems.append("대장에 없는 거래 전용면적 " + ", ".join(f"{a}㎡" for a in missing[:5]))
    reason = "; ".join(problems[:3])
    total = sum(trade_counts.values())
    covered = sum(trade_counts.get(exclusive, 0) for exclusive, _, _ in kept)
    if not problems:
        return "mapped", "", kept
    if total and covered * 2 >= total:
        return "partial", reason, kept
    return "rejected", reason, []


def load_complexes(db):
    return db.execute("SELECT complex_id, address FROM complexes ORDER BY complex_id").fetchall()


def trade_areas(db):
    """{complex_id: {exclusive area: valid trades}}."""
    found = defaultdict(dict)
    for row in db.execute("""
        SELECT complex_id, round(area, 2) AS area, count(*) AS n FROM trades
        WHERE NOT is_cancelled GROUP BY 1, 2
    """):
        found[row["complex_id"]][float(row["area"])] = row["n"]
    return found


def collection_order(db, ids):
    """Predictable complexes first, then by trades: the screens show these the most."""
    ranks = {row["complex_id"]: (not row["predictable"], -row["n"]) for row in db.execute("""
        SELECT a.complex_id, bool_or(m.complex_id IS NOT NULL) AS predictable,
               (SELECT count(*) FROM trades t WHERE t.complex_id = a.complex_id AND NOT t.is_cancelled) AS n
        FROM area_groups a
        LEFT JOIN district_input_months d ON d.district = split_part(a.complex_id, ' ', 2)
        LEFT JOIN model_inputs m ON m.complex_id = a.complex_id AND m.area_group = a.area_group AND m.month = d.month
        GROUP BY a.complex_id
    """)}
    return sorted(ids, key=lambda cid: (ranks.get(cid, (True, 0)), cid))


RECENT_DAYS = 31  # The daily step looks at complexes with a valid trade contracted this many days back.
RETRY_DAYS = 30  # A register with no rows for a complex is asked again after this many days (new buildings).


def recent_complexes(db, today):
    return {row["complex_id"] for row in db.execute(
        "SELECT DISTINCT complex_id FROM trades WHERE NOT is_cancelled AND contract_date >= %s",
        (today - timedelta(days=RECENT_DAYS),))}


def stale_unidentified(db, today):
    return {row["complex_id"] for row in db.execute(
        "SELECT complex_id FROM complex_supply_checks WHERE status = 'unidentified' AND retrieved_on < %s",
        (today - timedelta(days=RETRY_DAYS),))}


def collect(db, limit=None, deadline=None, *, today=None):
    """Fetch uncached registers until limit complexes, the deadline (time.monotonic()) or the daily quota.

    With today (the daily step) only recently traded complexes are fetched, and stale unidentified ones again."""
    data = data_dir()
    cache, reference = data / "supply", data / "reference"
    found = parcels(load_complexes(db), reference)
    keys = sources.credentials()
    retry = set()
    if today is not None:
        retry = stale_unidentified(db, today) & found.keys()
        found = {cid: found[cid] for cid in recent_complexes(db, today) | retry if cid in found}
    todo = [cid for cid in collection_order(db, found)
            if cid in retry or cached(cache, SERVICE, found[cid]) is None]
    print(f"Supply areas: {len(found):,} complexes with a lot, {len(todo):,} to fetch", flush=True)
    done = failed = 0
    for cid in todo[:limit]:
        if deadline is not None and time.monotonic() >= deadline:
            print("Supply areas: time budget used up", flush=True)
            break
        try:
            fetch(cache, keys, SERVICE, found[cid], refresh=cid in retry)
            done += 1
        except SourceError as exc:
            if str(exc).startswith(QUOTA_CODES):
                print(f"Supply areas: daily quota reached after {done:,} complexes ({exc})", flush=True)
                break
            failed += 1
            print(f"Supply areas: {cid}: {exc}", flush=True)
        if done and done % 50 == 0:
            print(f"Supply areas: {done:,} fetched, {failed:,} failed", flush=True)
    print(f"Supply areas: {done:,} fetched, {failed:,} failed, "
          f"{max(0, len(todo) - done - failed):,} left", flush=True)
    return done


def sync(db):
    """Replace both tables with what the cache supports. Complexes not cached yet get no row."""
    data = data_dir()
    cache = data / "supply"
    found = parcels(load_complexes(db), data / "reference")
    traded = trade_areas(db)
    checks, types_rows = [], []
    for cid, parcel in sorted(found.items()):
        snapshot = cached(cache, SERVICE, parcel)
        if snapshot is None or snapshot["total"] != len(snapshot["rows"]):
            continue
        status, reason, kept = judge(unit_types(snapshot["rows"]), traded.get(cid, {}))
        checks.append((cid, status, reason, snapshot["retrieved_on"]))
        types_rows += [(cid, exclusive, supply, units) for exclusive, supply, units in kept]
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(1121508)")
        db.execute("DELETE FROM complex_unit_types")
        db.execute("DELETE FROM complex_supply_checks")
        with db.cursor() as cur:
            cur.executemany("""INSERT INTO complex_supply_checks(complex_id, status, reason, retrieved_on)
                               VALUES (%s, %s, %s, %s)""", checks)
            cur.executemany("""INSERT INTO complex_unit_types(complex_id, exclusive_area, supply_area, units)
                               VALUES (%s, %s, %s, %s)""", types_rows)
    counts = defaultdict(int)
    for check in checks:
        counts[check[1]] += 1
    print(f"Supply areas sync: {dict(counts)}, {len(types_rows):,} types", flush=True)
    return counts


KST = timezone(timedelta(hours=9))


def setting(name, default):
    try:
        return int(os.environ.get(name) or default)
    except ValueError:
        return default


def daily_run(connect, today=None):
    """The daily trade refresh's 평형 step: collect what new trades need, then sync. Returns failure labels."""
    if os.environ.get("JIPFIT_SUPPLY_AUTO", "1") == "0":
        return []
    if not sources.credentials().get(sources.KEY_NAME):
        print("Supply areas skipped (MOLIT_SERVICE_KEY not configured).", flush=True)
        return []
    deadline = time.monotonic() + 60 * max(1, setting("JIPFIT_SUPPLY_MINUTES", 20))
    today = today or datetime.now(KST).date()
    try:
        with connect() as db:
            db.execute((ROOT / "db/metadata_refresh.sql").read_text(encoding="utf-8"))
            collect(db, deadline=deadline, today=today)
            sync(db)
    except Exception as exc:
        print(f"Supply areas failed ({type(exc).__name__}).", flush=True)
        return [f"supply:{type(exc).__name__}"]
    return []


def connect_autocommit():
    # Autocommit: collect spends hours on the API after its first queries, and an open transaction would
    # block the schema statements the api and updater run when they start. sync opens its own transaction.
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(row_factory=dict_row, autocommit=True)


def report(db):
    row = db.execute("""
        SELECT count(*) AS trades,
               count(u.complex_id) AS mapped_trades
        FROM trades t LEFT JOIN complex_unit_types u ON u.complex_id = t.complex_id AND u.exclusive_area = round(t.area, 2)
        WHERE NOT t.is_cancelled
    """).fetchone()
    for check in db.execute("SELECT status, count(*) AS n FROM complex_supply_checks GROUP BY 1 ORDER BY 1"):
        print(f"{check['status']}: {check['n']:,} complexes")
    print(f"trades with a 평형: {row['mapped_trades']:,} / {row['trades']:,}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    collect_parser = commands.add_parser("collect", help="fetch registers into the cache")
    collect_parser.add_argument("--limit", type=int, help="at most this many complexes")
    commands.add_parser("sync", help="rebuild the tables from the cache")
    commands.add_parser("report", help="coverage of the stored mapping")
    args = parser.parse_args(argv)
    with connect_autocommit() as db:
        db.execute((ROOT / "db/metadata_refresh.sql").read_text(encoding="utf-8"))
        if args.command == "collect":
            collect(db, args.limit)
        elif args.command == "sync":
            sync(db)
        else:
            report(db)


if __name__ == "__main__":
    sys.exit(main())
