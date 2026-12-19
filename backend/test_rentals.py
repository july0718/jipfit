import asyncio
import json
import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from fastapi import FastAPI

from rental_api import router
from rentals import KST, _type_report, rental_report


def contract(month, deposit, rent=0, kind="new"):
    return dict(area=Decimal("84.95"), floor=None, contract_date=date.fromisoformat(month + "-01"),
                deposit_manwon=Decimal(deposit), monthly_rent_manwon=Decimal(rent),
                rental_type="monthly" if rent else "jeonse", contract_kind=kind)


class RentalTests(unittest.TestCase):
    @patch("rentals.connect")
    @patch("rentals.datetime")
    def test_history_window_and_distinct_areas(self, clock, connect):
        clock.now.return_value.date.return_value = date(2026, 12, 19)
        execute = connect.return_value.__enter__.return_value.execute
        ready = MagicMock()
        ready.fetchone.return_value = {"ready": True}
        older = contract("2024-11", 8000)
        newer = dict(contract("2025-01", 12000), contract_date=date(2025, 1, 31))
        other = dict(older, area=Decimal("84.96"))
        for months in (6, 12):
            execute.reset_mock()
            execute.side_effect = [ready, [contract("2026-12", 9000), newer, older, other], []]
            report = rental_report("A", 85, months)
            self.assertEqual(execute.call_count, 3)
            self.assertEqual(report["history_start_date"], "2024-11-01")
            self.assertEqual(report["history_end_date"], "2025-01-31")
            self.assertEqual(execute.call_args_list[1].args[1][-2:], (date(2024, 11, 1), date(2025, 1, 31)))
            current, past = report["types"]
            self.assertEqual(current["jeonse_change"], dict(
                status="ok", previous_median_manwon=10000, current_n=1, previous_n=2,
                change_pct=-10, difference_manwon=-1000, absolute_difference_manwon=1000,
                label="소표본 참고 (거래 1건)"))
            self.assertIsNone(current["comparison"]["ratio_label"])
            self.assertEqual(len(current["jeonse"]["recent"]), 1)
            self.assertEqual(current["conversion"]["jeonse_n"], 1)
            self.assertEqual(past["jeonse_change"]["current_n"], 0)
            self.assertEqual(past["jeonse_change"]["previous_n"], 1)
            self.assertIsNone(past["jeonse_change"]["label"])
            self.assertIsNone(past["jeonse_change"]["difference_manwon"])

    def test_unrounded_thresholds(self):
        sale = dict(contract_date=date(2026, 12, 1), price_manwon=Decimal(100000))
        for amount, label in [(69999, "일반 구간"), (70000, "고전세가율 주의"),
                              (79999, "고전세가율 주의"), (80000, "고전세가율 높음")]:
            report = _type_report(85, [contract("2026-12", amount)] * 2, [sale] * 2)
            self.assertEqual(report["comparison"]["ratio_label"], label)
            self.assertIsNone(report["jeonse_change"]["label"])
            self.assertIsNone(report["jeonse_change"]["change_pct"])
        for amount, label in [(90000, "역전세 압력 높음"), (90001, "하락 주의"),
                              (95000, "하락 주의"), (95001, None), (110000, None)]:
            report = _type_report(85, [contract("2026-12", amount)] * 2, [], [Decimal(100000)] * 2)
            self.assertEqual(report["jeonse_change"]["label"], label)
            self.assertEqual(report["jeonse_change"]["difference_manwon"], amount - 100000)
        invalid = _type_report(85, [contract("2026-12", 10000)], [], [0])
        self.assertIsNone(invalid["jeonse_change"]["change_pct"])
        self.assertIsNone(invalid["jeonse_change"]["label"])

    def test_small_samples_are_specific_to_each_comparison(self):
        small = "소표본 참고 (거래 1건)"
        sale = dict(contract_date=date(2026, 12, 1), price_manwon=Decimal(100000))
        for current, sales, past, ratio, change in (
            (1, 2, 2, small, small),
            (2, 1, 2, small, "역전세 압력 높음"),
            (2, 2, 1, "고전세가율 높음", small),
            (1, 1, 1, small, small),
            (1, 0, 1, None, small),
            (1, 1, 0, small, None),
        ):
            with self.subTest(current=current, sales=sales, past=past):
                report = _type_report(85, [contract("2026-12", 90000)] * current,
                                      [sale] * sales, [Decimal(100000)] * past)
                self.assertEqual(report["comparison"]["ratio_label"], ratio)
                self.assertEqual(report["jeonse_change"]["label"], change)
        report = _type_report(85, [contract("2026-12", 60000)], [sale], [60000])
        self.assertEqual(report["comparison"]["ratio_label"], small)
        self.assertEqual(report["jeonse_change"]["change_pct"], 0)
        self.assertEqual(report["jeonse_change"]["label"], small)

    @patch("rentals.connect")
    def test_missing_rental_table_keeps_sales(self, connect):
        execute = connect.return_value.__enter__.return_value.execute
        check = MagicMock()
        check.fetchone.return_value = {"ready": False}
        execute.side_effect = [check, [dict(area=Decimal("84.96"), price_manwon=p) for p in (20000, 30000)]]
        area, = rental_report("A", 85, 6)["types"]
        self.assertIn("FROM trades", execute.call_args.args[0])
        self.assertEqual(area["sale"], {"n": 2, "median": 25000})
        self.assertEqual(area["jeonse"]["n"], 0)
        self.assertEqual(area["monthly"]["n"], 0)
        self.assertEqual(area["comparison"]["status"], "자료 부족")

    def test_lag_and_bands(self):
        rows = [contract("2026-12", 5000, 100), contract("2026-12", 10000, 80),
                contract("2026-10", 1, kind="renewal"), contract("2026-08", 4999, 45),
                contract("2026-06", 12000), contract("2026-05", 10000),
                contract("2026-04", 8000), contract("2026-01", 0, 50)]
        sale = dict(contract_date=date(2026, 12, 31), price_manwon=Decimal(20000))
        report = _type_report(84.95, rows, [sale])
        self.assertEqual(report["comparison"], dict(status="ok", ratio_pct=50,
                                                   ratio_label="소표본 참고 (거래 1건)", gap_manwon=10000))
        self.assertEqual(report["jeonse"]["n"], 3)
        self.assertEqual([b["lower"] for b in report["monthly"]["bands"]], [0, 5000, 10000])
        self.assertEqual(report["conversion"]["monthly_n"], 3)
        self.assertAlmostEqual(float(report["conversion"]["rate_pct"]), 1200 * 45 / 5001)

    def test_seven_months_and_small_samples(self):
        rows = [contract("2026-12", 5000, 100), contract("2026-08", 1, kind="renewal"),
                contract("2026-05", 10000), contract("2026-05", 9000), contract("2026-01", 0, 50)]
        report = _type_report(84.95, rows, [dict(contract_date=date(2026, 12, 1), price_manwon=20000)])
        self.assertEqual(report["comparison"], dict(status="자료 부족", ratio_pct=None, ratio_label=None, gap_manwon=None))
        self.assertEqual(report["conversion"]["monthly_n"], 1)
        self.assertEqual(report["conversion"]["jeonse_n"], 2)
        self.assertIsNone(report["conversion"]["rate_pct"])
        self.assertEqual(report["monthly"]["n"], 2)

    def test_recent_keeps_new_and_full_statistics(self):
        rows = [contract("2026-10", 1, kind="renewal")] * 12
        rows.extend(contract("2026-09", i) for i in range(1, 13))
        report = _type_report(84.95, rows, [])
        self.assertEqual(report["jeonse"]["median"], Decimal("6.5"))
        self.assertEqual(sum(r["contract_kind"] == "new" for r in report["jeonse"]["recent"]), 10)
        self.assertIsNone(report["sale"]["median"])
        self.assertIsNone(report["conversion"]["rate_pct"])

    @patch("rentals.connect")
    @patch("rentals.datetime")
    def test_route(self, clock, connect):
        app = FastAPI()
        app.include_router(router)

        async def get(query):
            messages = []

            async def receive():
                return {"type": "http.request", "body": b""}

            async def send(message):
                messages.append(message)

            path, params = query.split("?", 1)
            await app({"type": "http", "method": "GET", "headers": [], "path": path,
                       "query_string": params.encode()}, receive, send)
            return messages[0]["status"], json.loads(b"".join(m.get("body", b"") for m in messages))

        url = "/api/rentals?complex_id=A&area_group=85"
        for invalid in ("&months=3", "&area_group=0", "&complex_id=%20"):
            self.assertEqual(asyncio.run(get(url + invalid))[0], 422)
        connect.assert_not_called()
        clock.now.return_value.date.return_value = date(2026, 1, 15)
        execute = connect.return_value.__enter__.return_value.execute
        check = MagicMock()
        check.fetchone.return_value = {"ready": False}
        execute.return_value = check
        status, empty = asyncio.run(get(url))
        self.assertEqual(status, 200)
        self.assertEqual(empty["types"], [])
        self.assertEqual(empty["start_date"], "2025-08-01")
        clock.now.assert_called_once_with(KST)
        check.fetchone.return_value = {"ready": True}
        execute.side_effect = [check, [contract("2026-01", 10000)],
                               [dict(area=Decimal("84.96"), contract_date=date(2026, 1, 1), price_manwon=20000)]]
        status, report = asyncio.run(get(url + "&months=12"))
        self.assertEqual(status, 200)
        self.assertEqual(report["start_date"], "2025-02-01")
        self.assertEqual(report["end_date"], "2026-01-15")
        for call in execute.call_args_list[-2:]:
            self.assertEqual(call.args[1][:4], ("A", 85, date(2025, 2, 1), date(2026, 1, 15)))
        first, second = report["types"]
        self.assertEqual(first["area"], 84.95)
        self.assertEqual(first["jeonse"]["recent"][0]["month"], "2026-01")
        self.assertEqual(first["sale"]["n"], 0)
        self.assertEqual(second["jeonse"]["n"], 0)
        self.assertIsNone(second["comparison"]["ratio_pct"])
