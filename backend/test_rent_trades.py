"""Rent contracts and jeonse ratio: reading the API (stubbed, no network), stopping at the quota and
continuing, linking complexes, and the feature definitions."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO, StringIO
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import numpy as np
import pandas as pd

from districts import DISTRICTS
import feature_registry
from test_forecast_performance import DSN, DatabaseCase, holdout_trades, installed, real_psycopg

ROOT = Path(__file__).resolve().parent
ANCHOR = pd.Period("2026-11", freq="M")        # Jeonse months m-7 .. m-2 = 2026-04 .. 2026-09.
KEY = "SECRET-KEY"
A = "서울특별시 구로구 구로동|1|가"
B = "서울특별시 구로구 구로동|2|나"


def item(district="11530", month="202609", day=5, name="가", jibun="1", dong="구로동", area="59.97",
         deposit="30,000", monthly="0", built="1990", area_tag="excluUseAr", **extra):
    values = {"sggCd": district, "umdNm": dong, "jibun": jibun, "aptNm": name, area_tag: area,
              "dealYear": month[:4], "dealMonth": str(int(month[4:])), "dealDay": str(day), "deposit": deposit,
              "monthlyRent": monthly, "floor": "3", "buildYear": built, "contractType": "신규", **extra}
    return "<item>" + "".join(f"<{tag}>{value}</{tag}>" for tag, value in values.items()) + "</item>"


def page(items, total=None, code="000"):
    return (f"<response><header><resultCode>{code}</resultCode></header><body><items>{''.join(items)}</items>"
            f"<totalCount>{len(items) if total is None else total}</totalCount></body></response>").encode()


class Api:
    """Answers every district-month with one jeonse contract; ``fail_after`` calls end in the quota answer."""

    def __init__(self, fail_after=None, answer=None):
        self.calls, self.fail_after, self.answer = [], fail_after, answer

    def __call__(self, url, timeout=None):
        query = {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}
        self.calls.append(query)
        if self.fail_after is not None and len(self.calls) > self.fail_after:
            return BytesIO(b"<OpenAPI_ServiceResponse><cmmMsgHeader><returnReasonCode>22</returnReasonCode>"
                           b"</cmmMsgHeader></OpenAPI_ServiceResponse>")
        if self.answer is not None:
            if isinstance(self.answer, Exception):
                raise self.answer
            return BytesIO(self.answer)
        return BytesIO(page([item(query["LAWD_CD"], query["DEAL_YMD"])]))


@unittest.skipUnless(real_psycopg(), "psycopg is required")
class ReadingTests(unittest.TestCase):
    def setUp(self):
        import rent_trades

        self.module = rent_trades
        for patcher in (patch.object(rent_trades.sources.Pace, "wait", lambda self: None),
                        patch.object(rent_trades.sources.time, "sleep"),
                        patch.dict(rent_trades.sources._paces, clear=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def month(self, api, limit=None):
        with patch.object(self.module, "urlopen", api):
            return self.module.Client(KEY, limit).month("11530", "202609")

    def test_a_contract_keeps_its_fields_and_the_raw_item(self):
        row, = self.month(Api(answer=page([item(monthly="1,200", deposit="5,000", jibun="")])))
        self.assertEqual(dict(zip(self.module.COLUMNS[:-1], row[:-1])), {
            "district": "11530", "dong": "구로동", "jibun": "", "name": "가", "contract_date": date(2026, 9, 5),
            "area": Decimal("59.97"), "floor": 3, "deposit_manwon": Decimal("5000"),
            "monthly_rent_manwon": Decimal("1200"), "contract_kind": "신규"})
        self.assertIn('"buildYear": "1990"', row[-1])
        other, = self.month(Api(answer=page([item(area_tag="exclUseAr", floor="")])))
        self.assertEqual((other[5], other[6]), (Decimal("59.97"), None))

    def test_pages_are_read_to_the_total(self):
        answers = [page([item(day=1)], total=2), page([item(day=2)], total=2)]
        asked = []

        def urlopen(url, timeout=None):
            asked.append(parse_qs(urlsplit(url).query)["pageNo"][0])
            return BytesIO(answers[len(asked) - 1])

        self.assertEqual([row[4].day for row in self.month(urlopen)], [1, 2])
        self.assertEqual(asked, ["1", "2"])
        with self.assertRaisesRegex(self.module.RentResponseError, "Inconsistent"):
            self.month(Api(answer=page([], total=3)))

    def test_a_contract_without_an_area_is_left_out(self):
        with redirect_stdout(StringIO()) as output:
            rows = self.month(Api(answer=page([item(day=1), item(day=2, area="")])))
        self.assertEqual([row[4].day for row in rows], [1])
        self.assertIn("1 contracts without an area", output.getvalue())
        with self.assertRaisesRegex(self.module.RentResponseError, "have no area"):
            self.month(Api(answer=page([item(area="")] * (self.module.MAX_NO_AREA + 1))))

    def test_quota_answers_stop_the_run(self):
        for api, limit in ((Api(fail_after=0), None),
                           (Api(answer=HTTPError(f"https://x?{KEY}", 429, "too many", {}, None)), None),
                           (Api(), 0)):
            with self.subTest(limit=limit), self.assertRaises(self.module.QuotaExceeded) as raised:
                self.month(api, limit)
            self.assertNotIn(KEY, str(raised.exception))

    def test_http_429_halves_the_rate_and_is_asked_again(self):
        throttled = Api(answer=HTTPError(f"https://x?{KEY}", 429, "too many", {}, None))
        with self.assertRaises(self.module.QuotaExceeded):
            self.month(throttled)
        self.assertEqual(len(throttled.calls), 3)
        self.assertEqual(self.module.sources.api_pace("RTMSDataSvcAptRent").rate, 1.0)

    def test_an_unexpected_answer_raises_without_the_key(self):
        cases = (page([item(deposit="x")]), page([item(month="202608")]), page([item(district="11215")]),
                 page(["<item><aptNm>가</aptNm></item>"]), page([], code="30"), b"not xml " + KEY.encode(),
                 OSError(f"https://x?serviceKey={KEY}"), HTTPError(f"https://x?{KEY}", 500, "boom", {}, None))
        for answer in cases:
            with self.subTest(answer=str(answer)[:60]):
                with self.assertRaises(self.module.RentResponseError) as raised:
                    self.month(Api(answer=answer))
                self.assertNotIn(KEY, str(raised.exception))

    def test_collection_is_refused_on_the_first_and_without_a_key(self):
        def on_day(day):
            class Fixed(datetime):
                @classmethod
                def now(cls, tz=None):
                    return datetime(2026, 12, day, 9, 0, tzinfo=tz)
            return patch.object(self.module, "datetime", Fixed)

        # Fixed dates: on the 1st the date refusal comes before the key check, whatever day the tests run.
        for day, key, pattern in ((1, KEY, "on the 1st"), (2, "", "MOLIT_SERVICE_KEY")):
            with self.subTest(pattern=pattern), on_day(day), patch.dict(os.environ, {"MOLIT_SERVICE_KEY": key}), \
                 patch.object(self.module.psycopg, "connect", side_effect=AssertionError("connected")), \
                 redirect_stderr(StringIO()) as errors, self.assertRaises(SystemExit):
                self.module.main(["collect"])
            self.assertIn(pattern, errors.getvalue())


def rent(cid, month, deposit_per_area, dong="구로구 구로동", area=60.0, day=3):
    return (cid, dong, date(int(month[:4]), int(month[5:]), day), area, deposit_per_area * area)


def sale(cid, month, price_per_area, area=60.0):
    return (cid, date(int(month[:4]), int(month[5:]), 7), area, price_per_area * area)


RENTS = [rent(A, "2026-04", 500), rent(A, "2026-06", 520), rent(A, "2026-09", 600),
         rent(A, "2026-09", 900, area=84.0), rent(B, "2026-05", 300), rent(None, "2026-07", 400),
         rent(A, "2026-03", 1), rent(A, "2026-10", 9999)]          # Outside m-7 .. m-2.
SALES = [sale(A, "2026-04", 1000), sale(B, "2026-09", 800), sale(B, "2026-03", 1), sale(B, "2026-10", 1)]


class FeatureTests(unittest.TestCase):
    def compute(self, *keys, rents=RENTS):
        from feature_providers import jeonse

        frame = pd.DataFrame(rents, columns=["complex_id", "dong", "contract_date", "area", "deposit_manwon"])
        sales = pd.DataFrame(SALES, columns=["complex_id", "contract_date", "area", "price_manwon"])
        table = pd.DataFrame(keys, columns=["complex_id", "area_group", "log_current"])
        return jeonse.compute_frame(frame, sales, table, ANCHOR)

    def test_the_ratio_is_the_median_deposit_over_the_current_price(self):
        found = self.compute((A, 60, math.log(1000)), (A, 85, math.log(1200)), (B, 115, math.log(800)))
        first, second, third = (row for _, row in found.iterrows())
        # Months 04, 06, 09: median of 500, 520, 600 over 1000.
        self.assertAlmostEqual(first.jeonse_ratio, 0.52)
        self.assertEqual((first.jeonse_n, first.jeonse_last_month, first.jeonse_missing), (3, "2026-09", "ok"))
        self.assertAlmostEqual(second.jeonse_ratio, 900 / 1200)
        self.assertEqual((third.jeonse_n, third.jeonse_missing), (0, "no_contracts"))
        self.assertTrue(math.isnan(third.jeonse_ratio))
        # The 법정동: every jeonse contract of the months (also unlinked ones) over the sale median.
        dong = np.median([500, 520, 600, 900, 300, 400]) / np.median([1000, 800])
        for row in (first, second, third):
            self.assertAlmostEqual(row.jeonse_ratio_dong, dong)
            self.assertEqual(row.jeonse_dong_n, 6)

    def test_a_dong_without_contracts_or_sales_is_empty(self):
        found = self.compute(("서울특별시 구로구 개봉동|9|다", 60, 7.0), (A, 60, 7.0), rents=RENTS[:0]).iloc
        self.assertTrue(math.isnan(found[0].jeonse_ratio_dong))
        self.assertEqual((found[0].jeonse_dong_n, found[1].jeonse_n), (0, 0))

    def test_areas_are_grouped_as_sales_are(self):
        from feature_providers.jeonse import area_group

        self.assertEqual([area_group(a) for a in ("59.97", "84.99", "57.5", "62.5", 114.7)],
                         [60, 85, 60, 60, 115])


@unittest.skipUnless(DSN and real_psycopg(), "set JIPFIT_TEST_DSN (and install psycopg) to run")
class DatabaseTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        import rent_trades

        self.module = rent_trades
        patcher = patch.object(rent_trades.sources.Pace, "wait", lambda self: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def collect(self, api, *arguments):
        connect = self.psycopg.connect
        with patch.object(self.module, "urlopen", api), patch.dict(os.environ, {"MOLIT_SERVICE_KEY": KEY}), \
             patch.object(self.module.psycopg, "connect", lambda **kw: connect(self.conninfo, **kw)), \
             patch.object(self.module, "datetime", Today), redirect_stdout(StringIO()) as printed:
            self.module.main(["collect", "--district", "11530", "--district", "11215", "--start", "2026-07",
                              "--end", "2026-09", *arguments])
        return printed.getvalue()

    def test_the_run_stops_at_the_quota_and_continues_without_repeating(self):
        api = Api(fail_after=4)
        self.assertIn("4 district-months collected, 2 remain", self.collect(api))
        self.assertEqual((self.value("SELECT count(*) FROM rent_trades"),
                          self.value("SELECT count(*) FROM rent_collections")), (4, 4))
        again = Api()
        self.assertIn("nothing remains", self.collect(again))
        asked = {(call["LAWD_CD"], call["DEAL_YMD"]) for call in again.calls}
        self.assertEqual(asked, {("11530", "202609"), ("11215", "202609")})
        self.assertEqual(self.value("SELECT count(*) FROM rent_trades"), 6)
        third = Api()
        self.collect(third)
        self.assertEqual(third.calls, [])
        # A call limit stops the same way.
        self.db.execute("DELETE FROM rent_collections")
        self.assertIn("Call limit", self.collect(Api(), "--limit", "1"))
        self.assertEqual(self.value("SELECT count(*) FROM rent_trades"), 6)    # A month is replaced, not added.

    def test_a_failed_month_stores_nothing(self):
        with self.assertRaises(self.module.RentResponseError):
            self.collect(Api(answer=page([item(), item(deposit="x")])))
        self.assertEqual(self.value("SELECT count(*) FROM rent_collections"), 0)

    def add(self, name="가", jibun="1", built="1990", day=date(2026, 9, 5), monthly=0, deposit=30000,
            dong="구로동", area=60):
        self.db.execute("""INSERT INTO rent_trades(district, dong, jibun, name, contract_date, area,
            deposit_manwon, monthly_rent_manwon, raw) VALUES ('11530', %s, %s, %s, %s, %s, %s, %s,
            jsonb_build_object('buildYear', %s::text))""",
                        (dong, jibun, name, day, area, deposit, monthly, built))

    def linked(self):
        return [row[0] for row in self.db.execute(
            "SELECT complex_id FROM rent_trades ORDER BY name, contract_date, jibun").fetchall()]

    def test_contracts_are_linked_by_the_sale_rules(self):
        self.module.ensure_tables(self.db)
        self.home(A)                                   # Built 1990.
        self.home(B)
        renamed = "서울특별시 구로구 구로동|3|옛이름"
        rebuilt = "서울특별시 구로구 구로동|4|재개#2020"
        self.home(rebuilt)
        self.db.execute("UPDATE complexes SET built=2020 WHERE complex_id=%s", (rebuilt,))
        self.db.execute("INSERT INTO refresh_identity_decisions VALUES ('11530', %s, %s)", (renamed, A))
        self.db.execute("""INSERT INTO refresh_identity_period_decisions(district, source_id, valid_from,
            target_id) VALUES ('11530', %s, '2021-01-01', %s)""", ("서울특별시 구로구 구로동|4|재개", rebuilt))
        self.db.execute("""INSERT INTO complex_lifecycle_state(complex_id, existence, as_of, effective_date,
            effective_precision) VALUES (%s, 'demolished', '2026-11-01', '2026-08-01', 'month')""", (B,))
        self.add()                                             # A, same id.
        self.add(name="가", jibun="", day=date(2026, 9, 6))    # No lot number.
        self.add(name="가", day=date(1989, 5, 1))              # Before the complex was built.
        self.add(name="나", jibun="2", day=date(2026, 7, 1))   # B before its demolition.
        self.add(name="나", jibun="2", day=date(2026, 9, 1))   # B after it.
        self.add(name="옛이름", jibun="3")                     # Reviewed rename.
        self.add(name="재개", jibun="4")                       # Period decision.
        self.add(name="재개", jibun="4", day=date(2020, 5, 1))  # Outside the period, no complex of that id.
        self.add(name="없음", jibun="9")
        self.assertEqual(self.module.sync(self.db, ("11530",)), (9, 4))
        found = {(row[0], str(row[1]), row[2]): row[3] for row in self.db.execute(
            "SELECT name, contract_date, jibun, complex_id FROM rent_trades").fetchall()}
        self.assertEqual({key for key, cid in found.items() if cid},
                         {("가", "2026-09-05", "1"), ("나", "2026-07-01", "2"), ("옛이름", "2026-09-05", "3"),
                          ("재개", "2026-09-05", "4")})
        self.assertEqual((found["옛이름", "2026-09-05", "3"], found["재개", "2026-09-05", "4"]), (A, rebuilt))
        # A changed decision is applied again and stale links are cleared.
        self.db.execute("DELETE FROM refresh_identity_decisions")
        self.assertEqual(self.module.sync(self.db, ("11530",)), (9, 3))
        self.module.ensure_tables(self.db)
        with redirect_stdout(StringIO()) as printed:
            self.module.report(self.db)
        self.assertIn("11530: 3/9 (33.3%), jeonse 9", printed.getvalue())

    def test_the_provider_reads_only_jeonse_contracts_of_the_window(self):
        from feature_providers import jeonse

        keys = pd.DataFrame({"complex_id": [A], "area_group": [60], "log_current": [math.log(1000)]})

        def found():
            return feature_registry.compute_extra(self.db, keys, ANCHOR, [jeonse]).iloc[0]

        self.assertEqual(found().jeonse_missing, "no_table")
        self.assertIsNone(self.value("SELECT to_regclass('rent_trades')"))
        self.module.ensure_tables(self.db)
        self.home(A)
        self.add(deposit=36000)
        self.add(deposit=1000, monthly=80)                      # Monthly rent: not jeonse.
        self.add(deposit=99000, day=date(2026, 10, 2))          # After m-2.
        self.db.execute("""INSERT INTO trades(complex_id, area_group, contract_date, area, floor, price_manwon)
            VALUES (%s, 60, '2026-09-01', 60, 3, 72000)""", (A,))
        self.module.sync(self.db, ("11530",))
        row = found()
        self.assertEqual((row.jeonse_n, row.jeonse_dong_n), (1, 1))
        self.assertAlmostEqual(row.jeonse_ratio, 0.6)
        self.assertAlmostEqual(row.jeonse_ratio_dong, 0.5)
        self.db.execute("""INSERT INTO complex_training_exclusions(complex_id, exclude_from, reason)
            VALUES (%s, '2026-01-01', 'test')""", (A,))
        self.assertEqual(found().jeonse_n, 0)


@unittest.skipUnless(DSN and real_psycopg() and installed("sklearn", "pyarrow"),
                     "JIPFIT_TEST_DSN, psycopg, scikit-learn and pyarrow are required")
class ExportWithProvidersTests(DatabaseCase):
    """The panel export with every operational provider on real tables, before and after their data exists."""

    def test_the_exported_panel_holds_what_each_provider_computes(self):
        from feature_providers import load_providers, mortgage
        from model_lab import export_panel
        from model_lab.panel import load_panel
        import rent_trades
        import station_openings
        from test_mortgage import macro_file

        self.db.execute("""CREATE TABLE trade_history_imports (
            district text NOT NULL, month date NOT NULL, api_rows integer NOT NULL,
            PRIMARY KEY(district, month))""")
        rows = []
        for code, name in DISTRICTS.items():
            trades = holdout_trades(code, name, pd.Period("2026-11", freq="M"))
            trades = trades[trades.period >= pd.Period("2024-01", freq="M")]
            for cid in trades.complex_id.unique():
                self.home(cid, 60)
            rows.extend((r.complex_id, r.area_group, r.contract_date, r.area, r.floor, r.price_manwon)
                        for r in trades.itertuples(index=False))
            self.db.execute("INSERT INTO trade_history_imports VALUES (%s, '2024-01-01', 1)", (code,))
        with self.db.cursor() as cursor:
            cursor.executemany("""INSERT INTO trades(complex_id,area_group,contract_date,area,floor,price_manwon)
                VALUES (%s,%s,%s,%s,%s,%s)""", rows)
        # Jeonse contracts and station data for Gwangjin-gu only, so values and reasons are mixed in a column.
        home = next(row[0] for row in rows if "광진구" in row[0])
        rent_trades.ensure_tables(self.db)
        self.db.execute("""INSERT INTO rent_trades(district, dong, jibun, name, complex_id, contract_date, area,
            deposit_manwon, monthly_rent_manwon, raw)
            VALUES ('11215', '시험동', '1', '단지1', %s, '2026-01-10', 60, 30000, 0, '{}')""", (home,))
        self.db.execute("""CREATE TABLE IF NOT EXISTS facility_stations (seq integer PRIMARY KEY, name text,
            lines text, latitude double precision, longitude double precision)""")
        self.db.execute("DELETE FROM facility_stations")
        self.db.execute("INSERT INTO facility_stations VALUES (0, '시험', '2호선', 37.5, 127.0)")
        self.db.execute("UPDATE complexes SET latitude=37.501, longitude=127.0 WHERE complex_id=%s", (home,))
        station_openings.load(self.db)
        self.db.execute("INSERT INTO facility_station_openings VALUES ('시험', '2호선', '2025-12-01', 'test')")
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        connect = self.psycopg.connect
        mortgage_source = patch.object(mortgage, "MACRO_PATH", macro_file(temp.name, rates=False))
        mortgage_source.start()
        self.addCleanup(mortgage_source.stop)
        import train_seoul

        with patch.multiple(train_seoul, TRADE_START=pd.Period("2024-01", freq="M"), EXPECTED_BACKFILL_MONTHS=1), \
             redirect_stdout(StringIO()), connect(self.conninfo) as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            manifest = export_panel.export(db, pd.Period("2026-11", freq="M"), Path(temp.name) / "panel")
        features = feature_registry.provider_definitions(load_providers())
        self.assertEqual(set(manifest["extra_features"]), set(features))
        frame = load_panel(Path(temp.name) / "panel").frame
        for provider in load_providers():
            for name in getattr(provider, "DIAGNOSTICS", ()):
                self.assertIn(name, frame)
        own = frame[frame.complex_id == home].set_index("month")
        # January's contract is used by the anchors 2026-03 .. 2026-08; the station counts from 2025-12.
        self.assertEqual(own.jeonse_n[own.jeonse_n > 0].index.tolist(),
                         [str(m) for m in pd.period_range("2026-03", "2026-06", freq="M")])
        self.assertEqual(set(own.loc["2026-03":"2026-06"].jeonse_missing), {"ok"})
        self.assertEqual((own.loc["2026-02"].station_missing, own.loc["2026-02"].stations_1km), ("ok", 1))
        self.assertTrue(frame[frame.district == "11680"].stations_1km.isna().all())
        self.assertEqual(set(frame.mortgage_missing), {"no_column"})
        self.assertTrue((frame.act_seoul_n > 0).all())
        direct = feature_registry.compute_extra(
            self.db, frame[frame.month == "2026-03"], pd.Period("2026-03", freq="M"))
        exported = frame[frame.month == "2026-03"]
        for name in features:
            np.testing.assert_array_equal(exported[name].to_numpy(float), direct[name].to_numpy(float),
                                          err_msg=name)


class Today(datetime):
    """A day that is not the 1st, whenever the tests run."""

    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 11, 29, 9, 0, tzinfo=tz)


if __name__ == "__main__":
    unittest.main()
