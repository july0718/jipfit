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
        # The first such group by id: QUIET sorts before RARE.
        self.assertEqual((unpredictable["complex_id"], unpredictable["area_group"]), (QUIET, 60))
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
            self.model_input(QUIET, "2026-11")
            with self.assertRaisesRegex(ValueError, "must be 404, the API answered 200"):
                check_golden.check_online(url, offline, self.golden)

    def test_a_missing_golden_file_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "No golden cases"):
            self.check()


if __name__ == "__main__":
    unittest.main()
