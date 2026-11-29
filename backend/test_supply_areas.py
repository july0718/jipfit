import unittest

import supply_areas
from unit_types import pyeong


def unit(pk, exclusive, commons, purpose="아파트"):
    rows = [{"mgmBldrgstPk": pk, "exposPubuseGbCdNm": "전유", "mainPurpsCdNm": purpose, "etcPurps": purpose,
             "area": str(exclusive)}]
    rows += [{"mgmBldrgstPk": pk, "exposPubuseGbCdNm": "공용", "mainPurpsCdNm": p, "etcPurps": label, "area": str(a)}
             for label, a, p in commons]
    return rows


class UnitTypesTest(unittest.TestCase):
    def test_supply_counts_only_the_dwellings_own_common_shares(self):
        rows = unit("1", 84.97, [("벽체,계단실", 20.0, "아파트"), ("지하주차장", 40.0, "아파트"),
                                 ("주민공동시설", 5.0, "부대시설"), ("코아,로비,라운지", 8.0, "아파트")])
        rows += unit("2", 84.97, [("계단실,승강기,홀,복도", 28.0, "아파트")])
        rows += unit("3", 30.0, [("계단실", 5.0, "제1종근린생활시설")], purpose="소매점")
        types = supply_areas.unit_types(rows)
        self.assertEqual(dict(types), {84.97: [112.97, 112.97]})

    def test_pyeong_rounds_half_up(self):
        self.assertEqual(pyeong(112.4), 34)
        self.assertEqual(pyeong(114.35), 35)
        self.assertIsNone(pyeong(None))


class JudgeTest(unittest.TestCase):
    def test_new_complex_is_mapped(self):
        status, reason, kept = supply_areas.judge({84.97: [113.98] * 100, 59.98: [81.05] * 50},
                                                  {84.97: 40, 59.98: 30})
        self.assertEqual((status, reason), ("mapped", ""))
        self.assertEqual(kept, [(59.98, 81.05, 50), (84.97, 113.98, 100)])

    def test_register_without_common_shares_is_rejected(self):
        # 은마: the register's supply equals the exclusive area, which no 평형 can come from.
        status, reason, kept = supply_areas.judge({76.79: [76.79] * 13, 84.43: [84.43] * 10},
                                                  {76.79: 1806, 84.43: 1143})
        self.assertEqual(status, "rejected")
        self.assertIn("공급/전용 1.00", reason)
        self.assertEqual(kept, [])

    def test_one_odd_type_leaves_the_rest_mapped(self):
        # 타워팰리스1: a penthouse type whose dwellings differ by 30평 is left out, the others stay.
        status, reason, kept = supply_areas.judge({84.15: [112.71] * 42, 301.47: [352.0, 455.0] * 3},
                                                  {84.15: 36, 301.47: 2})
        self.assertEqual(status, "partial")
        self.assertIn("301.47", reason)
        self.assertEqual(kept, [(84.15, 112.71, 42)])

    def test_trades_the_register_cannot_explain(self):
        status, reason, _ = supply_areas.judge({84.97: [113.98] * 10}, {84.97: 5, 84.5: 50})
        self.assertEqual(status, "rejected")
        self.assertIn("84.5", reason)
        # More valid trades than dwellings could produce: the type is not the traded one.
        status, reason, _ = supply_areas.judge({84.97: [113.98] * 2}, {84.97: 500})
        self.assertEqual(status, "rejected")
        self.assertIn("500건", reason)

    def test_no_register_rows(self):
        self.assertEqual(supply_areas.judge({}, {84.97: 3}), ("unidentified", "전유공용면적 없음", []))


class DailyRunTest(unittest.TestCase):
    def test_the_daily_step_fetches_only_recently_traded_and_stale_unidentified_complexes(self):
        from datetime import date
        from unittest import mock
        found = {"old": {"a": 1}, "new": {"a": 2}, "cached": {"a": 3}, "retry": {"a": 4}}
        fetched = []
        with mock.patch.object(supply_areas, "parcels", return_value=found),                 mock.patch.object(supply_areas, "load_complexes"),                 mock.patch.object(supply_areas.sources, "credentials", return_value={}),                 mock.patch.object(supply_areas, "collection_order", side_effect=lambda db, ids: sorted(ids)),                 mock.patch.object(supply_areas, "recent_complexes", return_value={"new", "cached", "gone"}),                 mock.patch.object(supply_areas, "stale_unidentified", return_value={"retry"}),                 mock.patch.object(supply_areas, "cached", side_effect=lambda c, s, p: {} if p["a"] >= 3 else None),                 mock.patch.object(supply_areas, "fetch",
                                  side_effect=lambda c, k, s, p, refresh=False: fetched.append((p["a"], refresh))),                 mock.patch("builtins.print"):
            self.assertEqual(supply_areas.collect(None, today=date(2026, 11, 29)), 2)
        # "old" is not cached but had no recent trade: the manual backfill covers it.
        self.assertEqual(fetched, [(2, False), (4, True)])

    def test_daily_run_can_be_turned_off_and_reports_failures(self):
        from unittest import mock
        with mock.patch.dict("os.environ", {"JIPFIT_SUPPLY_AUTO": "0"}):
            self.assertEqual(supply_areas.daily_run(lambda: self.fail("no connection when off")), [])

        def broken():
            raise OSError("db down")
        with mock.patch.dict("os.environ", {"JIPFIT_SUPPLY_AUTO": "1", "MOLIT_SERVICE_KEY": "k"}), \
                mock.patch("builtins.print"):
            self.assertEqual(supply_areas.daily_run(broken), ["supply:OSError"])


if __name__ == "__main__":
    unittest.main()
