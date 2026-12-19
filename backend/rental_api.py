from fastapi import APIRouter, HTTPException, Query, Request

from database import connect
from jeonse.dashboard import report
from rentals import rental_report

router = APIRouter()


@router.get("/api/rentals")
def list_rentals(request: Request, complex_id: str = Query(min_length=1, pattern=r"\S"),
                 area_group: int = Query(gt=0), months: int = 6, exact: bool = False):
    if months not in (6, 12):
        raise HTTPException(422, "조회 기간은 6개월 또는 12개월입니다.")
    if exact:
        model = getattr(request.app.state, "activity", None)
        extra = [area for cid, area in getattr(model, "allowed", ()) if cid == complex_id]
        with connect() as db:
            return report(db, complex_id, area_group, months, extra)
    return rental_report(complex_id, area_group, months)
