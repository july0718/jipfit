"""Sentiment features of the districts (plan-model-env §2-2): R-ONE 수급동향, 월세지수, 외지인 매입 비중 and
청약통장 계좌 수. Rows come from district_monthly_indicators (collected by ``reb_stats.py collect --db``) or, without
them, from backend/reb_extra.csv. The computation is ``reb_stats.features_frame``, the same function that writes the
experiment table. A value observed in month M is available on the last day of M+1, so only rows with
``available_at <= anchor's first day`` are read. No current model reads these features.
"""
from functools import partial

import numpy as np
import pandas as pd

from districts import DISTRICTS
from feature_registry import FeatureDef
import macro_series
import reb_stats

MAX_STALENESS_MONTHS = 3
NAME_TO_CODE = {name: code for code, name in DISTRICTS.items()}
FEATURES = [FeatureDef(name, unit, text, kind="extra", asof="release", missing="nan")
            for name, (unit, text) in reb_stats.FEATURE_INFO.items()]
DIAGNOSTICS = ("district_indicators_month", "district_indicators_available_at", "district_indicators_missing")


def _district_code(complex_id):
    parts = str(complex_id).split(" ")
    return NAME_TO_CODE.get(parts[1]) if len(parts) > 1 else None


def _empty(keys, reason, month=None, available=None):
    result = keys[["complex_id", "area_group"]].reset_index(drop=True)
    for definition in FEATURES:
        result[definition.name] = np.nan
    return result.assign(district_indicators_month=month, district_indicators_available_at=available,
                         district_indicators_missing=reason)


def load_rows(db):
    """The stored REB rows: the database table, else the CSV; None when neither has any."""
    rows = [row for row in (macro_series.read_indicators(db) or []) if row[2] in reb_stats.METRICS]
    if not rows and reb_stats.DEFAULT_CSV.exists():
        rows = [row for row in macro_series.read_csv(reb_stats.DEFAULT_CSV) if row[2] in reb_stats.METRICS]
    return rows or None


def compute_frame(rows, keys, anchor):
    anchor = pd.Period(anchor, freq="M")
    if not rows:
        return _empty(keys, "no_source")
    released = [row for row in rows if row[4] <= anchor.start_time.date()]
    if not released:
        return _empty(keys, "not_published")
    month = max(pd.Period(row[1], freq="M") for row in released)
    available = str(reb_stats.release_at(str(month)))
    if anchor.ordinal - month.ordinal > MAX_STALENESS_MONTHS:
        return _empty(keys, "stale", str(month), available)
    codes = list(DISTRICTS)
    values = reb_stats.features_frame(released, codes, [month]).set_index("district")
    result = keys[["complex_id", "area_group"]].reset_index(drop=True)
    district = result.complex_id.map(_district_code)
    for definition in FEATURES:
        result[definition.name] = district.map(values[definition.name]).to_numpy(float)
    return result.assign(district_indicators_month=str(month), district_indicators_available_at=available,
                         district_indicators_missing="ok")


def prepare_panel(db, keys, *, indicator_rows=None):
    """Read the source once for a panel export; the returned function computes one anchor month."""
    rows = load_rows(db) if indicator_rows is None else [r for r in indicator_rows if r[2] in reb_stats.METRICS]
    return partial(compute_frame, rows or None)


def compute(db, keys, anchor):
    return compute_frame(load_rows(db), keys, anchor)
