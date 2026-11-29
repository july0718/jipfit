GWANGJIN = "11215"
DISTRICTS = {
    "11215": "광진구", "11200": "성동구", "11110": "종로구", "11140": "중구",
    "11170": "용산구", "11230": "동대문구", "11260": "중랑구", "11290": "성북구",
    "11305": "강북구", "11320": "도봉구", "11350": "노원구", "11380": "은평구",
    "11410": "서대문구", "11440": "마포구", "11470": "양천구", "11500": "강서구",
    "11530": "구로구", "11545": "금천구", "11560": "영등포구", "11590": "동작구",
    "11620": "관악구", "11650": "서초구", "11680": "강남구", "11710": "송파구",
    "11740": "강동구",
}
KAPT_LOCK_BASE = 2_000_000  # Plus a district code: that district's monthly metadata stages and lifecycle applies.


def trade_lock_id(code):
    """The advisory lock of one district's stored trades; 광진구 keeps its pilot-era number."""
    return 1121505 if code == GWANGJIN else int(code)


def lock_district_writes(db, codes):
    """Both locks of these districts: every trade lock first, then every metadata lock, each in code order.

    The daily refresh takes only trade locks and the K-apt stage only metadata locks, and neither then waits
    for the other kind, so callers that need both take them in this one order and cannot deadlock.
    """
    codes = sorted(set(codes))
    for code in codes:
        db.execute("SELECT pg_advisory_xact_lock(%s)", (trade_lock_id(code),))
    for code in codes:
        db.execute("SELECT pg_advisory_xact_lock(%s)", (KAPT_LOCK_BASE + int(code),))
