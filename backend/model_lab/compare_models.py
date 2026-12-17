"""Judge a candidate against a baseline on the same rows of one panel (plan-model-lab §7, §13-1).

    python -m model_lab.compare_models --panel DIR --folds all \\
        --baseline-dir candidates/joint_curve --candidate-dir candidates/x \\
        [--extra-features x.csv] [--include-sparse] --output reports/x

Each directory holds one ``<recipe>-<cutoff>.joblib`` per fold (train_candidate --folds). A verdict needs
every fold. Every run adds a line to model_lab/holdout-ledger.csv, which is committed with the pull request.
"""
import argparse
import csv
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

import numpy as np
import pandas as pd

from feature_registry import add_aliases, leak_warnings
from indexed_reference import uses_indexed_reference
from inference import feature_table, predict_panel, predict_quantiles_panel
from joint_model import HORIZONS
from model_contract import (CURRENT_JOINT_CURVE_SPEC, CURRENT_MID24_BASELINE_SPEC, MID24_HORIZONS, SAME_MODEL_KEYS,
                            SHORT_GROUP_MAX, SHORT_HORIZONS, artifact_format, artifact_horizon_sources,
                            artifact_horizons, artifact_quantiles, load_artifact, model_version)
from model_lab.folds import ALL_FOLDS, FOLDS, REGRESSION, SELECTION, SHORT_FOLDS, fold_path, folds_for_horizons, select_folds
from model_lab.panel import file_sha256, load_panel, rejected_rows, with_extra, write_json

LEDGER = Path(__file__).resolve().with_name("holdout-ledger.csv")
LEDGER_COLUMNS = ("run_at", "candidate_sha256", "recipe", "folds", "result")
COMBINED = "selection"          # The pooled rows of the selection folds, next to the folds themselves.
REPRODUCTION_TOLERANCE_PP = 1e-3
MAE_LIMIT_PP = 0.5              # No fold and horizon may lose more than this (short).
LONG_CAGR_BIAS_LIMIT_PP = 2.5   # Mid/long annualized |Bias| limit (%p/yr).
LONG_CAGR_MAE_LIMIT_PP = 0.75   # Mid/long per-fold annualized MAE worsening limit (%p/yr).
COVERAGE_RANGE = (70.0, 90.0)   # Empirical 80% quantile coverage acceptable range.
DISTRICT_ALERT_PP = 1.0
SPARSE_MAE_RATIO = 1.5          # A candidate that opens sparse rows: their MAE <= this x the served rows' MAE,
SPARSE_MIN_ROWS = 100           # on at least this many rows with a known target (plan-model-improvement W5).
COUNT_BINS = ("3-5", "6-12", "13+")
BREAKDOWNS = {"summary": [], "district": ["district"], "month": ["month"], "count12": ["count12_bin"],
              "price_band": ["price_band"], "last_trade_band": ["last_trade_band"], "built_band": ["built_band"]}
REFERENCES = ("original", "indexed")      # The current price the predicted growth is applied to.
CURVE12_MODEL = "candidate_curve12"
DIRECT12_MODEL = "candidate_direct12"


def _is_short_group(horizon):
    return int(horizon) <= SHORT_GROUP_MAX


def _unwrapped_mid_direct(artifact):
    """The underlying model when ``artifact`` is (or wraps) a mid_direct candidate with 12 in mid_horizons."""
    model = artifact.get("model") if isinstance(artifact, dict) else artifact
    spec = (artifact.get("spec") if isinstance(artifact, dict) else None) or getattr(model, "spec", None) or {}
    if "base_spec" in spec:
        spec = spec["base_spec"] or {}
        model = getattr(model, "base", model)
    mid_horizons = spec.get("mid_horizons")
    if not isinstance(mid_horizons, (list, tuple)) or 12 not in mid_horizons:
        return None
    if not callable(getattr(model, "predict_sources", None)):
        model = getattr(model, "base", None)        # A wrapper (conformal) handed in as a model.
        if not callable(getattr(model, "predict_sources", None)):
            return None
    return model


def mid12_predictions_for(artifact, frame, missing):
    """{CURVE12_MODEL: (n,), DIRECT12_MODEL: (n,)} 12-month log growths, or None when 12 is not in mid_horizons."""
    model = _unwrapped_mid_direct(artifact)
    if model is None:
        return None
    usable = ~rejected_rows(frame, model.features, missing)
    curve12 = np.full(len(frame), np.nan)
    direct12 = np.full(len(frame), np.nan)
    if usable.any():
        panel = add_aliases(frame.loc[usable])
        sources = model.predict_sources(feature_table(model, panel))
        curve_idx = list(SHORT_HORIZONS).index(12)
        direct_idx = list(model.mid_horizons).index(12)
        curve12[usable] = np.asarray(sources["curve"], dtype=float)[:, curve_idx]
        direct12[usable] = np.asarray(sources["direct"], dtype=float)[:, direct_idx]
    return {CURVE12_MODEL: curve12, DIRECT12_MODEL: direct12}


def fold_rows(frame, fold, eligible=True):
    """Row positions of the fold's test months: the rows the service predicts, or the sparse ones."""
    return np.flatnonzero(frame.month.between(fold.first, fold.last).to_numpy()
                          & (frame.eligible.to_numpy(bool) == eligible))


def drift_monthly_rate(frame, cutoff):
    """Mean monthly log growth rate from mature 12-month training rows prior to cutoff."""
    cutoff_p = pd.Period(cutoff, freq="M")
    months = pd.PeriodIndex(frame.month.astype(str), freq="M").asi8
    y12 = frame["y12"].to_numpy(float)
    mature = np.isfinite(y12) & (months + 12 + 2 <= cutoff_p.ordinal)
    if "eligible" in frame:
        mature &= frame.eligible.to_numpy(bool)
    if not mature.any():
        return 0.0
    return float(np.mean(y12[mature]) / 12.0)


def predictions_for(artifact, frame, sequences, missing):
    """Log growth per row; NaN where the model has no required value."""
    model = artifact["model"]
    horizons = artifact_horizons(artifact)
    usable = ~rejected_rows(frame, model.features, missing) if hasattr(model, "input_kind") else \
        np.ones(len(frame), dtype=bool)
    result = np.full((len(frame), len(horizons)), np.nan)
    if usable.any():
        batch = sequences.take(usable) if getattr(model, "input_kind", "tabular") == "sequence" else None
        result[usable] = predict_panel(model, frame.loc[usable], batch, require_finite=False)
    return result


def quantiles_for(artifact, frame, sequences, missing):
    """(n, len(horizons), 3) quantile log growths or None if the artifact has no quantiles."""
    model = artifact["model"]
    if not callable(getattr(model, "predict_quantiles", None)) or getattr(model, "quantiles", None) is None:
        return None
    horizons = artifact_horizons(artifact)
    usable = ~rejected_rows(frame, model.features, missing) if hasattr(model, "input_kind") else \
        np.ones(len(frame), dtype=bool)
    result = np.full((len(frame), len(horizons), 3), np.nan)
    if usable.any():
        batch = sequences.take(usable) if getattr(model, "input_kind", "tabular") == "sequence" else None
        q = predict_quantiles_panel(model, frame.loc[usable], batch)
        if q is not None:
            result[usable] = q
    return result


def score_rows(frame, predictions, fold, *, horizons=HORIZONS, panel_asof=None, drift_rate=None,
               candidate_quantiles=None, extra_horizon_predictions=None):
    """One error per scored row, horizon and model; and per horizon the rows left out.

    Besides the error columns every row carries complex_id, area_group, dong, count12 and the log-return
    ``y`` and ``prediction`` (used by predictions.parquet and the decomposition; no CSV table groups on them).

    A row is scored when its target is known by the effective as-of month and every model gives a finite value.
    """
    short_asof = pd.Period(fold.asof, freq="M")
    long_asof = pd.Period(panel_asof, freq="M") if panel_asof is not None else short_asof
    months = pd.PeriodIndex(frame.month, freq="M").asi8
    count12 = frame.count12.to_numpy(float)
    bins = np.select([count12 <= 5, count12 <= 12], COUNT_BINS[:2], COUNT_BINS[2])
    predictions = {**predictions, "flat": np.zeros((len(frame), len(horizons)))}
    if drift_rate is not None:
        predictions["drift"] = np.tile(np.array([drift_rate * int(h) for h in horizons], dtype=float), (len(frame), 1))
    identity = {column: (frame[column].to_numpy() if column in frame else np.full(len(frame), None, dtype=object))
                for column in ("complex_id", "area_group", "dong")}
    parts, excluded = [], {}
    for j, horizon in enumerate(horizons):
        h_int = int(horizon)
        target_col = f"y{h_int}"
        if target_col not in frame:
            continue
        asof = short_asof if h_int <= 12 else long_asof
        y = frame[target_col].to_numpy(float)
        known = np.isfinite(y) & (months + h_int + 2 <= asof.ordinal)
        if h_int > 12 and not known.any():
            continue
        extra_models = (extra_horizon_predictions or {}).get(h_int) or {}
        answered = np.logical_and.reduce([np.isfinite(p[:, j]) for p in predictions.values()]
                                         + [np.isfinite(vec) for vec in extra_models.values()])
        scored = known & answered
        if not scored.any():
            if h_int > 12:
                continue
            raise ValueError(f"{fold.name}: no row to score for {h_int} months")
        excluded[str(h_int)] = {
            "known": int(known.sum()), "scored": int(scored.sum()),
            "unanswered": {name: int((known & ~np.isfinite(p[:, j])).sum())
                           for name, p in predictions.items() if name not in ("flat", "drift")}}
        actual = 100 * np.expm1(y[scored])
        actual_cagr = 100 * (np.exp(y[scored] * (12.0 / h_int)) - 1.0)
        area, original, reference = price_inputs(frame, h_int)
        realized = area[scored] * np.exp(original[scored] + y[scored])
        model_vectors = [*((name, p[:, j]) for name, p in predictions.items()), *extra_models.items()]
        for name, vec in model_vectors:
            predicted = 100 * np.expm1(vec[scored])
            predicted_cagr = 100 * (np.exp(vec[scored] * (12.0 / h_int)) - 1.0)
            prices = {}
            for label, current in zip(REFERENCES, (original, reference)):
                error = np.abs(area[scored] * np.exp(current[scored] + vec[scored]) - realized)
                prices[f"price_error_{label}"] = error
                prices[f"price_rate_{label}"] = 100 * error / realized
            covered = np.full(int(scored.sum()), np.nan)
            if name == "candidate" and candidate_quantiles is not None:
                q10 = candidate_quantiles[scored, j, 0]
                q90 = candidate_quantiles[scored, j, 2]
                covered = ((y[scored] >= q10) & (y[scored] <= q90)).astype(float)
            parts.append(pd.DataFrame({
                "fold": fold.name, "horizon": h_int, "model": name,
                "district": frame.district.to_numpy()[scored], "month": frame.month.to_numpy()[scored],
                "count12_bin": bins[scored],
                **{column: values[scored] for column, values in identity.items()},
                "count12": count12[scored], "y": y[scored], "prediction": vec[scored],
                **{band: frame[band].to_numpy()[scored]
                   for band in ("price_band", "last_trade_band", "built_band")},
                "error": predicted - actual, "cagr_error": predicted_cagr - actual_cagr,
                "covered_80": covered, "hit": np.sign(predicted) == np.sign(actual), **prices}))
    return pd.concat(parts, ignore_index=True), excluded


def price_inputs(frame, horizon):
    """(area, log_current, indexed reference as the service applies it) of panel rows for one horizon."""
    area = frame.representative_area.to_numpy(float)
    original = frame.log_current.to_numpy(float)
    indexed = frame.indexed_log_current.to_numpy(float)
    indexed = np.where(np.isfinite(indexed), indexed, original)
    corrected = np.array([uses_indexed_reference(code, int(horizon)) for code in frame.district])
    return area, original, np.where(corrected, indexed, original)


def sparse_rows(frame, predictions, fold, horizons=HORIZONS):
    """One row per sparse test row a model predicts on the short group (3/6m): whether its target is known, and its
    errors."""
    asof = pd.Period(fold.asof, freq="M")
    months = pd.PeriodIndex(frame.month, freq="M").asi8
    parts = []
    for j, horizon in enumerate(horizons):
        h_int = int(horizon)
        if not _is_short_group(h_int):
            continue
        y = frame[f"y{h_int}"].to_numpy(float)
        known = np.isfinite(y) & (months + h_int + 2 <= asof.ordinal)
        area, original, reference = price_inputs(frame, h_int)
        realized = area * np.exp(original + y)
        for name, prediction in predictions.items():
            answered = np.isfinite(prediction[:, j])
            scored = known & answered
            price = area[scored] * np.exp(reference[scored] + prediction[scored, j])
            error = np.full(len(frame), np.nan)
            error[scored] = 100 * (np.expm1(prediction[scored, j]) - np.expm1(y[scored]))
            price_error = np.full(len(frame), np.nan)
            price_error[scored] = np.abs(price - realized[scored])
            parts.append(pd.DataFrame({
                "fold": fold.name, "horizon": h_int, "model": name, "known": scored,
                "error": error, "price_error": price_error,
                "price_rate": 100 * price_error / realized})[answered])
    if not parts:
        return pd.DataFrame(columns=["fold", "horizon", "model", "known", "error", "price_error", "price_rate"])
    return pd.concat(parts, ignore_index=True)


def sparse_table(rows):
    """Per fold, horizon and model: predictions given, the share with a known target, and the errors."""
    rows = with_pooled_selection(rows).assign(absolute=lambda r: r.error.abs())
    table = rows.groupby(["fold", "horizon", "model"], as_index=False).agg(
        predicted=("known", "size"), with_target=("known", "sum"), mae_pp=("absolute", "mean"),
        bias_pp=("error", "mean"), price_mae_manwon=("price_error", "mean"), price_ape_pct=("price_rate", "mean"))
    table.insert(5, "target_rate_pct", 100 * table.with_target / table.predicted)
    return table


def sparse_verdict(sparse, summary, horizons):
    """Whether sparse rows may be opened (plan-model-improvement W5, contract §6-1), per short-group horizon (3, 6m)
    on the pooled selection folds: enough rows with a known target, the candidate's sparse MAE within SPARSE_MAE_RATIO
    of its MAE on the served rows, and the same sign of Bias as on the served rows (zero counts as either sign)."""
    sparse = sparse.set_index(["fold", "horizon", "model"]) if sparse is not None else None
    summary = summary.set_index(["fold", "horizon", "model"])
    items = {}
    for horizon in (int(h) for h in horizons if _is_short_group(h)):
        key = (COMBINED, horizon, "candidate")
        if sparse is None or key not in sparse.index or key not in summary.index:
            items[str(horizon)] = {"with_target": 0, "ok": False}
            continue
        rare, normal = sparse.loc[key], summary.loc[key]
        with_target = int(rare.with_target)
        rows_ok = with_target >= SPARSE_MIN_ROWS
        mae_ok = bool(rare.mae_pp <= SPARSE_MAE_RATIO * normal.mae_pp)
        bias_ok = bool(np.sign(rare.bias_pp) * np.sign(normal.bias_pp) >= 0)
        items[str(horizon)] = {
            "with_target": with_target, "sparse_mae_pp": float(rare.mae_pp), "mae_pp": float(normal.mae_pp),
            "sparse_bias_pp": float(rare.bias_pp), "bias_pp": float(normal.bias_pp),
            "rows_ok": bool(rows_ok), "mae_ok": mae_ok, "bias_ok": bias_ok,
            "ok": bool(rows_ok and mae_ok and bias_ok)}
    return {"passed": bool(items) and all(item["ok"] for item in items.values()),
            "mae_ratio_limit": SPARSE_MAE_RATIO, "min_rows": SPARSE_MIN_ROWS, "horizons": items}


def with_pooled_selection(rows):
    """The rows, followed by those of the selection folds again as fold ``selection``."""
    selection = {fold.name for fold in ALL_FOLDS if fold.role == SELECTION}
    pooled = rows[rows.fold.isin(selection)].assign(fold=COMBINED)
    return pd.concat([rows, pooled], ignore_index=True)


def price_table(rows, keys=()):
    """The 2 x 2 price decomposition (§13-4): {baseline, candidate} returns x {original, index-corrected}
    reference. The index correction covers what the service corrects (uses_indexed_reference)."""
    rows = with_pooled_selection(rows)
    rows = rows[rows.model.isin(("baseline", "candidate"))].rename(columns={"model": "returns"})
    parts = []
    for label in REFERENCES:
        grouped = rows.groupby(["fold", *keys, "horizon", "returns"], as_index=False).agg(
            n=(f"price_error_{label}", "size"), price_mae_manwon=(f"price_error_{label}", "mean"),
            price_ape_pct=(f"price_rate_{label}", "mean"))
        grouped.insert(len(keys) + 3, "reference", label)
        parts.append(grouped)
    return pd.concat(parts, ignore_index=True).sort_values(
        ["fold", *keys, "horizon", "returns", "reference"], ignore_index=True)


def metric_tables(rows):
    """One table per breakdown, per fold; the selection folds are also pooled as fold ``selection``.

    In a breakdown, ``share`` is the group's part of the fold's sample and ``bias_contribution_pp`` its part of
    the fold's Bias (group Bias x share); the contributions of a breakdown add up to the summary Bias."""
    rows = with_pooled_selection(rows)
    has_cagr = "cagr_error" in rows
    has_cov = "covered_80" in rows and rows.covered_80.notna().any()
    extra_cols = {"absolute": rows.error.abs(), "square": rows.error ** 2}
    if has_cagr:
        extra_cols["cagr_abs"] = rows.cagr_error.abs()
    rows = rows.assign(**extra_cols)
    tables = {}
    for table, keys in BREAKDOWNS.items():
        agg = dict(
            n=("error", "size"), mae_pp=("absolute", "mean"), bias_pp=("error", "mean"),
            rmse_pp=("square", "mean"), direction_pct=("hit", "mean"),
        )
        if has_cagr:
            agg["cagr_mae_pp"] = ("cagr_abs", "mean")
            agg["cagr_bias_pp"] = ("cagr_error", "mean")
        if has_cov:
            agg["coverage_80_pct"] = ("covered_80", "mean")
        grouped = rows.groupby(["fold", *keys, "horizon", "model"], as_index=False, observed=True).agg(**agg)
        grouped["rmse_pp"] = np.sqrt(grouped.rmse_pp)
        grouped["direction_pct"] *= 100
        if has_cov:
            grouped["coverage_80_pct"] *= 100
        if keys:
            grouped["share"] = grouped.n / grouped.groupby(["fold", "horizon", "model"]).n.transform("sum")
            grouped["bias_contribution_pp"] = grouped.bias_pp * grouped.share
        tables[table] = grouped
    return tables


def fold_bias_mean(summary, model, horizon, names):
    """Mean over the named folds of the per-fold |Bias| of a model at one horizon; None without folds."""
    values = [abs(float(summary.loc[(name, horizon, model)].bias_pp)) for name in names
              if (name, horizon, model) in summary.index]
    return float(np.mean(values)) if values else None


def selection_names(summary, folds=None):
    """Names of the selection folds (of ``folds`` if given) that the summary holds."""
    wanted = {fold.name for fold in ALL_FOLDS if fold.role == SELECTION}
    if folds is not None:
        wanted &= {fold.name for fold in folds}
    present = set(summary.index.get_level_values("fold"))
    return [fold.name for fold in ALL_FOLDS if fold.name in wanted and fold.name in present]


def regression_bias(summary, horizons=(3, 6, 12)):
    """{horizon: {fold, baseline, candidate, change_pp}}: the regression fold's Bias per horizon (reported, not
    judged). ``change_pp`` is the candidate Bias minus the baseline Bias (signed)."""
    out = {}
    for fold in ALL_FOLDS:
        if fold.role != REGRESSION:
            continue
        for horizon in horizons:
            key = (fold.name, int(horizon))
            if (*key, "candidate") in summary.index and (*key, "baseline") in summary.index:
                base = float(summary.loc[(*key, "baseline")].bias_pp)
                cand = float(summary.loc[(*key, "candidate")].bias_pp)
                out[str(int(horizon))] = {"fold": fold.name, "baseline": base, "candidate": cand,
                                          "change_pp": cand - base}
    return out


def short_coverage(summary, short_h, folds, quantiles_declared):
    """{horizon: {combined, folds, ok}}: the 80% interval coverage of the short horizons, or None when the
    candidate gives no interval. Each finite value (pooled selection, and each fold that has one) must lie in
    COVERAGE_RANGE; an artifact that declares quantiles must have scored at least one."""
    has_column = "coverage_80_pct" in summary.columns
    if not has_column and not quantiles_declared:
        return None

    def finite(key):
        if not has_column or key not in summary.index:
            return None
        value = summary.loc[key].coverage_80_pct
        return float(value) if np.isfinite(value) else None

    def inside(value):
        return COVERAGE_RANGE[0] <= value <= COVERAGE_RANGE[1]

    report = {}
    for horizon in short_h:
        combined = finite((COMBINED, horizon, "candidate"))
        by_fold = {fold.name: finite((fold.name, horizon, "candidate")) for fold in folds}
        by_fold = {name: value for name, value in by_fold.items() if value is not None}
        scored = ([combined] if combined is not None else []) + list(by_fold.values())
        ok = all(inside(value) for value in scored) and (bool(scored) or not quantiles_declared)
        report[str(horizon)] = {"combined": combined, "folds": by_fold, "ok": bool(ok)}
    if not any(item["combined"] is not None or item["folds"] for item in report.values()) and not quantiles_declared:
        return None     # No interval anywhere: a model without quantiles is not judged on them.
    return report


def judge(tables, *, horizons=HORIZONS, folds=None, quantiles_declared=None):
    """The verdict fixed before looking (§13-1, plan-long-horizon §3-3, plan-model-env §4-1):
    Short horizons (3, 6, 12m):
      1. selection folds: every horizon's pooled MAE is no worse than baseline, and the mean over the selection
         folds of the per-fold |Bias| is no worse than baseline's (the pooled |Bias| is reported, not judged);
      2. each selection fold: no horizon's MAE is worse by more than 0.5%p;
      3. the regression fold: the same 0.5%p limit; its Bias change per horizon is reported (regression_bias),
         not judged.
      With mid horizons (an 8-fold comparison), rules 2-3 judge only the short folds F2021-F2025, as when W3 was
      approved: the short values are the served model's, and the long folds F2018-F2020 only re-judge them. Those
      items stay in ``folds`` with ``"judged": false`` (decision 12-17, 1구간 model record).
    7. when the candidate gives intervals (short horizons too): 70% <= coverage_80_pct <= 90% pooled and in every
       fold that scored one (``coverage`` in the verdict); an artifact declaring quantiles must have scored some.
    Mid/long horizons (24, 36, 48, 60m, when present):
      4. pooled selection: candidate MAE <= baseline, flat, and drift; |cagr_bias_pp| <= 2.5%p/yr;
      5. each mature selection fold: cagr_mae worsening <= 0.75%p/yr;
      6. when quantile coverage is present: 70% <= coverage_80_pct <= 90%.
    """
    folds = list(folds_for_horizons(horizons)) if folds is None else list(folds)
    summary = tables["summary"].set_index(["fold", "horizon", "model"])
    combined, limits, bias_report = {}, [], {}
    short_h = [int(h) for h in horizons if int(h) <= 12]
    long_h = [int(h) for h in horizons if int(h) > 12]
    names = selection_names(summary, folds)

    for horizon in short_h:
        candidate = summary.loc[(COMBINED, horizon, "candidate")]
        baseline = summary.loc[(COMBINED, horizon, "baseline")]
        cand_mean = fold_bias_mean(summary, "candidate", horizon, names)
        base_mean = fold_bias_mean(summary, "baseline", horizon, names)
        combined[str(horizon)] = {"mae_ok": bool(candidate.mae_pp <= baseline.mae_pp),
                                  "bias_ok": bool(cand_mean is not None and cand_mean <= base_mean)}
        bias_report[str(horizon)] = {
            "fold_mean_abs_bias_baseline": base_mean, "fold_mean_abs_bias_candidate": cand_mean,
            "pooled_abs_bias_baseline": abs(float(baseline.bias_pp)),
            "pooled_abs_bias_candidate": abs(float(candidate.bias_pp))}
    short_judged = {fold.name for fold in SHORT_FOLDS} if long_h else None
    for fold in folds:
        for horizon in short_h:
            if (fold.name, horizon, "candidate") not in summary.index:
                continue
            change = float(summary.loc[(fold.name, horizon, "candidate")].mae_pp
                           - summary.loc[(fold.name, horizon, "baseline")].mae_pp)
            item = {"fold": fold.name, "role": fold.role, "horizon": int(horizon),
                    "mae_change_pp": change, "ok": bool(change <= MAE_LIMIT_PP)}
            if short_judged is not None and fold.name not in short_judged:
                item["judged"] = False
            limits.append(item)
    judged = [item for item in limits if item.get("judged", True)]

    rules = {
        "selection_combined": all(all(checks.values()) for checks in combined.values()),
        "selection_folds": all(item["ok"] for item in judged if item["role"] == SELECTION),
        "regression_fold": all(item["ok"] for item in judged if item["role"] == REGRESSION),
    }

    short_cover = short_coverage(summary, short_h, folds, quantiles_declared) if short_h else None
    if short_cover is not None:
        rules["quantile_coverage"] = all(item["ok"] for item in short_cover.values())

    if long_h:
        long_checks = {}
        long_fold_ok = True
        coverage_ok = True
        for horizon in long_h:
            if (COMBINED, horizon, "candidate") not in summary.index:
                continue
            cand = summary.loc[(COMBINED, horizon, "candidate")]
            base = summary.loc[(COMBINED, horizon, "baseline")]
            flat_mae = float(summary.loc[(COMBINED, horizon, "flat")].mae_pp) if (COMBINED, horizon, "flat") in summary.index else np.inf
            drift_mae = float(summary.loc[(COMBINED, horizon, "drift")].mae_pp) if (COMBINED, horizon, "drift") in summary.index else np.inf
            cagr_bias = abs(float(cand.cagr_bias_pp)) if "cagr_bias_pp" in cand.index else 0.0
            long_checks[str(horizon)] = {
                "mae_vs_baseline": bool(cand.mae_pp <= base.mae_pp),
                "mae_vs_flat": bool(cand.mae_pp <= flat_mae),
                "mae_vs_drift": bool(cand.mae_pp <= drift_mae),
                "cagr_bias_ok": bool(cagr_bias <= LONG_CAGR_BIAS_LIMIT_PP),
            }
            if "coverage_80_pct" in cand.index and np.isfinite(cand.coverage_80_pct):
                if not (COVERAGE_RANGE[0] <= float(cand.coverage_80_pct) <= COVERAGE_RANGE[1]):
                    coverage_ok = False
            for fold in folds:
                if fold.role != SELECTION or (fold.name, horizon, "candidate") not in summary.index:
                    continue
                c_row = summary.loc[(fold.name, horizon, "candidate")]
                b_row = summary.loc[(fold.name, horizon, "baseline")]
                delta = float(c_row.cagr_mae_pp - b_row.cagr_mae_pp) if "cagr_mae_pp" in c_row.index else 0.0
                if delta > LONG_CAGR_MAE_LIMIT_PP:
                    long_fold_ok = False
        rules["long_selection_combined"] = all(all(v.values()) for v in long_checks.values()) if long_checks else False
        rules["long_selection_folds"] = long_fold_ok
        rules["quantile_coverage"] = coverage_ok and rules.get("quantile_coverage", True)
        combined.update(long_checks)

    district = tables["district"].query("fold == @COMBINED").pivot(
        index=["district", "horizon"], columns="model", values="mae_pp")
    change = district.candidate - district.baseline
    worse = [{"district": code, "horizon": int(horizon), "mae_change_pp": float(value)}
             for (code, horizon), value in change[change > DISTRICT_ALERT_PP].items()]
    return {"passed": all(rules.values()), "rules": rules, "combined": combined, "folds": limits,
            "selection_bias": bias_report, "regression_bias": regression_bias(summary, short_h),
            "coverage": short_cover, "worse_districts": worse}


def judge_mid12(tables, *, folds=None, served="curve"):
    """Judge a candidate's direct 12-month forecast (candidate_direct12) against its curve 12-month forecast
    (candidate_curve12) on the 2-3 rules (contract §6-1, §6-2). Returns None when those models are absent."""
    summary = tables["summary"].set_index(["fold", "horizon", "model"])
    if (COMBINED, 12, DIRECT12_MODEL) not in summary.index or (COMBINED, 12, CURVE12_MODEL) not in summary.index:
        return None
    folds = list(FOLDS) if folds is None else list(folds)
    names = selection_names(summary, folds)
    direct = summary.loc[(COMBINED, 12, DIRECT12_MODEL)]
    curve = summary.loc[(COMBINED, 12, CURVE12_MODEL)]
    direct_mae = float(direct.mae_pp)
    curve_mae = float(curve.mae_pp)
    direct_bias = fold_bias_mean(summary, DIRECT12_MODEL, 12, names)
    curve_bias = fold_bias_mean(summary, CURVE12_MODEL, 12, names)
    mae_ok = bool(direct_mae <= curve_mae)
    bias_ok = bool(direct_bias is not None and curve_bias is not None and direct_bias <= curve_bias)
    fold_items = []
    for fold in folds:
        if (fold.name, 12, DIRECT12_MODEL) not in summary.index \
                or (fold.name, 12, CURVE12_MODEL) not in summary.index:
            continue
        change = float(summary.loc[(fold.name, 12, DIRECT12_MODEL)].mae_pp
                       - summary.loc[(fold.name, 12, CURVE12_MODEL)].mae_pp)
        fold_items.append({
            "fold": fold.name, "role": fold.role,
            "mae_change_pp": change, "ok": bool(change <= MAE_LIMIT_PP),
        })
    rules = {
        "selection_combined": bool(mae_ok and bias_ok),
        "selection_folds": all(item["ok"] for item in fold_items if item["role"] == SELECTION),
        "regression_fold": all(item["ok"] for item in fold_items if item["role"] == REGRESSION),
    }
    return {
        "passed": all(rules.values()),
        "served": str(served),
        "rules": rules,
        "combined": {
            "mae_ok": mae_ok,
            "bias_ok": bias_ok,
            "mae_pp_direct": direct_mae,
            "mae_pp_curve": curve_mae,
            "fold_mean_abs_bias_direct": direct_bias,
            "fold_mean_abs_bias_curve": curve_bias,
        },
        "folds": fold_items,
    }


def json_records(table):
    """Rows as dicts with None for missing values (e.g. the 80% coverage of models without quantiles)."""
    return [{key: (None if isinstance(value, float) and not np.isfinite(value) else value)
             for key, value in row.items()} for row in table.to_dict("records")]


def headline(tables):
    """The report's first line: the 12-month per-fold |Bias| mean (the judged figure), then the MAE changes."""
    summary = tables["summary"].set_index(["fold", "horizon", "model"])
    present = list(dict.fromkeys(tables["summary"].fold))
    names = selection_names(summary) or [name for name in present if name != COMBINED]
    parts = []
    before = fold_bias_mean(summary, "baseline", 12, names)
    after = fold_bias_mean(summary, "candidate", 12, names)
    if before is not None and after is not None:
        parts.append(f"12개월 회차별 |Bias| 평균: 기준 {before:.3f}%p → 후보 {after:.3f}%p")

    def mae_change(fold):
        changes = [f"{summary.loc[(fold, h, 'candidate')].mae_pp - summary.loc[(fold, h, 'baseline')].mae_pp:+.2f}"
                   for h in (3, 6, 12) if (fold, h, "candidate") in summary.index]
        return "/".join(changes) if len(changes) == 3 else None

    pooled = mae_change(COMBINED)
    if pooled:
        parts.append(f"선정 합산 MAE 3/6/12: Δ{pooled}%p")
    regression = mae_change("F2025")
    if regression:
        parts.append(f"F2025 MAE Δ{regression}%p")
    return " · ".join(parts)


def decomposition_table(rows):
    """Per fold, horizon and model: n, MAE, Bias and how much of the squared error is common to a group.

    ``share_district_month`` / ``share_seoul_month``: the part of the sum of squared errors that the (district x
    month) / (month) group means explain; ``mae_left_*``: the MAE once those means are removed (an oracle bound).
    Same definition as jipfit-model-lab/experiments/m0_decompose.py."""
    out = []
    for (fold, horizon, model), group in rows.groupby(["fold", "horizon", "model"], sort=False):
        error = group.error.to_numpy(float)
        sse = float((error ** 2).sum())
        item = {"fold": fold, "horizon": int(horizon), "model": model, "n": int(len(group)),
                "mae_pp": float(np.abs(error).mean()), "bias_pp": float(error.mean())}
        for label, keys in (("district_month", ["district", "month"]), ("seoul_month", ["month"])):
            mean = group.groupby(keys).error.transform("mean").to_numpy(float)
            item[f"share_{label}"] = float((mean ** 2).sum() / sse) if sse > 0 else float("nan")
            item[f"mae_left_{label}"] = float(np.abs(error - mean).mean())
        out.append(item)
    return pd.DataFrame(out)


def selection_common_share(decomposition, folds=None):
    """{horizon: {model: mean over the selection folds of share_district_month}}."""
    names = {fold.name for fold in ALL_FOLDS if fold.role == SELECTION}
    if folds is not None:
        names &= set(folds)
    table = decomposition[decomposition.fold.isin(names)]
    grouped = table.groupby(["horizon", "model"]).share_district_month.mean()
    result = {}
    for (horizon, model), value in grouped.items():
        result.setdefault(str(int(horizon)), {})[model] = float(value) if np.isfinite(value) else None
    return result


PREDICTION_COLUMNS = ("fold", "horizon", "model", "complex_id", "area_group", "month", "district", "dong",
                      "count12", "y", "prediction")


def reproduction(manifest, rows_by_fold):
    """Each fold baseline's own errors against the figures recorded when the panel was exported."""
    recorded = (manifest.get("baseline") or {}).get("folds", {})
    folds = {}
    for name, rows in rows_by_fold.items():
        if name not in recorded:
            continue
        found = rows[rows.model == "baseline"].assign(absolute=lambda r: r.error.abs()) \
            .groupby("horizon").absolute.mean()
        folds[name] = {str(item["horizon"]): {
            "manifest_mae_pp": item["mae_pp"], "measured_mae_pp": float(found[item["horizon"]]),
            "difference_pp": float(found[item["horizon"]] - item["mae_pp"])}
            for item in recorded[name]["metrics"]}
    if not folds:
        return None
    matches = all(abs(item["difference_pp"]) <= REPRODUCTION_TOLERANCE_PP
                  for horizons in folds.values() for item in horizons.values())
    return {"matches": matches, "tolerance_pp": REPRODUCTION_TOLERANCE_PP, "folds": folds}


def describe(path, artifact):
    return {"file": Path(path).name, "sha256": file_sha256(path), "model_version": model_version(artifact),
            "recipe": artifact.get("recipe"), "format": artifact_format(artifact),
            "cutoff": str(artifact["cutoff"])}


def load_folds(directory, folds, side):
    """{fold name: (path, artifact)}: one artifact per fold, all of the same model."""
    found = {}
    for fold in folds:
        path = fold_path(Path(directory), fold)
        artifact = load_artifact(path)
        if str(artifact["cutoff"]) != fold.cutoff:
            raise ValueError(f"The {side} artifact {path.name} has cutoff {artifact['cutoff']}; "
                             f"fold {fold.name} needs {fold.cutoff}")
        found[fold.name] = (path, artifact)
    first = next(iter(found.values()))[1]
    for name, (_, artifact) in found.items():
        different = [key for key in SAME_MODEL_KEYS if artifact.get(key) != first.get(key)]
        if different:
            raise ValueError(f"The {side} folds differ in {', '.join(different)} ({name}): "
                             "one model is judged across all folds")
    return found


def digest(artifacts):
    """One hash naming the whole set of fold artifacts."""
    lines = [f"{name}:{file_sha256(path)}" for name, (path, _) in artifacts.items()]
    return sha256("\n".join(lines).encode()).hexdigest()


def append_ledger(path, row):
    path = Path(path)
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=LEDGER_COLUMNS)
        if new:
            writer.writeheader()
        writer.writerow(row)


def compare(panel_directory, folds, baseline_dir, candidate_dir, output, extra_path=None, ledger=LEDGER,
            include_sparse=False, save_predictions=False):
    """Write the CSVs and report.json into ``output``; return the report.

    decomposition.csv is always written; predictions.parquet (every scored row, log returns) only on request."""
    folds = select_folds(folds) if isinstance(folds, str) else list(folds)
    output = Path(output)
    if (output / "report.json").exists():
        raise ValueError(f"Choose a new report directory: {output} already holds a report")
    sides = {"baseline": load_folds(baseline_dir, folds, "baseline"),
             "candidate": load_folds(candidate_dir, folds, "candidate")}
    panel = load_panel(panel_directory)
    late = [fold.name for fold in folds if panel.asof < pd.Period(fold.asof, freq="M")]
    if late:
        raise ValueError(f"The panel ({panel.asof}) ends before the as-of month of {', '.join(late)}")
    frame, extras = with_extra(panel, extra_path)

    first = next(iter(sides["candidate"].values()))[1]
    horizons = artifact_horizons(first)
    baseline_first = next(iter(sides["baseline"].values()))[1]
    baseline_horizons = artifact_horizons(baseline_first)
    if baseline_horizons != horizons:
        raise ValueError(f"Baseline horizons {baseline_horizons} differ from candidate horizons {horizons}")

    warnings = list(extras.warnings)
    has_mid12 = _unwrapped_mid_direct(first) is not None
    rows_by_fold, own_rows, excluded, sparse = {}, {}, {}, []
    for fold in folds:
        drift = drift_monthly_rate(frame, fold.cutoff)
        if include_sparse:
            positions = fold_rows(frame, fold, eligible=False)
            if len(positions):
                test = frame.iloc[positions].reset_index(drop=True)
                sparse.append(sparse_rows(test, {
                    side: predictions_for(artifacts[fold.name][1], test, panel.sequences.take(positions),
                                          extras.missing)
                    for side, artifacts in sides.items()}, fold, horizons=horizons))
            else:
                warnings.append(f"{fold.name}: 희소 면적군 행이 없음")
        positions = fold_rows(frame, fold)
        test = frame.iloc[positions].reset_index(drop=True)
        sequences = panel.sequences.take(positions)
        predictions = {side: predictions_for(artifacts[fold.name][1], test, sequences, extras.missing)
                       for side, artifacts in sides.items()}
        cand_q = quantiles_for(sides["candidate"][fold.name][1], test, sequences, extras.missing)
        extra_12 = mid12_predictions_for(sides["candidate"][fold.name][1], test, extras.missing) if has_mid12 else None
        rows_by_fold[fold.name], excluded[fold.name] = score_rows(
            test, predictions, fold, horizons=horizons, panel_asof=panel.asof, drift_rate=drift,
            candidate_quantiles=cand_q, extra_horizon_predictions={12: extra_12} if extra_12 is not None else None,
        )
        # Reproduction looks at every row the baseline answers, whatever the candidate leaves out.
        own_rows[fold.name], _ = score_rows(
            test, {"baseline": predictions["baseline"]}, fold, horizons=horizons, panel_asof=panel.asof
        )
        for horizon, counts in excluded[fold.name].items():
            for side, count in counts["unanswered"].items():
                if count:
                    warnings.append(f"{fold.name} {horizon}개월: {side}이(가) 값을 내지 못한 {count}행을 "
                                    "모든 모델의 비교에서 제외")
    scored = pd.concat(rows_by_fold.values(), ignore_index=True)
    tables = metric_tables(scored)
    decomposition = decomposition_table(scored)
    prices = {"price": price_table(scored), "price_by_band": price_table(scored, ("price_band",))}

    used = [name for name in first["model"].features if name in extras.missing]
    for fold in folds:
        warnings += [f"{fold.name} {text}" for text in leak_warnings(frame, used, fold.cutoff)]
    blockers = []       # A warning that also stops promotion (promote_model.check_artifacts).

    def block(text):
        warnings.append(text)
        blockers.append(text)

    for side, artifacts in sides.items():
        trained = {artifact.get("panel", {}).get("sha256") for _, artifact in artifacts.values()}
        if trained - {None, panel.sha256}:
            block(f"{side}은(는) 다른 패널로 학습한 산출물")
        if any(artifact.get("panel", {}).get("training_exclusions") is False for _, artifact in artifacts.values()):
            block(f"{side}은(는) 학습 제외를 적용하지 않은 패널로 학습함 (승격 불가)")
    if not panel.training_exclusions:
        block("학습 제외를 적용하지 않은 비교용 패널에서 평가")
    required_folds = folds_for_horizons(horizons)
    full_folds = {fold.name for fold in folds} == {fold.name for fold in required_folds}
    verdict = (
        judge(tables, horizons=horizons, folds=required_folds,
              quantiles_declared=artifact_quantiles(first) is not None)
        if full_folds
        else None
    )
    mid12 = (
        judge_mid12(tables, folds=required_folds, served=artifact_horizon_sources(first).get("12", "curve"))
        if has_mid12 and full_folds
        else None
    )
    repeated = reproduction(panel.manifest, own_rows)
    baseline = next(iter(sides["baseline"].values()))[1]
    # A (3, 6, 12, 24) candidate is held against B24_drift: the current joint curve plus the 24-month drift.
    expected_spec = CURRENT_MID24_BASELINE_SPEC if tuple(horizons) == MID24_HORIZONS else CURRENT_JOINT_CURVE_SPEC
    if baseline.get("spec", getattr(baseline["model"], "spec", None)) != expected_spec:
        block("기준선이 현행 JointCurve spec이 아님" if expected_spec is CURRENT_JOINT_CURVE_SPEC
              else "기준선이 현행 24개월 기준(B24_drift: 현행 JointCurve + drift) spec이 아님")
    recorded = (panel.manifest.get("baseline") or {}).get("folds", {})
    # The export records the current recipe on the short-horizon folds only; the long folds (F2018..F2020) of
    # a 24-month comparison are not reproduced, the core folds still check that the baseline is the current one.
    unrecorded = [fold.name for fold in folds if fold.name not in recorded and fold.group != "long"]
    if unrecorded:
        block(f"패널에 기준 성능 기록이 없어 재현을 확인하지 못한 회차: {', '.join(unrecorded)}")
    if repeated and not repeated["matches"]:
        block("기준선 MAE가 패널 기록과 다름")
    sparse_frame = sparse_table(pd.concat(sparse, ignore_index=True)) if sparse else None
    report = {
        "headline": headline(tables),
        "folds": [fold.name for fold in folds],
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "panel": panel.info,
        **{side: {name: describe(path, artifact) for name, (path, artifact) in artifacts.items()}
           for side, artifacts in sides.items()},
        "candidate_digest": digest(sides["candidate"]),
        "metrics": json_records(tables["summary"]), "rows": excluded, "verdict": verdict,
        "regression_bias": regression_bias(tables["summary"].set_index(["fold", "horizon", "model"])),
        "selection_common_share": selection_common_share(decomposition, {fold.name for fold in folds}),
        "baseline_reproduction": repeated, "warnings": warnings, "blockers": blockers,
        **({"mid12_verdict": mid12} if mid12 is not None else {}),
        **({"sparse_verdict": sparse_verdict(sparse_frame, tables["summary"], horizons)} if include_sparse else {}),
    }
    output.mkdir(parents=True, exist_ok=True)
    tables = {**tables, **prices}
    if sparse_frame is not None:    # Reported apart: sparse rows are never part of the judged sample.
        tables["sparse"] = sparse_frame
    for name, table in tables.items():
        table.to_csv(output / f"{name}.csv", index=False)
    decomposition.to_csv(output / "decomposition.csv", index=False)
    if save_predictions:
        stored = scored.loc[:, list(PREDICTION_COLUMNS)].assign(month=lambda r: r.month.astype(str))
        for column in ("complex_id", "area_group", "dong"):
            stored[column] = stored[column].map(
                lambda v: None if v is None or (isinstance(v, float) and np.isnan(v)) else str(v))
        stored.to_parquet(output / "predictions.parquet", index=False)
    write_json(output / "report.json", report)
    result = "-" if verdict is None else "pass" if verdict["passed"] else "fail"
    append_ledger(ledger, {"run_at": report["run_at"], "candidate_sha256": report["candidate_digest"],
                           "recipe": first.get("recipe") or "format1", "folds": ";".join(report["folds"]),
                           "result": result})
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--panel", required=True, type=Path)
    parser.add_argument("--folds", default="all", help="selection, regression, all or F2023,F2025")
    parser.add_argument("--baseline-dir", required=True, type=Path)
    parser.add_argument("--candidate-dir", required=True, type=Path)
    parser.add_argument("--extra-features", type=Path)
    parser.add_argument("--include-sparse", action="store_true",
                        help="Also report the sparsely traded rows (sparse.csv); never judged")
    parser.add_argument("--save-predictions", action="store_true",
                        help="Also write predictions.parquet (one row per fold, horizon, model, scored row)")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    report = compare(args.panel, args.folds, args.baseline_dir, args.candidate_dir, args.output,
                     args.extra_features, ledger=LEDGER, include_sparse=args.include_sparse,
                     save_predictions=args.save_predictions)
    print(report["headline"])
    print(pd.DataFrame(report["metrics"]).round(3).to_string(index=False))
    for warning in report["warnings"]:
        print(f"경고: {warning}")
    if report["baseline_reproduction"]:
        state = "통과" if report["baseline_reproduction"]["matches"] else "실패"
        print(f"기준선 재현 확인: {state}")
    if report["verdict"]:
        print(f"판정: {'합격' if report['verdict']['passed'] else '불합격'} {report['verdict']['rules']}")
        for item in report["verdict"]["worse_districts"]:
            print(f"  선정 합산 MAE 1%p 초과 악화: {item['district']} {item['horizon']}개월 "
                  f"(+{item['mae_change_pp']:.3f}%p)")
    else:
        print("판정 없음: 모든 회차를 실행해야 판정합니다.")
    print(f"Saved {args.output}")


if __name__ == "__main__":
    main()
