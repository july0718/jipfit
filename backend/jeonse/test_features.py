"""Offline JP6 input checks. No service DB or model required."""
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import unittest
from unittest.mock import Mock

import pandas as pd

from . import activity_features as af


T = 2025 * 12 + 8


def history():
    return pd.DataFrame(
        [(d, "A", 50., m, 1, 0, 0, 0)
         for d in af.DISTRICTS for m in range(T-13, T-1)]
        + [("11110", "A", 51., T-2, 2, 2, 0, 0)],
        columns=af.KEY + ["month", "all_n", "new_n", "paid_n", "renew_n"])


class TestFeatures(unittest.TestCase):
    def test_window_and_apt(self):
        cells = history()
        cells.loc[0, "new_n"] = 1
        expected = af.from_cells(cells, T)
        first = expected.iloc[0]
        self.assertEqual((first.x_k, first.x_new_lag, first.x_apt_new3, first.x_apt_new_months12,
                          first.x_apt_renew_lag, first.x_apt_all12), (1, 13, 2, 2, 14, 14))
        self.assertEqual(expected.iloc[1].x_apt_all12, 12)
        for month in (T-14, T-1, T, T+1):
            cells.loc[len(cells)] = ["11110", "A", 53., month, 10, 10, 0, 0]
        pd.testing.assert_frame_equal(expected, af.from_cells(cells, T), check_exact=True)

    def test_coverage(self):
        cells = history()
        with self.assertRaises(af.Incomplete):
            af.from_cells(cells.iloc[1:], T)
        with self.assertRaises(ValueError):
            af.from_cells(pd.concat([cells, cells.iloc[:1]]), T)
        db = Mock()
        db.execute.return_value.fetchall.return_value = []
        with self.assertRaises(af.Incomplete):
            af.revision(db, T)

    def test_collision_and_overflow(self):
        cells = history()
        cells["exact_area"] = cells.area.map(Decimal)
        cells.loc[0, "exact_area"] = Decimal("50.0000000000000001")
        with self.assertRaises(ValueError):
            af.from_cells(cells, T)
        cells.loc[0, "exact_area"] = Decimal("50")
        cells.loc[0, "all_n"] = 2**31 - 1
        with self.assertRaises(OverflowError):
            af.from_cells(cells, T)

    def test_frozen(self):
        root = Path(__file__).resolve().parent / "artifacts"
        data = (root / "model_manifest.json").read_bytes()
        self.assertEqual(sha256(data).hexdigest(),
                         "e9c1e775dee7a6187487ad6329cd893c1b71e271e9a1f4f222137cd1cd03998f")
        meta = json.loads(data)

        actual = af.from_cells(history(), T)
        self.assertEqual(list(actual)[4:], meta["features"])
        self.assertEqual(actual.iloc[:, 4:].dtypes.astype(str).to_dict(), meta["dtypes"])
