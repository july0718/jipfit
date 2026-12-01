"""Supply area (공급면적) and 평형 of each housing type, from the building register's exclusive/common areas.

  python supply_areas.py collect [--limit N] [--workers N]  fetch summary registers into the cache; resumable
  python supply_areas.py compact [--delete-raw]             convert legacy expos_area cache to expos_summary
  python supply_areas.py sync                               rebuild complex_unit_types and complex_supply_checks
  python supply_areas.py report                             how many complexes and trades the stored mapping covers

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
  JIPFIT_SUPPLY_RATE      calls per second for expos_area summary fetches (default 16)
  JIPFIT_SUPPLY_RATE_MIN  lowest rate HTTP 429 can bring it down to (default 1)
  JIPFIT_SUPPLY_WORKERS   parallel worker threads for collect (default 8; daily step capped at 4)
"""
import argparse
import hashlib
import json
import os
import re
import statistics
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote, urlencode

from lifecycle_check import collect as lifecycle_collect
from lifecycle_check import sources
from lifecycle_check.sources import SourceError, cached, fetch
from lifecycle_check.targets import dong_codes, parse
from unit_types import PYEONG

ROOT = Path(__file__).resolve().parent
SERVICE = "expos_area"
SUMMARY_SERVICE = "expos_summary"
sources.SERVICES.setdefault(SERVICE, "BldRgstHubService/getBrExposPubuseAreaInfo")
SUPPLY_RATE_DEFAULT = 16.0
SUPPLY_RATE_MIN_DEFAULT = 1.0
MAX_PAGES = 5000
PAGE_SIZE = 100
PAGE_RETRIES = 3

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


def _accumulate_rows(units, rows):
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


def _finalize_units(units):
    types = defaultdict(list)
    for unit in units.values():
        if unit["home"] and unit["exclusive"] > 0:
            types[round(unit["exclusive"], 2)].append(unit["exclusive"] + unit["common"])
    return types


def unit_types(rows):
    """{exclusive area: [supply area of each dwelling]} from one parcel's register rows."""
    units = defaultdict(lambda: {"exclusive": 0.0, "common": 0.0, "home": False})
    _accumulate_rows(units, rows)
    return _finalize_units(units)


def compact_types(types):
    """Compress {exclusive: [supply, ...]} into {str(exclusive): [[round(supply, 6), count], ...]}."""
    result = {}
    for exclusive, supplies in sorted(types.items()):
        counts = Counter(round(float(v), 6) for v in supplies)
        result[str(exclusive)] = [[val, cnt] for val, cnt in sorted(counts.items())]
    return result


def expand_types(compact):
    """Restore compact_types() back into {float(exclusive): [float(supply), ...]}."""
    return {
        float(ex): [float(val) for val, cnt in pairs for _ in range(int(cnt))]
        for ex, pairs in compact.items()
    }


def summary_file(cache, params):
    """Path to the compacted summary cache for one parcel."""
    return sources.cache_file(cache, SUMMARY_SERVICE, params)


def _write_summary(path, snapshot):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    body = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
    tmp.write_text(body, encoding="utf-8")
    tmp.replace(path)
    return snapshot


def _valid_summary(snapshot):
    return (
        isinstance(snapshot, dict)
        and isinstance(snapshot.get("types"), dict)
        and isinstance(snapshot.get("retrieved_on"), str)
    )


def _complete_raw(snapshot):
    return (
        isinstance(snapshot, dict)
        and isinstance(snapshot.get("rows"), list)
        and isinstance(snapshot.get("total"), int)
        and snapshot["total"] == len(snapshot["rows"])
    )


def cached_summary(cache, parcel):
    """Load the summary cache for parcel, falling back to a complete legacy expos_area cache."""
    p = summary_file(cache, parcel)
    if p.exists():
        snap = json.loads(p.read_text(encoding="utf-8"))
        if _valid_summary(snap):
            return snap
    raw = cached(cache, SERVICE, parcel)
    if raw is None:
        return None
    if _valid_summary(raw):
        return raw
    if _complete_raw(raw):
        return {
            "v": 1,
            "retrieved_on": raw.get("retrieved_on") or sources.today().isoformat(),
            "total": raw["total"],
            "types": compact_types(unit_types(raw["rows"])),
        }
    return None


def supply_pace():
    """Dedicated rate limiter for supply expos_area requests."""
    limit = sources.call_rate("JIPFIT_SUPPLY_RATE", SUPPLY_RATE_DEFAULT)
    floor = min(sources.call_rate("JIPFIT_SUPPLY_RATE_MIN", SUPPLY_RATE_MIN_DEFAULT), limit)
    return sources.Pace("supply_expos", limit, floor)


def _request_page(url, pace):
    for delay in (1.2, 2.5, 0.0):
        pace.wait()
        try:
            body = sources.request(url)
        except SourceError as exc:
            if str(exc) != "HTTP 429":
                pace.failed()
                raise
            pace.throttled()
            if not delay:
                raise
            time.sleep(delay)
        else:
            if not body.strip():
                pace.failed()
            return body


def fetch_summary(cache, keys, params, *, refresh=False, pace=None, stop_event=None):
    """Stream expos_area pages directly into unit aggregates and write a compact summary cache."""
    p = summary_file(cache, params)
    if not refresh and p.exists():
        snap = json.loads(p.read_text(encoding="utf-8"))
        if _valid_summary(snap):
            return snap
    if not refresh:
        raw_path = sources.cache_file(cache, SERVICE, params)
        if raw_path.exists():
            raw_snap = json.loads(raw_path.read_text(encoding="utf-8"))
            if _complete_raw(raw_snap):
                snapshot = {
                    "v": 1,
                    "retrieved_on": raw_snap.get("retrieved_on") or sources.today().isoformat(),
                    "total": raw_snap["total"],
                    "types": compact_types(unit_types(raw_snap["rows"])),
                }
                return _write_summary(p, snapshot)
    key = keys.get(sources.KEY_NAME)
    if not key:
        raise SourceError("인증키 미설정")
    pace = pace or supply_pace()
    units = defaultdict(lambda: {"exclusive": 0.0, "common": 0.0, "home": False})
    total = None
    received = 0
    seen_pages = set()
    for page in range(1, MAX_PAGES + 1):
        if stop_event is not None and stop_event.is_set():
            raise SourceError("수집 중단")
        query = dict(params, serviceKey=unquote(key))
        query.update(pageNo=page, numOfRows=PAGE_SIZE)
        url = f"{sources.MOLIT}{sources.SERVICES[SERVICE]}?{urlencode(query)}"
        for attempt in range(1, PAGE_RETRIES + 1):
            try:
                raw = _request_page(url, pace)
                try:
                    count, rows = sources.molit_page(raw, SERVICE, page)
                except SourceError:
                    pace.failed()
                    raise
                pace.succeeded()
                break
            except SourceError as exc:
                if attempt < PAGE_RETRIES and lifecycle_collect.worth_asking_again(str(exc)):
                    if stop_event is not None and stop_event.is_set():
                        raise SourceError("수집 중단") from None
                    time.sleep(1.5 * attempt)
                    continue
                raise
        if total is None:
            total = count
        if count != total or count < 0 or not isinstance(rows, list) or received + len(rows) > count:
            raise SourceError("전체 건수 불일치")
        if any(not isinstance(row, dict) for row in rows):
            raise SourceError("행 형식 불일치")
        signature = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).digest()
        if signature in seen_pages or (not rows and received < count):
            raise SourceError("페이지 중복 또는 누락")
        seen_pages.add(signature)
        _accumulate_rows(units, rows)
        received += len(rows)
        del rows
        if received == count:
            break
    else:
        raise SourceError("페이지 상한 도달")
    snapshot = {
        "v": 1,
        "retrieved_on": sources.today().isoformat(),
        "total": total,
        "types": compact_types(_finalize_units(units)),
    }
    return _write_summary(p, snapshot)


def compact_cache(*, delete_raw=False):
    """Convert complete legacy expos_area cache files into expos_summary without API calls."""
    cache = data_dir() / "supply"
    raw_dir = cache / SERVICE
    summary_dir = cache / SUMMARY_SERVICE
    converted = verified = skipped = deleted = saved_bytes = 0
    if raw_dir.exists():
        for raw_path in sorted(raw_dir.glob("*.json")):
            try:
                raw_size = raw_path.stat().st_size
                raw_snap = json.loads(raw_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                skipped += 1
                continue
            if not _complete_raw(raw_snap):
                skipped += 1
                continue
            dest = summary_dir / raw_path.name
            ok = False
            if dest.exists():
                try:
                    existing = json.loads(dest.read_text(encoding="utf-8"))
                    ok = _valid_summary(existing)
                except (OSError, ValueError):
                    ok = False
            if ok:
                verified += 1
            else:
                snapshot = {
                    "v": 1,
                    "retrieved_on": raw_snap.get("retrieved_on") or sources.today().isoformat(),
                    "total": raw_snap["total"],
                    "types": compact_types(unit_types(raw_snap["rows"])),
                }
                _write_summary(dest, snapshot)
                converted += 1
            if delete_raw:
                try:
                    dest_size = dest.stat().st_size
                    raw_path.unlink()
                    deleted += 1
                    saved_bytes += max(0, raw_size - dest_size)
                except OSError:
                    pass
        if delete_raw:
            for tmp_path in sorted(raw_dir.glob("*.tmp")):
                try:
                    size = tmp_path.stat().st_size
                    tmp_path.unlink()
                    deleted += 1
                    saved_bytes += size
                except OSError:
                    pass
    saved_mb = saved_bytes / (1024 * 1024)
    print(
        f"Supply areas compact: converted={converted:,}, verified={verified:,}, "
        f"skipped={skipped:,}, deleted={deleted:,}, saved={saved_mb:.1f}MB",
        flush=True,
    )
    return {
        "converted": converted,
        "verified": verified,
        "skipped": skipped,
        "deleted": deleted,
        "saved_bytes": saved_bytes,
    }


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


_DEFAULT_FETCH_SUMMARY = fetch_summary


def _has_cached(cache, parcel):
    if summary_file(cache, parcel).exists():
        return True
    if cached is not sources.cached:
        return cached(cache, SERVICE, parcel) is not None
    return cached_summary(cache, parcel) is not None


def collect(db, limit=None, deadline=None, *, today=None, workers=None):
    """Fetch uncached registers in parallel until limit, deadline (time.monotonic()) or daily quota.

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
            if cid in retry or not _has_cached(cache, found[cid])]
    targets = todo[:limit]
    print(f"Supply areas: {len(found):,} complexes with a lot, {len(todo):,} to fetch", flush=True)
    if not targets:
        print("Supply areas: 0 fetched, 0 failed, 0 left", flush=True)
        return 0

    if fetch is not sources.fetch:
        done = failed = 0
        for cid in targets:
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

    if workers is None:
        workers = max(1, setting("JIPFIT_SUPPLY_WORKERS", 8))
        if today is not None:
            workers = min(workers, 4)
    else:
        workers = max(1, int(workers))

    pace = supply_pace()
    stop_event = threading.Event()
    done = failed = 0
    quota_exc = None
    timed_out = False

    def run_one(cid):
        if stop_event.is_set():
            return "stopped", None
        if deadline is not None and time.monotonic() >= deadline:
            stop_event.set()
            return "deadline", None
        try:
            if fetch_summary is _DEFAULT_FETCH_SUMMARY:
                fetch_summary(cache, keys, found[cid], refresh=cid in retry, pace=pace, stop_event=stop_event)
            else:
                fetch_summary(cache, keys, found[cid], refresh=cid in retry, pace=pace)
            return "ok", None
        except SourceError as exc:
            if stop_event.is_set() and str(exc) == "수집 중단":
                return "stopped", None
            if str(exc).startswith(QUOTA_CODES):
                stop_event.set()
                return "quota", exc
            return "error", exc

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(run_one, cid): cid for cid in targets}
        for future in as_completed(futures):
            cid = futures[future]
            if future.cancelled():
                continue
            status, exc = future.result()
            if status == "ok":
                done += 1
                if done % 50 == 0:
                    print(f"Supply areas: {done:,} fetched, {failed:,} failed", flush=True)
            elif status == "quota":
                if quota_exc is None:
                    quota_exc = exc
                for pending in futures:
                    pending.cancel()
            elif status == "deadline":
                timed_out = True
                for pending in futures:
                    pending.cancel()
            elif status == "error":
                failed += 1
                print(f"Supply areas: {cid}: {exc}", flush=True)

    if quota_exc is not None:
        print(f"Supply areas: daily quota reached after {done:,} complexes ({quota_exc})", flush=True)
    elif timed_out:
        print("Supply areas: time budget used up", flush=True)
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
        snapshot = cached_summary(cache, parcel)
        if snapshot is None or not _valid_summary(snapshot):
            continue
        status, reason, kept = judge(expand_types(snapshot["types"]), traded.get(cid, {}))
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
    collect_parser.add_argument("--workers", type=int, help="parallel worker count")
    compact_parser = commands.add_parser("compact", help="convert legacy expos_area cache to expos_summary")
    compact_parser.add_argument("--delete-raw", action="store_true", help="delete legacy raw files after verifying summary")
    commands.add_parser("sync", help="rebuild the tables from the cache")
    commands.add_parser("report", help="coverage of the stored mapping")
    args = parser.parse_args(argv)
    if args.command == "compact":
        compact_cache(delete_raw=args.delete_raw)
        return 0
    with connect_autocommit() as db:
        db.execute((ROOT / "db/metadata_refresh.sql").read_text(encoding="utf-8"))
        if args.command == "collect":
            collect(db, args.limit, workers=args.workers)
        elif args.command == "sync":
            sync(db)
        else:
            report(db)


if __name__ == "__main__":
    sys.exit(main())
