"""Jeonse-to-price ratio (plan-model-lab §13-6), from the contracts rent_trades.py collects.

Only jeonse contracts (no monthly rent) of months m-7 .. m-2 are used, the months of the current price.
  jeonse_ratio       median jeonse deposit per ㎡ of the same complex and area group / exp(log_current)
  jeonse_n           number of those contracts
  jeonse_ratio_dong  the 법정동 substitute: median jeonse deposit per ㎡ of the dong / median sale price per ㎡
                     of the dong, both over the same months
Without the table the features are empty. The current model uses none of them.
"""
from decimal import Decimal

import numpy as np
import pandas as pd

from districts import DISTRICTS
from feature_registry import FeatureDef
from features import valid_trades


def _definition(name, unit, description):
    return FeatureDef(name, unit, description, kind="extra", asof="window", missing="nan")


FEATURES = [
    _definition("jeonse_ratio", "비율", "같은 단지·면적군의 전세가율"),
    _definition("jeonse_n", "건", "전세가율에 쓴 전세 계약 수"),
    _definition("jeonse_ratio_dong", "비율", "법정동 전세가율(대체값)"),
]
# Latest contract month used for the home, the dong's jeonse count, and why jeonse_ratio is missing.
DIAGNOSTICS = ("jeonse_last_month", "jeonse_dong_n", "jeonse_missing")


def window(anchor):
    anchor = pd.Period(anchor, freq="M")
    return anchor - 7, anchor - 2


def area_group(area):
    """The area group of a contract, as molit.py groups sales."""
    return int(round(Decimal(str(area)) / 5)) * 5


def _empty(keys, reason):
    result = keys[["complex_id", "area_group"]].reset_index(drop=True)
    for definition in FEATURES:
        result[definition.name] = np.nan
    return result.assign(jeonse_last_month=None, jeonse_dong_n=np.nan, jeonse_missing=reason)


def compute_frame(rents, sales, keys, anchor):
    """rents: complex_id (or None), dong ("{자치구} {법정동}"), contract_date, area, deposit_manwon of jeonse
    contracts; sales: complex_id, contract_date, area, price_manwon of valid sales; keys: complex_id,
    area_group, log_current. Rows outside m-7 .. m-2 are ignored."""
    first, last = window(anchor)

    def inside(frame, amount):
        month = pd.PeriodIndex(pd.to_datetime(frame.contract_date), freq="M")
        frame = frame.loc[np.asarray((month >= first) & (month <= last))]
        return frame.assign(ppm=frame[amount].astype(float) / frame.area.astype(float))

    rents = inside(rents, "deposit_manwon")
    sales = inside(sales, "price_manwon")
    keys = keys.reset_index(drop=True)
    result = _empty(keys, "no_contracts")
    result["jeonse_n"] = 0.0
    linked = rents[rents.complex_id.notna()]
    if len(linked):
        linked = linked.assign(area_group=[area_group(area) for area in linked.area])
        own = linked.groupby(["complex_id", "area_group"]).agg(
            median=("ppm", "median"), number=("ppm", "size"), latest=("contract_date", "max"))
        found = own.reindex(pd.MultiIndex.from_arrays([keys.complex_id, keys.area_group.astype(int)]))
        has = found.number.notna().to_numpy()
        result.loc[has, "jeonse_ratio"] = (found["median"].to_numpy(float)
                                           / np.exp(keys.log_current.to_numpy(float)))[has]
        result.loc[has, "jeonse_n"] = found.number.to_numpy(float)[has]
        result.loc[has, "jeonse_last_month"] = [str(pd.Period(day, freq="M")) for day in found.latest[has]]
        result.loc[has, "jeonse_missing"] = "ok"
    # "서울특별시 {자치구} {법정동}|지번|단지명" -> "{자치구} {법정동}".
    places = keys.complex_id.map(lambda cid: cid.split("|")[0].split(" ", 1)[1])
    jeonse = rents.groupby("dong").ppm.agg(["median", "size"]).reindex(places)
    sale = sales.groupby(sales.complex_id.map(lambda cid: cid.split("|")[0].split(" ", 1)[1])).ppm.median() \
        .reindex(places)
    result["jeonse_ratio_dong"] = jeonse["median"].to_numpy(float) / sale.to_numpy(float)
    result["jeonse_dong_n"] = jeonse["size"].fillna(0).to_numpy(float)
    return result


def compute(db, keys, anchor):
    if not db.execute("SELECT to_regclass('rent_trades')").fetchone()[0]:
        return _empty(keys, "no_table")
    first, last = window(anchor)
    names = sorted({cid.split(" ")[1] for cid in keys.complex_id})
    codes = [code for code, name in DISTRICTS.items() if name in names]
    period = (first.start_time.date(), (last + 1).start_time.date())
    # Contracts of excluded complexes after their exclusion date are left out, as their sales are.
    rows = db.execute("""
        SELECT r.complex_id, r.district, r.dong, r.contract_date, r.area, r.deposit_manwon::float8
        FROM rent_trades r
        WHERE r.district = ANY(%s::text[]) AND r.contract_date >= %s AND r.contract_date < %s
          AND r.monthly_rent_manwon = 0 AND r.deposit_manwon > 0
          AND NOT EXISTS (SELECT 1 FROM complex_training_exclusions x
                          WHERE x.complex_id = r.complex_id AND r.contract_date >= x.exclude_from)
        """, (codes, *period)).fetchall()
    rents = pd.DataFrame([(cid, f"{DISTRICTS[code]} {dong}", day, area, deposit)
                          for cid, code, dong, day, area, deposit in rows],
                         columns=["complex_id", "dong", "contract_date", "area", "deposit_manwon"])
    cursor = db.execute("""
        SELECT t.complex_id, t.contract_date, t.area::float8, t.price_manwon::float8, c.built
        FROM trades t JOIN complexes c USING (complex_id)
        WHERE split_part(t.complex_id, ' ', 2) = ANY(%s::text[]) AND NOT t.is_cancelled
          AND t.contract_date >= %s AND t.contract_date < %s
          AND NOT EXISTS (SELECT 1 FROM complex_training_exclusions x
                          WHERE x.complex_id = t.complex_id AND t.contract_date >= x.exclude_from)
        """, (names, *period))
    sales = pd.DataFrame(cursor.fetchall(),
                         columns=["complex_id", "contract_date", "area", "price_manwon", "built"])
    if len(sales):
        sales = sales.loc[valid_trades(sales, pd.to_datetime(sales.contract_date))]
    return compute_frame(rents, sales, keys, anchor)
