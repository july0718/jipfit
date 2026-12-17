"""Promotion and rollback: every refusal leaves the files untouched, the swap is atomic, rollback restores.

Also checks that the image ships what the service imports.
"""
from contextlib import redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import joblib
import numpy as np

from districts import DISTRICTS
import feature_registry
import model_contract
from model_lab.folds import FOLDS
from test_forecast_performance import DSN, DatabaseCase, installed, real_psycopg

ROOT = Path(__file__).resolve().parent
AVAILABLE = installed("sklearn", "pyarrow") and real_psycopg()


class Constant:
    """Module level, so joblib can store it."""
    input_kind = "tabular"

    def __init__(self, features=("log_current",), growth=0.01):
        self.features, self.growth = list(features), growth

    def predict(self, table, months=(3, 6, 12), sequence=None):
        return np.full((len(table), 3), self.growth)


def artifact(cutoff, model=None, **changes):
    model = model or Constant()
    return {"format": 2, "model": model, "model_version": f"new@{cutoff}-20261201", "recipe": "new",
            "spec": {"depth": 3}, "features": model.features, "input_kind": "tabular", "sequence": None,
            "scope": list(DISTRICTS), "cutoff": cutoff, "panel": {"asof": "2026-11", "sha256": "0" * 64},
            "requires": {"numpy": model_contract.installed_version("numpy")},
            "training": {"rows": 1, "tasks": {}}, **changes}


class Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class ServiceDatabase:
    def __init__(self, month="2026-11", behind=None, extra_column=True, counts=(10, 10)):
        self.months = {name: month for name in DISTRICTS.values()} | (behind or {})
        self.extra_column, self.counts = extra_column, counts

    def execute(self, query, params=None):
        if "district_input_months" in query:
            return Result(list(self.months.items()))
        if "information_schema" in query:
            return Result([(1,)] if self.extra_column else [])
        return Result([self.counts])


@unittest.skipUnless(AVAILABLE, "scikit-learn, pyarrow and psycopg are required")
class PromotionTests(unittest.TestCase):
    def setUp(self):
        from model_lab import promote_model

        self.module = promote_model
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.root = self.temp / "backend"
        self.root.mkdir()
        (self.root / "joint_model.joblib").write_bytes(b"the production model")
        self.old_sha = self.sha(self.root / "joint_model.joblib")
        current = {"model_version": "joint_curve_allhistory@2026-11",
                   "sha256": self.old_sha, "cutoff": "2026-11",
                   "promoted_at": None, "report": None}
        self.write_json(self.root / "model_manifest.json", {"current": current, "history": []})
        self.service = self.save("service", artifact("2026-11"))
        self.folds = self.save_folds("folds")
        self.report = self.save_report()
        self.golden = self.temp / "golden.json"
        row = {"complex_id": "서울특별시 광진구 구의동|1|가", "area_group": 60, "month": "2026-11",
               "representative_area": 59.5, "log_current": 7.0}
        self.write_json(self.golden, {"indexed_reference": False, "artifact": {"sha256": "0" * 64}, "cases": [
            {"kind": "normal", "input": row}, {"kind": "unpredictable"}]})

    def sha(self, path):
        from model_lab.panel import file_sha256

        return file_sha256(path)

    def write_json(self, path, value):
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def save(self, name, content):
        path = self.temp / f"{name}.joblib"
        joblib.dump(content, path)
        return path

    def save_folds(self, name, features=None, **changes):
        """One candidate artifact per fold, in its own directory."""
        directory = self.temp / name
        directory.mkdir()
        for fold in FOLDS:
            model = Constant(features) if features else Constant()
            joblib.dump(artifact(fold.cutoff, model, **changes), directory / f"new-{fold.cutoff}.joblib")
        return directory

    def save_report(self, name="report.json", directory=None, folds=FOLDS, passed=True, blockers=(), extra=None,
                    **candidate_shas):
        """``blockers=None`` leaves the key out, as a report made before the blocker check has it."""
        directory = directory or self.folds
        candidate = {fold.name: {"sha256": candidate_shas.get(fold.name)
                                 or self.sha(directory / f"new-{fold.cutoff}.joblib")} for fold in FOLDS}
        path = self.root / name
        report = {"folds": [fold.name for fold in folds], "candidate": candidate, "panel": {"sha256": "1" * 64},
                  "verdict": {"passed": passed} if len(folds) == len(FOLDS) else None}
        if blockers is not None:
            report["blockers"] = list(blockers)
        self.write_json(path, {**report, **(extra or {})})
        return path

    def archive_file(self, version, sha):
        """model_archive/<version>-<first 12 of the SHA>.joblib"""
        return self.root / f"model_archive/{version}-{sha[:12]}.joblib"

    def files(self):
        return {path.relative_to(self.root).as_posix(): path.read_bytes()
                for path in self.root.rglob("*") if path.is_file()}

    def promote(self, db=None, service=None, folds=None, report=None):
        return self.module.promote(db or ServiceDatabase(), service or self.service, folds or self.folds,
                                   report or self.report, root=self.root, golden_path=self.golden)

    def refused(self, pattern, **kwargs):
        before = self.files()
        with self.assertRaisesRegex(ValueError, pattern):
            self.promote(**kwargs)
        self.assertEqual(self.files(), before)

    def manifest(self):
        return json.loads((self.root / "model_manifest.json").read_text(encoding="utf-8"))

    def test_promotion_archives_replaces_and_records(self):
        before = self.files()
        entry = self.promote()
        self.assertEqual((self.root / "joint_model.joblib").read_bytes(), self.service.read_bytes())
        archived = self.archive_file("joint_curve_allhistory@2026-11", self.old_sha)
        self.assertEqual(archived.read_bytes(), b"the production model")
        manifest = self.manifest()
        self.assertEqual(manifest["current"], entry)
        self.assertEqual((entry["model_version"], entry["sha256"], entry["cutoff"], entry["report"]),
                         ("new@2026-11-20261201", self.sha(self.service), "2026-11", "report.json"))
        self.assertEqual(entry["panel"], {"report": "1" * 64, "service": "0" * 64})
        self.assertEqual(manifest["history"], [{**json.loads(before["model_manifest.json"])["current"],
                                                "archive": archived.name}])
        self.assertEqual([p for p in self.files() if p.endswith(".tmp")], [])
        self.refused("already the production model")

    def explain_baseline(self, sha=None, features=None, name="explain-baseline.json"):
        import explain

        service = joblib.load(self.service)
        names = features or service["features"]
        path = self.temp / name
        self.write_json(path, explain.baseline_document(sha or self.sha(self.service), "new", "2026-11",
                                                        {name: 1.0 for name in names}, {}))
        return path

    def test_the_explanation_baseline_is_installed_only_for_the_promoted_file(self):
        for path, pattern in ((self.explain_baseline(sha="e" * 64, name="other.json"), "another model file"),
                              (self.explain_baseline(features=["x"], name="few.json"), "features"),
                              (self.temp / "absent.json", "missing")):
            before = self.files()
            with self.subTest(pattern=pattern), self.assertRaisesRegex(ValueError, pattern):
                self.module.promote(ServiceDatabase(), self.service, self.folds, self.report, root=self.root,
                                    golden_path=self.golden, explain_baseline=path)
            self.assertEqual(self.files(), before)
        good = self.explain_baseline()
        self.module.promote(ServiceDatabase(), self.service, self.folds, self.report, root=self.root,
                            golden_path=self.golden, explain_baseline=good)
        self.assertEqual((self.root / "model_explain_baseline.json").read_bytes(), good.read_bytes())
        self.assertEqual([p for p in self.files() if p.endswith(".tmp")], [])

    def test_rollback_restores_the_earlier_model_and_manifest(self):
        before = self.files()
        with self.assertRaisesRegex(ValueError, "no earlier model"):
            self.module.rollback(self.root)
        self.promote()
        self.module.rollback(self.root)
        self.assertEqual((self.root / "joint_model.joblib").read_bytes(), before["joint_model.joblib"])
        restored = json.loads(before["model_manifest.json"])
        restored["current"]["archive"] = self.archive_file("joint_curve_allhistory@2026-11", self.old_sha).name
        self.assertEqual(self.manifest(), restored)         # The earlier entry, now naming its archived copy.
        kept = self.archive_file("new@2026-11-20261201", self.sha(self.service))
        self.assertEqual(kept.read_bytes(), self.service.read_bytes())
        # The same pair can be promoted again.
        self.promote()
        self.assertEqual(self.manifest()["current"]["sha256"], self.sha(self.service))

    def test_rollback_needs_the_archived_file_unchanged(self):
        self.promote()
        archived = self.archive_file("joint_curve_allhistory@2026-11", self.old_sha)
        archived.write_bytes(b"something else")
        before = self.files()
        with self.assertRaisesRegex(ValueError, "missing or differs"):
            self.module.rollback(self.root)
        self.assertEqual(self.files(), before)

    def test_a_failed_manifest_write_restores_the_model(self):
        real = os.replace

        def failing(source, target):
            if Path(target).name == "model_manifest.json":
                raise OSError("disk full")
            real(source, target)

        before = self.files()
        with patch.object(self.module.os, "replace", failing), self.assertRaisesRegex(OSError, "disk full"):
            self.promote()
        found = self.files()
        found.pop(self.archive_file("joint_curve_allhistory@2026-11", self.old_sha)
                  .relative_to(self.root).as_posix())    # A copy only; harmless to keep.
        self.assertEqual(found, before)

    def test_the_two_artifacts_must_be_the_same_model(self):
        changes = {"recipe": {"recipe": "other"}, "spec": {"spec": {"depth": 4}},
                   "features": {"model": Constant(["count12"]), "features": ["count12"]}}
        for name, change in changes.items():
            with self.subTest(name=name):
                model = change.pop("model", None)
                self.refused(f"differ in: {name}",
                             service=self.save("other", artifact("2026-11", model, **change)))
        old = self.save("old", {"model": Constant(), "scope": list(DISTRICTS), "cutoff": "2026-11"})
        self.refused("not format 2", service=old)

    def test_the_evidence_must_be_a_pass_of_every_fold_for_those_files(self):
        self.refused("does not judge every fold", report=self.save_report("a.json", folds=FOLDS[:4]))
        self.refused("not a pass", report=self.save_report("b.json", passed=False))
        self.refused("judged another file than the F2023 artifact",
                     report=self.save_report("c.json", F2023="1" * 64))
        wrong = self.save_folds("wrong-cutoff")
        joblib.dump(artifact("2022-03"), wrong / "new-2022-04.joblib")
        self.refused("F2022 artifact cutoff must be 2022-04", folds=wrong,
                     report=self.save_report("d.json", directory=wrong))
        missing = self.save_folds("missing")
        report = self.save_report("e.json", directory=missing)
        (missing / "new-2021-04.joblib").unlink()
        self.refused("exactly one \\*-2021-04.joblib", folds=missing, report=report)

    def test_a_comparison_panel_is_never_promoted(self):
        panel = {"asof": "2026-11", "sha256": "0" * 64, "training_exclusions": False}
        self.refused("without the training exclusions",
                     service=self.save("excluded", artifact("2026-11", panel=panel)))
        folds = self.save_folds("excluded-folds")
        joblib.dump(artifact("2023-04", panel=panel), folds / "new-2023-04.joblib")
        self.refused("without the training exclusions", folds=folds,
                     report=self.save_report("x.json", directory=folds))

    def test_the_service_artifact_must_fit_the_service(self):
        self.refused("not the service month of 25", db=ServiceDatabase(month="2026-12"))
        self.refused("not the service month of 1 district.*강남구 2026-10",
                     db=ServiceDatabase(behind={"강남구": "2026-10"}))
        narrow = self.save("narrow", artifact("2026-11", scope=["11215"]))
        self.refused("25 Seoul districts", service=narrow)
        versions = self.save("versions", artifact("2026-11", requires={"numpy": "0.0.1"}))
        self.refused("numpy needs 0.0.1", service=versions)
        (self.root / "joint_model.joblib").write_bytes(b"swapped by hand")
        self.refused("does not describe joint_model.joblib")

    def test_the_archive_is_never_overwritten(self):
        (self.root / "model_archive").mkdir()
        self.archive_file("joint_curve_allhistory@2026-11", self.old_sha).write_bytes(b"another")
        self.refused("already archived with other content")
        # The candidate's own archive name must be free as well, before it replaces the production model.
        self.archive_file("joint_curve_allhistory@2026-11", self.old_sha).unlink()
        self.archive_file("new@2026-11-20261201", self.sha(self.service)).write_bytes(b"another")
        self.refused("already archived with other content")

    def test_the_golden_case_must_answer(self):
        silent = Constant(growth=float("nan"))
        self.refused("non-finite", service=self.save("nan", artifact("2026-11", silent)))
        self.golden.unlink()
        self.refused("No golden cases")

    def test_extra_features_must_be_served_first(self):
        features = ("log_current", "households")
        service = self.save("extra", artifact("2026-11", Constant(features)))
        folds = self.save_folds("extra-folds", features)
        report = self.save_report("extra.json", directory=folds)
        golden = json.loads(self.golden.read_text(encoding="utf-8"))
        golden["cases"][0]["input"]["extra"] = {"households": 10.0}
        self.write_json(self.golden, golden)
        arguments = dict(service=service, folds=folds, report=report)
        self.refused("공급자 먼저 운영 반영: no provider", **arguments)

        def provider(missing):
            definition = feature_registry.FeatureDef("households", "호", "세대수", kind="extra", missing=missing)
            return lambda: [SimpleNamespace(__name__="stub", FEATURES=[definition], compute=None)]

        import inference

        for missing, db, pattern in (
                ("nan", ServiceDatabase(extra_column=False), "no extra column"),
                ("nan", ServiceDatabase(counts=(10, 0)), "values in 0 of 10"),
                ("reject_row", ServiceDatabase(counts=(10, 9)), "values in 9 of 10")):
            with self.subTest(pattern=pattern), patch.object(self.module, "load_providers", provider(missing)):
                self.refused(pattern, db=db, **arguments)
        definitions = {"households": provider("nan")()[0].FEATURES[0]}
        with patch.object(self.module, "load_providers", provider("nan")), \
             patch.object(inference, "provider_definitions", lambda: definitions):
            self.assertEqual(self.promote(db=ServiceDatabase(counts=(10, 3)), **arguments)["cutoff"], "2026-11")

    def test_a_report_with_blockers_or_without_the_blocker_list_is_never_promoted(self):
        old = self.save_report("old.json", blockers=None)
        self.refused("승격 차단 검사가 생기기 전 형식", report=old)
        blocked = self.save_report("blocked.json", blockers=["기준선 MAE가 패널 기록과 다름", "다른 패널로 학습한 산출물"])
        self.refused("승격 차단: 기준선 MAE가 패널 기록과 다름; 다른 패널로 학습한 산출물", report=blocked)
        entry = self.promote()
        self.assertEqual(entry["panel"], {"report": "1" * 64, "service": "0" * 64})

    def test_two_candidates_of_one_version_are_archived_apart_and_either_can_be_rolled_back_to(self):
        first = self.save("first", artifact("2026-11"))
        second = self.save("second", artifact("2026-11", Constant(growth=0.02)))
        self.assertEqual(model_contract.model_version(joblib.load(first)),
                         model_contract.model_version(joblib.load(second)))
        self.assertNotEqual(self.sha(first), self.sha(second))
        self.promote(service=first)
        self.promote(service=second)
        self.module.rollback(self.root)
        self.assertEqual((self.root / "joint_model.joblib").read_bytes(), first.read_bytes())
        self.assertEqual(self.manifest()["current"]["sha256"], self.sha(first))
        self.module.rollback(self.root)
        self.assertEqual((self.root / "joint_model.joblib").read_bytes(), b"the production model")
        self.assertEqual(sorted(path.name for path in (self.root / "model_archive").iterdir()),
                         sorted([self.archive_file("joint_curve_allhistory@2026-11", self.old_sha).name,
                                 self.archive_file("new@2026-11-20261201", self.sha(first)).name,
                                 self.archive_file("new@2026-11-20261201", self.sha(second)).name]))

    def test_a_rollback_still_finds_an_archive_with_the_old_name(self):
        self.promote()
        new_name = self.archive_file("joint_curve_allhistory@2026-11", self.old_sha)
        new_name.rename(new_name.with_name("joint_curve_allhistory@2026-11.joblib"))
        self.module.rollback(self.root)
        self.assertEqual((self.root / "joint_model.joblib").read_bytes(), b"the production model")

    def test_a_service_that_opens_sparse_rows_needs_a_passed_sparse_verdict(self):
        sparse = {"eligibility": {"min_count12": 1}}
        service = self.save("sparse", artifact("2026-11", **sparse))
        folds = self.save_folds("sparse-folds", **sparse)
        arguments = dict(service=service, folds=folds)
        message = "희소 판정 합격이 필요"
        self.refused(message, report=self.save_report("none.json", directory=folds), **arguments)
        for name, verdict in (("no.json", {"passed": False}), ("truthy.json", {"passed": 1}), ("empty.json", {})):
            with self.subTest(name=name):
                self.refused(message, report=self.save_report(name, directory=folds, extra={"sparse_verdict": verdict}),
                             **arguments)
        passed = self.save_report("yes.json", directory=folds, extra={"sparse_verdict": {"passed": True}})
        self.assertEqual(self.promote(report=passed, **arguments)["cutoff"], "2026-11")

    def test_the_default_eligibility_needs_no_sparse_verdict_and_the_artifacts_must_agree(self):
        for name, eligibility in (("three", {"min_count12": 3}), ("none", None)):
            with self.subTest(name=name):
                changes = {} if eligibility is None else {"eligibility": eligibility}
                service = self.save(f"service-{name}", artifact("2026-11", Constant(growth=0.03 + len(name) / 100),
                                                                **changes))
                folds = self.save_folds(f"folds-{name}", **changes)
                self.assertEqual(self.promote(service=service, folds=folds,
                                              report=self.save_report(f"{name}.json", directory=folds))["cutoff"],
                                 "2026-11")
                self.module.rollback(self.root)
        sparse = {"eligibility": {"min_count12": 1}}
        report = {"sparse_verdict": {"passed": True}}
        self.refused("F2021 artifacts differ in: eligibility",
                     service=self.save("open", artifact("2026-11", **sparse)),
                     report=self.save_report("plain.json", extra=report))
        folds = self.save_folds("open-folds", **sparse)
        self.refused("F2021 artifacts differ in: eligibility", folds=folds,
                     report=self.save_report("open.json", directory=folds, extra=report))

    def test_a_served_direct_12_months_needs_a_passed_mid12_verdict(self):
        """contract-mid-horizons §4: the 12-month source is recorded in the artifact and tied to the report."""
        direct = {"horizon_sources": {"3": "curve", "6": "curve", "12": "direct"}}
        service = self.save("direct", artifact("2026-11", **direct))
        folds = self.save_folds("direct-folds", **direct)
        arguments = dict(service=service, folds=folds)
        message = "mid12_verdict 합격이 필요"
        self.refused(message, report=self.save_report("none.json", directory=folds), **arguments)
        for name, verdict in (("no.json", {"passed": False, "served": "direct"}),
                              ("truthy.json", {"passed": 1, "served": "direct"})):
            with self.subTest(name=name):
                self.refused(message, report=self.save_report(name, directory=folds, extra={"mid12_verdict": verdict}),
                             **arguments)
        self.refused("12개월 판정은 curve 기준", report=self.save_report(
            "other.json", directory=folds, extra={"mid12_verdict": {"passed": True, "served": "curve"}}), **arguments)
        passed = self.save_report("yes.json", directory=folds,
                                  extra={"mid12_verdict": {"passed": True, "served": "direct"}})
        self.assertEqual(self.promote(report=passed, **arguments)["cutoff"], "2026-11")

    def test_a_curve_12_months_reports_its_mid12_verdict_only_and_the_sources_must_agree(self):
        failed = self.save_report("failed.json", extra={"mid12_verdict": {"passed": False, "served": "curve"}})
        self.assertEqual(self.promote(report=failed)["cutoff"], "2026-11")
        self.module.rollback(self.root)
        direct = {"horizon_sources": {"3": "curve", "6": "curve", "12": "direct"}}
        self.refused("F2021 artifacts differ in: horizon_sources",
                     service=self.save("direct-only", artifact("2026-11", **direct)),
                     report=self.save_report("plain.json", extra={"mid12_verdict": {"passed": True,
                                                                                    "served": "direct"}}))

    def test_the_command_needs_one_complete_action(self):
        for argv in ([], ["--service", "a"], ["--rollback", "--report", "r"]):
            with self.subTest(argv=argv), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                self.module.main(argv)


@unittest.skipUnless(DSN and AVAILABLE, "JIPFIT_TEST_DSN, scikit-learn, pyarrow and psycopg are required")
class StoredExtraTests(DatabaseCase):
    def test_the_stored_values_are_counted(self):
        from model_lab import promote_model

        definition = feature_registry.FeatureDef("households", "호", "세대수", kind="extra",
                                                 missing="reject_row")
        provider = SimpleNamespace(__name__="stub", FEATURES=[definition], compute=None)
        for number in (1, 2):
            cid = f"서울특별시 광진구 구의동|{number}|단지"
            self.home(cid)
            self.model_input(cid, "2026-11")
        self.db.execute("ALTER TABLE model_inputs DROP COLUMN extra")
        with patch.object(promote_model, "load_providers", lambda: [provider]), self.connect() as db:
            with self.assertRaisesRegex(ValueError, "no extra column"):
                promote_model.check_operational_features(db, ["households"], "2026-11")
            self.db.execute("ALTER TABLE model_inputs ADD COLUMN extra jsonb")
            with self.assertRaisesRegex(ValueError, "values in 0 of 2"):
                promote_model.check_operational_features(db, ["households"], "2026-11")
            self.db.execute("""UPDATE model_inputs SET extra='{"households": 5}'
                WHERE complex_id LIKE '%%|1|%%'""", ())
            with self.assertRaisesRegex(ValueError, "values in 1 of 2"):
                promote_model.check_operational_features(db, ["households"], "2026-11")
            self.db.execute("""UPDATE model_inputs SET extra='{"households": 5}'""")
            promote_model.check_operational_features(db, ["households"], "2026-11")
            with self.assertRaisesRegex(ValueError, "service month"):
                promote_model.check_service_month(db, "2026-11")    # Only Gwangjin has inputs here.


class ShippedFilesTests(unittest.TestCase):
    def test_the_manifest_describes_the_production_model(self):
        from hashlib import sha256

        manifest = json.loads((ROOT / "model_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["current"]["sha256"],
                         sha256((ROOT / "joint_model.joblib").read_bytes()).hexdigest())

    def test_the_image_ships_every_module_the_service_imports(self):
        text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        copied = [source for line in text.splitlines() if line.startswith("COPY ")
                  for source in line.split()[1:-1]]
        for needed in ("models/*.py", "models/*.json", "feature_providers/*.py", "model_lab/",
                       "model_manifest.json"):
            self.assertIn(needed, copied)
        modules = {Path(source).stem for source in copied if source.endswith(".py") and "/" not in source}
        local = {path.stem for path in ROOT.glob("*.py")}
        pending, seen = ["main", "refresh", "evaluate_seoul_holdout", "train_seoul"], set()
        pending += [f"model_lab/{path.stem}" for path in (ROOT / "model_lab").glob("*.py")]
        pending += [f"models/{path.stem}" for path in (ROOT / "models").glob("*.py")]
        while pending:
            name = pending.pop()
            if name in seen:
                continue
            seen.add(name)
            source = (ROOT / f"{name}.py").read_text(encoding="utf-8")
            for found in re.findall(r"^\s*(?:from|import) ([A-Za-z_]+)", source, re.MULTILINE):
                if found in local:
                    pending.append(found)
        missing = sorted(name for name in seen if "/" not in name and name not in modules)
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
