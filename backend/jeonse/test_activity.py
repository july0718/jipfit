import unittest
from decimal import Decimal
from unittest.mock import Mock, patch

import numpy as np
import pandas as pd

from . import activity as service


class ActivityTests(unittest.TestCase):
    def test_frozen(self):
        self.assertEqual(len(service.Activity().allowed), 11712)
        with patch.object(service, "PIN", "0" * 64), patch.object(service.joblib, "load") as load:
            with self.assertRaises(ValueError):
                service.Activity()
            load.assert_not_called()

    def test_ties(self):
        cuts, _, grades = service.boundaries(np.full(5, .4))
        np.testing.assert_array_equal(cuts, [.4, np.inf])
        np.testing.assert_array_equal(grades, np.ones(5))
        for data in ([], [-.01], [1.1], [np.nan], [np.inf]):
            with self.assertRaises(ValueError):
                service.boundaries(np.array(data))

    def test_access(self):
        activity = service.Activity()
        self.assertEqual(activity.predict(None, 24308, "missing", "84"), service.failure("updating"))
        with patch.object(service.features, "revision", side_effect=RuntimeError):
            activity._edition = service.Edition(24308, "old", np.array([]), {}, frozenset(), {})
            self.assertEqual(activity.predict(None, 24308, "missing", "84"), service.failure("unavailable"))
        with patch.object(service.features, "revision", return_value="old"):
            self.assertEqual(activity.predict(None, 24308, "missing", "84"), service.failure("insufficient"))

    def test_rounding_and_notice(self):
        self.assertEqual(service.display(Decimal("82.5")), (80, 8250))
        self.assertEqual(service.display(Decimal("84.965")), (85, 8497))
        for grade in range(3):
            for k in (0, 1):
                result = service._success(24308, "84.97", grade, k)
                self.assertEqual(result["zero_active_notice"], grade == 2 and k == 0)
                self.assertEqual("zero_active_message" in result, result["zero_active_notice"])
                self.assertEqual(result["data_through"], "2025-07")
                self.assertEqual(result["target_end"], "2025-12")

    def test_current_identity(self):
        area = Decimal("84.971")
        pair = ("cid", area)
        links = {pair: ("d", "apt", area)}
        db = Mock()
        for present, extra, expected in (
                ([], [], set()), ([("cid",)], [], {pair}),
                ([("cid",)], [("cid", None, None, Decimal("84.973"))], set()),
                ([("cid",)], [("other", "d", "apt", area)], set()),
                ([("cid",)], [("cid", "d", "other", area)], set())):
            db.execute.return_value.fetchall.side_effect = [
                present, [("cid", "d", "apt", area), *extra]]
            self.assertEqual(service._eligible(db, links), expected)

    def test_live_and_changed_inputs(self):
        activity = service.Activity()
        (cid, area), (d, apt, _) = next(iter(activity.allowed.items()))
        frame = pd.DataFrame(dict(district=[d], apt=[apt], area=[float(area)], exact_area=[area]))
        for col in activity.meta["features"]:
            frame[col] = np.array([float(area) if col == "x_area" else 1],
                                  dtype=activity.meta["dtypes"][col])
        t = 24308
        with (patch.object(service.features, "revision", return_value="a") as rev,
              patch.object(service.features, "build", return_value=frame),
              patch.object(service, "_eligible", side_effect=lambda db, candidates: set(candidates))):
            activity.refresh(None, t)
            self.assertEqual(activity.predict(None, t, cid, str(area))["grade"], "보통")
            self.assertEqual(activity.predict(None, t+1, cid, str(area)), service.failure("updating"))
            rev.return_value = "b"
            activity.ensure_current(None, t)
            self.assertEqual(activity.stats()["revision"], "b")
            rev.side_effect = ["b", "c"]
            self.assertEqual(activity.predict(None, t, cid, str(area)), service.failure("updating"))
            rev.side_effect = None
            frame.loc[0, "x_k"] = 2
            with self.assertLogs(service.__name__, level="WARNING"):
                self.assertEqual(activity.predict(None, t, cid, str(area)), service.failure("unavailable"))


if __name__ == "__main__":
    unittest.main()
