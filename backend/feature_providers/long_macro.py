"""Long-horizon macro, real rate, liquidity, and district valuation features (plan-long-horizon §2-3).

All series strictly filter `available_at <= anchor 1st`. Reads from PostgreSQL table
`district_monthly_indicators` (if present) or fallback `backend/macro_extra.csv` (if present).
"""
from functools import partial
import math
from pathlib import Path
import numpy as np
import pandas as pd

from districts import DISTRICTS
from feature_providers import mortgage as mortgage_provider
from feature_registry import FeatureDef
import macro_series

ROOT = Path(__file__).resolve().resolve().parent.parent
AUDIT_INDEX_PATH = ROOT / "seoul_audit_indexes.csv"
DISTRICT_NAME_TO_CODE = {name: code for code, name in DISTRICTS.items()}


def _definition(name, unit, description):
    return FeatureDef(name, unit, description, kind="extra", asof="release", missing="nan")


FEATURES = [
    _definition("cpi_yoy", "%", "소비자물가지수 전년동월비 상승률"),
    _definition("cpi_change_36m", "%", "소비자물가지수 36개월 누적 상승률"),
    _definition("real_mortgage_rate", "%p", "주택담보대출 금리에서 CPI 전년동월비를 뺀 실질 금리"),
    _definition("term_spread", "%p", "국고채 10년물과 3년물 금리차"),
    _definition("m2_yoy", "%", "광의통화(M2) 전년동월비 증가율"),
    _definition("housing_csi", "pt", "소비자동향조사 주택가격전망CSI"),
    _definition("district_jeonse_index_change_12m", "log", "자치구 아파트 전세가격지수 12개월 로그 변화율"),
    _definition("district_sale_to_jeonse_gap", "log", "자치구 매매가격지수 대비 전세가격지수 상대 괴리율"),
    _definition("district_hh_growth_12m", "%", "자치구 주민등록 세대수 전년동월비 증감률"),
]
DIAGNOSTICS = ("long_macro_missing",)


def _empty(keys, reason):
    result = keys[["complex_id", "area_group"]].reset_index(drop=True)
    for definition in FEATURES:
        result[definition.name] = np.nan
    return result.assign(long_macro_missing=reason)


def _district_code(complex_id):
    parts = str(complex_id).split(" ")
    if len(parts) > 1:
        return DISTRICT_NAME_TO_CODE.get(parts[1])
    return None


def _series_asof(rows, district, metric, start_date):
    found = {
        ym: float(val)
        for d, ym, m, val, avail in rows
        if d == district and m == metric and avail <= start_date and val is not None and math.isfinite(float(val))
    }
    return dict(sorted(found.items()))


def _pct_change(series, lag):
    if not series:
        return np.nan
    months = list(series)
    latest = months[-1]
    prev = str(pd.Period(latest, freq="M") - lag)
    if prev not in series or series[prev] <= 0:
        return np.nan
    return float((series[latest] / series[prev] - 1.0) * 100.0)


def _log_change(series, lag):
    if not series:
        return np.nan
    months = list(series)
    latest = months[-1]
    prev = str(pd.Period(latest, freq="M") - lag)
    if prev not in series or series[prev] <= 0 or series[latest] <= 0:
        return np.nan
    return float(math.log(series[latest] / series[prev]))


def _load_sale_indexes(path=AUDIT_INDEX_PATH):
    if not Path(path).exists():
        return {}
    return sale_index_series(pd.read_csv(path, encoding="utf-8-sig"))


def sale_index_series(df):
    if "reference_month" not in df.columns:
        return {}
    out = {}
    months = df["reference_month"].astype(str).str[:7].tolist()
    for code in DISTRICTS:
        if code in df.columns:
            out[code] = {
                ym: float(val)
                for ym, val in zip(months, df[code])
                if pd.notna(val) and float(val) > 0
            }
    return out


def compute_frame(indicator_rows, keys, anchor, *, macro_path=None, sale_indexes=None):
    anchor_period = pd.Period(anchor, freq="M")
    start = anchor_period.start_time.date()
    if not indicator_rows:
        return _empty(keys, "no_source")

    cpi = _series_asof(indicator_rows, "KR", "cpi", start)
    ktb3y = _series_asof(indicator_rows, "KR", "ktb3y", start)
    ktb10y = _series_asof(indicator_rows, "KR", "ktb10y", start)
    m2 = _series_asof(indicator_rows, "KR", "m2", start)
    csi = _series_asof(indicator_rows, "KR", "housing_csi", start)

    cpi_yoy = _pct_change(cpi, 12)
    cpi_36m = _pct_change(cpi, 36)
    m2_yoy = _pct_change(m2, 12)
    csi_val = list(csi.values())[-1] if csi else np.nan
    term_spread = np.nan
    if ktb3y and ktb10y:
        common = sorted(set(ktb3y) & set(ktb10y))
        if common:
            term_spread = float(ktb10y[common[-1]] - ktb3y[common[-1]])

    mort = mortgage_provider.values_at(anchor_period, macro_path or mortgage_provider.MACRO_PATH)
    mort_rate = mort.get("mortgage_rate", np.nan)
    real_mort = (
        float(mort_rate - cpi_yoy)
        if isinstance(mort_rate, (int, float)) and math.isfinite(mort_rate) and math.isfinite(cpi_yoy)
        else np.nan
    )

    if sale_indexes is None:
        sale_indexes = _load_sale_indexes()
    # Sale index is available at next month 15th -> latest released month by anchor 1st is anchor - 2.
    max_sale_ym = str(anchor_period - 2)

    jeonse_chg = {}
    sale_jeonse_gap = {}
    hh_growth = {}
    for code in DISTRICTS:
        js = _series_asof(indicator_rows, code, "jeonse_index", start)
        jeonse_chg[code] = _log_change(js, 12)
        if js and code in sale_indexes:
            avail_sale = {ym: v for ym, v in sale_indexes[code].items() if ym <= max_sale_ym}
            common = sorted(set(js) & set(avail_sale))
            if common:
                ym = common[-1]
                sale_jeonse_gap[code] = float(math.log(avail_sale[ym] / js[ym]))
            else:
                sale_jeonse_gap[code] = np.nan
        else:
            sale_jeonse_gap[code] = np.nan
        hh = _series_asof(indicator_rows, code, "households", start)
        hh_growth[code] = _pct_change(hh, 12)

    result = keys[["complex_id", "area_group"]].reset_index(drop=True)
    codes = [_district_code(cid) for cid in result.complex_id]
    result["cpi_yoy"] = cpi_yoy
    result["cpi_change_36m"] = cpi_36m
    result["real_mortgage_rate"] = real_mort
    result["term_spread"] = term_spread
    result["m2_yoy"] = m2_yoy
    result["housing_csi"] = csi_val
    result["district_jeonse_index_change_12m"] = [jeonse_chg.get(c, np.nan) for c in codes]
    result["district_sale_to_jeonse_gap"] = [sale_jeonse_gap.get(c, np.nan) for c in codes]
    result["district_hh_growth_12m"] = [hh_growth.get(c, np.nan) for c in codes]
    result["long_macro_missing"] = "ok"
    return result


def _with_csv_fallback(rows):
    if rows is None and macro_series.DEFAULT_CSV.exists():
        return macro_series.read_csv(macro_series.DEFAULT_CSV)
    return rows


def prepare_panel(db, keys, *, sale_indexes=None, indicator_rows):
    rows = _with_csv_fallback(indicator_rows)
    if sale_indexes is None and rows:
        sale_indexes = _load_sale_indexes()
    return partial(compute_frame, rows, sale_indexes=sale_indexes)


def compute(db, keys, anchor, macro_path=None):
    return compute_frame(_with_csv_fallback(macro_series.read_indicators(db)), keys, anchor, macro_path=macro_path)
