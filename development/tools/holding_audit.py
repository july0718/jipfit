"""D2 local seed comparison only. Run from the workspace root without a DB."""
from collections import Counter, defaultdict
import csv
from datetime import date
import json
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[2] / "backend"
OUTPUT = BACKEND.parents[1] / "D0-D5" / "holding"
AS_OF = date(2026, 12, 19)
LEVELS = ("초등학교", "중학교", "고등학교")


def observed(value, cutoff):
    try:
        parsed = date.fromisoformat(value)
        return value == parsed.isoformat() and parsed <= cutoff
    except (TypeError, ValueError):
        return False


def construction(rows, cutoff):
    if not rows:
        return "결측"
    if len(rows) > 1:
        return "상충" if len({r["built"] for r in rows}) > 1 else "중복"
    row = rows[0]
    year = str(row.get("built"))
    if len(year) != 4 or not year.isdecimal() or not 1000 <= int(year) <= cutoff.year:
        return "연도 오류 또는 준공 전"
    if not row.get("source") or not observed(row.get("as_of"), cutoff):
        return "출처 또는 기준일 미확인"
    if int(year) > date.fromisoformat(row["as_of"]).year:
        return "연도 오류 또는 준공 전"
    return "확인"


def schedules(rows, cutoff):
    """Resolve official project revisions known by cutoff. Never revive an older plan."""
    groups = defaultdict(list)
    for row in rows:
        key = row.get("project_id")
        if not key or not key.strip():
            raise ValueError("공식 사업 식별자 결측")
        changed = row.get("changed") or row.get("published")
        if not observed(changed, date.max) or observed(changed, cutoff):
            groups[key].append(row)
    for key, versions in groups.items():
        if any(not observed(r.get("published"), cutoff) or
               not observed(r.get("changed") or r["published"], cutoff) or
               (r.get("changed") or r["published"]) < r["published"] for r in versions):
            yield key, "공표·변경일 미확인", None
            continue
        latest = max(r.get("changed") or r["published"] for r in versions)
        current = [r for r in versions if (r.get("changed") or r["published"]) == latest]
        row = current[0]
        if len(current) > 1:
            yield key, "중복 또는 상충", None
        elif (row.get("official") is not True or not row.get("source") or
              not row.get("region") or not observed(row.get("checked"), cutoff) or
              row["checked"] < latest):
            yield key, "공식 최신 일정 미확인", None
        elif row.get("status") == "cancelled":
            yield key, "취소", None
        elif (row.get("status") != "scheduled" or
              not observed(str(row.get("month")) + "-01", date.max) or
              row["month"] < cutoff.isoformat()[:7] or
              type(row.get("units")) is not int or row["units"] <= 0):
            yield key, "공식 최신 일정 미확인", None
        else:
            yield key, "예정", row


def read_rows(path):
    with (BACKEND / path).open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def audit():
    sys.path.insert(0, str(BACKEND))
    try:
        from facilities import valid, nearest
    finally:
        sys.path.pop(0)
    homes = read_rows("data/future_info_sources/complexes.csv")
    counts = Counter(r["complex_id"] for r in homes)
    years = defaultdict(list)
    for row in read_rows("db/gwangjin/complexes.csv"):
        years[row["complex_id"]].append(row)
    seed = BACKEND / "facilities_seed"
    schools, stations = [json.loads((seed / name).read_text(encoding="utf-8"))
                         for name in ("schools.json", "stations.json")]
    catalogs = {level: [(name, kind, y, x) for name, kind, _, y, x in schools["rows"]
                        if kind == level] for level in LEVELS}
    catalogs["역"] = stations["rows"]
    OUTPUT.mkdir(parents=True, exist_ok=True)
    missing = Counter()
    districts = Counter()
    with (OUTPUT / "comparison.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["단지키", "위도", "경도", "좌표 상태", "광진구 초기 준공연도", "준공 판정",
                         *[field for k in catalogs for field in (k, k + " 직선거리(m)")]])
        for home in homes:
            key = home["complex_id"]
            districts[key.split()[1]] += 1
            try:
                lat, lon = float(home["latitude"]), float(home["longitude"])
            except (TypeError, ValueError):
                lat = lon = None
            usable = counts[key] == 1 and valid(lat, lon)
            status = "기준일 미확인" if usable else "좌표 오류 또는 중복"
            year_status = construction(years[key], AS_OF)
            missing["준공", year_status] += 1
            missing["단지 좌표", status] += 1
            fields = []
            for kind, records in catalogs.items():
                target = nearest(lat, lon, records) if usable else None
                fields.extend([target[0], target[2]] if target else [None, None])
                if not target:
                    missing[kind, "최근접 산출 불가"] += 1
            writer.writerow([key, lat, lon, status, "|".join(r["built"] for r in years[key]),
                             year_status, *fields])
    with (OUTPUT / "missing.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["범위", "항목", "보류 사유", "대상 단지 수", "입주 예정 세대수"])
        for (kind, reason), count in sorted(missing.items()):
            writer.writerow(["전체", kind, reason, count, None])
        for district, count in sorted(districts.items()):
            writer.writerow([district, "입주", "공식 사업별 최신 일정·상태 미확인", count, None])
    (OUTPUT / "sources.md").write_text(
        f"# 보유 여건 대조 · {AS_OF} 검토\n\n"
        f"- 단지 좌표 {len(homes):,}행은 backend/data/future_info_sources/complexes.csv에서 읽었다. "
        "좌표 기준일이 없어 거리 산출은 내부 대조용으로 한정한다.\n"
        "- 준공연도는 backend/db/gwangjin/complexes.csv를 단지키로 연결했다. "
        "원출처와 기준일 미확인으로 연식 계산을 보류한다.\n"
        f"- backend/facilities_seed/schools.json은 {schools['source']}, "
        f"stations.json은 {stations['source']}이다. "
        "동일 단지 좌표에서 자료 내 최근접 대상을 facilities.nearest로 계산했다. "
        "동률은 원자료 순서로 선택한다. 배정이나 통근시간을 의미하지 않는다.\n"
        "- 입주는 공식 사업별 일정 원본이 없어 모든 구에서 보류한다. 빈칸은 미확인이다.\n",
        encoding="utf-8")


if __name__ == "__main__":
    audit()
