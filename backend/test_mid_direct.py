"""W7 recipe mid_direct (plan-w7-mid24 §B2): short horizons equal to joint_curve, a direct 24-month column that
never sees a target from the future, the drift baseline and the refused sparse switch."""
import json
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

        key = (recipe, json.dumps(spec, sort_keys=True))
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
        from models.joint_curve import JointCurveRecipe
        from models.mid_direct import MidDirectRecipe

        with self.assertRaises(ValueError):
            MidDirectRecipe({**SPEC, "mid_method": "spline"}, ["log_current"])
        for bad_horizons in ([12], [24, 12], [3, 6, 12, 24], "24", [True]):
            with self.subTest(mid_horizons=bad_horizons), \
                 self.assertRaisesRegex(ValueError, r"mid_horizons must be \[24\] or \[12, 24\]"):
                MidDirectRecipe({**SPEC, "mid_horizons": bad_horizons}, ["log_current"])
        with self.assertRaisesRegex(ValueError, "mid_method drift is the 24-month baseline only"):
            MidDirectRecipe({**SPEC, "mid_method": "drift", "mid_horizons": [12, 24]}, ["log_current"])
        with self.assertRaisesRegex(ValueError, 'mid12_source "direct" needs 12 in mid_horizons'):
            MidDirectRecipe({**SPEC, "mid12_source": "direct"}, ["log_current"])
        with self.assertRaisesRegex(ValueError, 'mid12_source must be "curve" or "direct"'):
            MidDirectRecipe({**SPEC, "mid_horizons": [12, 24], "mid12_source": "other"}, ["log_current"])
        with self.assertRaisesRegex(ValueError, r"eligibility\.mid_min_count12 must be 3"):
            MidDirectRecipe({**SPEC, "eligibility": {"min_count12": 1, "mid_min_count12": 1}}, ["log_current"])
        for key, value in (("mid_horizons", [24]), ("mid12_source", "curve"), ("mid_method", "hgb")):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, f"{key} is a mid_direct setting"):
                JointCurveRecipe({**SPEC, key: value}, ["log_current"])
        self.assertEqual(JointCurveRecipe(SPEC, ["log_current"]).horizon_sources,
                         {"3": "curve", "6": "curve", "12": "curve"})
        # Sparse short opening is now allowed on mid_direct while mid_min_count12 stays 3 (contract §1-2).
        MidDirectRecipe({**SPEC, "eligibility": {"min_count12": 1}}, ["log_current"])
        MidDirectRecipe({**SPEC, "eligibility": {"min_count12": 1, "mid_min_count12": 3}}, ["log_current"])
        MidDirectRecipe({**SPEC, "eligibility": {"min_count12": 3}}, ["log_current"])

    def test_contract_8a_explicit_mid_horizons_24_is_bit_identical_to_default_w7(self):
        default_art = self.build("mid_direct", SPEC)
        explicit_art = self.build("mid_direct", {**SPEC, "mid_horizons": [24]})
        elig_art = self.build("mid_direct", {
            **SPEC, "mid_horizons": [24], "eligibility": {"min_count12": 3, "mid_min_count12": 3}
        })
        base_pred = self.predict(default_art, self.rows)
        self.assertTrue(np.array_equal(base_pred, self.predict(explicit_art, self.rows)))
        self.assertTrue(np.array_equal(base_pred, self.predict(elig_art, self.rows)))
        without_direct = lambda art: {k: v for k, v in art["training"].items() if k != "direct_tasks"}
        self.assertEqual(without_direct(default_art), without_direct(explicit_art))
        self.assertEqual(default_art["training"], explicit_art["training"])
        self.assertEqual(default_art["training"], elig_art["training"])
        self.assertEqual(default_art["training"]["direct_tasks"],
                         {"24": default_art["training"]["tasks"]["24"]})
        self.assertEqual(default_art["horizon_sources"],
                         {"3": "curve", "6": "curve", "12": "curve", "24": "direct"})

    def test_contract_8b_plan_a_matches_joint_curve_and_m1_24_and_switches_12m_source(self):
        from inference import feature_table

        for spec in (SPEC, CALIBRATED):
            with self.subTest(spec=spec):
                joint_pred = self.predict(self.build("joint_curve", spec), self.rows)
                m24_pred = self.predict(self.build("mid_direct", spec), self.rows)
                plan_a_art = self.build("mid_direct", {**spec, "mid_horizons": [12, 24]})
                plan_a_pred = self.predict(plan_a_art, self.rows)
                self.assertTrue(np.array_equal(plan_a_pred[:, :3], joint_pred))
                self.assertTrue(np.array_equal(plan_a_pred[:, 3], m24_pred[:, 3]))
                self.assertEqual(plan_a_art["horizon_sources"],
                                 {"3": "curve", "6": "curve", "12": "curve", "24": "direct"})
                self.assertEqual(set(plan_a_art["training"]["direct_tasks"]), {"12", "24"})

                direct_art = self.build("mid_direct",
                                        {**spec, "mid_horizons": [12, 24], "mid12_source": "direct"})
                direct_pred = self.predict(direct_art, self.rows)
                self.assertEqual(direct_art["horizon_sources"],
                                 {"3": "curve", "6": "curve", "12": "direct", "24": "direct"})
                self.assertTrue(np.array_equal(direct_pred[:, :2], joint_pred[:, :2]))
                self.assertTrue(np.array_equal(direct_pred[:, 3], m24_pred[:, 3]))
                self.assertFalse(np.array_equal(direct_pred[:, 2], joint_pred[:, 2]))

                table = feature_table(plan_a_art["model"], self.rows)
                sources = plan_a_art["model"].predict_sources(table)
                self.assertTrue(np.array_equal(sources["curve"], joint_pred))
                self.assertTrue(np.array_equal(sources["direct"][:, 0], direct_pred[:, 2]))
                self.assertTrue(np.array_equal(sources["direct"][:, 1], m24_pred[:, 3]))

    def test_the_direct_12_month_column_never_uses_a_target_from_the_future(self):
        spec = {**SPEC, "mid_horizons": [12, 24], "mid12_source": "direct"}
        before = self.predict(self.build("mid_direct", spec), self.rows)[:, 2]
        changed = self.frame.copy()
        months = pd.PeriodIndex(changed.month, freq="M").asi8
        late = months + 12 + 2 > pd.Period(CUTOFF, freq="M").ordinal
        self.assertTrue((late & changed.y12.notna()).any())
        changed.loc[late, "y12"] = 5.0
        after = self.predict(self.build("mid_direct", spec, frame=changed), self.rows)[:, 2]
        self.assertTrue(np.array_equal(before, after))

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
