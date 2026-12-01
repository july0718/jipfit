"""Two-stage hierarchical GBDT + Split Conformal Quantile Regression recipe (plan-long-horizon §3-4).

Stage 1: Macro/district-level expected log return path R_hat(m, h) via ridge regression on macro features.
Stage 2: Per-horizon-group (short: 3/6/12, mid: 24/36, long: 48/60) GBDT predicting excess return
         alpha(i, m, h) = y(i, m, h) - R_hat(m, h) for quantiles (0.1, 0.5, 0.9), followed by
         Split Conformal Quantile calibration on the latest 15% of mature training months.

Default engine is scikit-learn HistGradientBoostingRegressor (zero extra dependencies);
spec["engine"] also accepts "lightgbm" or "catboost" when installed from requirements-model.txt.
"""
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from feature_registry import CORE_FEATURES
from model_contract import ALL_HORIZONS, QUANTILES, horizon_group

MACRO_HINTS = (
    "policy_rate", "district_apt_index", "gwangjin_apt_index", "mortgage", "cpi", "term_spread",
    "m2", "housing_csi", "jeonse", "seoul_starts", "metro_starts", "metro_permits", "unsold",
    "district_hh_growth", "time_index", "month_sin", "month_cos",
)


def _make_regressor(engine, quantile, spec):
    max_depth = int(spec.get("max_depth", 5))
    max_iter = int(spec.get("max_iter", 120))
    lr = float(spec.get("learning_rate", 0.05))
    min_leaf = int(spec.get("min_samples_leaf", 20))
    seed = int(spec.get("random_state", 42))
    if engine == "lightgbm":
        import lightgbm as lgb

        return lgb.LGBMRegressor(
            objective="quantile",
            alpha=quantile,
            n_estimators=max_iter,
            learning_rate=lr,
            max_depth=max_depth,
            min_child_samples=min_leaf,
            random_state=seed,
            verbose=-1,
        )
    if engine == "catboost":
        from catboost import CatBoostRegressor

        return CatBoostRegressor(
            loss_function=f"Quantile:alpha={quantile}",
            iterations=max_iter,
            learning_rate=lr,
            depth=min(max_depth, 8),
            random_seed=seed,
            verbose=False,
        )
    return HistGradientBoostingRegressor(
        loss="quantile",
        quantile=quantile,
        max_iter=max_iter,
        learning_rate=lr,
        max_depth=max_depth,
        min_samples_leaf=min_leaf,
        random_state=seed,
    )


class HierarchicalGBMRecipe:
    input_kind = "tabular"
    packages = ("numpy", "scikit-learn", "joblib")
    default_features = tuple(d.name for d in CORE_FEATURES)

    def __init__(self, spec, features):
        self.spec = dict(spec)
        self.features = list(features)
        self.horizons = tuple(int(h) for h in self.spec.get("horizons", ALL_HORIZONS))
        self.quantiles = QUANTILES
        self.engine = str(self.spec.get("engine", "hgb"))
        self.stage1_ridge = float(self.spec.get("stage1_ridge", 20.0))
        self.conformal_alpha = float(self.spec.get("conformal_alpha", 0.2))
        if self.engine == "lightgbm":
            self.packages = (*self.packages, "lightgbm")
        elif self.engine == "catboost":
            self.packages = (*self.packages, "catboost")

    def _stage1_cols(self):
        cols = [f for f in self.features if any(h in f for h in MACRO_HINTS)]
        return cols if cols else self.features[: min(6, len(self.features))]

    def _fit_stage1(self, table, y, mature):
        cols = self._stage1_cols()
        self._s1_cols = cols
        x = table[cols].to_numpy(dtype=float)
        with np.errstate(all="ignore"):
            med = np.nanmedian(x, axis=0)
        self._s1_med = np.where(np.isfinite(med), med, 0.0)
        imp = np.where(np.isfinite(x), x, self._s1_med)
        self._s1_mean = imp.mean(axis=0)
        std = imp.std(axis=0)
        self._s1_std = np.where(std > 1e-8, std, 1.0)
        X = np.column_stack([np.ones(len(imp)), (imp - self._s1_mean) / self._s1_std])

        self._s1_coefs = {}
        p = X.shape[1]
        reg = np.eye(p) * self.stage1_ridge
        reg[0, 0] = 1e-6
        for j, h in enumerate(self.horizons):
            mask = mature[:, j]
            if not mask.any():
                self._s1_coefs[h] = np.zeros(p, dtype=float)
                continue
            Xm, ym = X[mask], y[mask, j]
            self._s1_coefs[h] = np.linalg.solve(Xm.T @ Xm + reg, Xm.T @ ym)

    def _predict_stage1(self, table, months):
        x = table[self._s1_cols].to_numpy(dtype=float)
        imp = np.where(np.isfinite(x), x, self._s1_med)
        X = np.column_stack([np.ones(len(imp)), (imp - self._s1_mean) / self._s1_std])
        out = np.zeros((len(table), len(months)), dtype=float)
        for j, h in enumerate(months):
            out[:, j] = X @ self._s1_coefs[int(h)]
        return out

    def fit(self, table, y, available, cutoff, sequence=None):
        cutoff_ord = cutoff.ordinal if hasattr(cutoff, "ordinal") else pd.Period(str(cutoff), freq="M").ordinal
        y = np.asarray(y, dtype=float)
        available = np.asarray(available, dtype=float)
        mature = np.isfinite(y) & (available <= cutoff_ord)

        self._fit_stage1(table, y, mature)
        s1_pred = self._predict_stage1(table, self.horizons)
        excess = y - s1_pred

        X_full = table[self.features].to_numpy(dtype=float)
        self._models = {}       # (group, q) -> fitted regressor
        self._cqr_delta = {}    # horizon -> float conformal margin

        # Group horizons into short / mid / long and stack (features, horizon_years) for stage 2.
        groups = {}
        for j, h in enumerate(self.horizons):
            groups.setdefault(horizon_group(h), []).append((j, int(h)))

        for gname, members in groups.items():
            # Split mature rows chronologically: earliest 85% fit, latest 15% conformal calibration.
            xs_fit, ys_fit = [], []
            cal_by_h = {}
            for j, h in members:
                idx = np.flatnonzero(mature[:, j])
                if len(idx) == 0:
                    continue
                order = np.argsort(available[idx, j])
                idx = idx[order]
                split = max(1, int(len(idx) * 0.85)) if len(idx) >= 20 else len(idx)
                fit_idx = idx[:split]
                cal_idx = idx[split:] if split < len(idx) else idx
                h_col_fit = np.full((len(fit_idx), 1), h / 12.0, dtype=float)
                xs_fit.append(np.hstack([X_full[fit_idx], h_col_fit]))
                ys_fit.append(excess[fit_idx, j])
                cal_by_h[h] = (cal_idx, j)

            if not xs_fit:
                for q in self.quantiles:
                    self._models[(gname, q)] = None
                for _, h in members:
                    self._cqr_delta[h] = 0.0
                continue

            Xg = np.vstack(xs_fit)
            yg = np.concatenate(ys_fit)
            for q in self.quantiles:
                if len(yg) < 10:
                    self._models[(gname, q)] = float(np.quantile(yg, q))
                else:
                    reg = _make_regressor(self.engine, q, self.spec)
                    reg.fit(Xg, yg)
                    self._models[(gname, q)] = reg

            for _, h in members:
                if h not in cal_by_h:
                    self._cqr_delta[h] = 0.0
                    continue
                cal_idx, j = cal_by_h[h]
                Xc = np.hstack([X_full[cal_idx], np.full((len(cal_idx), 1), h / 12.0, dtype=float)])
                q10 = self._eval_model(self._models[(gname, 0.1)], Xc)
                q90 = self._eval_model(self._models[(gname, 0.9)], Xc)
                scores = np.maximum(q10 - excess[cal_idx, j], excess[cal_idx, j] - q90)
                level = min(1.0, (1.0 - self.conformal_alpha) * (1.0 + 1.0 / max(len(scores), 1)))
                self._cqr_delta[h] = float(np.quantile(scores, level))
        return self

    @staticmethod
    def _eval_model(model, X):
        if model is None:
            return np.zeros(len(X), dtype=float)
        if isinstance(model, float):
            return np.full(len(X), model, dtype=float)
        return np.asarray(model.predict(X), dtype=float)

    def predict_quantiles(self, table, months=None, sequence=None):
        months = self.horizons if months is None else tuple(int(m) for m in months)
        s1 = self._predict_stage1(table, months)
        X_full = table[self.features].to_numpy(dtype=float)
        out = np.zeros((len(table), len(months), 3), dtype=float)
        for j, h in enumerate(months):
            gname = horizon_group(h)
            Xh = np.hstack([X_full, np.full((len(table), 1), h / 12.0, dtype=float)])
            delta = self._cqr_delta.get(int(h), 0.0)
            p10 = s1[:, j] + self._eval_model(self._models.get((gname, 0.1)), Xh) - delta
            p50 = s1[:, j] + self._eval_model(self._models.get((gname, 0.5)), Xh)
            p90 = s1[:, j] + self._eval_model(self._models.get((gname, 0.9)), Xh) + delta
            # Enforce exact monotonicity p10 <= p50 <= p90.
            low = np.minimum(p10, p50)
            high = np.maximum(p90, p50)
            out[:, j, 0] = low
            out[:, j, 1] = p50
            out[:, j, 2] = high
        return out

    def predict(self, table, months=None, sequence=None):
        return self.predict_quantiles(table, months=months, sequence=sequence)[:, :, 1]
