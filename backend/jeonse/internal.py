"""Manual JP8 app. Bind exclusively to 127.0.0.1 with --no-proxy-headers."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import logging
import re
from threading import Lock

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from psycopg.rows import tuple_row

import database
from .shadow import Shadow


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
app.state.service = None
lock = Lock()
RAW = "/internal/jeonse/raw"


def origin():
    now = datetime.now(timezone(timedelta(hours=9)))
    return now.year * 12 + now.month - 1


@app.middleware("http")
async def local_only(request, call_next):
    if (not request.client or request.client.host not in ("127.0.0.1", "::1")
            or not re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]+)?",
                                request.headers.get("host", ""))
            or any(h in request.headers for h in ("origin", "forwarded", "x-forwarded-for",
                                                   "x-forwarded-host", "x-real-ip", "sec-fetch-site"))):
        return JSONResponse({"status": "forbidden"}, status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


def run(*key):
    with lock:
        try:
            t = origin()
            if app.state.service is None:
                app.state.service = Shadow()
            service = app.state.service
            with database.connect() as db:
                db.row_factory = tuple_row
                result = service.predict(db, t, *key) if key else service.publish(db, t)
            if t != origin():
                raise ValueError("month changed")
            return result
        except Exception as exc:
            logging.getLogger(__name__).warning("Shadow unavailable (%s)", type(exc).__name__)
            raise HTTPException(503, "unavailable") from None


@app.post("/internal/jeonse/publish")
def publish(request: Request):
    if (request.query_params or request.headers.get("content-length", "0") != "0"
            or "transfer-encoding" in request.headers):
        raise HTTPException(422)
    return run()


@app.get(RAW)
@app.get("/internal/jeonse/range")
def price_range(request: Request, district: str, aptSeq: str, area_exact: str):
    if (len(request.query_params.multi_items()) != 3 or not re.fullmatch("[0-9]{5}", district)
            or not aptSeq.strip() or len(aptSeq) > 80
            or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,18})?", area_exact)
            or Decimal(area_exact) <= 0):
        raise HTTPException(422)
    result = run(district, aptSeq, area_exact)
    if request.url.path == RAW and "raw" in result:
        return {"status": "ok", "origin_month": result["origin_month"], "unit": result["unit"],
                "raw": result["raw"], "calibrated": result["status"] == "ok"}
    code = 503 if result["status"] == "calibration_unavailable" else 200
    return JSONResponse({k: v for k, v in result.items() if k != "raw"}, status_code=code)
