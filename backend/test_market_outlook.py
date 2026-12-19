import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from main import app


class MarketOutlookTests(unittest.TestCase):
    path = "/api/market/outlook-24m"

    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_public_snapshot(self):
        with patch("main.connect") as connect, patch("main.forecast") as forecast:
            response = self.client.get(self.path)
        connect.assert_not_called()
        forecast.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "month": "2024-09",
            "target_month": "2026-09",
            "model": "D_F_BOND_DEMAND_MICRO_MKT",
            "q10": 23.467783010048166,
            "q50": 45.608744857217474,
            "q90": 77.33564870056036,
            "p": 0.013451647981096847,
            "note": "참고용 · 서울 25개 구 공통 실거래 기준",
            "historical": True,
        })

    def test_get_only(self):
        for method in ("POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
            with self.subTest(method=method):
                self.assertEqual(self.client.request(method, self.path).status_code, 405)
