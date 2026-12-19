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
# The production model before W3 (core features only, format 1), kept in model_archive by the promotion. Tests whose
# fixtures (db/gwangjin, the synthetic service tables) hold no extra features serve this one.
LEGACY_MODEL = ROOT / "model_archive" / "joint_curve_allhistory@2026-11-763bbf4f31f4.joblib"


def legacy_model(test):
    """Serve LEGACY_MODEL for the rest of ``test`` (inference and the tools that read the model path)."""
    from model_lab import select_golden

    legacy = {"sha256": "763bbf4f31f4bd7551fc27f0bd016bdc5a805eb95cb6b167b0fbd4910ec638b9",
              "cutoff": "2026-11", "model_version": "joint_curve_allhistory@2026-11"}
    for patcher in (patch.object(inference, "APPROVED_MODEL", legacy),
                    patch.object(inference, "_manifest_current", return_value=legacy)):
        patcher.start()
        test.addCleanup(patcher.stop)

    for target in (inference, select_golden):
        patcher = patch.object(target, "MODEL_PATH", LEGACY_MODEL)
        patcher.start()
        test.addCleanup(patcher.stop)
    inference.model_fingerprint.cache_clear()
    test.addCleanup(inference.model_fingerprint.cache_clear)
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


class LinearModel:
    """A deterministic stand-in: growth depends on the row and the horizon only."""
    features = ["area_group", "log_current", "momentum6"]

    def predict(self, frame, months=(3, 6, 12)):
        momentum = frame.momentum6.fillna(0.5).to_numpy()
        base = 0.001 * frame.log_current.to_numpy() + 0.01 * momentum + 0.00001 * frame.area_group.to_numpy()
        return np.column_stack([base * month for month in months])


def input_row(cid, *, indexed=7.2, log_current=7.0, momentum6=0.1, month="2026-11", area_group=60):
    return {"complex_id": cid, "area_group": area_group, "month": month, "representative_area": 59.5,
            "log_current": log_current, "indexed_log_current": indexed, "momentum6": momentum6}


class ForecastManyTests(unittest.TestCase):
    ROWS = [input_row(GANGNAM), input_row(GURO, indexed=None, momentum6=None),
            input_row(GURO, indexed=float("nan"), log_current=6.4, area_group=84),
            input_row(GANGNAM, indexed=6.9, area_group=84)]

    def test_every_row_equals_the_single_forecast(self):
        for flag in ("0", "1"):
            with self.subTest(flag=flag), patch.dict(os.environ, {FLAG: flag}):
                many = inference.forecast_many(LinearModel(), self.ROWS)
                self.assertEqual(many, [inference.forecast(LinearModel(), row) for row in self.ROWS])
        self.assertEqual(inference.forecast_many(LinearModel(), []), [])

    def test_the_served_values_are_unchanged(self):
        row = input_row(GANGNAM)
        growth = LinearModel().predict(pd.DataFrame([row], columns=LinearModel.features, dtype=float))[0]
        for flag, anchors, current in (("0", (7.0, 7.0, 7.0), 7.0), ("1", (7.2, 7.2, 7.0), 7.2)):
            with self.subTest(flag=flag), patch.dict(os.environ, {FLAG: flag}):
                result = inference.forecast(LinearModel(), row)
            self.assertEqual({key: result[key] for key in ("complex_id", "area_group", "representative_area",
                                                           "as_of")},
                             {"complex_id": GANGNAM, "area_group": 60, "representative_area": 59.5,
                              "as_of": "2026-11"})
            self.assertEqual(result["reference_price_manwon"], math.exp(current) * 59.5)
            self.assertEqual(
                [{k: item[k] for k in ("months", "price_manwon", "return_percent")} for item in result["forecasts"]],
                [
                    {"months": months, "price_manwon": math.exp(anchor + rate) * 59.5,
                     "return_percent": 100 * math.expm1(anchor - current + rate)}
                    for months, anchor, rate in zip((3, 6, 12), anchors, growth)])

    @unittest.skipUnless(installed("sklearn"), "scikit-learn is required")
    def test_the_production_model_gives_the_same_rows_in_one_call(self):
        legacy_model(self)
        inputs = pd.read_csv(ROOT / "db/gwangjin/inputs.csv", encoding="utf-8-sig")
        rows = inputs.astype(object).where(inputs.notna(), None).to_dict("records")
        for number, row in enumerate(rows):
            row["representative_area"] = float(row["area_group"])
            row["indexed_log_current"] = row["log_current"] + 0.03 if number % 3 else None
            if number % 5 == 0:
                row["complex_id"] = f"서울특별시 강남구 시험동|{number}|단지"
        model = inference.load_model()
        for flag in ("0", "1"):
            with self.subTest(flag=flag), patch.dict(os.environ, {FLAG: flag}):
                many = inference.forecast_many(model, rows)
                self.assertEqual(len(many), len(rows))
                for row, result in zip(rows, many):
                    self.assert_same_forecast(result, inference.forecast(model, row))

    def assert_same_forecast(self, found, expected):
        """Equal up to the last bit: BLAS may sum a matrix product differently for one row and for many."""
        self.assertEqual({k: v for k, v in found.items() if k != "forecasts"},
                         {k: v for k, v in expected.items() if k != "forecasts"})
        for a, b in zip(found["forecasts"], expected["forecasts"], strict=True):
            self.assertEqual(a["months"], b["months"])
            self.assertTrue(math.isclose(a["price_manwon"], b["price_manwon"], rel_tol=1e-13), (a, b))
            self.assertTrue(math.isclose(a["return_percent"], b["return_percent"], rel_tol=1e-13, abs_tol=1e-12),
                            (a, b))

    @unittest.skipUnless(installed("sklearn"), "scikit-learn is required")
    def test_the_fingerprint_is_the_file_hash_and_cutoff(self):
        from hashlib import sha256

        inference.model_fingerprint.cache_clear()
        found = inference.model_fingerprint()
        self.assertEqual(found["sha256"], sha256(inference.MODEL_PATH.read_bytes()).hexdigest())
        self.assertEqual(found["cutoff"], joblib.load(inference.MODEL_PATH)["cutoff"])
        with patch.object(inference.joblib, "load", side_effect=AssertionError("read twice")):
            self.assertEqual(inference.model_fingerprint(), found)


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


def run_holdout(module, directory, name, *arguments, trades=holdout_trades):
    """Run the evaluation script on the synthetic trades (or on ``trades(code, district, cutoff)``); returns its
    output prefix."""
    directory = Path(directory)
    artifact = directory / "seoul-2025-04.joblib"
    if not artifact.exists():
        joblib.dump({"model": HoldoutModel(), "scope": list(DISTRICTS), "cutoff": "2025-04"}, artifact)
    prefix = directory / name / "holdout"
    with patch.object(module.psycopg, "connect", lambda **kw: NoDatabase()), \
         patch.object(module, "read_trades", lambda db, code, district, cutoff: trades(code, district, cutoff)), \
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

    def test_a_district_month_without_observed_targets_stays_in_the_denominator(self):
        def without_may_to_july(code, district, cutoff):
            frame = holdout_trades(code, district, cutoff)
            if code == "11680":     # Nothing to observe for the 3-month target of the April 2025 origin.
                frame = frame[~frame.period.between(pd.Period("2025-05", freq="M"), pd.Period("2025-07", freq="M"))]
            return frame

        prefix = run_holdout(self.module, self.temp.name, "unobserved", trades=without_may_to_july)
        summary = pd.read_csv(csv_path(prefix, "summary")).set_index(["horizon", "model"])
        for model in ("seoul", "flat", "gwangjin_2025"):
            self.assertEqual(summary.loc[(3, model), ["eligible", "scored"]].tolist(), [300, 298])
            self.assertAlmostEqual(summary.loc[(3, model)].coverage_pct, 100 * 298 / 300)
            self.assertEqual(summary.loc[(6, model), ["eligible", "scored"]].tolist(), [300, 300])
        district = pd.read_csv(csv_path(prefix, "district"), dtype={"district": str})
        found = district[(district.district == "11680") & (district.horizon == 3) & (district.model == "seoul")]
        self.assertEqual(found[["eligible", "scored"]].values.tolist(), [[12, 10]])
        month = pd.read_csv(csv_path(prefix, "month"))
        found = month[(month.month == "2025-04") & (month.horizon == 3) & (month.model == "seoul")]
        self.assertEqual(found[["eligible", "scored"]].values.tolist(), [[50, 48]])
        self.assertTrue(np.isfinite(summary.loc[(3, "seoul")].mae_pp))

    def test_an_uncovered_test_month_stops_with_the_last_covered_month(self):
        with self.assertRaisesRegex(ValueError, r"covered through 202[67]-\d\d; requested through 2027-12"):
            run_holdout(self.module, self.temp.name, "uncovered", "--test-end", "2027-12")
        self.assertFalse((Path(self.temp.name) / "uncovered").exists())


def file_digest_of(path):
    from hashlib import sha256

    return sha256(Path(path).read_bytes()).hexdigest()


def evaluation_files(directory, *, months=tuple(f"2025-{m:02d}" for m in range(4, 10)), change=None):
    """Aggregate CSVs shaped like the evaluation output, matching the published official figures."""
    published = {r["months"]: r for r in json.loads(PUBLISHED.read_text(encoding="utf-8"))["horizons"]}

    def row(horizon, model, eligible=100, scored=75, **keys):
        seoul = model == "seoul"
        return {**keys, "horizon": horizon, "model": model, "eligible": eligible, "scored": scored,
                "mae_pp": published[horizon]["mae_pp"] if seoul else 20.0 + horizon,
                "bias_pp": published[horizon]["bias_pp"] if seoul else -1.5,
                "direction_pct": 61.25, "coverage_pct": 90.0}

    models = ("flat", "gwangjin_2025", "seoul")
    n = len(months)     # Every month holds 100 eligible and 75 scored; the other files add up to the same totals.
    frames = {
        "summary": [row(h, m, 100 * n, 75 * n) for h in (3, 6, 12) for m in models],
        "district": [row(h, m, 4 * n, 3 * n, district=code) for code in DISTRICTS for h in (3, 6, 12) for m in models],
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
    # The published reference as if this model had made it.
    reference = json.loads(PUBLISHED.read_text(encoding="utf-8"))
    reference["model_sha256"] = file_digest_of(model)
    (Path(directory) / "reference.json").write_text(json.dumps(reference), encoding="utf-8")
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
                 ("scored exceeds eligible", alter("summary", "scored", 601)),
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

    def test_the_three_files_must_add_up_to_the_same_counts(self):
        def shift(scope, column, amount, **where):
            def change(frames):
                frame = frames[scope]
                chosen = (frame.model == "seoul") & (frame.horizon == 6)
                for key, value in where.items():
                    chosen &= frame[key] == value
                frame.loc[chosen, column] += amount
            return change

        self.refused("holdout-district.csv: the scored of 6m seoul add up to 450, but holdout-summary.csv says 451",
                     change=shift("summary", "scored", 1))
        self.refused("holdout-district.csv: the eligible of 6m seoul add up to 600, but holdout-summary.csv says 599",
                     change=shift("summary", "eligible", -1))
        self.refused("holdout-district.csv: the eligible of 6m seoul add up to 601",
                     change=shift("district", "eligible", 1, district="11680"))
        self.refused("holdout-month.csv: the scored of 6m seoul add up to 449",
                     change=shift("month", "scored", -1, month="2025-07"))
        self.check()

    def test_an_official_run_must_come_from_the_model_of_the_published_reference(self):
        prefix, model = evaluation_files(self.temp)
        summary, district, month = self.importer.load_results(prefix)
        digest = file_digest_of(model)
        self.importer.check_official(summary, month, self.temp / "reference.json", digest)
        published = json.loads(PUBLISHED.read_text(encoding="utf-8"))["model_sha256"]
        with self.assertRaises(ValueError) as raised:
            self.importer.check_official(summary, month, PUBLISHED, digest)
        self.assertIn(digest, str(raised.exception))
        self.assertIn(published, str(raised.exception))
        # Nothing reaches the database: the model is refused before anything is written.
        with self.assertRaisesRegex(ValueError, "not the model of the published reference"):
            self.importer.run(None, prefix, model, "official", PUBLISHED)
        # A trend run is not tied to the published reference.
        with patch.object(self.importer, "import_run") as store, patch("builtins.print"):
            self.importer.run(None, prefix, model, "trend", PUBLISHED)
        store.assert_called_once()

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
        # count12 like a published row (build_inputs keeps 3 or more): servable() leaves out fewer.
        row.update(complex_id=cid, area_group=group, month=month, log_current=log_current, momentum6=0.1,
                   indexed_log_current=indexed, count12=12.0)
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
class SnapshotTests(DatabaseCase):
    OLD = {"sha256": "a" * 64, "cutoff": "2026-10"}
    NEW = {"sha256": "b" * 64, "cutoff": "2026-11"}

    def setUp(self):
        super().setUp()
        self.home(GANGNAM)
        self.home(GURO, 60, 84)
        self.model_input(GANGNAM, "2026-10", log_current=6.9)
        self.model_input(GURO, "2026-10", indexed=None)

    def rows(self, month):
        cursor = self.db.execute("SELECT * FROM forecast_snapshots WHERE month=%s ORDER BY complex_id, area_group",
                                 (month,))
        names = [column.name for column in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]

    def record(self, fingerprint, flag="1"):
        import forecast_tracking

        with patch.dict(os.environ, {FLAG: flag}), self.connect() as db:
            return forecast_tracking.save_snapshots(db, LinearModel(), fingerprint)

    def test_only_the_current_month_is_written_and_matches_the_api(self):
        self.assertEqual(self.record(self.OLD), 2)
        october = self.rows("2026-10")
        self.assertEqual([r["district"] for r in october], ["11680", "11530"])
        from psycopg.rows import dict_row

        with self.psycopg.connect(self.conninfo, row_factory=dict_row) as db:
            served = db.execute("""SELECT m.*, a.representative_area FROM model_inputs m
                JOIN area_groups a USING (complex_id, area_group) WHERE m.complex_id=%s""", (GANGNAM,)).fetchone()
        with patch.dict(os.environ, {FLAG: "1"}):
            result = inference.forecast(LinearModel(), served)
        row = october[0]
        self.assertEqual((row["complex_id"], row["representative_area"], row["log_current"]), (GANGNAM, 59.5, 6.9))
        for item in result["forecasts"]:
            h = item["months"]
            self.assertAlmostEqual(row[f"served_log_{h}"], math.log(item["price_manwon"] / 59.5), places=12)
            self.assertEqual(row[f"return_{h}"], item["return_percent"])
        self.assertEqual((row["indexed_reference"], row["model_sha256"], row["model_cutoff"]),
                         (True, "a" * 64, "2026-10"))

        # A new input month: it is recorded, and the finished month is left exactly as it was.
        self.model_input(GANGNAM, "2026-11")
        self.model_input(GURO, "2026-11")
        self.model_input(GURO, "2026-11", group=84)
        self.assertEqual(self.record(self.NEW, flag="0"), 3)
        self.assertEqual(self.rows("2026-10"), october)
        november = self.rows("2026-11")
        self.assertEqual({(r["indexed_reference"], r["model_sha256"], r["model_cutoff"]) for r in november},
                         {(False, "b" * 64, "2026-11")})
        self.assertEqual(len(november), 3)

        # A later run in the same month rewrites that month's rows.
        self.db.execute("UPDATE model_inputs SET log_current=7.5 WHERE complex_id=%s AND month='2026-11'",
                        (GANGNAM,))
        self.record(self.NEW, flag="0")
        again = self.rows("2026-11")
        self.assertEqual((len(again), again[0]["log_current"]), (3, 7.5))
        self.assertGreater(again[0]["updated_at"], november[0]["updated_at"])
        self.assertEqual(self.rows("2026-10"), october)

    def test_a_group_that_leaves_the_current_inputs_leaves_the_current_snapshot(self):
        self.model_input(GURO, "2026-10", group=84)
        self.assertEqual(self.record(self.OLD), 3)
        self.db.execute("DELETE FROM model_inputs WHERE complex_id=%s AND area_group=84", (GURO,))
        self.assertEqual(self.record(self.OLD), 2)
        self.assertEqual([(r["complex_id"], r["area_group"]) for r in self.rows("2026-10")],
                         [(GANGNAM, 60), (GURO, 60)])

        # Once a month is finished its rows stay, even when that month's inputs change later.
        self.model_input(GANGNAM, "2026-11")
        self.model_input(GURO, "2026-11")
        self.record(self.NEW)
        self.db.execute("DELETE FROM model_inputs WHERE month='2026-10'")
        self.record(self.NEW)
        self.assertEqual(len(self.rows("2026-10")), 2)

    def test_a_horizon_the_current_model_no_longer_gives_leaves_the_snapshot(self):
        self.model_input(GURO, "2026-10", group=84)
        self.record(self.OLD)
        self.assertEqual(self.value("SELECT count(*) FROM forecast_snapshot_horizons"), 9)
        # An earlier run of this month by a model that also gave a 24-month horizon.
        self.db.execute("""INSERT INTO forecast_snapshot_horizons(month, complex_id, area_group, horizon, served_log,
            return_pct) SELECT month, complex_id, area_group, 24, served_log_12, return_12 FROM forecast_snapshots""")
        self.assertEqual(self.value("SELECT count(*) FROM forecast_snapshot_horizons WHERE horizon=24"), 3)
        self.assertEqual(self.record(self.OLD), 3)
        self.assertEqual(self.db.execute("SELECT DISTINCT horizon FROM forecast_snapshot_horizons ORDER BY 1")
                         .fetchall(), [(3,), (6,), (12,)])
        self.assertEqual(self.value("SELECT count(*) FROM forecast_snapshot_horizons"), 9)

    def test_a_sparse_group_keeps_its_short_horizons_only(self):
        """contract-mid-horizons §3-1: a model that opens sparse rows gives them no mid-group horizon (12 months
        here); the snapshot has no row for it, even one an earlier run of the month saved, and the tier is medium."""
        import forecast_tracking

        self.record(self.OLD)
        self.assertEqual(self.value("SELECT count(*) FROM forecast_snapshot_horizons WHERE complex_id=%s", (GURO,)), 3)
        self.db.execute("UPDATE model_inputs SET count12=2 WHERE complex_id=%s", (GURO,))
        model = LinearModel()
        model.serving_min_count12 = 1
        with patch.dict(os.environ, {FLAG: "1"}), self.connect() as db:
            self.assertEqual(forecast_tracking.save_snapshots(db, model, self.OLD), 2)
        self.assertEqual(self.db.execute("""SELECT complex_id, array_agg(horizon ORDER BY horizon)
            FROM forecast_snapshot_horizons GROUP BY complex_id ORDER BY complex_id""").fetchall(),
                         sorted([(GANGNAM, [3, 6, 12]), (GURO, [3, 6])]))
        tiers = {row["complex_id"]: (row["confidence_tier"], row["served_log_12"]) for row in self.rows("2026-10")}
        self.assertEqual(tiers[GURO], ("medium", None))
        self.assertEqual(tiers[GANGNAM][0], "high")

    def test_each_district_follows_its_own_current_month(self):
        self.model_input(GANGNAM, "2026-11")
        self.record(self.NEW)
        self.assertEqual(self.db.execute("SELECT month, complex_id FROM forecast_snapshots ORDER BY month").fetchall(),
                         [("2026-10", GURO), ("2026-11", GANGNAM)])

    def test_the_daily_step_records_and_labels_its_failure(self):
        import forecast_tracking

        with patch.object(forecast_tracking.psycopg, "connect", self.connect), patch("builtins.print"), \
             patch.object(forecast_tracking, "production_model", return_value=LinearModel()), \
             patch.object(forecast_tracking, "model_fingerprint", return_value=self.NEW):
            self.assertEqual(forecast_tracking.snapshot_forecasts(), [])
            self.assertEqual(forecast_tracking.evaluate_forecast_outcomes(), [])
            self.assertEqual(self.value("SELECT count(*) FROM forecast_snapshots"), 2)
        with patch.object(forecast_tracking.psycopg, "connect", self.connect), patch("builtins.print"), \
             patch.object(forecast_tracking, "production_model", side_effect=OSError("secret path")) :
            self.assertEqual(forecast_tracking.snapshot_forecasts(), ["forecast:snapshot"])


@unittest.skipUnless(DSN and real_psycopg(), "set JIPFIT_TEST_DSN (and install psycopg) to run")
class OutcomeTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        self.home(GURO, 60, 84)
        self.home(GANGNAM)

    def evaluate(self):
        import forecast_tracking

        with self.connect() as db:
            return forecast_tracking.save_outcomes(db)

    def outcomes(self):
        return self.db.execute("""SELECT complex_id, area_group, horizon, predicted_pct, actual_pct
            FROM forecast_outcomes ORDER BY horizon, complex_id, area_group""").fetchall()

    def test_a_result_is_scored_once_when_it_becomes_final(self):
        self.snapshot(GURO, "2026-01")
        self.trade(GURO, date(2026, 2, 3), 1000)
        self.trade(GURO, date(2026, 3, 3), 1200)
        self.trade(GURO, date(2026, 3, 9), 1400)
        self.trade(GURO, date(2026, 4, 30), 1500)
        self.trade(GURO, date(2026, 1, 31), 5000)  # before the 3-month target window
        self.trade(GURO, date(2026, 5, 1), 5000)  # after it
        self.model_input(GURO, "2026-05")
        self.assertEqual(self.evaluate(), 0)
        self.db.execute("UPDATE model_inputs SET month='2026-06'")
        self.assertEqual(self.evaluate(), 1)
        ((cid, group, horizon, predicted, actual),) = self.outcomes()
        self.assertEqual((cid, group, horizon), (GURO, 60, 3))
        self.assertAlmostEqual(predicted, 100 * math.expm1(7.01 - 7.0), places=10)
        # Monthly medians 1000, 1300 and 1500: their median.
        self.assertAlmostEqual(actual, 100 * math.expm1(math.log(1300) - 7.0), places=8)
        stored = self.outcomes()
        self.trade(GURO, date(2026, 4, 2), 9000)
        self.assertEqual(self.evaluate(), 0)
        self.assertEqual(self.outcomes(), stored)

    def test_each_horizon_waits_for_its_own_month(self):
        self.snapshot(GURO, "2025-01")
        self.model_input(GURO, "2025-08")  # 6 months: 2025-01 + 6 + 2 = 2025-09
        self.assertEqual(self.evaluate(), 1)
        self.db.execute("UPDATE model_inputs SET month='2025-09'")
        self.assertEqual(self.evaluate(), 1)
        self.db.execute("UPDATE model_inputs SET month='2026-03'")  # 12 months: 2026-03
        self.assertEqual(self.evaluate(), 1)
        self.assertEqual([row[2] for row in self.outcomes()], [3, 6, 12])

    def test_the_district_month_decides_and_missing_results_are_null(self):
        self.snapshot(GURO, "2026-01", group=84)
        self.snapshot(GANGNAM, "2026-01")
        self.model_input(GURO, "2026-06")
        self.model_input(GANGNAM, "2026-05")
        self.trade(GURO, date(2026, 3, 1), 1000, group=60)  # another area group of the same complex
        self.assertEqual(self.evaluate(), 1)
        self.assertEqual([row[:3] + row[4:] for row in self.outcomes()], [(GURO, 84, 3, None)])

    def test_cancelled_excluded_and_invalid_trades_are_ignored(self):
        self.snapshot(GURO, "2026-01")
        self.snapshot(GURO, "2026-01", group=84)
        self.snapshot(GANGNAM, "2026-01")
        self.trade(GURO, date(2026, 3, 1), 1000)
        self.trade(GURO, date(2026, 3, 2), 9000, cancelled=True)
        self.trade(GURO, date(2026, 4, 20), 9000)
        self.exclude(GURO, date(2026, 4, 1))
        self.trade(GURO, date(2026, 4, 21), 7000, group=84)
        self.trade(GANGNAM, date(2026, 3, 1), 2000)
        self.db.execute("UPDATE complexes SET built=2027 WHERE complex_id=%s", (GANGNAM,))
        self.model_input(GURO, "2026-06")
        self.model_input(GANGNAM, "2026-06")
        self.assertEqual(self.evaluate(), 3)
        actual = {(row[0], row[1]): row[4] for row in self.outcomes()}
        self.assertAlmostEqual(actual[(GURO, 60)], 100 * math.expm1(math.log(1000) - 7.0), places=8)
        self.assertEqual((actual[(GURO, 84)], actual[(GANGNAM, 60)]), (None, None))

    def test_a_failure_carries_its_label(self):
        import forecast_tracking

        with patch.object(forecast_tracking.psycopg, "connect", side_effect=OSError("down")), patch("builtins.print"):
            self.assertEqual(forecast_tracking.evaluate_forecast_outcomes(), ["forecast:outcomes"])

    @unittest.skipUnless(installed("sklearn"), "scikit-learn is required")
    def test_the_realized_prices_equal_the_training_targets(self):
        """actual_log_prices and read_trades + audit_panel must agree on the same stored trades."""
        from evaluate_districts import audit_panel
        import forecast_tracking
        from train_seoul import read_trades

        random = np.random.default_rng(7)
        homes = [complex_id("구로구", number) for number in range(10, 18)]
        months = pd.period_range("2023-06", "2026-09", freq="M")
        for index, cid in enumerate(homes):
            self.home(cid, 60, 84)
            for group in (60, 84):
                for period in months:
                    # Some homes trade rarely, so some target windows are empty.
                    for _ in range(random.integers(0, 4) if index % 3 else int(random.random() < 0.12)):
                        self.trade(cid, date(period.year, period.month, int(random.integers(1, 28))),
                                   float(random.uniform(800, 2200)), group=group,
                                   cancelled=bool(random.random() < 0.15))
            self.trade(cid, date(2024, 1, 5), 1000, group=60)
            for month in range(1, 13):  # Enough history for model inputs at every origin.
                self.trade(cid, date(2025, month, 15), 1000 + month, group=60)
        self.exclude(homes[1], date(2025, 8, 14))
        self.db.execute("UPDATE complexes SET built=2026 WHERE complex_id=%s", (homes[2],))
        asof = pd.Period("2026-11", freq="M")
        with self.connect() as db, patch("builtins.print"):
            trades = read_trades(db, "11530", "구로구", asof)
            origins = pd.period_range("2025-04", "2026-06", freq="M")
            panel = audit_panel(trades, ROOT / "macro_raw.csv", origins)
            compared = missing = 0
            cache = {}
            for row in panel.itertuples():
                for horizon in (3, 6, 12):
                    end = pd.Period(row.month, freq="M") + horizon
                    if end + 2 > asof:
                        continue
                    if end not in cache:
                        cache[end] = forecast_tracking.actual_log_prices(db, homes, end)
                    expected = getattr(row, f"y{horizon}") + row.log_current
                    found = cache[end].get((row.complex_id, row.area_group))
                    if math.isnan(expected):
                        self.assertIsNone(found, (row.complex_id, row.area_group, str(end)))
                        missing += 1
                    else:
                        self.assertIsNotNone(found, (row.complex_id, row.area_group, str(end)))
                        self.assertAlmostEqual(found, expected, places=12)
                        compared += 1
        self.assertGreater(compared, 150)
        self.assertGreater(missing, 5)

    def test_deleting_a_complex_keeps_its_forecast_records(self):
        import delete_complexes as dc

        self.snapshot(GURO, "2026-01")
        self.db.execute("""INSERT INTO forecast_outcomes(month,complex_id,area_group,horizon,district,model_sha256,
            predicted_pct,actual_pct) VALUES ('2026-01',%s,60,3,'11530',%s,1,2)""", (GURO, "a" * 64))
        with TemporaryDirectory() as temp, patch("builtins.print"):
            dc.delete(self.db, {GURO: "빌라"}, Path(temp) / "archive.json", date(2026, 11, 28))
        self.assertEqual(self.value("SELECT count(*) FROM complexes WHERE complex_id=%s", (GURO,)), 0)
        self.assertEqual((self.value("SELECT count(*) FROM forecast_snapshots"),
                          self.value("SELECT count(*) FROM forecast_outcomes")), (1, 1))


@unittest.skipUnless(DSN and real_psycopg(), "set JIPFIT_TEST_DSN (and install psycopg) to run")
class ImportAndReportTests(DatabaseCase):
    CURRENT = {"sha256": "b" * 64, "cutoff": "2026-11", "indexed_reference": True}

    def run_import(self, role, **kwargs):
        import import_backtest

        with TemporaryDirectory() as temp, patch("builtins.print"):
            prefix, model = evaluation_files(temp, **kwargs)
            return import_backtest.run(self.db, prefix, model, role, Path(temp) / "reference.json")

    def report(self):
        from psycopg.rows import dict_row

        from performance_report import load_performance

        with self.psycopg.connect(self.conninfo, row_factory=dict_row) as db:
            return load_performance(db, self.CURRENT)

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
            arguments = ["--prefix", str(prefix), "--model", str(model), "--role", "official",
                         "--reference", str(Path(temp) / "reference.json")]
            with self.assertRaises(SystemExit) as raised, patch("sys.stderr", new_callable=StringIO) as error:
                import_backtest.main(arguments[:-1] + [str(Path(temp) / "missing.json")])
            self.assertEqual(raised.exception.code, 1)
            self.assertIn("Published reference not found", error.getvalue())
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(import_backtest.main(arguments), 0)
        self.assertIn("Imported official: 192 rows", output.getvalue())
        mae_3m = json.loads(PUBLISHED.read_text(encoding="utf-8"))["horizons"][0]["mae_pp"]
        self.assertIn(f" 3m seoul MAE {mae_3m:.3f}%p", output.getvalue())

    def test_empty_tables_give_an_empty_report(self):
        self.assertEqual(self.report(), {
            "backtest": {"official": None, "trend": None},
            "live": {"first_month": None, "latest_month": None, "snapshot_rows": 0, "by_horizon": [],
                     "next_result": {}},
            "current_model": self.CURRENT})

    def test_live_overdue_without_final_evaluation_stays_pending(self):
        self.home(GURO)
        self.model_input(GURO, "2026-07")
        self.snapshot(GURO, "2026-01")
        self.db.execute("""INSERT INTO forecast_snapshot_horizons
            VALUES ('2026-01',%s,60,3,7,0,0,5)""", (GURO,))
        waiting = self.report()["live"]["by_horizon"][0]
        self.assertEqual((waiting["price_status"], waiting["price_missing_n"]), ("pending", 0))
        self.db.execute("""INSERT INTO forecast_outcomes
            VALUES ('2026-01',%s,60,3,'11530',%s,0,1,'2026-05-31 23:59:59+09')""", (GURO, "a" * 64))
        early = self.report()["live"]["by_horizon"][0]
        self.assertEqual(early, waiting)
        self.db.execute("""UPDATE forecast_outcomes SET actual_pct=NULL,
                           evaluated_at='2026-06-01 00:00:00+09'""")
        final = self.report()["live"]["by_horizon"][0]
        self.assertEqual((final["price_status"], final["price_missing_n"]), ("insufficient", 1))

    def test_live_maturity_intervals_and_model_identity(self):
        self.home(GURO)
        self.model_input(GURO, "2026-05")
        for group, low, high, actual in ((60, 0, 5, 0), (61, 0, 5, 5), (62, 0, 5, 8),
                                         (63, 4, 1, 2), (64, None, 5, 1), (65, 0, 5, None),
                                         (66, 0, 5, -100), (67, 0, 5, float("nan")), (68, 0, 5, 1)):
            self.snapshot(GURO, "2026-01", group=group)
            self.db.execute("""INSERT INTO forecast_snapshot_horizons
                VALUES ('2026-01',%s,%s,3,7,0,%s,%s)""", (GURO, group, low, high))
            sha = ("b" if group == 68 else "a") * 64
            self.db.execute("""INSERT INTO forecast_outcomes
                VALUES ('2026-01',%s,%s,3,'11530',%s,0,%s,'2026-06-15')""", (GURO, group, sha, actual))
        rows = self.report()["live"]["by_horizon"]
        self.assertEqual((rows[0]["price_status"], rows[0]["price_immature_n"]), ("pending", 9))
        self.db.execute("UPDATE model_inputs SET month='2026-06'")
        first, second = self.report()["live"]["by_horizon"][:2]
        self.assertEqual((first["price_n"], first["interval80_n"], first["price_invalid_n"]), (5, 3, 2))
        self.assertAlmostEqual(first["interval80_coverage_pct"], 200 / 3)
        self.assertEqual((second["price_n"], second["interval80_n"]), (1, 0))

    def test_the_report_aggregates_backtest_and_live_results(self):
        self.run_import("official")
        self.run_import("trend", months=("2025-04", "2025-05"))
        self.home(GURO, 60, 84)
        self.home(GANGNAM)
        old, new = "a" * 64, "b" * 64
        self.snapshot(GURO, "2026-12", sha=old)
        self.snapshot(GURO, "2026-12", group=84, sha=old)
        self.snapshot(GANGNAM, "2026-12", sha=old)
        self.snapshot(GANGNAM, "2027-01", sha=new)
        waiting = self.report()["live"]
        self.assertEqual((waiting["first_month"], waiting["latest_month"], waiting["snapshot_rows"]),
                         ("2026-12", "2027-01", 4))
        self.assertEqual(waiting["next_result"], {"3": "2027-05", "6": "2027-08", "12": "2028-02"})
        self.assertEqual([(r["horizon"], r["model_sha256"], r["months"], r["eligible"], r["scored"], r["mae_pp"],
                           r["coverage_pct"]) for r in waiting["by_horizon"]],
                         [(h, sha, 0, 0, 0, None, None) for h in (3, 6, 12) for sha in (old, new)])

        for cid, group, predicted, actual in ((GURO, 60, 2.0, 5.0), (GURO, 84, 1.0, -3.0), (GANGNAM, 60, 4.0, None)):
            self.db.execute("""INSERT INTO forecast_outcomes(month,complex_id,area_group,horizon,district,
                model_sha256,predicted_pct,actual_pct,evaluated_at)
                VALUES ('2026-12',%s,%s,3,'11530',%s,%s,%s,'2027-05-15')""",
                            (cid, group, old, predicted, actual))
        report = self.report()
        live = report["live"]
        self.assertEqual(live["next_result"], {"6": "2027-08", "12": "2028-02"})
        row = next(r for r in live["by_horizon"] if r["horizon"] == 3 and r["model_sha256"] == old)
        self.assertEqual({k: v for k, v in row.items() if not k.startswith(("price_", "interval80_"))},
                              {"horizon": 3, "model_sha256": old, "months": 1, "eligible": 3, "scored": 2,
                               "mae_pp": 3.5, "bias_pp": 0.5, "direction_pct": 50.0,
                               "coverage_pct": 200 / 3, "flat_mae_pp": 4.0})
        self.assertEqual((row["price_status"], row["price_n"], row["price_missing_n"]), ("ok", 2, 1))
        for key in ("price_mape_pct", "price_medape_pct"):
            self.assertAlmostEqual(row[key], (300 / 105 + 400 / 97) / 2)
        empty = next(r for r in live["by_horizon"] if r["horizon"] == 3 and r["model_sha256"] == new)
        self.assertEqual((empty["eligible"], empty["mae_pp"]), (0, None))

        official, trend = report["backtest"]["official"], report["backtest"]["trend"]
        self.assertEqual([(r["horizon"], r["model"]) for r in official["by_horizon"]],
                         [(h, m) for h in (3, 6, 12) for m in ("seoul", "flat")])
        self.assertEqual(set(official["by_horizon"][0]), {"horizon", "model", "eligible", "scored", "mae_pp",
                                                          "bias_pp", "direction_pct", "coverage_pct",
                                                          "price_mape_pct", "price_medape_pct", "price_n",
                                                          "price_status", "interval80_n", "interval80_coverage_pct"})
        self.assertEqual(official["by_horizon"][0]["price_status"], "insufficient")
        self.assertEqual(len(official["by_district"]), 150)
        first = official["by_district"][0]
        self.assertEqual((first["district"], first["name"], first["horizon"], first["model"]),
                         ("11110", "종로구", 3, "seoul"))
        self.assertNotIn("by_month", official)
        self.assertEqual([(r["month"], r["horizon"], r["model"]) for r in trend["by_month"][:3]],
                         [("2025-04", 3, "seoul"), ("2025-04", 3, "flat"), ("2025-04", 6, "seoul")])
        self.assertEqual((trend["test_end"], official["test_end"], official["as_of"]),
                         ("2025-05", "2025-09", "2026-11"))
        # Aggregates only: nothing in the body names a complex.
        body = json.dumps(report, default=str, ensure_ascii=False)
        for secret in (GURO, GANGNAM, "complex", "시험동"):
            self.assertNotIn(secret, body)

    @unittest.skipUnless(installed("fastapi", "sklearn"), "FastAPI and scikit-learn are required")
    def test_the_route_serves_the_report(self):
        from fastapi.encoders import jsonable_encoder
        from psycopg.rows import dict_row

        import main

        main.clear_list_cache()
        self.addCleanup(main.clear_list_cache)
        connect = self.psycopg.connect
        with patch.object(main, "connect", lambda: connect(self.conninfo, row_factory=dict_row)), \
             patch.dict(os.environ, {FLAG: "1"}):
            body = jsonable_encoder(main.performance())
        self.assertEqual(set(body), {"backtest", "live", "current_model"})
        self.assertEqual(body["current_model"], {**inference.model_fingerprint(), "indexed_reference": True})
        route = next(r for r in main.app.routes if getattr(r, "path", None) == "/api/performance")
        self.assertEqual(route.methods, {"GET"})


class PackagingTests(unittest.TestCase):
    def test_the_image_holds_the_new_files(self):
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        copied = " ".join(line for line in dockerfile.splitlines() if line.startswith("COPY "))
        for name in ("forecast_tracking.py", "import_backtest.py", "performance_report.py",
                     "db/forecast_performance.sql", "db/long_horizon.sql", "evaluate_seoul_holdout.py", "train_seoul.py"):
            self.assertIn(name, copied.split())

    def test_the_api_and_the_updater_prepare_the_tables(self):
        for module in ("main.py", "refresh.py"):
            self.assertIn("db/forecast_performance.sql", (ROOT / module).read_text(encoding="utf-8"), module)
            self.assertIn("db/long_horizon.sql", (ROOT / module).read_text(encoding="utf-8"), module)
        sql = (ROOT / "db/forecast_performance.sql").read_text(encoding="utf-8")
        tables = ("forecast_backtest_runs", "forecast_backtest_metrics", "forecast_snapshots",
                  "forecast_snapshot_horizons", "forecast_outcomes")
        for table in tables:
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {table} (", sql)
        # No reference to a table another file creates.
        import re
        self.assertEqual(set(re.findall(r"REFERENCES (\w+)", sql)), {"forecast_backtest_runs", "forecast_snapshots"})

    def test_the_api_and_the_updater_share_the_reference_flag(self):
        compose = (ROOT.parent / "compose.yaml").read_text(encoding="utf-8")
        api = compose.split("\n  api:")[1].split("\n  web:")[0]
        updater = compose.split("\n  updater:")[1]
        line = f"{FLAG}: ${{{FLAG}:-0}}"
        self.assertIn(line, api)
        self.assertIn(line, updater)


if __name__ == "__main__":
    unittest.main()
