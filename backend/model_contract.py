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

SHORT_HORIZONS = (3, 6, 12)
MID_HORIZONS = (24, 36)
LONG_HORIZONS = (48, 60)
ALL_HORIZONS = (3, 6, 12, 24, 36, 48, 60)
MID24_HORIZONS = (3, 6, 12, 24)     # W7: the short curve plus a direct 24-month forecast (plan-w7-mid24 §B1).
HORIZONS = SHORT_HORIZONS
ALLOWED_HORIZON_SETS = (SHORT_HORIZONS, MID24_HORIZONS, ALL_HORIZONS)
QUANTILES = (0.1, 0.5, 0.9)
FORMAT = 2
INPUT_KINDS = ("tabular", "sequence")

# The production recipe in use when the contract was written. Comparison models and baselines train with these,
# whatever artifact is in service later.
CURRENT_JOINT_CURVE_SPEC = {"id": "joint_curve_allhistory", "gap": 4.0, "curvature_penalty": 0.25, "half_life": 0}
# W7 (plan-w7-mid24): the 24-month baseline B24_drift, i.e. the current joint curve for 3/6/12 plus the drift
# baseline for 24 months (models/mid_direct.spec.json with mid_method drift).
CURRENT_MID24_BASELINE_SPEC = {"id": "mid_direct", "gap": 4.0, "curvature_penalty": 0.25, "half_life": 0,
                               "mid_method": "drift"}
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


def horizon_group(months):
    months = int(months)
    if months <= 12:
        return "short"
    if months <= 36:
        return "mid"
    return "long"


def artifact_horizons(artifact_or_model):
    """Horizons declared by an artifact or model; format 1 and legacy format 2 default to (3, 6, 12)."""
    if isinstance(artifact_or_model, dict):
        if artifact_format(artifact_or_model) == 1:
            return SHORT_HORIZONS
        raw = artifact_or_model.get("horizons", SHORT_HORIZONS)
    else:
        raw = getattr(artifact_or_model, "horizons", SHORT_HORIZONS)
    horizons = tuple(int(h) for h in raw)
    if horizons not in ALLOWED_HORIZON_SETS:
        raise ValueError(f"Unsupported horizons {horizons!r}; allowed: {ALLOWED_HORIZON_SETS}")
    return horizons


def artifact_quantiles(artifact_or_model):
    """Optional quantile levels (None or (0.1, 0.5, 0.9))."""
    raw = artifact_or_model.get("quantiles") if isinstance(artifact_or_model, dict) else getattr(
        artifact_or_model, "quantiles", None
    )
    if raw is None:
        return None
    found = tuple(float(q) for q in raw)
    if found != QUANTILES:
        raise ValueError(f"Unsupported quantiles {found!r}; expected {QUANTILES}")
    return found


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
    horizons = artifact_horizons(artifact)
    if hasattr(model, "horizons") and tuple(int(h) for h in model.horizons) != horizons:
        raise ValueError("Artifact horizons do not match its model")
    quantiles = artifact_quantiles(artifact)
    if quantiles is not None and not callable(getattr(model, "predict_quantiles", None)):
        raise ValueError("Artifact declares quantiles but model lacks predict_quantiles")
    eligibility = artifact.get("eligibility")
    if eligibility is not None:
        if not isinstance(eligibility, dict) or eligibility.get("min_count12") not in (1, 3):
            raise ValueError(f"Invalid artifact eligibility: {eligibility!r}")
    sequence = artifact["sequence"]
    if artifact["input_kind"] == "sequence":
        if not sequence or not sequence.get("channels") or getattr(model, "sequence", None) != sequence:
            raise ValueError("Artifact sequence description does not match its model")
    elif sequence is not None:
        raise ValueError("A tabular artifact must not describe a sequence")
    return artifact


def load_artifact(path):
    return validate_artifact(joblib.load(path))
