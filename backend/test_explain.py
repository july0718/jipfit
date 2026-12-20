"""Forecast explanations (plan NEW-모델-설명기능 X1): factor table, exact Shapley sums, served totals, baseline file
and the two lab tools."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import explain
from feature_registry import CORE_FEATURES, EXPLAIN_FACTOR_OF, EXPLAIN_FACTORS, FEATURE_GROUPS, provider_definitions
from test_forecast_performance import installed

AVAILABLE = installed("sklearn", "pyarrow")
LEGACY_FEATURES = [d.legacy_name or d.name for d in CORE_FEATURES]     # The production model's columns.


class FactorTable(unittest.TestCase):
    def test_every_known_feature_has_exactly_one_factor(self):
        listed = [name for _, _, names in EXPLAIN_FACTORS for name in names]
        self.assertEqual(len(listed), len(set(listed)), "a feature is listed under two factors")
        known = {name for d in CORE_FEATURES for name in (d.name, d.legacy_name) if name}
        known |= {name for names in FEATURE_GROUPS.values() for name in names}
        known |= set(provider_definitions())
        self.assertEqual(sorted(known - set(EXPLAIN_FACTOR_OF)), [])

    def test_factors_follow_the_table_order_and_legacy_names(self):
        groups = explain.factors(["month_sin", "gwangjin_apt_index_change_3m", "my_csv_column", "log_current"])
        self.assertEqual([key for key, _, _ in groups], ["regional", "price", "calendar", "other"])
        self.assertEqual([list(columns) for _, _, columns in groups], [[1], [3], [0], [2]])
        self.assertEqual(groups[0][1], "지역 시장 흐름")

    def test_the_production_and_candidate_feature_sets_have_six_factors(self):
        self.assertEqual(len(explain.factors(LEGACY_FEATURES)), 6)
        candidate = [d.name for d in CORE_FEATURES if d.name != "time_index"]
        candidate += [*FEATURE_GROUPS["activity"], *FEATURE_GROUPS["macro"]]
        self.assertEqual([key for key, _, _ in explain.factors(candidate)],
                         ["regional", "price", "activity", "macro", "complex", "calendar"])


class Shapley(unittest.TestCase):
    columns = ["a", "b", "c", "d"]
    groups = [("g0", "", np.array([0, 1])), ("g1", "", np.array([2])), ("g2", "", np.array([3]))]

    def table(self, rows=5, seed=3):
        return pd.DataFrame(np.random.default_rng(seed).normal(size=(rows, 4)), columns=self.columns)

    def test_a_linear_model_gets_its_own_terms(self):
        weights = np.array([[1., 2.], [-3., 0.], [0.5, 1.], [2., -1.]])     # Two horizons.
        table, baseline = self.table(), np.array([.1, -.2, .3, 0.])
        reference, parts = explain.group_shapley(lambda t: t.to_numpy() @ weights, table, baseline, self.groups)
        delta = table.to_numpy() - baseline
        expected = np.stack([delta[:, :2] @ weights[:2], delta[:, 2:3] @ weights[2:3], delta[:, 3:] @ weights[3:]],
                            axis=1)
        np.testing.assert_allclose(parts, expected, atol=1e-12)
        np.testing.assert_allclose(reference, np.tile(baseline @ weights, (5, 1)), atol=1e-12)

    def test_an_interaction_is_shared_equally(self):
        table = pd.DataFrame([[2., 0., 3., 0.]], columns=self.columns)
        _, parts = explain.group_shapley(lambda t: (t.a * t.c).to_numpy()[:, None], table, np.zeros(4), self.groups)
        np.testing.assert_allclose(parts[0, :, 0], [3., 3., 0.], atol=1e-12)

    def test_the_parts_add_up_to_the_prediction(self):
        def predict(t):
            x = t.to_numpy()
            return np.column_stack([np.tanh(x[:, 0] * x[:, 2]) + x[:, 1] ** 2, np.maximum(x[:, 3], x[:, 0])])

        table = self.table(rows=40, seed=9)
        reference, parts = explain.group_shapley(predict, table, np.full(4, .3), self.groups, chunk=16)
        np.testing.assert_allclose(reference + parts.sum(axis=1), predict(table), atol=1e-12)

    def test_the_baseline_must_be_finite_and_complete(self):
        for baseline in (np.zeros(3), np.array([0., np.nan, 0., 0.])):
            with self.assertRaises(ValueError):
                explain.group_shapley(lambda t: np.zeros((len(t), 1)), self.table(), baseline, self.groups)


class Percentages(unittest.TestCase):
    def test_percentage_points_add_up_to_the_return(self):
        reference, points, total = explain.percent_points(.02, [.05, -.01, .003])
        self.assertAlmostEqual(reference, 100 * np.expm1(.02))
        self.assertAlmostEqual(total, 100 * np.expm1(.063))
        self.assertAlmostEqual(reference + points.sum(), total, places=12)
        self.assertEqual(list(np.sign(points)), [1., -1., 1.])

    def test_parts_that_cancel_still_add_up(self):
        reference, points, total = explain.percent_points(.01, [.02, -.02])
        self.assertAlmostEqual(reference + points.sum(), total, places=12)

    def test_regime_labels(self):
        self.assertEqual([explain.regime(*pair) for pair in ((.01, .05), (-.01, -.05), (.01, -.05), (-.01, .05))],
                         ["상승", "하락", "반등", "둔화"])
        self.assertIsNone(explain.regime(None, .1))
        self.assertIsNone(explain.regime(float("nan"), .1))


@unittest.skipUnless(AVAILABLE, "scikit-learn and pyarrow are required")
class ServedForecasts(unittest.TestCase):
    """A small joint curve with a calibration bias, called exactly as the service calls the production model."""

    @classmethod
    def setUpClass(cls):
        from joint_model import JointCurve
        from lab_fixtures import fold_frame

        frame = fold_frame()
        horizons = np.array([3, 6, 12])
        available = pd.PeriodIndex(frame.month, freq="M").asi8[:, None] + horizons + 2
        y = frame[["y3", "y6", "y12"]].to_numpy(float)
        cls.model = JointCurve({"iterations": 20, "half_life": 48, "recent_short_calibration": .5},
                               LEGACY_FEATURES).fit(frame, y, available, "2025-06")
        cls.baseline = frame[LEGACY_FEATURES].median().to_numpy(float)
        latest = frame.loc[frame.month == frame.month.max()]
        gangnam = latest.loc[latest.district == "11680"].head(2)
        cls.rows = [*latest.loc[latest.district != "11680"].head(4).to_dict("records"),
                    *gangnam.to_dict("records")]

    def test_the_model_has_a_calibration_to_report(self):
        self.assertIsNotNone(self.model.bias_audit_)
        self.assertTrue(np.any(explain.model_correction(self.model, [3, 6, 12]) != 0))

    def check_totals(self):
        from inference import forecast_many

        served = forecast_many(self.model, self.rows)
        explained = explain.explain_rows(self.model, self.rows, self.baseline)
        for forecast, explanation in zip(served, explained, strict=True):
            for item, part in zip(forecast["forecasts"], explanation["horizons"], strict=True):
                self.assertEqual(item["months"], part["months"])
                self.assertAlmostEqual(part["return_percent"], item["return_percent"], places=9)
                points = sum(factor["percent_points"] for factor in part["factors"])
                self.assertAlmostEqual(part["reference_percent"] + points, item["return_percent"], places=9)
                self.assertEqual([f["key"] for f in part["factors"]],
                                 ["regional", "price", "activity", "macro", "complex", "calendar", "correction"])
        return explained

    def test_the_parts_add_up_to_the_served_return(self):
        self.check_totals()

    def test_the_reference_offset_of_the_indexed_price_is_model_correction(self):
        with patch.dict(os.environ, {"JIPFIT_INDEXED_REFERENCE": "1"}):
            explained = self.check_totals()
        # 강남 12m keeps the original reference: its offset (log_current - indexed) is part of the correction.
        gangnam = explained[-1]["horizons"][2]["factors"][-1]["log"]
        other = explained[0]["horizons"][2]["factors"][-1]["log"]
        self.assertAlmostEqual(gangnam - other, -0.01, places=9)

    def wrapped(self, **attributes):
        """The joint curve behind a mid_direct-like front (contract-mid-horizons §4: short_model, horizon_sources)."""
        curve = self.model

        class Front:
            input_kind = "tabular"
            features = list(curve.features)
            horizons = (3, 6, 12)
            short_model = curve
            spec = {}

            def predict(self, table, months=None):
                return curve.predict(table, months=[3, 6, 12])

        front = Front()
        for name, value in attributes.items():
            setattr(front, name, value)
        return front

    def test_a_direct_horizon_has_no_model_correction(self):
        own = explain.model_correction(self.model, [3, 6, 12])
        curve = self.wrapped(horizon_sources={"3": "curve", "6": "curve", "12": "curve"})
        np.testing.assert_array_equal(explain.model_correction(curve, [3, 6, 12]), own)
        direct = self.wrapped(horizon_sources={"3": "curve", "6": "curve", "12": "direct"})
        np.testing.assert_array_equal(explain.model_correction(direct, [3, 6, 12]), [own[0], own[1], 0.0])
        np.testing.assert_array_equal(explain.model_correction(self.wrapped(), [3, 6, 12]), own)    # Default curve.

    def test_a_sparse_row_is_explained_for_the_short_group_only(self):
        from inference import forecast_many

        front = self.wrapped(spec={"eligibility": {"min_count12": 1}})
        rows = [{**self.rows[0], "count12": 2}, self.rows[1]]
        served = forecast_many(front, rows)
        explained = explain.explain_rows(front, rows, self.baseline)
        self.assertEqual([part["months"] for part in explained[0]["horizons"]], [3, 6])
        self.assertEqual([part["months"] for part in explained[1]["horizons"]], [3, 6, 12])
        for forecast, explanation in zip(served, explained, strict=True):
            self.assertEqual([item["months"] for item in forecast["forecasts"]],
                             [part["months"] for part in explanation["horizons"]])
            for item, part in zip(forecast["forecasts"], explanation["horizons"], strict=True):
                self.assertAlmostEqual(part["return_percent"], item["return_percent"], places=9)

    def test_every_row_gets_a_regime(self):
        explained = explain.explain_rows(self.model, self.rows, self.baseline)
        self.assertTrue(all(item["regime"] in ("상승", "하락", "반등", "둔화") for item in explained))


    # X4: the /api/predict field.
    def test_the_api_field_has_parts_sentences_regime_and_a_note(self):
        found = explain.api_explanation(self.model, self.rows[0], self.baseline)
        self.assertEqual(set(found), {"baseline", "regime", "regime_sentence", "horizons", "reference_help", "origin_help", "usual", "school_reference", "future_info", "nearby", "note"})
        self.assertEqual(found["note"], explain.NOTE)
        self.assertIn(found["regime"], explain.REGIME_SENTENCES)
        self.assertIn(self.rows[0]["complex_id"].split(" ")[1], found["regime_sentence"])
        for item in found["horizons"]:
            points = sum(f["percent_points"] for f in item["factors"])
            self.assertAlmostEqual(item["reference_percent"] + points, item["return_percent"], places=9)
            self.assertEqual(item["sentences"][0],
                             f"{explain.period(item['months'])} 뒤 예상 변화율은 {item['return_percent']:+.1f}%입니다.")
            self.assertTrue(item["sentences"][1].startswith("평범한 조건의 단지라면"))
            self.assertLessEqual(len(item["sentences"]), 4 + explain.SENTENCE_MAX)  # + the school line
            self.assertEqual(set(item["factors"][0]), {"key", "label", "percent_points", "evidence"})
            # Factors of other models (전세·공급·심리) stay in the table only.
            self.assertFalse({f["key"] for f in item["factors"]} & {"jeonse", "supply", "sentiment"})

    def test_the_reference_splits_into_the_training_mean_and_usual_conditions(self):
        found = explain.api_explanation(self.model, self.rows[0], self.baseline)
        for item in found["horizons"]:
            origin = item["origin"]
            self.assertAlmostEqual(origin["percent"] + origin["condition_points"], item["reference_percent"], places=9)
            self.assertEqual(origin["rows"], self.model.training_tasks_[str(item["months"])])
        # Without trees the curve predicts exactly its starting growth.
        months = [item["months"] for item in found["horizons"]]
        heads = (self.model.velocity_, self.model.curvature_)
        start = np.array([float(np.ravel(head._baseline_prediction)[0]) for head in heads])
        from joint_model import basis
        np.testing.assert_allclose([explain.training_origin(self.model, months)[m][0] for m in months],
                                   basis(months) @ start, atol=1e-12)
        self.assertEqual(explain.training_origin(object(), [3]), {})
        self.assertIn(explain.ORIGIN_LIMIT, found["origin_help"])

    def test_the_evidence_is_the_rows_own_input_next_to_the_usual_one(self):
        found = explain.api_explanation(self.model, self.rows[0], self.baseline)
        shown = [fact for item in found["horizons"] for factor in item["factors"] for fact in factor["evidence"]]
        self.assertTrue(shown)
        self.assertTrue(all(set(fact) == {"label", "value", "usual"} for fact in shown))
        self.assertTrue(all(len(f["evidence"]) <= explain.EVIDENCE_MAX for i in found["horizons"] for f in i["factors"]))
        self.assertIn("전용 ㎡당 가격", [fact["label"] for fact in found["usual"]])
        self.assertIn("구 매매지수 1년", [fact["label"] for fact in found["usual"]])    # Legacy column name.

    def test_a_change_that_rounds_to_zero_has_no_sign(self):
        self.assertEqual([explain._percent(v) for v in (.0002, -.0002, .05)], ["0.0%", "0.0%", "+5.1%"])

    def test_a_reference_price_gap_is_not_called_a_model_correction(self):
        with patch.object(self.model, "bias_", np.zeros(2)), patch.dict(os.environ, {"JIPFIT_INDEXED_REFERENCE": "1"}):
            gangnam, other = explain.explain_rows(self.model, [self.rows[-1], self.rows[0]], self.baseline)
        self.assertEqual([item["factors"][-1]["label"] for item in gangnam["horizons"]],
                         ["모델 보정", "모델 보정", "기준가 차이"])
        self.assertEqual(other["horizons"][2]["factors"][-1]["label"], "모델 보정")
        factor = {"key": "correction", "label": "기준가 차이", "percent_points": 4.1}
        line = explain.sentences({"months": 12, "reference_percent": 1., "return_percent": 5.1, "factors": [factor]})[2]
        self.assertTrue(line.startswith("화면의 예측 기준가는") and line.endswith("올렸습니다(+4.1%p)."))

    def test_school_context_is_optional_and_does_not_change_the_forecast(self):
        row = {**self.rows[0], "complex_id": "서울특별시 강남구 대치동|1014-3|대치삼성"}
        result = explain.api_explanation(self.model, row, self.baseline)
        info = result.pop("school_reference")
        self.assertEqual(info["school_group"], "강남서초")
        self.assertEqual([school["distance_m"] for school in info["middle_schools"]], [172, 696, 761])
        self.assertEqual(info["group_count"], 11)
        self.assertEqual(info["ranks"]["retake_rate"], 1)
        with patch.object(explain, "_school_snapshot", return_value={}):
            missing = explain.api_explanation(self.model, row, self.baseline)
            self.assertIsNone(missing.pop("school_reference"))
        # Only the added school line differs.
        for item in result["horizons"]:
            item["sentences"] = [line for line in item["sentences"] if not line.startswith("이 단지 주변 학군은")]
        self.assertEqual(result, missing)
        row["complex_id"] = "서울특별시 서대문구 홍은동|13-25|북한산두산위브2차"
        self.assertIsNone(explain.api_explanation(self.model, row, self.baseline)["school_reference"])

    def test_a_top_school_area_adds_one_line_and_leaves_the_numbers_alone(self):
        top = {**self.rows[0], "complex_id": "서울특별시 강남구 대치동|1014-3|대치삼성"}
        plain = {**self.rows[0], "complex_id": "서울특별시 노원구 공릉동|366-15|테라파크뷰"}
        self.assertTrue(explain.school_reference(top["complex_id"])["mid_top20"])
        self.assertFalse(explain.school_reference(plain["complex_id"])["mid_top20"])
        with_line = explain.api_explanation(self.model, top, self.baseline)
        without = explain.api_explanation(self.model, plain, self.baseline)
        with patch.object(explain, "_school_snapshot", return_value={}):
            unknown = explain.api_explanation(self.model, top, self.baseline)
        self.assertIsNone(unknown["school_reference"])
        for found, bare in zip(with_line["horizons"], unknown["horizons"], strict=True):
            self.assertEqual(found["factors"], bare["factors"])
            self.assertEqual(found["return_percent"], bare["return_percent"])
            extra = [line for line in found["sentences"] if line.startswith("이 단지 주변 학군은 서울 상위권입니다.")]
            largest = max(found["factors"], key=lambda f: abs(f["percent_points"]))
            if abs(largest["percent_points"]) < explain.SENTENCE_MIN_POINTS:
                self.assertEqual(extra, [])
            else:
                self.assertEqual(found["sentences"][-1], extra[0])
                self.assertIn(f"주로 {largest['label']}", extra[0])
            self.assertEqual([line for line in found["sentences"] if line not in extra], bare["sentences"])
        for item in without["horizons"]:
            self.assertFalse([line for line in item["sentences"] if "학군" in line])

    def test_an_explanation_failure_or_a_missing_baseline_gives_none(self):
        import inference

        self.assertIsNone(inference.explanation(self.model, self.rows[0], None))
        with self.assertLogs("inference", "ERROR"):
            self.assertIsNone(inference.explanation(self.model, self.rows[0], self.baseline[:3]))

    def test_the_service_reads_the_baseline_of_its_own_model_only(self):
        import inference

        with TemporaryDirectory() as directory:
            path = Path(directory) / explain.BASELINE_FILE
            sha = "c" * 64
            with patch.object(inference, "model_fingerprint", lambda: {"sha256": sha}):
                with self.assertLogs("inference", "WARNING"):
                    self.assertIsNone(inference.load_explain_baseline(self.model, path))
                medians = dict(zip(self.model.features, self.baseline))
                path.write_text(json.dumps(explain.baseline_document(sha, "m", "2025-06", medians, {})),
                                encoding="utf-8")
                np.testing.assert_array_equal(inference.load_explain_baseline(self.model, path), self.baseline)
            with patch.object(inference, "model_fingerprint", lambda: {"sha256": "d" * 64}),                     self.assertLogs("inference", "WARNING"):
                self.assertIsNone(inference.load_explain_baseline(self.model, path))


class Sentences(unittest.TestCase):
    def horizon(self, **points):
        factors = [{"key": key, "label": key, "percent_points": value} for key, value in points.items()]
        return {"months": 12, "reference_percent": 2.0, "return_percent": 2.0 + sum(points.values()),
                "factors": factors}

    def test_the_largest_parts_of_at_least_0_3_points_are_named_largest_first(self):
        lines = explain.sentences(self.horizon(regional=-1.25, macro=0.8, price=0.1, activity=0.5,
                                               calendar=-0.4))
        self.assertEqual(lines, ["1년 뒤 예상 변화율은 +1.8%입니다.",
                                 "평범한 조건의 단지라면 +2.0%로 예상합니다.",
                                 "지역 아파트 매매지수의 흐름이 예상치를 낮췄습니다(-1.2%p).",
                                 "금리와 경제 지표가 예상치를 올렸습니다(+0.8%p).",
                                 "거래량과 주변 단지의 거래 흐름이 예상치를 올렸습니다(+0.5%p).",
                                 "주요 요인만 보여 드려 합계가 다를 수 있습니다."])

    def test_every_named_part_needs_no_partial_line(self):
        lines = explain.sentences(self.horizon(macro=-6.7, price=-1.9, activity=-1.7, regional=0.0, calendar=0.01))
        self.assertEqual(lines[-1], "거래량과 주변 단지의 거래 흐름이 예상치를 낮췄습니다(-1.7%p).")

    def test_small_parts_only_say_none_moved_the_forecast_by_0_3_points(self):
        lines = explain.sentences(self.horizon(macro=0.1, correction=-0.2))
        self.assertEqual(lines[2:], ["개별 요인이 예상치를 바꾼 폭은 각각 0.3%p 미만입니다.",
                                     "주요 요인만 보여 드려 합계가 다를 수 있습니다."])

    def test_a_top_school_area_names_the_largest_part_in_each_horizon(self):
        horizon = {**self.horizon(regional=-1.25, macro=0.8, price=0.1), "months": 6}
        horizon["factors"][0]["label"], horizon["factors"][1]["label"] = "지역 시장 흐름", "금리·거시"
        lines = explain.sentences(horizon, True)
        self.assertEqual(lines[:-1], explain.sentences(horizon))
        self.assertEqual(lines[-1], "이 단지 주변 학군은 서울 상위권입니다. 학군의 가치는 이미 현재 가격에 반영돼 있어, "
                                    "이 예측은 주로 지역 시장 흐름이 좌우합니다.")
        horizon["factors"][0]["percent_points"] = 0.2
        self.assertTrue(explain.sentences(horizon, True)[-1].endswith("주로 금리·거시가 좌우합니다."))

    def test_the_josa_follows_the_final_sound(self):
        self.assertEqual({word: explain.subject_josa(word) for word in
                          ("지역 시장 흐름", "금리·거시", "거래 활동", "단지 특성", "전세 시장", "모델 보정", "기타", "ABC")},
                         {"지역 시장 흐름": "이", "금리·거시": "가", "거래 활동": "이", "단지 특성": "이",
                          "전세 시장": "이", "모델 보정": "이", "기타": "가", "ABC": "이(가)"})
        for key, label in explain.LABELS.items():
            self.assertIn(explain.subject_josa(label), ("이", "가"), key)

    def test_a_quiet_horizon_gets_no_school_line(self):
        lines = explain.sentences(self.horizon(macro=0.1, correction=-0.2), True)
        self.assertEqual(lines, explain.sentences(self.horizon(macro=0.1, correction=-0.2)))
        self.assertFalse([line for line in lines if "학군" in line])

    def test_the_period_reads_in_years_from_12_months(self):
        self.assertEqual([explain.period(m) for m in (3, 6, 12, 24)], ["3개월", "6개월", "1년", "2년"])
        self.assertEqual(explain.REGIME_SENTENCES["반등"].format(district="광진구"),
                         "광진구 아파트 매매지수는 1년 전보다 낮지만 3개월 전보다 높습니다.")


class SentenceTables(unittest.TestCase):
    """X3 replaces the sentence tables only; these checks catch a broken template before it is served."""

    @staticmethod
    def fields(template):
        from string import Formatter

        return {name for _, name, _, _ in Formatter().parse(template) if name is not None}

    def test_every_template_uses_only_its_placeholders(self):
        tables = {"REGIME_SENTENCES": explain.REGIME_SENTENCES, "FACTOR_SENTENCES": explain.FACTOR_SENTENCES,
                  "REFERENCE_SENTENCE": {"": explain.REFERENCE_SENTENCE},
                  "QUIET_SENTENCE": {"": explain.QUIET_SENTENCE}, "TOTAL_SENTENCE": {"": explain.TOTAL_SENTENCE},
                  "PARTIAL_SENTENCE": {"": explain.PARTIAL_SENTENCE},
                  "SCHOOL_SENTENCE": {"": explain.SCHOOL_SENTENCE}}
        self.assertEqual(set(tables), set(explain.SENTENCE_FIELDS))
        for name, table in tables.items():
            for key, template in table.items():
                with self.subTest(table=name, key=key):
                    self.assertLessEqual(self.fields(template), explain.SENTENCE_FIELDS[name])
                    self.assertTrue(template.strip())

    def test_every_factor_and_regime_has_a_sentence(self):
        self.assertLessEqual({key for key, _, _ in EXPLAIN_FACTORS} | {"correction", "other"},
                             set(explain.FACTOR_SENTENCES))
        self.assertEqual(set(explain.REGIME_SENTENCES), {"상승", "하락", "반등", "둔화"})
        self.assertEqual(set(explain.DIRECTIONS), {"up", "down"})


class BaselineFile(unittest.TestCase):
    def write(self, directory, **changes):
        document = explain.baseline_document("a" * 64, "m@2026-11", "2026-11", {"x": 1., "y": 2.}, {})
        path = Path(directory) / explain.BASELINE_FILE
        path.write_text(json.dumps({**document, **changes}), encoding="utf-8")
        return path

    def test_the_baseline_is_read_for_its_own_model_only(self):
        with TemporaryDirectory() as directory:
            path = self.write(directory)
            np.testing.assert_array_equal(explain.read_baseline(path, "a" * 64, ["x", "y"]), [1., 2.])
            for sha, features in (("b" * 64, ["x", "y"]), ("a" * 64, ["y", "x"]), ("a" * 64, ["x"])):
                with self.assertRaises(explain.ExplanationUnavailable):
                    explain.read_baseline(path, sha, features)
            with self.assertRaises(explain.ExplanationUnavailable):
                explain.read_baseline(Path(directory) / "absent.json", "a" * 64, ["x", "y"])

    def test_a_feature_without_any_value_is_refused(self):
        frame = pd.DataFrame({"x": [1., 3., np.nan], "y": [np.nan] * 3})
        self.assertEqual(explain.baseline_values(frame, ["x"]), {"x": 2.})
        with self.assertRaises(ValueError):
            explain.baseline_values(frame, ["x", "y"])


class TrainingRowsTests(unittest.TestCase):
    """explain_baseline.training_rows follows contract-mid-horizons §2: mid targets count on eligible rows only."""

    def test_a_sparse_row_with_only_a_mid_target_is_not_a_training_row(self):
        from model_lab.explain_baseline import training_rows

        nan = np.nan
        frame = pd.DataFrame({
            "month": ["2020-01"] * 4 + ["2024-01"],
            "count12": [5., 2., 5., 2., 2.],
            "eligible": [True, False, True, False, False],
            "y3": [.1, .1, nan, nan, nan], "y6": [nan] * 5, "y12": [nan] * 5,
            "y24": [nan, nan, .2, .2, .2]})
        rows = lambda eligibility: training_rows(frame, {"format": 2, "cutoff": "2024-06", "horizons": [3, 6, 12, 24],
                                                        **({"eligibility": eligibility} if eligibility else {})})
        self.assertEqual(list(rows({"min_count12": 1}).index), [0, 1, 2])
        self.assertEqual(list(rows(None).index), [0, 2])


@unittest.skipUnless(AVAILABLE, "scikit-learn and pyarrow are required")
class LabTools(unittest.TestCase):
    """train_candidate -> explain_baseline -> explain_panel on the synthetic fold panel."""

    @classmethod
    def setUpClass(cls):
        import lab_fixtures
        from model_lab import train_candidate

        cls.panel = lab_fixtures.fold_panel_directory()
        cls.temporary = TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        spec = cls.root / "spec.json"
        spec.write_text(json.dumps({"iterations": 20, "half_life": 48, "recent_short_calibration": .5}),
                        encoding="utf-8")
        cls.model = cls.root / "candidate.joblib"
        with redirect_stdout(StringIO()):
            train_candidate.main(["--panel", str(cls.panel), "--recipe", "joint_curve", "--spec", str(spec),
                                  "--cutoff", "2025-06", "--output", str(cls.model)])

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def baseline(self, name="baseline.json"):
        from model_lab import explain_baseline

        output = self.root / name
        if not output.exists():
            with redirect_stdout(StringIO()):
                explain_baseline.main(["--model", str(self.model), "--panel", str(self.panel),
                                       "--output", str(output)])
        return output

    def test_the_baseline_is_the_median_of_the_training_rows(self):
        from model_lab.panel import file_sha256, load_panel

        document = json.loads(self.baseline().read_text(encoding="utf-8"))
        self.assertEqual(document["model_sha256"], file_sha256(self.model))
        frame = load_panel(self.panel).frame
        known = pd.PeriodIndex(frame.month, freq="M") <= pd.Period("2025-01", freq="M")    # y3 known by 2025-06
        rows = frame.loc[known & frame.eligible & frame.y3.notna()]
        self.assertEqual(document["source"]["rows"], len(rows))
        self.assertAlmostEqual(document["features"]["momentum6"], float(rows.momentum6.median()))
        self.assertEqual(document["source"]["months"][1], "2025-01")

    def test_an_existing_baseline_needs_replace(self):
        from model_lab import explain_baseline

        output = self.baseline()
        with redirect_stdout(StringIO()), patch("sys.stderr", StringIO()), self.assertRaises(SystemExit):
            explain_baseline.main(["--model", str(self.model), "--panel", str(self.panel), "--output", str(output)])

    def test_the_panel_contributions_add_up(self):
        from model_lab import explain_panel

        output = self.root / "contributions.csv"
        with redirect_stdout(StringIO()) as printed:
            explain_panel.main(["--model", str(self.model), "--baseline", str(self.baseline()),
                                "--panel", str(self.panel), "--months", "2024-01:2024-02,2025-06",
                                "--output", str(output)])
        table = pd.read_csv(output)
        self.assertEqual(sorted(table.month.unique()), ["2024-01", "2024-02", "2025-06"])
        self.assertEqual(sorted(table.horizon.unique()), [3, 6, 12])
        self.assertLessEqual(table.sum_error.abs().max(), explain.SUM_TOLERANCE)
        self.assertTrue(table.correction.ne(0).any())
        self.assertTrue(table.loc[table.month == "2024-01", "actual"].notna().all())
        self.assertIn("합 일치", printed.getvalue())

    def test_a_sparse_artifact_explains_its_sparse_rows_for_the_short_group_only(self):
        """contract-mid-horizons §3: a min_count12=1 artifact has no 12-month line for its sparse rows."""
        from model_lab import explain_baseline, explain_panel, train_candidate

        spec = self.root / "sparse-spec.json"
        spec.write_text(json.dumps({"iterations": 20, "half_life": 48, "eligibility": {"min_count12": 1}}),
                        encoding="utf-8")
        model = self.root / "sparse.joblib"
        baseline = self.root / "sparse-baseline.json"
        output = self.root / "sparse-contributions.csv"
        with redirect_stdout(StringIO()):
            train_candidate.main(["--panel", str(self.panel), "--recipe", "joint_curve", "--spec", str(spec),
                                  "--cutoff", "2025-06", "--output", str(model)])
            explain_baseline.main(["--model", str(model), "--panel", str(self.panel), "--output", str(baseline)])
            explain_panel.main(["--model", str(model), "--baseline", str(baseline), "--panel", str(self.panel),
                                "--months", "2025-06", "--output", str(output)])
        table = pd.read_csv(output)
        sparse = table.complex_id.isin(set(table.loc[table.horizon == 3, "complex_id"])
                                       - set(table.loc[table.horizon == 12, "complex_id"]))
        self.assertTrue(sparse.any())
        self.assertEqual(sorted(table.loc[sparse, "horizon"].unique()), [3, 6])
        self.assertEqual(sorted(table.loc[~sparse, "horizon"].unique()), [3, 6, 12])
        self.assertLessEqual(table.sum_error.abs().max(), explain.SUM_TOLERANCE)

    def test_a_baseline_of_another_model_is_refused(self):
        from model_lab import explain_panel

        other = self.root / "other.json"
        document = json.loads(self.baseline().read_text(encoding="utf-8"))
        other.write_text(json.dumps({**document, "model_sha256": "0" * 64}), encoding="utf-8")
        with redirect_stdout(StringIO()), patch("sys.stderr", StringIO()), self.assertRaises(SystemExit):
            explain_panel.main(["--model", str(self.model), "--baseline", str(other), "--panel", str(self.panel),
                                "--output", str(self.root / "never.csv")])
        self.assertFalse((self.root / "never.csv").exists())


if __name__ == "__main__":
    unittest.main()
