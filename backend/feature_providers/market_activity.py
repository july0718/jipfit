"""Market activity around a home (plan-model-lab §13-5): trade counts and price trends of Seoul, the district
and the 법정동, and of the same complex's other area groups.

Everything comes from the Seoul-wide valid trades of the anchor's input window (m-19 .. m-2). The current
model uses none of these features.
"""
from collections import OrderedDict

import numpy as np
import pandas as pd

from districts import DISTRICTS
from feature_registry import FeatureDef
from features import input_month_range, valid_trades

SCOPES = ("seoul", "district", "dong")
_SCOPE_LABELS = {"seoul": "서울", "district": "자치구", "dong": "법정동"}
_STATISTICS = (
    ("count3", "건", "m-4 ~ m-2 거래 수"),
    ("count_change", "log", "직전 3개월 대비 거래 수 변화"),
    ("count_yoy", "log", "1년 전 같은 3개월 대비 거래 수 변화"),
    ("trend6", "log", "m-7 ~ m-2와 m-13 ~ m-8의 월별 ㎡당 중앙가 중앙값의 비"),
    ("n", "건", "입력 창(m-19 ~ m-2)에서 집계한 거래 수"),
)


def _definition(name, unit, description):
    return FeatureDef(name, unit, description, kind="extra", asof="window", missing="nan")


FEATURES = [_definition(f"act_{scope}_{key}", unit, f"{_SCOPE_LABELS[scope]} {text}")
            for scope in SCOPES for key, unit, text in _STATISTICS]
FEATURES += [
    _definition("peer_trend6", "log", "같은 단지 다른 면적군의 trend6"),
    _definition("peer_n", "건", "같은 단지 다른 면적군의 입력 창 거래 수"),
]
COLUMNS = ["complex_id", "area_group", "contract_date", "area", "price_manwon", "built"]
# The place of a "서울특별시 {자치구} {법정동}|지번|단지명" complex id in each scope.
_PLACE = {"seoul": lambda cid: "서울", "district": lambda cid: cid.split(" ")[1],
          "dong": lambda cid: cid.split("|")[0]}
CACHE_SIZE = 8
_cache = OrderedDict()      # (database, anchor) -> (fingerprint of the stored trades, window)


def _lags(frame, anchor):
    """The window's trades with ``lag`` = anchor month minus contract month (2 .. 19) and ``ppm``."""
    month = pd.PeriodIndex(pd.to_datetime(frame.contract_date), freq="M")
    first, last = input_month_range(anchor)
    keep = np.asarray((month >= first) & (month <= last))
    frame = frame.loc[keep]
    return frame.assign(lag=anchor.ordinal - month.asi8[keep],
                        ppm=frame.price_manwon.astype(float) / frame.area.astype(float),
                        area_group=frame.area_group.astype(int))


def _trend(trades, keys):
    """trend6 per group: median of the monthly medians of lags 2..7 over that of lags 8..13."""
    monthly = trades.groupby([*keys, "lag"]).ppm.median().unstack("lag")
    recent = monthly.reindex(columns=range(2, 8)).median(axis=1)
    earlier = monthly.reindex(columns=range(8, 14)).median(axis=1)
    return np.log(recent / earlier)


def _scope_statistics(trades, scope):
    """One row per scope value with the five statistics."""
    counts = trades.groupby([scope, "lag"]).size().unstack("lag", fill_value=0)
    counts = counts.reindex(columns=range(2, 20), fill_value=0)
    recent = counts.loc[:, 2:4].sum(axis=1)
    return pd.DataFrame({
        "count3": recent,
        "count_change": np.log((recent + 1) / (counts.loc[:, 5:7].sum(axis=1) + 1)),
        "count_yoy": np.log((recent + 1) / (counts.loc[:, 14:16].sum(axis=1) + 1)),
        "trend6": _trend(trades, [scope]),
        "n": counts.sum(axis=1)}, index=counts.index)


def _peers(trades, keys):
    """peer_trend6 and peer_n of each key from the same complex's trades of every other area group."""
    pairs = keys.rename(columns={"area_group": "target"}).merge(trades, on="complex_id")
    pairs = pairs[pairs.area_group != pairs.target]
    index = pd.MultiIndex.from_frame(keys[["complex_id", "area_group"]])
    if pairs.empty:
        return np.full(len(keys), np.nan), np.full(len(keys), np.nan)
    group = ["complex_id", "target"]
    trend = _trend(pairs, group).reindex(index)
    number = pairs.groupby(group).size().reindex(index)
    return trend.to_numpy(float), number.to_numpy(float)


def compute_frame(trades, keys, anchor):
    """The features of each row of ``keys`` (complex_id, area_group) from Seoul's trades. Trades outside the
    anchor's input window are ignored."""
    anchor = pd.Period(anchor, freq="M")
    trades = _lags(trades, anchor)
    keys = keys[["complex_id", "area_group"]].reset_index(drop=True).astype({"area_group": int})
    result = keys.copy()
    for scope in SCOPES:
        name = _PLACE[scope]
        scoped = trades.assign(scope=trades.complex_id.map(name))
        table = _scope_statistics(scoped, "scope") if len(scoped) else pd.DataFrame()
        found = table.reindex(index=keys.complex_id.map(name),
                              columns=[key for key, _, _ in _STATISTICS])
        # A place without a trade in the window has zero counts and no price trend.
        found = found.fillna({"count3": 0, "count_change": 0, "count_yoy": 0, "n": 0})
        for key, _, _ in _STATISTICS:
            result[f"act_{scope}_{key}"] = found[key].to_numpy(float)
    result["peer_trend6"], result["peer_n"] = _peers(trades, keys)
    return result


def _query(select):
    return f"""
        SELECT {select}
        FROM trades t JOIN complexes c USING (complex_id)
        WHERE NOT t.is_cancelled AND t.contract_date >= %s AND t.contract_date < %s
          AND split_part(t.complex_id, ' ', 2) = ANY(%s::text[])
          AND NOT EXISTS (SELECT 1 FROM complex_training_exclusions x
                          WHERE x.complex_id = t.complex_id AND t.contract_date >= x.exclude_from)
    """


def seoul_window(db, anchor):
    """Seoul's valid trades of the anchor's input window, read once per anchor and database state.

    The updater lives for weeks and publishes district by district while trades keep changing, so a cached
    window is used only while a cheap summary of the stored rows is unchanged.
    """
    first, last = input_month_range(anchor)
    parameters = (first.start_time.date(), (last + 1).start_time.date(), list(DISTRICTS.values()))
    fingerprint = tuple(db.execute(_query(
        "count(*), coalesce(max(t.trade_id), 0), coalesce(sum(t.trade_id), 0), coalesce(sum(c.built), 0)"),
        parameters).fetchone())
    info = getattr(db, "info", None)
    key = (getattr(info, "dsn", None), str(anchor))
    cached = _cache.get(key)
    if cached is None or cached[0] != fingerprint:
        cursor = db.execute(_query("t.complex_id, t.area_group, t.contract_date, t.area::float8 AS area, "
                                   "t.price_manwon::float8 AS price_manwon, c.built"), parameters)
        frame = pd.DataFrame(cursor.fetchall(), columns=COLUMNS)
        if len(frame):
            frame = frame.loc[valid_trades(frame, pd.to_datetime(frame.contract_date))]
        _cache[key] = cached = (fingerprint, frame)
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    _cache.move_to_end(key)
    return cached[1]


def compute(db, keys, anchor):
    return compute_frame(seoul_window(db, anchor), keys, anchor)
