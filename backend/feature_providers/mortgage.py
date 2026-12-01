"""Mortgage rate features (plan-model-lab §13-6), from the mortgage columns of macro_raw.csv that
``fetch_macro.py --source ecos`` fills.

As with the other macro values, only a rate published by the anchor's first day is used (merge_asof on the
release date), and a rate more than three reference months old is treated as missing. The current model uses
none of these features. The daily publication passes the macro file it builds the inputs from, to which
refresh.add_daily_mortgage_rates adds the day's ECOS rates; elsewhere (the panel export) the macro_raw.csv
of the backend folder is read.
"""
from pathlib import Path

import numpy as np
import pandas as pd

from feature_registry import FeatureDef
from macro_features import _ordered_releases, load_monthly_macro

MACRO_PATH = Path(__file__).resolve().parent.parent / "macro_raw.csv"
MAX_STALENESS_MONTHS = 3


def _definition(name, unit, description):
    return FeatureDef(name, unit, description, kind="extra", asof="release", missing="nan")


FEATURES = [
    _definition("mortgage_rate", "%", "공표된 예금은행 신규취급액 주택담보대출 가중평균금리"),
    _definition("mortgage_rate_change_3m", "%p", "주택담보대출 금리 3개월 변화"),
    _definition("mortgage_spread", "%p", "주택담보대출 금리 − 기준금리"),
]
# Reference month of the rate used, its release date, and why the rate is missing ("ok" when it is not).
DIAGNOSTICS = ("mortgage_source_month", "mortgage_available_at", "mortgage_missing")


def read_rates(path):
    """One row per reference month with the rate and its release date; None when the file has no rate column."""
    raw = pd.read_csv(path, encoding="utf-8-sig")
    if "mortgage_rate" not in raw:
        return None
    months = pd.to_datetime(raw.reference_month, errors="raise").dt.to_period("M")
    rates = pd.to_numeric(raw.mortgage_rate, errors="raise")
    # Unknown publication dates are assumed conservatively: the last day of the following month.
    assumed = pd.Series((pd.PeriodIndex(months) + 1).to_timestamp(how="end").normalize(), index=raw.index)
    released = assumed
    if "mortgage_rate_available_at" in raw:
        released = pd.to_datetime(raw.mortgage_rate_available_at, errors="raise").fillna(assumed)
    if (rates.notna() & (released < months.dt.to_timestamp())).any():
        raise ValueError("mortgage_rate: release date precedes its reference month")
    table = pd.DataFrame({"rate": rates.to_numpy(float), "released": released.to_numpy()},
                         index=pd.PeriodIndex(months))
    if table.index.duplicated().any():
        raise ValueError("Macro CSV must contain at most one row per reference_month")
    return table.sort_index()


def _latest(values, released, anchor):
    """(value, reference month, release date) of the newest release known on the anchor's first day."""
    source = pd.DataFrame({"value": values.to_numpy(float), "value_available_at": released.to_numpy(),
                           "value_source_month": values.index.astype(str)}).dropna()
    source = _ordered_releases(source, "value")
    known = source[source.value_available_at <= anchor.start_time]
    if known.empty:
        return np.nan, None, None
    row = known.iloc[-1]
    return float(row.value), row.value_source_month, row.value_available_at


def values_at(anchor, path):
    """The three features and their diagnostics for one anchor month."""
    result = dict.fromkeys((d.name for d in FEATURES), np.nan)
    result.update(dict.fromkeys(DIAGNOSTICS, None))
    table = read_rates(path)
    if table is None:
        return {**result, "mortgage_missing": "no_column"}
    table = table.reindex(pd.period_range(table.index.min(), table.index.max(), freq="M"))
    rate, month, released = _latest(table.rate, table.released, anchor)
    if month is None:
        return {**result, "mortgage_missing": "not_published"}
    result.update(mortgage_source_month=month, mortgage_available_at=str(released.date()))
    if anchor.ordinal - pd.Period(month, freq="M").ordinal > MAX_STALENESS_MONTHS:
        return {**result, "mortgage_missing": "stale"}
    change = table.rate - table.rate.shift(3)
    both = pd.concat([table.released, table.released.shift(3)], axis=1).max(axis=1)
    value, change_month, _ = _latest(change, both, anchor)
    if change_month is not None and anchor.ordinal - pd.Period(change_month, freq="M").ordinal \
            <= MAX_STALENESS_MONTHS:
        result["mortgage_rate_change_3m"] = value
    macro, _ = load_monthly_macro(path, [anchor])
    result.update(mortgage_rate=rate, mortgage_spread=rate - float(macro.iloc[0].policy_rate),
                  mortgage_missing="ok")
    return result


def compute(db, keys, anchor, macro_path=None):
    anchor = pd.Period(anchor, freq="M")
    return keys[["complex_id", "area_group"]].assign(**values_at(anchor, macro_path or MACRO_PATH))
