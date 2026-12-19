from datetime import date
from decimal import Decimal
import unittest
from unittest.mock import patch

from . import personal


TODAY = date(2026, 1, 13)


def home(cid, area="84.1234", lat=37.5):
    return dict(complex_id=cid, area=Decimal(area), latitude=lat, longitude=127,
                name="소나무", address="서울특별시 강남구")


def trade(row, amount, day=TODAY, sale=False):
    return dict(complex_id=row["complex_id"], area=row["area"], amount=Decimal(amount),
                contract_date=day, sale=sale)


@patch("jeonse.personal._today", return_value=TODAY)
@patch("jeonse.personal._query")
class PersonalTests(unittest.TestCase):
    def test_windows_bands_and_recent_sales(self, query, clock):
        a, b, c, d = map(home, "abcd")
        rows = [trade(a, 80), trade(a, 100), trade(a, 120, date(2024, 1, 4)),
                trade(a, 150, date(2025, 7, 1), True), trade(b, 100),
                trade(b, 130, date(2025, 6, 30), True), trade(c, 101)]
        query.side_effect = [[a, b, c, d], rows]
        result = personal.search(None, "강남구", 100, 84, 85)
        items = result["items"]
        self.assertEqual([r["band"] for r in items], ["여유", "적정", "도전", "자료 부족"])
        self.assertEqual(items[0]["area"], "84.1234")
        self.assertEqual(items[0]["ratio"], 60)
        self.assertEqual(items[0]["change"], -25)
        self.assertEqual(items[0]["previous_n"], 1)
        self.assertIsNone(items[1]["ratio"])
        self.assertIsNone(items[-1]["median"])
        self.assertEqual(items[-1]["n"], 0)
        self.assertEqual(query.call_count, 2)
        _, sql, args = query.call_args.args
        self.assertIn("contract_kind='new'", sql)
        self.assertIn("NOT is_cancelled", sql)
        self.assertEqual(args[2:], (date(2025, 2, 1), TODAY, date(2023, 12, 1),
                                    date(2024, 3, 1), date(2025, 2, 1), TODAY))

    def test_page(self, query, clock):
        query.side_effect = [[home(str(i)) for i in range(13)], []]
        result = personal.search(None, "강남구", 200, 0, 85, 1)
        self.assertEqual(result["total"], 13)
        self.assertEqual(query.call_args.args[2][0], ["12"])
        self.assertIn("area >= %s AND area < %s", query.call_args_list[0].args[1])

    def test_renewal(self, query, clock):
        base = home("self")
        close = home("near", "84.0001", 37.501)
        expensive = home("near", "84.1234", 37.501)
        other = home("near", "82", 37.501)
        far = home("far", lat=37.53)
        many = [home(str(i), lat=37.502 + i / 1000) for i in range(13)]
        rows = [base, far, *reversed(many), expensive, other, close]
        query.side_effect = [rows, [trade(r, 106 if r is expensive else 105) for r in rows]]
        result = personal.renewal(None, "강남구", "self", "84.1234", 100)
        self.assertEqual(result["scenario"], 105)
        self.assertEqual(result["items"][0]["area"], "84.0001")
        self.assertEqual([r["complex_id"] for r in result["items"]],
                         ["near"] + [str(i) for i in range(11)])
        self.assertNotIn("far", query.call_args.args[2][0])
        self.assertEqual(query.call_count, 2)

    def test_missing_coordinates_and_unknown_pair(self, query, clock):
        query.side_effect = [[home("self", lat=None), home("neighbor")], [], []]
        result = personal.renewal(None, "강남구", "self", "84.1234", 100)
        self.assertEqual(result["items"], [])
        self.assertEqual(result["current"]["n"], 0)
        with self.assertRaises(ValueError):
            personal.renewal(None, "강남구", "missing", "84.1234", 100)

    def test_invalid_values(self, query, clock):
        for bad in (0, -1, "NaN", "Infinity", "x", None):
            with self.assertRaises(ValueError):
                personal.renewal(None, "강남구", "self", bad, 100)
        with self.assertRaises(ValueError):
            personal.search(None, "강남구", 100, 85, 85)
        query.assert_not_called()
