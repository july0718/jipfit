"""ECOS policy rate pages that come back short fail the run, and a mortgage rate outage does not stop
the official fetch (no network). Cases that import fetch_macro are skipped without openpyxl."""
from contextlib import redirect_stderr
from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import importlib.util
import unittest
from unittest.mock import patch


def installed(name):
    try:
        return importlib.util.find_spec(name) is not None
    except ValueError:
        return False


def policy_row(day, rate):
    return {"ITEM_CODE1": "0101000", "TIME": day.strftime("%Y%m%d"), "DATA_VALUE": str(rate)}


def policy_page(total, rows):
    return {"StatisticSearch": {"list_total_count": total, "row": rows}}


@unittest.skipUnless(installed("openpyxl"), "openpyxl is not installed")
class PolicyRatePagesTests(unittest.TestCase):
    def setUp(self):
        import fetch_macro
        self.fetch_macro = fetch_macro

    def run_pages(self, pages):
        calls = iter(pages)
        with patch.object(self.fetch_macro, "ECOS_POLICY_PAGE", 2), \
             patch.object(self.fetch_macro, "_fetch_json", lambda url, label: next(calls)):
            return self.fetch_macro.ecos_policy_rate_events("KEY", "2026-10")

    def test_empty_second_page_is_a_failure(self):
        pages = [
            policy_page(3, [policy_row(date(2024, 1, 2), 3.5), policy_row(date(2024, 1, 3), 3.6)]),
            policy_page(3, []),
        ]
        with self.assertRaises(ValueError) as caught:
            self.run_pages(pages)
        self.assertIn("2 of 3", str(caught.exception))

    def test_complete_pages_return_the_events(self):
        rows = [policy_row(date(2024, 1, 1 + i), 3.0 + i / 10) for i in range(12)]
        pages = [policy_page(12, rows[i:i + 2]) for i in range(0, 12, 2)]
        events = self.run_pages(pages)
        self.assertEqual(len(events), 12)
        self.assertEqual(events[0], (date(2024, 1, 1), 3.0))


@unittest.skipUnless(installed("openpyxl"), "openpyxl is not installed")
class MortgageOutageTests(unittest.TestCase):
    def test_mortgage_failure_continues_without_rates_and_hides_keys(self):
        import fetch_macro
        events = [(date(2024, 1, 1), 3.5)]
        districts = {"11215": {"2026-09": 100.0}}

        def failing(key, start, end):
            raise ValueError("ECOS request failed (URLError)")

        with TemporaryDirectory() as folder:
            captured = StringIO()
            with patch.object(fetch_macro, "ecos_policy_rate_events", lambda key, end: events), \
                 patch.object(fetch_macro, "kosis_seoul_indexes", lambda key, end: districts), \
                 patch.object(fetch_macro, "ecos_mortgage_rates", failing), \
                 patch.object(fetch_macro, "ROOT", Path(folder)), \
                 redirect_stderr(captured):
                result = fetch_macro._load_or_fetch_official("SECRET-ECOS", "SECRET-KOSIS", "2026-10", refresh=True)
        self.assertEqual(result[0], events)
        self.assertEqual(result[1], districts)
        self.assertEqual(result[2], {})
        self.assertIn("continuing without them", captured.getvalue())
        self.assertNotIn("SECRET-", captured.getvalue())


if __name__ == "__main__":
    unittest.main()
