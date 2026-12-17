"""A안 레시피(mid_horizons 일반화, 12개월 직접 HGB) 및 W5·중기 결합 학습 분리(7-8, 7-14) 테스트.

계약 8장 (a)(b) 비트 일치 테스트는 test_mid_direct.py에, mid12_verdict 테스트는 test_compare_models.py에 두었으며,
이 파일에서는 기간별 학습 행 분리(단기 min_count12 vs 중기 mid_min_count12)와 희소 행 타깃 격리를 검증한다.
(c)의 추론 층 희소 중기 NaN 마스킹(inference.predict_panel) 통합 확인은 B3 병합 뒤 활성화한다.
"""
import unittest

import numpy as np
import pandas as pd

from test_forecast_performance import installed, real_psycopg

AVAILABLE = installed("sklearn", "pyarrow") and real_psycopg()
SPEC = {"iterations": 15, "gap": 4.0, "curvature_penalty": 0.25, "half_life": 48, "mid_horizons": [12, 24]}
CUTOFF = "2021-04"


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class HorizonTrainingRowsTests(unittest.TestCase):
    """기간별 학습 행 조건(m + h + 2 <= cutoff, min_count12 vs mid_min_count12) 격리 검증."""

    @classmethod
    def setUpClass(cls):
        import lab_fixtures
        from model_lab.panel import load_panel, with_extra

        cls.panel = load_panel(lab_fixtures.mid_fold_panel_directory())
        cls.frame, cls.extras = with_extra(cls.panel, None)
        cls.rows = cls.panel.frame[cls.panel.frame.month.between("2021-04", "2021-09")
                                   & cls.panel.frame.eligible].reset_index(drop=True)

    def build(self, spec, frame=None):
        from model_lab.train_candidate import build_artifact

        info = {"asof": str(self.panel.asof), "sha256": self.panel.sha256}
        return build_artifact(self.frame if frame is None else frame, self.panel.sequences,
                              self.extras, info, "mid_direct", spec, CUTOFF)

    def test_short_uses_min_count12_while_mid_uses_mid_min_count12(self):
        from inference import feature_table

        normal = self.build(SPEC)
        combined_spec = {**SPEC, "eligibility": {"min_count12": 1, "mid_min_count12": 3}}
        combined = self.build(combined_spec)
        table = feature_table(normal["model"], self.rows)
        normal_sources = normal["model"].predict_sources(table)
        combined_sources = combined["model"].predict_sources(table)
        # Direct 12m and 24m regressors see the exact same mid-eligible rows regardless of min_count12=1.
        self.assertTrue(np.array_equal(normal_sources["direct"], combined_sources["direct"]))

        # Corrupting sparse rows' y12 and y24 moves the short curve (which uses sparse y12)
        # but leaves both direct 12m and direct 24m bit-identical.
        tampered = self.frame.copy()
        sparse = ~tampered.eligible
        self.assertTrue(sparse.any())
        tampered.loc[sparse, ["y12", "y24"]] = 9.0
        tampered_sources = self.build(combined_spec, frame=tampered)["model"].predict_sources(table)
        self.assertTrue(np.array_equal(combined_sources["direct"], tampered_sources["direct"]))
        self.assertFalse(np.array_equal(combined_sources["curve"], tampered_sources["curve"]))

    @unittest.skip("B3 병합 뒤 활성화: inference.predict_panel의 served_mask 연동 확인(계약 8장 c)")
    def test_sparse_rows_leave_mid_horizons_empty_on_predict_panel(self):
        """희소 행 추론 시 단기(3·6m)는 유한값, 중기(12·24m)는 NaN으로 반환됨을 검증."""
        raise NotImplementedError


if __name__ == "__main__":
    unittest.main()
