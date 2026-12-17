"""A안 레시피(mid_horizons 일반화, 12개월 직접 HGB) 및 W5·중기 결합 학습 분리(7-8, 7-14) 테스트 틀.

B1 단계에서는 계약(development/plans/contract-mid-horizons.md) 승인 전이므로 레시피 본 코드를 수정하지 않고
비트 일치 테스트와 기간별 학습 행 테스트의 빈 틀만 둔다. B2·B3 구현 시 @unittest.skip을 제거하고 검증을 활성화한다.
"""
import unittest

import numpy as np
import pandas as pd

from test_forecast_performance import installed, real_psycopg

AVAILABLE = installed("sklearn", "pyarrow") and real_psycopg()
SPEC = {"gap": 4.0, "curvature_penalty": 0.25, "half_life": 48}
CALIBRATED = {**SPEC, "recent_short_calibration": 0.5}
CUTOFF = "2021-04"
B1_SKIP_REASON = "B1 빈 테스트 틀: contract-mid-horizons.md 승인 후 B2/B3 구현 단계에서 활성화"


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class MidHorizonsBitIdentityTests(unittest.TestCase):
    """비트 단위 일치 검증 틀 (기획안 §7-1, §7-8, §7-14, plan-a-recipe.md §2-3)."""

    @unittest.skip(B1_SKIP_REASON)
    def test_default_mid_horizons_24_is_bit_identical_to_current_w7(self):
        """mid_horizons 미지정 기본 산출물과 mid_horizons=[24] 명시 산출물의 전 기간(3·6·12·24m) 비트 일치."""
        raise NotImplementedError

    @unittest.skip(B1_SKIP_REASON)
    def test_plan_a_short_3_6_are_bit_identical_to_joint_curve_w2(self):
        """mid_horizons=[12, 24](A안) 산출물의 단기 3·6개월(및 short_model 곡선 3·6·12개월)이 joint_curve 단독과 비트 일치."""
        raise NotImplementedError

    @unittest.skip(B1_SKIP_REASON)
    def test_plan_a_24m_is_bit_identical_to_single_24m_w7(self):
        """mid_horizons=[12, 24] 산출물의 24개월 예측이 mid_horizons=[24] 산출물의 24개월 예측과 비트 일치(시드 격리)."""
        raise NotImplementedError

    @unittest.skip(B1_SKIP_REASON)
    def test_combined_sparse_short_matches_w5_and_mid_matches_plan_a(self):
        """결합 후보(min_count12=1, mid_min_count12=3)의 단기 3·6m == W5, 정상 행 중기 12·24m == A안 비트 일치."""
        raise NotImplementedError


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class HorizonTrainingRowsTests(unittest.TestCase):
    """기간별 학습 행 조건(m + h + 2 <= cutoff, min_count12 vs mid_min_count12) 및 판정 검증 틀."""

    @unittest.skip(B1_SKIP_REASON)
    def test_12m_and_24m_direct_respect_per_horizon_maturity_cutoff(self):
        """기간 h마다 m + h + 2 <= cutoff인 행만 학습에 쓰이며 미래 정답 변조에 예측값이 불변임을 검증."""
        raise NotImplementedError

    @unittest.skip(B1_SKIP_REASON)
    def test_short_uses_min_count12_while_mid_uses_mid_min_count12(self):
        """결합 학습에서 희소 행(count12 < mid_min_count12)의 y12·y24 변조가 중기 직접 모델에 영향을 주지 않음을 검증."""
        raise NotImplementedError

    @unittest.skip(B1_SKIP_REASON)
    def test_sparse_rows_leave_mid_horizons_empty_on_predict(self):
        """희소 행 추론 시 단기(3·6m)는 유한값, 중기(12·24m)는 계약된 비움 표현으로 반환됨을 검증."""
        raise NotImplementedError

    @unittest.skip(B1_SKIP_REASON)
    def test_judge_compares_direct_12m_against_curve_12m_and_sparse_judges_short_only(self):
        """compare_models.judge의 12개월 직접 vs 곡선 12개월(2-3 규칙) 및 단기 전용 sparse_verdict 검증."""
        raise NotImplementedError


if __name__ == "__main__":
    unittest.main()
