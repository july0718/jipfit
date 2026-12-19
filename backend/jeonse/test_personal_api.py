import os
from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from . import personal_api as api


class Contracts(TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(api.router)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.enterContext(patch.dict(os.environ, {api.FLAG: "true"}))
        self.predict = self.enterContext(patch.object(api, "predict"))
        self.connect = self.enterContext(patch.object(api, "connect"))
        self.pair = dict(complex_id="abc", area="59.123")

    def badges(self, *items):
        return self.client.post(api.BASE + "/activity", json={"items": items})

    def test_closed_by_default_and_comparisons_available(self):
        del os.environ[api.FLAG]
        self.assertEqual(self.badges(self.pair).status_code, 404)
        self.predict.assert_not_called()
        self.connect.assert_not_called()
        with (patch.object(api, "origin", return_value=2026 * 12 + 8),
              patch.object(api.personal, "search", return_value={"items": [], "total": 0}),
              patch.object(api.personal, "renewal", return_value={"scenario": 105, "items": []})):
            config = self.client.get(api.BASE + "/config")
            self.assertEqual(config.headers["Cache-Control"], "no-store")
            self.assertEqual(config.json(), {"enabled": False, "origin_month": "2026-09"})
            self.assertEqual(self.client.post(api.BASE + "/search", json=dict(
                district="송파구", budget=100, low=50, high=80)).json(), {"items": [], "total": 0})
            self.assertEqual(self.client.post(api.BASE + "/renewal", json=dict(
                self.pair, district="송파구", deposit=100)).json(), {"scenario": 105, "items": []})

    def test_insufficient_without_private_fields(self):
        self.predict.return_value = [dict(status="insufficient", grade=None,
                                          zero_active_notice=False, score=99)]
        self.assertEqual(self.badges(self.pair).json(), [
            dict(self.pair, grade=None, zero_active_notice=False, zero_active_message=None)])
        self.assertEqual(self.predict.call_args.args[1], [("abc", "59.123")])

    def test_rollback_in_flight(self):
        def revoke(*args):
            os.environ[api.FLAG] = "false"
            return [dict(status="insufficient")]
        self.predict.side_effect = revoke
        self.assertEqual(self.badges(self.pair).status_code, 404)

    def test_unavailable_and_mismatch(self):
        for result in ([], [dict(status="unavailable")], [dict(status="ok", exclusive_m2="59")]):
            self.predict.return_value = result
            self.assertEqual(self.badges(self.pair).status_code, 503)

    def test_input_limits(self):
        for area in (59.123, "5e1", "-1", "0"):
            self.assertEqual(self.badges(dict(self.pair, area=area)).status_code, 422)
        self.assertEqual(self.badges(*([self.pair] * 65)).status_code, 422)
        self.assertEqual(self.client.post(api.BASE + "/search", json=dict(
            district="송파구", budget=1, low=50, high=80, sort="AI")).status_code, 422)
        self.predict.assert_not_called()
        self.connect.assert_not_called()
