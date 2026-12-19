from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from . import activity_api as api
from .activity import _success, failure


class PublicAppTests(TestCase):
    def test_range_routes_absent(self):
        from main import app

        client = TestClient(app)
        self.addCleanup(client.close)
        for method, path in (("GET", "/internal/jeonse/raw"), ("POST", "/internal/jeonse/publish"),
                             ("GET", "/internal/jeonse/range"), ("GET", "/api/jeonse/range")):
            with self.subTest(method=method, path=path):
                self.assertEqual(client.request(method, path).status_code, 404)


class ActivityApiTests(TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(api.router)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.connect = self.enterContext(patch.object(api, "connect"))
        self.model = self.enterContext(patch.object(api, "Activity")).return_value
        api.startup(self.app)
        self.connect.assert_not_called()
        self.db = self.connect.return_value.__enter__.return_value

    def test_invalid(self):
        for query in ("", "complex_id=x", "exclusive_m2=55", "complex_id=x&exclusive_m2=55&debug=1",
                      "complex_id=x&complex_id=y&exclusive_m2=55", "complex_id=+&exclusive_m2=55",
                      "complex_id=x&exclusive_m2=55&exclusive_m2=56"):
            self.assertEqual(self.client.get(api.PUBLIC + "?" + query).status_code, 422)
        for area in ("0", "1e3", "-1", "1.", "1.0000000000000000001", "1" + "&exclusive_m2=1"*64):
            self.assertEqual(self.client.get(
                api.PUBLIC + "/batch?complex_id=c&exclusive_m2=" + area).status_code, 422)
        self.connect.assert_not_called()

    def test_batch(self):
        areas = ["84.971", "84.973"] * 32
        self.model.predict_batch.return_value = [
            dict(_success(24308, a, 2, 0), score=.99, rank=1) for a in areas]
        with patch.object(api, "origin", return_value=24308):
            response = self.client.get(api.PUBLIC + "/batch",
                                       params={"complex_id": "c", "exclusive_m2": areas})
        self.assertIs(self.db.row_factory, api.tuple_row)
        self.model.predict_batch.assert_called_once_with(self.db, 24308, [("c", a) for a in areas])
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.json(), [_success(24308, a, 2, 0) for a in areas])

    def test_single(self):
        path = api.PUBLIC + "?complex_id=c&exclusive_m2=84"
        self.model.predict_batch.return_value = [dict(failure("insufficient"), score=1)]
        self.assertEqual(self.client.get(path).json(), api.public_body(failure("insufficient")))
        with patch.object(api, "origin", side_effect=[24308, 24309]):
            self.assertEqual(self.client.get(path).json(), failure("updating"))
        self.model.ensure_current.side_effect = api.Incomplete()
        self.assertEqual(self.client.get(path).json(), failure("updating"))
        with patch.object(api, "Activity", side_effect=ValueError), self.assertLogs(api.LOG):
            api.startup(self.app)
        self.assertEqual(self.client.get(path).json(), failure("unavailable"))
