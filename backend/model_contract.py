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
import numpy as np

SHORT_HORIZONS = (3, 6, 12)     # The 12-month target matures like the short ones; its display group is "mid".
MID_HORIZONS = (24, 36)         # Historical names: the display groups are SHORT_GROUP_MAX / MID_GROUP_MAX.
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


# Mid horizons and per-group eligible rows (development/plans/contract-mid-horizons.md).
SHORT_GROUP_MAX = 6          # Display groups: <= 6 short, <= 24 mid (contract §5).
MID_GROUP_MAX = 24
MID_HORIZON_LISTS = ([24], [12, 24])
MID_DIRECT_KEYS = ("mid_horizons", "mid12_source", "mid_method")
MID12_SOURCES = ("curve", "direct")
HORIZON_SOURCES = ("curve", "direct", "drift")
MIN_COUNT12_VALUES = (1, 3)
MID_MIN_COUNT12_VALUES = (3,)
DEFAULT_MIN_COUNT12 = 3
ELIGIBILITY_KEYS = ("min_count12", "mid_min_count12")


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def check_eligibility(eligibility):
    """Refuse an ``eligibility`` setting outside contract §1-2; None is the default (3, 3)."""
    if eligibility is None:
        return
    if not isinstance(eligibility, dict) or set(eligibility) - set(ELIGIBILITY_KEYS):
        raise ValueError(f"eligibility takes min_count12 and mid_min_count12 only, got {eligibility!r}")
    if "min_count12" in eligibility:
        value = eligibility["min_count12"]
        if not _is_int(value) or value not in MIN_COUNT12_VALUES:
            raise ValueError(f"eligibility.min_count12 must be 1 or 3, got {value!r}")
    if "mid_min_count12" in eligibility:
        value = eligibility["mid_min_count12"]
        if not _is_int(value) or value not in MID_MIN_COUNT12_VALUES:
            raise ValueError(f"eligibility.mid_min_count12 must be 3, got {value!r}")


def check_spec(recipe, spec):
    """Refuse a recipe spec whose mid-horizon or eligibility keys break contract §1-2."""
    spec = spec or {}
    if recipe != "mid_direct":
        for key in MID_DIRECT_KEYS:
            if key in spec:
                raise ValueError(f"{key} is a mid_direct setting; recipe {recipe} does not take it")
    mid_horizons = spec.get("mid_horizons", [24])
    if not isinstance(mid_horizons, list) or not all(_is_int(h) for h in mid_horizons) \
            or mid_horizons not in MID_HORIZON_LISTS:
        raise ValueError(f"mid_horizons must be [24] or [12, 24], got {mid_horizons!r}")
    if spec.get("mid_method", "hgb") == "drift" and mid_horizons != [24]:
        raise ValueError("mid_method drift is the 24-month baseline only; use mid_horizons [24]")
    source = spec.get("mid12_source", "curve")
    if source not in MID12_SOURCES:
        raise ValueError(f'mid12_source must be "curve" or "direct", got {source!r}')
    if source == "direct" and 12 not in mid_horizons:
        raise ValueError('mid12_source "direct" needs 12 in mid_horizons')
    check_eligibility(spec.get("eligibility"))


def _model_spec(model):
    spec = getattr(model, "spec", None) if model is not None else None
    return spec if isinstance(spec, dict) else {}


def eligibility_of(artifact_or_model):
    """(min_count12, mid_min_count12): the artifact's ``eligibility``, else its model's ``spec["eligibility"]``,
    else (3, 3)."""
    found = None
    if isinstance(artifact_or_model, dict):        # Format 1 artifacts carry no eligibility: (3, 3).
        found = artifact_or_model.get("eligibility")
        model = artifact_or_model.get("model")
    else:
        model = artifact_or_model
    if found is None:
        found = _model_spec(model).get("eligibility")
    found = found or {}
    check_eligibility(found)
    return (int(found.get("min_count12", DEFAULT_MIN_COUNT12)),
            int(found.get("mid_min_count12", DEFAULT_MIN_COUNT12)))


def served_mask(horizons, count12, *, min_count12, mid_min_count12, h3_min_count12=None):
    """(rows, horizons) booleans: whether a row gets a value for a horizon (contract §3-2). Short-group horizons
    need count12 >= min_count12, mid-group ones count12 >= mid_min_count12; the 3-month horizon alone needs
    count12 >= h3_min_count12 when it is given (W5d, 6구간). An unknown count12 (None, NaN) is served, as
    inference.servable has always done."""
    count12 = np.asarray([np.nan if value is None else value for value in np.atleast_1d(count12)], dtype=float)
    unknown = ~np.isfinite(count12)
    h3 = min_count12 if h3_min_count12 is None else h3_min_count12
    columns = []
    for months in horizons:
        if int(months) == 3:
            minimum = h3
        elif int(months) <= SHORT_GROUP_MAX:
            minimum = min_count12
        else:
            minimum = mid_min_count12
        columns.append(unknown | (count12 >= minimum))
    return np.column_stack(columns) if columns else np.ones((len(count12), 0), dtype=bool)


def default_horizon_sources(horizons, spec=None):
    """Where each horizon's value comes from when nothing records it (contract §4)."""
    spec = spec or {}
    direct12 = spec.get("mid12_source", "curve") == "direct" and 12 in spec.get("mid_horizons", [24])
    sources = {}
    for months in horizons:
        months = int(months)
        if months <= 12:
            sources[str(months)] = "direct" if months == 12 and direct12 else "curve"
        else:
            sources[str(months)] = "drift" if spec.get("mid_method", "hgb") == "drift" else "direct"
    return sources


def check_horizon_sources(sources, horizons):
    if not isinstance(sources, dict) or set(sources) != {str(int(h)) for h in horizons} \
            or any(value not in HORIZON_SOURCES for value in sources.values()):
        raise ValueError(f"Invalid horizon_sources {sources!r} for horizons {tuple(horizons)}")
    return dict(sources)


def artifact_horizon_sources(artifact_or_model):
    """{"3": "curve", ..., "24": "direct"}: the artifact's ``horizon_sources``, else its model's attribute,
    else the defaults from the horizons and spec (format 1: all curve)."""
    horizons = artifact_horizons(artifact_or_model)
    if isinstance(artifact_or_model, dict):
        if artifact_format(artifact_or_model) == 1:
            return default_horizon_sources(horizons)
        found = artifact_or_model.get("horizon_sources")
        model = artifact_or_model.get("model")
        spec = artifact_or_model.get("spec")
    else:
        found, model, spec = None, artifact_or_model, None
    if found is None and model is not None:
        found = getattr(model, "horizon_sources", None)
    if found is None:
        if not isinstance(spec, dict):
            spec = _model_spec(model)
        return default_horizon_sources(horizons, spec)
    return check_horizon_sources(found, horizons)


def horizon_group(months):
    """Display group (contract §5): 3, 6 short; 12, 24 mid; longer long (no artifact makes them). The verdict
    rules do not follow it: they split at 12 months, by when a target matures."""
    months = int(months)
    if months <= SHORT_GROUP_MAX:
        return "short"
    if months <= MID_GROUP_MAX:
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
    try:
        check_eligibility(artifact.get("eligibility"))
        if isinstance(artifact["spec"], dict):
            check_spec(artifact.get("recipe"), artifact["spec"])
    except ValueError as error:
        raise ValueError(f"Invalid artifact eligibility or spec: {error}") from None
    recorded = artifact.get("horizon_sources")
    if recorded is not None:
        check_horizon_sources(recorded, horizons)
        own = getattr(model, "horizon_sources", None)
        if own is not None and dict(own) != dict(recorded):
            raise ValueError("Artifact horizon_sources do not match its model")
    artifact_horizon_sources(artifact)
    sequence = artifact["sequence"]
    if artifact["input_kind"] == "sequence":
        if not sequence or not sequence.get("channels") or getattr(model, "sequence", None) != sequence:
            raise ValueError("Artifact sequence description does not match its model")
    elif sequence is not None:
        raise ValueError("A tabular artifact must not describe a sequence")
    return artifact


def load_artifact(path):
    return validate_artifact(joblib.load(path))
