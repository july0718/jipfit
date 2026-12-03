"""Sequence inputs: channel values, publication rules, row order, storage by refresh.publish and serving."""
import importlib.util
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import feature_registry
from features import build_inputs
import inference
import sequence_inputs
from sequence_inputs import CHANNELS, build_sequences, from_records, to_records
from test_forecast_performance import DSN, DatabaseCase, real_psycopg

ANCHOR = pd.Period("2025-06", freq="M")   # Input months 2023-11 .. 2025-04.
WINDOW = pd.period_range("2023-11", "2025-04", freq="M")
HOMES = ("서울특별시 구로구 구로동|1|가", "서울특별시 구로구 구로동|2|나")


def trades():
    """Home 1 trades every month (twice in the last one); home 2 every third month, with another price."""
    rows = []
    for position, month in enumerate(WINDOW):
        day = month.to_timestamp().date()
        rows.append((HOMES[0], 60, day, 50.0, 3, 50 * (900 + position)))
        if position == 17:
            rows.append((HOMES[0], 60, day, 50.0, 3, 50 * 1000))
        if position % 3 == 2:
            rows.append((HOMES[1], 85, day, 80.0, 7, 80 * (700 + position)))
    # Outside the window on both sides: never used.
    rows.append((HOMES[0], 60, (WINDOW[0] - 1).to_timestamp().date(), 50.0, 3, 1))
    rows.append((HOMES[0], 60, (WINDOW[-1] + 1).to_timestamp().date(), 50.0, 3, 10 ** 9))
    frame = pd.DataFrame(rows, columns=["complex_id", "area_group", "contract_date", "area", "floor",
                                        "price_manwon"])
    return frame.assign(built=2000)


def macro_file(directory, releases=None):
    months = pd.period_range("2022-01", "2025-08", freq="M")
    frame = pd.DataFrame({"reference_month": months.astype(str), "policy_rate": np.arange(len(months)) / 10,
                          "gwangjin_apt_index": 100 * np.exp(0.001 * np.arange(len(months)) ** 1.5)})
    for column, changes in (releases or {}).items():
        default = (months + 1).to_timestamp() + pd.Timedelta(days=14 if column == "gwangjin_apt_index" else 0)
        dates = pd.Series(default.strftime("%Y-%m-%d"), index=months)
        for month, day in changes.items():
            dates[pd.Period(month, freq="M")] = day
        frame[column + "_available_at"] = dates.to_numpy()
    path = Path(directory) / "macro.csv"
    frame.to_csv(path, index=False)
    return path


class SequenceCase(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = temp.name
        self.macro = macro_file(self.directory)
        self.inputs = build_inputs(trades(), ANCHOR, self.macro)

    def index_level(self, month):
        raw = pd.read_csv(self.macro).set_index("reference_month")
        return raw.gwangjin_apt_index[str(month)]


class ChannelTests(SequenceCase):
    def test_values_follow_the_monthly_trades(self):
        batch = build_sequences(trades(), [ANCHOR], self.macro, self.inputs)
        self.assertEqual((batch.values.shape, batch.values.dtype, batch.channels),
                         ((2, 18, 5), np.float32, list(CHANNELS)))
        first, second = self.inputs.log_current
        expected = np.log(900 + np.arange(18.0))
        expected[17] = math.log((917 + 1000) / 2)
        np.testing.assert_allclose(batch.values[0, :, 0], expected - first, rtol=1e-6)
        counts = np.ones(18)
        counts[17] = 2
        np.testing.assert_array_equal(batch.values[0, :, 1], counts)
        traded = np.arange(18) % 3 == 2
        np.testing.assert_array_equal(batch.mask, [np.ones(18, bool), traded])
        np.testing.assert_array_equal(batch.values[1, :, 2], traded.astype(np.float32))
        np.testing.assert_array_equal(batch.values[1, :, 1], traded.astype(np.float32))
        self.assertTrue(np.isnan(batch.values[1, ~traded, 0]).all())
        np.testing.assert_allclose(batch.values[1, traded, 0],
                                   np.log(700 + np.arange(18.0)[traded]) - second, rtol=1e-6)

    def test_the_window_and_the_current_price_are_those_of_the_table(self):
        batch = build_sequences(trades(), [ANCHOR], self.macro, self.inputs)
        for position, log_current in enumerate(self.inputs.log_current):
            recent = np.exp(batch.values[position, -6:, 0].astype(float) + log_current)
            self.assertAlmostEqual(np.nanmedian(recent) / math.exp(log_current), 1.0, places=6)

    def test_macro_values_are_per_month(self):
        batch = build_sequences(trades(), [ANCHOR], self.macro, self.inputs)
        months = pd.period_range("2022-01", "2025-08", freq="M")
        rate = np.array([months.get_loc(month) / 10 for month in WINDOW], dtype=np.float32)
        change = np.array([math.log(self.index_level(m) / self.index_level(m - 1)) for m in WINDOW])
        for row in (0, 1):
            np.testing.assert_array_equal(batch.values[row, :, 3], rate)
            np.testing.assert_allclose(batch.values[row, :, 4], change, rtol=1e-5)

    def test_only_values_published_by_the_anchor_are_used(self):
        late = macro_file(self.directory, {"policy_rate": {"2025-04": "2025-06-02"},
                                           "gwangjin_apt_index": {"2025-03": "2025-06-15"}})
        batch = build_sequences(trades(), [ANCHOR], late, self.inputs)
        self.assertTrue(np.isnan(batch.values[0, -1, 3]))
        self.assertFalse(np.isnan(batch.values[0, :-1, 3]).any())
        # The late month is unknown, and so are both changes that need it.
        np.testing.assert_array_equal(np.flatnonzero(np.isnan(batch.values[0, :, 4])), [16, 17])
        # A release on the anchor's first day counts.
        on_day = macro_file(self.directory, {"policy_rate": {"2025-04": "2025-06-01"}})
        self.assertFalse(np.isnan(build_sequences(trades(), [ANCHOR], on_day, self.inputs).values[0, -1, 3]))

    def test_a_zero_price_month_never_stops_a_publication(self):
        frame = trades()
        frame.loc[frame.contract_date == WINDOW[3].to_timestamp().date(), "price_manwon"] = 0
        inputs = build_inputs(frame, ANCHOR, self.macro)
        batch = build_sequences(frame, [ANCHOR], self.macro, inputs)
        self.assertTrue(np.isnan(batch.values[0, 3, 0]))
        self.assertTrue(batch.mask[0, 3])
        self.assertEqual(len(to_records(batch)), 2)     # Strict JSON: no infinity is written.

    def test_rows_follow_the_table_across_anchors(self):
        second = ANCHOR + 1
        table = pd.concat([self.inputs, build_inputs(trades(), second, self.macro)], ignore_index=True)
        shuffled = table.iloc[[3, 0, 2, 1]].reset_index(drop=True)
        batch = build_sequences(trades(), [ANCHOR, second], self.macro, shuffled)
        direct = build_sequences(trades(), [ANCHOR, second], self.macro, table)
        np.testing.assert_array_equal(batch.values, direct.values[[3, 0, 2, 1]])
        with self.assertRaisesRegex(ValueError, "outside the requested anchor"):
            build_sequences(trades(), [ANCHOR], self.macro, table)
        stranger = self.inputs.assign(complex_id="없는 단지")
        with self.assertRaisesRegex(ValueError, "without trades"):
            build_sequences(trades(), [ANCHOR], self.macro, stranger)


class SequenceModel:
    input_kind = "sequence"
    features = ["log_current"]
    sequence = sequence_inputs.describe()

    def predict(self, table, months=(3, 6, 12), sequence=None):
        self.seen = sequence
        return np.zeros((len(table), 3))


class TabularModel:
    features = ["log_current"]

    def predict(self, table, months=(3, 6, 12)):
        return np.zeros((len(table), 3))


class ServingTests(SequenceCase):
    def rows(self):
        batch = build_sequences(trades(), [ANCHOR], self.macro, self.inputs)
        rows = self.inputs.to_dict("records")
        for row, record in zip(rows, to_records(batch)):
            row["sequence"] = json.loads(record)     # psycopg returns jsonb already parsed.
        return rows, batch

    def test_stored_sequences_come_back_exactly(self):
        rows, batch = self.rows()
        found = from_records([row["sequence"] for row in rows], CHANNELS)
        np.testing.assert_array_equal(found.values, batch.values)
        np.testing.assert_array_equal(found.mask, batch.mask)

    def test_a_sequence_model_receives_the_stored_sequences(self):
        rows, batch = self.rows()
        model = SequenceModel()
        inference.predict_growth(model, rows)
        np.testing.assert_array_equal(model.seen.values, batch.values)
        # A tabular model ignores them.
        inference.predict_growth(TabularModel(), rows)

    def test_missing_or_different_channels_raise(self):
        rows, _ = self.rows()
        other = SequenceModel()
        other.sequence = {"months": 18, "channels": list(reversed(CHANNELS))}
        with self.assertRaisesRegex(ValueError, "differ from the model"):
            inference.predict_growth(other, rows)
        rows[0]["sequence"] = None
        with self.assertRaisesRegex(ValueError, "lacks a sequence"):
            inference.predict_growth(SequenceModel(), rows)


class PublishDatabase:
    """Answers the trade query of refresh.publish and records what it writes."""

    def __init__(self, frame):
        self.frame = frame
        self.statements = []
        self.inserted = None

    def execute(self, query, params=None):
        if "FROM trades" in query:
            columns = [SimpleNamespace(name=name) for name in self.frame.columns]
            rows = list(self.frame.itertuples(index=False, name=None))
            return SimpleNamespace(description=columns, fetchall=lambda: rows)
        self.statements.append(query)

    def executemany(self, query, rows):
        rows = list(rows)
        if query.startswith("INSERT INTO model_inputs"):
            columns = query.split("(", 1)[1].split(")", 1)[0].split(",")
            self.query = query
            self.inserted = [dict(zip(columns, row, strict=True)) for row in rows]

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@unittest.skipUnless(importlib.util.find_spec("psycopg"), "psycopg is required")
class PublishTests(SequenceCase):
    def publish(self, providers=()):
        import refresh

        database = PublishDatabase(trades())
        with patch.object(feature_registry, "load_providers", lambda: list(providers)):
            self.assertEqual(refresh.publish(database, ANCHOR, self.macro, "11530"), 2)
        return database

    def test_every_publish_stores_the_sequences(self):
        database = self.publish()
        # The columns come from db/long_horizon.sql, not from the publish transaction.
        self.assertFalse([statement for statement in database.statements if "ALTER TABLE" in statement])
        migration = (Path(__file__).with_name("db") / "long_horizon.sql").read_text(encoding="utf-8")
        for column, kind in (("indexed_log_current", "double precision"), ("extra", "jsonb"), ("sequence", "jsonb")):
            self.assertIn(f"ALTER TABLE model_inputs ADD COLUMN IF NOT EXISTS {column} {kind}", migration)
        self.assertTrue(database.query.endswith("%s::jsonb,%s::jsonb)"))
        self.assertEqual([row["complex_id"] for row in database.inserted], self.inputs.complex_id.tolist())
        batch = build_sequences(trades(), [ANCHOR], self.macro, self.inputs)
        self.assertEqual([row["sequence"] for row in database.inserted], to_records(batch))
        self.assertTrue(all(row["extra"] is None for row in database.inserted))

    def test_provider_values_are_stored_per_row(self):
        definition = feature_registry.FeatureDef("households", "호", "세대수", kind="extra", missing="nan")

        def compute(db, keys, anchor):
            return pd.DataFrame({"complex_id": [HOMES[0]], "area_group": [60], "households": [12]})

        provider = SimpleNamespace(__name__="stub", FEATURES=[definition], compute=compute)
        database = self.publish([provider])
        self.assertEqual([json.loads(row["extra"]) for row in database.inserted],
                         [{"households": 12.0}, {"households": None}])


@unittest.skipUnless(DSN and real_psycopg(), "set JIPFIT_TEST_DSN (and install psycopg) to run")
class StoredSequenceTests(DatabaseCase):
    def test_the_home_list_works_before_the_columns_exist(self):
        # A new api in front of a database no new publication has touched yet.
        import complex_list
        from psycopg.rows import dict_row

        self.home(HOMES[0], 60)
        self.model_input(HOMES[0], "2026-11")
        with self.psycopg.connect(self.conninfo, row_factory=dict_row) as db:
            homes = complex_list.load_home_rows(db, model=TabularModel())
        self.assertEqual(homes[0]["returns"], {3: 0.0, 6: 0.0, 12: 0.0})

    def test_published_rows_are_served_from_the_database(self):
        import refresh
        from psycopg.rows import dict_row

        self.home(HOMES[0], 60)
        self.home(HOMES[1], 85)
        for row in trades().itertuples(index=False):
            self.db.execute("""INSERT INTO trades(complex_id,area_group,contract_date,area,floor,price_manwon)
                VALUES (%s,%s,%s,%s,%s,%s)""", (row.complex_id, row.area_group, row.contract_date, row.area,
                                                row.floor, row.price_manwon))
        with TemporaryDirectory() as directory:
            macro = macro_file(directory)
            self.assertEqual(refresh.publish(self.db, ANCHOR, macro, "11530"), 2)
            refresh.publish(self.db, ANCHOR, macro, "11530")    # The columns are added only once.
            inputs = build_inputs(trades(), ANCHOR, macro)
            batch = build_sequences(trades(), [ANCHOR], macro, inputs)
        with self.psycopg.connect(self.conninfo, row_factory=dict_row) as db:
            served = db.execute("""SELECT m.*, a.representative_area FROM model_inputs m
                JOIN area_groups a USING (complex_id, area_group) ORDER BY m.complex_id""").fetchall()
        model = SequenceModel()
        inference.predict_growth(model, served)
        np.testing.assert_array_equal(model.seen.values, batch.values)
        self.assertEqual([row["extra"]["act_district_n"] for row in served], [float(len(trades()) - 2)] * 2)
        # The home list reads the large columns only for a model that uses them; every other value is unchanged.
        import complex_list

        extra_model = TabularModel()
        extra_model.features = ["log_current", "peer_n"]
        cases = ((SequenceModel(), True, False), (TabularModel(), False, False), (extra_model, False, True))
        for model, sequence, extra in cases:
            with self.subTest(sequence=sequence, extra=extra), \
                 patch.object(complex_list, "predict_growth", wraps=inference.predict_growth) as spy, \
                 self.psycopg.connect(self.conninfo, row_factory=dict_row) as db:
                homes = complex_list.load_home_rows(db, model=model)
            listed = spy.call_args.args[1]
            self.assertEqual([(row["sequence"] is not None, row["extra"] is not None) for row in listed],
                             [(sequence, extra)] * 2)
            for found, stored in zip(listed, served):
                self.assertEqual({k: v for k, v in found.items() if k not in ("sequence", "extra")},
                                 {k: v for k, v in stored.items()
                                  if k not in ("sequence", "extra", "representative_area")})
            self.assertEqual([home["returns"] for home in homes], [{3: 0.0, 6: 0.0, 12: 0.0}] * 2)


if __name__ == "__main__":
    unittest.main()
