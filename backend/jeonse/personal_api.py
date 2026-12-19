"""Read-only personal rental comparisons and independently gated activity badges."""
import os
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from database import connect
from . import personal
from .activity_api import origin, predict

def no_store(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(dependencies=[Depends(no_store)])
BASE = "/api/personal"
FLAG = "JIPFIT_JEONSE_PERSONAL_ACTIVITY"


def enabled():
    return os.getenv(FLAG, "false").lower() == "true"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Search(Strict):
    district: str = Field(min_length=1, max_length=12)
    low: float = Field(ge=0, lt=10000)
    high: float = Field(gt=0, le=10000)
    budget: int = Field(gt=0, le=100000000)
    page: int = Field(default=0, ge=0, le=10000)


class Pair(Strict):
    complex_id: str = Field(min_length=1, max_length=256)
    area: str = Field(pattern=r"^[0-9]{1,6}(\.[0-9]{1,18})?$")


class Renewal(Pair):
    district: str = Field(min_length=1, max_length=12)
    deposit: int = Field(gt=0, le=100000000)


class Activity(Strict):
    items: list[Pair] = Field(min_length=1, max_length=64)


@router.get(BASE + "/config")
def config():
    month = origin()
    return {"enabled": enabled(), "origin_month": f"{month // 12:04}-{month % 12 + 1:02}"}


@router.get(BASE + "/districts")
def districts():
    with connect() as db:
        return personal.districts(db)


@router.get(BASE + "/homes")
def homes(district: str):
    with connect() as db:
        try:
            return personal.homes(db, district)
        except ValueError:
            raise HTTPException(422) from None


@router.post(BASE + "/search")
def search(data: Search):
    if data.low >= data.high:
        raise HTTPException(422)
    with connect() as db:
        try:
            return personal.search(db, **data.model_dump())
        except ValueError:
            raise HTTPException(422) from None


@router.post(BASE + "/renewal")
def renewal(data: Renewal):
    with connect() as db:
        try:
            return personal.renewal(db, **data.model_dump())
        except ValueError:
            raise HTTPException(422, "단지와 전용면적을 확인하세요.") from None


@router.post(BASE + "/activity")
def activity(request: Request, data: Activity):
    if not enabled():
        raise HTTPException(404)
    pairs = [(p.complex_id, p.area) for p in data.items]
    if any(not cid.strip() or Decimal(area) <= 0 for cid, area in pairs):
        raise HTTPException(422)
    results = predict(request, pairs)
    if not enabled():
        raise HTTPException(404)
    if len(results) != len(pairs):
        raise HTTPException(503)
    out = []
    for (cid, area), body in zip(pairs, results, strict=True):
        if body["status"] not in {"ok", "insufficient"}:
            raise HTTPException(503)
        if body["status"] == "ok" and body["exclusive_m2"] != area:
            raise HTTPException(503)
        out.append(dict(complex_id=cid, area=area, grade=body["grade"],
                        zero_active_notice=body["zero_active_notice"],
                        zero_active_message=body.get("zero_active_message")))
    return out
