from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import math
import os
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from districts import DISTRICTS
from feature_registry import CORE_NAMES, add_aliases, expand_row, provider_definitions
from indexed_reference import uses_indexed_reference
from model_contract import HORIZONS, model_version, validate_artifact
from sequence_inputs import from_records

MODEL_PATH = Path(__file__).with_name("joint_model.joblib")


def load_model():
    artifact = validate_artifact(joblib.load(MODEL_PATH))
    if set(artifact.get("scope", ())) != set(DISTRICTS):
        raise ValueError("The production HGB artifact must cover all 25 Seoul districts")
    return artifact["model"]


@lru_cache(maxsize=1)
def model_fingerprint():
    """SHA-256, training cutoff and version of the production artifact, read once per process."""
    content = MODEL_PATH.read_bytes()
    artifact = joblib.load(BytesIO(content))
    return {"sha256": sha256(content).hexdigest(), "cutoff": str(artifact["cutoff"]),
            "model_version": model_version(artifact)}


def indexed_reference_enabled():
    return os.getenv("JIPFIT_INDEXED_REFERENCE") == "1"


def feature_table(model, rows):
    """The model's table input: its features only, as floats, one row per input."""
    return pd.DataFrame(rows, columns=model.features, dtype=float)


def run_model(model, table, sequence=None):
    """Call a predictor for every horizon. Only sequence models receive the ``sequence`` argument, so
    JointCurve (and any other tabular model) keeps its own signature."""
    if getattr(model, "input_kind", "tabular") == "sequence":
        if sequence is None:
            raise ValueError("This model needs sequence inputs")
        return model.predict(table, HORIZONS, sequence=sequence)
    return model.predict(table, months=HORIZONS)


def checked_growth(growth, rows, require_finite=True):
    growth = np.asarray(growth, dtype=float)
    if growth.shape != (rows, len(HORIZONS)):
        raise ValueError(f"Model output must be {rows} x {len(HORIZONS)}, got {growth.shape}")
    if require_finite and not np.isfinite(growth).all():
        raise ValueError("Model produced non-finite predictions")
    return growth


def check_inputs(model, rows):
    """A model that declares its input kind (format 2) gets every feature it names; a value may be missing only
    where the feature declares it. Core columns are guaranteed by model_inputs itself."""
    extras = [name for name in model.features if name not in CORE_NAMES]
    definitions = provider_definitions() if extras else {}
    for row in rows:
        absent = [name for name in model.features if name not in row]
        if absent:
            raise ValueError(f"Model input lacks features: {', '.join(absent)}")
        for name in extras:
            definition = definitions.get(name)
            value = row[name]
            if definition and definition.missing == "reject_row" and (value is None or not math.isfinite(value)):
                raise ValueError(f"Model input lacks a required value: {name} of {row.get('complex_id')}")


def predict_growth(model, rows):
    rows = [expand_row(row) for row in rows]
    if hasattr(model, "input_kind"):
        check_inputs(model, rows)
    table = feature_table(model, rows)
    sequence = None
    if getattr(model, "input_kind", "tabular") == "sequence":
        sequence = from_records([row.get("sequence") for row in rows], model.sequence["channels"])
    return checked_growth(run_model(model, table, sequence), len(table))


def predict_panel(model, panel, sequence=None, require_finite=True):
    """Predictions for panel rows (offline evaluation), through the same adapter as serving."""
    if not hasattr(model, "input_kind"):
        growth = model.predict(panel)    # Format 1: as the evaluation has always called it.
    else:
        panel = add_aliases(panel)
        absent = [name for name in model.features if name not in panel]
        if absent:
            raise ValueError(f"The panel lacks features: {', '.join(absent)}")
        growth = run_model(model, feature_table(model, panel), sequence)
    return checked_growth(growth, len(panel), require_finite)


def forecast(model, row):
    return forecast_many(model, [row])[0]


def forecast_many(model, rows):
    """forecast() of many model-input rows with a single model call."""
    rows = list(rows)
    if not rows:
        return []
    return [_served_forecast(row, growth)
            for row, growth in zip(rows, predict_growth(model, rows), strict=True)]


def _served_forecast(row, growth):
    """The API response of one input row and its predicted log growth per horizon."""
    indexed = row.get("indexed_log_current")
    log_current = row["log_current"]
    if indexed_reference_enabled() and indexed is not None and math.isfinite(indexed):
        log_current = indexed
    area = float(row["representative_area"])
    reference = math.exp(log_current) * area
    original_log = row["log_current"]
    gangnam_prefix = f"서울특별시 {DISTRICTS['11680']} "
    district = "11680" if row["complex_id"].startswith(gangnam_prefix) else ""
    forecasts = []
    for months, rate in zip(HORIZONS, growth, strict=True):
        forecast_log = log_current if uses_indexed_reference(district, months) else original_log
        forecasts.append({
            "months": months,
            "price_manwon": math.exp(forecast_log + rate) * area,
            "return_percent": 100 * math.expm1(forecast_log - log_current + rate),
        })
    return {
        "complex_id": row["complex_id"],
        "area_group": row["area_group"],
        "representative_area": float(row["representative_area"]),
        "as_of": row["month"],
        "reference_price_manwon": reference,
        "forecasts": forecasts,
    }

