"""W7 & Plan A (plan-w7-mid24 §B2, contract-mid-horizons): the 3/6/12-month joint curve plus direct mid-horizon
forecasts (24 months by default, or 12 and 24 months in Plan A), in one artifact.

The short horizons are a ``joint_curve`` built from the same spec and trained on the short-eligible rows: its
forecasts are bit-identical to ``joint_curve`` alone (JointCurve.fit drops the rows whose short targets are all
unknown, the rows only ``y24`` brought in). The 24-month column never extrapolates the curve, whose curvature term
diverges past 12 months; each horizon in ``mid_horizons`` ([24] or [12, 24]) comes from one regressor of its own:

- ``mid_method`` "hgb" (the candidate): ``joint_model.make_head(spec)`` (same engine, iterations, leaves, seed)
  fitted per horizon h in ``mid_horizons`` on its target where m + h + 2 <= cutoff and the row is mid-eligible
  (masked to NaN beforehand by train_candidate.build_artifact), with joint_curve's weighting: every origin month
  the same total weight and, with ``half_life``, a time decay on the label's availability month.
- ``mid_method`` "drift" (the 24-month baseline): the mean monthly log growth of the mid-eligible 12-month targets
  known at the cutoff, times 24, as compare_models.drift_monthly_rate measures it on the training rows.

``mid12_source`` ("curve" default, or "direct" when 12 is in ``mid_horizons``) chooses which 12-month forecast
``predict()`` serves, recorded in ``horizon_sources``; ``predict_sources()`` exposes both for comparison.
"""
import numpy as np
import pandas as pd

from joint_model import available_mask, make_head
from model_contract import MID24_HORIZONS, MID_DIRECT_KEYS, SHORT_HORIZONS, check_spec, default_horizon_sources
from models.joint_curve import JointCurveRecipe

MID_METHODS = ("hgb", "drift")
DEFAULT_MID_HORIZONS = (24,)
MIN_MID_ROWS = 200


class MidDirectRecipe:
    input_kind = "tabular"
    horizons = MID24_HORIZONS
    quantiles = None
    packages = JointCurveRecipe.packages
    default_features = JointCurveRecipe.default_features

    def __init__(self, spec, features):
        self.spec = dict(spec)
        self.features = list(features)
        method = self.spec.get("mid_method", "hgb")
        if method not in MID_METHODS:
            raise ValueError(f"Unknown mid_method {method!r}; choose {', '.join(MID_METHODS)}")
        check_spec("mid_direct", self.spec)
        short_spec = {k: v for k, v in self.spec.items() if k not in MID_DIRECT_KEYS}
        self.short_ = JointCurveRecipe(short_spec, self.features)
        self.packages = self.short_.packages
        self.mid_models_ = {}
        self.mid_ = None
        self.mid_rate_ = None
        self.direct_tasks_ = {}

    @property
    def short_model(self):
        """The 3/6/12-month joint curve (explain.model_correction reads its calibration)."""
        return self.short_

    @property
    def mid_horizons(self):
        return tuple(int(h) for h in self.spec.get("mid_horizons", DEFAULT_MID_HORIZONS))

    @property
    def horizon_sources(self):
        return default_horizon_sources(self.horizons, self.spec)

    @property
    def fit_target_horizons(self):
        """Target columns fit() expects from train_candidate.build_artifact: (3, 6, 12, 24), plus a 5th mid-masked
        12-month column whenever a direct 12-month regressor or the drift baseline reads mid-eligible y12."""
        if 12 in self.mid_horizons or self.spec.get("mid_method", "hgb") == "drift":
            return (*MID24_HORIZONS, 12)
        return MID24_HORIZONS

    def _mid_models(self):
        models = getattr(self, "mid_models_", None)
        if models is not None:
            return models
        return {24: self.mid_} if getattr(self, "mid_", None) is not None else {}

    def fit(self, table, y, available, cutoff, sequence=None):
        y = np.asarray(y, dtype=float)
        available = np.asarray(available)
        expected_cols = {len(MID24_HORIZONS), len(self.fit_target_horizons)}
        if y.shape[1] not in expected_cols or available.shape != y.shape:
            raise ValueError(f"mid_direct trains on the targets of {MID24_HORIZONS}, got {y.shape[1]} columns")
        short = len(SHORT_HORIZONS)
        self.short_ = self.short_.fit(table, y[:, :short], available[:, :short], cutoff) or self.short_
        cutoff = pd.Period(cutoff, freq="M")
        self.cutoff_ = str(cutoff)
        mid12_col = 4 if y.shape[1] == 5 else 2
        col_for = {12: mid12_col, 24: short}
        mask24 = available_mask(table, y[:, short:short + 1], available[:, short:short + 1], cutoff)[:, 0]
        self.training_tasks_ = {**self.short_.training_tasks_, "24": int(mask24.sum())}
        if self.spec.get("mid_method", "hgb") == "drift":
            known12 = available_mask(table, y[:, mid12_col:mid12_col + 1],
                                     available[:, mid12_col:mid12_col + 1], cutoff)[:, 0]
            self.mid_rate_ = float(np.mean(y[known12, mid12_col]) / 12.0) if known12.any() else 0.0
            self.mid_models_ = {}
            self.mid_ = None
            self.direct_tasks_ = {}
            return self
        half = self.spec.get("half_life", 48)        # The same default as JointCurve.fit.
        self.mid_models_ = {}
        self.direct_tasks_ = {}
        for horizon in self.mid_horizons:
            col = col_for[horizon]
            mask = available_mask(table, y[:, col:col + 1], available[:, col:col + 1], cutoff)[:, 0]
            self.direct_tasks_[str(horizon)] = int(mask.sum())
            if mask.sum() < MIN_MID_ROWS:
                raise ValueError(f"Insufficient {horizon}-month training rows")
            rows = table.loc[mask]
            weight = np.ones(len(rows))
            if half:
                age = np.maximum(0, cutoff.ordinal - available[mask, col])
                weight = weight * np.exp2(-age / half)
            # Each origin month gets equal aggregate influence, as in the joint curve.
            weight = weight / rows.groupby("month").month.transform("size").to_numpy()
            self.mid_models_[horizon] = make_head(self.spec).fit(
                rows[self.features], y[mask, col], sample_weight=weight / weight.mean()
            )
        self.mid_ = self.mid_models_.get(24)
        self.mid_rate_ = None
        return self

    def predict_sources(self, table):
        """Both forecast sources on ``table`` (contract §6-1):
        ``curve`` -> (n, 3) for (3, 6, 12); ``direct`` -> (n, len(mid_horizons)) for ``mid_horizons``."""
        curve = self.short_.predict(table, list(SHORT_HORIZONS))
        models = self._mid_models()
        if models:
            direct = np.column_stack([models[horizon].predict(table[self.features]) for horizon in self.mid_horizons])
        else:
            direct = np.column_stack([np.full(len(table), self.mid_rate_ * horizon) for horizon in self.mid_horizons])
        return {"curve": curve, "direct": direct}

    def predict(self, table, months=MID24_HORIZONS, sequence=None):
        months = [int(month) for month in np.atleast_1d(months)]
        unknown = [month for month in months if month not in self.horizons]
        if unknown:
            raise ValueError(f"mid_direct forecasts {self.horizons} only, not {unknown}")
        sources = self.horizon_sources
        result = np.empty((len(table), len(months)))
        if any(sources[str(month)] == "curve" for month in months):
            # Always the whole curve, then pick: a partial request gives the very same numbers.
            values = self.short_.predict(table, list(SHORT_HORIZONS))
            short_index = {month: column for column, month in enumerate(SHORT_HORIZONS)}
            for out_col, month in enumerate(months):
                if sources[str(month)] == "curve":
                    result[:, out_col] = values[:, short_index[month]]
        models = self._mid_models()
        for out_col, month in enumerate(months):
            if sources[str(month)] != "curve":
                if month in models:
                    mid = models[month].predict(table[self.features])
                else:
                    mid = np.full(len(table), self.mid_rate_ * month)
                result[:, out_col] = mid
        return result
