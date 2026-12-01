"""Why a group has no model input: the same rules as build_inputs, and the sparse rows it can describe."""
from pathlib import Path
import unittest

import numpy as np
import pandas as pd

from features import build_inputs, input_eligibility

MACRO = Path(__file__).resolve().parent / "macro_raw.csv"
ANCHOR = pd.Period("2026-11", freq="M")            # Input months 2025-04 .. 2026-09.
WINDOW = pd.period_range("2025-04", "2026-09", freq="M")


def group(name):
    return f"서울특별시 구로구 구로동|1|{name}"


# Group -> window months it traded in (one trade per listed month).
HOMES = {
    "ok": ["2025-10", "2026-01", "2026-09"],
    "two": ["2026-05", "2026-09"],                                   # count_lt3
    "one": ["2026-04"],                                              # count_lt3 (April is the oldest of six)
    "old": ["2025-10", "2025-11", "2025-12", "2026-03"],             # no_recent_price
    "gone": ["2025-04", "2025-05"],                                  # both
    "outside": ["2025-03", "2026-10"],                               # no trade in the window: not listed
}


def trades():
    rows = [(group(name), 60, pd.Period(month, freq="M").to_timestamp().date(), 59.5, 3, 60000 + 100 * i, 2000)
            for name, months in HOMES.items() for i, month in enumerate(months)]
    return pd.DataFrame(rows, columns=["complex_id", "area_group", "contract_date", "area", "floor",
                                       "price_manwon", "built"])


class EligibilityTests(unittest.TestCase):
    def reasons(self):
        found = input_eligibility(trades(), ANCHOR)
        return {cid.split("|")[-1]: row for cid, row in found.set_index("complex_id").iterrows()}

    def test_every_traded_group_gets_a_reason(self):
        found = self.reasons()
        self.assertEqual({name: row.reason for name, row in found.items()},
                         {"ok": "ok", "two": "count_lt3", "one": "count_lt3", "old": "no_recent_price",
                          "gone": "both"})
        self.assertEqual({name: row.count12 for name, row in found.items()},
                         {"ok": 3, "two": 2, "one": 1, "old": 4, "gone": 0})
        self.assertEqual(sorted(name for name, row in found.items() if row.has_recent_price),
                         ["ok", "one", "two"])
        self.assertTrue(input_eligibility(trades().iloc[:0], ANCHOR).empty)

    def test_ok_is_exactly_what_build_inputs_returns(self):
        found = input_eligibility(trades(), ANCHOR)
        built = build_inputs(trades(), ANCHOR, MACRO)
        self.assertEqual(sorted(found[found.reason == "ok"].complex_id), sorted(built.complex_id))
        counts = found.set_index("complex_id").count12
        np.testing.assert_array_equal(built.count12, counts[built.complex_id])

    def test_the_default_minimum_is_unchanged_and_a_lower_one_only_adds_rows(self):
        pd.testing.assert_frame_equal(build_inputs(trades(), ANCHOR, MACRO),
                                      build_inputs(trades(), ANCHOR, MACRO, min_count12=3))
        served = build_inputs(trades(), ANCHOR, MACRO).set_index("complex_id")
        every = build_inputs(trades(), ANCHOR, MACRO, min_count12=1).set_index("complex_id")
        # Only a recent price is still required: the groups without one stay out.
        self.assertEqual(sorted(cid.split("|")[-1] for cid in every.index), ["ok", "one", "two"])
        pd.testing.assert_frame_equal(every.loc[served.index], served, check_dtype=False)


if __name__ == "__main__":
    unittest.main()
