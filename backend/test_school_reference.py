"""school_reference.json: shape of the served snapshot, and that it can be rebuilt from jipfit-model-lab."""
import json
import os
from pathlib import Path
import unittest

import build_school_reference as build

SNAPSHOT = Path(__file__).parent / "data/school_reference.json"
LAB = Path(os.environ.get("JIPFIT_MODEL_LAB", Path(__file__).resolve().parents[2] / "jipfit-model-lab"))


class SchoolReferenceSnapshot(unittest.TestCase):
    def test_every_placed_complex_has_a_boolean_top_flag(self):
        data = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        placed = [item for item in data["complexes"].values() if item]
        self.assertTrue(placed)
        self.assertTrue(all(type(item["mid_top20"]) is bool for item in placed))
        self.assertTrue(any(item["mid_top20"] for item in placed) and not all(item["mid_top20"] for item in placed))

    @unittest.skipUnless((LAB / "scripts/X7_school/school_metrics.csv").exists(), "jipfit-model-lab is not available")
    def test_the_snapshot_is_what_the_lab_builds(self):
        self.assertEqual(build.build(LAB), json.loads(SNAPSHOT.read_text(encoding="utf-8")))

    @unittest.skipUnless((LAB / "scripts/X7_school/school_metrics.csv").exists(), "jipfit-model-lab is not available")
    def test_the_top_set_is_the_x7c_top_20_percent(self):
        top, counted = build.top_middle_schools(LAB / "scripts/X7_school")
        self.assertEqual((len(top), counted), (77, 382))     # ceil(0.2 * 382)


if __name__ == "__main__":
    unittest.main()
