import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import build_nearby_places as builder
import nearby_places


class NearbyTests(unittest.TestCase):
    def test_rebuild(self):
        self.assertEqual(builder.dumps(builder.build()), builder.OUTPUT.read_text(encoding="utf-8"))

    def test_nearest_and_count(self):
        data = nearby_places.nearby("서울특별시 강남구 대치동|1014-3|대치삼성")
        self.assertEqual(data["mart"], {"name": "롯데백화점(강남점)", "distance_m": 451,
                                        "latitude": 37.4969364, "longitude": 127.0533431})
        self.assertEqual(data["hospital"]["distance_m"], 1138)
        self.assertEqual(data["park"]["name"], "한티근린공원")
        self.assertEqual(data["academy_count_1km"], 947)
        self.assertEqual(data["as_of"], "2026-12-17")
        self.assertTrue(data["source"])
        self.assertEqual(data["note"], "예측에 쓰지 않은 참고 정보")

    def test_empty_facilities_and_unlocated_complex(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for file in ("marts", "hospitals", "parks", "academies"):
                (root / f"{file}.csv").write_text("name,latitude,longitude\n", encoding="utf-8")
            path = root / "complexes.csv"
            path.write_text("complex_id,latitude,longitude\nx,37.5,127\ny,,\n", encoding="utf-8")
            snapshot = builder.build(root, path)
        with patch.object(nearby_places, "_snapshot", return_value=snapshot):
            data = nearby_places.nearby("x")
            self.assertEqual(data["academy_count_1km"], 0)
            for kind in ("mart", "hospital", "park"):
                self.assertIsNone(data[kind])
            self.assertIsNone(nearby_places.nearby("y"))
            self.assertIsNone(nearby_places.nearby("unknown"))
            self.assertIsNone(nearby_places.nearby(None))
