"""Physical complex fundamentals for long-horizon excess-return differentiation (plan-long-horizon §2-3).

Reads static building attributes from `complex_building_info`, `complex_facilities`, `complex_unit_types`,
and `complexes.built`. Gracefully returns NaN for any table not yet populated.
"""
from collections import defaultdict
from functools import partial
import json
from statistics import mean
import math
import numpy as np
import pandas as pd

from feature_registry import FeatureDef
from molit import area_group


def _definition(name, unit, description):
    return FeatureDef(name, unit, description, kind="extra", asof="static", missing="nan")


FEATURES = [
    _definition("vl_rat", "%", "건축물대장 용적률"),
    _definition("bc_rat", "%", "건축물대장 건폐율"),
    _definition("recon_headroom", "지수", "연식과 용적률 여유 기반 노후 정비 잠재력 물리 지표"),
    _definition("exclusive_ratio", "비율", "공급면적 대비 전용면적 비율"),
    _definition("log_households", "log", "단지 총 세대수의 자연로그"),
    _definition("parking_per_hh", "대/세대", "세대당 주차대수"),
    _definition("elem_school_dist_m", "m", "가장 가까운 초등학교까지의 직선거리"),
]
DIAGNOSTICS = ("fundamentals_missing",)


def _empty(keys, reason):
    result = keys[["complex_id", "area_group"]].reset_index(drop=True)
    for definition in FEATURES:
        result[definition.name] = np.nan
    return result.assign(fundamentals_missing=reason)


def _elem_dist(schools_value):
    if not schools_value:
        return np.nan
    items = json.loads(schools_value) if isinstance(schools_value, str) else schools_value
    for row in items or ():
        if len(row) >= 3 and row[1] == "초등학교" and row[2] is not None:
            return float(row[2])
    return np.nan


def compute_frame(built_map, building_map, facilities_map, excl_map, keys, anchor):
    """Pure computation from pre-fetched maps keyed by complex_id / (complex_id, area_group)."""
    anchor_year = pd.Period(anchor, freq="M").year
    if not (building_map or facilities_map or excl_map):
        return _empty(keys, "no_data")

    vl_list, bc_list, head_list, excl_list, log_hh_list, park_list, elem_list = [], [], [], [], [], [], []
    for cid, ag in zip(keys.complex_id, keys.area_group):
        binfo = building_map.get(cid) or {}
        finfo = facilities_map.get(cid) or {}

        vl = binfo.get("vl_rat")
        bc = binfo.get("bc_rat")
        vl_f = float(vl) if vl is not None and math.isfinite(float(vl)) else np.nan
        bc_f = float(bc) if bc is not None and math.isfinite(float(bc)) else np.nan

        built = built_map.get(cid)
        if built is not None and math.isfinite(float(built)) and math.isfinite(vl_f):
            age = max(0.0, float(anchor_year) - float(built))
            head = max(0.0, age - 25.0) * max(0.0, 250.0 - vl_f) / 100.0
        else:
            head = np.nan

        excl = excl_map.get((cid, int(ag)))
        excl_f = float(excl) if excl is not None and math.isfinite(float(excl)) else np.nan

        hh = finfo.get("households")
        if hh is None or hh <= 0:
            hh = binfo.get("hhld_cnt")
        log_hh = math.log(float(hh)) if hh is not None and float(hh) > 0 else np.nan

        park = finfo.get("parking")
        park_f = float(park) if park is not None and math.isfinite(float(park)) else np.nan
        elem_f = _elem_dist(finfo.get("schools"))

        vl_list.append(vl_f)
        bc_list.append(bc_f)
        head_list.append(head)
        excl_list.append(excl_f)
        log_hh_list.append(log_hh)
        park_list.append(park_f)
        elem_list.append(elem_f)

    result = keys[["complex_id", "area_group"]].reset_index(drop=True)
    result["vl_rat"] = vl_list
    result["bc_rat"] = bc_list
    result["recon_headroom"] = head_list
    result["exclusive_ratio"] = excl_list
    result["log_households"] = log_hh_list
    result["parking_per_hh"] = park_list
    result["elem_school_dist_m"] = elem_list
    result["fundamentals_missing"] = "ok"
    return result


def prepare_panel(db, keys):
    has_binfo, has_fac, has_unit = db.execute(
        "SELECT to_regclass('complex_building_info'), to_regclass('complex_facilities'), "
        "to_regclass('complex_unit_types')"
    ).fetchone()
    if not any((has_binfo, has_fac, has_unit)):
        return partial(_empty_for_anchor, reason="no_table")
    ids = list(dict.fromkeys(keys.complex_id))
    built_map = {
        cid: built
        for cid, built in db.execute(
            "SELECT complex_id, built FROM complexes WHERE complex_id = ANY(%s::text[])", (ids,)
        ).fetchall()
    }
    building_map = {}
    if has_binfo:
        for cid, bc, vl, hh in db.execute(
            "SELECT complex_id, bc_rat, vl_rat, hhld_cnt FROM complex_building_info "
            "WHERE complex_id = ANY(%s::text[])",
            (ids,),
        ).fetchall():
            building_map[cid] = {"bc_rat": bc, "vl_rat": vl, "hhld_cnt": hh}
    facilities_map = {}
    if has_fac:
        for cid, hh, park, schools in db.execute(
            "SELECT complex_id, households, parking, schools FROM complex_facilities "
            "WHERE complex_id = ANY(%s::text[])",
            (ids,),
        ).fetchall():
            facilities_map[cid] = {"households": hh, "parking": park, "schools": schools}
    ratios = defaultdict(list)
    if has_unit:
        for cid, exclusive, supply in db.execute(
            "SELECT complex_id, exclusive_area, supply_area FROM complex_unit_types "
            "WHERE complex_id = ANY(%s::text[]) AND exclusive_area IS NOT NULL AND supply_area > 0",
            (ids,),
        ).fetchall():
            ratios[cid, area_group(exclusive)].append(exclusive / supply)
    excl_map = {key: mean(values) for key, values in ratios.items()}
    return partial(compute_frame, built_map, building_map, facilities_map, excl_map)


def _empty_for_anchor(keys, anchor, *, reason):
    return _empty(keys, reason)


def compute(db, keys, anchor):
    return prepare_panel(db, keys)(keys, anchor)
