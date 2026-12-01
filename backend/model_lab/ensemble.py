"""Average of trained candidates, judged like any experiment (W8 A6, plan-model-improvement §6-1, B11).

    python -m model_lab.ensemble --lab /audit --name A6_gbdt --members W2_hl48 W8_lgbm W8_cat [--weights 1 1 1]

For every fold it reads candidates/<member>/<recipe>-<cutoff>.joblib of each member, wraps them in one
``ensemble`` artifact (no retraining: the members' fitted models, prediction = weighted mean of theirs) and
writes candidates/<name>/ensemble-<cutoff>.joblib. Then it compares <name> with the baseline exactly as
model_lab.experiment does (same panel, same rows: a row counts only when every member has its features), so
model_lab.summarize lists it with the others. The extra-feature files are the members' (from their run.json).
The members must share the panel, cutoffs and horizons; their required package versions are merged.
"""
import argparse
from datetime import date
from pathlib import Path
import re
import shutil

import numpy as np

from model_contract import FORMAT, artifact_horizons, load_artifact, validate_artifact
from model_lab.compare_models import compare
from model_lab.experiment import BASELINE, PANEL, read_json, write_json
from model_lab.folds import fold_path, select_folds
from model_lab.summarize import verdict_text
from model_lab.train_candidate import save_artifact


class EnsembleModel:
    """Weighted mean of fitted models; each member reads its own feature columns (and the sequence if it needs it)."""

    def __init__(self, members, weights):
        self.members = list(members)
        self.weights = np.asarray(weights, dtype=float) / float(np.sum(weights))
        self.features = list(dict.fromkeys(name for member in self.members for name in member.features))
        sequences = [member for member in self.members if getattr(member, "input_kind", "tabular") == "sequence"]
        self.input_kind = "sequence" if sequences else "tabular"
        self.horizons = artifact_horizons(self.members[0])
        if sequences:
            self.sequence = sequences[0].sequence
            if any(member.sequence != self.sequence for member in sequences):
                raise ValueError("The sequence members read different sequences")

    def predict(self, table, months, sequence=None):
        total = 0.0
        for weight, member in zip(self.weights, self.members, strict=True):
            part = table[member.features]
            if getattr(member, "input_kind", "tabular") == "sequence":
                growth = member.predict(part, months, sequence=sequence)
            else:
                growth = member.predict(part, months=months)
            total = total + weight * np.asarray(growth, dtype=float)
        return total


def merged_requires(artifacts):
    requires = {}
    for artifact in artifacts:
        for package, version in artifact["requires"].items():
            if requires.setdefault(package, version) != version:
                raise ValueError(f"The members need different {package} versions ({requires[package]}, {version})")
    return requires


def build_artifact(artifacts, names, weights, today=None):
    """One ensemble artifact from the members' artifacts of the same fold."""
    first = artifacts[0]
    for key in ("cutoff",):
        if any(str(artifact[key]) != str(first[key]) for artifact in artifacts):
            raise ValueError(f"The members differ in {key}")
    if any(artifact["panel"].get("sha256") != first["panel"].get("sha256") for artifact in artifacts):
        raise ValueError("The members were trained on different panels")
    horizons = {tuple(artifact_horizons(artifact)) for artifact in artifacts}
    if len(horizons) != 1:
        raise ValueError(f"The members predict different horizons: {sorted(horizons)}")
    model = EnsembleModel([artifact["model"] for artifact in artifacts], weights)
    scope = [code for code in first["scope"] if all(code in artifact["scope"] for artifact in artifacts)]
    artifact = {
        "format": FORMAT, "model": model,
        "model_version": f"ensemble@{first['cutoff']}-{(today or date.today()):%Y%m%d}",
        "recipe": "ensemble",
        "spec": {"members": list(names), "weights": [float(w) for w in weights],
                 "member_specs": [artifact["spec"] for artifact in artifacts],
                 "member_recipes": [artifact["recipe"] for artifact in artifacts]},
        "features": list(model.features), "input_kind": model.input_kind,
        "sequence": getattr(model, "sequence", None) if model.input_kind == "sequence" else None,
        "horizons": list(model.horizons), "scope": scope, "cutoff": str(first["cutoff"]),
        "panel": dict(first["panel"]), "requires": merged_requires(artifacts),
        "training": {name: artifact["training"] for name, artifact in zip(names, artifacts, strict=True)},
    }
    return validate_artifact(artifact)


def member_extras(lab, names):
    """The extra-feature files the members were trained with (run.json), each once, in order."""
    paths = []
    for name in names:
        run_path = Path(lab) / "experiments" / "specs" / f"{name}.run.json"
        if run_path.exists():
            paths += [Path(item["path"]) for item in read_json(run_path).get("extra", [])]
    return list(dict.fromkeys(paths))


def run(lab, name, members, weights, folds, panel_directory=None, log=print):
    lab = Path(lab)
    panel_directory = Path(panel_directory) if panel_directory else lab / PANEL
    folds = select_folds(folds) if isinstance(folds, str) else list(folds)
    weights = list(weights) if weights else [1.0] * len(members)
    if len(weights) != len(members) or min(weights) < 0 or sum(weights) <= 0:
        raise ValueError("--weights needs one non-negative weight per member, not all zero")
    output = lab / "candidates" / name
    spec_path = lab / "experiments" / "specs" / f"{name}.json"
    spec = {"recipe": "ensemble", "members": list(members), "weights": [float(w) for w in weights]}
    extra = member_extras(lab, members)
    if output.exists():
        if not spec_path.exists() or read_json(spec_path) != spec:
            raise ValueError(f"{output} already exists with other members or weights; choose a new --name")
        log(f"{name}: 이미 만들어짐 (구성 동일), 다시 만들지 않습니다.")
    else:
        partial = output.with_name(output.name + ".partial")
        if partial.exists():
            shutil.rmtree(partial)
        for fold in folds:
            artifacts = [load_artifact(fold_path(lab / "candidates" / member, fold)) for member in members]
            save_artifact(build_artifact(artifacts, members, weights), partial / f"ensemble-{fold.cutoff}.joblib")
            log(f"  {fold.name}: {len(members)}개 후보 평균")
        partial.rename(output)
        write_json(spec_path, spec)
        write_json(spec_path.with_suffix(".run.json"), {"recipe": "ensemble", "members": list(members),
                                                        "extra": [{"path": str(path)} for path in extra]})
    report_directory = lab / "reports" / name
    if (report_directory / "report.json").exists():
        log(f"{name}: 기존 비교 보고서를 사용합니다 ({report_directory}).")
        report = read_json(report_directory / "report.json")
    else:
        report = compare(panel_directory, folds, lab / "candidates" / BASELINE, output, report_directory,
                         extra or None, ledger=lab / "experiments" / "ledger.csv")
    log(f"== {name}: {' + '.join(members)}")
    log(report["headline"])
    log(f"판정: {verdict_text(report.get('verdict'))}")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lab", required=True, type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("--members", required=True, nargs="+")
    parser.add_argument("--weights", nargs="+", type=float)
    parser.add_argument("--folds", default="all")
    parser.add_argument("--panel", type=Path, help=f"default: <lab>/{PANEL}")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", args.name):
        parser.error("--name may hold letters, digits, _ . - only")
    if len(args.members) < 2 or len(set(args.members)) != len(args.members):
        parser.error("--members needs two or more different candidates")
    try:
        return run(args.lab, args.name, args.members, args.weights, args.folds, args.panel)
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
