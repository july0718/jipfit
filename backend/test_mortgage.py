"""Mortgage rate: ECOS collection (no network), the kept columns, publication rules and unchanged macro
features. Cases that import fetch_macro are skipped without openpyxl."""
from contextlib import redirect_stdout
import csv
from io import BytesIO, StringIO
import importlib.util
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import feature_registry
from feature_providers import mortgage
from macro_features import load_monthly_macro

ROOT = Path(__file__).resolve().parent
MONTHS = pd.period_range("2025-01", "2026-10", freq="M")
KEY = "SECRET-KEY"


def installed(name):
    try:
        return importlib.util.find_spec(name) is not None
    except ValueError:
        return False


def macro_file(directory, rates=None, releases=None):
    """A macro CSV; policy rate 2.0 %, mortgage rate 3.0 + 0.1 per month unless given."""
    frame = pd.DataFrame({"reference_month": MONTHS.astype(str), "policy_rate": 2.0,
                          "gwangjin_apt_index": 100.0 + np.arange(len(MONTHS))})
    if rates is not False:
        frame["mortgage_rate"] = 3.0 + 0.1 * np.arange(len(MONTHS))
        for month, value in (rates or {}).items():
            frame.loc[frame.reference_month == month, "mortgage_rate"] = value
    if releases is not None:
        frame["mortgage_rate_available_at"] = frame.reference_month.map(releases)
    path = Path(directory) / "macro_raw.csv"
    frame.to_csv(path, index=False, encoding="utf-8-sig")
    return path


def rate(month):
    return 3.0 + 0.1 * MONTHS.get_loc(pd.Period(month, freq="M"))


class ProviderCase(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)

    def at(self, anchor, **file):
        return mortgage.values_at(pd.Period(anchor, freq="M"), macro_file(self.directory, **file))


class ProviderTests(ProviderCase):
    def test_a_rate_is_used_only_after_its_assumed_release(self):
        # August's rate is assumed published on 2026-09-30: known on 10-01, not on 09-01.
        found = self.at("2026-10")
        self.assertEqual((found["mortgage_source_month"], found["mortgage_available_at"],
                          found["mortgage_missing"]), ("2026-08", "2026-09-30", "ok"))
        self.assertAlmostEqual(found["mortgage_rate"], rate("2026-08"))
        self.assertAlmostEqual(found["mortgage_rate_change_3m"], rate("2026-08") - rate("2026-05"))
        self.assertAlmostEqual(found["mortgage_spread"], rate("2026-08") - 2.0)
        self.assertEqual(self.at("2026-09")["mortgage_source_month"], "2026-07")

    def test_recorded_release_dates_win_over_the_assumption(self):
        # A release on the anchor's first day counts; a delayed older month never replaces a newer one.
        releases = {"2026-08": "2026-09-01", "2026-07": "2026-09-10"}
        self.assertEqual(self.at("2026-09", releases=releases)["mortgage_source_month"], "2026-08")
        self.assertEqual(self.at("2026-10", releases=releases)["mortgage_source_month"], "2026-08")
        with self.assertRaisesRegex(ValueError, "precedes its reference month"):
            self.at("2026-10", releases={"2026-08": "2026-07-01"})

    def test_a_missing_or_old_rate_says_why(self):
        for file, reason in ((dict(rates=False), "no_column"),
                             (dict(rates={m: np.nan for m in MONTHS.astype(str)}), "not_published"),
                             (dict(rates={m: np.nan for m in MONTHS.astype(str) if m > "2026-05"}), "stale")):
            with self.subTest(reason=reason):
                found = self.at("2026-10", **file)
                self.assertEqual(found["mortgage_missing"], reason)
                self.assertTrue(all(math.isnan(found[d.name]) for d in mortgage.FEATURES))
        self.assertEqual(found["mortgage_source_month"], "2026-05")

    def test_every_row_gets_the_values_and_diagnostics_are_stored(self):
        path = macro_file(self.directory)
        keys = pd.DataFrame({"complex_id": ["A", "B"], "area_group": [60, 85]})
        with patch.object(mortgage, "MACRO_PATH", path):
            found = feature_registry.compute_extra(None, keys, pd.Period("2026-10", freq="M"), [mortgage])
        self.assertEqual(list(found.columns), [*(d.name for d in mortgage.FEATURES), *mortgage.DIAGNOSTICS])
        stored = json.loads(feature_registry.extra_records(found)[1])
        self.assertEqual((stored["mortgage_source_month"], stored["mortgage_missing"]), ("2026-08", "ok"))
        self.assertAlmostEqual(stored["mortgage_rate"], rate("2026-08"))
        with patch.object(mortgage, "MACRO_PATH", macro_file(self.directory, rates=False)):
            empty = feature_registry.compute_extra(None, keys, pd.Period("2026-10", freq="M"), [mortgage])
        self.assertEqual(json.loads(feature_registry.extra_records(empty)[0]),
                         {**dict.fromkeys(empty.columns), "mortgage_missing": "no_column"})
        self.assertNotIn("mortgage_missing", feature_registry.provider_definitions([mortgage]))

    def test_the_shipped_macro_file_has_no_rate_yet(self):
        found = mortgage.values_at(pd.Period("2026-11", freq="M"), ROOT / "macro_raw.csv")
        self.assertEqual(found["mortgage_missing"], "no_column")

    def test_the_columns_leave_the_existing_macro_features_unchanged(self):
        anchors = pd.period_range("2025-06", "2026-11", freq="M")
        with_columns, _ = load_monthly_macro(macro_file(self.directory, releases={}), anchors)
        without, _ = load_monthly_macro(macro_file(self.directory, rates=False), anchors)
        pd.testing.assert_frame_equal(with_columns, without)


def response(rows, total=None, **changes):
    body = [{"ITEM_CODE1": "BECBLA0302", "ITEM_NAME1": "주택담보대출", "TIME": time, "DATA_VALUE": value, **changes}
            for time, value in rows]
    return {"StatisticSearch": {"list_total_count": total or len(body), "row": body}}


@unittest.skipUnless(installed("openpyxl"), "openpyxl is required")
class EcosTests(ProviderCase):
    def fetch(self, document, *arguments, key=KEY):
        import fetch_macro

        self.requests = []

        def urlopen(url, timeout=None):
            self.requests.append(url)
            if isinstance(document, Exception):
                raise document
            return BytesIO(json.dumps(document).encode())

        with patch.object(fetch_macro.urllib.request, "urlopen", urlopen), \
             patch.object(fetch_macro, "ROOT", self.directory), patch.dict(os.environ, {"ECOS_API_KEY": key}), \
             redirect_stdout(StringIO()) as printed:
            fetch_macro.main(["--source", "ecos", "--end-month", "2026-10", *arguments])
        return json.loads(printed.getvalue())

    def rows(self):
        with (self.directory / "macro_raw.csv").open(encoding="utf-8-sig", newline="") as handle:
            return {row["reference_month"]: row for row in csv.DictReader(handle)}

    def test_the_rates_are_added_to_the_existing_months(self):
        macro_file(self.directory, rates=False)
        before = self.rows()
        found = self.fetch(response([("200601", "6.1"), ("202501", "4.2"), ("202608", "4.05")]))
        self.assertEqual(found, {"mortgage_months": 2, "months_without_a_macro_row": ["2006-01"]})
        self.assertEqual(len(self.requests), 1)
        self.assertIn(f"/{KEY}/json/kr/1/1000/121Y006/M/200601/202610/BECBLA0302", self.requests[0])
        after = self.rows()
        self.assertEqual((after["2025-01"]["mortgage_rate"], after["2025-01"]["mortgage_rate_available_at"]),
                         ("4.2", "2025-02-28"))
        self.assertEqual((after["2025-02"]["mortgage_rate"], after["2025-02"]["mortgage_rate_available_at"]),
                         ("", ""))
        for month, row in before.items():
            self.assertEqual({key: after[month][key] for key in row}, row)
        # A release date written into the file is kept when the rate is fetched again.
        path = self.directory / "macro_raw.csv"
        path.write_text(path.read_text(encoding="utf-8-sig").replace("2025-02-28", "2025-02-20"),
                        encoding="utf-8-sig")
        self.fetch(response([("202501", "4.3")]))
        self.assertEqual((self.rows()["2025-01"]["mortgage_rate"],
                          self.rows()["2025-01"]["mortgage_rate_available_at"]), ("4.3", "2025-02-20"))
        self.assertAlmostEqual(mortgage.values_at(pd.Period("2025-03", freq="M"), path)["mortgage_rate"], 4.3)

    def test_a_bad_answer_changes_nothing_and_never_shows_the_key(self):
        path = macro_file(self.directory, rates=False)
        before = path.read_bytes()
        cases = ((OSError(f"https://x/{KEY}/"), r"ECOS request failed \(OSError\)"),
                 ({"RESULT": {"CODE": "INFO-200", "MESSAGE": KEY}}, "no data \\(code INFO-200\\)"),
                 (response([("202501", "4.2")], total=2000), "only part"),
                 (response([("202501", "4.2")], ITEM_NAME1="전세자금대출"), "another series"),
                 (response([("202501", "-1")]), "implausible"))
        for document, pattern in cases:
            with self.subTest(pattern=pattern):
                with self.assertRaisesRegex(ValueError, pattern) as raised:
                    self.fetch(document)
                self.assertNotIn(KEY, str(raised.exception))
                self.assertEqual(path.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, "Set ECOS_API_KEY"):
            self.fetch(response([]), key="")
        self.assertEqual(self.requests, [])

    def test_the_official_rewrite_keeps_the_mortgage_columns(self):
        import fetch_macro

        path = macro_file(self.directory, releases={"2025-01": "2025-02-20"})
        rows = [{"reference_month": month, "policy_rate": 9.0} for month in ("2025-01", "2026-10", "2026-11")]
        kept = fetch_macro.keep_mortgage_columns(path, rows)
        self.assertEqual([(r["mortgage_rate"], r["mortgage_rate_available_at"]) for r in kept],
                         [("3.0", "2025-02-20"), (str(rate("2026-10")), ""), ("", "")])
        self.assertEqual([r["policy_rate"] for r in kept], [9.0] * 3)
        plain = [{"reference_month": "2025-01"}]
        self.assertEqual(fetch_macro.keep_mortgage_columns(macro_file(self.directory, rates=False), plain), plain)
        self.assertEqual(fetch_macro.keep_mortgage_columns(self.directory / "absent.csv", plain), plain)


class ConfigurationTests(unittest.TestCase):
    def test_the_updater_gets_the_key(self):
        updater = (ROOT.parent / "compose.yaml").read_text(encoding="utf-8").split("\n  updater:")[1]
        self.assertIn("ECOS_API_KEY: ${ECOS_API_KEY:-}", updater)
        self.assertIn("\nECOS_API_KEY=\n", (ROOT.parent / ".env.example").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()


class PublishedMacroFileTests(ProviderCase):
    """The publication reads the rates from the macro file it builds the inputs from."""

    def test_the_given_macro_file_is_read_instead_of_the_shipped_one(self):
        keys = pd.DataFrame({"complex_id": ["A"], "area_group": [60]})
        anchor = pd.Period("2026-10", freq="M")
        published = macro_file(self.directory)
        found = feature_registry.compute_extra(None, keys, anchor, [mortgage], macro_path=published)
        self.assertEqual(found.mortgage_missing.iloc[0], "ok")
        self.assertAlmostEqual(found.mortgage_rate.iloc[0], rate("2026-08"))
        shipped = feature_registry.compute_extra(None, keys, anchor, [mortgage])
        self.assertEqual(shipped.mortgage_missing.iloc[0], "no_column")

    def test_a_provider_without_the_argument_is_called_as_before(self):
        class Plain:
            __name__ = "plain"
            FEATURES = [feature_registry.FeatureDef("plain_value", "", "test", kind="extra", asof="window",
                                                    missing="nan")]

            @staticmethod
            def compute(db, keys, anchor):
                return keys[["complex_id", "area_group"]].assign(plain_value=1.0)

        keys = pd.DataFrame({"complex_id": ["A"], "area_group": [60]})
        found = feature_registry.compute_extra(None, keys, pd.Period("2026-10", freq="M"), [Plain],
                                               macro_path=macro_file(self.directory))
        self.assertEqual(found.plain_value.tolist(), [1.0])


@unittest.skipUnless(installed("openpyxl"), "openpyxl is required")
class DailyMortgageTests(ProviderCase):
    """refresh.add_daily_mortgage_rates: one ECOS request per slot day, shared by every district."""

    def setUp(self):
        super().setUp()
        import test_refresh_pipeline  # noqa: F401  (stubs psycopg when it is not installed)
        import refresh
        import fetch_macro
        self.refresh, self.fetch_macro = refresh, fetch_macro
        refresh._mortgage_rates.clear()
        self.addCleanup(refresh._mortgage_rates.clear)
        self.calls = []

    def run_day(self, day, result, key=KEY, files=1):
        def rates(key, start, end):
            self.calls.append((start, end))
            if isinstance(result, Exception):
                raise result
            return result

        paths = []
        for number in range(files):
            folder = self.directory / f"{day}-{number}"
            folder.mkdir()
            paths.append(macro_file(folder, rates=False))
        environment = {"ECOS_API_KEY": key} if key else {}
        with patch.object(self.fetch_macro, "ecos_mortgage_rates", rates), \
             patch.dict(os.environ, environment, clear=False), redirect_stdout(StringIO()) as printed:
            if not key:
                os.environ.pop("ECOS_API_KEY", None)
            for path in paths:
                self.refresh.add_daily_mortgage_rates(path, day, pd.Period(day[:7], freq="M"))
        return paths, printed.getvalue()

    def test_one_request_a_day_fills_every_district_file(self):
        paths, _ = self.run_day("2026-12-02", {"2026-09": 4.1, "2026-10": 4.0}, files=3)
        self.assertEqual(self.calls, [("2006-01", "2026-11")])
        for path in paths:
            table = mortgage.read_rates(path)
            self.assertAlmostEqual(table.rate[pd.Period("2026-10", freq="M")], 4.0)
        self.run_day("2026-12-03", {"2026-10": 4.0}, files=1)
        self.assertEqual(len(self.calls), 2)

    def test_a_failed_request_is_not_repeated_that_day_and_publication_goes_on(self):
        paths, printed = self.run_day("2026-12-02", ValueError("ECOS request failed (URLError)"), files=3)
        self.assertEqual(len(self.calls), 1)
        self.assertIn("mortgage features stay missing", printed)
        self.assertNotIn(KEY, printed)
        self.assertTrue(all(mortgage.read_rates(path) is None for path in paths))
        self.run_day("2026-12-03", {"2026-10": 4.0})
        self.assertEqual(len(self.calls), 2)

    def test_without_a_key_nothing_is_requested(self):
        paths, _ = self.run_day("2026-12-02", {"2026-10": 4.0}, key=None)
        self.assertEqual(self.calls, [])
        self.assertIsNone(mortgage.read_rates(paths[0]))
