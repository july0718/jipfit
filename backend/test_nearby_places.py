import csv
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import facilities
import nearby_places

ROOT = Path(__file__).resolve().parent
SEED = ROOT / "facilities_seed"
# The former data/nearby_places.json (2026-12-17) held 9,292 complexes. This is the SHA-256 of its
# canonical complexes object (sorted keys, sorted complex ids, compact JSON, UTF-8); the test below
# recomputes every complex from the seed catalogs and must reproduce it exactly.
SNAPSHOT_SHA256 = "4d583b32f1f82d9a490a4b4177e1181afa02ac99325555578823adb92746bdb1"
SNAPSHOT_COUNT = 9292
HOME = {"complex_id": "서울특별시 광진구 구의동|1|현대", "latitude": 37.5, "longitude": 127.1}


def seed_catalog():
    return {source: json.loads((SEED / f"{source}.json").read_text(encoding="utf-8"))["rows"]
            for source in facilities.NEARBY_SOURCES}


class SeedSnapshotTests(unittest.TestCase):
    def test_bundled_catalogs_and_the_park_exclusion(self):
        catalog = seed_catalog()
        self.assertEqual({source: len(rows) for source, rows in catalog.items()},
                         {"marts": 91, "hospitals": 59, "parks": 413, "academies": 8469})
        self.assertEqual(facilities.load_park_exclusions(),
                         {("답십리근린공원", 37.507396, 127.0626512)})
        # The raw park snapshot keeps all 413 rows; the wrong coordinate is excluded only when computing.
        excluded = [row for row in catalog["parks"] if row[0] == "답십리근린공원"]
        self.assertEqual([(row[0], row[2], row[3]) for row in excluded],
                         [("답십리근린공원", 37.507396, 127.0626512)])
        self.assertGreaterEqual(excluded[0][1], 10000.0)

    def test_seed_computation_matches_the_former_snapshot_for_all_9292_complexes(self):
        with (ROOT / "data" / "future_info_sources" / "complexes.csv").open(encoding="utf-8", newline="") as handle:
            complexes = [{"complex_id": row["complex_id"],
                          "latitude": float(row["latitude"]), "longitude": float(row["longitude"])}
                         for row in csv.DictReader(handle)]
        self.assertEqual(len(complexes), SNAPSHOT_COUNT)
        computed = facilities.compute_nearby(complexes, seed_catalog())
        self.assertEqual(len(computed), SNAPSHOT_COUNT)
        self.assertTrue(all(item is not None for item in computed.values()))
        canonical = json.dumps({key: computed[key] for key in sorted(computed)},
                               ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        self.assertEqual(hashlib.sha256(canonical.encode("utf-8")).hexdigest(), SNAPSHOT_SHA256)
        self.assertEqual(computed["서울특별시 강남구 대치동|1014-3|대치삼성"], {
            "mart": {"name": "롯데백화점(강남점)", "distance_m": 451,
                     "latitude": 37.4969364, "longitude": 127.0533431},
            "hospital": {"name": "연세대학교의과대학 강남세브란스병원", "distance_m": 1138,
                         "latitude": 37.4929296, "longitude": 127.0462683},
            "park": {"name": "한티근린공원", "distance_m": 359,
                     "latitude": 37.49524119, "longitude": 127.0622107},
            "academy_count_1km": 947})
        self.assertEqual(nearby_places.SEED_AS_OF, "2026-12-17")
        self.assertEqual(nearby_places.SOURCE,
                         "서울 열린데이터광장 대규모점포·병원 인허가 및 주요 공원, 공공데이터포털 전국도시공원정보표준데이터"
                         "(서울 1만㎡ 이상), 나이스 학원교습소정보(입시·검정 및 보습 학원)")


class ComputeNearbyTests(unittest.TestCase):
    CATALOG = {
        "marts": [["가까운마트", "대형마트", "주소 1", 37.5, 127.1],
                  ["먼마트", "대형마트", "주소 2", 37.52, 127.1]],
        "hospitals": [["병원", "주소 3", 37.5, 127.1]],
        "parks": [["공원", 10000.0, 37.5, 127.1]],
        "academies": [["주소 4", 37.5, 127.1], ["주소 4", 37.5, 127.1], ["주소 5", 37.52, 127.1]],
    }

    def test_nearest_rows_and_academy_count_use_the_old_formula(self):
        found = facilities.compute_nearby([HOME], self.CATALOG, exclusions=set())[HOME["complex_id"]]
        self.assertEqual(found["mart"], {"name": "가까운마트", "distance_m": 0,
                                         "latitude": 37.5, "longitude": 127.1})
        self.assertEqual(found["hospital"], {"name": "병원", "distance_m": 0,
                                             "latitude": 37.5, "longitude": 127.1})
        self.assertEqual(found["park"], {"name": "공원", "distance_m": 0,
                                         "latitude": 37.5, "longitude": 127.1})
        # Two academies share one coordinate and both count; the one 2.2 km away does not.
        self.assertEqual(found["academy_count_1km"], 2)
        self.assertAlmostEqual(facilities.distance(37.5, 127.1, 37.51, 127.1), 1111.950802335108, places=6)

    def test_equal_distances_keep_the_earlier_row(self):
        twins = [["먼저", "대형마트", "주소 1", 37.5, 127.1], ["나중", "백화점", "주소 2", 37.5, 127.1]]
        found = facilities.compute_nearby([HOME], {**self.CATALOG, "marts": twins}, exclusions=set())
        self.assertEqual(found[HOME["complex_id"]]["mart"]["name"], "먼저")

    def test_excluded_park_coordinate_is_skipped_when_computing(self):
        parks = [["나쁜공원", 10000.0, 37.5, 127.1], ["좋은공원", 10000.0, 37.52, 127.1]]
        found = facilities.compute_nearby(
            [HOME], {**self.CATALOG, "parks": parks},
            exclusions={("나쁜공원", 37.5, 127.1)})[HOME["complex_id"]]
        self.assertEqual(found["park"]["name"], "좋은공원")
        self.assertGreater(found["park"]["distance_m"], 2000)

    def test_missing_catalogs_and_unlocated_complexes(self):
        found = facilities.compute_nearby([HOME], {})[HOME["complex_id"]]
        self.assertEqual(found, {"mart": None, "hospital": None, "park": None, "academy_count_1km": 0})
        unplaced = {"complex_id": "u", "latitude": None, "longitude": 127.1}
        self.assertIsNone(facilities.compute_nearby([unplaced], self.CATALOG)["u"])


class NearbyReadTests(unittest.TestCase):
    ITEM = {"mart": {"name": "가까운마트", "distance_m": 451, "latitude": 37.4969364, "longitude": 127.0533431},
            "hospital": None, "park": None, "academy_count_1km": 947}

    def test_seed_only_reads_use_the_bundled_date_and_keep_the_old_shape(self):
        row = {"nearby": self.ITEM, "refreshed_month": None}
        with patch.object(nearby_places, "_fetch", return_value=row) as fetch:
            data = nearby_places.nearby("complex-1")
        self.assertEqual(data, {**self.ITEM, "source": nearby_places.SOURCE,
                                "as_of": "2026-12-17", "note": "예측에 쓰지 않은 참고 정보"})
        fetch.assert_called_once_with("complex-1")

    def test_as_of_is_the_oldest_monthly_source_or_the_seed_date(self):
        row = {"nearby": self.ITEM, "refreshed_month": "2026-12"}
        with patch.object(nearby_places, "_fetch", return_value=row):
            self.assertEqual(nearby_places.nearby("complex-1")["as_of"], "2026-12")
        self.assertIn("min(fs.refreshed_month)", " ".join(nearby_places.QUERY.split()))

    def test_missing_rows_bad_geometry_and_failures_return_none(self):
        for row in (None, {"nearby": None, "refreshed_month": None}, {"nearby": [], "refreshed_month": None}):
            with patch.object(nearby_places, "_fetch", return_value=row):
                self.assertIsNone(nearby_places.nearby("complex-1"))
        with patch.object(nearby_places, "_fetch", side_effect=RuntimeError("db down")):
            self.assertIsNone(nearby_places.nearby("complex-1"))
        with patch.object(nearby_places, "_fetch") as fetch:
            self.assertIsNone(nearby_places.nearby(None))
        fetch.assert_not_called()

    def test_one_select_reads_the_summary_and_source_months(self):
        calls = []

        class Result:
            @staticmethod
            def fetchone():
                return {"nearby": dict(NearbyReadTests.ITEM), "refreshed_month": "2026-11"}

        class Connection:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, sql, params):
                calls.append((sql, params))
                return Result()

        with patch("psycopg.connect", return_value=Connection()) as connect:
            row = nearby_places._fetch("complex-1")
        self.assertEqual(calls, [(nearby_places.QUERY, ("complex-1",))])
        self.assertEqual(row["refreshed_month"], "2026-11")
        query = " ".join(nearby_places.QUERY.split())
        self.assertIn("FROM complex_facilities cf", query)
        self.assertIn("FROM facility_sources fs", query)
        self.assertEqual(query.count(";"), 0)
        connect.assert_called_once()


if __name__ == "__main__":
    unittest.main()
