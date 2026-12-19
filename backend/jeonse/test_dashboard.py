from datetime import date
from decimal import Decimal
from unittest import TestCase, main
from unittest.mock import MagicMock, patch

from fastapi.encoders import jsonable_encoder
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from rental_api import router
from .dashboard import report


class DashboardTest(TestCase):
    def setUp(self):
        clock = patch("jeonse.dashboard.datetime")
        clock.start().now.return_value.date.return_value = date(2026, 1, 10)
        self.addCleanup(clock.stop)
        self.db = MagicMock()
        self.execute = self.db.cursor.return_value.__enter__.return_value.execute

    def test_exact_areas_and_windows(self):
        a, b, inactive, roster = map(Decimal, ("59.8210", "59.822", "84.99", "113.01"))
        current = dict(area=a, contract_date=date(2026, 1, 9), floor=4, deposit_manwon=6000,
                       monthly_rent_manwon=0, rental_type="jeonse", contract_kind="new")
        monthly = dict(current, monthly_rent_manwon=40, rental_type="monthly", deposit_manwon=500)
        self.execute.side_effect = [
            [{"area": x} for x in (inactive, b, a)],
            [dict(current, contract_kind="renewal", deposit_manwon=1)] * 11 +
            [current, monthly, dict(monthly, contract_kind="renewal", monthly_rent_manwon=1),
             dict(current, area=b, deposit_manwon=123),
             dict(current, contract_date=date(2023, 12, 1), deposit_manwon=8000)],
            [dict(area=a, contract_date=date(2025, 12, 1), price_manwon=10000)],
        ]
        data = jsonable_encoder(report(self.db, "단지", 60, 6, extra_areas=[roster]))
        self.db.cursor.assert_called_once_with(row_factory=dict_row)
        self.assertEqual(self.execute.call_args_list[1].args[1], (
            "단지", date(2025, 8, 1), date(2026, 1, 10), date(2023, 12, 1), date(2024, 2, 29)))
        self.assertEqual([x["exclusive_m2"] for x in data["types"]], list(map(str, (a, b, inactive, roster))))
        self.assertEqual([x["area_group"] for x in data["types"]], [60, 60, 85, 115])
        first, second, old, empty = data["types"]
        self.assertEqual(first["jeonse"]["median"], 6000)
        self.assertEqual(len(first["jeonse"]["recent"]), 11)
        self.assertEqual(first["jeonse"]["recent"][-1]["contract_kind"], "new")
        self.assertEqual(first["monthly"]["bands"][0]["median"], 40)
        self.assertEqual(len(first["monthly"]["recent"]), 2)
        self.assertEqual(first["comparison"]["ratio_pct"], 60)
        self.assertEqual(first["jeonse_change"]["change_pct"], -25)
        self.assertEqual(first["comparison"]["ratio_label"], "소표본 주의(N=1)")
        self.assertEqual(first["jeonse_change"]["label"], "소표본 주의(N=1)")
        self.assertEqual(second["jeonse"]["median"], 123)
        self.assertIsNone(second["comparison"]["ratio_label"])
        self.assertEqual(old["jeonse"]["n"], 0)
        self.assertEqual(empty["monthly"]["n"], 0)

    def test_empty_year(self):
        self.execute.side_effect = [[], [], []]
        data = report(self.db, "단지", 60, 12)
        self.assertEqual(data["start_date"], "2025-02-01")
        self.assertEqual(data["types"], [])
        with self.assertRaises(ValueError):
            report(self.db, "단지", 60, 24)

    @patch("rental_api.connect")
    def test_exact_route_with_optional_roster(self, connect):
        connect.return_value.__enter__.return_value = self.db
        app = FastAPI()
        app.include_router(router)
        self.execute.side_effect = [[], [], []] * 2
        url = "/api/rentals?complex_id=A&area_group=60&exact=true"
        with TestClient(app) as client:
            self.assertEqual(client.get(url).json()["types"], [])
            app.state.activity = MagicMock(allowed={("A", Decimal("59.8123")), ("B", Decimal("60"))})
            rows = client.get(url).json()["types"]
            self.assertEqual([row["exclusive_m2"] for row in rows], ["59.8123"])


if __name__ == "__main__":
    main()
