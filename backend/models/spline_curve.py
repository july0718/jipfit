"""Piecewise-linear spline curve recipe for 7-horizon (3m..60m) forecasting (plan-long-horizon §3-4).

Uses bounded piecewise-linear segments over knots (0, 6, 12, 24, 36, 60) with an L2 roughness penalty
on adjacent segment slope differences so long-horizon curves never diverge quadratically.
"""
import numpy as np
import pandas as pd

from feature_registry import CORE_FEATURES
from model_contract import ALL_HORIZONS

KNOTS = (0, 6, 12, 24, 36, 60)


def spline_basis(months, knots=KNOTS):
    """(len(months), len(knots)-1) piecewise-linear basis in years per segment."""
    h = np.asarray(months, dtype=float)[:, None]
    left = np.asarray(knots[:-1], dtype=float)[None, :]
    right = np.asarray(knots[1:], dtype=float)[None, :]
    return np.clip(h, left, right) / 12.0 - left / 12.0


class SplineCurveRecipe:
    input_kind = "tabular"
    packages = ("numpy", "scikit-learn", "joblib")
    default_features = tuple(d.name for d in CORE_FEATURES)

    def __init__(self, spec, features):
        self.spec = dict(spec)
        self.features = list(features)
        self.horizons = tuple(int(h) for h in self.spec.get("horizons", ALL_HORIZONS))
        self.knots = tuple(int(k) for k in self.spec.get("knots", KNOTS))
        self.ridge = float(self.spec.get("ridge", 10.0))
        self.smoothness = float(self.spec.get("smoothness", 25.0))
        self.half_life = float(self.spec.get("half_life", 0.0))

    def _design(self, table):
        x = table[self.features].to_numpy(dtype=float)
        imputed = np.where(np.isfinite(x), x, self._medians)
        scaled = (imputed - self._means) / self._stds
        return np.column_stack([np.ones(len(scaled), dtype=float), scaled])

    def fit(self, table, y, available, cutoff, sequence=None):
        x = table[self.features].to_numpy(dtype=float)
        with np.errstate(all="ignore"):
            medians = np.nanmedian(x, axis=0)
        self._medians = np.where(np.isfinite(medians), medians, 0.0)
        imputed = np.where(np.isfinite(x), x, self._medians)
        self._means = imputed.mean(axis=0)
        stds = imputed.std(axis=0)
        self._stds = np.where(stds > 1e-8, stds, 1.0)

        X = self._design(table)
        n, p = X.shape
        B = spline_basis(self.horizons, self.knots)
        s = B.shape[1]

        cutoff_ord = cutoff.ordinal if hasattr(cutoff, "ordinal") else pd.Period(str(cutoff), freq="M").ordinal
        y = np.asarray(y, dtype=float)
        available = np.asarray(available, dtype=float)

        # Assemble normal equations (X kron B) across mature (row, horizon) observations.
        A = np.zeros((p * s, p * s), dtype=float)
        rhs = np.zeros(p * s, dtype=float)
        for j, h in enumerate(self.horizons):
            mask = np.isfinite(y[:, j]) & (available[:, j] <= cutoff_ord)
            if not mask.any():
                continue
            Xj = X[mask]
            yj = y[mask, j]
            if self.half_life > 0:
                age = np.maximum(0.0, cutoff_ord - available[mask, j])
                w = np.power(0.5, age / self.half_life)
            else:
                w = np.ones(mask.sum(), dtype=float)
            # Balance weight across horizons so short horizons don't drown out long ones.
            w = w / max(float(w.sum()), 1.0)
            bj = B[j]
            Xw = Xj * w[:, None]
            xtx = Xw.T @ Xj
            xty = Xw.T @ yj
            A += np.kron(np.outer(bj, bj), xtx)
            rhs += np.kron(bj, xty)

        # Ridge penalty on non-intercept feature weights + smoothness penalty on adjacent segment slopes.
        reg = np.zeros((p * s, p * s), dtype=float)
        scale = 1.0 / max(len(self.horizons), 1)
        for seg in range(s):
            base = seg * p
            for k in range(1, p):
                reg[base + k, base + k] += self.ridge * scale
            if seg > 0:
                prev = (seg - 1) * p
                for k in range(p):
                    weight = self.smoothness * scale * (0.1 if k == 0 else 1.0)
                    reg[base + k, base + k] += weight
                    reg[prev + k, prev + k] += weight
                    reg[base + k, prev + k] -= weight
                    reg[prev + k, base + k] -= weight

        coef = np.linalg.solve(A + reg + 1e-6 * np.eye(p * s), rhs)
        self._coef = coef.reshape(s, p)  # (segments, features+1)
        return self

    def predict(self, table, months=None, sequence=None):
        months = self.horizons if months is None else tuple(int(m) for m in months)
        X = self._design(table)
        B = spline_basis(months, self.knots)  # (len(months), s)
        # (n, p) @ (p, s) -> (n, s) @ (s, len(months)) -> (n, len(months))
        return (X @ self._coef.T) @ B.T
