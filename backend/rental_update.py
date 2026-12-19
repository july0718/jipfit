"""Incremental rental snapshots, independent of sale refresh attempts and model training."""
from datetime import datetime
import os

import pandas as pd
import psycopg

import rental_ingest as ingest
import rent_trades as source


def pending_months(districts, today, latest):
    # KST origin t. Dashboard t..t-2, JP6 t-13..t-2, comparisons t-25..t-23 and t-23..t-21.
    t = pd.Period(today, freq="M")
    for lag in (*range(14), *range(21, 26)):
        month = t - lag
        for district in districts:
            checked = latest.get((district, str(month)))
            if checked is None or (lag <= 2 and checked < today):
                yield district, month


def update(db, client, districts, today):
    """One autocommit connection. A completed district-month survives later API failures."""
    if today.day == 1:
        print("Rental refresh deferred on KST day 1", flush=True)
        return 0
    ready, = db.execute("""SELECT to_regclass('public.rental_activity_collections') IS NOT NULL
                           AND to_regclass('public.rental_activity_rows') IS NOT NULL
                           AND to_regclass('public.rental_update_quota') IS NOT NULL
                           AND EXISTS (SELECT FROM information_schema.columns WHERE table_schema='public'
                                       AND table_name='rental_trades' AND column_name='collection_id')""").fetchone()
    if not ready:
        print("Rental refresh skipped, run rental_ingest.py init first", flush=True)
        return 1
    if db.execute("SELECT 1 FROM rental_update_quota WHERE kst_day=%s", (today,)).fetchone():
        print("Rental refresh stopped, quota already reached today", flush=True)
        return 2
    latest = {(d, m): day for d, m, day in db.execute("""
        SELECT district, month, (max(collected_at) AT TIME ZONE 'Asia/Seoul')::date
        FROM rental_activity_collections WHERE collected_at <= statement_timestamp()
        GROUP BY district, month""").fetchall()}
    count = deferred = 0
    for district, month in pending_months(districts, today, latest):
        if datetime.now(source.KST).date() != today:
            raise ValueError("Rental refresh crossed KST day")
        try:
            records = ingest.fetch_month(client, district, month.strftime("%Y%m"))
        except source.QuotaExceeded as exc:
            db.execute("INSERT INTO rental_update_quota VALUES (%s) ON CONFLICT DO NOTHING", (today,))
            print(f"Rental refresh stopped at {district} {month} ({exc})", flush=True)
            return 2
        observed = datetime.now(source.KST)
        if observed.date() != today:
            raise ValueError("Rental refresh crossed KST day")
        if not records:
            # An empty response cannot certify withdrawals. Keep the last known snapshot.
            print(f"Rental refresh deferred, empty snapshot for {district} {month}", flush=True)
            deferred += 1
            continue
        ingest.publish_month(db, district, month, today, records, collected_at=observed)
        count += 1
    print(f"Rental refresh finished, {count} district-months published, {deferred} deferred", flush=True)
    return 1 if deferred else 0


def run(districts):
    key = os.environ.get("MOLIT_SERVICE_KEY")
    if not key:
        print("Rental refresh skipped, missing MOLIT_SERVICE_KEY", flush=True)
        return 1
    try:
        # Session lock serializes the whole API pass. Publication uses a separate xact lock.
        with psycopg.connect(connect_timeout=8, autocommit=True) as db:
            if not db.execute("SELECT pg_try_advisory_lock(1121510)").fetchone()[0]:
                print("Rental refresh already running", flush=True)
                return 1
            return update(db, source.Client(key), districts, datetime.now(source.KST).date())
    except Exception as exc:
        print(f"Rental refresh stopped ({type(exc).__name__})", flush=True)
        return 1
