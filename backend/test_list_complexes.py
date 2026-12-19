"""/api/complexes needs a district and keeps each district's answer for a few minutes (no database)."""
from contextlib import contextmanager
from threading import Barrier, Event, Thread
import time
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


class CachedApiTests(unittest.TestCase):
    """/api/districts and /api/performance keep their stored answers for a few minutes (no database)."""

    def setUp(self):
        main.clear_list_cache()
        self.addCleanup(main.clear_list_cache)

    @contextmanager
    def database(self, error=None):
        areas = [{"name": name, "south": 37.0, "west": 127.0, "north": 37.1, "east": 127.1} for name in main.DISTRICTS.values()]
        db = MagicMock()
        db.execute.return_value.fetchall.return_value = areas
        connect = MagicMock()
        connect.return_value.__enter__.return_value = db
        summaries = MagicMock(side_effect=error) if error else MagicMock(return_value={})
        with patch.object(main, "connect", connect), patch.object(main, "district_summaries", summaries):
            yield summaries

    @contextmanager
    def performance_data(self, fingerprint=None, flag=False):
        report = MagicMock(side_effect=lambda db, current: {"backtest": {"n": 1}, "live": {"n": 2}})
        fingerprint = fingerprint or MagicMock(return_value={"model_sha256": "a"})
        with patch.object(main, "connect"), patch.object(main, "load_performance", report), \
             patch.object(main, "model_fingerprint", fingerprint), \
             patch.object(main, "indexed_reference_enabled", MagicMock(return_value=flag)):
            yield report

    def test_districts_are_computed_once_until_the_cache_is_cleared(self):
        with self.database() as summaries:
            first = main.list_districts()
            second = main.list_districts()
            self.assertEqual(first, second)
            self.assertEqual(summaries.call_count, 1)
            main.clear_list_cache()
            main.list_districts()
            self.assertEqual(summaries.call_count, 2)
        self.assertEqual(len(first), 25)
        self.assertEqual(set(first[0]), {"code", "name", "bounds", "summary"})

    def test_a_zero_lifetime_computes_districts_every_time(self):
        with self.database() as summaries, patch.object(main, "LIST_CACHE_SECONDS", 0):
            main.list_districts()
            main.list_districts()
        self.assertEqual(summaries.call_count, 2)

    def test_an_old_districts_answer_is_computed_again(self):
        with self.database() as summaries:
            main.list_districts()
            started, value = main._list_cache["districts"]
            main._list_cache["districts"] = (started - main.LIST_CACHE_SECONDS - 1, value)
            main.list_districts()
        self.assertEqual(summaries.call_count, 2)

    def test_an_error_is_not_kept(self):
        with self.database(error=RuntimeError("boom")) as summaries:
            for _attempt in range(2):
                with self.assertRaises(RuntimeError):
                    main.list_districts()
        self.assertEqual(summaries.call_count, 2)
        self.assertNotIn("districts", main._list_cache)

    def test_concurrent_district_requests_compute_once(self):
        workers = 4
        barrier = Barrier(workers)
        answers = []
        with self.database() as summaries:
            # The computation takes long enough for every thread to be waiting on the lock meanwhile.
            summaries.side_effect = lambda db: (time.sleep(0.1), {})[1]

            def call():
                barrier.wait()
                answers.append(main.list_districts())
            threads = [Thread(target=call) for _ in range(workers)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(summaries.call_count, 1)
        self.assertEqual(len(answers), workers)

    def prepare_lists(self):
        """Every district's list, as keep_lists_ready leaves them: eight percent in twelve months each."""
        rows = [{"complex_id": "x", "predictable": True, "returns": {"12": 8.0}}]
        for name in main.DISTRICTS.values():
            main._list_cache[name, True] = (time.monotonic(), rows)

    def test_the_forecast_averages_are_read_on_every_request_while_the_database_part_is_kept(self):
        summaries = MagicMock(return_value={name: {"households": 1} for name in main.DISTRICTS.values()})
        with self.database(), patch.object(main, "district_summaries", summaries), \
                patch.object(main, "approved_bytes"):
            before = main.list_districts()
            self.prepare_lists()
            after = main.list_districts()
        self.assertEqual({row["summary"]["forecast_return_12m"] for row in before}, {None})
        self.assertEqual({row["summary"]["forecast_return_12m"] for row in after}, {8.0})
        self.assertEqual(summaries.call_count, 1)

    def test_a_failed_model_approval_hides_the_averages_even_when_the_database_part_is_kept(self):
        summaries = MagicMock(return_value={name: {"households": 1} for name in main.DISTRICTS.values()})
        with self.database(), patch.object(main, "district_summaries", summaries), \
                patch.object(main, "approved_bytes") as approved:
            self.prepare_lists()
            ready = main.list_districts()
            approved.side_effect = main.ModelApprovalError("no")
            failed = main.list_districts()
        self.assertEqual({row["summary"]["forecast_return_12m"] for row in ready}, {8.0})
        self.assertEqual({row["summary"]["forecast_return_12m"] for row in failed}, {None})
        self.assertEqual(summaries.call_count, 1)

    def test_performance_keeps_the_aggregates_but_reads_the_model_every_time(self):
        fingerprint = MagicMock(side_effect=[{"model_sha256": "a"}, {"model_sha256": "b"}])
        with self.performance_data(fingerprint, flag=True) as report:
            first = main.performance()
            with patch.object(main, "indexed_reference_enabled", MagicMock(return_value=False)):
                second = main.performance()
        self.assertEqual(report.call_count, 1)
        self.assertEqual(list(first), ["backtest", "live", "current_model"])
        self.assertEqual(first["current_model"], {"model_sha256": "a", "indexed_reference": True})
        self.assertEqual(second["current_model"], {"model_sha256": "b", "indexed_reference": False})

    def test_performance_fails_on_a_bad_approval_even_when_the_aggregates_are_kept(self):
        with self.performance_data() as report:
            main.performance()
            with patch.object(main, "model_fingerprint", MagicMock(side_effect=main.ModelApprovalError("no"))):
                with self.assertRaises(main.ModelApprovalError):
                    main.performance()
        self.assertEqual(report.call_count, 1)


if __name__ == "__main__":
    unittest.main()
