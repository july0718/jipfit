"""Forecast performance: batch forecasts, the holdout evaluation and its import, live tracking and the API.

The PostgreSQL cases need JIPFIT_TEST_DSN (a disposable server, see test_lifecycle_db.py). Cases that need
scikit-learn or FastAPI are skipped without them.
"""
from contextlib import redirect_stdout
from datetime import date
import importlib.util
from io import StringIO
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uuid

import joblib
import numpy as np
import pandas as pd

from districts import DISTRICTS, GWANGJIN
import inference

DSN = os.environ.get("JIPFIT_TEST_DSN")
ROOT = Path(__file__).resolve().parent
PUBLISHED = ROOT.parent / "frontend/public/metadata/seoul-forecast-reference.json"
FLAG = "JIPFIT_INDEXED_REFERENCE"


def installed(*names):
    def found(name):
        try:
            return importlib.util.find_spec(name) is not None
        except ValueError:  # A stand-in module installed by another test has no spec.
            return False
    return all(found(name) for name in names)


def real_psycopg():
    try:
        import psycopg
    except ModuleNotFoundError:
        return None
    return psycopg if getattr(psycopg, "__file__", None) else None  # not the unit tests' stand-in


def complex_id(district, number):
    return f"서울특별시 {district} 시험동|{number}|단지{number}"


GANGNAM = complex_id("강남구", 1)
GURO = complex_id("구로구", 2)


class HoldoutModel:
    """Stand-in for the April 2025 Seoul artifact (module level, so joblib can store it)."""
    spec, features = {}, []

    def predict(self, frame):
        sign = np.where(frame.complex_id.str.endswith("1"), 1.0, -1.0)
        return np.column_stack([sign * 0.004 * h for h in (3, 6, 12)])


class FlatBaseline:
    def predict(self, frame):
        return np.full((len(frame), 3), 0.002)


def holdout_trades(code, district, cutoff):
    """Two complexes per district with a monthly trade each from 2022-01 to 2026-09."""
    rows = []
    base = 900 + int(code) % 97
    for number in (1, 2):
        for offset, period in enumerate(pd.period_range("2022-01", cutoff - 2, freq="M")):
            wave = math.sin(offset / 5 + number + int(code) % 11)
            rows.append({"complex_id": complex_id(district, number), "area_group": 60,
                         "contract_date": period.start_time.date(), "area": 60.0, "floor": 5,
                         "price_manwon": round(60 * base * (1 + 0.004 * offset * (number - 1.4) + 0.05 * wave), 3),
                         "built": 2000, "period": period})
    return pd.DataFrame(rows)


class NoDatabase:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, *args):
        return None


def run_holdout(module, directory, name, *arguments):
    """Run the evaluation script on the synthetic trades; returns its output prefix."""
    directory = Path(directory)
    artifact = directory / "seoul-2025-04.joblib"
    if not artifact.exists():
        joblib.dump({"model": HoldoutModel(), "scope": list(DISTRICTS), "cutoff": "2025-04"}, artifact)
    prefix = directory / name / "holdout"
    with patch.object(module.psycopg, "connect", lambda **kw: NoDatabase()), \
         patch.object(module, "read_trades", lambda db, code, district, cutoff: holdout_trades(code, district, cutoff)), \
         patch.object(module, "train", lambda *args: FlatBaseline()), \
         patch.object(module, "TRADE_START", pd.Period("2022-01", freq="M")), \
         patch("sys.argv", ["evaluate_seoul_holdout.py", "--model", str(artifact), "--output-prefix", str(prefix),
                            *arguments]), redirect_stdout(StringIO()):
        module.main()
    return prefix


def csv_path(prefix, scope):
    return prefix.parent / f"{prefix.name}-{scope}.csv"


# summary.csv of the script at 8847ec0 on holdout_trades: (horizon, model) -> eligible, scored, MAE, Bias.
GOLDEN = {
    (3, "flat"): (300, 300, 4.112508794861074, -0.12271514615228045),
    (3, "gwangjin_2025"): (300, 300, 4.111512481280815, 0.07748498724774625),
    (3, "seoul"): (300, 300, 4.423160973955981, -0.1155150597518658),
    (6, "flat"): (300, 300, 5.493471132570188, -0.49501034988092857),
    (6, "gwangjin_2025"): (300, 300, 5.4827937921221865, -0.2948102164809021),
    (6, "seoul"): (300, 300, 6.20841347930775, -0.4662089674543866),
    (12, "flat"): (300, 300, 6.687875649370597, -1.3502440511291907),
    (12, "gwangjin_2025"): (300, 300, 6.656752088897687, -1.1500439177291641),
    (12, "seoul"): (300, 300, 8.810029789738538, -1.2350219310304278),
}


@unittest.skipUnless(installed("sklearn") and real_psycopg(), "scikit-learn and psycopg are required")
class HoldoutEvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import evaluate_seoul_holdout

        cls.module = evaluate_seoul_holdout
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.default = run_holdout(cls.module, cls.temp.name, "default")
        cls.extended = run_holdout(cls.module, cls.temp.name, "trend", "--test-end", "2026-06")

    def test_the_default_run_keeps_its_results(self):
        summary = pd.read_csv(csv_path(self.default, "summary"))
        found = {(int(r.horizon), r.model): (int(r.eligible), int(r.scored), r.mae_pp, r.bias_pp)
                 for r in summary.itertuples()}
        self.assertEqual(set(found), set(GOLDEN))
        for key, (eligible, scored, mae, bias) in GOLDEN.items():
            with self.subTest(key=key):
                self.assertEqual(found[key][:2], (eligible, scored))
                self.assertAlmostEqual(found[key][2], mae, places=9)
                self.assertAlmostEqual(found[key][3], bias, places=9)
        month = pd.read_csv(csv_path(self.default, "month"))
        self.assertEqual(sorted(month.month.unique()), [f"2025-{m:02d}" for m in range(4, 10)])
        reference = json.loads((self.default.parent / "holdout-seoul-reference.json").read_text(encoding="utf-8"))
        self.assertEqual([r["sample_count"] for r in reference["horizons"]],
                         [found[(h, "seoul")][1] for h in (3, 6, 12)])

    def test_naming_the_default_test_end_changes_nothing(self):
        named = run_holdout(self.module, self.temp.name, "named", "--test-end", "2025-09")
        files = sorted(path.name for path in self.default.parent.iterdir())
        self.assertEqual(sorted(path.name for path in named.parent.iterdir()), files)
        self.assertEqual(len(files), 9)
        for name in files:
            with self.subTest(file=name):
                self.assertEqual((named.parent / name).read_bytes(), (self.default.parent / name).read_bytes())

    def test_a_longer_test_period_scores_each_horizon_while_final_and_writes_no_reference(self):
        month = pd.read_csv(csv_path(self.extended, "month"))
        last = month[month.model == "seoul"].groupby("horizon").month.max().to_dict()
        self.assertEqual(last, {3: "2026-06", 6: "2026-03", 12: "2025-09"})
        self.assertFalse((self.extended.parent / "holdout-seoul-reference.json").exists())
        for scope in ("summary", "district", "detail", "seoul-residuals", "price-overall"):
            self.assertTrue(csv_path(self.extended, scope).is_file(), scope)
        # The months of the default run are scored the same way inside the longer one.
        default = pd.read_csv(csv_path(self.default, "month"))
        merged = default.merge(month, on=["month", "horizon", "model"], suffixes=("", "_long"))
        self.assertEqual(len(merged), len(default))
        pd.testing.assert_series_equal(merged.mae_pp, merged.mae_pp_long, check_names=False)

    def test_an_uncovered_test_month_stops_with_the_last_covered_month(self):
        with self.assertRaisesRegex(ValueError, r"covered through 2026-\d\d; requested through 2027-12"):
            run_holdout(self.module, self.temp.name, "uncovered", "--test-end", "2027-12")
        self.assertFalse((Path(self.temp.name) / "uncovered").exists())


def evaluation_files(directory, *, months=tuple(f"2025-{m:02d}" for m in range(4, 10)), change=None):
    """Aggregate CSVs shaped like the evaluation output, matching the published official figures."""
    published = {r["months"]: r for r in json.loads(PUBLISHED.read_text(encoding="utf-8"))["horizons"]}

    def row(horizon, model, **keys):
        seoul = model == "seoul"
        return {**keys, "horizon": horizon, "model": model, "eligible": 100, "scored": 90,
                "mae_pp": published[horizon]["mae_pp"] if seoul else 20.0 + horizon,
                "bias_pp": published[horizon]["bias_pp"] if seoul else -1.5,
                "direction_pct": 61.25, "coverage_pct": 90.0}

    models = ("flat", "gwangjin_2025", "seoul")
    frames = {
        "summary": [row(h, m) for h in (3, 6, 12) for m in models],
        "district": [row(h, m, district=code) for code in DISTRICTS for h in (3, 6, 12) for m in models],
        "month": [row(h, m, month=month) for month in months for h in (3, 6, 12) for m in models],
    }
    frames = {scope: pd.DataFrame(rows) for scope, rows in frames.items()}
    if change:
        change(frames)
    prefix = Path(directory) / "holdout"
    for scope, frame in frames.items():
        frame.to_csv(csv_path(prefix, scope), index=False)
    # Per-complex files stay unread; reading these would fail.
    for scope in ("detail", "seoul-residuals"):
        csv_path(prefix, scope).write_bytes(b"\xff\xfe not a csv")
    model = Path(directory) / "seoul-2025-04.joblib"
    joblib.dump({"cutoff": "2025-04"}, model)
    return prefix, model


@unittest.skipUnless(real_psycopg(), "psycopg is required")
class BacktestFileTests(unittest.TestCase):
    def setUp(self):
        import import_backtest

        self.importer = import_backtest
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)

    def check(self, role="official", **kwargs):
        prefix, model = evaluation_files(self.temp, **kwargs)
        summary, district, month = self.importer.load_results(prefix)
        if role == "official":
            self.importer.check_official(summary, month, PUBLISHED)
        return summary, district, month

    def test_only_the_three_aggregate_files_and_two_models_are_read(self):
        read = pd.read_csv
        with patch.object(self.importer.pd, "read_csv", side_effect=lambda path, **kw: read(path, **kw)) as spy:
            summary, district, month = self.check()
        self.assertEqual([Path(call.args[0]).name for call in spy.call_args_list],
                         ["holdout-summary.csv", "holdout-district.csv", "holdout-month.csv"])
        self.assertEqual((len(summary), len(district), len(month)), (6, 150, 36))
        for frame in (summary, district, month):
            self.assertEqual(set(frame.model), {"seoul", "flat"})
        self.assertEqual(set(district.district), set(DISTRICTS))

    def refused(self, pattern, **kwargs):
        with self.assertRaisesRegex(ValueError, pattern):
            self.check(**kwargs)

    def test_broken_aggregates_are_refused(self):
        def alter(scope, column, value):
            def change(frames):
                frames[scope][column] = frames[scope][column].astype(object)
                index = frames[scope].index[frames[scope].model == "seoul"][0]
                frames[scope].loc[index, column] = value
            return change

        def drop_district(frames):
            frames["district"] = frames["district"][frames["district"].district != "11680"]

        def drop_flat(frames):
            frames["summary"] = frames["summary"][frames["summary"].model != "flat"]

        cases = (("all 25 districts", drop_district), ("expected seoul and flat", drop_flat),
                 ("non-finite", alter("district", "mae_pp", float("inf"))),
                 ("non-finite", alter("month", "bias_pp", None)),
                 ("scored exceeds eligible", alter("summary", "scored", 101)),
                 ("horizons must be", alter("month", "horizon", 9)),
                 ("whole numbers", alter("summary", "scored", 89.5)),
                 ("YYYY-MM", alter("month", "month", "2025-13")))
        for pattern, change in cases:
            with self.subTest(pattern=pattern):
                self.refused(pattern, change=change)

    def test_the_model_must_be_the_april_2025_artifact(self):
        path = self.temp / "model.joblib"
        joblib.dump({"cutoff": "2026-11"}, path)
        with self.assertRaisesRegex(ValueError, "cutoff must be 2025-04"):
            self.importer.model_identity(path)

    def test_official_months_are_exactly_april_to_september_2025(self):
        for months in (("2025-04", "2025-05"), tuple(f"2025-{m:02d}" for m in range(4, 11))):
            with self.subTest(months=months):
                self.refused("exactly 2025-04..2025-09", months=months)
        self.refused("must start in 2025-04", months=("2025-05",), role="trend")

    def test_official_figures_must_match_the_published_reference(self):
        def shift(amount):
            def change(frames):
                summary = frames["summary"]
                summary.loc[(summary.model == "seoul") & (summary.horizon == 6), "mae_pp"] += amount
            return change

        self.check(change=shift(5e-7))
        published = json.loads(PUBLISHED.read_text(encoding="utf-8"))["horizons"][1]["mae_pp"]
        with self.assertRaises(ValueError) as raised:
            self.check(change=shift(2e-6))
        message = str(raised.exception)
        self.assertIn("6m mae_pp", message)
        self.assertIn(repr(published), message)
        self.assertIn(repr(published + 2e-6)[:12], message)
        # The trend run covers other months, so it is not compared with the published figures.
        self.check(role="trend", change=shift(1.0))


class DatabaseCase(unittest.TestCase):
    """A throwaway database holding the schema the services build."""

    def setUp(self):
        import refresh

        psycopg = self.psycopg = real_psycopg()
        name = "jipfit_test_" + uuid.uuid4().hex[:12]
        admin = psycopg.connect(DSN, autocommit=True)
        admin.execute(f"CREATE DATABASE {name} TEMPLATE template0 ENCODING 'UTF8'")
        self.addCleanup(admin.close)
        self.addCleanup(admin.execute, f"DROP DATABASE {name} WITH (FORCE)")
        self.conninfo = f"{DSN} dbname={name}"
        self.db = psycopg.connect(self.conninfo, autocommit=True)
        self.addCleanup(self.db.close)
        schema = (ROOT / "db/init.sql").read_text(encoding="utf-8").split("INSERT INTO")[0]
        self.db.execute(schema + "COMMIT;")
        self.db.execute("""ALTER TABLE model_inputs ALTER COLUMN momentum6 DROP NOT NULL,
            ALTER COLUMN momentum12 DROP NOT NULL, ALTER COLUMN volatility DROP NOT NULL,
            ADD COLUMN indexed_log_current double precision""")
        connect = psycopg.connect
        self.connect = lambda **kw: connect(self.conninfo, **kw)
        with patch.object(refresh.psycopg, "connect", self.connect):
            refresh._schema_ready = False
            refresh.ensure_schema()
        refresh._schema_ready = False

    def value(self, sql, params=None):
        return self.db.execute(sql, params).fetchone()[0]

    def home(self, cid, *groups):
        self.db.execute("INSERT INTO complexes(complex_id,name,address,built) VALUES (%s,%s,%s,1990)",
                        (cid, cid.split("|")[-1], cid.split("|")[0]))
        for group in groups or (60,):
            self.db.execute("INSERT INTO area_groups VALUES (%s,%s,59.5)", (cid, group))

    def model_input(self, cid, month, *, group=60, log_current=7.0, indexed=7.2):
        columns = ["complex_id", "area_group", "month", "built", "age", "log_current", "count6", "count12",
                   "momentum6", "momentum12", "volatility", "months_since_trade", "floor_known", "time_index",
                   "month_sin", "month_cos", "policy_rate", "policy_rate_change_3m",
                   "gwangjin_apt_index_change_3m", "gwangjin_apt_index_change_12m", "indexed_log_current"]
        row = dict.fromkeys(columns, 1.0)
        row.update(complex_id=cid, area_group=group, month=month, log_current=log_current, momentum6=0.1,
                   indexed_log_current=indexed)
        self.db.execute(f"INSERT INTO model_inputs({','.join(columns)}) VALUES "
                        f"({','.join(['%s'] * len(columns))})", [row[c] for c in columns])

    def snapshot(self, cid, month, *, group=60, current=7.0, served=(7.01, 7.02, 7.04), sha="a" * 64):
        district = next(code for code, name in DISTRICTS.items() if name == cid.split(" ")[1])
        self.db.execute("""INSERT INTO forecast_snapshots VALUES
            (%s,%s,%s,%s,59.5,%s,%s,%s,%s,0,0,0,false,%s,'2026-11')""",
                        (month, cid, group, district, current, *served, sha))

    def exclude(self, cid, day):
        self.db.execute("INSERT INTO complex_training_exclusions(complex_id, exclude_from, reason) "
                        "VALUES (%s,%s,'test')", (cid, day))

    def trade(self, cid, day, ppm=1100.0, *, group=60, cancelled=False):
        self.db.execute("""INSERT INTO trades(complex_id,area_group,contract_date,area,floor,price_manwon,
            is_cancelled) VALUES (%s,%s,%s,59.5,3,%s,%s)""", (cid, group, day, round(ppm * 59.5, 4), cancelled))


@unittest.skipUnless(DSN and real_psycopg(), "set JIPFIT_TEST_DSN (and install psycopg) to run")
class ImportAndReportTests(DatabaseCase):
    CURRENT = {"sha256": "b" * 64, "cutoff": "2026-11", "indexed_reference": True}

    def run_import(self, role, **kwargs):
        import import_backtest

        with TemporaryDirectory() as temp, patch("builtins.print"):
            prefix, model = evaluation_files(temp, **kwargs)
            return import_backtest.run(self.db, prefix, model, role, PUBLISHED)

    def test_importing_a_role_again_replaces_only_that_role(self):
        self.assertEqual(self.run_import("official"), 6 + 150 + 36)
        trend_months = tuple(str(m) for m in pd.period_range("2025-04", "2026-06", freq="M"))
        self.assertEqual(self.run_import("trend", months=trend_months), 6 + 150 + 15 * 6)
        first = self.value("SELECT imported_at FROM forecast_backtest_runs WHERE role='official'")
        self.run_import("official")
        self.assertEqual(self.db.execute("""SELECT role, count(*) FROM forecast_backtest_metrics
            GROUP BY role ORDER BY role""").fetchall(), [("official", 192), ("trend", 246)])
        self.assertGreater(self.value("SELECT imported_at FROM forecast_backtest_runs WHERE role='official'"), first)
        self.assertEqual(self.db.execute("""SELECT model_cutoff, test_start, test_end, as_of
            FROM forecast_backtest_runs ORDER BY role""").fetchall(),
                         [("2025-04", "2025-04", "2025-09", "2026-11"),
                          ("2025-04", "2025-04", "2026-06", "2026-11")])
        self.assertEqual(self.value("SELECT count(*) FROM forecast_backtest_metrics WHERE model NOT IN "
                                    "('seoul','flat')"), 0)

        # A refused file leaves the stored run alone.
        def break_summary(frames):
            frames["summary"].loc[:, "scored"] = 101

        stored = self.db.execute("SELECT * FROM forecast_backtest_runs ORDER BY role").fetchall()
        with self.assertRaises(ValueError):
            self.run_import("official", change=break_summary)
        self.assertEqual(self.db.execute("SELECT * FROM forecast_backtest_runs ORDER BY role").fetchall(), stored)
        self.assertEqual(self.value("SELECT count(*) FROM forecast_backtest_metrics"), 438)

    def test_the_command_reports_a_refusal_and_imports(self):
        import import_backtest

        with TemporaryDirectory() as temp, patch.object(import_backtest.psycopg, "connect", self.connect):
            prefix, model = evaluation_files(temp)
            arguments = ["--prefix", str(prefix), "--model", str(model), "--role", "official"]
            with self.assertRaises(SystemExit) as raised, patch("sys.stderr", new_callable=StringIO) as error:
                import_backtest.main(arguments + ["--reference", str(Path(temp) / "missing.json")])
            self.assertEqual(raised.exception.code, 1)
            self.assertIn("Published reference not found", error.getvalue())
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(import_backtest.main(arguments), 0)
        self.assertIn("Imported official: 192 rows", output.getvalue())
        self.assertIn(" 3m seoul MAE 7.634%p", output.getvalue())


class PackagingTests(unittest.TestCase):
    def test_the_image_holds_the_new_files(self):
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        copied = " ".join(line for line in dockerfile.splitlines() if line.startswith("COPY "))
        for name in ("import_backtest.py",
                     "db/forecast_performance.sql", "evaluate_seoul_holdout.py", "train_seoul.py"):
            self.assertIn(name, copied.split())

    def test_the_api_and_the_updater_prepare_the_tables(self):
        for module in ("main.py", "refresh.py"):
            self.assertIn("db/forecast_performance.sql", (ROOT / module).read_text(encoding="utf-8"), module)
        sql = (ROOT / "db/forecast_performance.sql").read_text(encoding="utf-8")
        tables = ("forecast_backtest_runs", "forecast_backtest_metrics", "forecast_snapshots", "forecast_outcomes")
        for table in tables:
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {table} (", sql)
        # No reference to a table another file creates.
        import re
        self.assertEqual(set(re.findall(r"REFERENCES (\w+)", sql)), {"forecast_backtest_runs"})


if __name__ == "__main__":
    unittest.main()
