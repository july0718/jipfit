"""/api/complexes needs a district and keeps each district's answer for a few minutes (no database)."""
from contextlib import contextmanager
from threading import Barrier, Event, Thread
import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

import main


class ListComplexesTests(unittest.TestCase):
    def setUp(self):
        main.clear_list_cache()
        self.addCleanup(main.clear_list_cache)
        self.had_model = hasattr(main.app.state, "model")
        if not self.had_model:
            main.app.state.model = object()
            self.addCleanup(lambda: delattr(main.app.state, "model"))

    @contextmanager
    def database(self, rows=None, error=None):
        loader = MagicMock(side_effect=error) if error else MagicMock(return_value=rows if rows is not None else [{"complex_id": "x"}])
        with patch.object(main, "connect") as connect, patch.object(main, "load_home_rows", loader):
            yield loader, connect

    def test_a_request_without_a_district_is_422(self):
        with self.database() as (loader, connect):
            with self.assertRaises(HTTPException) as caught:
                main.list_complexes(include_sort=True, district=None)
        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(caught.exception.detail, "자치구를 지정해 주세요.")
        loader.assert_not_called()
        connect.assert_not_called()

    def test_an_unsupported_district_is_still_422(self):
        with self.database() as (loader, _):
            with self.assertRaises(HTTPException) as caught:
                main.list_complexes(include_sort=True, district="부산")
        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(caught.exception.detail, "지원하지 않는 자치구입니다.")
        loader.assert_not_called()

    def test_the_same_district_is_computed_once_until_the_cache_is_cleared(self):
        with self.database() as (loader, connect):
            first = main.list_complexes(include_sort=True, district="광진구")
            second = main.list_complexes(include_sort=True, district="광진구")
            self.assertEqual(first, second)
            self.assertEqual(loader.call_count, 1)
            self.assertEqual(connect.call_count, 1)
            main.list_complexes(include_sort=False, district="광진구")
            main.list_complexes(include_sort=True, district="강서구")
            self.assertEqual(loader.call_count, 3)
            main.clear_list_cache()
            main.list_complexes(include_sort=True, district="광진구")
            self.assertEqual(loader.call_count, 4)

    def test_a_zero_lifetime_turns_the_cache_off(self):
        with self.database() as (loader, _), patch.object(main, "LIST_CACHE_SECONDS", 0):
            main.list_complexes(include_sort=True, district="광진구")
            main.list_complexes(include_sort=True, district="광진구")
        self.assertEqual(loader.call_count, 2)

    def test_an_old_answer_is_computed_again(self):
        with self.database() as (loader, _):
            main.list_complexes(include_sort=True, district="광진구")
            key = ("광진구", True)
            started, rows = main._list_cache[key]
            main._list_cache[key] = (started - main.LIST_CACHE_SECONDS - 1, rows)
            main.list_complexes(include_sort=True, district="광진구")
        self.assertEqual(loader.call_count, 2)

    def test_an_error_is_not_cached(self):
        with self.database(error=RuntimeError("boom")) as (loader, _):
            for _attempt in range(2):
                with self.assertRaises(RuntimeError):
                    main.list_complexes(include_sort=True, district="광진구")
        self.assertEqual(loader.call_count, 2)
        self.assertEqual(main._list_cache, {})

    def test_concurrent_requests_for_one_district_compute_once(self):
        workers = 4
        barrier = Barrier(workers)
        answers = []
        with self.database() as (loader, _):
            def call():
                barrier.wait()
                answers.append(main.list_complexes(include_sort=True, district="광진구"))
            threads = [Thread(target=call) for _ in range(workers)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(loader.call_count, 1)
        self.assertEqual(len(answers), workers)

    def stopping(self, passes=1):
        """An Event whose long wait, the one between two passes, stops the loop after this many passes."""
        stop, waits = Event(), []

        def wait(seconds):
            if seconds > 1:
                waits.append(seconds)
                if len(waits) == passes:
                    stop.set()
            return stop.is_set()
        stop.wait = wait
        stop.long_waits = waits
        return stop

    def test_the_background_pass_prepares_every_district_before_a_visitor_asks(self):
        with self.database() as (loader, _):
            stop = self.stopping()
            main.keep_lists_ready(stop)
            self.assertEqual(loader.call_count, len(main.DISTRICTS))
            for district in main.DISTRICTS.values():
                main.list_complexes(include_sort=True, district=district)
        self.assertEqual(loader.call_count, len(main.DISTRICTS))
        self.assertLess(stop.long_waits[0], main.LIST_CACHE_SECONDS)

    def test_the_next_pass_replaces_the_lists(self):
        with self.database() as (loader, _):
            main.keep_lists_ready(self.stopping(passes=2))
        self.assertEqual(loader.call_count, 2 * len(main.DISTRICTS))

    def test_a_request_is_answered_while_its_list_is_computed_again(self):
        with self.database() as (loader, _):
            old = main.list_complexes(include_sort=True, district="광진구")
            answers = []

            def slow(db, *, district, **_kwargs):
                if district == "광진구":
                    reader = Thread(target=lambda: answers.append(
                        main.list_complexes(include_sort=True, district=district)), daemon=True)
                    reader.start()
                    reader.join(5)
                return [{"complex_id": "new"}]
            loader.side_effect = slow
            main.keep_lists_ready(self.stopping())
            self.assertEqual(answers, [old])
            self.assertNotEqual(main.list_complexes(include_sort=True, district="광진구"), old)

    def test_forecast_averages_wait_for_every_list_and_an_approved_model(self):
        rows = [{"complex_id": "x", "predictable": True, "returns": {"12": 8.0}}]
        with self.database(rows) as (loader, _), patch.object(main, "approved_bytes") as approved:
            main.list_complexes(include_sort=True, district="광진구")
            self.assertEqual(main.forecast_averages(), {})
            main.keep_lists_ready(self.stopping())
            calls = loader.call_count
            self.assertEqual(main.forecast_averages(), dict.fromkeys(main.DISTRICTS.values(), 8.0))
            self.assertEqual(loader.call_count, calls)
            approved.side_effect = main.ModelApprovalError("x")
            self.assertEqual(main.forecast_averages(), {})

    def test_a_failed_district_keeps_the_old_list_and_the_others_go_on(self):
        with self.database() as (loader, _):
            main.list_complexes(include_sort=True, district="광진구")
            kept = main._list_cache["광진구", True]

            def flaky(db, *, district, **_kwargs):
                if district == "광진구":
                    raise RuntimeError("boom")
                return []
            loader.side_effect = flaky
            with self.assertLogs("main", "WARNING") as logs:
                main.keep_lists_ready(self.stopping())
        self.assertEqual(len(logs.output), 1)
        self.assertIs(main._list_cache["광진구", True], kept)
        self.assertEqual(len(main._list_cache), len(main.DISTRICTS))


if __name__ == "__main__":
    unittest.main()
