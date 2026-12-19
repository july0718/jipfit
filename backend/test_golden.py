"""Golden cases recorded from a database, checked offline and against the running API."""
from contextlib import redirect_stdout
from datetime import date
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import inference
from test_forecast_performance import DSN, DatabaseCase, installed, real_psycopg

ROOT = Path(__file__).resolve().parent
ANCHOR = pd.Period("2026-11", freq="M")
FLAG = "JIPFIT_INDEXED_REFERENCE"
BUSY = "서울특별시 광진구 구의동|1|많음"
STEADY = "서울특별시 광진구 구의동|2|보통"
QUIET = "서울특별시 광진구 구의동|3|드묾"
RARE = "서울특별시 광진구 구의동|4|뜸함"


@unittest.skipUnless(DSN and real_psycopg() and installed("sklearn", "fastapi", "uvicorn"),
                     "JIPFIT_TEST_DSN, scikit-learn, FastAPI and uvicorn are required")
class GoldenTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        import refresh

        window = pd.period_range("2025-05", "2026-09", freq="M")
        homes = {BUSY: [m for m in window for _ in range(2)], STEADY: list(window),
                 QUIET: [pd.Period("2026-02", freq="M"), pd.Period("2026-08", freq="M")],
                 RARE: [pd.Period("2025-06", freq="M")]}
        for position, (cid, months) in enumerate(homes.items()):
            self.home(cid, 60)
            for number, month in enumerate(months):
                self.db.execute("""INSERT INTO trades(complex_id,area_group,contract_date,area,floor,price_manwon)
                    VALUES (%s,60,%s,59.5,5,%s)""",
                                (cid, date(month.year, month.month, 1 + number % 2), 60000 + 900 * position + number))
        from test_forecast_performance import legacy_model

        legacy_model(self)      # The synthetic inputs hold no extra features.
        refresh.publish(self.db, ANCHOR, ROOT / "macro_raw.csv", "11215")
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.golden = self.temp / "golden.json"

    def record(self, flag="1"):
        from model_lab import select_golden

        connect = self.psycopg.connect
        with patch.object(select_golden.psycopg, "connect", lambda **kw: connect(self.conninfo, **kw)), \
             patch.dict(os.environ, {FLAG: flag}), redirect_stdout(StringIO()):
            select_golden.main(["--output", str(self.golden)])
        return json.loads(self.golden.read_text(encoding="utf-8"))

    def check(self, artifact=None):
        from model_lab.check_golden import check_offline

        return check_offline(artifact or inference.MODEL_PATH, self.golden)

    def test_the_cases_are_chosen_by_rule_and_reproduced_offline(self):
        golden = self.record()
        self.assertEqual((golden["as_of"], golden["indexed_reference"]), ("2026-11", True))
        normal, unpredictable = golden["cases"]
        self.assertEqual((normal["complex_id"], normal["area_group"], normal["input"]["count12"]), (BUSY, 60, 24.0))
        # W5d makes QUIET (two trades in the last year) predictable; RARE has none and stays unpredictable.
        self.assertEqual((unpredictable["complex_id"], unpredictable["area_group"]), (RARE, 60))
        self.assertEqual(len(normal["input"]["sequence"]["values"]), 18)
        self.assertEqual(self.record()["cases"], golden["cases"])
        # The recorded flag is used whatever this shell has.
        with patch.dict(os.environ, {FLAG: "0"}):
            result = self.check()
            self.assertEqual(os.environ[FLAG], "0")
        self.assertTrue(result["same_artifact"])
        self.assertEqual(result["expected"], normal["expected"])

        normal["expected"]["forecasts"][1]["price_manwon"] *= 1 + 1e-8
        self.golden.write_text(json.dumps(golden), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "6m price_manwon"):
            self.check()
        # Another artifact is not held to the recorded values; it reports its own.
        copy = self.temp / "other.joblib"
        copy.write_bytes(inference.MODEL_PATH.read_bytes() + b"\0")    # Same model, another file.
        other = self.check(copy)
        self.assertFalse(other["same_artifact"])
        self.assertEqual(len(other["growth"]), 3)

    def serve(self):
        """The real API over the test database, on a free local port."""
        import uvicorn

        import main
        from psycopg.rows import dict_row

        connect = self.psycopg.connect
        patcher = patch.object(main, "connect", lambda: connect(self.conninfo, row_factory=dict_row))
        patcher.start()
        self.addCleanup(patcher.stop)
        server = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=0, log_level="error"))
        thread = Thread(target=server.run, daemon=True)
        thread.start()

        def stop():
            server.should_exit = True
            thread.join(timeout=20)

        self.addCleanup(stop)
        while not server.started:
            self.assertTrue(thread.is_alive(), "the API did not start")
            thread.join(timeout=0.05)
        return f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"

    def test_the_api_matches_the_offline_values(self):
        from model_lab import check_golden

        self.record()
        with patch.dict(os.environ, {FLAG: "1"}):
            url = self.serve()
            offline = self.check()
            check_golden.check_online(url, offline, self.golden)
            with redirect_stdout(StringIO()) as printed:
                check_golden.main(["--artifact", str(inference.MODEL_PATH), "--base-url", url,
                                   "--golden", str(self.golden)])
            self.assertIn("Online: the API matches", printed.getvalue())
            with self.assertRaisesRegex(ValueError, "serves joint_curve_allhistory@2026-11, not other"):
                check_golden.check_online(url, {**offline, "model_version": "other"}, self.golden)
        with patch.dict(os.environ, {FLAG: "0"}), self.assertRaisesRegex(ValueError, "JIPFIT_INDEXED_REFERENCE=1"):
            check_golden.check_online(url, offline, self.golden)
        with patch.dict(os.environ, {FLAG: "1"}):
            # A newer service month: the home list no longer describes the recorded month.
            self.model_input(BUSY, "2026-12")
            with self.assertRaisesRegex(ValueError, "service month is 2026-12"):
                check_golden.check_online(url, offline, self.golden)
            self.db.execute("DELETE FROM model_inputs WHERE month='2026-12'")
            # An input for the unpredictable group breaks the 404.
            self.model_input(RARE, "2026-11")
            with self.assertRaisesRegex(ValueError, "must be 404, the API answered 200"):
                check_golden.check_online(url, offline, self.golden)

    def test_a_missing_golden_file_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "No golden cases"):
            self.check()


class SparseStub:
    """A min_count12=1 tabular model (module level, so joblib can store it)."""
    input_kind = "tabular"
    horizons = (3, 6, 12)

    def __init__(self):
        self.features = ["log_current"]
        self.spec = {}

    def predict(self, table, months=(3, 6, 12)):
        return np.column_stack([0.001 * month * table.log_current.to_numpy() for month in months])


class SparseGoldenTests(unittest.TestCase):
    """The optional sparse case (contract-mid-horizons §3): short horizons only, medium, no database needed."""

    def setUp(self):
        import joblib

        from model_lab.golden import answer, serving_model

        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.artifact = self.write_artifact("sparse.joblib", {"min_count12": 1})
        row = {"complex_id": "서울특별시 광진구 구의동|1|가", "area_group": 60, "month": "2026-11",
               "representative_area": 59.5, "log_current": 7.0}
        self.normal = {**row, "count12": 12.0}
        self.sparse = {**row, "complex_id": "서울특별시 광진구 구의동|2|나", "count12": 2.0}
        model = serving_model(joblib.load(self.artifact))
        growth, expected = answer(model, self.normal, False)
        sparse_growth, sparse_expected = answer(model, self.sparse, False)
        self.golden = {"format": 1, "as_of": "2026-11", "indexed_reference": False,
                       "artifact": {"sha256": self.sha(self.artifact)}, "cases": [
                           {"kind": "normal", "complex_id": row["complex_id"], "area_group": 60, "input": self.normal,
                            "growth": growth, "expected": expected},
                           {"kind": "unpredictable", "complex_id": "서울특별시 광진구 구의동|3|다", "area_group": 60},
                           {"kind": "sparse", "complex_id": self.sparse["complex_id"], "area_group": 60,
                            "input": self.sparse, "growth": sparse_growth, "expected": sparse_expected}]}

    def write_artifact(self, name, eligibility):
        import joblib

        from districts import DISTRICTS
        from model_contract import installed_version

        path = self.temp / name
        artifact = {"format": 2, "model": SparseStub(), "model_version": "stub@2026-11-20261217", "recipe": "stub",
                    "spec": {}, "features": ["log_current"], "input_kind": "tabular", "sequence": None,
                    "scope": list(DISTRICTS), "cutoff": "2026-11", "panel": {"asof": "2026-11", "sha256": "0" * 64},
                    "requires": {"numpy": installed_version("numpy")}, "training": {"rows": 1, "tasks": {}}}
        if eligibility:
            artifact["eligibility"] = eligibility
        joblib.dump(artifact, path)
        return path

    def sha(self, path):
        from model_lab.panel import file_sha256

        return file_sha256(path)

    def check(self, artifact=None):
        from model_lab.check_golden import check_offline

        path = self.temp / "golden.json"
        path.write_text(json.dumps(self.golden), encoding="utf-8")
        return check_offline(artifact or self.artifact, path)

    def test_the_sparse_case_is_recorded_short_and_medium_and_checked(self):
        sparse = self.golden["cases"][2]
        self.assertEqual([item["months"] for item in sparse["expected"]["forecasts"]], [3, 6])
        self.assertEqual(sparse["expected"]["confidence_tier"], "medium")
        self.assertIsNone(sparse["growth"][2])
        result = self.check()
        self.assertTrue(result["same_artifact"])
        self.assertEqual(result["sparse_expected"], sparse["expected"])
        sparse["expected"]["forecasts"][0]["price_manwon"] *= 1 + 1e-8
        with self.assertRaisesRegex(ValueError, "sparse 3m price_manwon"):
            self.check()

    def test_a_model_that_keeps_sparse_rows_closed_skips_the_case(self):
        closed = self.write_artifact("closed.joblib", None)
        result = self.check(closed)
        self.assertFalse(result["same_artifact"])
        self.assertNotIn("sparse_expected", result)

    def test_the_golden_file_holds_known_kinds_once(self):
        from model_lab.golden import load_golden

        path = self.temp / "kinds.json"
        for cases, ok in ((["normal", "unpredictable"], True), (["normal", "unpredictable", "sparse"], True),
                          (["normal", "sparse"], False), (["normal", "unpredictable", "sparse", "sparse"], False)):
            with self.subTest(cases=cases):
                path.write_text(json.dumps({"cases": [{"kind": kind} for kind in cases]}), encoding="utf-8")
                if ok:
                    load_golden(path)
                else:
                    with self.assertRaises(ValueError):
                        load_golden(path)


if __name__ == "__main__":
    unittest.main()
