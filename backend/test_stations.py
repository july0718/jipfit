"""Station access features: only opened stations, distances, unmatched stations and the seed commands."""
from contextlib import redirect_stdout
from datetime import date
from io import StringIO
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

import feature_registry
from test_forecast_performance import DSN, DatabaseCase, real_psycopg

ROOT = Path(__file__).resolve().parent
ANCHOR = pd.Period("2026-11", freq="M")
HOME = "서울특별시 구로구 구로동|1|가"
FAR = "서울특별시 구로구 구로동|2|좌표없음"
LAT, LON = 37.5, 127.0
METRE = 1 / 111195.0                       # About one metre of latitude in degrees.


def station(name, lines, metres):
    return (name, lines, LAT + metres * METRE, LON)


STATIONS = [station("가까운", "1호선·2호선", 300), station("새역(예정)", "3호선", 800), station("미래", "4호선", 100),
            station("날짜없음", "5호선", 200), station("먼", "6호선", 5000)]
OPENINGS = [("가까운", "1호선", date(1990, 1, 1)), ("가까운", "2호선", date(2027, 3, 1)),
            ("새 역", "3호선", date(2025, 6, 1)), ("미래", "4호선", date(2026, 11, 2)),
            ("먼", "6호선", date(2000, 1, 1))]


def keys(*ids):
    return pd.DataFrame({"complex_id": list(ids), "area_group": 60})


def compute(anchor=ANCHOR, openings=OPENINGS, ids=(HOME,), complexes=None):
    from feature_providers import stations

    complexes = complexes or {HOME: (LAT, LON), FAR: (None, None)}
    return stations.compute_frame(complexes, STATIONS, openings, keys(*ids), anchor).iloc[0]


@unittest.skipUnless(real_psycopg(), "psycopg is required")
class FeatureTests(unittest.TestCase):
    def test_only_lines_opened_by_the_first_day_count(self):
        found = compute()
        # 미래 (100 m) opens on 11-02, 날짜없음 (200 m) has no date, and line 2 at 가까운 opens in 2027.
        self.assertAlmostEqual(found.station_dist_m, 300, delta=1)
        self.assertEqual((found.stations_1km, found.lines_1km, found.new_station_1km_24m,
                          found.station_unknown_1km, found.station_missing, found.station_opened_on),
                         (2, 2, 1, 1, "ok", "1990-01-01"))
        later = compute(pd.Period("2026-12", freq="M"))
        self.assertAlmostEqual(later.station_dist_m, 100, delta=1)
        self.assertEqual((later.stations_1km, later.lines_1km), (3, 3))
        # An opening on the anchor's first day counts.
        on_day = compute(openings=[("미래", "4호선", date(2026, 11, 1))])
        self.assertAlmostEqual(on_day.station_dist_m, 100, delta=1)

    def test_a_station_stops_being_new_after_24_months(self):
        only = [("새역", "3호선", date(2025, 6, 1))]
        self.assertEqual(compute(pd.Period("2027-05", freq="M"), only).new_station_1km_24m, 1)
        self.assertEqual(compute(pd.Period("2027-06", freq="M"), only).new_station_1km_24m, 0)
        before = compute(pd.Period("2025-05", freq="M"), only)
        self.assertEqual(before.station_missing, "no_openings")
        self.assertTrue(math.isnan(before.station_dist_m))

    def test_no_station_within_a_kilometre_counts_zero(self):
        found = compute(openings=[("먼", "6호선", date(2000, 1, 1))])
        self.assertAlmostEqual(found.station_dist_m, 5000, delta=10)
        # Five station lines within a kilometre have no date here.
        self.assertEqual((found.stations_1km, found.lines_1km, found.new_station_1km_24m,
                          found.station_unknown_1km), (0, 0, 0, 5))

    def test_the_distances_are_those_of_the_facility_summary(self):
        from facilities import distance
        from feature_providers.stations import distances

        found = distances([LAT, 37.6], [LON, 126.9], [row[2] for row in STATIONS], [row[3] for row in STATIONS])
        for i, (lat, lon) in enumerate(((LAT, LON), (37.6, 126.9))):
            for j, row in enumerate(STATIONS):
                self.assertAlmostEqual(found[i, j], distance(lat, lon, row[2], row[3]), places=6)

    def test_a_home_without_coordinates_is_missing(self):
        found = compute(ids=(FAR,))
        self.assertEqual(found.station_missing, "no_coordinates")
        self.assertTrue(math.isnan(found.stations_1km))


@unittest.skipUnless(real_psycopg(), "psycopg is required")
class SeedTests(unittest.TestCase):
    def seed(self, rows):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "seed.json"
        path.write_text(json.dumps({"rows": rows}, ensure_ascii=False), encoding="utf-8")
        return path

    def test_every_row_needs_a_date_and_a_source(self):
        import station_openings

        good = ["가까운", "1호선", "1990-01-01", "서울교통공사 연혁"]
        self.assertEqual(station_openings.read_seed(self.seed([good]))[0][2], date(1990, 1, 1))
        for rows, pattern in (([good[:3]], "needs a station"), ([[*good[:3], " "]], "needs a station"),
                              ([[*good[:2], "1990-13-01", "x"]], "not a YYYY-MM-DD"),
                              ([good, [" 가까운", "1호선(급행)", "1991-01-01", "x"]], "listed twice")):
            with self.subTest(pattern=pattern), self.assertRaisesRegex(ValueError, pattern):
                station_openings.read_seed(self.seed(rows))

    def test_the_shipped_seed_dates_every_shipped_station_line(self):
        import station_openings

        stations = json.loads((Path(station_openings.__file__).parent / "facilities_seed" / "stations.json")
                              .read_text(encoding="utf-8"))["rows"]
        wanted = {(name, line) for _, name, line in station_openings.station_lines(stations)}
        seeded = {(station_openings.normalize(name), station_openings.normalize(line))
                  for name, line, _, _ in station_openings.read_seed()}
        self.assertEqual(seeded, wanted)


@unittest.skipUnless(DSN and real_psycopg(), "set JIPFIT_TEST_DSN (and install psycopg) to run")
class DatabaseTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        import facilities

        self.db.execute("""CREATE TABLE IF NOT EXISTS facility_stations (seq integer PRIMARY KEY, name text,
            lines text, latitude double precision, longitude double precision)""")
        self.db.execute("DELETE FROM facility_stations")
        for seq, row in enumerate(STATIONS):
            self.db.execute("INSERT INTO facility_stations VALUES (%s, %s, %s, %s, %s)", (seq, *row))
        self.home(HOME)
        self.db.execute("UPDATE complexes SET latitude=%s, longitude=%s", (LAT, LON))
        self.assertEqual(facilities.CATALOGS["stations"][0], "facility_stations")

    def provider(self):
        from feature_providers import stations

        return feature_registry.compute_extra(self.db, keys(HOME), ANCHOR, [stations])

    def test_without_the_table_the_features_are_empty_and_nothing_is_created(self):
        found = self.provider().iloc[0]
        self.assertEqual(found.station_missing, "no_table")
        self.assertIsNone(self.value("SELECT to_regclass('facility_station_openings')"))

    def test_load_replaces_the_table_and_reports_what_does_not_match(self):
        import station_openings

        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        seed = Path(temp.name) / "seed.json"
        rows = [[name, line, str(opened), "test"] for name, line, opened in OPENINGS]
        seed.write_text(json.dumps({"rows": [*rows, ["없는역", "9호선", "2000-01-01", "test"]]}), encoding="utf-8")
        connect = self.psycopg.connect
        with patch.object(station_openings.psycopg, "connect", lambda **kw: connect(self.conninfo, **kw)), \
             patch.object(station_openings, "SEED", seed), redirect_stdout(StringIO()) as printed:
            station_openings.main(["load"])
            station_openings.main(["load"])        # Loading again replaces the rows.
        self.assertEqual(self.value("SELECT count(*) FROM facility_station_openings"), 6)
        self.assertIn("Station lines without an opening date: 1", printed.getvalue())
        self.assertIn("날짜없음 5호선", printed.getvalue())
        self.assertIn("없는역 9호선", printed.getvalue())
        found = self.provider().iloc[0]
        self.assertAlmostEqual(found.station_dist_m, 300, delta=1)
        self.assertEqual((found.stations_1km, found.station_missing), (2, "ok"))
        # An empty seed leaves the loaded rows alone.
        seed.write_text(json.dumps({"rows": []}), encoding="utf-8")
        self.assertEqual(station_openings.load(self.db, seed), 0)
        self.assertEqual(self.value("SELECT count(*) FROM facility_station_openings"), 6)


if __name__ == "__main__":
    unittest.main()
