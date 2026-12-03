"""W7 (plan-w7-mid24 §B2): the 3/6/12-month joint curve plus a direct 24-month forecast, in one artifact.

The short horizons are a ``joint_curve`` built from the same spec and trained on the same rows: its forecasts are
bit-identical to ``joint_curve`` alone (JointCurve.fit drops the rows whose short targets are all unknown, the rows
only ``y24`` brought in). The 24-month column never extrapolates the curve, whose curvature term diverges past 12
months; it comes from one regressor of its own:

- ``mid_method`` "hgb" (the candidate): ``joint_model.make_head(spec)`` (same engine, iterations, leaves, seed)
  fitted on ``y24`` where m + 26 <= cutoff, with joint_curve's weighting: every origin month the same total weight
  and, with ``half_life``, a time decay on the label's availability month.
- ``mid_method`` "drift" (the baseline): the mean monthly log growth of the 12-month targets known at the cutoff,
  times 24, as compare_models.drift_monthly_rate measures it on the training rows.

The 24-month forecast is given only to the rows the service already predicts (count12 >= 3); a spec that opens the
sparse rows (``eligibility.min_count12`` 1, W5) is refused, because the service needs a finite value per horizon.
"""
import numpy as np
import pandas as pd

from joint_model import available_mask, make_head
from model_contract import MID24_HORIZONS, SHORT_HORIZONS
from models.joint_curve import JointCurveRecipe

MID_METHODS = ("hgb", "drift")
MID_HORIZON = 24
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
        eligibility = self.spec.get("eligibility")
        if eligibility is not None and (not isinstance(eligibility, dict)
                                        or int(eligibility.get("min_count12", 3)) != 3):
            raise ValueError("mid_direct serves only rows with count12 >= 3; it cannot open sparse rows (W5)")
        self.short_ = JointCurveRecipe({k: v for k, v in self.spec.items() if k != "mid_method"}, self.features)
        self.packages = self.short_.packages
        self.mid_ = None
        self.mid_rate_ = None

    @property
    def short_model(self):
        """The 3/6/12-month joint curve (explain.model_correction reads its calibration)."""
        return self.short_

    def fit(self, table, y, available, cutoff, sequence=None):
        y = np.asarray(y, dtype=float)
        available = np.asarray(available)
        if y.shape[1] != len(MID24_HORIZONS) or available.shape != y.shape:
            raise ValueError(f"mid_direct trains on the targets of {MID24_HORIZONS}, got {y.shape[1]} columns")
        short = len(SHORT_HORIZONS)
        self.short_ = self.short_.fit(table, y[:, :short], available[:, :short], cutoff) or self.short_
        cutoff = pd.Period(cutoff, freq="M")
        mask = available_mask(table, y[:, short:], available[:, short:], cutoff)[:, 0]
        self.cutoff_ = str(cutoff)
        self.training_tasks_ = {**self.short_.training_tasks_, str(MID_HORIZON): int(mask.sum())}
        if self.spec.get("mid_method", "hgb") == "drift":
            known12 = available_mask(table, y[:, 2:3], available[:, 2:3], cutoff)[:, 0]
            self.mid_rate_ = float(np.mean(y[known12, 2]) / 12.0) if known12.any() else 0.0
            self.mid_ = None
            return self
        if mask.sum() < MIN_MID_ROWS:
            raise ValueError("Insufficient 24-month training rows")
        rows = table.loc[mask]
        weight = np.ones(len(rows))
        half = self.spec.get("half_life", 48)        # The same default as JointCurve.fit.
        if half:
            age = np.maximum(0, cutoff.ordinal - available[mask, short])
            weight = weight * np.exp2(-age / half)
        # Each origin month gets equal aggregate influence, as in the joint curve.
        weight = weight / rows.groupby("month").month.transform("size").to_numpy()
        self.mid_ = make_head(self.spec).fit(rows[self.features], y[mask, short], sample_weight=weight / weight.mean())
        self.mid_rate_ = None
        return self

    def predict(self, table, months=MID24_HORIZONS, sequence=None):
        months = [int(month) for month in np.atleast_1d(months)]
        unknown = [month for month in months if month not in MID24_HORIZONS]
        if unknown:
            raise ValueError(f"mid_direct forecasts {MID24_HORIZONS} only, not {unknown}")
        result = np.empty((len(table), len(months)))
        if any(month in SHORT_HORIZONS for month in months):
            # Always the whole curve, then pick: a partial request gives the very same numbers.
            values = self.short_.predict(table, list(SHORT_HORIZONS))
            for column, month in enumerate(SHORT_HORIZONS):
                if month in months:
                    result[:, months.index(month)] = values[:, column]
        if MID_HORIZON in months:
            if self.mid_ is not None:
                mid = self.mid_.predict(table[self.features])
            else:
                mid = np.full(len(table), self.mid_rate_ * MID_HORIZON)
            result[:, months.index(MID_HORIZON)] = mid
        return result
