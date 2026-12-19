"""D5 synthetic PostgreSQL acceptance. Opt in only on the disposable d5_local cluster."""
import os
import json
import re
import subprocess
import sys
import unittest
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4


BACKEND = Path(__file__).resolve().parents[2] / "backend"
DSN = "host=127.0.0.1 hostaddr=127.0.0.1 port=58961 dbname=postgres user=d5_local connect_timeout=3"
SHA = "a" * 64
CID = "서울특별시 구로구 구로동|1|가"


@unittest.skipUnless(os.getenv("JIPFIT_D5_TEST") == "1", "requires local release build")
class PublicBoundary(unittest.IsolatedAsyncioTestCase):
    async def test_private_products_do_not_ship(self):
        import httpx
        with patch.object(sys, "path", [str(BACKEND), *sys.path]):
            import main

        front = BACKEND.parent / "frontend"
        dist = front / "dist"
        files = {p.relative_to(dist).as_posix() for p in dist.rglob("*") if p.is_file()}
        page = (dist / "index.html").read_text(encoding="utf8")
        app = re.search(r'src="/(app\.[0-9a-f]{16}\.js)"', page)
        style = re.search(r'href="/(style\.[0-9a-f]{16}\.css)"', page)
        self.assertIsNotNone(app)
        self.assertIsNotNone(style)
        required = {app[1], style[1], "index.html", "config.js", "jipfit-mark.png"}
        self.assertLessEqual(required, files)
        self.assertLessEqual(files, required | {"_worker.js", "metadata/seoul-forecast-reference.json"})
        ref = front / "public/metadata/seoul-forecast-reference.json"
        self.assertEqual([h["months"] for h in json.loads(ref.read_text(encoding="utf8"))["horizons"]], [3, 6, 12])
        for path in (dist / app[1], dist / "index.html", dist / style[1], front / "_worker.js", ref):
            content = path.read_text(encoding="utf8")
            for token in ("review_24", "24R5", "D_F_BOND", "SF+F_BOND", "demand50", "regional_stats",
                          "202611_월간", "internal.json", "0.11338", "sourceMappingURL"):
                self.assertNotIn(token, content, f"unexpected private marker in {path.name}")
        paths = ["/api/review_24", "/api/internal", "/api/regional_stats", "/api/forecast24",
                 "/internal/review_24.html", "/development/tools/review_24.py", "/regional/internal.json"]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
            for path in paths:
                self.assertEqual((await client.get(path)).status_code, 404, path)
        # Mock only the public asset directory. No requests leave this process.
        subprocess.run(["node", "--input-type=module", "-e", """
            import worker from './_worker.js';
            import {existsSync} from 'node:fs';
            globalThis.fetch = () => { throw Error("outbound request"); };
            const env = { ASSETS: {fetch: r => new Response(null,
                {status:existsSync('dist' + new URL(r.url).pathname) ? 200 : 404})} };
            for (const path of JSON.parse(process.argv[1])) {
                const response = await worker.fetch(new Request('https://sample.invalid' + path), env);
                if (response.status !== 404) throw Error(path);
            }
        """, json.dumps(paths)], cwd=front, check=True)


@unittest.skipUnless(os.getenv("JIPFIT_D5_TEST") == "1", "requires disposable D5 PostgreSQL")
class ServiceAcceptance(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import httpx
        import psycopg
        from psycopg.rows import dict_row

        with patch.object(sys, "path", [str(BACKEND), *sys.path]):
            import main
            import rentals

        db = self.db = psycopg.connect(DSN)
        self.addCleanup(db.close)
        self.addCleanup(db.rollback)
        schema = "d5_" + uuid4().hex
        db.execute(f"CREATE SCHEMA {schema}")
        db.execute(f"SET LOCAL search_path = {schema}")

        @contextmanager
        def connect():
            with patch.object(db, "row_factory", dict_row):
                yield db

        self.enterContext(patch.object(main, "connect", connect))
        self.enterContext(patch.object(main, "LIST_CACHE_SECONDS", 0))
        self.enterContext(patch.object(rentals, "connect", connect))
        self.enterContext(patch.object(main, "model_fingerprint", return_value={"model_sha256": SHA}))
        # ASGITransport issues requests without running the production DB/model lifespan.
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://test"))

    async def test_performance(self):
        with patch.object(sys, "path", [str(BACKEND), *sys.path]):
            from price_metrics import price_ape, return_ape
        self.assertEqual(price_ape(11_000, 10_000), 10)
        self.assertEqual(return_ape(37.5, 25), 10)
        db = self.db
        ddl = (BACKEND / "db/forecast_performance.sql").read_text(encoding="utf-8")
        db.execute(ddl)
        db.execute("""
            CREATE VIEW district_input_months AS SELECT '구로구'::text district, '2026-06'::text AS month;
            INSERT INTO forecast_backtest_runs(role, model_sha256, model_cutoff, test_start, test_end, as_of)
              VALUES ('official', repeat('c',64), '2024-12','2025-04','2025-09','2026-11');
            INSERT INTO forecast_backtest_metrics(role,scope,horizon,model,eligible,scored,mae_pp)
              SELECT 'official','horizon',h,'seoul',100,90,7 FROM unnest(ARRAY[3,6,12,24,36,48,60]) h;
        """)
        # Jan + 3 + 2 = June (final). Six and twelve months must remain pending.
        for i in range(1, 12):
            cid = f"서울특별시 구로구 구로동|{i}|합성"
            sha = SHA if i <= 10 else "b" * 64
            db.execute("""
                INSERT INTO forecast_snapshots(month, complex_id, area_group, district, representative_area,
                    log_current, indexed_reference, model_sha256, model_cutoff)
                VALUES ('2026-01',%s,60,'11530',59.97,0,false,%s,'2024-12')
            """, (cid, sha))
            bounds = [(-1, 0), (0, 1), (-1, 1), (1, 2), (-2, -1),
                      (None, 1), (0, None), (1, -1), (-1, 1), (-1, 1), (-1, 1)]
            for h in (3, 6, 12, 24, 36, 48, 60):
                predicted = i if h == 3 else 50
                db.execute("""
                    INSERT INTO forecast_snapshot_horizons
                    VALUES ('2026-01',%s,60,%s,ln(1 + %s / 100.0),%s,%s,%s)
                """, (cid, h, predicted, predicted, *bounds[i-1]))
                if h in (6, 12):
                    continue
                db.execute("""
                    INSERT INTO forecast_outcomes(month,complex_id,area_group,horizon,district,
                                                  model_sha256,predicted_pct,actual_pct,evaluated_at)
                    VALUES ('2026-01',%s,60,%s,'11530',%s,%s,%s,'2026-06-01 00:00:00+09')
                """, (cid, h, sha, predicted, None if i in (9, 10) else 0))
        db.execute(ddl)
        self.assertEqual(db.execute("SELECT count(*) FROM forecast_backtest_metrics").fetchone(), (7,))
        self.assertEqual(db.execute("SELECT count(*) FROM forecast_outcomes").fetchone(), (55,))
        response = await self.client.get("/api/performance")
        self.assertEqual(response.status_code, 200)
        live = response.json()["live"]
        rows = {(r["model_sha256"], r["horizon"]): r for r in live["by_horizon"]}
        self.assertEqual({h for _, h in rows}, {3, 6, 12})
        self.assertEqual(live["next_result"], {"6": "2026-09", "12": "2027-03"})
        row = rows[SHA, 3]
        self.assertEqual((row["eligible"], row["scored"], row["coverage_pct"]), (10, 8, 80))
        self.assertEqual((row["interval80_n"], row["interval80_coverage_pct"]), (5, 60))
        self.assertEqual((row["price_status"], row["price_n"]), ("ok", 8))
        for key in ("mae_pp", "bias_pp", "price_mape_pct", "price_medape_pct"):
            self.assertAlmostEqual(row[key], 4.5)
        self.assertAlmostEqual(rows["b" * 64, 3]["price_mape_pct"], 11)
        for h in (6, 12):
            self.assertEqual(rows[SHA, h]["price_status"], "pending")
            self.assertIsNone(rows[SHA, h]["price_mape_pct"])
        official = response.json()["backtest"]["official"]["by_horizon"]
        self.assertEqual([r["horizon"] for r in official], [3, 6, 12])
        for metric in official:
            self.assertEqual(metric["mae_pp"], 7)
            self.assertIsNone(metric["price_mape_pct"])

        # The fixed acceptance vector has unequal mean and median. Test the SQL itself.
        db.execute("""
            INSERT INTO forecast_outcomes(month,complex_id,area_group,horizon,district,
                                          model_sha256,predicted_pct,actual_pct,evaluated_at)
            SELECT '2026-01', '서울특별시 구로구 합성|' || n, 60, 3, '11530',
                   repeat('d',64), predicted, 0, '2026-06-01 00:00:00+09'
            FROM unnest(ARRAY[0,10,20,50]) WITH ORDINALITY AS sample(predicted,n)
        """)
        body = (await self.client.get("/api/performance")).json()
        fixed = next(r for r in body["live"]["by_horizon"]
                     if r["model_sha256"] == "d" * 64 and r["horizon"] == 3)
        self.assertEqual((fixed["price_n"], fixed["price_mape_pct"], fixed["price_medape_pct"]), (4, 20, 15))

        # An exact validated run gets its original statistics, with no fabricated intervals.
        db.execute("""
            UPDATE forecast_backtest_runs r
            SET model_sha256 = p.model_sha256, model_cutoff = p.model_cutoff
            FROM forecast_official_prices p WHERE r.role='official' AND p.horizon=3;
            UPDATE forecast_backtest_metrics m
            SET eligible=p.eligible, scored=p.price_n, mae_pp=p.mae_pp, bias_pp=p.bias_pp
            FROM forecast_official_prices p WHERE m.role='official' AND m.horizon=p.horizon
        """)
        official = (await self.client.get("/api/performance")).json()["backtest"]["official"]["by_horizon"]
        self.assertEqual([r["price_n"] for r in official], [23255, 21901, 22051])
        self.assertTrue(all(r["interval80_coverage_pct"] is None for r in official))

    async def test_rentals(self):
        import pandas as pd
        with patch.object(sys, "path", [str(BACKEND), *sys.path]):
            import rent_trades
            import rental_ingest

        db = self.db
        db.execute("""
            CREATE TABLE complexes(complex_id text, built int);
            CREATE TABLE refresh_identity_decisions(district text, source_id text, target_id text);
            CREATE TABLE refresh_identity_period_decisions(district text, source_id text, built int,
                valid_from date, valid_to date, target_id text, decision_id int);
            CREATE TABLE complex_lifecycle_state(complex_id text, existence text, as_of date,
                effective_date date, effective_precision text);
            CREATE TABLE trades(complex_id text, area_group int, area numeric, contract_date date,
                price_manwon numeric, is_cancelled boolean);
        """)
        db.execute("INSERT INTO complexes VALUES (%s,1990)", (CID,))
        db.execute("INSERT INTO trades VALUES (%s,60,59.97,'2026-03-01',60000,false)", (CID,))
        today = date(2026, 9, 20)
        month = pd.Period("2026-09", freq="M")
        base = dict(sggCd="11530", umdNm="구로동", jibun="1", aptNm="가", excluUseAr="59.97",
                    dealYear="2026", dealMonth="9", dealDay="5", deposit="30,000", monthlyRent="0",
                    floor="3", buildYear="1990", contractType="신규")
        records = [base, base, dict(base, floor="4"), dict(base, floor="5"),
                   dict(base, useRRRight="갱신요구권사용", floor="6"), dict(base, contractType=""),
                   dict(base, deposit="10,000", monthlyRent="100"), dict(base, cdealType="O", floor="7"),
                   dict(base, dealDay="21"), dict(base, jibun="2"), dict(base, excluUseAr="59.98")]
        rent_trades.ensure_tables(db)
        rental_ingest.ensure_schema(db)
        rent_trades.store_month(db, "11530", month,
                                [rent_trades.parse_fields(raw, "11530", "202609") for raw in records])
        self.assertEqual(rental_ingest.publish_month(db, "11530", month, today), 7)
        rental_ingest.ensure_schema(db)
        self.assertEqual(db.execute("SELECT count(*) FROM rental_trades").fetchone(), (7,))
        self.assertEqual(rental_ingest.publish_month(db, "11530", month, today), 7)
        self.assertEqual(db.execute("SELECT count(*) FROM rent_trades").fetchone(), (len(records),))
        # t = 2026-09. Include both boundaries, not July 31 or November 1.
        for mm, dd, deposit in ((7, 31, 1), (8, 1, 34000), (10, 31, 36000), (11, 1, 2)):
            old = dict(base, dealYear="2024", dealMonth=str(mm), dealDay=str(dd), deposit=str(deposit))
            records = [old, dict(old, contractType="갱신", deposit="15000"),
                       dict(old, monthlyRent="10", deposit="5000"), dict(old, contractType="", deposit="500")]
            rental_ingest.publish_month(db, "11530", pd.Period(f"2024-{mm:02}", freq="M"), today, records)
        self.enterContext(patch("rentals.datetime")).now.return_value.date.return_value = today
        params = {"complex_id": CID, "area_group": 60, "months": 12}
        response = await self.client.get("/api/rentals", params=params)
        self.assertEqual(response.status_code, 200)
        first, second = response.json()["types"]
        self.assertEqual((first["area"], second["area"]), (59.97, 59.98))
        self.assertEqual((first["jeonse"]["n"], first["monthly"]["n"]), (3, 1))
        self.assertCountEqual([r["contract_kind"] for r in first["jeonse"]["recent"]],
                              ["new", "new", "new", "renewal"])
        self.assertEqual(first["conversion"]["rate_pct"], 6)
        self.assertEqual(first["comparison"]["ratio_pct"], 50)
        small = "소표본 참고 (거래 1건)"
        self.assertEqual(first["sale"]["n"], 1)
        self.assertEqual(first["comparison"]["ratio_label"], small)
        self.assertEqual(response.json()["history_start_date"], "2024-08-01")
        self.assertEqual(response.json()["history_end_date"], "2024-10-31")
        change = first["jeonse_change"]
        self.assertEqual((change["current_n"], change["previous_n"]), (3, 2))
        self.assertEqual(change["previous_median_manwon"], 35000)
        self.assertEqual(change["difference_manwon"], -5000)
        self.assertEqual(change["absolute_difference_manwon"], 5000)
        self.assertAlmostEqual(change["change_pct"], -100 / 7)
        self.assertEqual(change["label"], "역전세 압력 높음")
        self.assertEqual(second["jeonse_change"]["status"], "자료 부족")
        self.assertEqual(second["jeonse_change"]["previous_n"], 0)
        self.assertIsNone(second["jeonse_change"]["change_pct"])
        self.assertIsNone(second["jeonse_change"]["label"])
        self.assertIsNone(second["comparison"]["ratio_label"])
        self.assertNotRegex(response.text, r"안전|사기\s*(예측|위험|판정)|위험\s*없음")
        self.assertIsNone(second["conversion"]["rate_pct"])
        self.assertNotIn("fingerprint", response.text)
        params["months"] = 6
        short = await self.client.get("/api/rentals", params=params)
        self.assertIsNone(short.json()["types"][0]["comparison"]["ratio_pct"])
        self.assertIsNone(short.json()["types"][0]["comparison"]["ratio_label"])
        self.assertEqual(short.json()["types"][0]["jeonse_change"], change)

        # T20: t=2026-09, current t-1 versus t-24. Both thresholds are exact.
        cases = [
            ("59.91", 1, 2, 2, small, small),
            ("59.92", 2, 1, 2, small, "역전세 압력 높음"),
            ("59.93", 2, 2, 1, "고전세가율 높음", small),
            ("59.94", 2, 2, 2, "고전세가율 높음", "역전세 압력 높음"),
        ]
        current, history = [], []
        for area, n, sale_n, previous_n, _, _ in cases:
            current.extend(dict(base, excluUseAr=area, dealMonth="8", floor=str(i), deposit="36000")
                           for i in range(1, n + 1))
            history.extend(dict(base, excluUseAr=area, dealYear="2024", floor=str(i), deposit="40000")
                           for i in range(1, previous_n + 1))
            for day in range(1, sale_n + 1):
                db.execute("INSERT INTO trades VALUES (%s,60,%s,%s,45000,false)", (CID, area, date(2026, 8, day)))
        rental_ingest.publish_month(db, "11530", pd.Period("2026-08", freq="M"), today, current)
        rental_ingest.publish_month(db, "11530", pd.Period("2024-09", freq="M"), today, history)
        response = await self.client.get("/api/rentals", params=params)
        self.assertEqual(response.status_code, 200)
        types = {row["area"]: row for row in response.json()["types"]}
        for area, n, sale_n, previous_n, ratio_label, change_label in cases:
            row = types[float(area)]
            self.assertEqual((row["jeonse"]["n"], row["sale"]["n"]), (n, sale_n))
            self.assertEqual(row["comparison"], dict(status="ok", ratio_pct=80,
                                                     ratio_label=ratio_label, gap_manwon=9000))
            change = row["jeonse_change"]
            self.assertEqual((change["current_n"], change["previous_n"]), (n, previous_n))
            self.assertEqual((change["status"], change["change_pct"], change["label"]), ("ok", -10, change_label))
        params["months"] = 7
        self.assertEqual((await self.client.get("/api/rentals", params=params)).status_code, 422)


if __name__ == "__main__":
    unittest.main()
