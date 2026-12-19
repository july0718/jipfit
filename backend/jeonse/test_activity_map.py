from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from threading import Event, Lock
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np
import pandas as pd
from fastapi import FastAPI
from fastapi.testclient import TestClient

from . import activity as service, activity_api as api

PATH = api.PUBLIC + "/map"
SUMMARY = PATH + "/summary"
T = 24308


def item(cid="a", group=60):
    return dict(complex_id=cid, area_group=group)


class ActivityMapTests(TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(api.router)
        self.client = self.enterContext(TestClient(self.app))
        self.client.headers["X-Jipfit-Action"] = "1"
        self.connect = self.enterContext(patch.object(api, "connect"))
        self.origin = self.enterContext(patch.object(api, "origin", return_value=T))
        self.model = self.app.state.activity = service.Activity.__new__(service.Activity)
        self.model._edition = service.Edition(T, "private", None, {}, frozenset(), {})
        self.model.ensure_current = Mock()
        self.model.predict_batch = Mock(return_value=[])
        self.model.area_index = {}

    def post(self, items, status=200):
        response = self.client.post(PATH, json={"items": items})
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.headers["cache-control"], "no-store")
        if status != 200:
            self.assertNotIn("x-jipfit-edition", response.headers)
            self.assertNotIn("private", response.text)
        return response

    def test_invalid_requests(self):
        for items in ([], None, {}, [item(), item()], [item(str(i)) for i in range(65)],
                      [item(" ")], [item("x"*257)], [item(1)], [dict(item(), score=1)],
                      [item(group=True)], [item(group=60.0)], [item(group="60")],
                      [item(group=0)], [item(group=-1)], [{}]):
            self.post(items, 422)
        for content in ("", "{", '{"items":[],"private":1}'):
            response = self.client.post(PATH, content=content, headers={"Content-Type": "application/json"})
            self.assertEqual(response.status_code, 422)
            self.assertNotIn("private", response.text)
        self.assertEqual(self.client.post(PATH, content="{}").status_code, 422)
        self.assertEqual(self.client.post(PATH + "?debug=1", json={"items": [item()]}).status_code, 422)
        self.assertEqual(self.client.get(PATH).status_code, 405)
        self.connect.assert_not_called()

    def test_order_precision_and_public_fields(self):
        exact = "59.960000000000000001"
        self.model.area_index = service._area_index([
            ("a", Decimal(exact)), ("a", Decimal("59.8")), ("b", Decimal("82.5"))])
        self.model.predict_batch.return_value = [
            service.failure("insufficient"), service._success(T, "59.8", 1, 1),
            dict(service._success(T, exact, 2, 0), rank=4, score=1, JP8="private", cuts=[1],
                 probability=1, zero_active_message="private")]
        items = [item("b", 80), item("absent"), item(), item("a", 65)]
        response = self.post(items)
        self.assertEqual(response.json(), dict(origin_month="2025-09", items=[
            dict(items[0], areas=[]), dict(items[1], areas=[]), dict(items[2], areas=[
                dict(exclusive_m2="59.8", grade="보통", zero_active_notice=False),
                dict(exclusive_m2=exact, grade="활발", zero_active_notice=True,
                     zero_active_message=service.NOTICE)]), dict(items[3], areas=[])]))
        db = self.connect.return_value.__enter__.return_value
        self.model.ensure_current.assert_called_once_with(db, T, wait_for_map=True)
        self.model.predict_batch.assert_called_once_with(
            db, T, [("b", "82.5"), ("a", "59.8"), ("a", exact)])
        edition = self.model._edition
        token = response.headers["x-jipfit-edition"]
        self.assertRegex(token, "^[a-f0-9]{32}$")
        self.assertEqual(token, replace(edition).public_id)
        self.assertNotEqual(token, replace(edition, revision="new").public_id)
        self.assertNotEqual(token, replace(edition, t=T+1).public_id)

    def test_expansion_limit(self):
        items = [item(str(i)) for i in range(64)]
        self.model.area_index = {(str(i), 60): ("60",) for i in range(64)}
        self.model.area_index["0", 60] = ("59", "60")
        self.post(items, 413)
        self.model.area_index["0", 60] = tuple(str(i) for i in range(65))
        self.post(items[:1], 413)
        self.model.ensure_current.assert_not_called()
        self.model.predict_batch.assert_not_called()
        self.model.area_index["0", 60] = ("60",)
        self.model.predict_batch.return_value = [service.failure("insufficient")] * 64
        self.assertEqual(len(self.post(items).json()["items"]), 64)

    def test_failure_is_never_empty_success(self):
        self.model.area_index = {("a", 60): ("60",)}
        with self.assertLogs(api.LOG):
            for status in ("updating", "unavailable"):
                self.model.predict_batch.return_value = [service.failure(status)]
                self.post([item()], 503)
            self.model.predict_batch.return_value = [service._success(T, "60", 0, 1)]
            self.origin.side_effect = [T, T+1]
            self.post([item()], 503)
            self.origin.side_effect = None

            def swap(*args):
                self.model._edition = replace(self.model._edition, revision="new")
                return [service.failure("insufficient")]

            self.model.predict_batch.side_effect = swap
            self.post([item()], 503)
            self.connect.side_effect = RuntimeError("private")
            self.post([item()], 503)
            self.app.state.activity = None
            self.post([item()], 503)

    def test_post_guards(self):
        headers = {"Content-Type": "application/json"}
        for content in (b"x" * (api.MAP_BODY_LIMIT + 1), iter([b" " * api.MAP_BODY_LIMIT, b"x"])):
            response = self.client.post(PATH, content=content, headers=headers)
            self.assertEqual(response.status_code, 413)
            self.assertEqual(response.headers["cache-control"], "no-store")
        self.client.headers["X-Jipfit-Action"] = "0"
        self.post([item()], 403)
        del self.client.headers["X-Jipfit-Action"]
        self.post([item()], 403)
        self.connect.assert_not_called()

    def test_map_waits_once_for_cold_start(self):
        model = self.model
        del model.ensure_current
        edition, model._edition = model._edition, None
        model._lock = Lock()
        model._map_waiter = Lock()
        started, waiting = Event(), Event()

        def refresh(db, t):
            started.set()
            self.assertTrue(waiting.wait(3))
            model._edition = edition

        model._refresh = Mock(side_effect=refresh)
        lock = model._lock

        def acquire(**kwargs):
            if "timeout" in kwargs:
                waiting.set()
            return lock.acquire(**kwargs)

        model._lock = Mock(wraps=lock)
        model._lock.acquire.side_effect = acquire
        with (patch.object(service.features, "revision", return_value=edition.revision) as revision,
              ThreadPoolExecutor(max_workers=2) as pool):
            first = pool.submit(model.predict_map, None, T, [("a", 60)])
            self.assertTrue(started.wait(3))
            with self.assertRaises(api.Incomplete):
                model.ensure_current(None, T)
            second = pool.submit(model.predict_map, None, T, [("b", 60)])
            self.assertEqual(first.result()[0], second.result()[0])
            model._refresh.assert_called_once()
            revision.assert_called_once_with(None, T)

    def test_map_wait_is_bounded(self):
        model = self.model
        del model.ensure_current
        model._edition = None
        model._lock = Mock()
        model._lock.acquire.return_value = False
        model._map_waiter = Lock()
        with model._map_waiter:
            with self.assertRaises(api.Incomplete):
                model.predict_map(None, T, [("a", 60)])
        model._lock.acquire.assert_called_once_with(blocking=False)
        with self.assertLogs(api.LOG):
            self.post([item()], 503)
        model._lock.acquire.assert_called_with(timeout=20)
        self.assertFalse(model._map_waiter.locked())
        model.predict_batch.assert_not_called()

    def test_summary_guards_and_failure(self):
        for body in ([], None, {"items": []}, {"score": 1}):
            self.assertEqual(self.client.post(SUMMARY, json=body).status_code, 422)
        self.assertEqual(self.client.post(SUMMARY + "?debug=1", json={}).status_code, 422)
        self.assertEqual(self.client.post(SUMMARY, content="{}").status_code, 422)
        self.assertEqual(self.client.get(SUMMARY).status_code, 405)
        self.assertEqual(self.client.post(SUMMARY, json={}, headers={"X-Jipfit-Action": "0"}).status_code, 403)
        self.connect.assert_not_called()
        with self.assertLogs(api.LOG):
            self.connect.side_effect = RuntimeError("private")
            response = self.client.post(SUMMARY, json={})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("x-jipfit-edition", response.headers)
            self.assertNotIn("private", response.text)

    def test_warmup_preserves_model_for_retry(self):
        self.model.ensure_current.side_effect = api.Incomplete()
        with self.assertLogs(api.LOG):
            api.warmup(self.app)
        self.assertIs(self.app.state.activity, self.model)
        self.model.ensure_current.side_effect = None
        api.warmup(self.app)
        self.assertEqual(self.model.ensure_current.call_count, 2)

    def test_summary_reuses_only_current_public_areas(self):
        model = self.model
        del model.ensure_current
        model._lock, model._map_waiter = Lock(), Lock()
        model.meta, model._provenance = {"m": T}, {}
        model._edition = None
        exact = "59.960000000000000001"
        model.allowed = {("a", Decimal(area)): ("d", "apt", Decimal(area))
                         for area in ("59.8", exact, "85")}
        frame = pd.DataFrame(model.allowed.values(), columns=service.KEY)
        frame["x_k"] = [1, 0, 2]
        model.score = Mock(return_value=(frame[["x_k"]], np.array([.1, .9, .5])))
        visible = set(list(model.allowed)[:2])
        db = self.connect.return_value.__enter__.return_value
        fetch = db.execute.return_value.fetchone
        fetch.return_value = ("db", 1, None, None, "start", "user", "1:1:", None, False)
        with (patch.object(service.features, "revision", return_value="private") as rev,
              patch.object(service.features, "build", return_value=frame) as build,
              patch.object(service, "_eligible", return_value=visible) as eligible):
            first = self.client.post(SUMMARY, json={})
            self.assertEqual(first.headers["cache-control"], "no-store")
            self.assertEqual(first.headers["x-jipfit-edition"], model._edition.public_id)
            self.assertEqual(first.json(), dict(origin_month="2025-09", items=[dict(item(), areas=[
                dict(exclusive_m2="59.8", grade="희소", zero_active_notice=False),
                dict(exclusive_m2=exact, grade="활발", zero_active_notice=True,
                     zero_active_message=service.NOTICE)])]))
            self.assertEqual(self.client.post(SUMMARY, json={}).content, first.content)
            build.assert_called_once()
            eligible.assert_called_once()
            for snapshot, calls in [("1:3:1,2", 2), ("1:3:1,2", 3), ("3:3:", 4), ("3:3:", 4)]:
                fetch.return_value = ("db", 1, None, None, "start", "user", snapshot, None, False)
                self.assertEqual(self.client.post(SUMMARY, json={}).content, first.content)
                self.assertEqual(eligible.call_count, calls)
            fetch.return_value = ("other", 2, None, None, "start", "user", "3:3:", None, False)
            self.assertEqual(self.client.post(SUMMARY, json={}).content, first.content)
            self.assertEqual(eligible.call_count, 5)
            rev.return_value = "new"
            second = self.client.post(SUMMARY, json={})
            self.assertNotEqual(first.headers["x-jipfit-edition"], second.headers["x-jipfit-edition"])
            self.assertEqual(build.call_count, 2)
            visible.clear()
            fetch.return_value = ("other", 2, None, None, "start", "user", "4:4:", None, False)
            self.assertEqual(self.client.post(SUMMARY, json={}).json()["items"], [])
            self.assertEqual(build.call_count, 3)
            with self.assertLogs(api.LOG):
                self.origin.side_effect = [T, T+1]
                self.assertEqual(self.client.post(SUMMARY, json={}).status_code, 503)
                self.origin.side_effect = None
                rev.side_effect = ["new", "changed"]
                self.assertEqual(self.client.post(SUMMARY, json={}).status_code, 503)

    def test_live_map_matches_detail(self):
        model = self.app.state.activity = service.Activity()
        self.assertEqual(max(map(len, model.area_index.values())), 11)
        selected = {}
        for (cid, area), key in model.allowed.items():
            selected.setdefault(cid, key)
            if len(selected) == 2:
                break
        frame = pd.DataFrame(selected.values(), columns=service.KEY)
        frame.insert(2, "area", frame.exact_area.astype(float))
        for col in model.meta["features"]:
            frame[col] = np.array([1, 2], dtype=model.meta["dtypes"][col])
        with (patch.object(service.features, "revision", return_value="private"),
              patch.object(service, "_idle_snapshot", return_value=None),
              patch.object(service.features, "build", return_value=frame) as build,
              patch.object(service, "_eligible", side_effect=lambda db, candidates: set(candidates))):
            model.refresh(None, T)
            build.reset_mock()
            items = [item(cid, service.display(key[2])[0]) for cid, key in selected.items()]
            results = self.post(items).json()["items"]
            summary = self.client.post(SUMMARY, json={}).json()["items"]
            self.assertCountEqual(summary, results)
            build.assert_called_once()
            self.assertEqual(len(build.call_args.kwargs["apartments"]), 2)
            for result, (cid, key) in zip(results, selected.items(), strict=True):
                detail = self.client.get(api.PUBLIC, params={
                    "complex_id": cid, "exclusive_m2": format(key[2], "f")}).json()
                self.assertEqual(detail["status"], "ok")
                self.assertEqual(result["areas"], [api._map_area(detail)])
