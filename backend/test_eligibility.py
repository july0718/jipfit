"""Why a group has no model input: the same rules as build_inputs, and the sparse rows it can describe."""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from districts import DISTRICTS
from features import build_inputs, input_eligibility
import inference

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


class ArtifactEligibilityTests(unittest.TestCase):
    """The artifact's eligibility.min_count12 decides which groups get published and served (default 3)."""

    def test_the_artifact_minimum_defaults_to_three(self):
        self.assertEqual(inference.artifact_min_count12({}), 3)
        self.assertEqual(inference.artifact_min_count12({"eligibility": None}), 3)
        self.assertEqual(inference.artifact_min_count12({"eligibility": {"min_count12": 3}}), 3)
        self.assertEqual(inference.artifact_min_count12({"eligibility": {"min_count12": 1}}), 1)

    def test_load_model_stamps_the_artifact_minimum_on_the_model(self):
        for eligibility, expected in ((None, 3), ({"min_count12": 1}, 1)):
            artifact = {"model": SimpleNamespace(), "scope": list(DISTRICTS)}
            if eligibility is not None:
                artifact["eligibility"] = eligibility
            with self.subTest(eligibility=eligibility), patch.object(inference.joblib, "load", lambda path: None),                     patch.object(inference, "validate_artifact", lambda raw: artifact):
                model = inference.load_model()
                self.assertEqual(inference.serving_min_count12(model), expected)
        self.assertEqual(inference.serving_min_count12(SimpleNamespace()), 3)

    @staticmethod
    def rows():
        return [{"complex_id": "A", "count12": 5}, {"complex_id": "B", "count12": 2},
                {"complex_id": "C", "count12": 1.0}, {"complex_id": "D"}]

    def test_a_default_model_leaves_out_sparse_rows_published_under_a_looser_one(self):
        model = SimpleNamespace(features=["log_current"])
        served = inference.servable(model, self.rows())
        self.assertEqual([row["complex_id"] for row in served], ["A", "D"])
        self.assertEqual(inference.unservable(model, self.rows()[1]), "count12")
        self.assertIsNone(inference.unservable(model, self.rows()[0]))

    def test_an_opened_model_serves_every_sparse_row(self):
        model = SimpleNamespace(features=["log_current"], serving_min_count12=1)
        self.assertEqual(len(inference.servable(model, self.rows())), 4)
        self.assertIsNone(inference.unservable(model, self.rows()[2]))

    def test_publish_builds_inputs_with_the_production_minimum(self):
        import refresh

        class Stop(Exception):
            pass

        seen = []

        def capture(frame, anchor, macro_path, min_count12):
            seen.append(min_count12)
            raise Stop

        for minimum in (3, 1):
            with self.subTest(minimum=minimum),                     patch.object(refresh, "window_trades", lambda db, anchor, district: trades()),                     patch.object(refresh, "production_model", lambda: SimpleNamespace(serving_min_count12=minimum)),                     patch.object(refresh, "build_inputs", capture), self.assertRaises(Stop):
                refresh.publish(None, ANCHOR, MACRO, "11530")
        self.assertEqual(seen, [3, 1])


class WindowTradesTests(unittest.TestCase):
    """The input window keeps the trades the training panel keeps."""

    def database(self, frame):
        class Cursor:
            description = [SimpleNamespace(name=name) for name in frame.columns]

            def fetchall(self):
                return list(frame.itertuples(index=False, name=None))

        class Database:
            def execute(self, *args):
                return Cursor()

        return Database()

    def test_trades_built_after_the_contract_or_without_area_or_price_are_left_out(self):
        import refresh

        good = trades()
        ok = good[good.complex_id == group("ok")].iloc[:1]
        spoiled = pd.concat([ok.assign(built=2027), ok.assign(area=0), ok.assign(price_manwon=0)])
        kept = refresh.window_trades(self.database(pd.concat([good, spoiled], ignore_index=True)), ANCHOR, "11530")
        self.assertEqual(len(kept), len(good))
        self.assertEqual(list(kept.index), list(range(len(good))))
        self.assertEqual(kept.to_dict("records"), good.to_dict("records"))
        self.assertEqual(input_eligibility(kept, ANCHOR).set_index("complex_id").count12.to_dict(),
                         input_eligibility(good, ANCHOR).set_index("complex_id").count12.to_dict())
        self.assertGreater(input_eligibility(pd.concat([good, spoiled]), ANCHOR).set_index("complex_id")
                           .count12[group("ok")], 3)      # What the unfiltered window would have counted.
        self.assertTrue(refresh.window_trades(self.database(good.iloc[:0]), ANCHOR, "11530").empty)


if __name__ == "__main__":
    unittest.main()
