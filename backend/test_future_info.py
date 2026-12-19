"""The "확정된 미래 정보(참고)" snapshot and its /api/predict field (2구간 기획)."""
import csv
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

import build_future_info
import future_info

ROOT = Path(__file__).resolve().parent
STATION_COMPLEX = "서울특별시 강남구 대치동|1007-1|풍림아이원3차(1007-1)"
PROJECT_ONLY = "서울특별시 강남구 대치동|1014-3|대치삼성"


class SnapshotTests(unittest.TestCase):
    def test_the_shipped_snapshot_is_rebuilt_exactly_from_its_sources(self):
        self.assertEqual(build_future_info.dumps(build_future_info.build()),
                         build_future_info.OUTPUT.read_text(encoding="utf-8"))

    def test_a_complex_near_a_planned_station(self):
        info = future_info.future_info(STATION_COMPLEX)
        self.assertIn({"line": "GTX-A", "name": "삼성", "status": "공사 중", "opening": "2028-12", "distance_m": 558,
                       "latitude": 37.508844, "longitude": 127.06316},
                      info["stations"])
        self.assertTrue(all(item["distance_m"] <= 1000 for item in info["stations"] + info["projects"]))
        self.assertEqual(info["note"], "예측에 쓰지 않은 사실 정보이며, 예정 일정은 바뀔 수 있습니다.")
        self.assertEqual(info["as_of"], {"stations": "2026-11-30", "projects": "2026-12-02"})
        self.assertEqual(set(info["sources"]), {"stations", "projects"})

    def test_a_complex_without_a_planned_station_has_an_empty_list(self):
        info = future_info.future_info(PROJECT_ONLY)
        self.assertEqual(info["stations"], [])
        self.assertEqual(info["projects"], [{"name": "역삼동(758,은하수,760)", "stage": "관리처분인가 2022-10-31",
                                             "households": 237, "distance_m": 923}])

    def test_an_unknown_or_unlocated_complex_is_null(self):
        self.assertIsNone(future_info.future_info("서울특별시 없는구 없는동|1|없음"))
        with TemporaryDirectory() as folder:
            sources = Path(folder)
            (sources / "redevelopment_snapshot.json").write_text(json.dumps(
                {"published_on": "2026-12-02", "complete_coverage": True, "projects": []}), encoding="utf-8")
            with (sources / "complexes.csv").open("w", encoding="utf-8", newline="") as target:
                writer = csv.writer(target)
                writer.writerows([("complex_id", "latitude", "longitude"), ("A|1|좌표없음", "", ""),
                                  ("B|2|서울밖", "35.1", "129.0"), ("C|3|강남", "37.5088", "127.0632")])
            built = build_future_info.build(sources)["complexes"]
        self.assertEqual(built["A|1|좌표없음"], None)
        self.assertEqual(built["B|2|서울밖"], None)
        self.assertEqual(built["C|3|강남"]["projects"], [])
        self.assertTrue(built["C|3|강남"]["stations"])

    def test_opened_stations_are_left_out(self):
        seed = json.loads(build_future_info.STATIONS.read_text(encoding="utf-8"))
        planned = {(row["line"], row["name"]) for row in seed["rows"] if not row["opened_on"]}
        snapshot = json.loads(build_future_info.OUTPUT.read_text(encoding="utf-8"))
        for item in snapshot["complexes"].values():
            for station in item["stations"] if item else ():
                self.assertIn((station["line"], station["name"].removesuffix(" (가칭)")), planned)

    def test_the_projects_are_those_the_redev_feature_counts(self):
        from feature_providers import supply_pipeline

        sources = build_future_info.SOURCES
        snapshot = json.loads((sources / "redevelopment_snapshot.json").read_text(encoding="utf-8"))
        with (sources / "complexes.csv").open(encoding="utf-8") as source:
            complexes = {row["complex_id"]: (float(row["latitude"]), float(row["longitude"]))
                         for row in csv.DictReader(source)}
        keys = pd.DataFrame({"complex_id": list(complexes), "area_group": 84})
        anchor = str(pd.Period(date.fromisoformat(snapshot["published_on"]), freq="M") + 1)
        frame = supply_pipeline.compute_frame(complexes, [], supply_pipeline._snapshot_rows(snapshot["projects"]),
                                              keys, anchor)
        built = json.loads(build_future_info.OUTPUT.read_text(encoding="utf-8"))["complexes"]
        listed = {cid: float(sum(p["households"] for p in built[cid]["projects"])) for cid in complexes}
        self.assertEqual(dict(zip(frame.complex_id, frame.redev_approved_1km_hh)), listed)


class ApiFieldTests(unittest.TestCase):
    def test_the_field_is_context_only(self):
        import explain

        snapshot = {"radius_m": 1000, "sources": {}, "as_of": {}, "complexes": {"x": {"stations": [], "projects": []}}}
        with patch.object(future_info, "_snapshot", return_value=snapshot):
            self.assertEqual(future_info.future_info("x")["stations"], [])
            self.assertIsNone(future_info.future_info("y"))
        with patch.object(future_info, "_snapshot", return_value={}):
            self.assertIsNone(future_info.future_info(STATION_COMPLEX))
        self.assertIs(explain.future_info, future_info.future_info)


if __name__ == "__main__":
    unittest.main()
