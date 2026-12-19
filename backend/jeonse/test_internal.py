import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from . import internal


class InternalTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(internal.app, base_url="http://127.0.0.1",
                                 client=("127.0.0.1", 50100))
        self.query = "?district=11110&aptSeq=a&area_exact=60.0001"
        self.publish = "/internal/jeonse/publish"

    @patch.object(internal.database, "connect")
    def test_local_only(self, connect):
        remote = TestClient(internal.app, base_url="http://localhost", client=("192.0.2.1", 99))
        self.assertEqual(remote.post(self.publish).status_code, 403)
        for headers in ({"Host": "outside.example"}, {"Origin": "http://localhost"},
                        {"X-Forwarded-For": "127.0.0.1"}):
            self.assertEqual(self.client.post(self.publish, headers=headers).status_code, 403)
        for path in ("/api/jeonse/range", "/openapi.json", "/docs"):
            self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get(self.publish).status_code, 405)
        self.assertEqual(self.client.post(self.publish + "?m=1").status_code, 422)
        self.assertEqual(self.client.post(self.publish, json={"m": 1}).status_code, 422)
        self.assertEqual(self.client.get(internal.RAW + self.query + "&aptSeq=b").status_code, 422)
        connect.assert_not_called()

    @patch.object(internal.app.state, "service")
    @patch.object(internal.database, "connect")
    def test_manual_issue(self, connect, service):
        service.publish.return_value = {"rows": 1}
        with self.client:
            service.publish.assert_not_called()
            response = self.client.post(self.publish)
        self.assertEqual(response.json(), {"rows": 1})
        db = connect.return_value.__enter__.return_value
        self.assertIs(db.row_factory, internal.tuple_row)
        service.publish.assert_called_once_with(db, internal.origin())

    @patch.object(internal, "run")
    def test_raw_only(self, run):
        run.return_value = dict(status="calibration_unavailable", range=None, raw=[1]*5,
                                origin_month="2026-12", unit="만원")
        raw = self.client.get(internal.RAW + self.query)
        self.assertFalse(raw.json()["calibrated"])
        self.assertEqual(raw.headers["cache-control"], "no-store")
        response = self.client.get("/internal/jeonse/range" + self.query)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("raw", response.json())
