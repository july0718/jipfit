import unittest
from decimal import Decimal
from importlib.util import find_spec
from unittest.mock import MagicMock, patch

import pandas as pd

from . import shadow


@unittest.skipUnless(find_spec("lightgbm") and (shadow.R4 / "jp8r4_quantile_model.joblib").is_file(),
                     "frozen JP8 integration requires LightGBM and the service artifact")
class FrozenShadowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = shadow.Shadow()

    def test_research_rejected_before_deserialization(self):
        rt = self.service.runtime
        with patch.object(rt.joblib, "load") as loader, self.assertRaisesRegex(ValueError, "SHA-256"):
            rt.load_service(shadow.R4 / "jp8r4_manifest.json", shadow.MODEL)
        loader.assert_not_called()

    def test_wrong_role(self):
        rt = self.service.runtime
        with patch.object(rt, "load", return_value=MagicMock(role="research")), self.assertRaises(ValueError):
            rt.load_service("unused", shadow.MODEL)

    def test_only_six_visible_months(self):
        t = 2026*12 + 11
        db = MagicMock()
        key = ["11110", "unit", Decimal("60.0001")]
        records = [[t-lag, *key, 100., [80., 90., 100., 110., 120.]] for lag in (8, 5)]
        saved = [[t-8, *key, str(m), m, 102.] for m in range(t-7, t-4)]
        db.execute.return_value.fetchall.side_effect = [records, saved]*3 + [[]]
        labels = pd.DataFrame([[*key, str(m), m, 102. if t-7 <= m <= t-2 else 999.]
                               for m in range(t-8, t+1)],
                              columns=[*shadow.KEY, "rid", "ym", "y"])
        def run(frame):
            return shadow.calibrate(db, self.service.engine, t, frame)

        self.assertEqual(run(labels).tolist(), [.22, .12, .02, -.08, -.18])
        self.assertIsNone(run(labels[labels.ym < t-2]))
        with self.assertRaises(ValueError):
            run(labels.assign(rid="duplicate"))
        self.assertIsNone(run(labels))

class ShadowTests(unittest.TestCase):
    def test_mature_issue_reuses_first_collection(self):
        t = 2027*12
        key = ["11110", "unit", Decimal("60.0001")]
        issue = [t-8, *key, 100., [80., 90., 100., 110., 120.]]
        newer = [t-5, *issue[1:]]
        db, engine = MagicMock(), MagicMock()
        saved = []
        insert = db.cursor.return_value.__enter__.return_value.executemany
        insert.side_effect = lambda sql, rows: saved.extend(rows)
        db.execute.return_value.fetchall.side_effect = [[issue], [], [issue, newer], saved]
        labels = pd.DataFrame([[*key, f"1:{m}", m, 102.] for m in range(t-7, t-1)],
                              columns=[*shadow.KEY, "rid", "ym", "y"])
        self.assertIsNone(shadow.calibrate(db, engine, t-3, labels))
        self.assertEqual(len(saved), 3)
        revised = labels.assign(rid="2:" + labels.ym.astype(str), y=999.)
        shadow.calibrate(db, engine, t, revised)
        self.assertEqual([row[0] for row in saved], [t-8]*3 + [t-5]*3)
        cal = engine.offsets.call_args.args[1]
        self.assertEqual(cal.y.tolist(), [102.]*3 + [999.]*3)
        self.assertEqual(cal.rid.str[0].tolist(), ["1"]*3 + ["2"]*3)

    def test_no_backfill_or_future(self):
        db = MagicMock()
        for t in (2025*12, 2100*12):
            with self.assertRaises(ValueError):
                shadow.Shadow.__new__(shadow.Shadow).publish(db, t)
        self.assertFalse(db.mock_calls)

    @patch.object(shadow, "current")
    @patch("jeonse.range_features.build")
    def test_concurrent_publication_blocked(self, build, current):
        db = MagicMock()
        db.info.transaction_status.name = "IDLE"
        db.execute.return_value.fetchone.return_value = (False,)
        with self.assertRaisesRegex(ValueError, "in progress"):
            shadow.Shadow.__new__(shadow.Shadow).publish(db, 2026*12 + 11)
        db.cursor.assert_not_called()

    def test_live_comparison(self):
        svc = shadow.Shadow.__new__(shadow.Shadow)
        svc.engine = MagicMock()
        svc.engine.raw.return_value = shadow.np.array([[1., 2., 3., 4., 5.]])
        svc.engine.predict.return_value = svc.engine.raw.return_value
        t = 2026*12 + 11
        key = ("11110", "unit", Decimal("60.0001"))
        svc.snapshot = (t, pd.DataFrame({"m": [t]}), {key: 0}, [True], "data", "code")
        db = MagicMock()
        fetch = db.execute.return_value.fetchone
        raw = [1., 2., 3., 4., 5.]
        with patch.object(shadow, "current"):
            self.assertEqual(svc.predict(db, t, "11110", "unit", "60")["status"], "insufficient_data")
            fetch.return_value = (raw, None, None)
            self.assertEqual(svc.predict(db, t, *key)["status"], "calibration_unavailable")
            fetch.return_value = (raw, [0.]*5, raw)
            self.assertEqual(svc.predict(db, t, *key)["range"], {"lower": 1., "upper": 5.})
            fetch.return_value = ([0.]*5, None, None)
            with self.assertRaises(ValueError):
                svc.predict(db, t, *key)
            svc.snapshot = None
            svc.runtime = MagicMock(FEATURES=["m"])
            fetch.return_value = (raw, None, None, [t], 30000., None)
            self.assertEqual(svc.predict(db, t, *key)["raw"], raw)
            fetch.return_value = (raw, None, None, [t-1], 30000., None)
            with self.assertRaisesRegex(ValueError, "stored origin"):
                svc.predict(db, t, *key)
