"""Rows a model cannot serve (a required value is empty) and the 25-district check of the promotion steps.

None of these tests needs a database: the connection and the API are small fakes.
"""
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
import math
from threading import Thread
import unittest
from unittest.mock import patch

import numpy as np

import complex_list
import feature_registry
import forecast_tracking
import inference

CID_OK = "서울특별시 강남구 역삼동|1|가"
CID_EMPTY = "서울특별시 강남구 역삼동|2|나"
REQUIRED = {"households": feature_registry.FeatureDef("households", "-", "d", kind="extra", missing="reject_row")}


class RequiringModel:
    input_kind = "tabular"
    features = ["log_current", "households"]

    def __init__(self):
        self.calls = 0

    def predict(self, table, months=(3, 6, 12)):
        self.calls += 1
        return np.full((len(table), len(months)), math.log(1.01))


def model_input(cid, households):
    return {"complex_id": cid, "area_group": 60, "month": "2026-11", "representative_area": 59.5,
            "log_current": 9.0, "confidence_tier": "high", "extra": {"households": households}}


class Result:
    def __init__(self, rows, columns=()):
        self.rows, self.description = rows, [type("Column", (), {"name": name}) for name in columns]

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def __iter__(self):
        return iter(self.rows)


class HomeDB:
    """Answers the queries of load_home_rows by a fragment of their text; anything else is empty."""

    def __init__(self, homes, inputs):
        self.answers = (("FROM complexes c JOIN area_groups", homes), ("SELECT m.* FROM model_inputs", inputs))

    def execute(self, sql, params=None):
        for fragment, rows in self.answers:
            if fragment in sql:
                return Result(rows)
        return Result([])


def home(cid):
    return {"complex_id": cid, "name": cid.split("|")[-1], "address": cid.split("|")[0], "built": 2000,
            "latitude": 37.5, "longitude": 127.0, "area_group": 60, "representative_area": 59.5,
            "predictable": True, "confidence_tier": "high", "demolition_confirmed": False}


class HomeListTests(unittest.TestCase):
    def listed(self, inputs):
        db = HomeDB([home(CID_OK), home(CID_EMPTY)], inputs)
        with patch.object(inference, "provider_definitions", lambda: REQUIRED):
            rows = complex_list.load_home_rows(db, district="강남구", include_sort=True, model=RequiringModel())
        return {row["complex_id"]: row for row in rows}

    def test_a_rejected_row_is_listed_as_not_predictable(self):
        with self.assertLogs("inference", level="WARNING") as logs:
            rows = self.listed([model_input(CID_OK, 100.0), model_input(CID_EMPTY, None)])
        self.assertEqual(sorted(rows[CID_OK]["returns"]), [3, 6, 12])
        self.assertEqual((rows[CID_OK]["predictable"], rows[CID_OK]["confidence_tier"]), (True, "high"))
        self.assertEqual(rows[CID_EMPTY]["returns"], {})
        self.assertEqual((rows[CID_EMPTY]["predictable"], rows[CID_EMPTY]["confidence_tier"]), (False, None))
        self.assertEqual(len(logs.records), 1)
        self.assertIn("1 of 2 rows", logs.output[0])
        self.assertIn("households", logs.output[0])

    def test_a_sparse_input_is_listed_medium_like_the_api(self):
        homes = [{**home(CID_OK), "input_count12": 2.0}, {**home(CID_EMPTY), "input_count12": 7.0}]
        rows = complex_list.load_home_rows(HomeDB(homes, []), district="강남구", include_sort=False)
        self.assertEqual([(row["confidence_tier"], "input_count12" in row) for row in rows],
                         [("medium", False), ("high", False)])

    def test_when_every_row_is_rejected_the_log_is_an_error_and_the_list_still_opens(self):
        with self.assertLogs("inference", level="ERROR") as logs:
            rows = self.listed([model_input(CID_OK, None), model_input(CID_EMPTY, float("nan"))])
        self.assertEqual({row["predictable"] for row in rows.values()}, {False})
        self.assertIn("every row is left out", logs.output[0])

    def test_complete_inputs_change_nothing_and_log_nothing(self):
        with self.assertNoLogs("inference", level="WARNING"):
            rows = self.listed([model_input(CID_OK, 1.0), model_input(CID_EMPTY, 2.0)])
        self.assertEqual({row["predictable"] for row in rows.values()}, {True})


class RecordingDB:
    """save_snapshots' connection: the input query answers `rows`, the cursor records what it is told to run."""

    def __init__(self, rows):
        self.rows = rows
        self.statements = []

    def execute(self, sql, params=None):
        names = list(self.rows[0])
        return Result([tuple(row[name] for name in names) for row in self.rows], names)

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def executemany(self, sql, rows):
        self.statements.append((" ".join(sql.split()), list(rows)))

    def deletes(self):
        return [(sql, rows) for sql, rows in self.statements if sql.startswith("DELETE")]


class SnapshotTests(unittest.TestCase):
    FINGERPRINT = {"sha256": "a" * 64, "cutoff": "2026-10"}

    def save(self, rows):
        db = RecordingDB(rows)
        with patch.object(inference, "provider_definitions", lambda: REQUIRED):
            saved = forecast_tracking.save_snapshots(db, RequiringModel(), self.FINGERPRINT)
        return saved, db

    def test_a_rejected_row_leaves_no_snapshot_and_loses_the_one_saved_earlier_this_month(self):
        with self.assertLogs("inference", level="WARNING"):
            saved, db = self.save([model_input(CID_OK, 100.0), model_input(CID_EMPTY, None)])
        self.assertEqual(saved, 1)
        inserts = [rows for sql, rows in db.statements if sql.startswith("INSERT INTO forecast_snapshots(")]
        self.assertEqual([row[1] for row in inserts[0]], [CID_OK])
        (sql, rows), = db.deletes()
        self.assertIn("month = %s AND complex_id = %s AND area_group = %s", sql)
        self.assertEqual(rows, [("2026-11", CID_EMPTY, 60)])

    def test_nothing_is_deleted_when_every_row_is_served(self):
        saved, db = self.save([model_input(CID_OK, 1.0), model_input(CID_EMPTY, 2.0)])
        self.assertEqual((saved, db.deletes()), (2, []))


class RequestHandler(BaseHTTPRequestHandler):
    routes = {}

    def do_GET(self):
        status, body = self.routes.get(self.path.rstrip("?"), (404, None))
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body if body is not None else {}).encode())

    def log_message(self, *args):
        pass


class AllDistrictsTests(unittest.TestCase):
    def serve(self, routes):
        handler = type("Handler", (RequestHandler,), {"routes": routes})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def run_check(self, routes):
        from model_lab import check_golden

        url = self.serve(routes)
        with redirect_stdout(StringIO()) as printed:
            try:
                check_golden.main(["--all-districts", "--base-url", url])
            except SystemExit as stop:
                return stop.code, printed.getvalue()
        return 0, printed.getvalue()

    DISTRICTS = (200, [{"name": "가구"}, {"name": "나구"}])

    def test_a_failing_district_fails_the_check_and_is_named(self):
        code, printed = self.run_check({
            "/api/districts": self.DISTRICTS,
            "/api/complexes?include_sort=true&district=%EA%B0%80%EA%B5%AC": (200, [{"complex_id": "x"}]),
            "/api/complexes?include_sort=true&district=%EB%82%98%EA%B5%AC": (500, None),
        })
        self.assertIn("1 of 2 districts: 나구", str(code))
        self.assertIn("나구  500  0", printed)
        self.assertNotIn("가구  200", printed)

    def test_an_empty_list_fails_too(self):
        code, printed = self.run_check({
            "/api/districts": self.DISTRICTS,
            "/api/complexes?include_sort=true&district=%EA%B0%80%EA%B5%AC": (200, [{"complex_id": "x"}]),
            "/api/complexes?include_sort=true&district=%EB%82%98%EA%B5%AC": (200, []),
        })
        self.assertIn("나구", str(code))
        self.assertIn("나구  200  0", printed)

    def test_all_districts_passing_exits_normally(self):
        code, printed = self.run_check({
            "/api/districts": self.DISTRICTS,
            "/api/complexes?include_sort=true&district=%EA%B0%80%EA%B5%AC": (200, [{"complex_id": "x"}]),
            "/api/complexes?include_sort=true&district=%EB%82%98%EA%B5%AC": (200, [{"complex_id": "y"}]),
        })
        self.assertEqual(code, 0)
        self.assertIn("all 2 home lists", printed)

    def test_a_broken_district_list_fails(self):
        code, _ = self.run_check({"/api/districts": (500, None)})
        self.assertIn("/api/districts answered 500", str(code))

    def test_the_option_needs_a_base_url_and_the_artifact_check_stays_required_without_it(self):
        from model_lab import check_golden

        for argv in (["--all-districts"], []):
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as stop, \
                 patch("sys.stderr", new=StringIO()):
                check_golden.main(argv)
            self.assertEqual(stop.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
