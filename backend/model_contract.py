"""The contract between a model artifact, the service and the offline model tools.

Time rules (design: development/plans/plan-model-lab.md §2-1):
- Anchor month m is the latest month of district_input_months; reporting lags two months.
- Inputs use trades of months m-19 .. m-2.
- Horizons 3, 6 and 12 count from m. The target of horizon h is the log difference between the median of the
  monthly median prices per ㎡ of months m+h-2 .. m+h and log_current. It is usable from month m+h+2.
- A group with count12 < 3 or no price in the last six months has no model input.
- Training at a cutoff uses a target only when m+h+2 <= cutoff; evaluation at an as-of month only when
  m+h+2 <= asof. Time decay, bias correction and interval calibration follow the same rules. The evaluation
  folds are in model_lab/folds.py.

A predictor returns log growth only; prices and the district-index reference stay in inference.
"""
from importlib import metadata
from typing import Protocol

import joblib

HORIZONS = (3, 6, 12)
FORMAT = 2
INPUT_KINDS = ("tabular", "sequence")

# The production recipe in use when the contract was written. Comparison models and baselines train with these,
# whatever artifact is in service later.
CURRENT_JOINT_CURVE_SPEC = {"id": "joint_curve_allhistory", "gap": 4.0, "curvature_penalty": 0.25, "half_life": 0}
CURRENT_JOINT_CURVE_FEATURES = (
    "area_group", "built", "age", "log_current", "count6", "count12", "momentum6", "momentum12", "volatility",
    "months_since_trade", "floor_known", "time_index", "month_sin", "month_cos", "policy_rate",
    "policy_rate_change_3m", "gwangjin_apt_index_change_3m", "gwangjin_apt_index_change_12m",
)
FORMAT_1_RECIPE = "joint_curve_allhistory"

FORMAT_2_KEYS = ("format", "model", "model_version", "recipe", "spec", "features", "input_kind", "sequence",
                 "scope", "cutoff", "panel", "requires", "training")
# Artifacts with equal values here are the same model trained at different cutoffs.
SAME_MODEL_KEYS = ("recipe", "spec", "features", "input_kind", "sequence")


class Predictor(Protocol):
    features: list      # Table input columns (feature registry names).
    input_kind: str     # "tabular" | "sequence"

    def predict(self, table, months, sequence=None):
        """(len(table), len(months)) finite log growth rates. months is always HORIZONS."""


def artifact_format(artifact):
    """Format 1 artifacts (the current production file) carry no ``format`` key."""
    found = artifact.get("format", 1)
    if found not in (1, FORMAT):
        raise ValueError(f"Unknown model artifact format: {found!r}")
    return found


def model_version(artifact):
    if artifact_format(artifact) == 1:
        return f"{FORMAT_1_RECIPE}@{artifact['cutoff']}"
    return str(artifact["model_version"])


def installed_version(package):
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return None


def check_requires(requires):
    """Refuse an artifact unless every package it names is installed in exactly that version."""
    if not isinstance(requires, dict) or not requires:
        raise ValueError("A format 2 artifact must name the exact versions it requires")
    different = []
    for package, wanted in sorted(requires.items()):
        found = installed_version(package)
        if found != wanted:
            different.append(f"{package} needs {wanted}, installed {found or 'none'}")
    if different:
        raise ValueError(f"Model artifact requirements are not met: {'; '.join(different)}")


def validate_artifact(artifact):
    """Check a loaded artifact; format 1 is accepted as it is."""
    if artifact_format(artifact) == 1:
        return artifact
    missing = [key for key in FORMAT_2_KEYS if key not in artifact]
    if missing:
        raise ValueError(f"Format 2 artifact lacks: {', '.join(missing)}")
    check_requires(artifact["requires"])
    model = artifact["model"]
    if artifact["input_kind"] not in INPUT_KINDS or getattr(model, "input_kind", None) != artifact["input_kind"]:
        raise ValueError("Artifact input_kind does not match its model")
    if list(getattr(model, "features", ())) != list(artifact["features"]):
        raise ValueError("Artifact features do not match its model")
    sequence = artifact["sequence"]
    if artifact["input_kind"] == "sequence":
        if not sequence or not sequence.get("channels") or getattr(model, "sequence", None) != sequence:
            raise ValueError("Artifact sequence description does not match its model")
    elif sequence is not None:
        raise ValueError("A tabular artifact must not describe a sequence")
    return artifact


def load_artifact(path):
    return validate_artifact(joblib.load(path))
