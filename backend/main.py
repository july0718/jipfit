from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging
import os
import threading
import time

from pathlib import Path
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse
from fastapi import FastAPI, HTTPException, Query
import accounts
from account_api import router
from rental_api import router as rental_router
from jeonse import activity_api, personal_api
from database import connect
from districts import DISTRICTS
from district_summary import average_return, district_summaries
from facilities import SOURCES as FACILITY_SOURCES

from complex_list import load_home_rows
import molit
from inference import (explanation, forecast, indexed_reference_enabled, load_explain_baseline, load_model,
                       model_fingerprint, unservable, approved_bytes, ModelApprovalError)
from public_forecast import public_prediction, public_rows
from sale_range24 import sale_ranges
from performance_report import load_performance
from unit_types import group_pyeongs, pyeong, supply_statuses


@asynccontextmanager
async def lifespan(app):
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(1121506)")
        db.execute((Path(__file__).parent / "db/trade_status.sql").read_text(encoding="utf-8"))
        db.execute((Path(__file__).parent / "db/regions.sql").read_text(encoding="utf-8"))
        db.execute((Path(__file__).parent / "db/trade_revisions.sql").read_text(encoding="utf-8"))
        db.execute((Path(__file__).parent / "db/metadata_refresh.sql").read_text(encoding="utf-8"))
        db.execute((Path(__file__).parent / "db/user_accounts.sql").read_text(encoding="utf-8"))
        db.execute((Path(__file__).parent / "db/forecast_performance.sql").read_text(encoding="utf-8"))
        db.execute((Path(__file__).parent / "db/long_horizon.sql").read_text(encoding="utf-8"))
    app.state.model = load_model()
    model_fingerprint()  # Read together with the model, so both describe the same file.
    app.state.explain_baseline = load_explain_baseline(app.state.model)
    activity_api.startup(app)
    activity_api.warmup(app)
    stop = threading.Event()
    if LIST_CACHE_SECONDS > 0:
        threading.Thread(target=keep_lists_ready, args=(stop,), name="list-refresh", daemon=True).start()
    yield
    stop.set()


app = FastAPI(title="집핏 예측 API", lifespan=lifespan)
app.include_router(router)
app.include_router(rental_router)
app.include_router(activity_api.router)
app.include_router(personal_api.router)


@app.exception_handler(ModelApprovalError)
async def model_unavailable(request, exc):
    return JSONResponse({"detail": "예측 모델 승인 정보를 확인할 수 없습니다. 담당자 확인이 필요합니다."}, status_code=503)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    if request.url.path.startswith("/api/account"):
        return JSONResponse({"detail": "아이디·이메일·인증번호·비밀번호 또는 선택 항목의 입력 형식을 확인해 주세요."}, status_code=422)
    return await request_validation_exception_handler(request, exc)


@app.exception_handler(accounts.Busy)
async def hash_busy(request, exc):
    return JSONResponse({"detail": "요청이 많습니다. 잠시 후 다시 시도해 주세요."}, status_code=503)


@app.get("/api/health")
def health():
    with connect() as db:
        db.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/api/performance")
def performance():
    # The approval check and the flag are read on every request; only the stored aggregates are kept.
    current = {**model_fingerprint(), "indexed_reference": indexed_reference_enabled()}
    return {**_kept("performance", _load_performance), "current_model": current}


def _load_performance():
    with connect() as db:
        return load_performance(db, None)


@app.get("/api/districts")
def list_districts():
    # The forecast averages come from the prepared lists and need an approved model, so they are read on every
    # request; only the database part is kept.
    bounds, summaries = _kept("districts", _load_districts)
    averages = forecast_averages()
    return [{"code": code, "name": name, "bounds": bounds.get(name),
             "summary": {**summaries[name], "forecast_return_12m": averages.get(name)} if name in summaries else None}
            for code, name in DISTRICTS.items()]


def _load_districts():
    with connect() as db:
        areas = db.execute("""
            SELECT split_part(complex_id, ' ', 2) AS name,
                   min(latitude) AS south, min(longitude) AS west,
                   max(latitude) AS north, max(longitude) AS east
            FROM complexes
            WHERE latitude BETWEEN 33 AND 39 AND longitude BETWEEN 124 AND 132
            GROUP BY 1
        """).fetchall()
        summaries = district_summaries(db)
    return {row["name"]: [row[k] for k in ("south", "west", "north", "east")] for row in areas}, summaries


LIST_CACHE_SECONDS = int(os.environ.get("JIPFIT_LIST_CACHE_SECONDS", "300"))
_list_cache = {}
_list_locks = {}
_list_locks_guard = threading.Lock()


def clear_list_cache():
    with _list_locks_guard:
        _list_cache.clear()


def _list_lock(key):
    with _list_locks_guard:
        return _list_locks.setdefault(key, threading.Lock())


def _fresh_rows(key):
    entry = _list_cache.get(key)
    if entry and time.monotonic() - entry[0] < LIST_CACHE_SECONDS:
        return entry[1]
    return None


def _kept(key, compute):
    """compute()'s answer, kept for LIST_CACHE_SECONDS like a district's list. Requests for one key compute it
    once between them, and an error is not kept."""
    if LIST_CACHE_SECONDS <= 0:
        return compute()
    with _list_lock(key):
        value = _fresh_rows(key)
        if value is None:
            value = compute()
            _list_cache[key] = (time.monotonic(), value)
        return value


def _load_rows(district, include_sort):
    with connect() as db:
        return load_home_rows(db, district=district, include_sort=include_sort, model=app.state.model)


def forecast_averages():
    """{district: mean 1-year forecast} from the lists already prepared for /api/complexes; nothing is computed here.

    Empty until every district's list is there, so the districts are never compared with only some of the others."""
    entries = {name: _list_cache.get((name, True)) for name in DISTRICTS.values()}
    oldest = time.monotonic() - 3 * LIST_CACHE_SECONDS
    if any(entry is None or entry[0] < oldest for entry in entries.values()):
        return {}
    try:
        approved_bytes()
    except ModelApprovalError:
        return {}
    return {name: average_return(rows, 12) for name, (_, rows) in entries.items()}


def keep_lists_ready(stop):
    """Computes every district's list ahead of the visitors and again before it expires.

    The lock is not taken: a request keeps getting the list it has while the next one is computed. A district
    that fails is left to expire, and the next request for it computes and reports the error as before."""
    while not stop.is_set():
        for district in DISTRICTS.values():
            try:
                rows = _load_rows(district, True)
                _list_cache[district, True] = (time.monotonic(), rows)
            except Exception as exc:
                logging.getLogger(__name__).warning("List refresh failed: %s (%s)", district, type(exc).__name__)
            if stop.wait(0.1):      # Leaves room for the visitors' own requests.
                return
        stop.wait(LIST_CACHE_SECONDS * 0.7)


@app.get("/api/complexes")
def list_complexes(include_sort: bool = False, district: str | None = None):
    if district is None:
        raise HTTPException(422, "자치구를 지정해 주세요.")
    if district not in DISTRICTS.values():
        raise HTTPException(422, "지원하지 않는 자치구입니다.")
    if include_sort:
        approved_bytes()
    if LIST_CACHE_SECONDS <= 0:
        return public_rows(_load_rows(district, include_sort))
    key = (district, include_sort)
    with _list_lock(key):
        rows = _fresh_rows(key)
        if rows is None:
            rows = _load_rows(district, include_sort)
            _list_cache[key] = (time.monotonic(), rows)
        return public_rows(rows)


@app.get("/api/facilities")
def list_facilities(district: str | None = None):
    if district not in DISTRICTS.values():
        raise HTTPException(422, "지원하지 않는 자치구입니다.")
    with connect() as db:
        labels = {row["source"]: row["label"]
                  for row in db.execute("SELECT source, label FROM facility_sources").fetchall()}
        rows = db.execute("""
            SELECT complex_id, households, parking, station, schools FROM complex_facilities
            WHERE split_part(complex_id, ' ', 2) = %s
        """, (district,)).fetchall()
    return {"sources": [labels[source] for source in FACILITY_SOURCES if source in labels],
            "items": {row.pop("complex_id"): row for row in rows}}


@app.get("/api/complex")
def complex_detail(complex_id: str = Query(min_length=1)):
    with connect() as db:
        detail = db.execute("""
            SELECT complex_id, name, address, built, latitude, longitude
            FROM complexes WHERE complex_id = %s
        """, (complex_id,)).fetchone()
        if detail is None:
            raise HTTPException(404, "단지를 찾을 수 없습니다.")
        detail["area_groups"] = db.execute("""
            SELECT area_group, representative_area FROM area_groups
            WHERE complex_id = %s ORDER BY area_group
        """, (complex_id,)).fetchall()
        pyeongs = group_pyeongs(db, "complex_id = %s", (complex_id,))
        inputs = db.execute("""
            SELECT m.*, a.representative_area
            FROM model_inputs m JOIN area_groups a USING (complex_id, area_group)
            JOIN district_input_months d ON d.district = split_part(m.complex_id, ' ', 2) AND d.month = m.month
            WHERE m.complex_id = %s
        """, (complex_id,)).fetchall()
        ranges = sale_ranges(inputs)
        for group in detail["area_groups"]:
            group["range_24"] = ranges.get(group["area_group"])
            group["pyeong_min"], group["pyeong_max"] = pyeongs.get((complex_id, group["area_group"]), (None, None))
        detail["supply_status"] = supply_statuses(db, "complex_id = %s", (complex_id,)).get(complex_id)
        # The area group of the trades at this exact area; the rounded area is only the fallback for a type
        # without trades (62.50 m2 is group 60, but a 62.504 m2 trade is group 65).
        unit_rows = db.execute("""
            SELECT u.exclusive_area, u.supply_area, u.units,
                   (SELECT t.area_group FROM trades t
                    WHERE t.complex_id = u.complex_id AND round(t.area, 2) = u.exclusive_area
                    GROUP BY t.area_group ORDER BY count(*) DESC, t.area_group LIMIT 1) AS trade_area_group
            FROM complex_unit_types u WHERE u.complex_id = %s ORDER BY u.exclusive_area
        """, (complex_id,)).fetchall()
        detail["unit_types"] = []
        for row in unit_rows:
            trade_group = row.pop("trade_area_group")
            group = trade_group if trade_group is not None else molit.area_group(float(row["exclusive_area"]))
            detail["unit_types"].append({**row, "pyeong": pyeong(row["supply_area"]), "area_group": group})
        # Every district, 광진구 included, records its successful runs here.
        code = next((k for k, v in DISTRICTS.items() if v == complex_id.split(" ")[1]), None)
        detail["last_sync_at"] = db.execute("SELECT max(finished_at) AS ts FROM district_refresh_runs WHERE district=%s",
                                            (code,)).fetchone()["ts"]
        return detail


@app.get("/api/trades")
def list_trades(complex_id: str = Query(min_length=1), area_group: int = Query(gt=0)):
    with connect() as db:
        rows = db.execute("""
            SELECT t.contract_date, t.area, t.floor, t.price_manwon, t.is_cancelled, u.supply_area
            FROM trades t
            LEFT JOIN complex_unit_types u ON u.complex_id = t.complex_id AND u.exclusive_area = round(t.area, 2)
            WHERE t.complex_id = %s AND t.area_group = %s
            ORDER BY t.contract_date DESC, t.trade_id DESC
        """, (complex_id, area_group)).fetchall()
        # One 평형 per area group (the largest traded supply area); without one, each trade's own.
        group = group_pyeongs(db, "complex_id = %s AND area_group = %s", (complex_id, area_group)).get(
            (complex_id, area_group), (None, None))[1]
        for row in rows:
            row["pyeong"] = group if group is not None else pyeong(row["supply_area"])
        return rows


@app.get("/api/predict")
def predict(complex_id: str = Query(min_length=1), area_group: int = Query(gt=0),
            as_of: str | None = Query(default=None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")):
    fingerprint = model_fingerprint()
    if as_of is not None and as_of < fingerprint["cutoff"]:
        raise HTTPException(404, "이 달은 현재 예측 모델의 학습 기간 안이라 과거 예측을 다시 계산하지 않습니다.")
    with connect() as db:
        row = db.execute("""
            SELECT m.*, a.representative_area
            FROM model_inputs m JOIN area_groups a USING (complex_id, area_group)
            WHERE m.complex_id = %s AND m.area_group = %s
              AND m.month = COALESCE(%s, (SELECT d.month FROM district_input_months d WHERE d.district=split_part(m.complex_id,' ',2)))
            ORDER BY m.month DESC LIMIT 1
        """, (complex_id, area_group, as_of)).fetchone()
    if row is None:
        raise HTTPException(404, "선택한 단지와 면적군의 모델 입력이 없습니다.")
    if not row.get("month") or row["month"] < fingerprint["cutoff"]:
        raise HTTPException(404, "이 달은 현재 예측 모델의 학습 기간 안이라 과거 예측을 다시 계산하지 않습니다.")
    if unservable(app.state.model, row):
        raise HTTPException(404, "이 면적군은 이번 달 예측 입력이 부족합니다.")
    result = forecast(app.state.model, row)
    result["range_24"] = sale_ranges([row]).get(area_group)
    result["calculated_at"] = datetime.now(timezone.utc)
    result["model_version"] = fingerprint["model_version"]
    # Why the forecast moves (plan NEW-모델-설명기능 X4); null when the model has no baseline file.
    result["explanation"] = explanation(app.state.model, row, getattr(app.state, "explain_baseline", None))
    return public_prediction(result)
