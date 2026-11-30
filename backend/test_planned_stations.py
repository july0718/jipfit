"""Tests for planned_stations loader, seed integrity, and leakage-free planned station features."""
from datetime import date
import json
import math
import unittest
from unittest.mock import patch

import pandas as pd

import feature_registry
from feature_providers import planned_stations as provider
import planned_stations


class SeedIntegrityTests(unittest.TestCase):
    def test_bundled_planned_stations_seed_is_valid_and_consistent(self):
        rows, doc = planned_stations.read_seed()
        self.assertGreater(len(rows), 50)
        summary = planned_stations.check_consistency()
        self.assertEqual(summary["total"], len(rows))
        self.assertGreaterEqual(summary["needs_review"], 0)
        self.assertEqual(summary["date_mismatches"], [], f"opened_on mismatches: {summary['date_mismatches']}")

    def test_check_notices_filters_keywords_and_hides_key_on_error(self):
        payload = {
            "tvvWcmBoardB0277New": {
                "row": [
                    {"TITLE": "동북선 도시철도 실시계획 변경 승인 고시", "REG_DATE": "2026-11-10", "DEPT_NM": "철도과"},
                    {"TITLE": "일반 건축물 허가 안내", "REG_DATE": "2026-11-11", "DEPT_NM": "건축과"},
                ]
            }
        }

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(payload).encode("utf-8")

        with patch.object(planned_stations, "urlopen", return_value=FakeResp()):
            found = planned_stations.fetch_rail_notice_candidates("SECRET-KEY")
        self.assertEqual(len(found), 1)
        self.assertIn("동북선", found[0]["title"])

        with patch.object(planned_stations, "urlopen", side_effect=OSError("http://x/SECRET-KEY/")), \
                self.assertRaisesRegex(ValueError, r"OSError") as raised:
            planned_stations.fetch_rail_notice_candidates("SECRET-KEY")
        self.assertNotIn("SECRET-KEY", str(raised.exception))


class PlannedStationProviderTests(unittest.TestCase):
    def test_started_opened_approved_boundaries_and_initial_target_prevent_leakage(self):
        complexes = {"A": (37.5000, 127.0000)}
        keys = pd.DataFrame({"complex_id": ["A"], "area_group": [84]})
        # Station 1: approved 2020-01-01, started 2021-03-01, initial target 2026-06, opened 2025-06-01
        # Station 2: approved 2021-01-01, not yet started (started_on=None), 500m away
        rows = [
            ("예정역1", "신선", 37.5000, 127.0000, date(2020, 1, 1), date(2021, 3, 1), "2026-06", date(2025, 6, 1)),
            ("승인역2", "GTX-C", 37.5045, 127.0000, date(2021, 1, 1), None, "2028-12", None),
        ]

        # Anchor 2021-02: Station 1 is approved but NOT started yet; Station 2 is approved.
        f_before = provider.compute_frame(complexes, rows, keys, "2021-02")
        self.assertTrue(math.isnan(f_before.uc_station_dist_m.iloc[0]))
        self.assertEqual(f_before.uc_stations_1km.iloc[0], 0.0)
        self.assertAlmostEqual(f_before.approved_station_dist_m.iloc[0], 0.0, places=2)

        # Anchor 2021-03: Station 1 started on 2021-03-01 (<= anchor 1st), target 2026-06 -> 63 months.
        f_start = provider.compute_frame(complexes, rows, keys, "2021-03")
        self.assertAlmostEqual(f_start.uc_station_dist_m.iloc[0], 0.0, places=2)
        self.assertEqual(f_start.uc_stations_1km.iloc[0], 1.0)
        self.assertEqual(f_start.uc_months_to_open.iloc[0], 63.0)
        self.assertGreater(f_start.approved_station_dist_m.iloc[0], 400.0)

        # Anchor 2025-06: Station 1 opened on 2025-06-01 (not > anchor 1st) -> no longer under construction!
        f_open = provider.compute_frame(complexes, rows, keys, "2025-06")
        self.assertTrue(math.isnan(f_open.uc_station_dist_m.iloc[0]))
        self.assertEqual(f_open.uc_stations_1km.iloc[0], 0.0)

    def test_no_table_returns_empty_and_provider_definitions_valid(self):
        class EmptyDB:
            def execute(self, sql, params=None):
                return type("R", (), {"fetchone": lambda self: (None,)})()

        keys = pd.DataFrame({"complex_id": ["A"], "area_group": [84]})
        out = provider.compute(EmptyDB(), keys, "2026-11")
        self.assertEqual(out.planned_station_missing.iloc[0], "no_table")
        defs = feature_registry.provider_definitions([provider])
        self.assertEqual(set(defs), {"uc_station_dist_m", "uc_stations_1km", "uc_months_to_open", "approved_station_dist_m"})


if __name__ == "__main__":
    unittest.main()
