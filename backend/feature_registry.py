"""Feature definitions, name aliases, extra features and their time-leak checks (plan-model-lab §3).

New data takes one of two paths:
- experiment: ``--extra-features name.csv`` with ``name.features.json``, joined to a panel offline.
- operation: a module in feature_providers/, called by the panel export and by refresh.publish.
"""
from contextlib import nullcontext
from dataclasses import dataclass
import inspect
import json
from pathlib import Path

import numpy as np
import pandas as pd

ASOF = ("window", "release", "static")
MISSING = ("nan", "reject_row")


@dataclass(frozen=True)
class FeatureDef:
    name: str
    unit: str
    description: str
    legacy_name: str = None     # The model_inputs column, while it still differs from the name.
    kind: str = "core"          # core | macro | extra
    asof: str = "window"        # window: trades of the input window; release: published values; static
    missing: str = "reject_row"


def _core(name, unit, description, **options):
    return FeatureDef(name, unit, description, **options)


# The 18 production features, in the order the current model uses them.
CORE_FEATURES = (
    _core("area_group", "㎡", "면적군", asof="static"),
    _core("built", "년", "준공연도", asof="static"),
    _core("age", "년", "기준월의 연식"),
    _core("log_current", "log(만원/㎡)", "최근 6개월 월별 ㎡당 중앙가의 중앙값"),
    _core("count6", "건", "최근 6개월 거래 수"),
    _core("count12", "건", "최근 12개월 거래 수"),
    _core("momentum6", "log", "6개월 전 가격 대비 변화", missing="nan"),
    _core("momentum12", "log", "12개월 전 가격 대비 변화", missing="nan"),
    _core("volatility", "log", "최근 12개월 월별 중앙가의 표준편차", missing="nan"),
    _core("months_since_trade", "개월", "입력 창 끝에서 마지막 거래까지"),
    _core("floor_known", "층", "최근 12개월 층 중앙값"),
    _core("time_index", "개월", "2005-08부터 센 기준월"),
    _core("month_sin", "-", "기준월의 계절(sin)"),
    _core("month_cos", "-", "기준월의 계절(cos)"),
    _core("policy_rate", "%", "공표된 기준금리", kind="macro", asof="release"),
    _core("policy_rate_change_3m", "%p", "기준금리 3개월 변화", kind="macro", asof="release"),
    _core("district_apt_index_change_3m", "log", "자치구 아파트 지수 3개월 변화",
          legacy_name="gwangjin_apt_index_change_3m", kind="macro", asof="release"),
    _core("district_apt_index_change_12m", "log", "자치구 아파트 지수 12개월 변화",
          legacy_name="gwangjin_apt_index_change_12m", kind="macro", asof="release"),
)
ALIASES = tuple((d.name, d.legacy_name) for d in CORE_FEATURES if d.legacy_name)
CORE_NAMES = frozenset(name for d in CORE_FEATURES for name in (d.name, d.legacy_name) if name)

CORE_NAMES_ORDER = tuple(d.name for d in CORE_FEATURES)
# Base sets of the experiment runner: the 18 production features, with or without the calendar trend.
BASE_SETS = {
    "core": CORE_NAMES_ORDER,
    "core-time": tuple(name for name in CORE_NAMES_ORDER if name != "time_index"),
}
# Feature groups of the experiment runner (plan-model-env §2). ``regime_age`` and ``sentiment`` are computed by
# providers / district-level extra files; a group only lists names.
FEATURE_GROUPS = {
    "activity": ("act_seoul_count3", "act_seoul_count_change", "act_seoul_count_yoy", "act_seoul_trend6",
                 "act_district_count3", "act_district_count_change", "act_district_count_yoy",
                 "act_district_trend6", "act_dong_count_change", "act_dong_trend6", "peer_trend6", "peer_n"),
    "macro": ("mortgage_rate", "mortgage_rate_change_3m", "mortgage_spread", "real_mortgage_rate",
              "term_spread", "m2_yoy", "housing_csi", "cpi_yoy"),
    "jeonse": ("jeonse_ratio", "jeonse_n", "jeonse_ratio_dong", "district_jeonse_index_change_12m",
               "district_sale_to_jeonse_gap"),
    "supply": ("seoul_starts_12m_ratio", "seoul_starts_36m_ratio", "metro_starts_24m_ratio",
               "metro_permits_36m_ratio", "seoul_unsold_log", "metro_unsold_change_6m",
               "district_hh_growth_12m"),
    "complex": ("vl_rat", "recon_headroom", "log_households", "station_dist_m", "lines_1km",
                "uc_station_dist_m", "elem_school_dist_m"),
    "regime_age": ("district_index_change_24m", "index_drawdown_60m", "months_since_index_peak",
                   "months_since_index_trough", "index_accel_12m"),
    "sentiment": ("sale_supply_demand", "sale_supply_demand_change_3m", "jeonse_supply_demand",
                  "jeonse_supply_demand_change_3m", "district_rent_index_change_12m",
                  "outsider_buy_share_6m", "subscription_accounts_yoy"),
}

# Explanation factors (plan NEW-모델-설명기능 §2-1): every feature a model may use belongs to one factor; explain.py
# attributes a forecast to the factors the model's features fall in. A name outside the table (an experiment's
# --extra-features column) goes to "other". Legacy names follow their feature (see EXPLAIN_FACTOR_OF).
EXPLAIN_FACTORS = (
    ("regional", "지역 시장 흐름",
     ("district_apt_index_change_3m", "district_apt_index_change_12m", *FEATURE_GROUPS["regime_age"])),
    ("price", "단지 가격 수준·흐름", ("log_current", "momentum6", "momentum12", "volatility", "months_since_trade")),
    ("activity", "거래 활동",
     ("count6", "count12", *FEATURE_GROUPS["activity"], "act_seoul_n", "act_district_n", "act_dong_n",
      "act_dong_count3", "act_dong_count_yoy")),
    ("macro", "금리·거시", ("policy_rate", "policy_rate_change_3m", *FEATURE_GROUPS["macro"], "cpi_change_36m")),
    ("complex", "단지 특성",
     ("area_group", "built", "age", "floor_known", *FEATURE_GROUPS["complex"], "bc_rat", "exclusive_ratio",
      "parking_per_hh", "stations_1km", "approved_station_dist_m", "uc_stations_1km", "uc_months_to_open",
      "new_station_1km_24m", "redev_approved_1km_hh")),
    ("calendar", "계절·시기", ("month_sin", "month_cos", "time_index")),
    ("jeonse", "전세 시장", FEATURE_GROUPS["jeonse"]),
    ("supply", "주택 공급", FEATURE_GROUPS["supply"]),
    ("sentiment", "시장 심리", FEATURE_GROUPS["sentiment"]),
)
OTHER_FACTOR = ("other", "기타")
EXPLAIN_FACTOR_OF = {name: key for key, _, names in EXPLAIN_FACTORS for name in names}
EXPLAIN_FACTOR_OF.update({legacy: EXPLAIN_FACTOR_OF[name] for name, legacy in
                          ((d.name, d.legacy_name) for d in CORE_FEATURES if d.legacy_name)})

KEYS = ("complex_id", "area_group", "month")
DISTRICT_KEYS = ("district", "month")   # A district-level table: one value per district and month.
# Panel and model_inputs columns an extra feature may not overwrite.
RESERVED = CORE_NAMES | {*KEYS, "available_at", "district", "representative_area", "indexed_log_current",
                         "y3", "y6", "y12", "y24", "y36", "y48", "y60", "extra", "sequence", "row_id",
                         "eligible", "dong", "price_band", "last_trade_band", "built_band", "confidence_tier"}

# Anything derived from the existence (demolition/reconstruction) judgment is decided after the fact.
FORBIDDEN = ("existence", "lifecycle", "demolition", "demolish", "reconstruction", "redevelopment",
             "멸실", "재건축", "철거")
BUILDING_ATTRIBUTES = ("built_year", "supply_area", "pyeong", "unit_type_count", "coordinates")
SNAPSHOT_ATTRIBUTES = ("facility",)  # Only today's values exist; accepted with a static_assumed warning.
LEAK_CORRELATION = 0.5


class ExtraFeatureError(ValueError):
    pass


def add_aliases(frame):
    """A copy of a table with both names of every aliased feature."""
    missing = {}
    for name, legacy in ALIASES:
        if name in frame and legacy not in frame:
            missing[legacy] = frame[name]
        elif legacy in frame and name not in frame:
            missing[name] = frame[legacy]
    return frame.assign(**missing) if missing else frame


def expand_row(row):
    """One model-input row with its ``extra`` values as columns and both names of aliased features."""
    row = dict(row)
    extra = row.get("extra")
    if isinstance(extra, str):
        extra = json.loads(extra)
    for name, value in (extra or {}).items():
        if row.get(name) is not None:
            raise ValueError(f"Extra feature overwrites a model input column: {name}")
        row[name] = value
    for name, legacy in ALIASES:
        if name not in row and legacy in row:
            row[name] = row[legacy]
        elif legacy not in row and name in row:
            row[legacy] = row[name]
    return row


def forbidden_term(*texts):
    text = " ".join(str(value) for value in texts if value).lower()
    return next((term for term in FORBIDDEN if term in text), None)


def _check_declaration(name, declaration):
    if name in RESERVED:
        raise ExtraFeatureError(f"{name}: the name is already used by a model input")
    lacking = [key for key in ("unit", "asof", "missing", "source") if not declaration.get(key)]
    if lacking:
        raise ExtraFeatureError(f"{name}: declaration lacks {', '.join(lacking)}")
    if declaration["asof"] not in ASOF:
        raise ExtraFeatureError(f"{name}: asof must be one of {', '.join(ASOF)}")
    if declaration["missing"] not in MISSING:
        raise ExtraFeatureError(f"{name}: missing must be one of {', '.join(MISSING)}")
    term = forbidden_term(name, declaration["source"], declaration.get("description"))
    if term:
        raise ExtraFeatureError(f"{name}: derived from the existence judgment ({term}), which leaks the future")


def is_district_level(frame):
    """A table keyed by district and month (no complex_id column) rather than by complex."""
    return "complex_id" not in frame


def check_extra(frame, declarations):
    """Refuse an extra-feature table that could leak the future; return the warnings to report."""
    district_level = is_district_level(frame)
    if district_level and "district" not in frame:
        raise ExtraFeatureError("The extra-feature table needs a complex_id column "
                                "(or district and month columns for a district-level table)")
    keyed = DISTRICT_KEYS if district_level else KEYS
    values = [column for column in frame.columns if column not in (*keyed, "available_at")]
    if not values:
        raise ExtraFeatureError("The extra-feature table has no value column")
    if set(values) != set(declarations):
        undeclared = sorted(set(values) - set(declarations))
        absent = sorted(set(declarations) - set(values))
        raise ExtraFeatureError(f"Columns and declarations differ (undeclared: {undeclared}, absent: {absent})")
    for name in values:
        _check_declaration(name, declarations[name])
    if district_level:
        if "month" not in frame:
            raise ExtraFeatureError("A district-level table needs a month column")
        not_release = [name for name in values if declarations[name]["asof"] != "release"]
        if not_release:
            raise ExtraFeatureError(f"{', '.join(not_release)}: a district-level table takes release values only")
    keys = [key for key in keyed if key in frame]
    if frame[keys].isna().any().any():
        raise ExtraFeatureError("Key columns must not be empty")
    if frame.duplicated(keys).any():
        raise ExtraFeatureError(f"Duplicate rows for {', '.join(keys)}")
    if district_level and not frame.district.astype(str).str.fullmatch(r"\d{5}").all():
        raise ExtraFeatureError("district must be a 5-digit code")
    if "month" in frame and not frame.month.astype(str).str.fullmatch(r"\d{4}-(0[1-9]|1[0-2])").all():
        raise ExtraFeatureError("month must be written as YYYY-MM")
    warnings = []
    for name in values:
        declaration = declarations[name]
        try:
            numbers = pd.to_numeric(frame[name], errors="raise").astype(float)
        except (TypeError, ValueError):
            raise ExtraFeatureError(f"{name}: values must be numbers") from None
        if np.isinf(numbers).any():
            raise ExtraFeatureError(f"{name}: values must be finite or empty")
        if declaration["asof"] != "static":
            if "month" not in frame or (not district_level and "area_group" not in frame):
                raise ExtraFeatureError(f"{name}: only static values may omit area_group or month")
        if declaration["asof"] == "release":
            if "available_at" not in frame:
                raise ExtraFeatureError(f"{name}: release values need an available_at column")
            released = pd.to_datetime(frame.available_at, errors="coerce")
            if district_level:
                # month is the observed month; the release may fall later. The join uses a value only once
                # it was released by the row's anchor date.
                if released.isna().any():
                    raise ExtraFeatureError(f"{name}: {int(released.isna().sum())} rows have no valid available_at")
                continue
            anchors = pd.PeriodIndex(frame.month.astype(str), freq="M").to_timestamp()
            late = released.isna().to_numpy() | (released.to_numpy() > anchors.to_numpy())
            if late.any():
                raise ExtraFeatureError(f"{name}: {int(late.sum())} rows are not available by the first day "
                                        "of their month")
        if declaration["asof"] == "static":
            attribute = declaration.get("attribute")
            if attribute in SNAPSHOT_ATTRIBUTES:
                warnings.append(f"static_assumed: {name} is a current snapshot applied to every month")
            elif attribute not in BUILDING_ATTRIBUTES:
                raise ExtraFeatureError(
                    f"{name}: static values must declare attribute as one of "
                    f"{', '.join(BUILDING_ATTRIBUTES + SNAPSHOT_ATTRIBUTES)}")
            ids = [key for key in ("complex_id", "area_group") if key in frame]
            if "month" in frame and frame.groupby(ids)[name].nunique(dropna=False).gt(1).any():
                raise ExtraFeatureError(f"{name}: a static value changes between months")
    return warnings


def read_extra(path):
    """``name.csv`` and its declarations ``name.features.json`` (column -> unit, asof, missing, source)."""
    path = Path(path)
    frame = pd.read_csv(path, encoding="utf-8-sig", dtype={"complex_id": str, "district": str, "month": str})
    declarations = json.loads(path.with_suffix(".features.json").read_text(encoding="utf-8-sig"))
    return frame, declarations


def join_extra(panel, frame, declarations):
    """The panel (same rows, same order) with one column per declared extra feature."""
    taken = sorted(set(declarations) & set(panel.columns))
    if taken:
        raise ExtraFeatureError(f"The panel already has: {', '.join(taken)}")
    if is_district_level(frame):
        return _join_district(panel, frame, declarations)
    base = panel[list(KEYS)].reset_index(drop=True)
    columns = {}
    for name, declaration in declarations.items():
        if declaration["asof"] == "release":
            columns[name] = _released_values(base, frame, name)
            continue
        if declaration["asof"] == "static":
            keys = [key for key in ("complex_id", "area_group") if key in frame]
            table = frame.groupby(keys, as_index=False)[name].first()
        else:
            keys = list(KEYS)
            table = frame[[*keys, name]]
        columns[name] = base[keys].merge(table, how="left", on=keys, validate="many_to_one")[name].to_numpy(float)
    return panel.assign(**columns)


def _join_district(panel, frame, declarations):
    """District-level release values: per district, the latest value published by each row's first day."""
    if "district" not in panel:
        raise ExtraFeatureError("The panel has no district column to join a district-level table")
    not_release = [name for name, declaration in declarations.items() if declaration["asof"] != "release"]
    if not_release:
        raise ExtraFeatureError(f"{', '.join(not_release)}: a district-level table takes release values only")
    base = panel[["district", "month"]].reset_index(drop=True).astype({"district": str})
    frame = frame.astype({"district": str})
    return panel.assign(**{name: _released_values(base, frame, name, ["district"]) for name in declarations})


def _released_values(base, frame, name, keys=("complex_id", "area_group")):
    """The latest value published by each anchor's first day (merge_asof, as for macro statistics).
    Rows published on the same day are ordered by month."""
    keys = list(keys)
    source = frame[[*keys, "month", "available_at", name]].dropna(subset=[name]).copy()
    source["available_at"] = pd.to_datetime(source.available_at).astype("datetime64[ns]")
    source = source.sort_values(["available_at", "month"], kind="stable")
    source = source.drop_duplicates([*keys, "available_at"], keep="last")
    if "area_group" in keys:
        source["area_group"] = source.area_group.astype("int64")
    anchors = base[keys].assign(
        position=np.arange(len(base)),
        anchor=pd.PeriodIndex(base.month.astype(str), freq="M").to_timestamp().astype("datetime64[ns]"))
    if "area_group" in keys:
        anchors["area_group"] = anchors.area_group.astype("int64")
    joined = pd.merge_asof(anchors.sort_values("anchor", kind="stable"), source[[*keys, "available_at", name]],
                           left_on="anchor", right_on="available_at", by=keys, direction="backward",
                           allow_exact_matches=True)
    return joined.sort_values("position")[name].to_numpy(float)


def leak_warnings(panel, names, cutoff):
    """Report (not refuse) features that follow the 12-month target suspiciously well in the training months."""
    cutoff = pd.Period(cutoff, freq="M")
    months = pd.PeriodIndex(panel.month.astype(str), freq="M")
    training = (months < cutoff) & (months.asi8 + 12 + 2 <= cutoff.ordinal)
    if "eligible" in panel:
        training &= panel.eligible.to_numpy(bool)
    warnings = []
    for name in names:
        pairs = pd.DataFrame({"x": panel[name].to_numpy(float)[training],
                              "y": panel.y12.to_numpy(float)[training]}).dropna()
        if len(pairs) < 3 or pairs.x.std() == 0 or pairs.y.std() == 0:
            continue
        found = pairs.x.corr(pairs.y)
        if abs(found) > LEAK_CORRELATION:
            warnings.append(f"누출 의심: {name} (학습 구간 corr(y12) = {found:.3f})")
    return warnings


def provider_definitions(providers=None):
    """FeatureDefs of the operational providers, refused on the same grounds as experiment files."""
    found = {}
    for provider in load_providers() if providers is None else providers:
        for definition in provider.FEATURES:
            if definition.name in RESERVED or definition.name in found:
                raise ExtraFeatureError(f"{definition.name}: the name is already used")
            if definition.asof not in ASOF or definition.missing not in MISSING:
                raise ExtraFeatureError(f"{definition.name}: invalid asof or missing")
            term = forbidden_term(definition.name, definition.description)
            if term:
                raise ExtraFeatureError(f"{definition.name}: derived from the existence judgment ({term})")
            found[definition.name] = definition
    return found


def provider_diagnostics(providers):
    """The columns providers store next to their features (observation month, release date, counts, why a value
    is missing). They are recorded, never model features."""
    taken = set(RESERVED) | set(provider_definitions(providers))
    found = []
    for provider in providers:
        for name in getattr(provider, "DIAGNOSTICS", ()):
            if name in taken or name in found:
                raise ExtraFeatureError(f"{name}: the name is already used")
            found.append(name)
    return found


def load_providers():
    from feature_providers import load_providers as load

    return load()


def _stored(value):
    """A provider value as JSON stores it: a number, a text or null."""
    if isinstance(value, str):
        return value
    return None if value is None or pd.isna(value) else float(value)


def extra_records(values):
    """One JSON text per row for model_inputs.extra, or None everywhere when there is no extra feature."""
    if not len(values.columns):
        return [None] * len(values)
    return [json.dumps({name: _stored(value) for name, value in row.items()}, ensure_ascii=False, allow_nan=False)
            for row in values.to_dict("records")]


def _provider_values(db, provider, base, anchor, names, diagnostics, macro_path=None, prepared=None):
    """One provider's columns for the rows of ``base``. A failing provider leaves the transaction usable.

    A provider whose ``compute`` takes ``macro_path`` receives the macro file the inputs are built from."""
    transaction = getattr(db, "transaction", None)
    options = {}
    if macro_path is not None and "macro_path" in inspect.signature(provider.compute).parameters:
        options["macro_path"] = macro_path
    with transaction() if transaction else nullcontext():
        keys = base.copy()
        found = prepared(keys, anchor) if prepared is not None else provider.compute(db, keys, anchor, **options)
    lacking = [name for name in ("complex_id", "area_group", *names, *diagnostics) if name not in found]
    if lacking:
        raise ExtraFeatureError(f"{provider.__name__}: result lacks {', '.join(lacking)}")
    joined = base[["complex_id", "area_group"]].merge(
        found[["complex_id", "area_group", *names, *diagnostics]], how="left", on=["complex_id", "area_group"],
        validate="many_to_one")
    for name in names:
        values = joined[name].to_numpy(float)
        if np.isinf(values).any():
            raise ExtraFeatureError(f"{name}: provider returned a non-finite value")
        joined[name] = values
    return joined[[*names, *diagnostics]]


def compute_extra(db, keys, anchor, providers=None, serving_features=None, macro_path=None, *, prepared=None):
    """Provider values for the rows of ``keys`` (complex_id, area_group and, if present, log_current), in
    their order. One column per provider feature and diagnostic; no column when there is no provider.
    Prepared callbacks are keyed by provider identity because providers need not be hashable.

    Without ``serving_features`` (the panel export) every failure raises. The publication passes a function
    returning the production model's features: a provider that model does not read may then fail without
    holding back the forecasts, and its values are stored as missing.
    """
    providers = load_providers() if providers is None else providers
    provider_diagnostics(providers)
    base = keys[[name for name in ("complex_id", "area_group", "log_current") if name in keys]] \
        .reset_index(drop=True)
    parts = [pd.DataFrame(index=base.index)]
    for provider in providers:
        names = [definition.name for definition in provider.FEATURES]
        diagnostics = list(getattr(provider, "DIAGNOSTICS", ()))
        try:
            compute_prepared = prepared.get(id(provider)) if prepared is not None else None
            parts.append(_provider_values(db, provider, base, anchor, names, diagnostics, macro_path,
                                          compute_prepared))
        except Exception as exc:
            if serving_features is None or set(names) & set(serving_features()):
                raise
            print(f"Feature provider {provider.__name__} failed ({type(exc).__name__}); the production model "
                  "does not use it, so its values are stored as missing.", flush=True)
            parts.append(pd.DataFrame(np.nan, index=base.index, columns=[*names, *diagnostics]))
    return pd.concat(parts, axis=1)
