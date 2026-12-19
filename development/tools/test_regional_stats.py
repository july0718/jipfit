import unittest
from dataclasses import replace
from datetime import date

from regional_stats import Permission, Series, derive, normalize, preview


KEY = Series("synthetic", "v1", "a" * 64, "2000-01", "11110", "sale")
TODAY = date(2026, 12, 19)


def records(n, key=KEY):
    return [(key, i, 100, True) for i in range(n)]


def calculate(data, end):
    return derive(*next(normalize(data, 0, end)))


def grant(metric):
    fields = ("source", "version", "district", "start", "end", "n", "unit", "formula", "attribution")
    fields += ("overlapping", "p25_p50_p75") if metric == "scenario" else ("cagr",)
    return Permission(KEY.source, KEY.version, KEY.sha256, metric, KEY.base,
                      "fixture", "computed statistics", "Synthetic", "tester", TODAY, TODAY,
                      True, fields)


class RegionalTest(unittest.TestCase):
    def test_calendar_and_as_of(self):
        data = records(289)
        data[-1] = KEY, 288, 500, True
        stats = calculate(data, 287)
        self.assertEqual(stats["scenario"]["n"], 228)
        self.assertEqual(stats["history"]["cagr"], 0)
        self.assertNotIn("history", calculate(data, 119))
        self.assertEqual(calculate(data, 120)["history"]["n"], 121)
        self.assertAlmostEqual(calculate(data, 288)["history"]["cagr"], 100 * (5 ** .1 - 1))

    def test_same_starts_and_linear_interpolation(self):
        data = records(62)
        data[37] = KEY, 37, 200, True
        data[60] = KEY, 60, 300, True
        result = calculate(data, 61)["scenario"]
        self.assertEqual(result["n"], 2)
        self.assertEqual(result["p25_p50_p75"], {"36": [25, 50, 75], "60": [50, 100, 150]})

    def test_middle_invalid_or_duplicate(self):
        data = records(121)
        del data[60]
        for value in (None, 0, -2, float("nan"), float("inf"), "100"):
            self.assertEqual(calculate(data + [(KEY, 60, value, True)], 120), {})
        self.assertEqual(calculate(data, 120), {})
        self.assertEqual(calculate(data + [(KEY, 60, 100, True)] * 2, 120), {})

    def test_break_allows_new_window(self):
        data = records(121)
        data[60] = KEY, 60, 100, False
        stats = calculate(data, 120)
        self.assertNotIn("history", stats)
        self.assertEqual(stats["scenario"]["n"], 1)

    def test_no_splicing(self):
        for change in (dict(source="other"), dict(version="v2"), dict(base="1990-01"),
                       dict(kind="jeonse"), dict(district="11215"), dict(sha256="b" * 64)):
            data = records(30) + records(61, replace(KEY, **change))[30:]
            for key, rows in normalize(data, 0, 60):
                self.assertEqual(derive(key, rows), {})
        self.assertEqual(calculate(records(121, replace(KEY, kind="jeonse")), 120), {})

    def test_independent_release_and_revocation(self):
        stats = calculate(records(121), 120)
        grants = [grant("scenario"), grant("history")]
        self.assertEqual(preview(stats, grants, TODAY), {})
        for metric in stats:
            result = preview(stats, grants, TODAY, **{metric: True})
            self.assertEqual(set(result), {metric})
            self.assertNotIn("sha256", result[metric])
            self.assertEqual(preview(stats, [], TODAY, **{metric: True}), {})

    def test_unverified_expired_or_wrong_edition(self):
        stats = calculate(records(121), 120)
        p = grant("scenario")
        for change in (dict(expires=date(2026, 1, 1)), dict(reviewed=date(2027, 1, 1)),
                       dict(verified=False), dict(evidence=""), dict(approver=""),
                       dict(fields=p.fields + ("sha256",)), dict(version="v2"),
                       dict(sha256="b" * 64), dict(base="1990-01")):
            self.assertEqual(preview(stats, [replace(p, **change)], TODAY, scenario=True), {})

    def test_alternative_needs_fresh_approval(self):
        key = replace(KEY, source="synthetic-public", sha256="b" * 64)
        stats = calculate(records(121, key), 120)
        p = grant("history")
        self.assertEqual(preview(stats, [p], TODAY, history=True), {})
        new = replace(p, source=key.source, sha256=key.sha256, evidence="alternative fixture")
        self.assertEqual(preview(stats, [new], TODAY, history=True)["history"]["source"], key.source)
