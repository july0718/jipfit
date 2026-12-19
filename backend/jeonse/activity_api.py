"""Public JP6 grades for exact exclusive areas."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import logging
import re

from fastapi import APIRouter, HTTPException, Request, Response
from psycopg.rows import tuple_row

from database import connect
from .activity import Activity, GRADES, NOTICE, failure
from .activity_features import Incomplete

PUBLIC = "/api/rentals/activity"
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
