"""Write the explanation baseline of a model artifact (plan NEW-모델-설명기능 §2-2), without the database.

    python -m model_lab.explain_baseline --model /audit/candidates/W2_hl48-2026-12.joblib \\
        --panel /audit/panel-2026-12 --output /audit/reports/explain_W2_hl48/model_explain_baseline.json

The baseline ("평상시 시장") is the median of every model feature over the artifact's training rows: eligible rows
of the panel whose first target was known by the artifact's cutoff. The file names the SHA-256 of the artifact
file; explain.read_baseline refuses it for any other model. For the production model write it next to
joint_model.joblib as model_explain_baseline.json (--replace overwrites the previous one).
"""
import argparse
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from explain import baseline_document, baseline_values
from feature_registry import add_aliases
from joint_model import available_mask
from model_contract import artifact_horizons, model_version, validate_artifact
from model_lab.panel import file_sha256, load_panel, with_extra, write_json


def load_artifact(path):
    """(artifact, model, SHA-256 of the file) of a model artifact (format 1 or 2)."""
    path = Path(path)
    artifact = validate_artifact(joblib.load(path))
    return artifact, artifact["model"], file_sha256(path)


def training_rows(frame, artifact):
    """The panel rows the artifact could have trained on: eligible, with a target known by its cutoff."""
    cutoff = pd.Period(artifact["cutoff"], freq="M")
    horizons = artifact_horizons(artifact)
    targets = [f"y{h}" for h in horizons]
    missing = [name for name in targets if name not in frame]
    if missing:
        raise ValueError(f"The panel lacks targets: {', '.join(missing)}")
    available = pd.PeriodIndex(frame.month, freq="M").asi8[:, None] + np.array(horizons) + 2
    mature = available_mask(frame, frame[targets].to_numpy(float), available, cutoff).any(axis=1)
    min_count12 = int((artifact.get("eligibility") or {}).get("min_count12", 3))
    eligible = frame.count12.to_numpy(float) >= 1 if min_count12 == 1 else frame.eligible.to_numpy(bool)
    return frame.loc[mature & eligible]


def make_baseline(artifact, sha256, panel, frame):
    model = artifact["model"]
    rows = training_rows(add_aliases(frame), artifact)
    if rows.empty:
        raise ValueError("No panel row is a training row of this artifact")
    absent = [name for name in model.features if name not in rows]
    if absent:
        raise ValueError(f"The panel lacks features: {', '.join(absent)}")
    source = {"panel": panel.info, "rows": int(len(rows)), "months": [str(rows.month.min()), str(rows.month.max())],
              "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    return baseline_document(sha256, model_version(artifact), artifact["cutoff"],
                             baseline_values(rows, model.features), source)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", required=True, type=Path, help="A model artifact (.joblib)")
    parser.add_argument("--panel", required=True, type=Path)
    parser.add_argument("--extra-features", type=Path, action="append", default=[],
                        help="The --extra-features CSV the artifact was trained with (repeatable)")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--replace", action="store_true", help="Overwrite an existing baseline file")
    args = parser.parse_args(argv)
    if args.output.exists() and not args.replace:
        parser.error(f"{args.output} exists; choose a new path or pass --replace")
    artifact, _, sha256 = load_artifact(args.model)
    panel = load_panel(args.panel)
    frame, extras = with_extra(panel, args.extra_features)
    for warning in extras.warnings:
        print(f"경고: {warning}", flush=True)
    document = make_baseline(artifact, sha256, panel, frame)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_name(args.output.name + ".tmp")
    write_json(temporary, document)
    temporary.replace(args.output)
    source = document["source"]
    print(f"Saved {args.output}: {document['model_version']} ({sha256[:12]}), "
          f"{len(document['features'])} features, median of {source['rows']:,} rows "
          f"{source['months'][0]}..{source['months'][1]}", flush=True)


if __name__ == "__main__":
    main()
