"""Market activity features: each definition on synthetic trades, the excluded target group, the window, the
per-anchor cache and the publication."""
from datetime import date
import math
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import feature_registry
from feature_providers import market_activity
from test_forecast_performance import DSN, DatabaseCase, real_psycopg

ROOT = Path(__file__).resolve().parent
ANCHOR = pd.Period("2026-11", freq="M")        # m-2 = 2026-09, m-19 = 2025-04.
A = "서울특별시 구로구 구로동|1|가"
B = "서울특별시 구로구 구로동|2|나"            # Same 법정동 as A.
C = "서울특별시 구로구 개봉동|3|다"            # Same district.
D = "서울특별시 강남구 역삼동|4|라"
LONE = "서울특별시 구로구 없는동|5|마"          # No trade anywhere near it.


def trade(cid, lag, price, group=60, day=1):
    """One trade ``lag`` months before the anchor at ``price`` per ㎡."""
    month = ANCHOR - lag
    return (cid, group, date(month.year, month.month, day), 50.0, 50.0 * price, 2000)


def frame(rows):
    return pd.DataFrame(rows, columns=market_activity.COLUMNS)


def keys(*pairs):
    return pd.DataFrame(pairs, columns=["complex_id", "area_group"])


TRADES = [
    # A, group 60 (the target): recent 1000, earlier 800.
    trade(A, 2, 1000), trade(A, 4, 1000), trade(A, 8, 800),
    # A, group 85 (the peer): recent 1500, earlier 1000.
    trade(A, 3, 1500, group=85), trade(A, 9, 1000, group=85), trade(A, 18, 900, group=85),
    # B, same 법정동: three months ago and one year before the recent three months.
    trade(B, 5, 600), trade(B, 6, 600), trade(B, 14, 500),
    trade(C, 2, 700), trade(C, 13, 700),
    trade(D, 7, 3000), trade(D, 12, 2000),
    # Outside the window: m-1 and m-20 are never read.
    trade(A, 1, 9999), trade(A, 1, 9999, group=85), trade(A, 20, 1),
]


class DefinitionTests(unittest.TestCase):
    def found(self, *pairs, rows=TRADES):
        return market_activity.compute_frame(frame(rows), keys(*pairs), ANCHOR).iloc[0]

    def test_every_feature_is_declared_and_computed(self):
        names = [d.name for d in market_activity.FEATURES]
        self.assertEqual(len(names), 17)
        result = market_activity.compute_frame(frame(TRADES), keys((A, 60)), ANCHOR)
        self.assertEqual(list(result.columns), ["complex_id", "area_group", *names])

    def test_counts_follow_the_three_month_windows(self):
        found = self.found((A, 60))
        # 법정동 (A and B): lags 2,3,4 -> 3; lags 5,6 -> 2; lags 14..16 -> 1; window -> 9.
        self.assertEqual((found.act_dong_count3, found.act_dong_n), (3, 9))
        self.assertAlmostEqual(found.act_dong_count_change, math.log(4 / 3))
        self.assertAlmostEqual(found.act_dong_count_yoy, math.log(4 / 2))
        # 구 adds C (lags 2, 13); 서울 adds D (lags 7, 12).
        self.assertEqual((found.act_district_count3, found.act_district_n), (4, 11))
        self.assertAlmostEqual(found.act_district_count_change, math.log(5 / 3))
        self.assertEqual((found.act_seoul_count3, found.act_seoul_n), (4, 13))
        self.assertAlmostEqual(found.act_seoul_count_change, math.log(5 / 4))

    def test_the_trend_is_a_ratio_of_median_monthly_medians(self):
        found = self.found((A, 60))
        # 법정동 recent months 2..7: 1000, 1500, 1000, 600, 600 -> 1000; months 8..13: 800, 1000 -> 900.
        self.assertAlmostEqual(found.act_dong_trend6, math.log(1000 / 900))
        # Two trades of one month count as one monthly median.
        more = TRADES + [trade(A, 8, 1200, day=2), trade(A, 8, 1300, day=3)]
        self.assertAlmostEqual(self.found((A, 60), rows=more).act_dong_trend6, math.log(1000 / 1100))

    def test_the_peers_exclude_the_target_group(self):
        target, other = self.found((A, 60)), self.found((A, 85))
        self.assertAlmostEqual(target.peer_trend6, math.log(1500 / 1000))
        self.assertEqual(target.peer_n, 3)
        self.assertAlmostEqual(other.peer_trend6, math.log(1000 / 800))
        self.assertEqual(other.peer_n, 3)
        alone = self.found((B, 60))
        self.assertTrue(math.isnan(alone.peer_trend6) and math.isnan(alone.peer_n))

    def test_a_place_without_trades_counts_zero_and_has_no_trend(self):
        found = self.found((LONE, 60))
        self.assertEqual((found.act_dong_count3, found.act_dong_count_change, found.act_dong_count_yoy,
                          found.act_dong_n), (0, 0, 0, 0))
        self.assertTrue(math.isnan(found.act_dong_trend6))
        self.assertEqual(found.act_seoul_n, 13)
        empty = market_activity.compute_frame(frame(TRADES).iloc[:0], keys((A, 60)), ANCHOR).iloc[0]
        self.assertEqual((empty.act_seoul_count3, empty.act_seoul_n), (0, 0))
        self.assertTrue(math.isnan(empty.peer_n))

    def test_trades_from_m_minus_1_on_change_nothing(self):
        later = TRADES + [trade(A, 0, 5), trade(B, 1, 5), trade(D, -3, 5), trade(C, 25, 5)]
        expected = market_activity.compute_frame(frame(TRADES), keys((A, 60), (D, 60)), ANCHOR)
        found = market_activity.compute_frame(frame(later), keys((A, 60), (D, 60)), ANCHOR)
        pd.testing.assert_frame_equal(found, expected)


@unittest.skipUnless(DSN and real_psycopg(), "set JIPFIT_TEST_DSN (and install psycopg) to run")
class DatabaseTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        for cid, groups in ((A, (60, 85)), (B, (60,)), (C, (60,)), (D, (60,))):
            self.home(cid, *groups)
        for row in TRADES:
            self.insert(row)
        market_activity._cache.clear()

    def insert(self, row, cancelled=False):
        self.db.execute("""INSERT INTO trades(complex_id,area_group,contract_date,area,price_manwon,floor,
            is_cancelled) VALUES (%s,%s,%s,%s,%s,3,%s)""", (*row[:5], cancelled))

    def test_the_stored_trades_give_the_same_values(self):
        found = market_activity.compute(self.db, keys((A, 60), (B, 60)), ANCHOR)
        expected = market_activity.compute_frame(frame(TRADES), keys((A, 60), (B, 60)), ANCHOR)
        pd.testing.assert_frame_equal(found, expected)

    def test_the_window_is_read_once_until_the_trades_change(self):
        database = self.db
        reads = []

        class Counting:
            info = database.info

            def execute(self, query, parameters=None):
                if "t.price_manwon::float8" in query:
                    reads.append(1)
                return database.execute(query, parameters)

        def found(cid=A):
            return market_activity.compute(Counting(), keys((cid, 60)), ANCHOR).iloc[0]

        first = found()
        found(D)
        self.assertEqual(len(reads), 1)
        self.insert(trade(B, 3, 650, day=5))
        second = found()
        self.assertEqual((len(reads), second.act_dong_count3), (2, first.act_dong_count3 + 1))
        # A cancellation is noticed: without C the district is the 법정동.
        self.db.execute("UPDATE trades SET is_cancelled=true WHERE complex_id=%s", (C,))
        self.assertEqual((found().act_district_n, len(reads)), (second.act_dong_n, 3))
        # So is a training exclusion.
        self.db.execute("""INSERT INTO complex_training_exclusions(complex_id, exclude_from, reason)
            VALUES (%s, %s, 'test')""", (B, date(2000, 1, 1)))
        self.assertEqual((found().act_dong_n, len(reads)), (6, 4))
        # A row the window does not count changes nothing, and nothing is read again.
        self.insert(trade(A, 3, 1, day=9), cancelled=True)
        self.assertEqual((found().act_dong_n, len(reads)), (6, 4))

    def publish(self, providers=None):
        import refresh

        with patch("builtins.print"):
            if providers is None:
                return refresh.publish(self.db, ANCHOR, ROOT / "macro_raw.csv", "11530")
            with patch.object(feature_registry, "load_providers", lambda: providers):
                return refresh.publish(self.db, ANCHOR, ROOT / "macro_raw.csv", "11530")

    def test_publish_stores_the_features_and_survives_a_provider_the_model_ignores(self):
        for lag in (5, 6, 7):
            self.insert(trade(A, lag, 1000, day=2))
        self.assertEqual(self.publish(), 4)
        stored = self.value("SELECT extra FROM model_inputs WHERE complex_id=%s AND area_group=60", (A,))
        expected = market_activity.compute(self.db, keys((A, 60)), ANCHOR).iloc[0]
        self.assertEqual(stored["act_district_n"], expected.act_district_n)
        self.assertEqual(stored["peer_n"], 3.0)

        def broken(db, keys, anchor):
            db.execute("SELECT * FROM no_such_table")

        failing = type("Provider", (), {"__name__": "broken", "compute": staticmethod(broken), "FEATURES": [
            feature_registry.FeatureDef("households", "호", "세대수", kind="extra", missing="nan")]})
        import refresh

        # The mock lacks W5d eligibility, so only A/60 meets the default three-trade minimum.
        model = type("Model", (), {"features": ["log_current"]})
        with patch.object(refresh, "production_model", lambda: model), self.db.transaction():
            self.assertEqual(self.publish([failing]), 1)
        self.assertEqual(self.value("SELECT extra FROM model_inputs WHERE complex_id=%s AND area_group=60", (A,)),
                         {"households": None})
        uses_it = type("Model", (), {"features": ["households"]})
        import psycopg

        with patch.object(refresh, "production_model", lambda: uses_it), \
             self.assertRaises(psycopg.errors.UndefinedTable):
            self.publish([failing])
        self.assertEqual(self.value("SELECT count(*) FROM model_inputs"), 1)    # The release is kept.


if __name__ == "__main__":
    unittest.main()
