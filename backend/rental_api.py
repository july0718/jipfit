from fastapi import APIRouter, HTTPException, Query

from rentals import rental_report

router = APIRouter()


@router.get("/api/rentals")
def list_rentals(complex_id: str = Query(min_length=1, pattern=r"\S"),
                 area_group: int = Query(gt=0), months: int = 6):
    if months not in (6, 12):
        raise HTTPException(422, "조회 기간은 6개월 또는 12개월입니다.")
    return rental_report(complex_id, area_group, months)
