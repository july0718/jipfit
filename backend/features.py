"""Build the current forecast inputs from PostgreSQL transaction history."""
import numpy as np
import pandas as pd

from macro_features import MACRO_FEATURES, load_monthly_macro
from indexed_reference import indexed_log_current, published_index


def input_month_range(anchor):
    """Return (first_period, last_period) = (anchor - 19, anchor - 2) for model inputs."""
    last = anchor - 2
    return last - 17, last


def is_in_input_window(month, anchor):
    first, last = input_month_range(anchor)
    return first <= month <= last


def valid_trades(rows, dates):
    """Rows the training data keeps: built by the contract year, with a positive area and price."""
    return rows.built.between(1, dates.dt.year) & rows.area.gt(0) & rows.price_manwon.gt(0)


def monthly_ppm(trades):
    """Median price per ㎡ of each (complex, area group), one column per contract month."""
    return trades.groupby(["complex_id", "area_group", "period"]).ppm.median().unstack("period")


def target_ppm(monthly, end):
    """Realized price per ㎡ of the target ending in ``end``: the median of its three monthly medians."""
    return monthly.reindex(columns=pd.period_range(end - 2, end, freq="M")).median(axis=1)


def horizon_target_ppm(monthly, origin, horizon, index_series=None):
    """Realized price per ㎡ for (origin, horizon):
    - h <= 12: 3-month window [m+h-2, m+h] median (identical to target_ppm).
    - h > 12 (24, 36, 48, 60): 6-month window [m+h-5, m+h] aligned to m+h via district index.
    """
    end = origin + int(horizon)
    if int(horizon) <= 12:
        return target_ppm(monthly, end)
    window = pd.period_range(end - 5, end, freq="M")
    sub = monthly.reindex(columns=window)
    if index_series is not None and end in index_series.index:
        end_idx = float(index_series.loc[end])
        if np.isfinite(end_idx) and end_idx > 0:
            ratios = pd.Series(
                [end_idx / float(index_series.loc[m])
                 if m in index_series.index and np.isfinite(index_series.loc[m]) and float(index_series.loc[m]) > 0
                 else np.nan
                 for m in window],
                index=window,
            )
            sub = sub.mul(ratios, axis=1)
    return sub.median(axis=1)


def window_monthly(trades, anchor):
    """The anchor's input months and the monthly aggregates of their trades per (complex, area group)."""
    trades = trades.copy()
    trades["month"] = pd.to_datetime(trades.contract_date).dt.to_period("M")
    trades["ppm"] = trades.price_manwon.astype(float) / trades.area.astype(float)
    trades["area"] = trades.area.astype(float)
    first_period, last = input_month_range(anchor)
    periods = pd.period_range(first_period, last, freq="M")
    recent = trades[trades.month.between(periods[0], last)]
    monthly = recent.groupby(["complex_id", "area_group", "month"]).agg(
        ppm=("ppm", "median"), count=("ppm", "size"), area=("area", "median"),
        floor=("floor", "median"), built=("built", "first"))
    return periods, monthly


MIN_COUNT12 = 3     # Fewer trades in the last 12 months give no model input.


def input_eligibility(trades, anchor):
    """Why each (complex, area group) that traded in the input window has, or lacks, a model input.

    The aggregation and the two rules are those of build_inputs: reason is ``ok``, ``count_lt3``,
    ``no_recent_price`` (no trade in the last six months) or ``both``.
    """
    periods, monthly = window_monthly(trades, anchor)
    columns = ["complex_id", "area_group", "month", "count12", "has_recent_price", "reason"]
    if monthly.empty:
        return pd.DataFrame(columns=columns)
    table = monthly[["ppm", "count"]].unstack(level=2)
    count12 = table["count"].reindex(columns=periods[-12:]).fillna(0).sum(axis=1)
    recent = table["ppm"].reindex(columns=periods[-6:]).notna().any(axis=1)
    enough = count12 >= MIN_COUNT12
    reason = np.select([enough & recent, ~enough & recent, enough & ~recent],
                       ["ok", "count_lt3", "no_recent_price"], "both")
    return pd.DataFrame({
        "complex_id": table.index.get_level_values(0), "area_group": table.index.get_level_values(1).astype(int),
        "month": str(anchor), "count12": count12.to_numpy(int), "has_recent_price": recent.to_numpy(bool),
        "reason": reason}, columns=columns)


def build_inputs(trades, anchor, macro_path, min_count12=MIN_COUNT12):
    """The model inputs of ``anchor``. The service publishes with the production artifact's
    ``eligibility.min_count12`` (3 unless the artifact says 1); the panel export lowers it to 1 to also describe
    sparsely traded groups."""
    macro, _ = load_monthly_macro(macro_path, [anchor])
    if not macro.iloc[0]["macro_complete"]:
        raise ValueError("Update macro_raw.csv before publishing this forecast month")
    district_index = published_index(macro_path, anchor)
    periods, monthly = window_monthly(trades, anchor)
    last = periods[-1]
    result = []
    for (cid, group), frame in monthly.groupby(level=[0, 1]):
        frame = frame.droplevel([0, 1]).reindex(periods)
        prices = frame.ppm
        current = prices.iloc[-6:].median()
        last_year = frame.iloc[-12:]
        count12 = last_year["count"].sum()
        if pd.isna(current) or count12 < min_count12:
            continue
        def momentum(lag):
            historic = prices.iloc[-6-lag:-lag].dropna()
            return np.log(current / historic.median()) if len(historic) else None
        result.append(dict(
            complex_id=cid, area_group=int(group), month=str(anchor),
            representative_area=last_year.area.median(), built=frame.built.dropna().iloc[-1],
            age=anchor.year-frame.built.dropna().iloc[-1], log_current=np.log(current),
            indexed_log_current=indexed_log_current(prices.iloc[-6:], district_index),
            count6=frame["count"].iloc[-6:].sum(), count12=count12,
            momentum6=momentum(6), momentum12=momentum(12),
            volatility=np.log(last_year.ppm).std(),
            months_since_trade=last.ordinal-prices.last_valid_index().ordinal,
            floor_known=last_year.floor.median(),
            time_index=anchor.ordinal-pd.Period("2005-08", freq="M").ordinal,
            month_sin=np.sin(2*np.pi*anchor.month/12), month_cos=np.cos(2*np.pi*anchor.month/12),
            **macro.iloc[0][MACRO_FEATURES].to_dict()))
    if not result:
        raise ValueError("No eligible model inputs; previous release retained")
    return pd.DataFrame(result)
