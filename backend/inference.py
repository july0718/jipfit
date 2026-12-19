from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import logging
import math
import os
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from districts import DISTRICTS
from features import MIN_COUNT12
from feature_registry import CORE_NAMES, add_aliases, expand_row, provider_definitions
from indexed_reference import uses_indexed_reference
from model_contract import (HORIZONS, artifact_horizons, artifact_quantiles, eligibility_of, horizon_group,
                            model_version, served_mask, validate_artifact)
from sequence_inputs import from_records

MODEL_PATH = Path(__file__).with_name("joint_model.joblib")
MANIFEST_PATH = Path(__file__).with_name("model_manifest.json")
# Independent release approval. Editing the manifest alone cannot promote another file.
APPROVED_MODEL = {
    "sha256": "6d31f101c93ab71d7c6a33c80b45e27a3eae8811b6f00d8d16338e73944b8c2a",
    "cutoff": "2026-12",
    "model_version": "joint_curve@2026-12-20261203",
}
EXPLAIN_BASELINE_PATH = Path(__file__).with_name("model_explain_baseline.json")   # explain.BASELINE_FILE
log = logging.getLogger(__name__)
# W5d (6구간, model-lab reports/W5dg): the 3-month forecast also serves area groups with 2 trades in the last 12
# months (W2's own prediction; 6-month and longer horizons keep their eligibility). The model file is unchanged.
SERVING_H3_MIN_COUNT12 = 2


class ModelApprovalError(ValueError):
    pass


def _manifest_current():
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))["current"]


def approved_bytes():
    """Check the actual bytes on every access, including cache hits and updater retries."""
    try:
        current = _manifest_current()
        content = MODEL_PATH.read_bytes()
        identity = {key: current[key] for key in ("sha256", "cutoff", "model_version")}
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ModelApprovalError("Model approval unavailable") from exc
    if identity != APPROVED_MODEL or sha256(content).hexdigest() != identity["sha256"]:
        raise ModelApprovalError("Model approval mismatch")
    return content


def load_model():
    artifact = validate_artifact(joblib.load(BytesIO(approved_bytes())))
    if set(artifact.get("scope", ())) != set(DISTRICTS):
        raise ValueError("The production HGB artifact must cover all 25 Seoul districts")
    model = artifact["model"]
    model.serving_cutoff = APPROVED_MODEL["cutoff"]
    model.serving_min_count12, model.serving_mid_min_count12 = eligibility_of(artifact)
    model.serving_h3_min_count12 = min(SERVING_H3_MIN_COUNT12, model.serving_min_count12)
    return model


def load_explain_baseline(model, path=None):
    """The production model's explanation baseline row (plan X4), or None when its file is missing or was made for
    another model file: the forecasts are then served without an explanation."""
    from explain import ExplanationUnavailable, read_baseline, read_training_months

    try:
        path = path or EXPLAIN_BASELINE_PATH
        baseline = read_baseline(path, model_fingerprint()["sha256"], list(getattr(model, "features", ())))
        model.training_months = read_training_months(path)
        return baseline
    except ExplanationUnavailable as error:
        log.warning("Forecasts are served without explanations: %s", error)
        return None


def explanation(model, row, baseline):
    """The /api/predict ``explanation`` field, or None: an explanation never stops the forecast it explains."""
    if baseline is None:
        return None
    from explain import api_explanation

    try:
        return api_explanation(model, row, baseline)
    except Exception:
        log.exception("No explanation for %s %s", row.get("complex_id"), row.get("area_group"))
        return None


def artifact_min_count12(artifact):
    """The fewest trades in the last 12 months an input needs to be served: the artifact's
    ``eligibility.min_count12`` (1 or 3, see validate_artifact), else the service default of 3."""
    eligibility = artifact.get("eligibility") or {}
    return int(eligibility.get("min_count12", MIN_COUNT12))


def serving_min_count12(model):
    """The fewest trades in the last 12 months any served horizon accepts: the eligibility load_model stamped on
    ``model`` (lowered for the 3-month horizon by W5d), 3 for a model loaded some other way. Inputs are built and
    kept down to this count; served_horizons then drops the horizons a row is not served."""
    floor = getattr(model, "serving_min_count12", MIN_COUNT12)
    return min(floor, getattr(model, "serving_h3_min_count12", floor))


def serving_eligibility(model):
    """(min_count12, mid_min_count12) of a model: what load_model stamped, else its spec (contract-mid-horizons
    §3-2), else (3, 3)."""
    min_count12, mid_min_count12 = eligibility_of(model)
    return (getattr(model, "serving_min_count12", min_count12),
            getattr(model, "serving_mid_min_count12", mid_min_count12))


def served_horizons(model, count12):
    """(rows, horizons) booleans: which horizons each row is served (sparse rows get no mid-group horizon; rows
    below min_count12 that W5d admits get the 3-month horizon only)."""
    min_count12, mid_min_count12 = serving_eligibility(model)
    return served_mask(artifact_horizons(model), count12, min_count12=min_count12,
                       mid_min_count12=mid_min_count12,
                       h3_min_count12=getattr(model, "serving_h3_min_count12", None))


def mask_unserved(values, served):
    """A float copy of growth (rows, horizons) or quantiles (rows, horizons, 3) with NaN where not served."""
    values = np.array(values, dtype=float)
    if values.ndim >= 2 and values.shape[:2] == served.shape:
        values[~served] = np.nan
    return values


def model_fingerprint():
    """Verify before consulting the cache. Never expose the cached dict for mutation."""
    return _fingerprint(approved_bytes()).copy()


@lru_cache(maxsize=1)
def _fingerprint(content):
    artifact = joblib.load(BytesIO(content))
    return {"sha256": sha256(content).hexdigest(), "cutoff": str(artifact["cutoff"]),
            "model_version": model_version(artifact)}


model_fingerprint.cache_clear = _fingerprint.cache_clear


def indexed_reference_enabled():
    return os.getenv("JIPFIT_INDEXED_REFERENCE") == "1"


def feature_table(model, rows):
    """The model's table input: its features only, as floats, one row per input."""
    return pd.DataFrame(rows, columns=model.features, dtype=float)


def run_model(model, table, sequence=None):
    """Call a predictor for every horizon declared by the model."""
    months = artifact_horizons(model)
    if getattr(model, "input_kind", "tabular") == "sequence":
        if sequence is None:
            raise ValueError("This model needs sequence inputs")
        return model.predict(table, months, sequence=sequence)
    return model.predict(table, months=months)


def run_model_quantiles(model, table, sequence=None):
    """Call predict_quantiles when declared by the model; returns (n, len(months), 3) or None."""
    if artifact_quantiles(model) is None or not callable(getattr(model, "predict_quantiles", None)):
        return None
    months = artifact_horizons(model)
    if getattr(model, "input_kind", "tabular") == "sequence":
        if sequence is None:
            raise ValueError("This model needs sequence inputs")
        raw = model.predict_quantiles(table, months, sequence=sequence)
    else:
        raw = model.predict_quantiles(table, months=months)
    arr = np.asarray(raw, dtype=float)
    if arr.shape != (len(table), len(months), 3):
        raise ValueError(f"Quantile output must be {len(table)} x {len(months)} x 3, got {arr.shape}")
    if not np.isfinite(arr).all():
        raise ValueError("Model produced non-finite quantile predictions")
    if np.any(arr[:, :, 0] > arr[:, :, 1] + 1e-9) or np.any(arr[:, :, 1] > arr[:, :, 2] + 1e-9):
        raise ValueError("Quantile predictions violate monotonicity (p10 <= p50 <= p90)")
    return arr


def checked_growth(growth, rows, require_finite=True, horizons=HORIZONS, served=None):
    """The model output, checked: (rows, horizons), finite (where ``served``, when given), and NaN where a row is
    not served a horizon (a path that forgot mask_unserved is caught here)."""
    growth = np.asarray(growth, dtype=float)
    if growth.shape != (rows, len(horizons)):
        raise ValueError(f"Model output must be {rows} x {len(horizons)}, got {growth.shape}")
    if served is None:
        served = np.ones(growth.shape, dtype=bool)
    elif np.isfinite(growth[~served]).any():
        raise ValueError("Model output has a value for a horizon the row is not served")
    if require_finite and not np.isfinite(growth[served]).all():
        raise ValueError("Model produced non-finite predictions")
    return growth


def _required_names(model):
    """Extra features a format-2 model needs on every row (declared missing == "reject_row"); none for format 1."""
    if not hasattr(model, "input_kind"):
        return []
    extras = [name for name in model.features if name not in CORE_NAMES]
    if not extras:
        return []
    definitions = provider_definitions()
    return [name for name in extras if definitions.get(name) and definitions[name].missing == "reject_row"]


def _first_missing(row, names):
    """The first of ``names`` whose value in the (expanded) row is absent, None or not finite."""
    for name in names:
        value = row.get(name)
        if value is None or not math.isfinite(value):
            return name
    return None


def required_missing(model, row):
    """The first required extra feature (missing == "reject_row") this input row lacks, or None. Always None
    for a format-1 model."""
    names = _required_names(model)
    return _first_missing(expand_row(row), names) if names else None


def unservable(model, row):
    """Why the model cannot serve this input row, or None: ``count12`` when the row has fewer trades in the last
    12 months than the model's eligibility allows (rows published under an earlier, looser model), else the
    first missing required feature (see required_missing)."""
    count12 = row.get("count12")
    if count12 is not None and float(count12) < serving_min_count12(model):
        return "count12"
    return required_missing(model, row)


def servable(model, rows):
    """The rows the model can serve (see unservable)."""
    rows = list(rows)
    names = _required_names(model)
    minimum = serving_min_count12(model)
    return [row for row in rows
            if (row.get("count12") is None or float(row["count12"]) >= minimum)
            and (not names or _first_missing(expand_row(row), names) is None)]


def report_unserved(context, model, rows, served):
    """Log the rows servable() left out: a warning with their count and the first missing feature, an error when
    nothing is left (usually a feature column or provider that is missing, not a few empty values)."""
    rows, served = list(rows), list(served)
    left = len(rows) - len(served)
    if left <= 0:
        return
    kept = {id(row) for row in served}
    first = next(row for row in rows if id(row) not in kept)
    message = "%s: input rejected for %d of %d rows (first reason: %s)"
    arguments = (context, left, len(rows), unservable(model, first))
    if served:
        log.warning(message, *arguments)
    else:
        log.error(message + "; every row is left out", *arguments)


def check_inputs(model, rows):
    """A model that declares its input kind (format 2) gets every feature it names; a value may be missing only
    where the feature declares it. Core columns are guaranteed by model_inputs itself."""
    required = _required_names(model)
    for row in rows:
        absent = [name for name in model.features if name not in row]
        if absent:
            raise ValueError(f"Model input lacks features: {', '.join(absent)}")
        name = _first_missing(row, required)
        if name:
            raise ValueError(f"Model input lacks a required value: {name} of {row.get('complex_id')}")


def _prepare_rows(model, rows):
    rows = [expand_row(row) for row in rows]
    if hasattr(model, "input_kind"):
        check_inputs(model, rows)
    table = feature_table(model, rows)
    sequence = None
    if getattr(model, "input_kind", "tabular") == "sequence":
        sequence = from_records([row.get("sequence") for row in rows], model.sequence["channels"])
    return table, sequence


def _row_counts(rows):
    return [row.get("count12") for row in rows]


def predict_growth(model, rows):
    """Log growth (rows, horizons); NaN where a row is not served a horizon (sparse rows, mid group)."""
    rows = list(rows)
    table, sequence = _prepare_rows(model, rows)
    served = served_horizons(model, _row_counts(rows))
    growth = mask_unserved(run_model(model, table, sequence), served)
    return checked_growth(growth, len(table), horizons=artifact_horizons(model), served=served)


def predict_quantiles(model, rows):
    rows = list(rows)
    table, sequence = _prepare_rows(model, rows)
    quantiles = run_model_quantiles(model, table, sequence)
    return None if quantiles is None else mask_unserved(quantiles, served_horizons(model, _row_counts(rows)))


def predict_panel(model, panel, sequence=None, require_finite=True):
    """Predictions for panel rows (offline evaluation), through the same adapter as serving."""
    horizons = artifact_horizons(model)
    if not hasattr(model, "input_kind"):
        growth = model.predict(panel)    # Format 1: as the evaluation has always called it.
    else:
        panel = add_aliases(panel)
        absent = [name for name in model.features if name not in panel]
        if absent:
            raise ValueError(f"The panel lacks features: {', '.join(absent)}")
        growth = run_model(model, feature_table(model, panel), sequence)
    served = _panel_served(model, panel)
    return checked_growth(mask_unserved(growth, served), len(panel), require_finite, horizons=horizons,
                          served=served)


def _panel_served(model, panel):
    count12 = panel["count12"].to_numpy(float) if "count12" in panel else np.full(len(panel), np.nan)
    return served_horizons(model, count12)


def predict_quantiles_panel(model, panel, sequence=None):
    if artifact_quantiles(model) is None or not callable(getattr(model, "predict_quantiles", None)):
        return None
    panel = add_aliases(panel)
    quantiles = run_model_quantiles(model, feature_table(model, panel), sequence)
    return mask_unserved(quantiles, _panel_served(model, panel))


def forecast(model, row):
    return forecast_many(model, [row])[0]


def forecast_many(model, rows):
    """forecast() of many model-input rows with a single model call."""
    rows = list(rows)
    if not rows:
        return []
    horizons = artifact_horizons(model)
    table, sequence = _prepare_rows(model, rows)
    served = served_horizons(model, _row_counts(rows))
    growths = checked_growth(mask_unserved(run_model(model, table, sequence), served), len(table),
                             horizons=horizons, served=served)
    quantiles = run_model_quantiles(model, table, sequence)
    return [
        _served_forecast(
            row,
            growth,
            horizons=horizons,
            quantiles=None if quantiles is None else quantiles[idx],
            served=served[idx],
        )
        for idx, (row, growth) in enumerate(zip(rows, growths, strict=True))
    ]


def _cagr(return_percent, months):
    if months < 12:
        return None
    ratio = 1.0 + return_percent / 100.0
    if ratio <= 0:
        return None
    return 100.0 * (ratio ** (12.0 / months) - 1.0)


def _served_log_current(row):
    indexed = row.get("indexed_log_current")
    if indexed_reference_enabled() and indexed is not None and math.isfinite(indexed):
        return indexed
    return row["log_current"]


def _reference_logs(row, months):
    """(log_current of the served reference price, log the forecast of ``months`` starts from) of one row."""
    log_current = _served_log_current(row)
    gangnam_prefix = f"서울특별시 {DISTRICTS['11680']} "
    district = "11680" if row["complex_id"].startswith(gangnam_prefix) else ""
    forecast_log = log_current if uses_indexed_reference(district, months) else row["log_current"]
    return log_current, forecast_log


def forecast_log_offset(row, months):
    """forecast_log - log_current of _served_forecast: 0 except where a district/horizon keeps the
    original reference (강남 12m) while the indexed reference is on."""
    log_current, forecast_log = _reference_logs(row, months)
    return forecast_log - log_current


MEDIUM_TIER = "medium"


def confidence_tier(row):
    """The row's confidence tier (contract-mid-horizons §3-3): "medium" when it has fewer than MIN_COUNT12 trades
    in the last 12 months (a sparse row a min_count12=1 model serves), else the stored tier or "high".

    Set here, from the row's own count12, rather than stored by refresh: it follows the inputs at once (no refresh
    or database rewrite when a model that opens sparse rows is promoted or rolled back), and the API, the home list
    and the forecast snapshots all read this one rule."""
    count12 = row.get("count12")
    if count12 is not None and math.isfinite(float(count12)) and float(count12) < MIN_COUNT12:
        return MEDIUM_TIER
    return row.get("confidence_tier") or "high"


def _served_forecast(row, growth, *, horizons=HORIZONS, quantiles=None, served=None):
    """The API response of one input row and its predicted log growth per horizon. A horizon the row is not
    served (``served`` false: a sparse row's mid group) is left out of ``forecasts``."""
    log_current = _served_log_current(row)
    area = float(row["representative_area"])
    reference = math.exp(log_current) * area
    forecasts = []
    for idx, (months, rate) in enumerate(zip(horizons, growth, strict=True)):
        if served is not None and not served[idx]:
            continue
        _, forecast_log = _reference_logs(row, months)
        ret_pct = 100.0 * math.expm1(forecast_log - log_current + rate)
        item = {
            "months": int(months),
            "horizon_group": horizon_group(months),
            "price_manwon": math.exp(forecast_log + rate) * area,
            "return_percent": ret_pct,
            "cagr_percent": _cagr(ret_pct, int(months)),
        }
        if quantiles is not None:
            q10, _, q90 = quantiles[idx]
            item["low_price_manwon"] = math.exp(forecast_log + float(q10)) * area
            item["high_price_manwon"] = math.exp(forecast_log + float(q90)) * area
            item["low_return_percent"] = 100.0 * math.expm1(forecast_log - log_current + float(q10))
            item["high_return_percent"] = 100.0 * math.expm1(forecast_log - log_current + float(q90))
        forecasts.append(item)
    return {
        "complex_id": row["complex_id"],
        "area_group": row["area_group"],
        "representative_area": float(row["representative_area"]),
        "as_of": row["month"],
        "confidence_tier": confidence_tier(row),
        "reference_price_manwon": reference,
        "forecasts": forecasts,
    }

