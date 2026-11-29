"""The exported panel equals evaluate_districts.audit_panel on a synthetic database."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from districts import DISTRICTS
import feature_registry
from test_forecast_performance import DSN, DatabaseCase, holdout_trades, installed, real_psycopg

ASOF = pd.Period("2026-11", freq="M")
START = pd.Period("2024-01", freq="M")      # A short history keeps the export small.


@unittest.skipUnless(DSN and real_psycopg() and installed("sklearn", "pyarrow"),
                     "JIPFIT_TEST_DSN, psycopg, scikit-learn and pyarrow are required")
class ExportPanelTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        import train_seoul

        # backfill_history.py creates this table in the service database.
        self.db.execute("""CREATE TABLE trade_history_imports (
            district text NOT NULL, month date NOT NULL, api_rows integer NOT NULL,
            PRIMARY KEY(district, month))""")
        rows = []
        for code, name in DISTRICTS.items():
            trades = holdout_trades(code, name, ASOF)
            trades = trades[trades.period >= START]
            for cid in trades.complex_id.unique():
                self.home(cid, 60)
            rows.extend((r.complex_id, r.area_group, r.contract_date, r.area, r.floor, r.price_manwon)
                        for r in trades.itertuples(index=False))
            self.db.execute("INSERT INTO trade_history_imports VALUES (%s, '2024-01-01', 1)", (code,))
        with self.db.cursor() as cursor:
            cursor.executemany("""INSERT INTO trades(complex_id,area_group,contract_date,area,floor,price_manwon)
                VALUES (%s,%s,%s,%s,%s,%s)""", rows)
        for name, value in (("TRADE_START", START), ("EXPECTED_BACKFILL_MONTHS", 1)):
            patcher = patch.object(train_seoul, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)

    def export(self, name="panel", providers=()):
        from model_lab import export_panel

        with self.connect() as db, redirect_stdout(StringIO()), \
             patch.object(export_panel, "load_providers", lambda: list(providers)):
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            return export_panel.export(db, ASOF, self.temp / name)

    def test_the_panel_equals_the_audit_panel(self):
        from evaluate_districts import audit_panel
        from model_lab.panel import load_panel
        from sequence_inputs import build_sequences
        import train_seoul

        definition = feature_registry.FeatureDef("anchor_month", "-", "stub", kind="extra", missing="nan")

        def compute(db, keys, anchor):
            return keys[["complex_id", "area_group"]].assign(anchor_month=anchor.month)

        manifest = self.export(providers=[SimpleNamespace(__name__="stub", FEATURES=[definition], compute=compute)])
        panel = load_panel(self.temp / "panel")
        frame = panel.frame
        self.assertEqual((manifest["asof"], manifest["first_origin"], manifest["last_origin"], manifest["rows"]),
                         ("2026-11", "2025-08", "2026-06", len(frame)))
        self.assertEqual(list(frame.district.unique()), list(DISTRICTS))
        self.assertEqual(len(panel.manifest["files"]), 2 + 25)
        np.testing.assert_array_equal(frame.anchor_month, pd.PeriodIndex(frame.month, freq="M").month)
        np.testing.assert_array_equal(frame.district_apt_index_change_3m, frame.gwangjin_apt_index_change_3m)
        origins = pd.period_range("2025-08", "2026-06", freq="M")
        with self.connect() as db:
            for code in ("11215", "11680"):
                with redirect_stdout(StringIO()):
                    trades = train_seoul.read_trades(db, code, DISTRICTS[code], ASOF)
                macro = self.temp / "panel/macro" / f"{code}.csv"
                expected = audit_panel(trades, macro, origins)
                found = frame[frame.district == code]
                self.assertEqual(found.complex_id.tolist(), expected.complex_id.tolist())
                for column in expected.columns.drop(["complex_id", "month"]):
                    np.testing.assert_array_equal(found[column].to_numpy(float),
                                                  expected[column].to_numpy(float), err_msg=column)
                self.assertEqual(found.month.tolist(), expected.month.tolist())
                sequences = build_sequences(trades, origins, macro, expected)
                np.testing.assert_array_equal(panel.sequences.values[found.index], sequences.values)
                np.testing.assert_array_equal(panel.sequences.mask[found.index], sequences.mask)
        with self.assertRaisesRegex(ValueError, "new output directory"):
            self.export()
        (self.temp / "panel/macro/11215.csv").write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "differs from the manifest: macro/11215.csv"):
            load_panel(self.temp / "panel")

    def test_an_incomplete_history_leaves_nothing_behind(self):
        self.db.execute("DELETE FROM trade_history_imports WHERE district='11680'")
        with self.assertRaisesRegex(ValueError, "Incomplete historical import: 11680"):
            self.export()
        self.assertEqual(list(self.temp.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
