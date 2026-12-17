"""Why a forecast moves (plan NEW-모델-설명기능 §2): exact Shapley values of factor groups.

Every model feature belongs to one factor (feature_registry.EXPLAIN_FACTORS). A factor takes either the row's own
values or the baseline's: the training-period median of every feature, a "평상시 시장" row stored in
model_explain_baseline.json next to the model it was made for. Predicting all 2**factors on/off combinations and
weighting the marginal changes as Shapley values gives contributions whose sum is exactly the prediction minus the
baseline prediction: no sampling, no extra library, and any tabular recipe works.

The part of a forecast no feature drives is reported as "모델 보정": the joint curve's recent calibration
(``bias_``) and the service's reference-price offset (inference.forecast_log_offset). With it the parts add up to
the served ``return_percent``. Shapley values describe how the model reached its forecast, not causes.
"""
from math import expm1, exp, factorial
import json
from pathlib import Path

import numpy as np
import pandas as pd

from feature_registry import EXPLAIN_FACTOR_OF, EXPLAIN_FACTORS, OTHER_FACTOR, expand_row

BASELINE_FORMAT = 1
BASELINE_FILE = "model_explain_baseline.json"
CORRECTION = ("correction", "모델 보정")
LABELS = {key: label for key, label, _ in EXPLAIN_FACTORS} | {OTHER_FACTOR[0]: OTHER_FACTOR[1]}
ORDER = (*(key for key, _, _ in EXPLAIN_FACTORS), OTHER_FACTOR[0])
SUM_TOLERANCE = 1e-9


class ExplanationUnavailable(ValueError):
    """No explanation for this model: its baseline file is missing or was made for another model."""


def factors(features):
    """[(key, label, column positions)] of the factors ``features`` fall in, in EXPLAIN_FACTORS order. A feature
    outside the table (an experiment's --extra-features column) counts as "other"."""
    members = {}
    for position, name in enumerate(features):
        members.setdefault(EXPLAIN_FACTOR_OF.get(name, OTHER_FACTOR[0]), []).append(position)
    return [(key, LABELS[key], np.array(members[key])) for key in ORDER if key in members]


def shapley_weights(count):
    """Weight of a coalition of ``size`` other factors: size! (count - size - 1)! / count!."""
    return np.array([factorial(size) * factorial(count - size - 1) / factorial(count) for size in range(count)])


def group_shapley(predict, table, baseline, groups, chunk=8192):
    """Exact factor Shapley values of every row of ``table``.

    predict: table -> (rows, horizons) predictions; table: the model's feature columns; baseline: one value per
    column; groups: factors(table.columns). Returns (reference, contributions): the baseline row's prediction
    (rows, horizons) and each factor's part (rows, factors, horizons). Per row and horizon
    reference + contributions.sum(factor axis) equals the prediction of the row itself.
    """
    values = table.to_numpy(float)
    base = np.asarray(baseline, dtype=float)
    if base.shape != (values.shape[1],) or not np.isfinite(base).all():
        raise ValueError("The baseline needs one finite value per model feature")
    count = len(groups)
    coalitions = 1 << count
    member = ((np.arange(coalitions)[:, None] >> np.arange(count)) & 1).astype(bool)    # (coalitions, factors)
    own = np.zeros((coalitions, values.shape[1]), dtype=bool)
    for position, (_, _, columns) in enumerate(groups):
        own[:, columns] = member[:, [position]]
    per_chunk = max(1, chunk // coalitions)
    parts = []
    for start in range(0, len(values), per_chunk):
        rows = values[start:start + per_chunk]
        grid = np.where(own[None], rows[:, None, :], base[None, None, :]).reshape(-1, values.shape[1])
        predicted = np.asarray(predict(pd.DataFrame(grid, columns=table.columns)), dtype=float)
        parts.append(predicted.reshape(len(rows), coalitions, -1))
    every = np.concatenate(parts)                       # (rows, coalitions, horizons)
    size = member.sum(axis=1)
    weights = shapley_weights(count)
    contributions = np.empty((len(values), count, every.shape[2]))
    for position in range(count):
        without = np.flatnonzero(~member[:, position])
        gain = every[:, without | (1 << position)] - every[:, without]
        contributions[:, position] = np.tensordot(weights[size[without]], gain, axes=([0], [1]))
    return every[:, 0], contributions


def model_correction(model, months):
    """Log growth per horizon that no feature drives: the joint curve's calibration ``bias_`` (zero without it).

    A model with a ``short_model`` (mid_direct) takes the horizons its ``horizon_sources`` mark "curve" from that
    joint curve; a "direct" or "drift" horizon (24 months, and 12 months with mid12_source direct) has no
    calibration, so it gets zero (contract-mid-horizons §4)."""
    from joint_model import JointCurve, basis
    from model_contract import artifact_horizon_sources

    short = getattr(model, "short_model", None)
    if short is not None:
        months = [int(month) for month in months]
        sources = artifact_horizon_sources(model)
        result = np.zeros(len(months))
        inner = [month for month in months if month <= 12 and sources.get(str(month), "curve") == "curve"]
        if inner:
            values = model_correction(short, inner)
            for month, value in zip(inner, values):
                result[months.index(month)] = value
        return result
    bias = getattr(model, "bias_", None)
    if isinstance(model, JointCurve) and bias is not None:
        return np.asarray(bias, dtype=float) @ basis(months, model.spec.get("gap", 4.)).T
    return np.zeros(len(months))


def percent_points(reference_log, parts_log):
    """(reference %, parts in %p, total %) of log growth reference_log + sum(parts_log).

    Returns are not additive in log growth, so the gap between the total and the reference return is shared out
    in proportion to each part's log growth: signs stay, and reference % + sum(parts %p) == total % exactly.
    """
    parts_log = np.asarray(parts_log, dtype=float)
    gap = float(parts_log.sum())
    reference = 100. * expm1(reference_log)
    total = 100. * expm1(reference_log + gap)
    scale = (total - reference) / gap if abs(gap) > 1e-12 else 100. * exp(reference_log)
    return reference, parts_log * scale, total


def regime(index_change_3m, index_change_12m):
    """Market phase of a district index (plan §2-4): 상승, 하락, 반등 (12m down, 3m up), 둔화 (12m up, 3m down)."""
    try:
        short, long = float(index_change_3m), float(index_change_12m)
    except (TypeError, ValueError):
        return None
    if not (np.isfinite(short) and np.isfinite(long)):
        return None
    if long >= 0:
        return "상승" if short >= 0 else "둔화"
    return "반등" if short > 0 else "하락"


# The baseline file --------------------------------------------------------------------------------------------

def baseline_values(frame, features):
    """Median of every feature over ``frame`` (missing values skipped); refuses a feature with no value."""
    medians = {name: float(frame[name].median()) for name in features}
    empty = [name for name, value in medians.items() if not np.isfinite(value)]
    if empty:
        raise ValueError(f"No value to take the median of: {', '.join(empty)}")
    return medians


def baseline_document(model_sha256, model_version, cutoff, medians, source):
    return {"format": BASELINE_FORMAT, "model_sha256": model_sha256, "model_version": model_version,
            "cutoff": str(cutoff), "features": medians, "source": source}


def read_baseline(path, model_sha256, features):
    """The baseline row of ``features`` from a baseline file, only when it was made for this model file."""
    path = Path(path)
    if not path.is_file():
        raise ExplanationUnavailable(f"{path.name} is missing; create it with model_lab.explain_baseline")
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("format") != BASELINE_FORMAT:
        raise ExplanationUnavailable(f"{path.name} has an unknown format")
    if document.get("model_sha256") != model_sha256:
        raise ExplanationUnavailable(f"{path.name} was made for another model file")
    stored = document.get("features") or {}
    if list(stored) != list(features):
        raise ExplanationUnavailable(f"{path.name} does not list the model's features")
    return np.array([stored[name] for name in features], dtype=float)


# Served forecasts ---------------------------------------------------------------------------------------------

def explain_rows(model, rows, baseline):
    """Explanations of model-input rows as the service forecasts them (inference.forecast_many).

    One dict per row: the factors and, per horizon, the baseline forecast, each factor's part and the model
    correction, in log growth and in return percentage points; ``reference_percent`` plus the parts'
    ``percent_points`` equals that horizon's served ``return_percent``. A horizon the row is not served (a sparse
    row's mid group) is left out, as in the forecast.
    """
    from inference import _prepare_rows, forecast_log_offset, run_model, served_horizons
    from model_contract import artifact_horizons

    rows = list(rows)
    if not rows:
        return []
    if getattr(model, "input_kind", "tabular") != "tabular":
        raise ExplanationUnavailable("Only a tabular model can be explained")
    table, _ = _prepare_rows(model, rows)
    groups = factors(model.features)
    horizons = artifact_horizons(model)
    reference, contributions = group_shapley(lambda grid: run_model(model, grid), table, baseline, groups)
    correction = model_correction(model, horizons)
    served = np.asarray(run_model(model, table), dtype=float)
    given = served_horizons(model, [row.get("count12") for row in rows])
    keys = [*((key, label) for key, label, _ in groups), CORRECTION]
    result = []
    for index, row in enumerate(rows):
        items = []
        for position, months in enumerate(horizons):
            if not given[index, position]:
                continue
            offset = forecast_log_offset(row, months)
            reference_log = float(reference[index, position] - correction[position])
            parts = [*contributions[index, :, position], correction[position] + offset]
            if abs(reference_log + sum(parts) - offset - served[index, position]) > SUM_TOLERANCE:
                raise ValueError("Factor contributions do not add up to the forecast")
            reference_pct, parts_pct, total_pct = percent_points(reference_log, parts)
            items.append({
                "months": int(months),
                "return_percent": total_pct,
                "reference_percent": reference_pct,
                "reference_log": reference_log,
                "factors": [{"key": key, "label": label, "log": float(log), "percent_points": float(points)}
                            for (key, label), log, points in zip(keys, parts, parts_pct, strict=True)],
            })
        expanded = expand_row(row)
        result.append({
            "baseline": "training_median",
            "regime": regime(expanded.get("district_apt_index_change_3m"),
                             expanded.get("district_apt_index_change_12m")),
            "horizons": items,
        })
    return result



# The API field (X4) ---------------------------------------------------------------------------------------------

SENTENCE_MIN_POINTS = 0.3       # Smaller parts go into "기타" (plan §2-3).
SENTENCE_MAX = 3
NOTE = "요인 기여도는 예측 모델이 이렇게 판단했다는 설명이며, 원인(인과)을 뜻하지 않습니다."
REGIME_SENTENCES = {
    "상승": "{district} 아파트지수가 최근 3개월·12개월 모두 올라 상승 국면입니다.",
    "하락": "{district} 아파트지수가 최근 3개월·12개월 모두 내려 하락 국면입니다.",
    "반등": "{district} 아파트지수가 12개월로는 내렸지만 최근 3개월은 올라 반등 국면입니다.",
    "둔화": "{district} 아파트지수가 12개월로는 올랐지만 최근 3개월은 내려 둔화 국면입니다.",
}
FACTOR_SENTENCES = {
    "regional": "지역 시장 흐름이 전망을 {points}%p {direction}.",
    "price": "이 단지의 최근 거래가 흐름이 전망을 {points}%p {direction}.",
    "activity": "거래 활동(거래량 변화)이 전망을 {points}%p {direction}.",
    "macro": "금리·거시 여건이 평상시와 달라 시장 전체 전망을 {points}%p {direction}.",
    "complex": "단지 특성(면적·연식 등)이 전망을 {points}%p {direction}.",
    "calendar": "계절·시기 요인이 전망을 {points}%p {direction}.",
    "jeonse": "전세 시장 흐름이 전망을 {points}%p {direction}.",
    "supply": "주택 공급 여건이 전망을 {points}%p {direction}.",
    "sentiment": "시장 심리가 전망을 {points}%p {direction}.",
    "other": "기타 요인이 전망을 {points}%p {direction}.",
    "correction": "모델의 최근 오차 보정이 전망을 {points}%p {direction}.",
}


def sentences(horizon):
    """Rule-based sentences of one horizon (plan §2-3): the baseline forecast, then the two or three largest
    parts of at least SENTENCE_MIN_POINTS, largest first. Only the parts and the row's own regime are named."""
    lines = [f"평상시 시장이라면 {horizon['months']}개월 뒤 {horizon['reference_percent']:+.1f}%로 예상됩니다."]
    large = sorted((f for f in horizon["factors"] if abs(f["percent_points"]) >= SENTENCE_MIN_POINTS),
                   key=lambda f: -abs(f["percent_points"]))[:SENTENCE_MAX]
    for factor in large:
        points = factor["percent_points"]
        lines.append(FACTOR_SENTENCES.get(factor["key"], FACTOR_SENTENCES["other"]).format(
            points=f"{points:+.1f}", direction="올렸습니다" if points > 0 else "낮췄습니다"))
    if not large:
        lines.append("평상시와 크게 다른 요인이 없어 평상시 전망과 비슷합니다.")
    lines.append(f"그래서 예상 변화율은 {horizon['return_percent']:+.1f}%입니다.")
    return lines


def api_explanation(model, row, baseline):
    """The ``explanation`` field of /api/predict for one model-input row (plan X4)."""
    explained = explain_rows(model, [row], baseline)[0]
    district = row["complex_id"].split(" ")[1] if len(row["complex_id"].split(" ")) > 1 else None
    horizons = [{
        "months": item["months"],
        "reference_percent": item["reference_percent"],
        "return_percent": item["return_percent"],
        "factors": [{"key": f["key"], "label": f["label"], "percent_points": f["percent_points"]}
                    for f in item["factors"]],
        "sentences": sentences(item),
    } for item in explained["horizons"]]
    regime_name = explained["regime"]
    return {
        "baseline": explained["baseline"],
        "regime": regime_name,
        "regime_sentence": REGIME_SENTENCES[regime_name].format(district=district or "이 구")
        if regime_name in REGIME_SENTENCES and district else None,
        "horizons": horizons,
        "note": NOTE,
    }
