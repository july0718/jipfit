"""Train one experiment's candidate over the folds and compare it with the baseline (plan-model-env §5-1).

    python -m model_lab.experiment --lab /audit --name E10 --recipe joint_curve \\
        --base core-time --groups activity,macro [--extra /audit/extra/sentiment.csv ...] \\
        [--spec-set half_life=36] [--folds all] [--baseline joint_curve] [--train-only]

Under --lab it reads panel-2026-11 (or --panel) and writes candidates/<name>, reports/<name>,
experiments/ledger.csv and experiments/specs/<name>.json (the spec) with <name>.run.json (what it was built
from). The spec is the recipe's default spec (models/<recipe>.spec.json) with the --spec-set overrides and
``features`` = base set + groups + the features the --extra files declare. The baseline is candidates/joint_curve
(trained first from the default spec when absent) or, with --baseline NAME, candidates/NAME, which must exist
(W7: a 24-month candidate is compared with a 24-month baseline made by --train-only). A candidate that already
exists is reused when its spec and inputs are the same and refused when they differ.

--train-only trains and records the spec but compares nothing and writes no ledger line. With --folds all a
recipe that forecasts past 12 months is trained on all eight folds (F2018..F2025), as promotion requires.
"""
import argparse
import json
import re
import shutil
import time
from pathlib import Path

from feature_registry import BASE_SETS, FEATURE_GROUPS, leak_warnings, read_extra
from model_lab.compare_models import compare
from model_contract import SHORT_HORIZONS
from model_lab.folds import artifact_name, folds_for_horizons, select_folds
from model_lab.panel import file_sha256, load_panel, with_extra
from model_lab.summarize import mid12_text, verdict_text
from model_lab.train_candidate import build_artifact, save_artifact
from models.registry import RECIPES

MODELS = Path(__file__).resolve().parent.parent / "models"
BASELINE = "joint_curve"
PANEL = "panel-2026-11"


def default_spec(recipe):
    path = MODELS / f"{recipe}.spec.json"
    if not path.exists():
        raise ValueError(f"No default spec for the recipe {recipe}: {path}")
    spec = json.loads(path.read_text(encoding="utf-8-sig"))
    spec.pop("features", None)
    return spec


def parse_overrides(items):
    """``key=value`` with a JSON value (36, 0.25, true, [3, 6], "text"); a text that is not JSON stays text."""
    found = {}
    for item in items or ():
        key, separator, text = item.partition("=")
        if not separator or not key:
            raise ValueError(f"--spec-set takes key=value, got {item!r}")
        try:
            found[key] = json.loads(text)
        except ValueError:
            found[key] = text
    return found


def experiment_features(base, groups, declared, drop=()):
    """Base set, then the groups, then the extra features, each name once, in that order, without ``drop``."""
    names = list(dict.fromkeys([*BASE_SETS[base], *(name for group in groups for name in FEATURE_GROUPS[group]),
                                *declared]))
    unknown = [name for name in drop if name not in names]
    if unknown:
        raise ValueError(f"--drop names not in the feature list: {', '.join(unknown)}")
    return [name for name in names if name not in set(drop)]


def build_spec(recipe, base, groups, overrides, declared, drop=()):
    return {**default_spec(recipe), **overrides, "features": experiment_features(base, groups, declared, drop)}


def extra_inputs(paths):
    """What the extra files are made of: their declared features and the digests of the CSV and declarations."""
    declared, sources = [], []
    for path in paths:
        path = Path(path)
        names = list(read_extra(path)[1])
        declared += names
        sources.append({"path": str(path), "features": names, "sha256": file_sha256(path),
                        "declarations_sha256": file_sha256(path.with_suffix(".features.json"))})
    return declared, sources


def train_folds(panel, frame, extras, recipe, spec, folds, output, log=print):
    """One artifact per fold into ``output``; a failed run leaves no half-filled candidate directory."""
    output = Path(output)
    partial = output.with_name(output.name + ".partial")
    if partial.exists():
        shutil.rmtree(partial)
    for fold in folds:
        artifact = build_artifact(frame, panel.sequences, extras, panel.info, recipe, spec, fold.cutoff)
        used = [name for name in artifact["features"] if name in extras.missing]
        for warning in leak_warnings(frame, used, fold.cutoff):
            log(f"경고: {fold.name} {warning}")
        save_artifact(artifact, partial / artifact_name(recipe, fold))
        training = artifact["training"]
        log(f"  {fold.name}: {artifact['model_version']}, {training['rows']:,} rows, {training['tasks']}")
    partial.rename(output)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def recipe_folds(recipe, folds, log=print):
    """The folds to train: ``all`` is the full set for the recipe's horizons (8 folds past 12 months)."""
    horizons = getattr(RECIPES[recipe], "horizons", SHORT_HORIZONS)
    required = list(folds_for_horizons(horizons))
    if folds == "all":
        if len(required) != len(select_folds("all")):
            log(f"{recipe}: {max(horizons)}개월 기간이 있어 {len(required)}개 회차(F2018~F2025)로 학습합니다.")
        return required
    chosen = select_folds(folds) if isinstance(folds, str) else list(folds)
    if any(int(h) > 12 for h in horizons) and [f.name for f in chosen] != [f.name for f in required]:
        log(f"경고: {recipe}의 승격에는 {len(required)}개 회차 보고서가 필요합니다 (지금 {len(chosen)}개).")
    return chosen


def run(lab, name, recipe, base, groups, extra, overrides, folds, panel_directory=None, log=print, drop=(),
        baseline=BASELINE, train_only=False):
    """Train (or reuse) ``candidates/<name>`` and compare it with the baseline. Returns the report (None with
    ``train_only``)."""
    lab = Path(lab)
    panel_directory = Path(panel_directory) if panel_directory else lab / PANEL
    folds = recipe_folds(recipe, folds, log)
    baseline_directory = lab / "candidates" / baseline
    if not train_only and baseline != BASELINE and not baseline_directory.is_dir():
        raise ValueError(f"No baseline candidate {baseline_directory}; train it first with --train-only, e.g. "
                         f"python -m model_lab.experiment --lab {lab} --name {baseline} --recipe mid_direct "
                         f"--spec-set mid_method=drift --train-only")
    extra = [Path(path) for path in extra or ()]
    declared, sources = extra_inputs(extra)
    spec = build_spec(recipe, base, groups, overrides, declared, drop)
    panel = load_panel(panel_directory)
    run_info = {"recipe": recipe, "base": base, "groups": list(groups), "extra": sources,
                "panel_sha256": panel.sha256}
    if drop:
        run_info["drop"] = list(drop)
    spec_path = lab / "experiments" / "specs" / f"{name}.json"
    run_path = spec_path.with_suffix(".run.json")
    output = lab / "candidates" / name
    started = time.time()

    baseline_trained = not train_only and baseline == BASELINE and not baseline_directory.exists()
    if baseline_trained:
        log(f"기준선 {BASELINE}을(를) 학습합니다 (기본 spec).")
        train_folds(panel, panel.frame, with_extra(panel, None)[1], BASELINE, default_spec(BASELINE), folds,
                    lab / "candidates" / BASELINE, log)

    if output.exists():
        if not spec_path.exists() or read_json(spec_path) != spec or \
                (run_path.exists() and read_json(run_path) != run_info):
            raise ValueError(f"{output} already exists with a different spec or inputs; choose a new --name")
        log(f"{name}: 이미 학습됨 (spec 동일), 학습을 건너뜁니다.")
        trained = False
    else:
        write_json(spec_path, spec)
        write_json(run_path, run_info)
        frame, extras = with_extra(panel, extra or None)
        for warning in extras.warnings:
            log(f"경고: {warning}")
        log(f"{name}: {len(spec['features'])}개 피처로 {len(folds)}개 회차를 학습합니다.")
        train_folds(panel, frame, extras, recipe, spec, folds, output, log)
        trained = True
    trained_at = time.time()
    if train_only:
        log(f"== {name}: train {trained_at - started:.0f}s{'' if trained else ' (reused)'}, 비교 없음 (--train-only)")
        return None

    report_directory = lab / "reports" / name
    if (report_directory / "report.json").exists():
        log(f"{name}: 기존 비교 보고서를 사용합니다 ({report_directory}).")
        report = read_json(report_directory / "report.json")
    else:
        opens_sparse = (spec.get("eligibility") or {}).get("min_count12") == 1     # Promotion needs its sparse verdict.
        report = compare(panel_directory, folds, baseline_directory, output, report_directory,
                         extra or None, ledger=lab / "experiments" / "ledger.csv", include_sparse=opens_sparse)
    reused = "" if trained else " (reused)"
    with_baseline = " incl. baseline" if baseline_trained else ""
    log(f"== {name}: train {trained_at - started:.0f}s{reused}{with_baseline}, "
        f"compare {time.time() - trained_at:.0f}s")
    log(report["headline"])
    log(f"판정: {verdict_text(report.get('verdict'))}")
    if report.get("mid12_verdict"):
        log(mid12_text(report["mid12_verdict"]))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lab", required=True, type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("--recipe", default="joint_curve", choices=sorted(RECIPES))
    parser.add_argument("--base", default="core", choices=sorted(BASE_SETS))
    parser.add_argument("--groups", default="", help=f"comma-separated: {', '.join(FEATURE_GROUPS)}")
    parser.add_argument("--extra", nargs="+", action="extend", type=Path, default=[],
                        help="extra-feature CSVs (complex- or district-level), joined in this order")
    parser.add_argument("--spec-set", action="append", default=[], metavar="KEY=JSON")
    parser.add_argument("--drop", default="", help="comma-separated feature names to leave out of the groups")
    parser.add_argument("--folds", default="all")
    parser.add_argument("--panel", type=Path, help=f"default: <lab>/{PANEL}")
    parser.add_argument("--baseline", default=BASELINE,
                        help="candidates/<NAME> to compare with (default %(default)s; others must exist)")
    parser.add_argument("--train-only", action="store_true",
                        help="train and record the spec only, no comparison (to make a baseline)")
    args = parser.parse_args(argv)
    for value in (args.name, args.baseline):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
            parser.error("--name and --baseline may hold letters, digits, _ . - only")
    groups = [group.strip() for group in args.groups.split(",") if group.strip()]
    unknown = [group for group in groups if group not in FEATURE_GROUPS]
    if unknown:
        parser.error(f"Unknown group {', '.join(unknown)}; choose {', '.join(FEATURE_GROUPS)}")
    drop = [name.strip() for name in args.drop.split(",") if name.strip()]
    try:
        select_folds(args.folds)
        overrides = parse_overrides(args.spec_set)
        if drop:
            experiment_features(args.base, groups, [], drop) if not args.extra else None
    except ValueError as error:
        parser.error(str(error))
    try:
        return run(args.lab, args.name, args.recipe, args.base, groups, args.extra, overrides, args.folds,
                   args.panel, drop=drop, baseline=args.baseline, train_only=args.train_only)
    except ValueError as error:
        if str(error).startswith("No baseline candidate"):
            parser.error(str(error))
        raise


if __name__ == "__main__":
    main()
