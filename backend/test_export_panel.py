"""The exported panel equals evaluate_districts.audit_panel on a synthetic database."""
from contextlib import redirect_stdout
import csv
from datetime import date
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
SPARSE = "서울특별시 광진구 시험동|7|드묾"     # Few trades: never three in 12 months.
STALE = "서울특별시 광진구 시험동|8|옛거래"    # Enough trades, but none recently at the latest anchors.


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
        for cid, months in ((SPARSE, ("2025-03", "2025-11", "2026-06")),
                            (STALE, ("2025-09", "2025-10", "2025-11", "2025-12"))):
            self.home(cid, 60)
            rows.extend((cid, 60, pd.Period(month, freq="M").to_timestamp().date(), 60.0, 4, 54000 + number)
                        for number, month in enumerate(months))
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

    def export(self, name="panel", providers=(), **options):
        from model_lab import export_panel

        with self.connect() as db, redirect_stdout(StringIO()), \
             patch.object(export_panel, "load_providers", lambda: list(providers)):
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            return export_panel.export(db, ASOF, self.temp / name, **options)

    def test_verified_redevelopment_snapshots_follow_publication_dates(self):
        from feature_providers import supply_pipeline
        from model_lab import export_panel
        from model_lab.panel import load_panel
        from redevelopment import read_snapshot, store_snapshot

        cid = holdout_trades("11215", DISTRICTS["11215"], ASOF).complex_id.iloc[0]
        self.db.execute("UPDATE complexes SET latitude = 37.54, longitude = 127.08 WHERE complex_id = %s", (cid,))
        sample = self.temp / "verified_projects.csv"
        header = ("project_id,dong,name,latitude,longitude,planned_households,project_approved_on,"
                  "management_disposal_on,completed_on,completion_status,source\n")
        row = "probe,other,External project,37.543,127.08,827,2025-08-01,,"
        sample.write_text(header + row + ",active,fixture\n", encoding="utf-8")
        first = date(2025, 9, 2)
        projects = read_snapshot(sample, first)
        store_snapshot(self.db, first, projects, complete_coverage=True)
        store_snapshot(self.db, first, projects, complete_coverage=True)

        sample.write_text(header + row + "2025-11-01,completed,fixture\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "invalid or duplicate"):
            read_snapshot(sample, first)
        second = date(2025, 11, 9)
        completed = read_snapshot(sample, second)
        store_snapshot(self.db, second, completed, complete_coverage=True)
        with self.assertRaisesRegex(ValueError, "different snapshot"):
            store_snapshot(self.db, second, projects, complete_coverage=True)
        store_snapshot(self.db, date(2025, 12, 10), completed)

        with patch.object(export_panel, "baseline_performance", return_value={}):
            self.export("redev-asof", providers=(supply_pipeline,))
        frame = load_panel(self.temp / "redev-asof").frame
        actual = frame[frame.complex_id == cid].set_index("month").redev_approved_1km_hh
        self.assertTrue(pd.isna(actual["2025-09"]))
        self.assertEqual(actual[["2025-10", "2025-11", "2025-12"]].tolist(), [827, 827, 0])
        self.assertTrue(pd.isna(actual["2026-01"]))

    def test_historical_redevelopment_sample_in_november_panel(self):
        from feature_providers import supply_pipeline
        from model_lab import export_panel
        from model_lab.panel import load_panel
        from redevelopment import SNAPSHOT_COLUMNS, read_snapshot, store_snapshot

        # The reference home and its trades are synthetic. The two nearby projects come from the archived Seoul files.
        cid = holdout_trades("11170", DISTRICTS["11170"], ASOF).complex_id.iloc[0]
        self.db.execute("UPDATE complexes SET latitude = 37.529, longitude = 126.9975 WHERE complex_id = %s", (cid,))
        editions = (
            (date(2026, 2, 10), "https://opengov.seoul.go.kr/public/35420396"),
            (date(2026, 5, 6), "https://opengov.seoul.go.kr/public/36025218"),
        )
        rows = (
            ("7671", "보광동", "한남2구역", 37.5312976, 126.9971127, 1537,
             "2021-11-26", "2025-07-25", "", "active"),
            ("7673", "보광동", "한남4구역", 37.5268318, 126.998237, 2331,
             "2025-11-14", "", "", "active"),
        )
        sample = self.temp / "historical_redevelopment.csv"
        for published_on, source in editions:
            with sample.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(SNAPSHOT_COLUMNS)
                writer.writerows((*row, source) for row in rows)
            projects = read_snapshot(sample, published_on)
            store_snapshot(self.db, published_on, projects)

        with patch.object(export_panel, "baseline_performance", return_value=None):
            self.export("historical-redev", providers=(supply_pipeline,))
        frame = load_panel(self.temp / "historical-redev").frame
        actual = frame.loc[frame.complex_id == cid].set_index("month")
        self.assertTrue(pd.isna(actual.at["2026-02", "redev_approved_1km_hh"]))
        months = ["2026-03", "2026-05", "2026-06"]
        self.assertEqual(actual.loc[months, "redev_approved_1km_hh"].tolist(), [3868] * 3)
        self.assertEqual(actual.loc[months, "supply_missing"].tolist(), ["redev_partial"] * 3)

    def test_a_comparison_panel_keeps_the_excluded_trades(self):
        from model_lab import export_panel
        from model_lab.panel import load_panel

        excluded = holdout_trades("11215", DISTRICTS["11215"], ASOF).complex_id.iloc[0]
        self.db.execute("""INSERT INTO complex_training_exclusions(complex_id, exclude_from, reason)
            VALUES (%s, '2025-01-01', 'test')""", (excluded,))
        measured = []

        def baseline(frame, sequences, asof, sha, exclusions=True):
            self.assertEqual(len(frame), len(sequences))
            measured.append((int(frame.eligible.sum()), exclusions))
            metrics = [{"horizon": h, "n": len(frame), "mae_pp": len(frame) / 100, "bias_pp": 0.0}
                       for h in (3, 6, 12)]
            return {"recipe": "joint_curve", "folds": {"F2025": {"metrics": metrics}}}

        with patch.object(export_panel, "baseline_performance", baseline):
            usual = self.export("usual")
            comparison = self.export("comparison", exclusions=False)
        self.assertEqual((usual["training_exclusions"], comparison["training_exclusions"]), (True, False))
        self.assertNotIn("exclusion_effect", usual)
        found = {name: load_panel(self.temp / name) for name in ("usual", "comparison")}
        rows = {name: panel.frame[panel.frame.complex_id == excluded] for name, panel in found.items()}
        # Trades from 2025-01 on are removed, so the home has no input at these origins in the usual panel.
        self.assertEqual((len(rows["usual"]), len(rows["comparison"])), (0, 11))
        self.assertFalse(found["comparison"].info["training_exclusions"])
        effect = comparison["exclusion_effect"]
        # 2025-01 .. 2026-09 is 21 monthly trades.
        self.assertEqual(effect["excluded_trades"], {"11215": 21})
        self.assertEqual(effect["rows_without_exclusions"] - effect["rows_with_exclusions"], 11)
        self.assertEqual(measured[1:], [(effect["rows_without_exclusions"], False),
                                        (effect["rows_with_exclusions"], True)])
        change = effect["folds"]["F2025"][0]
        self.assertAlmostEqual(change["mae_change_pp"],
                               change["mae_pp_without_exclusions"] - change["mae_pp_with_exclusions"])
        self.assertGreater(change["mae_change_pp"], 0)
        # The rows the usual panel would have are exactly those it has.
        self.assertEqual(effect["rows_with_exclusions"], int(found["usual"].frame.eligible.sum()))
        # Without exclusions the panel matches one made from a database that has none.
        self.db.execute("DELETE FROM complex_training_exclusions")
        with patch.object(export_panel, "baseline_performance", baseline):
            self.export("clean")
        clean = load_panel(self.temp / "clean")
        pd.testing.assert_frame_equal(found["comparison"].frame, clean.frame)
        np.testing.assert_array_equal(found["comparison"].sequences.values, clean.sequences.values)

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
        self.assertEqual(len(panel.manifest["files"]), 4 + 25)
        np.testing.assert_array_equal(frame.anchor_month, pd.PeriodIndex(frame.month, freq="M").month)
        np.testing.assert_array_equal(frame.district_apt_index_change_3m, frame.gwangjin_apt_index_change_3m)
        origins = pd.period_range("2025-08", "2026-06", freq="M")
        with self.connect() as db:
            for code in ("11215", "11680"):
                with redirect_stdout(StringIO()):
                    trades = train_seoul.read_trades(db, code, DISTRICTS[code], ASOF)
                macro = self.temp / "panel/macro" / f"{code}.csv"
                expected = audit_panel(trades, macro, origins)
                found = frame[(frame.district == code) & frame.eligible]
                self.assertEqual(found.complex_id.tolist(), expected.complex_id.tolist())
                for column in expected.columns.drop(["complex_id", "month"]):
                    np.testing.assert_array_equal(found[column].to_numpy(float),
                                                  expected[column].to_numpy(float), err_msg=column)
                self.assertEqual(found.month.tolist(), expected.month.tolist())
                sequences = build_sequences(trades, origins, macro, expected)
                np.testing.assert_array_equal(panel.sequences.values[found.index], sequences.values)
                np.testing.assert_array_equal(panel.sequences.mask[found.index], sequences.mask)
                self.check_sparse_rows(panel, code, trades, macro, origins)
        self.check_coverage(panel)
        with self.assertRaisesRegex(ValueError, "new output directory"):
            self.export()
        (self.temp / "panel/macro/11215.csv").write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "differs from the manifest: macro/11215.csv"):
            load_panel(self.temp / "panel")

    def check_sparse_rows(self, panel, code, trades, macro, origins):
        """Sparse rows carry the values and targets the same calculation gives with a lower minimum."""
        from evaluate_districts import audit_panel
        from sequence_inputs import build_sequences

        every = audit_panel(trades, macro, origins, min_count12=1)
        expected = every[every.count12 < 3].reset_index(drop=True)
        found = panel.frame[(panel.frame.district == code) & ~panel.frame.eligible]
        self.assertEqual(list(zip(found.complex_id, found.month)), list(zip(expected.complex_id, expected.month)))
        for column in ("log_current", "count12", "momentum6", "volatility", "y3", "y6", "y12"):
            np.testing.assert_array_equal(found[column].to_numpy(float), expected[column].to_numpy(float),
                                          err_msg=column)
        if code == "11215":
            # STALE is sparse only while its first trades are the only ones in the window.
            self.assertEqual(set(found.complex_id), {SPARSE, STALE})
            self.assertLessEqual(found[found.complex_id == STALE].month.max(), "2025-12")
            self.assertTrue(found.y3.notna().any())
            np.testing.assert_array_equal(panel.sequences.values[found.index],
                                          build_sequences(trades, origins, macro, expected).values)

    def check_coverage(self, panel):
        eligibility = pd.read_parquet(self.temp / "panel/eligibility.parquet")
        self.assertEqual((eligibility.month.min(), eligibility.month.max()), ("2025-08", "2026-11"))
        self.assertEqual(set(eligibility.dong), {"시험동"})
        # Every eligible panel row is ``ok``, and every ``ok`` of an origin is an eligible panel row.
        origins = eligibility[(eligibility.month <= "2026-06") & (eligibility.reason == "ok")]
        rows = panel.frame[panel.frame.eligible]
        self.assertEqual(sorted(zip(origins.complex_id, origins.month)),
                         sorted(zip(rows.complex_id, rows.month)))
        coverage = pd.read_csv(self.temp / "panel/coverage.csv", dtype={"district": str}).set_index("district")
        self.assertEqual(len(coverage), 25)
        # At 2026-11: two monthly homes are ok, SPARSE has two trades, STALE traded 11..15 months ago.
        self.assertEqual(coverage.loc["11215", ["month", "total", "ok", "count_lt3", "no_recent_price", "both"]]
                         .tolist(), ["2026-11", 4, 2, 1, 1, 0])
        self.assertEqual(coverage.loc["11215"].provided_pct, 50.0)
        self.assertEqual(coverage.loc["11680", ["total", "ok"]].tolist(), [2, 2])

    def test_supply_panel_preserves_release_cutoff_and_missing_end_month(self):
        from feature_providers import supply_pipeline
        from macro_series import load_to_db
        from model_lab import export_panel
        from model_lab.panel import PANEL_FILE

        starts = [
            ("SEOUL", str(month), "starts", 0 if str(month) == "2025-07" else 10,
             (month + 2).start_time.date())
            for month in pd.period_range("2024-08", "2025-08", freq="M")
        ]
        permits = [
            ("METRO", str(month), "permits", 10, (month + 2).start_time.date())
            for month in pd.period_range("2022-09", "2025-09", freq="M")
        ]
        # The required September observation exists in PostgreSQL but is published after November 1.
        permits[-1] = (*permits[-1][:-1], pd.Timestamp("2025-11-02").date())
        load_to_db(self.db, starts + permits + [
            ("SEOUL", "2025-08", "households", 1000, pd.Timestamp("2025-09-15").date())
        ])
        with patch.object(export_panel, "baseline_performance", return_value=None):
            self.export("supply", providers=[supply_pipeline])
        frame = pd.read_parquet(self.temp / "supply" / PANEL_FILE)
        october = frame[frame.month == "2025-10"]
        november = frame[frame.month == "2025-11"]
        self.assertFalse(october.empty)
        self.assertFalse(november.empty)
        np.testing.assert_allclose(october.seoul_starts_12m_ratio, 110 / 1000)
        np.testing.assert_allclose(october.metro_permits_36m_ratio, 360 / 1000)
        self.assertTrue(november.seoul_starts_12m_ratio.isna().all())
        self.assertTrue(november.metro_permits_36m_ratio.isna().all())

    def test_an_incomplete_history_leaves_nothing_behind(self):
        self.db.execute("DELETE FROM trade_history_imports WHERE district='11680'")
        with self.assertRaisesRegex(ValueError, "Incomplete historical import: 11680"):
            self.export()
        self.assertEqual(list(self.temp.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
