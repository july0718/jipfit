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
from functools import lru_cache
from math import expm1, exp, factorial
import json
from pathlib import Path

import numpy as np
import pandas as pd

from feature_registry import ALIASES, EXPLAIN_FACTOR_OF, EXPLAIN_FACTORS, OTHER_FACTOR, expand_row
from future_info import future_info
from nearby_places import nearby

BASELINE_FORMAT = 1
BASELINE_FILE = "model_explain_baseline.json"
CORRECTION = ("correction", "모델 보정")
# The same part when the model has no calibration of its own: only the service's reference-price offset is left.
REFERENCE_GAP = ("reference_gap", "기준가 차이")
REFERENCE_GAP_NOTE = "화면의 기준가는 최근 시세로 조정한 값, 예측은 조정 전 가격에서 계산"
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


def training_origin(model, months):
    """{months: (log growth, training rows)} the joint curve starts from before any tree: the weighted mean growth of
    its training rows (recent months weigh more, spec ``half_life``). Horizons not read from a boosted curve are left
    out, so the caller shows the reference without this split."""
    from joint_model import basis
    from model_contract import artifact_horizon_sources

    curve = getattr(model, "short_model", None) or model
    sources = artifact_horizon_sources(model) if curve is not model else {}
    heads = [getattr(curve, "velocity_", None), getattr(curve, "curvature_", None)]
    starts = [0. if head is None else getattr(head, "_baseline_prediction", None) for head in heads]
    if heads[0] is None or any(start is None for start in starts):
        return {}
    months = [int(month) for month in months if month <= 12 and sources.get(str(int(month)), "curve") == "curve"]
    if not months:
        return {}
    growth = basis(months, curve.spec.get("gap", 4.)) @ np.array([float(np.ravel(start)[0]) for start in starts])
    rows = getattr(curve, "training_tasks_", None) or {}
    return {month: (float(value), rows.get(str(month))) for month, value in zip(months, growth)}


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


def read_training_months(path):
    """[first, last] month of the rows behind a baseline file, or None."""
    months = (json.loads(Path(path).read_text(encoding="utf-8")).get("source") or {}).get("months")
    return list(months) if months and len(months) == 2 else None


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
            if correction[position] == 0 and offset != 0:
                items[-1]["factors"][-1]["label"] = REFERENCE_GAP[1]
        expanded = expand_row(row)
        result.append({
            "baseline": "training_median",
            "regime": regime(expanded.get("district_apt_index_change_3m"),
                             expanded.get("district_apt_index_change_12m")),
            "horizons": items,
        })
    return result



# What a factor stands on: its inputs next to their usual (training median) values ---------------------------------

def _signed(value, digits, unit):
    text = f"{value:+.{digits}f}"
    return (text if float(text) else text[1:]) + unit       # "0.0%", never "+0.0%" or "-0.0%".


def _percent(value):
    return _signed(100 * np.expm1(value), 1, "%")


def _rate(value):
    return f"{value:.2f}%"


def _points(value):
    return _signed(value, 2, "%p")


def _count(value):
    return f"{value:,.0f}건"


FACTS = {
    "district_apt_index_change_3m": ("구 매매지수 3개월", _percent),
    "district_apt_index_change_12m": ("구 매매지수 1년", _percent),
    "log_current": ("전용 ㎡당 가격", lambda value: f"{exp(value):,.0f}만 원"),
    "momentum6": ("단지 가격 6개월", _percent),
    "momentum12": ("단지 가격 1년", _percent),
    "count6": ("단지 6개월 거래", _count),
    "count12": ("단지 1년 거래", _count),
    "act_seoul_count3": ("서울 3개월 거래", _count),
    "act_district_count3": ("구 3개월 거래", _count),
    "act_seoul_trend6": ("서울 가격 6개월", _percent),
    "act_district_trend6": ("구 가격 6개월", _percent),
    "act_dong_trend6": ("동네 가격 6개월", _percent),
    "peer_trend6": ("단지 내 다른 면적 6개월", _percent),
    "policy_rate": ("기준금리", _rate),
    "policy_rate_change_3m": ("기준금리 3개월 변화", _points),
    "mortgage_rate": ("주택담보대출 금리", _rate),
    "mortgage_rate_change_3m": ("주택담보대출 금리 3개월 변화", _points),
    "real_mortgage_rate": ("물가를 뺀 대출 금리", _rate),
    "cpi_yoy": ("물가 상승률", lambda value: f"{value:.1f}%"),
    "m2_yoy": ("통화량 증가율", lambda value: f"{value:.1f}%"),
    "housing_csi": ("주택가격전망 지수", lambda value: f"{value:.0f}"),
    "age": ("연식", lambda value: f"{value:.0f}년"),
    "area_group": ("전용면적대", lambda value: f"{value:.0f}㎡"),
}
# The inputs that describe the usual market in the appendix, in reading order.
USUAL = ("district_apt_index_change_12m", "momentum12", "log_current", "mortgage_rate", "cpi_yoy", "age", "area_group")
EVIDENCE_MAX = 2
EVIDENCE_MIN_LOG = 5e-4


def fact_of(feature):
    """(label, formatter) of a model feature, under its current or its legacy name."""
    if feature in FACTS:
        return FACTS[feature]
    legacy = {old: name for name, old in ALIASES}
    return FACTS.get(legacy.get(feature))


def evidence(model, row, baseline, explained):
    """{months: {factor key: [{label, value, usual}]}}: for each factor the inputs that moved this forecast most in the
    factor's own direction. An input's pull is how far the forecast goes when only that input returns to its usual
    value, so it is a reading aid, not a share of the factor."""
    from inference import _prepare_rows, run_model
    from model_contract import artifact_horizons

    table, _ = _prepare_rows(model, [row])
    own = table.iloc[0].to_numpy(float)
    known = [(position, *fact_of(name), EXPLAIN_FACTOR_OF.get(name, OTHER_FACTOR[0]))
             for position, name in enumerate(table.columns) if fact_of(name)]
    if not known:
        return {}
    grid = np.tile(own, (len(known) + 1, 1))
    for line, (position, *_) in enumerate(known, start=1):
        grid[line, position] = baseline[position]
    predicted = np.asarray(run_model(model, pd.DataFrame(grid, columns=table.columns)), dtype=float)
    pulls = predicted[0] - predicted[1:]
    horizons = [int(month) for month in artifact_horizons(model)]
    result = {}
    for item in explained["horizons"]:
        pull = pulls[:, horizons.index(item["months"])]
        found = result[item["months"]] = {}
        for factor in item["factors"]:
            ranked = sorted((-pull[i] * np.sign(factor["log"]), i) for i, fact in enumerate(known)
                            if fact[3] == factor["key"] and np.isfinite(own[fact[0]])
                            and pull[i] * np.sign(factor["log"]) >= EVIDENCE_MIN_LOG)
            facts = [{"label": known[i][1], "value": known[i][2](own[known[i][0]]),
                      "usual": known[i][2](baseline[known[i][0]])} for _, i in ranked[:EVIDENCE_MAX]]
            if facts:
                found[factor["key"]] = facts
    return result


def usual_market(features, baseline):
    """The usual values behind the reference forecast, for the appendix."""
    names = {{old: name for name, old in ALIASES}.get(name, name): position for position, name in enumerate(features)}
    return [{"label": FACTS[name][0], "value": FACTS[name][1](baseline[names[name]])} for name in USUAL if name in names]


# The API field (X4) ---------------------------------------------------------------------------------------------

SENTENCE_MIN_POINTS = 0.3       # Smaller parts are not named (plan §2-3).
SENTENCE_MAX = 3
# Wording: X3 (1구간-작업/X3-설명-문장안.md, 12-17). Edit these tables only, never the code below.
NOTE = "각 수치는 모델이 예상치를 계산할 때 반영한 정도입니다. 실제 집값이 변한 원인을 뜻하지 않습니다."
REFERENCE_HELP = ("평상시 예측은 특정 단지가 아니라, 학습 자료의 가운데 값(중앙값)을 모두 넣은 평범한 단지의 예측입니다. "
                  "그래서 모든 단지에서 같습니다.")
ORIGIN_HELP = ("출발점은 {start}~{end} 서울 실거래에서 실제로 나타난 변화율의 평균입니다. 최근 자료일수록 크게 반영해 "
               "{years}년이 지날 때마다 비중이 절반이 됩니다. 3·6·12개월 변화를 한 곡선으로 함께 맞춘 값이라 단순 평균과는 조금 다릅니다.")
ORIGIN_LIMIT = "상승기가 많이 담긴 평균에서 출발하므로, 시장이 하락으로 돌아서면 실제보다 높게 예측할 수 있습니다."
REGIME_SENTENCES = {
    "상승": "{district} 아파트 매매지수는 최근 3개월과 1년 모두 올랐습니다.",
    "하락": "{district} 아파트 매매지수는 최근 3개월과 1년 모두 내렸습니다.",
    "반등": "{district} 아파트 매매지수는 1년 전보다 낮지만 3개월 전보다 높습니다.",
    "둔화": "{district} 아파트 매매지수는 1년 전보다 높지만 3개월 전보다 낮습니다.",
}
# jeonse, supply and sentiment are factors of other models; W2 never returns them (only the model's own factors
# reach the response, see factors()).
FACTOR_SENTENCES = {
    "regional": "지역 아파트 매매지수의 흐름이 예상치를 {direction}({points}%p).",
    "price": "이 단지의 가격 수준과 최근 가격 흐름이 예상치를 {direction}({points}%p).",
    "activity": "거래량과 주변 단지의 거래 흐름이 예상치를 {direction}({points}%p).",
    "macro": "금리와 경제 지표가 예상치를 {direction}({points}%p).",
    "complex": "면적과 연식 등 단지 특성이 예상치를 {direction}({points}%p).",
    "calendar": "예측 기준월에 따른 계절 요인이 예상치를 {direction}({points}%p).",
    "correction": "모델의 최근 오차를 보정하면서 예상치를 {direction}({points}%p).",
    "reference_gap": "화면의 예측 기준가는 최근 시세에 맞춰 조정한 값이고 이 예측은 조정 전 가격에서 계산해, 두 가격의 차이가 "
                     "예상치를 {direction}({points}%p).",
    "other": "그 밖의 요인이 예상치를 {direction}({points}%p).",
    "jeonse": "전세 시장 흐름이 예상치를 {direction}({points}%p).",
    "supply": "주택 공급 지표가 예상치를 {direction}({points}%p).",
    "sentiment": "시장 심리 지표가 예상치를 {direction}({points}%p).",
}
TOTAL_SENTENCE = "{period} 뒤 예상 변화율은 {percent}%입니다."
REFERENCE_SENTENCE = "평범한 조건의 단지라면 {percent}%로 예상합니다."
QUIET_SENTENCE = "개별 요인이 예상치를 바꾼 폭은 각각 0.3%p 미만입니다."
PARTIAL_SENTENCE = "주요 요인만 보여 드려 합계가 다를 수 있습니다."
SCHOOL_SENTENCE = ("이 단지 주변 학군은 서울 상위권입니다. 학군의 가치는 이미 현재 가격에 반영돼 있어, "
                   "이 예측은 주로 {factor}{josa} 좌우합니다.")
DIRECTIONS = {"up": "올렸습니다", "down": "낮췄습니다"}
PERIODS = {12: "1년", 24: "2년"}          # Other horizons read "{n}개월".
# Placeholders each table may use (test_explain checks every template against them).
SENTENCE_FIELDS = {"REGIME_SENTENCES": {"district"}, "FACTOR_SENTENCES": {"points", "direction"},
                   "TOTAL_SENTENCE": {"period", "percent"}, "REFERENCE_SENTENCE": {"percent"},
                   "QUIET_SENTENCE": set(), "PARTIAL_SENTENCE": set(),
                   "SCHOOL_SENTENCE": {"factor", "josa"}}
SHOWN_POINTS = 0.05             # A part that rounds to 0.0%p is not "left out".


def period(months):
    return PERIODS.get(int(months), f"{int(months)}개월")


def subject_josa(word):
    """이 after a final consonant, 가 after a vowel; 이(가) when the last character is not Hangul."""
    code = ord(word[-1]) - 0xAC00
    if not 0 <= code < 11172:
        return "이(가)"
    return "이" if code % 28 else "가"


def sentences(horizon, school_top=False):
    """Rule-based sentences of one horizon (plan §2-3, X3): the forecast, the model's baseline forecast, then the
    two or three largest parts of at least SENTENCE_MIN_POINTS, largest first, and a line saying the named parts
    do not add up when a visible part was left out. Only the parts and the row's own regime are named.
    ``school_top`` (school_reference.mid_top20) appends the reference line about a top-20% school area, naming the
    part with the largest absolute contribution; it is left out when no part is large (quiet). Nothing else changes."""
    lines = [TOTAL_SENTENCE.format(period=period(horizon["months"]), percent=f"{horizon['return_percent']:+.1f}"),
             REFERENCE_SENTENCE.format(percent=f"{horizon['reference_percent']:+.1f}")]
    ranked = sorted(horizon["factors"], key=lambda f: -abs(f["percent_points"]))
    large = [f for f in ranked if abs(f["percent_points"]) >= SENTENCE_MIN_POINTS][:SENTENCE_MAX]
    for factor in large:
        points = factor["percent_points"]
        key = REFERENCE_GAP[0] if factor["label"] == REFERENCE_GAP[1] else factor["key"]
        lines.append(FACTOR_SENTENCES.get(key, FACTOR_SENTENCES["other"]).format(
            points=f"{points:+.1f}", direction=DIRECTIONS["up" if points > 0 else "down"]))
    if not large:
        lines.append(QUIET_SENTENCE)
    if any(abs(f["percent_points"]) >= SHOWN_POINTS for f in ranked[len(large):]):
        lines.append(PARTIAL_SENTENCE)
    if school_top and large:
        name = LABELS.get(large[0]["key"], large[0]["label"])
        lines.append(SCHOOL_SENTENCE.format(factor=name, josa=subject_josa(name)))
    return lines


@lru_cache(maxsize=1)
def _school_snapshot():
    try:
        return json.loads((Path(__file__).parent / "data/school_reference.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def school_reference(complex_id):
    """Context only. A missing disclosure must not suppress a forecast explanation."""
    data = _school_snapshot()
    item = data.get("complexes", {}).get(complex_id)
    if not item:
        return None
    group = data["groups"][item["school_group"]]
    return {**item, **group, "group_count": len(data["groups"]), "source": data["source"]}


def _origin(origin, reference_percent):
    """The reference forecast in two parts: the mean growth the model starts from, and what usual conditions add."""
    if origin is None:
        return None
    percent = 100. * expm1(origin[0])
    return {"percent": percent, "condition_points": reference_percent - percent, "rows": origin[1]}


def _origin_help(model):
    months = getattr(model, "training_months", None)
    half_life = getattr(getattr(model, "short_model", None) or model, "spec", {}).get("half_life", 48)
    if not months or not half_life:
        return ORIGIN_LIMIT
    return (ORIGIN_HELP.format(start=months[0][:4] + "년", end=months[1][:4] + "년", years=f"{half_life / 12:g}")
            + " " + ORIGIN_LIMIT)


def api_explanation(model, row, baseline):
    """The ``explanation`` field of /api/predict for one model-input row (plan X4)."""
    explained = explain_rows(model, [row], baseline)[0]
    school = school_reference(row["complex_id"])
    school_top = bool(school and school.get("mid_top20"))
    district = row["complex_id"].split(" ")[1] if len(row["complex_id"].split(" ")) > 1 else None
    facts = evidence(model, row, baseline, explained)
    origins = training_origin(model, [item["months"] for item in explained["horizons"]])
    horizons = [{
        "months": item["months"],
        "origin": _origin(origins.get(item["months"]), item["reference_percent"]),
        "reference_percent": item["reference_percent"],
        "return_percent": item["return_percent"],
        "factors": [{"key": f["key"], "label": f["label"], "percent_points": f["percent_points"],
                     "evidence": facts.get(item["months"], {}).get(f["key"], []),
                     **({"note": REFERENCE_GAP_NOTE} if f["label"] == REFERENCE_GAP[1] else {})}
                    for f in item["factors"]],
        "sentences": sentences(item, school_top),
    } for item in explained["horizons"]]
    regime_name = explained["regime"]
    return {
        "baseline": explained["baseline"],
        "regime": regime_name,
        "regime_sentence": REGIME_SENTENCES[regime_name].format(district=district or "이 구")
        if regime_name in REGIME_SENTENCES and district else None,
        "horizons": horizons,
        "reference_help": REFERENCE_HELP,
        "origin_help": _origin_help(model) if origins else None,
        "usual": usual_market(list(model.features), baseline),
        "school_reference": school,
        "future_info": future_info(row["complex_id"]),
        "nearby": nearby(row["complex_id"]),
        "note": NOTE,
    }
