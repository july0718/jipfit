"""K-apt and rent trades share the lifecycle call pacing (lifecycle_check.sources.paced_call).

Pace.wait and the pause after a refusal are replaced, so no test waits and no API is called.
"""
import io
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

# Installs the psycopg stand-in when the package is missing, so it must be imported first.
import test_lifecycle_check  # noqa: F401

import automatic_metadata as am
from lifecycle_check import sources

SETTINGS = ("JIPFIT_LIFECYCLE_RATE", "JIPFIT_LIFECYCLE_RATE_MIN")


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
            pace = sources.api_pace("AptListService4")
        self.assertEqual((pace.limit, pace.floor, pace.rate), (4.0, 0.5, 4.0))
        self.assertIs(sources.api_pace("AptListService4"), pace)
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
                return am.kapt_body("AptBasisInfoServiceV5/getAphusBassInfoV5", "k", kaptCode="A1"), len(calls)
            except Exception as exc:
                return exc, len(calls)

    def test_portal_error_04_and_http_429_slow_down_and_retry(self):
        with patch.object(sources, "print", create=True) as said:
            body, calls = self.ask(portal("04"), HTTPError("u", 429, "", {}, None), ok())
        self.assertEqual((body, calls), ({"item": {}}, 3))
        self.assertIn("(KaptPortalError 04)", said.call_args_list[0].args[0])
        self.assertEqual(sources.api_pace("AptBasisInfoServiceV5").rate, 1.0)

    def test_quota_and_other_portal_errors_are_not_retried(self):
        error, calls = self.ask(portal("22"))
        self.assertIsInstance(error, am.KaptPortalError)
        self.assertEqual((error.code, calls), ("22", 1))
        self.assertIsInstance(error, ValueError)  # The callers' deferral still catches it.

    def test_a_refusal_for_speed_that_persists_is_raised(self):
        error, calls = self.ask(portal("04"), portal("04"), portal("04"))
        self.assertEqual((type(error), calls), (am.KaptPortalError, 3))

    def test_authentication_errors_still_stop(self):
        error, calls = self.ask(HTTPError("u", 401, "", {}, None))
        self.assertIsInstance(error, am.KaptAuthenticationError)


if __name__ == "__main__":
    unittest.main()
