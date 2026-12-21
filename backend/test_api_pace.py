"""K-apt and rent trades share the lifecycle call pacing (lifecycle_check.sources.paced_call).

Pace.wait and the pause after a refusal are replaced, so no test waits and no API is called.
"""
import io
import json
import os
import unittest
from http.client import RemoteDisconnected
from unittest.mock import patch
from urllib.error import HTTPError, URLError

# Installs the psycopg stand-in when the package is missing, so it must be imported first.
import test_lifecycle_check  # noqa: F401

import automatic_metadata as am
from lifecycle_check import sources

SETTINGS = ("JIPFIT_LIFECYCLE_RATE", "JIPFIT_LIFECYCLE_RATE_MIN")


class KaptIntervalTests(unittest.TestCase):
    def test_shared_interval_including_429_retry(self):
        now = 0.0
        times = []

        def sleep(seconds):
            nonlocal now
            now += seconds

        def send():
            times.append(now)
            if len(times) == 2:
                raise HTTPError("u", 429, "", {}, None)

        with patch.dict(sources._paces, clear=True), patch.dict(os.environ, dict.fromkeys(SETTINGS, "4")), \
                patch.object(sources.time, "monotonic", side_effect=lambda: now), \
                patch.object(sources.time, "sleep", side_effect=sleep):
            listing, detail = "AptListService4", "AptBasisInfoServiceV5"
            pace = sources.api_pace(listing)
            self.assertIs(pace, sources.api_pace(detail))
            self.assertEqual((pace.limit, pace.floor), (1.0, 1.0))
            for name in (listing, detail, listing):
                sources.paced_call(name, send, am.kapt_throttled)
        self.assertEqual(times, [0, 1, 6, 7])


class PacedCallTests(unittest.TestCase):
    def setUp(self):
        for patcher in (patch.object(sources.Pace, "wait", lambda self: None),
                        patch.object(sources.time, "sleep"),
                        patch.dict(sources._paces, clear=True),
                        patch.dict(os.environ, {name: "" for name in SETTINGS})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_other_apis_take_the_lifecycle_settings(self):
        with patch.dict(os.environ, {"JIPFIT_LIFECYCLE_RATE": "4", "JIPFIT_LIFECYCLE_RATE_MIN": "0.5"}):
            pace = sources.api_pace("RentService")
        self.assertEqual((pace.limit, pace.floor, pace.rate), (4.0, 0.5, 4.0))
        self.assertIs(sources.api_pace("RentService"), pace)
        # The lifecycle APIs are still made although another API came first.
        self.assertIn(sources.api_of(next(iter(sources.SERVICES))), sources.paces())

    def test_a_refusal_for_speed_halves_the_rate_and_asks_again(self):
        answers = [RuntimeError("slow down"), RuntimeError("slow down"), "ok"]

        def send():
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        self.assertEqual(sources.paced_call("X", send, lambda exc: str(exc) == "slow down"), "ok")
        self.assertEqual(sources.api_pace("X").rate, 1.0)  # 2 -> 1, and never below the minimum of 1.

    def test_other_errors_are_raised_at_once(self):
        calls = []

        def send():
            calls.append(1)
            raise ValueError("broken")

        with self.assertRaises(ValueError):
            sources.paced_call("X", send, lambda exc: False)
        self.assertEqual((len(calls), sources.api_pace("X").rate), (1, 2.0))


def portal(code):
    return io.BytesIO(json.dumps({"OpenAPI_ServiceResponse": {"cmmMsgHeader": {"returnReasonCode": code}}}).encode())


def ok():
    return io.BytesIO(json.dumps({"response": {"header": {"resultCode": "00"}, "body": {"item": {}}}}).encode())


class KaptTests(PacedCallTests):
    def run_refresh(self, answers, district_sizes):
        now = 0.0
        waits = []
        detail = "AptBasisInfoServiceV5/getAphusBassInfoV5"
        listing = "AptListService4/getSigunguAptList4"

        def sleep(seconds):
            nonlocal now
            waits.append((request.call_count, seconds))
            now += seconds

        def district_refresh(month, key, district):
            nonlocal now
            for index in range(district_sizes[district]):
                try:
                    am.kapt_body(listing if district and not index else detail, key)
                except am.KaptPortalError:
                    now += 2  # Time spent deferring the failed request.

        with patch.object(am, "urlopen", side_effect=answers) as request, \
                patch.object(am, "refresh_kapt_district", district_refresh), \
                patch.object(am.time, "monotonic", side_effect=lambda: now), \
                patch.object(am.time, "sleep", side_effect=sleep), patch("builtins.print"):
            am.refresh_kapt(am.date(2026, 12, 1), "k", range(len(district_sizes)))
        self.assertEqual(request.call_count, len(answers))
        return waits

    def test_portal_04_waits_before_next_request_across_districts_and_services(self):
        answers = [portal("04") for _ in range(20)] + [ok()]
        self.assertEqual(self.run_refresh(answers, [9] + [1] * 12), [(10, 298), (20, 298)])
        self.assertEqual(sources.api_pace("AptBasisInfoServiceV5").rate, 1.0)

    def test_portal_04_no_final_wait_or_carryover(self):
        for count in (9, 10, 1):
            self.assertEqual(self.run_refresh([portal("04") for _ in range(count)], [count]), [])

    def test_portal_04_streak_resets_on_other_responses_including_retried_429(self):
        for answer in (ok(), portal("22"), HTTPError("u", 429, "", {}, io.BytesIO())):
            answers = [portal("04") for _ in range(9)] + [answer, portal("04"), ok()]
            retry = isinstance(answer, HTTPError)
            self.assertEqual(self.run_refresh(answers, [11 if retry else 12]), [(10, 1.2)] if retry else [])

    def test_mixed_04_waits_only_at_twenty_then_clears_window(self):
        answers = [item for _ in range(10) for item in (portal("04"), ok())]
        answers += [portal("04") for _ in range(9)] + [ok()]
        self.assertEqual(self.run_refresh(answers, [12, 8, 10]), [(20, 300)])

    def test_nine_in_twenty_then_tenth_enters_window(self):
        answers = [ok()] + [item for _ in range(9) for item in (portal("04"), ok())]
        answers += [portal("22"), portal("04"), ok()]
        self.assertEqual(self.run_refresh(answers, [22]), [(21, 298)])

    def test_old_04_leaves_window(self):
        answers = [item for _ in range(9) for item in (portal("04"), ok())]
        answers += [ok(), ok(), portal("04"), ok()]
        self.assertEqual(self.run_refresh(answers, [22]), [])

    def test_twentieth_response_429_waits_before_retry(self):
        answers = [item for _ in range(9) for item in (portal("04"), ok())]
        answers += [portal("04"), HTTPError("u", 429, "", {}, None), ok()]
        waits = self.run_refresh(answers, [19, 1])
        self.assertEqual(waits, [(20, 1.2), (20, 298.8)])

    def ask(self, *answers):
        queue = list(answers)
        calls = []

        def urlopen(request, timeout=None):
            calls.append(request)
            answer = queue.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with patch.object(am, "urlopen", urlopen), patch("builtins.print"):
            try:
                return am.kapt_detail("k", "A1"), len(calls)
            except Exception as exc:
                return exc, len(calls)

    def test_detail_retries_disconnect_once(self):
        for error in (RemoteDisconnected(), URLError(RemoteDisconnected())):
            with self.subTest(error=type(error)), patch.object(am.time, "sleep") as sleep:
                self.assertEqual(self.ask(error, ok()), ({"item": {}}, 2))
                sleep.assert_called_once_with(3)

    def test_other_url_error_does_not_retry(self):
        error = URLError(TimeoutError())
        self.assertEqual(self.ask(error), (error, 1))
        with patch.object(am, "urlopen", side_effect=error) as send:
            with self.assertRaises(URLError):
                am.kapt_listing("11110", "k")
            send.assert_called_once()
        sources.time.sleep.assert_not_called()

    def test_listing_retries_only_the_disconnected_page(self):
        first = {"totalCount": 2, "items": [{"kaptCode": "A1"}]}
        last = {"totalCount": 2, "items": [{"kaptCode": "A2"}]}
        for error in (RemoteDisconnected(), URLError(RemoteDisconnected())):
            with self.subTest(error=type(error)), patch.object(am.time, "sleep") as sleep, \
                    patch.object(am, "kapt_body", side_effect=[first, error, last]) as send:
                self.assertEqual(am.kapt_listing("11470", "k")[0], ["A1", "A2"])
                self.assertEqual([c.kwargs["pageNo"] for c in send.call_args_list], [1, 2, 2])
                self.assertEqual(send.call_args_list[1], send.call_args_list[2])
                sleep.assert_called_once_with(3)

    def test_listing_repeated_disconnect_defers_district_and_continues(self):
        with patch.object(am.psycopg, "connect") as connect, patch("builtins.print"), \
                patch.object(am, "read_json", side_effect=[
                    RemoteDisconnected(), RemoteDisconnected(), HTTPError("u", 401, "", {}, io.BytesIO())
                ]) as send:
            connect.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = None
            with self.assertRaises(am.KaptAuthenticationError):
                am.refresh_kapt(am.date(2026, 12, 1), "k", ["11470", "11500"])
        self.assertEqual([c.args[1]["sigunguCode"] for c in send.call_args_list], ["11470", "11470", "11500"])
        sources.time.sleep.assert_called_once_with(3)

    def test_repeated_disconnect_defers_only_first_code_then_checks_next(self):
        with patch.object(am.psycopg, "connect") as connect, \
                patch.object(am, "kapt_listing", return_value=(["A1", "A2"], {})), \
                patch.object(am, "defer_kapt_detail") as defer, patch("builtins.print"), \
                patch.object(am, "read_json", side_effect=[
                    RemoteDisconnected(), RemoteDisconnected(), HTTPError("u", 401, "", {}, io.BytesIO())
                ]) as send:
            db = connect.return_value.__enter__.return_value
            db.execute.return_value.fetchone.return_value = None
            db.execute.return_value.fetchall.return_value = []
            with self.assertRaises(am.KaptAuthenticationError):
                am.refresh_kapt_district("2026-12", "k", "11110")
        self.assertEqual([c.args[1]["kaptCode"] for c in send.call_args_list], ["A1", "A1", "A2"])
        defer.assert_called_once_with(db, "kapt-2026-12-11110", "11110", "A1", "RemoteDisconnected")
        sources.time.sleep.assert_called_once_with(3)

    def test_portal_error_04_keeps_rate_without_pause_or_retry(self):
        pace = sources.api_pace("AptBasisInfoServiceV5")
        pace.next_at = 12.0
        error, calls = self.ask(portal("04"))
        self.assertIsInstance(error, am.KaptPortalError)
        self.assertEqual((error.code, calls), ("04", 1))
        self.assertEqual((pace.rate, pace.pauses, pace.next_at), (1.0, 0, 12.0))
        sources.time.sleep.assert_not_called()

    def test_http_429_pauses_and_retries_twice(self):
        with patch.object(sources.time, "monotonic", return_value=10.0):
            body, calls = self.ask(HTTPError("u", 429, "", {}, None), HTTPError("u", 429, "", {}, None), ok())
        self.assertEqual((body, calls), ({"item": {}}, 3))
        pace = sources.api_pace("AptBasisInfoServiceV5")
        self.assertEqual((pace.rate, pace.pauses, pace.next_at), (1.0, 2, 15.0))

    def test_portal_error_04_preserves_http_429_pause_and_stops_retries(self):
        with patch.dict(os.environ, {"JIPFIT_LIFECYCLE_RATE": "4"}), patch.object(
            sources.time, "monotonic", side_effect=[10.0, 20.0]
        ):
            error, calls = self.ask(HTTPError("u", 429, "", {}, None), portal("04"), ok())
        self.assertEqual((type(error), calls), (am.KaptPortalError, 2))
        pace = sources.api_pace("AptBasisInfoServiceV5")
        self.assertEqual((pace.rate, pace.pauses, pace.next_at), (1.0, 1, 15.0))

    def test_quota_and_other_portal_errors_are_not_retried(self):
        error, calls = self.ask(portal("22"))
        self.assertIsInstance(error, am.KaptPortalError)
        self.assertEqual((error.code, calls), ("22", 1))
        self.assertIsInstance(error, ValueError)  # The callers' deferral still catches it.

    def test_a_refusal_for_speed_that_persists_is_raised(self):
        error, calls = self.ask(*(HTTPError("u", 429, "", {}, None) for _ in range(3)))
        self.assertEqual((type(error), calls), (HTTPError, 3))

    def test_authentication_errors_still_stop(self):
        error, calls = self.ask(HTTPError("u", 401, "", {}, None))
        self.assertIsInstance(error, am.KaptAuthenticationError)


if __name__ == "__main__":
    unittest.main()
