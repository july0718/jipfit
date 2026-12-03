"""W7 recipe mid_direct (plan-w7-mid24 §B2): short horizons equal to joint_curve, a direct 24-month column that
never sees a target from the future, the drift baseline and the refused sparse switch."""
import unittest

import numpy as np
import pandas as pd

from test_forecast_performance import installed, real_psycopg

AVAILABLE = installed("sklearn", "pyarrow") and real_psycopg()
SPEC = {"gap": 4.0, "curvature_penalty": 0.25, "half_life": 48}
CALIBRATED = {**SPEC, "recent_short_calibration": 0.5}
CUTOFF = "2021-04"


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class MidDirectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import lab_fixtures
        from model_lab.panel import load_panel, with_extra

        cls.panel = load_panel(lab_fixtures.mid_fold_panel_directory())
        cls.frame, cls.extras = with_extra(cls.panel, None)
        frame = cls.panel.frame
        cls.rows = frame[frame.month.between("2021-04", "2021-09") & frame.eligible].reset_index(drop=True)
        cls.built = {}

    @classmethod
    def build(cls, recipe, spec, frame=None):
        from model_lab.train_candidate import build_artifact

        key = (recipe, tuple(sorted(spec.items())))
        if frame is None and key in cls.built:
            return cls.built[key]
        info = {"asof": str(cls.panel.asof), "sha256": cls.panel.sha256}
        artifact = build_artifact(cls.frame if frame is None else frame, cls.panel.sequences, cls.extras, info,
                                  recipe, spec, CUTOFF)
        if frame is None:
            cls.built[key] = artifact
        return artifact

    @staticmethod
    def predict(artifact, rows):
        from inference import predict_panel

        return predict_panel(artifact["model"], rows)

    def test_short_horizons_are_bit_identical_to_joint_curve(self):
        for spec in (SPEC, CALIBRATED):
            with self.subTest(spec=spec):
                joint = self.predict(self.build("joint_curve", spec), self.rows)
                mid = self.build("mid_direct", spec)
                both = self.predict(mid, self.rows)
                self.assertEqual(both.shape, (len(self.rows), 4))
                self.assertTrue(np.array_equal(joint, both[:, :3]))
                self.assertTrue(np.isfinite(both).all())
                self.assertEqual(mid["horizons"], [3, 6, 12, 24])
                self.assertGreater(mid["training"]["tasks"]["24"], 0)

    def test_the_24_month_column_never_uses_a_target_from_the_future(self):
        before = self.predict(self.build("mid_direct", SPEC), self.rows)[:, 3]
        changed = self.frame.copy()
        months = pd.PeriodIndex(changed.month, freq="M").asi8
        late = months + 24 + 2 > pd.Period(CUTOFF, freq="M").ordinal
        self.assertTrue((late & changed.y24.notna()).any())
        changed.loc[late, "y24"] = 5.0
        after = self.predict(self.build("mid_direct", SPEC, frame=changed), self.rows)[:, 3]
        self.assertTrue(np.array_equal(before, after))

    def test_drift_baseline_is_the_mean_12_month_rate_times_24(self):
        from model_lab.compare_models import drift_monthly_rate

        both = self.predict(self.build("mid_direct", {**SPEC, "mid_method": "drift"}), self.rows)
        expected = drift_monthly_rate(self.frame, CUTOFF) * 24
        self.assertTrue(np.allclose(both[:, 3], expected, rtol=0, atol=1e-12))
        joint = self.predict(self.build("joint_curve", SPEC), self.rows)
        self.assertTrue(np.array_equal(joint, both[:, :3]))

    def test_partial_requests_and_unknown_horizons(self):
        from inference import feature_table

        model = self.build("mid_direct", SPEC)["model"]
        table = feature_table(model, self.rows.head(20))
        whole = model.predict(table)
        self.assertTrue(np.array_equal(model.predict(table, (3, 6, 12)), whole[:, :3]))
        self.assertTrue(np.array_equal(model.predict(table, (24, 3)), whole[:, [3, 0]]))
        with self.assertRaises(ValueError):
            model.predict(table, (36,))

    def test_specs_it_refuses(self):
        from models.mid_direct import MidDirectRecipe

        with self.assertRaises(ValueError):
            MidDirectRecipe({**SPEC, "mid_method": "spline"}, ["log_current"])
        with self.assertRaises(ValueError):
            MidDirectRecipe({**SPEC, "eligibility": {"min_count12": 1}}, ["log_current"])
        MidDirectRecipe({**SPEC, "eligibility": {"min_count12": 3}}, ["log_current"])

    def test_the_existing_fold_fixture_is_unchanged(self):
        import lab_fixtures

        old = lab_fixtures.fold_frame()
        self.assertEqual((old.month.min(), old.month.max()), ("2019-01", "2026-06"))
        self.assertNotIn("y24", old)
        mid = lab_fixtures.mid_fold_frame()
        self.assertEqual(mid.month.min(), "2012-01")
        self.assertTrue(mid.y24.notna().any())


if __name__ == "__main__":
    unittest.main()
