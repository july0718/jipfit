"""Regime-age features of the district apartment price index (plan-model-env §2-1, §3, §6-2).

For an anchor month m and a district index I, only values released by m's first day are used; t is the last
released index month. Over the 60 months t-59..t (all present, otherwise missing):
  district_index_change_24m = ln(I_t / I_{t-24})
  index_drawdown_60m        = ln(I_t / max window)           (<= 0)
  months_since_index_peak   = t - month of the window maximum (the latest month on a tie)
  months_since_index_trough = t - month of the window minimum (the latest month on a tie)
  index_accel_12m           = ln(I_t/I_{t-12}) - ln(I_{t-12}/I_{t-24})

Operation: refresh.publish passes the district's macro CSV (``macro_path``; column gwangjin_apt_index holds that
district's index, with gwangjin_apt_index_available_at). Without a macro path (the all-district panel export) the
index of the key's district is read from seoul_audit_indexes.csv, released on the 15th of the following month as
macro_features assumes. The experiment CLI

  python -m feature_providers.regime_age --panel DIR --output DIR

writes regime_age.csv + regime_age.features.json (district, month = observed month, available_at, features) from the
panel's macro/<district>.csv. Both paths use ``features_by_month``.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from districts import DISTRICTS
from feature_registry import FeatureDef
from macro_features import read_macro

ROOT = Path(__file__).resolve().parent.parent
AUDIT_INDEX_PATH = ROOT / "seoul_audit_indexes.csv"
WINDOW = 60
MAX_STALENESS_MONTHS = 3
NAME_TO_CODE = {name: code for code, name in DISTRICTS.items()}

INFO = {
    "district_index_change_24m": ("log", "자치구 아파트 매매가격지수 24개월 로그 변화율"),
    "index_drawdown_60m": ("log", "최근 60개월 지수 최고점 대비 현재 지수의 로그 낙폭(0 이하)"),
    "months_since_index_peak": ("개월", "최근 60개월 지수 최고점 이후 경과 개월"),
    "months_since_index_trough": ("개월", "최근 60개월 지수 최저점 이후 경과 개월"),
    "index_accel_12m": ("log", "최근 12개월 지수 변화율에서 그 앞 12개월 변화율을 뺀 가속도"),
}
FEATURES = [FeatureDef(name, unit, text, kind="extra", asof="release", missing="nan")
            for name, (unit, text) in INFO.items()]
NAMES = tuple(INFO)
DIAGNOSTICS = ("regime_age_source_month", "regime_age_available_at", "regime_age_missing")
SOURCE = "자치구 아파트 매매가격지수(패널 macro 파일)"


def features_by_month(values, released=None):
    """The five features at every observed month of an index series.

    ``values`` is a Series indexed by monthly Periods (gaps become NaN); the result is indexed by the same
    continuous month range. Each row uses only that month and earlier ones, so it is available when ``values``
    of that month is (its release date, ``released`` in the CLI).
    """
    values = values.astype(float).where(lambda s: s > 0)
    values = values.reindex(pd.period_range(values.index.min(), values.index.max(), freq="M"))
    logged = np.log(values.to_numpy(float))
    n = len(logged)
    out = {name: np.full(n, np.nan) for name in NAMES}
    out["district_index_change_24m"][24:] = logged[24:] - logged[:-24]
    ratio12 = np.full(n, np.nan)
    ratio12[12:] = logged[12:] - logged[:-12]
    out["index_accel_12m"][12:] = ratio12[12:] - np.concatenate([np.full(12, np.nan), ratio12[:-12]])[12:]
    if n >= WINDOW:
        windows = sliding_window_view(logged, WINDOW)
        whole = ~np.isnan(windows).any(axis=1)
        safe = np.where(whole[:, None], windows, 0.0)
        # The latest month on a tie: search the reversed window.
        peak = WINDOW - 1 - np.argmax(safe[:, ::-1], axis=1)
        trough = WINDOW - 1 - np.argmin(safe[:, ::-1], axis=1)
        tail = slice(WINDOW - 1, None)
        out["index_drawdown_60m"][tail] = np.where(whole, logged[tail] - windows.max(axis=1, initial=-np.inf), np.nan)
        out["months_since_index_peak"][tail] = np.where(whole, WINDOW - 1 - peak, np.nan)
        out["months_since_index_trough"][tail] = np.where(whole, WINDOW - 1 - trough, np.nan)
    frame = pd.DataFrame(out, index=values.index)
    frame.loc[~values.notna().to_numpy()] = np.nan
    return frame


def _released_series(index, available):
    """Index values and release dates of the months released so far; unreleased/missing ones are dropped."""
    table = pd.DataFrame({"value": index, "released": available}).dropna()
    return table


def values_at(index, available, anchor):
    """The five features and diagnostics for one anchor month. ``index``/``available``: Series by Period."""
    result = dict.fromkeys(NAMES, np.nan)
    result.update(dict.fromkeys(DIAGNOSTICS, None))
    anchor = pd.Period(anchor, freq="M")
    known = _released_series(index, available)
    known = known[known.released <= anchor.start_time]
    if known.empty:
        return {**result, "regime_age_missing": "not_published"}
    month = known.index.max()
    result.update(regime_age_source_month=str(month), regime_age_available_at=str(known.released[month].date()))
    if anchor.ordinal - month.ordinal > MAX_STALENESS_MONTHS:
        return {**result, "regime_age_missing": "stale"}
    # Only released months count: later ones are removed before the features are computed.
    frame = features_by_month(known.value[known.index <= month])
    row = frame.loc[month]
    result.update({name: float(row[name]) for name in NAMES})
    result["regime_age_missing"] = "ok" if row.notna().all() else "short_history"
    return result


def _macro_series(path):
    raw, _, _ = read_macro(path)
    months = pd.PeriodIndex(raw.reference_month, freq="M")
    value = pd.Series(raw.gwangjin_apt_index.to_numpy(float), index=months)
    released = pd.Series(pd.to_datetime(raw.gwangjin_apt_index_available_at).to_numpy(), index=months)
    return value, released


def _audit_series(code, path=AUDIT_INDEX_PATH):
    table = pd.read_csv(path, encoding="utf-8-sig", index_col="reference_month")
    months = pd.PeriodIndex(pd.to_datetime(table.index.astype(str)), freq="M")
    value = pd.Series(table[code].to_numpy(float), index=months)
    released = pd.Series((months + 1).to_timestamp() + pd.Timedelta(days=14), index=months)
    return value, released


def _district_code(complex_id):
    parts = str(complex_id).split(" ")
    return NAME_TO_CODE.get(parts[1]) if len(parts) > 1 else None


def compute(db, keys, anchor, macro_path=None):
    result = keys[["complex_id", "area_group"]].reset_index(drop=True)
    cache = {}

    def lookup(code):
        if code not in cache:
            try:
                if macro_path is not None:
                    series = _macro_series(macro_path)
                elif code is not None and AUDIT_INDEX_PATH.exists():
                    series = _audit_series(code)
                else:
                    series = None
                cache[code] = values_at(*series, anchor) if series else None
            except (OSError, ValueError, KeyError):
                cache[code] = None
        return cache[code]

    empty = {**dict.fromkeys(NAMES, np.nan), **dict.fromkeys(DIAGNOSTICS, None), "regime_age_missing": "no_source"}
    rows = [lookup(None if macro_path is not None else _district_code(cid)) or empty for cid in result.complex_id]
    return pd.concat([result, pd.DataFrame(rows, index=result.index)], axis=1)


def declarations():
    return {name: {"unit": unit, "asof": "release", "missing": "nan", "source": SOURCE, "description": text}
            for name, (unit, text) in INFO.items()}


def panel_table(panel):
    """The §3 table for every ``macro/<district>.csv`` of a panel directory."""
    parts = []
    files = sorted((Path(panel) / "macro").glob("*.csv"))
    if not files:
        raise ValueError(f"{panel}: no macro/*.csv files")
    for path in files:
        if path.stem not in DISTRICTS:
            continue
        value, released = _macro_series(path)
        frame = features_by_month(value.dropna())
        # Months of the release table follow the observed months; a gap month has no release and no row.
        frame = frame.loc[frame.index.isin(released.dropna().index)]
        table = pd.DataFrame({"district": path.stem, "month": frame.index.astype(str),
                              "available_at": [released[p].date().isoformat() for p in frame.index]})
        parts.append(pd.concat([table, frame.reset_index(drop=True)], axis=1))
    table = pd.concat(parts, ignore_index=True)
    return table[table[list(NAMES)].notna().any(axis=1)].reset_index(drop=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--panel", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    try:
        table = panel_table(args.panel)
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    path = output / "regime_age.csv"
    table.to_csv(path, index=False, encoding="utf-8")
    path.with_suffix(".features.json").write_text(json.dumps(declarations(), ensure_ascii=False, indent=2),
                                                  encoding="utf-8")
    print(f"regime_age: wrote {len(table):,} rows to {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
