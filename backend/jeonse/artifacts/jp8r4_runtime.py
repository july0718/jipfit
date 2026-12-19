"""JP8-R4 A_G frozen inference. Months are year * 12 + month - 1, prices in 만원."""
import hashlib
import io
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parents[1] / "jeonse_JP7" / "_deps"))

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd

QS = [10, 25, 50, 75, 90]
FEATURES = ("area q10 q25 q50 q75 q90 n age spread cur n6 n3 trend old gap "
            "band band_n band_trend m sale ratio district_code").split()
CONFIG = {
    "model": "A_G", "quantiles": QS,
    "source_lag": 2, "horizon": [1, 2, 3], "n_min": 3,
    "origin_lags": [8, 5], "half_life_months": 2,
    "transform": "cur * exp(sorted log predictions)",
    "residual": "(y - raw) / cur", "pool": "all contracts",
    "statistic": "inverse weighted empirical CDF, first cumulative >= coverage * total",
    "sign": [-1, -1, 1, 1, 1], "coverage": [.90, .75, .50, .75, .90],
    "adjustment": "raw + cur * signed offset, floor 0, nest outward from Q50",
}


def displayable(x):
    """Return the customer eligibility mask separately from city-wide calibration."""
    district = pd.to_numeric(x.district, errors="coerce")
    return (x.n.ge(CONFIG["n_min"]) & district.notna() & district.ne(11740)
            & x.cur.ge(30000)).fillna(False).to_numpy(dtype=bool)


def load(path, sha256):
    """Deserialize only the bytes verified against a trusted manifest digest."""
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256.lower():
        raise ValueError(f"SHA-256 mismatch: {path}")
    return Runtime(joblib.load(io.BytesIO(data)))


def load_service(path, sha256):
    """The backend must use an independently approved digest and the service asset only."""
    engine = load(path, sha256)
    if engine.role != "service" or engine.fit_month != 2026 * 12 + 1:
        raise ValueError("not the approved service training window")
    return engine


class Runtime:
    displayable = staticmethod(displayable)

    def __init__(self, bundle):
        self.fit_month = bundle["fit_month"]
        self.role = bundle["role"]
        self.models = bundle["models"]
        self.district_code = bundle["district_code"]
        if (bundle["config"] != CONFIG or bundle["features"] != FEATURES
                or self.role not in ("service", "research")
                or type(self.fit_month) is not int or self.fit_month <= 0
                or bundle["label_end"] != self.fit_month - CONFIG["source_lag"]
                or len(self.models) != len(QS)):
            raise ValueError("incompatible JP8-R4 bundle")
        for q, model in zip(QS, self.models):
            if (not isinstance(model, lgb.Booster) or model.feature_name() != FEATURES
                    or model.num_trees() != 40 or model.params.get("objective") != "quantile"
                    or float(model.params.get("alpha", -1)) != q / 100):
                raise ValueError(f"invalid Q{q} booster or model order")

    def raw(self, x):
        """Return ordered prices for one or more issue months without labels."""
        keys = ["m", "district", "apt", "area"]
        if (x.empty or x[keys + ["source", "age", "n", "cur", "sale", "ratio"]].isna().any().any()
                or not pd.api.types.is_integer_dtype(x.m)
                or not x.m.ge(self.fit_month).all()
                or not x.source.eq(x.m - CONFIG["source_lag"]).all()
                or not x.age.between(2, 13).all() or not x.n.ge(CONFIG["n_min"]).all()
                or not x.cur.gt(0).all() or not x.area.gt(0).all()
                or x.duplicated(keys).any()):
            raise ValueError("ineligible unit, duplicate key or invalid feature lag")
        codes = x.district.map(self.district_code)
        if codes.isna().any():
            raise ValueError("unknown district")
        matrix = x.assign(district_code=codes)[FEATURES].astype("float32")
        if (np.isinf(matrix.to_numpy()).any() or matrix.drop(columns=["old", "gap", "band_trend"]).isna().any().any()
                or x.apt.astype(str).str.strip().eq("").any() or not x.ratio.gt(0).all()):
            raise ValueError("missing key, invalid ratio or invalid feature")
        log_q = np.column_stack([model.predict(matrix, num_threads=3) for model in self.models])
        prices = x.cur.to_numpy()[:, None] * np.exp(np.sort(log_q, axis=1))
        if not np.isfinite(prices).all():
            raise ValueError("invalid raw prices")
        return prices

    def offsets(self, t, cal):
        """Use t-8 and t-5 issuances only, with realized contracts from t-7 to t-2."""
        cols = [f"log_{q}" for q in QS]
        if (not isinstance(t, (int, np.integer))
                or not all(pd.api.types.is_integer_dtype(cal[k]) for k in ("m", "ym"))
                or cal[["rid", "m", "ym"]].isna().any().any() or not cal.rid.is_unique):
            raise ValueError("invalid calendar or duplicate contract")
        origins = [t - lag for lag in CONFIG["origin_lags"]]
        cutoff = t - CONFIG["source_lag"]
        if (min(origins) < self.fit_month or set(cal.m) != set(origins)
                or set(cal.ym) != set(range(t - 7, cutoff + 1))
                or not (cal.ym - cal.m).isin(CONFIG["horizon"]).all()):
            raise ValueError("incomplete or unpublished calibration window")
        sample = pd.concat([cal[cal.m == m] for m in origins], ignore_index=True)
        values = sample[["cur", "y", *cols]].to_numpy()
        if (not np.isfinite(values).all() or (values <= 0).any()
                or (np.diff(values[:, 2:], axis=1) < 0).any()):
            raise ValueError("invalid calibration prices")
        residual = (sample.y.to_numpy()[:, None] - sample[cols].to_numpy()) / sample.cur.to_numpy()[:, None]
        weights = np.exp2((sample.ym.to_numpy() - cutoff) / CONFIG["half_life_months"])
        if not np.isfinite(residual).all():
            raise ValueError("invalid residual")
        moves = []
        for r, sign, p in zip(residual.T, CONFIG["sign"], CONFIG["coverage"]):
            scores = np.asarray(r * sign, dtype=float)
            idx = scores.argsort()
            cumulative = weights[idx].cumsum()
            rank = cumulative.searchsorted(p * cumulative[-1])
            moves.append(sign * scores[idx[rank]])
        return np.array(moves)

    def predict(self, x, offsets):
        """Apply one month's signed offsets to all eligible units for that month."""
        move = np.asarray(offsets, dtype=float)
        if move.shape != (5,) or not np.isfinite(move).all() or x.m.nunique() != 1 \
                or not x.m.ge(self.fit_month + max(CONFIG["origin_lags"])).all():
            raise ValueError("expected one issue month and five finite offsets")
        out = np.maximum(self.raw(x) + x.cur.to_numpy()[:, None] * move, 0.)
        out[:, 1] = np.minimum(out[:, 1], out[:, 2])
        out[:, 3] = np.maximum(out[:, 3], out[:, 2])
        out[:, 0] = np.minimum(out[:, 0], out[:, 1])
        out[:, 4] = np.maximum(out[:, 4], out[:, 3])
        if not np.isfinite(out).all() or (out[:, 2] <= 0).any():
            raise ValueError("invalid adjusted prices")
        return out
