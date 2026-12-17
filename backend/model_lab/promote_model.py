"""Promote a candidate to the production model file, or roll back (plan-model-lab §9, §13-1).

    python -m model_lab.promote_model --service candidates/x-2026-11.joblib \\
        --fold-dir candidates/x --report reports/x/report.json [--explain-baseline baseline.json]
    python -m model_lab.promote_model --rollback

Every check runs before anything changes. The tool only edits files in backend/ (joint_model.joblib,
model_manifest.json, model_archive/, model_explain_baseline.json); committing, rebuilding and deploying stay manual
(operations/model-promotion.md). Promotion reads the database, rollback does not.
"""
import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import shutil

import psycopg

from districts import DISTRICTS
from explain import BASELINE_FILE, read_baseline
from feature_registry import CORE_NAMES, load_providers, provider_definitions
from inference import artifact_min_count12
from model_contract import (FORMAT, SAME_MODEL_KEYS, artifact_format, artifact_horizon_sources, artifact_horizons,
                            eligibility_of, load_artifact, model_version)
from model_lab.check_golden import check_offline
from model_lab.folds import fold_path, folds_for_horizons
from model_lab.golden import GOLDEN
from model_lab.panel import file_sha256, write_json

ROOT = Path(__file__).resolve().parent.parent


class Refused(ValueError):
    pass


def paths(root):
    root = Path(root)
    return root / "joint_model.joblib", root / "model_manifest.json", root / "model_archive"


def read_manifest(root):
    """The manifest, refused when it no longer describes the production file."""
    model, manifest_path, _ = paths(root)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest["current"]["sha256"] != file_sha256(model):
        raise Refused("model_manifest.json does not describe joint_model.joblib; restore the pair from git")
    return manifest


def archive_name(entry):
    """File name of the entry's archived copy: the recorded one, else version and the first 12 of the SHA
    (two candidates of one recipe and cutoff share a version but never a SHA)."""
    return entry.get("archive") or f"{entry['model_version']}-{entry['sha256'][:12]}.joblib"


def archive_path(root, entry):
    return paths(root)[2] / archive_name(entry)


def legacy_archive_path(root, entry):
    """The name before SHA was part of it; read only, as a fallback for a rollback."""
    return paths(root)[2] / f"{entry['model_version']}.joblib"


def check_archivable(root, entry):
    target = archive_path(root, entry)
    if target.exists() and file_sha256(target) != entry["sha256"]:
        raise Refused(f"{target.name} is already archived with other content")


def check_artifacts(service_path, fold_dir, report_path):
    """Checks 1 and 2, and what of check 3 needs no database."""
    service = load_artifact(service_path)
    if artifact_format(service) != FORMAT:
        raise Refused(f"The service artifact is not format {FORMAT}")
    required_folds = folds_for_horizons(artifact_horizons(service))
    report = json.loads(Path(report_path).read_text(encoding="utf-8"))
    if set(report.get("folds", ())) != {fold.name for fold in required_folds} or not report.get("verdict"):
        raise Refused("The report does not judge every fold")
    if not report["verdict"].get("passed"):
        raise Refused("The verdict is not a pass")
    if "blockers" not in report:
        raise Refused("이 보고서는 승격 차단 검사가 생기기 전 형식입니다. compare_models를 다시 실행해 새 보고서로 승격하세요")
    if report["blockers"]:
        raise Refused("승격 차단: " + "; ".join(report["blockers"]))
    for fold in required_folds:
        path = fold_path(Path(fold_dir), fold)
        artifact = load_artifact(path)
        if artifact_format(artifact) != FORMAT:
            raise Refused(f"The {fold.name} artifact is not format {FORMAT}")
        different = [key for key in SAME_MODEL_KEYS if service[key] != artifact[key]]
        if different:
            raise Refused(f"Service and {fold.name} artifacts differ in: {', '.join(different)}")
        if str(artifact["cutoff"]) != fold.cutoff:
            raise Refused(f"The {fold.name} artifact cutoff must be {fold.cutoff}, not {artifact['cutoff']}")
        if service.get("eligibility") != artifact.get("eligibility") \
                or eligibility_of(service) != eligibility_of(artifact):
            raise Refused(f"Service and {fold.name} artifacts differ in: eligibility")
        if artifact_horizon_sources(service) != artifact_horizon_sources(artifact):
            raise Refused(f"Service and {fold.name} artifacts differ in: horizon_sources")
        if report.get("candidate", {}).get(fold.name, {}).get("sha256") != file_sha256(path):
            raise Refused(f"The report judged another file than the {fold.name} artifact")
    artifacts = [service, *(load_artifact(fold_path(Path(fold_dir), fold)) for fold in required_folds)]
    if report.get("panel", {}).get("training_exclusions") is False \
            or any(artifact["panel"].get("training_exclusions") is False for artifact in artifacts):
        raise Refused("Trained or judged on a panel without the training exclusions: for comparison only")
    if set(service["scope"]) != set(DISTRICTS):
        raise Refused("The service artifact does not cover all 25 Seoul districts")
    if artifact_min_count12(service) == 1 and (report.get("sparse_verdict") or {}).get("passed") is not True:
        raise Refused("희소 면적군을 여는 산출물은 --include-sparse 비교의 희소 판정 합격이 필요합니다")
    check_mid12(service, report)
    return service


def check_mid12(service, report):
    """contract-mid-horizons §4: a served direct 12-month forecast needs its mid12_verdict pass; a report whose
    mid12_verdict judged the other source is not this model's."""
    source = artifact_horizon_sources(service).get("12")
    mid12 = report.get("mid12_verdict")
    if mid12 is not None and mid12.get("served") != source:
        raise Refused(f"보고서의 12개월 판정은 {mid12.get('served')} 기준인데 서비스 산출물의 12개월은 {source}입니다")
    if source == "direct" and (mid12 or {}).get("passed") is not True:
        raise Refused("12개월 직접 예측은 mid12_verdict 합격이 필요합니다")


def check_service_month(db, cutoff):
    months = dict(db.execute("SELECT district, month FROM district_input_months").fetchall())
    behind = {name: months.get(name) for name in DISTRICTS.values() if months.get(name) != str(cutoff)}
    if behind:
        shown = ", ".join(f"{name} {month or '없음'}" for name, month in list(behind.items())[:5])
        raise Refused(f"The service artifact cutoff {cutoff} is not the service month of {len(behind)} "
                      f"district(s): {shown}")


def check_operational_features(db, features, month):
    """Check 4: every extra feature has a provider, and the latest model_inputs carry its values."""
    extras = [name for name in features if name not in CORE_NAMES]
    if not extras:
        return
    definitions = provider_definitions(load_providers())
    lacking = [name for name in extras if name not in definitions]
    if lacking:
        raise Refused(f"공급자 먼저 운영 반영: no provider in feature_providers/ for {', '.join(lacking)}")
    stored = db.execute("""SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = 'model_inputs' AND column_name = 'extra'
        """).fetchone()
    if not stored:
        raise Refused("공급자 먼저 운영 반영: model_inputs has no extra column yet")
    for name in extras:
        total, present = db.execute(
            "SELECT count(*), count(extra ->> %s::text) FROM model_inputs WHERE month = %s",
            (name, str(month))).fetchone()
        required = definitions[name].missing == "reject_row"
        if not present or (required and present != total):
            raise Refused(f"공급자 먼저 운영 반영: {name} has values in {present} of {total} "
                          f"model inputs of {month}")


def check_prediction(service_path, golden_path):
    offline = check_offline(service_path, golden_path)
    values = [offline["expected"]["reference_price_manwon"], *offline["growth"],
              *(f[key] for f in offline["expected"]["forecasts"] for key in ("price_manwon", "return_percent"))]
    if not all(map(math.isfinite, values)):
        raise Refused("The golden normal case gives a non-finite value")


def replace_production(root, source, manifest):
    """Swap the model file and the manifest; if the second step fails, the first is undone."""
    model, manifest_path, _ = paths(root)
    previous = archive_path(root, read_manifest(root)["current"])
    previous.parent.mkdir(exist_ok=True)
    staged_model = model.with_name(model.name + ".tmp")
    staged_manifest = manifest_path.with_name(manifest_path.name + ".tmp")
    staged_archive = previous.with_name(previous.name + ".tmp")
    try:
        if not previous.exists():
            shutil.copyfile(model, staged_archive)
            os.replace(staged_archive, previous)
        shutil.copyfile(source, staged_model)
        write_json(staged_manifest, manifest)
        if file_sha256(staged_model) != manifest["current"]["sha256"]:
            raise Refused("The copied model differs from the checked one")
        os.replace(staged_model, model)
        try:
            os.replace(staged_manifest, manifest_path)
        except OSError:
            shutil.copyfile(previous, staged_model)
            os.replace(staged_model, model)
            raise
    finally:
        for staged in (staged_model, staged_manifest, staged_archive):
            staged.unlink(missing_ok=True)


def check_explain_baseline(path, service_path, service):
    """The explanation baseline file (model_lab.explain_baseline) must be made for this very service file."""
    try:
        read_baseline(path, file_sha256(service_path), service["features"])
    except ValueError as error:
        raise Refused(f"--explain-baseline: {error}") from None


def install_explain_baseline(root, path):
    target = Path(root) / BASELINE_FILE
    staged = target.with_name(target.name + ".tmp")
    shutil.copyfile(path, staged)
    os.replace(staged, target)


def promote(db, service_path, fold_dir, report_path, root=ROOT, golden_path=GOLDEN, explain_baseline=None):
    """Replace the production model. With ``explain_baseline`` its explanation baseline is installed beside it
    (plan X4); without one, /api/predict serves the new model with ``explanation`` null."""
    service_path, report_path = Path(service_path), Path(report_path).resolve()
    manifest = read_manifest(root)
    service = check_artifacts(service_path, fold_dir, report_path)
    if explain_baseline is not None:
        check_explain_baseline(explain_baseline, service_path, service)
    check_service_month(db, service["cutoff"])
    check_operational_features(db, service["features"], service["cutoff"])
    check_prediction(service_path, golden_path)
    current = manifest["current"]
    sha = file_sha256(service_path)
    if sha == current["sha256"]:
        raise Refused("This file is already the production model")
    check_archivable(root, current)
    base = Path(root).resolve()
    report = report_path.relative_to(base).as_posix() if report_path.is_relative_to(base) else str(report_path)
    judged = json.loads(report_path.read_text(encoding="utf-8")).get("panel") or {}
    entry = {"model_version": model_version(service), "sha256": sha, "cutoff": str(service["cutoff"]),
             "promoted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "report": report,
             "panel": {"report": judged.get("sha256"), "service": (service.get("panel") or {}).get("sha256")}}
    check_archivable(root, entry)       # Its own copy is made when it is replaced; the name must be free then.
    replace_production(root, service_path, {
        "current": entry, "history": [*manifest["history"], {**current, "archive": archive_name(current)}]})
    if explain_baseline is not None:
        install_explain_baseline(root, explain_baseline)
    return entry


def rollback(root=ROOT):
    manifest = read_manifest(root)
    if not manifest["history"]:
        raise Refused("There is no earlier model to roll back to")
    *history, previous = manifest["history"]
    source = archive_path(root, previous)
    if not source.is_file():
        legacy = legacy_archive_path(root, previous)
        if legacy.is_file() and file_sha256(legacy) == previous["sha256"]:
            source = legacy
    if not source.is_file() or file_sha256(source) != previous["sha256"]:
        raise Refused(f"model_archive/{source.name} is missing or differs from the manifest")
    check_archivable(root, manifest["current"])     # The rolled back model is archived too, never lost.
    replace_production(root, source, {"current": previous, "history": history})
    return previous


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--service", type=Path)
    parser.add_argument("--fold-dir", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--golden", type=Path, default=GOLDEN)
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--explain-baseline", type=Path,
                        help="model_lab.explain_baseline output for the --service file (the /api/predict explanation)")
    args = parser.parse_args(argv)
    if args.rollback and args.explain_baseline:
        parser.error("--explain-baseline goes with a promotion, not with --rollback")
    given = [args.service, args.fold_dir, args.report]
    if args.rollback == any(given) or (not args.rollback and not all(given)):
        parser.error("Give either --rollback, or --service, --fold-dir and --report")
    try:
        if args.rollback:
            entry = rollback()
            print(f"Rolled back to {entry['model_version']}. Commit, rebuild api and updater. "
                  f"{BASELINE_FILE} still belongs to the replaced model, so explanations are off until "
                  "model_lab.explain_baseline is run for the restored one.")
            return
        with psycopg.connect(connect_timeout=8) as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            entry = promote(db, *given, golden_path=args.golden, explain_baseline=args.explain_baseline)
        print(f"Promoted {entry['model_version']}. Follow operations/model-promotion.md.")
        if args.explain_baseline is None:
            print(f"No --explain-baseline: /api/predict gives explanation null until {BASELINE_FILE} is made "
                  "for this model.")
    except ValueError as error:
        raise SystemExit(f"Nothing changed: {error}")


if __name__ == "__main__":
    main()
