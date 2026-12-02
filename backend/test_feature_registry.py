"""Feature registry: aliases in both directions and the time-leak checks of extra features."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import feature_registry as registry
import inference
from model_contract import CURRENT_JOINT_CURVE_FEATURES

OLD, NEW = "gwangjin_apt_index_change_3m", "district_apt_index_change_3m"


def declaration(asof="window", **changes):
    return {"unit": "-", "asof": asof, "missing": "nan", "source": "test table", **changes}


def keyed(values, months=("2025-01", "2025-02"), name="value", **columns):
    return pd.DataFrame({"complex_id": ["A"] * len(months), "area_group": [60] * len(months),
                         "month": list(months), name: values, **columns})


class Named:
    input_kind = "tabular"

    def __init__(self, *features):
        self.features = list(features)

    def predict(self, table, months=(3, 6, 12)):
        self.table = table
        return np.zeros((len(table), 3))


class AliasTests(unittest.TestCase):
    def test_the_core_features_are_the_production_features(self):
        self.assertEqual(len(registry.CORE_FEATURES), 18)
        self.assertEqual(tuple(d.legacy_name or d.name for d in registry.CORE_FEATURES),
                         CURRENT_JOINT_CURVE_FEATURES)
        self.assertEqual([name for name, _ in registry.ALIASES],
                         ["district_apt_index_change_3m", "district_apt_index_change_12m"])

    def test_a_table_gets_both_names_from_either_one(self):
        for given, added in ((OLD, NEW), (NEW, OLD)):
            with self.subTest(given=given):
                found = registry.add_aliases(pd.DataFrame({given: [0.1, np.nan]}))
                pd.testing.assert_series_equal(found[added], found[given], check_names=False)

    def test_a_row_gets_both_names_and_its_extra_values(self):
        for given, added in ((OLD, NEW), (NEW, OLD)):
            with self.subTest(given=given):
                row = registry.expand_row({given: 0.2, "extra": {"households": 100.0}})
                self.assertEqual((row[added], row["households"]), (0.2, 100.0))
        self.assertEqual(registry.expand_row({"extra": '{"households": null}'})["households"], None)
        self.assertEqual(registry.expand_row({"extra": None, "a": 1}), {"extra": None, "a": 1})
        with self.assertRaisesRegex(ValueError, "overwrites"):
            registry.expand_row({"count6": 1.0, "extra": {"count6": 2.0}})

    def test_a_new_model_reads_district_names_from_the_stored_columns(self):
        model = Named("log_current", NEW)
        inference.predict_growth(model, [{"log_current": 7.0, OLD: 0.25}])
        self.assertEqual(model.table[NEW].tolist(), [0.25])

    def test_a_new_model_never_gets_a_silently_empty_column(self):
        with self.assertRaisesRegex(ValueError, "lacks features: households"):
            inference.predict_growth(Named("log_current", "households"), [{"log_current": 7.0}])

    def test_a_missing_value_is_served_only_where_declared(self):
        row = {"complex_id": "A", "extra": {"households": None}}
        for missing, refused in (("nan", False), ("reject_row", True)):
            definitions = {"households": registry.FeatureDef("households", "-", "d", kind="extra", missing=missing)}
            with self.subTest(missing=missing), patch.object(inference, "provider_definitions",
                                                             lambda: definitions):
                if refused:
                    with self.assertRaisesRegex(ValueError, "required value: households"):
                        inference.predict_growth(Named("households"), [row])
                else:
                    inference.predict_growth(Named("households"), [row])


class ServableTests(unittest.TestCase):
    REQUIRED = {"households": registry.FeatureDef("households", "-", "d", kind="extra", missing="reject_row")}

    @staticmethod
    def rows(second=None):
        return [{"complex_id": "A", "log_current": 7.0, "extra": {"households": 10.0}},
                {"complex_id": "B", "log_current": 7.0, "extra": {"households": second}}]

    def test_servable_drops_only_the_row_missing_a_required_value(self):
        model = Named("log_current", "households")
        for second in (None, float("nan"), float("inf")):
            with self.subTest(second=second), patch.object(inference, "provider_definitions", lambda: self.REQUIRED):
                rows = self.rows(second)
                self.assertEqual([row["complex_id"] for row in inference.servable(model, rows)], ["A"])
                self.assertIsNone(inference.required_missing(model, rows[0]))
                self.assertEqual(inference.required_missing(model, rows[1]), "households")

    def test_a_complete_row_set_is_served_whole(self):
        model = Named("log_current", "households")
        with patch.object(inference, "provider_definitions", lambda: self.REQUIRED):
            self.assertEqual(len(inference.servable(model, self.rows(20.0))), 2)

    def test_a_format_1_model_serves_every_row(self):
        model = SimpleNamespace(features=["log_current", "households"])     # No input_kind: format 1.
        with patch.object(inference, "provider_definitions", lambda: self.REQUIRED):
            rows = self.rows()
            self.assertEqual(inference.servable(model, rows), rows)
            self.assertIsNone(inference.required_missing(model, rows[1]))


class CheckExtraTests(unittest.TestCase):
    def refused(self, pattern, frame, declarations):
        with self.assertRaisesRegex(registry.ExtraFeatureError, pattern):
            registry.check_extra(frame, declarations)

    def test_anything_from_the_existence_judgment_is_refused(self):
        cases = [("existence_status", declaration()), ("complex_lifecycle_state", declaration()),
                 ("demolition_confirmed", declaration()),
                 ("flag", declaration(source="complex_lifecycle_state table")),
                 ("flag", declaration(source="건축물대장 멸실 판정")),
                 ("flag", declaration(description="재건축 예정 단지"))]
        for name, declared in cases:
            with self.subTest(name=name, declared=declared):
                self.refused("existence judgment", keyed([1, 2], name=name), {name: declared})

    def test_declarations_must_be_complete_and_new(self):
        self.refused("lacks source", keyed([1, 2]), {"value": declaration(source="")})
        self.refused("undeclared", keyed([1, 2]), {})
        self.refused("already used", keyed([1, 2], name=NEW), {NEW: declaration()})
        self.refused("already used", keyed([1, 2], name="y12"), {"y12": declaration()})
        self.refused("Duplicate", keyed([1, 2], months=("2025-01", "2025-01")), {"value": declaration()})
        self.refused("finite", keyed([1, np.inf]), {"value": declaration()})
        self.refused("numbers", keyed(["a", "b"]), {"value": declaration()})
        self.refused("only static", keyed([1, 2]).drop(columns="month").head(1), {"value": declaration()})
        self.assertEqual(registry.check_extra(keyed([1, np.nan]), {"value": declaration()}), [])

    def test_a_release_value_must_be_known_by_its_month(self):
        declared = {"value": declaration("release")}
        self.refused("need an available_at", keyed([1, 2]), declared)
        for late in (["2025-01-01", "2025-02-02"], ["2025-01-01", None]):
            with self.subTest(late=late):
                self.refused("not available by the first day", keyed([1, 2], available_at=late), declared)
        on_time = keyed([1, 2], available_at=["2024-12-15", "2025-02-01"])
        self.assertEqual(registry.check_extra(on_time, declared), [])

    def test_static_values_are_building_attributes_or_marked_snapshots(self):
        frame = pd.DataFrame({"complex_id": ["A", "B"], "value": [1, 2]})
        self.refused("must declare attribute", frame, {"value": declaration("static")})
        self.refused("must declare attribute", frame, {"value": declaration("static", attribute="price")})
        self.assertEqual(registry.check_extra(frame, {"value": declaration("static", attribute="built_year")}), [])
        warnings = registry.check_extra(frame, {"value": declaration("static", attribute="facility")})
        self.assertEqual(len(warnings), 1)
        self.assertIn("static_assumed: value", warnings[0])
        self.refused("changes between months", keyed([1, 2]),
                     {"value": declaration("static", attribute="supply_area")})

    def test_a_feature_that_follows_the_target_is_reported(self):
        months = [str(m) for m in pd.period_range("2022-01", "2023-12", freq="M")]
        target = np.sin(np.arange(24))
        panel = pd.DataFrame({"month": months, "y12": target, "copy": target * 2,
                              "noise": np.cos(np.arange(24) * 7.3)})
        warnings = registry.leak_warnings(panel, ["copy", "noise"], "2025-04")
        self.assertEqual(len(warnings), 1)
        self.assertIn("copy", warnings[0])
        # Months whose 12-month target is not known by the cutoff are not looked at.
        self.assertEqual(registry.leak_warnings(panel, ["copy"], "2022-01"), [])


class JoinTests(unittest.TestCase):
    PANEL = pd.DataFrame({"complex_id": ["A", "B", "A", "A"], "area_group": [60, 60, 85, 60],
                          "month": ["2025-03", "2025-01", "2025-01", "2025-01"]})

    def test_window_values_need_the_exact_key_and_keep_the_row_order(self):
        frame = keyed([1.0, 3.0], months=("2025-01", "2025-03"))
        joined = registry.join_extra(self.PANEL, frame, {"value": declaration()})
        np.testing.assert_array_equal(joined.value, [3.0, np.nan, np.nan, 1.0])
        pd.testing.assert_frame_equal(joined[list(self.PANEL)], self.PANEL)

    def test_release_values_are_the_latest_published_by_the_anchor(self):
        frame = keyed([1.0, 2.0, np.nan], months=("2025-01", "2025-02", "2025-03"),
                      available_at=["2024-12-20", "2025-01-20", "2025-02-10"])
        panel = pd.DataFrame({"complex_id": ["A"] * 4, "area_group": [60] * 4,
                              "month": ["2025-03", "2025-01", "2024-12", "2025-02"]})
        declared = {"value": declaration("release")}
        self.assertEqual(registry.check_extra(frame, declared), [])
        joined = registry.join_extra(panel, frame, declared)
        # An empty value is not a release, and nothing is used before its publication.
        np.testing.assert_array_equal(joined.value, [2.0, 1.0, np.nan, 2.0])

    def test_static_values_join_on_the_complex_alone(self):
        frame = pd.DataFrame({"complex_id": ["A"], "value": [5.0]})
        joined = registry.join_extra(self.PANEL, frame, {"value": declaration("static", attribute="built_year")})
        np.testing.assert_array_equal(joined.value, [5.0, np.nan, 5.0, 5.0])

    def test_the_file_and_its_declarations_are_read_together(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "extra.csv"
            keyed([1, 2]).to_csv(path, index=False, encoding="utf-8-sig")
            path.with_suffix(".features.json").write_text(json.dumps({"value": declaration()}), encoding="utf-8")
            frame, declarations = registry.read_extra(path)
        self.assertEqual((frame.month.tolist(), list(declarations)), (["2025-01", "2025-02"], ["value"]))


class GroupTests(unittest.TestCase):
    def test_the_groups_follow_the_plan(self):
        self.assertEqual(list(registry.FEATURE_GROUPS),
                         ["activity", "macro", "jeonse", "supply", "complex", "regime_age", "sentiment"])
        self.assertEqual([len(names) for names in registry.FEATURE_GROUPS.values()], [12, 8, 5, 7, 7, 5, 7])
        everything = [name for names in registry.FEATURE_GROUPS.values() for name in names]
        self.assertEqual(len(everything), len(set(everything)))
        self.assertFalse(set(everything) & registry.CORE_NAMES)

    def test_the_base_sets_are_the_core_features_with_and_without_the_calendar_trend(self):
        core = tuple(d.name for d in registry.CORE_FEATURES)
        self.assertEqual(registry.BASE_SETS["core"], core)
        self.assertEqual(len(registry.BASE_SETS["core-time"]), 17)
        self.assertEqual(registry.BASE_SETS["core-time"], tuple(n for n in core if n != "time_index"))


def district_table(values, districts=("11110", "11140"), months=("2025-01", "2025-02", "2025-03"), name="value",
                   **columns):
    rows = [(d, m) for d in districts for m in months]
    return pd.DataFrame({"district": [d for d, _ in rows], "month": [m for _, m in rows],
                         "available_at": [f"{m}-01" for _, m in rows], name: values, **columns})


class DistrictExtraTests(unittest.TestCase):
    RELEASE = {"value": declaration("release")}
    PANEL = pd.DataFrame({"complex_id": ["A", "B", "C", "A"], "area_group": [60, 60, 60, 60],
                          "district": ["11110", "11140", "11110", "11110"],
                          "month": ["2025-03", "2025-03", "2025-01", "2025-02"]})

    def refused(self, pattern, frame, declarations=None):
        with self.assertRaisesRegex(registry.ExtraFeatureError, pattern):
            registry.check_extra(frame, declarations or self.RELEASE)

    def test_a_table_without_complex_id_is_district_level_and_accepted(self):
        frame = district_table([1.0, 2.0, 3.0, 4.0, 5.0, np.nan])
        self.assertEqual(registry.check_extra(frame, self.RELEASE), [])

    def test_a_district_table_takes_release_values_with_month_and_a_five_digit_district(self):
        frame = district_table(np.arange(6.0))
        self.refused("release values only", frame, {"value": declaration("window")})
        self.refused("release values only", frame, {"value": declaration("static", attribute="built_year")})
        self.refused("5-digit", frame.assign(district=["111"] * 3 + ["11140"] * 3))
        self.refused("Duplicate", pd.concat([frame, frame.head(1)], ignore_index=True))
        self.refused("need an available_at", frame.drop(columns="available_at"))
        self.refused("no valid available_at", frame.assign(available_at=[None] + ["2025-01-01"] * 5))
        self.refused("needs a complex_id column", frame.drop(columns="district"))
        self.refused("month must be", frame.assign(month=["2025-1", "2025-2", "2025-3"] * 2))
        self.refused("already used", district_table(np.arange(6.0), name=NEW), {NEW: declaration("release")})
        self.refused("existence judgment", district_table(np.arange(6.0), name="demolition_flag"),
                     {"demolition_flag": declaration("release")})

    def test_each_district_gets_its_own_latest_value_published_by_the_row_month(self):
        frame = district_table([1.0, 2.0, 3.0, 10.0, np.nan, 30.0])
        frame.loc[frame.available_at == "2025-02-01", "available_at"] = "2025-02-20"   # Late for 2025-02.
        joined = registry.join_extra(self.PANEL, frame, self.RELEASE)
        # 11110 2025-03 -> 3.0; 11140 2025-03 -> 30.0; 11110 2025-01 -> 1.0; 11110 2025-02 -> 1.0
        # (the 2025-02 value came out on 02-20, after the anchor).
        np.testing.assert_array_equal(joined.value, [3.0, 30.0, 1.0, 1.0])
        pd.testing.assert_frame_equal(joined[list(self.PANEL)], self.PANEL)

    def test_a_release_after_the_observed_month_is_accepted_and_used_only_once_released(self):
        # Observed 2025-01, released 2025-02-15: a district table may release after its month starts.
        frame = district_table([1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                               available_at=["2025-02-15", "2025-03-15", "2025-04-15"] * 2)
        self.assertEqual(registry.check_extra(frame, self.RELEASE), [])
        panel = pd.DataFrame({"complex_id": ["A"] * 4, "area_group": [60] * 4, "district": ["11110"] * 4,
                              "month": ["2025-02", "2025-03", "2025-04", "2025-05"]})
        joined = registry.join_extra(panel, frame, self.RELEASE)
        np.testing.assert_array_equal(joined.value, [np.nan, 1.0, 2.0, 3.0])

    def test_a_district_without_values_and_a_month_before_the_first_release_stay_empty(self):
        frame = district_table([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
        panel = pd.DataFrame({"complex_id": ["A"] * 3, "area_group": [60] * 3,
                              "district": ["11110", "11999", "11110"], "month": ["2025-02", "2025-02", "2024-12"]})
        joined = registry.join_extra(panel, frame, self.RELEASE)
        np.testing.assert_array_equal(joined.value, [2.0, np.nan, np.nan])

    def test_the_panel_needs_a_district_column(self):
        with self.assertRaisesRegex(registry.ExtraFeatureError, "no district column"):
            registry.join_extra(self.PANEL.drop(columns="district"), district_table(np.arange(6.0)), self.RELEASE)

    def test_complex_tables_still_need_their_own_keys(self):
        frame = keyed([1.0, 2.0], available_at=["2024-12-15", "2025-01-20"], district="11110")
        self.refused("undeclared", frame)


class WithExtraTests(unittest.TestCase):
    def write(self, directory, name, frame, *declared):
        path = Path(directory) / f"{name}.csv"
        frame.to_csv(path, index=False)
        path.with_suffix(".features.json").write_text(json.dumps(
            {column: declaration("release") for column in declared}), encoding="utf-8")
        return path

    def panel(self):
        frame = pd.DataFrame({"complex_id": ["A", "B"], "area_group": [60, 60], "district": ["11110", "11140"],
                              "month": ["2025-02", "2025-02"]})
        return SimpleNamespace(frame=frame, manifest={"extra_features": {}})

    def test_one_path_a_list_and_a_mix_of_key_types_are_joined_in_order(self):
        from model_lab.panel import with_extra

        with TemporaryDirectory() as directory:
            by_district = self.write(directory, "d", district_table([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], name="d_value"),
                                     "d_value")
            by_complex = self.write(directory, "c", keyed([7.0, 8.0], available_at=["2024-12-15", "2025-01-15"],
                                                          name="c_value"), "c_value")
            single, extras = with_extra(self.panel(), by_district)
            self.assertEqual((single.d_value.tolist(), extras.added), ([2.0, 5.0], ["d_value"]))
            single, _ = with_extra(self.panel(), str(by_district))
            self.assertIn("d_value", single)
            frame, extras = with_extra(self.panel(), [by_district, by_complex])
            self.assertEqual(extras.added, ["d_value", "c_value"])
            self.assertEqual(extras.missing, {"d_value": "nan", "c_value": "nan"})
            self.assertEqual(frame.d_value.tolist(), [2.0, 5.0])
            self.assertEqual(frame.c_value.tolist()[0], 8.0)
            self.assertTrue(np.isnan(frame.c_value.tolist()[1]))     # Complex B has no value.
            self.assertEqual(with_extra(self.panel(), [])[1].added, [])

    def test_a_file_that_matches_no_row_or_repeats_a_name_is_refused(self):
        from model_lab.panel import with_extra

        with TemporaryDirectory() as directory:
            other = self.write(directory, "o", district_table([1.0] * 6, districts=("11200", "11215")), "value")
            with self.assertRaisesRegex(ValueError, "No panel row matches"):
                with_extra(self.panel(), other)
            same = self.write(directory, "s", district_table([1.0] * 6), "value")
            with self.assertRaisesRegex(registry.ExtraFeatureError, "already has"):
                with_extra(self.panel(), [same, same])

    def test_a_district_code_keeps_its_text_form(self):
        with TemporaryDirectory() as directory:
            path = self.write(directory, "z", district_table([1.0] * 6, districts=("01110", "11140")), "value")
            self.assertEqual(sorted(registry.read_extra(path)[0].district.unique()), ["01110", "11140"])


def provider(compute, *definitions):
    return SimpleNamespace(__name__="stub_provider", FEATURES=list(definitions), compute=compute)


class ProviderTests(unittest.TestCase):
    KEYS = pd.DataFrame({"complex_id": ["B", "A"], "area_group": [60, 60], "log_current": [1.0, 2.0]})
    HOUSEHOLDS = registry.FeatureDef("households", "호", "세대수", kind="extra", asof="static", missing="nan")

    def test_values_follow_the_row_order(self):
        def compute(db, keys, anchor):
            return pd.DataFrame({"complex_id": ["A"], "area_group": [60], "households": [10]})

        found = registry.compute_extra(None, self.KEYS, pd.Period("2025-01", freq="M"),
                                       [provider(compute, self.HOUSEHOLDS)])
        np.testing.assert_array_equal(found.households, [np.nan, 10.0])
        self.assertEqual(list(registry.compute_extra(None, self.KEYS, None, []).columns), [])

    def test_providers_are_held_to_the_same_rules(self):
        banned = registry.FeatureDef("demolition_confirmed", "-", "d", kind="extra")
        with self.assertRaisesRegex(registry.ExtraFeatureError, "existence judgment"):
            registry.provider_definitions([provider(None, banned)])
        with self.assertRaisesRegex(registry.ExtraFeatureError, "lacks households"):
            registry.compute_extra(None, self.KEYS, None,
                                   [provider(lambda db, keys, anchor: keys, self.HOUSEHOLDS)])

    def test_the_operational_providers_declare_valid_features(self):
        providers = registry.load_providers()
        self.assertEqual([p.__name__.split(".")[-1] for p in providers],
                         ["complex_fundamentals", "district_indicators", "jeonse", "long_macro",
                          "market_activity", "mortgage", "planned_stations", "regime_age", "stations",
                          "supply_pipeline"])
        definitions = registry.provider_definitions(providers)
        self.assertTrue(all(d.kind == "extra" for d in definitions.values()))

    def test_only_a_provider_the_production_model_ignores_may_fail(self):
        def broken(db, keys, anchor):
            raise RuntimeError("no data")

        providers = [provider(broken, self.HOUSEHOLDS)]
        with patch("builtins.print") as printed:
            found = registry.compute_extra(None, self.KEYS, None, providers,
                                           serving_features=lambda: ["log_current"])
        self.assertTrue(found.households.isna().all())
        self.assertIn("RuntimeError", printed.call_args.args[0])
        for serving in (None, lambda: ["households"]):
            with self.subTest(serving=serving), self.assertRaisesRegex(RuntimeError, "no data"):
                registry.compute_extra(None, self.KEYS, None, providers, serving_features=serving)

    def test_providers_receive_the_current_price_of_each_row(self):
        def compute(db, keys, anchor):
            return keys[["complex_id", "area_group"]].assign(households=keys.log_current)

        found = registry.compute_extra(None, self.KEYS, None, [provider(compute, self.HOUSEHOLDS)])
        np.testing.assert_array_equal(found.households, self.KEYS.log_current)


if __name__ == "__main__":
    unittest.main()
