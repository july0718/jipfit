from hashlib import sha256
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch

import inference
from public_forecast import PUBLIC_HORIZONS, public_prediction, public_rows


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        import forecast_tracking

        self.tracking = forecast_tracking
        for cached in (forecast_tracking._cached_model, inference.model_fingerprint):
            cached.cache_clear()
            self.addCleanup(cached.cache_clear)

    def test_verified_payload_only_and_warm_cache_rejection(self):
        content = inference.MODEL_PATH.read_bytes()
        with patch.object(inference.joblib, "load", wraps=inference.joblib.load) as load:
            inference.load_model()
            self.assertEqual(inference.model_fingerprint(), inference.APPROVED_MODEL)
            self.assertIs(self.tracking.production_model(), self.tracking.production_model())
            for call in load.call_args_list:
                self.assertIsInstance(call.args[0], BytesIO)
                self.assertEqual(call.args[0].getvalue(), content)
        with patch.object(inference, "MODEL_PATH") as model:
            model.read_bytes.return_value = content + b"x"
            self.refused()

    def refused(self):
        with patch.object(inference.joblib, "load") as load, \
             patch.object(self.tracking.psycopg, "connect") as connect, patch("builtins.print"):
            for read in (inference.load_model, inference.model_fingerprint, self.tracking.production_model):
                with self.assertRaises(inference.ModelApprovalError):
                    read()
            self.assertEqual(self.tracking.snapshot_forecasts(), ["forecast:snapshot"])
            load.assert_not_called()
            connect.assert_not_called()

    def test_missing_or_swapped_approval(self):
        wrong = b"wrong"
        swapped = dict(inference.APPROVED_MODEL, sha256=sha256(wrong).hexdigest())
        with patch.object(inference, "MANIFEST_PATH") as manifest:
            for value in ("{", "{}", json.dumps({"current": swapped})):
                manifest.read_text.return_value = value
                self.refused()
            with patch.object(inference, "MODEL_PATH") as model:
                model.read_bytes.return_value = wrong
                self.refused()
        with patch.object(inference, "APPROVED_MODEL", None):
            self.refused()

    def test_updater_preserves_existing_long_records(self):
        db = Mock()
        with patch.object(self.tracking.psycopg, "connect") as connect, \
             patch.object(self.tracking, "save_snapshots") as save, patch("builtins.print"):
            connect.return_value.__enter__.return_value = db
            db.execute.return_value.fetchone.return_value = (1,)
            self.assertEqual(self.tracking.snapshot_forecasts(), ["forecast:snapshot"])
            save.assert_not_called()


class PublicTests(unittest.TestCase):
    def test_explain_only_served_months_and_preserve_research(self):
        items = [{"months": h, "n": 24} for h in (3, 6, 12, 24, 36, 48, 60)]
        result = {"forecasts": items, "explanation": {"horizons": items}}
        public = public_prediction(result)
        self.assertEqual(public["forecasts"], items[:3])
        self.assertEqual(public["explanation"]["horizons"], items[:3])
        self.assertEqual(len(items), 7)
        sparse = public_prediction(dict(result, forecasts=items[:1]))
        self.assertEqual(sparse["explanation"]["horizons"], items[:1])

    def test_cached_maps(self):
        from main import _list_cache, list_complexes
        import time

        values = {3: 24, "6": 36, 12: 48, 24: 1, "36": 2, 48: 3, 60: 4}
        rows = [{"returns": values, "sort_returns": values}]
        expected = {3: 24, "6": 36, 12: 48}
        with patch.dict(_list_cache, {("광진구", True): (time.monotonic(), rows)}), \
             patch("main.LIST_CACHE_SECONDS", 300), patch("main.connect", side_effect=AssertionError):
            self.assertEqual(list_complexes(True, "광진구"), [{"returns": expected, "sort_returns": expected}])
        self.assertEqual(len(values), 7)
        self.assertEqual(PUBLIC_HORIZONS, (3, 6, 12))
        self.assertEqual(public_rows([]), [])

    def test_predict_endpoint_filters_injected_research_output(self):
        import main

        mixed = [{"months": h} for h in (3, 6, 12, 24, 36, 48, 60)]
        with patch.object(main.app.state, "model", object(), create=True), patch("main.connect") as connect, \
             patch("main.unservable", return_value=False), \
             patch("main.forecast", return_value={"forecasts": mixed}), \
             patch("main.explanation", return_value={"horizons": mixed}):
            connect.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = {"month": "2026-12"}
            result = main.predict("test", 85, None)
        self.assertEqual(result["forecasts"], mixed[:3])
        self.assertEqual(result["explanation"]["horizons"], mixed[:3])

    def test_public_groups_only_change_the_display_contract(self):
        items = [{"months": h, "horizon_group": "short"} for h in (3, 6, 12, 24)]
        result = public_prediction({"forecasts": items})
        self.assertEqual([f["horizon_group"] for f in result["forecasts"]], ["short", "mid", "mid"])
        self.assertEqual(items[1]["horizon_group"], "short")

    def test_default_origin_cannot_precede_training_cutoff(self):
        import main

        with patch("main.connect") as connect, patch("main.forecast") as forecast:
            connect.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = {"month": "2026-11"}
            with self.assertRaises(main.HTTPException) as error:
                main.predict("test", 85, None)
            self.assertEqual(error.exception.status_code, 404)
            forecast.assert_not_called()

    def test_list_and_snapshot_exclude_early_origin(self):
        import complex_list
        import forecast_tracking
        from test_unserved_rows import CID_OK, CID_EMPTY, HomeDB, RecordingDB, home, model_input

        model = inference.load_model()
        self.assertEqual(model.serving_cutoff, "2026-12")
        old = model_input(CID_EMPTY, 100)
        current = dict(model_input(CID_OK, 100), month="2026-12")
        homes = [dict(home(r["complex_id"]), input_month=r["month"]) for r in (old, current)]
        with patch("complex_list.servable", side_effect=lambda m, rows: rows), \
             patch("complex_list.predict_growth", return_value=[[0, 0, 0]]) as growth:
            listed = complex_list.load_home_rows(HomeDB(homes, [old, current]), model=model)
            growth.assert_called_once_with(model, [current])
            self.assertFalse(listed[0]["predictable"])
            self.assertEqual(listed[0]["sort_returns"], {})
            self.assertEqual(list(listed[1]["returns"]), [3, 6, 12])
        db = RecordingDB([old])
        with patch("forecast_tracking.forecast_many", return_value=[]) as forecasts:
            self.assertEqual(forecast_tracking.save_snapshots(db, model, inference.APPROVED_MODEL), 0)
            forecasts.assert_called_once_with(model, [])
            self.assertFalse(any(rows for _, rows in db.statements))

    def test_account_hides_old_comparisons_and_still_allows_deletion(self):
        import account_api
        import accounts

        mixed = [{"months": h} for h in (3, 6, 12, 24, 36, 48, 60)]
        with patch("account_api.connect") as connect, patch("account_api.member", return_value={"id": 1, "username": "u"}):
            db = connect.return_value.__enter__.return_value
            db.execute.return_value.fetchall.return_value = mixed
            db.execute.return_value.fetchone.return_value = None
            profile = accounts.profile(db, {"id": 1, "username": "u"})
            for key in ("comparisons", "comparison_lists"):
                self.assertEqual(profile[key], mixed[:3])
            for h in (24, 36, 48, 60):
                pair = account_api.Comparison(left_id="a", right_id="b", left_area=85, right_area=85, months=h)
                group = account_api.ComparisonList(name="test", months=h,
                    items=[{"complex_id": cid, "area_group": 85} for cid in ("a", "b")])
                for fn, body in ((account_api.comparison, pair), (account_api.save_comparison_list, group)):
                    with self.assertRaises(account_api.HTTPException) as error:
                        fn(body, None)
                    self.assertEqual(error.exception.status_code, 422)
                pair.save = False
                db.execute.reset_mock()
                account_api.comparison(pair, None)
                self.assertIn("DELETE FROM saved_comparisons", db.execute.call_args_list[0].args[0])
