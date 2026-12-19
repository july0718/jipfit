"""Public JP6 grades for exact exclusive areas."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import logging
import re

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from psycopg.rows import tuple_row

from database import connect
from .activity import Activity, ExpansionLimit, GRADES, NOTICE, failure
from .activity_features import Incomplete

PUBLIC = "/api/rentals/activity"
MAP_BODY_LIMIT = 128 * 1024
KST = timezone(timedelta(hours=9))
LOG = logging.getLogger(__name__)
router = APIRouter()


def origin():
    now = datetime.now(KST)
    return now.year * 12 + now.month - 1


def startup(app):
    try:
        app.state.activity = Activity()
    except Exception as exc:
        LOG.warning("Activity unavailable (%s)", type(exc).__name__)
        app.state.activity = None


def warmup(app):
    model = app.state.activity
    if model is None:
        return
    try:
        with connect() as db:
            db.row_factory = tuple_row
            model.ensure_current(db, origin())
    except Exception as exc:
        LOG.warning("Activity warmup deferred (%s)", type(exc).__name__)


def public_body(result):
    status = result["status"]
    if status != "ok":
        if status == "insufficient":
            return {**failure(status), "message": "자료 부족"}
        return failure(status if status in ("insufficient", "updating") else "unavailable")
    if result["grade"] not in GRADES or type(result["zero_active_notice"]) is not bool:
        raise ValueError("invalid public status")
    body = {key: result[key] for key in (
        "status", "grade", "exclusive_m2", "origin_month", "data_through",
        "target_start", "target_end", "comparison", "zero_active_notice")}
    if body["zero_active_notice"]:
        body["zero_active_message"] = NOTICE
    return body


def predict(request: Request, pairs: list[tuple[str, str]]) -> list[dict]:
    model = getattr(request.app.state, "activity", None)
    if model is None:
        return [failure("unavailable") for _ in pairs]
    try:
        t = origin()
        with connect() as db:
            db.row_factory = tuple_row
            model.ensure_current(db, t)
            results = model.predict_batch(db, t, pairs)
        if t != origin():
            raise Incomplete("Origin changed")
        return [public_body(item) for item in results]
    except Incomplete:
        return [failure("updating") for _ in pairs]
    except Exception as exc:
        LOG.warning("Activity unavailable (%s)", type(exc).__name__)
        return [failure("unavailable") for _ in pairs]


def _query(request, response, limit):
    response.headers["Cache-Control"] = "no-store"
    query = request.query_params
    cid = query.get("complex_id", "")
    areas = query.getlist("exclusive_m2")
    if (set(query) != {"complex_id", "exclusive_m2"} or len(query.getlist("complex_id")) != 1
            or not cid.strip() or len(cid) > 256 or not 1 <= len(areas) <= limit
            or any(not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,18})?", area)
                   or Decimal(area) <= 0 for area in areas)):
        raise HTTPException(422, "요청 형식을 확인해 주세요.")
    return predict(request, [(cid, area) for area in areas])


@router.get(PUBLIC)
def activity(request: Request, response: Response):
    return _query(request, response, 1)[0]


@router.get(PUBLIC + "/batch")
def activities(request: Request, response: Response):
    return _query(request, response, 64)


class MapItem(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    complex_id: str = Field(min_length=1, max_length=256)
    area_group: int = Field(gt=0)


class MapQuery(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    items: list[MapItem] = Field(min_length=1, max_length=64)


class MapSummaryQuery(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


def _map_area(result):
    body = public_body(result)
    return {key: body[key] for key in (
        "exclusive_m2", "grade", "zero_active_notice", "zero_active_message") if key in body}


def _map_prediction(model, groups):
    if model is None:
        raise Incomplete("Model unavailable")
    t = origin()
    with connect() as db:
        db.row_factory = tuple_row
        if groups is None:
            edition, payload = model.map_summary(db, t)
        else:
            edition, month, grouped = model.predict_map(db, t, groups)
    if t != origin():
        raise Incomplete("Origin changed")
    if groups is None:
        return edition, payload
    items = [dict(complex_id=cid, area_group=group,
                  areas=[_map_area(result) for result in grouped[cid, group]])
             for cid, group in groups]
    return edition, dict(origin_month=month, items=items)


@router.post(PUBLIC + "/map")
async def activity_map(request: Request, response: Response):
    return await _map_response(request, response, summary=False)


@router.post(PUBLIC + "/map/summary")
async def activity_map_summary(request: Request, response: Response):
    return await _map_response(request, response, summary=True)


async def _map_response(request, response, *, summary):
    headers = {"Cache-Control": "no-store"}
    if request.headers.getlist("X-Jipfit-Action") != ["1"]:
        raise HTTPException(403, "다시 시도해 주세요.", headers=headers)
    try:
        if (request.query_params or
                request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json"):
            raise ValueError
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAP_BODY_LIMIT:
                raise HTTPException(413, "요청을 나누어 주세요.", headers=headers)
            raw.extend(chunk)
        if summary:
            MapSummaryQuery.model_validate_json(raw)
            groups = None
        else:
            query = MapQuery.model_validate_json(raw)
            groups = [(item.complex_id, item.area_group) for item in query.items]
            if any(not cid.strip() or "\x00" in cid for cid, _ in groups) or len(set(groups)) != len(groups):
                raise ValueError
    except ValueError:
        raise HTTPException(422, "요청 형식을 확인해 주세요.", headers=headers) from None
    try:
        model = getattr(request.app.state, "activity", None)
        edition, body = await run_in_threadpool(_map_prediction, model, groups)
    except ExpansionLimit:
        raise HTTPException(413, "요청을 나누어 주세요.", headers=headers) from None
    except Exception as exc:
        LOG.warning("Activity map unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, "전세 전망을 조회할 수 없습니다.", headers=headers) from None
    headers["X-Jipfit-Edition"] = edition
    if summary:
        return Response(body, media_type="application/json", headers=headers)
    response.headers.update(headers)
    return body
