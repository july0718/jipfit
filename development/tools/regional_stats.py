"""Offline regional statistics. Run from the workspace, outside all serving paths."""
import csv
import hashlib
import io
import json
import math
import runpy
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
DISTRICTS = runpy.run_path(str(ROOT / "jipfit/backend/districts.py"))["DISTRICTS"]
OUT = ROOT / "D0-D5/regional"
BOOK = "jipfit-model-lab/data/G1pp/kb/202611_월간 주택 시계열.xlsx"
SHA = "2c8ba0bd95fc810ac8c33dd5425a7e9bbc457f29644970002b601d1fa1ed1da3"
BREAKS = {"2022-11", "2026-04"}
FORMULA = "common-60-linear-cagr120-v1"


def month(year, number):
    if not 1 <= number <= 12:
        raise ValueError("invalid month")
    return year * 12 + number - 1


def label(index):
    return f"{index // 12:04}-{index % 12 + 1:02}"


@dataclass(frozen=True)
class Series:
    source: str
    version: str
    sha256: str
    base: str
    district: str
    kind: str


def read_kb():
    import openpyxl

    raw = (ROOT / BOOK).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA:
        raise ValueError("unreviewed KB edition")
    workbook = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        for kind, sheet in (("sale", "2.매매APT"), ("jeonse", "6.전세APT")):
            rows = workbook[sheet].iter_rows(max_col=31, values_only=True)
            title, regions, names = next(rows), next(rows), next(rows)
            if "2026.01=100.0" not in title[0] or regions[2] != "서울특별시":
                raise ValueError("unexpected base or region")
            columns = {names[i]: i for i in (*range(4, 18), *range(19, 30))}
            if len(columns) != 25 or columns.keys() != set(DISTRICTS.values()):
                raise ValueError("district mapping")
            year = None
            for row_number, row in enumerate(rows, 4):
                if row_number < 197:  # first year marker for 2002
                    continue
                stamp = row[0]
                if str(stamp).endswith(".1") and len(str(stamp)) == 6:
                    year, number = int(str(stamp)[:4]), 1
                elif str(stamp).isdigit() and 2 <= int(stamp) <= 12 and year:
                    number = int(stamp)
                else:
                    raise ValueError(f"invalid calendar at {sheet}!A{row_number}")
                index = month(year, number)
                if index < month(2002, 12):
                    continue
                for code, name in DISTRICTS.items():
                    key = Series("KB", "2026-11", SHA, "2026-01", code, kind)
                    yield key, index, row[columns[name]], label(index) not in BREAKS
    finally:
        workbook.close()


def normalize(records, start, as_of):
    """One calendar per exact source/version/region/tenure. No forward fill."""
    grouped = defaultdict(lambda: defaultdict(list))
    for key, index, value, linked in records:
        if start <= index <= as_of:
            grouped[key][index].append((value, linked))
    for key, values in sorted(grouped.items(), key=lambda pair: str(pair[0])):
        rows = []
        for index in range(start, as_of + 1):
            cells = values[index]
            value, linked = cells[0] if len(cells) == 1 else (None, False)
            if len(cells) > 1:
                status = "duplicate"
            elif value is None:
                status = "missing"
            elif type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                status = "invalid"
            elif label(index) == key.base and not math.isclose(value, 100):
                status = "wrong_base"
            else:
                status = "ok"
            rows.append(dict(month=label(index), index=value if status == "ok" else None,
                             linked_to_previous=linked is True, status=status))
        yield key, rows


def percentile(values, q):
    position = (len(values) - 1) * q
    lower = int(position)
    return values[lower] + (values[math.ceil(position)] - values[lower]) * (position - lower)


def derive(key, rows):
    """Use normalized months through t only, lag 0 for this historical snapshot."""
    if key.kind != "sale":
        return {}
    starts = []
    run = 0
    for i, row in enumerate(rows):
        if row["status"] != "ok":
            run = 0
        else:
            run = run + 1 if row["linked_to_previous"] else 1
        if run >= 61:
            starts.append(i - 60)
    meta = dict(**asdict(key), formula=FORMULA, unit="%", as_of=rows[-1]["month"])
    result = {}
    if starts:
        quantiles = {}
        for horizon in (36, 60):
            returns = sorted(100 * (rows[s + horizon]["index"] / rows[s]["index"] - 1)
                             for s in starts)
            quantiles[str(horizon)] = [percentile(returns, q) for q in (.25, .5, .75)]
        result["scenario"] = dict(**meta, start=rows[starts[0]]["month"],
                                  end=rows[starts[-1] + 60]["month"], n=len(starts),
                                  overlapping=True, p25_p50_p75=quantiles)
    if run >= 121:
        ratio = rows[-1]["index"] / rows[-121]["index"]
        result["history"] = dict(**meta, start=rows[-121]["month"], end=rows[-1]["month"],
                                 n=121, cagr=100 * (ratio ** .1 - 1))
    return result


@dataclass(frozen=True)
class Permission:
    source: str
    version: str
    sha256: str
    metric: str
    base: str
    evidence: str = ""
    scope: str = ""
    attribution: str = ""
    approver: str = ""
    reviewed: date | None = None
    expires: date | None = None
    verified: bool = False
    fields: tuple = ()


def preview(stats, permissions, today, *, scenario=False, history=False):
    """Stateless synthetic release check. Never cache a prior approval."""
    result = {}
    for metric, enabled in (("scenario", scenario), ("history", history)):
        row = stats.get(metric)
        if enabled is not True or not row or row["kind"] != "sale":
            continue
        allowed = {"source", "version", "district", "start", "end", "n", "unit", "formula"}
        allowed.update(("overlapping", "p25_p50_p75") if metric == "scenario" else ("cagr",))
        grants = [p for p in permissions if (p.source, p.version, p.sha256, p.metric, p.base) ==
                  (row["source"], row["version"], row["sha256"], metric, row["base"])]
        if len(grants) != 1:
            continue
        p = grants[0]
        allowed.add("attribution")
        if (p.verified is True and type(p.reviewed) is date and type(p.expires) is date
                and p.reviewed <= today <= p.expires
                and all(isinstance(s, str) and s.strip() for s in (p.source, p.version, p.sha256,
                                            p.base, p.evidence, p.scope,
                                            p.attribution, p.approver))
                and set(p.fields) == allowed and row["formula"] == FORMULA):
            result[metric] = {field: row[field] for field in p.fields if field != "attribution"}
            result[metric]["attribution"] = p.attribution
    return result


def main():
    monthly, quality, stats = [], [], []
    permissions = [Permission("KB", "2026-11", SHA, metric, "2026-01")
                   for metric in ("scenario", "history")]
    for key, rows in normalize(read_kb(), month(2002, 12), month(2026, 11)):
        monthly.extend(dict(**asdict(key), **row) for row in rows)
        issues = [r for r in rows if r["status"] != "ok"]
        stats_by_metric = derive(key, rows)
        quality.append(dict(**asdict(key), name=DISTRICTS[key.district], n=len(rows),
                            valid=len(rows) - len(issues),
                            issues=" ".join(r["month"] + "/" + r["status"] for r in issues),
                            unlinked=" ".join(r["month"] for r in rows if not r["linked_to_previous"]),
                            starts=stats_by_metric.get("scenario", {}).get("n", 0),
                            history="history" in stats_by_metric))
        if stats_by_metric:
            stats.append(stats_by_metric)
    if len(quality) != 50 or len(monthly) != 14400:
        raise ValueError("incomplete KB extraction")
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in (("monthly", monthly), ("quality", quality)):
        with (OUT / f"{name}.csv").open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=data[0].keys())
            writer.writeheader()
            writer.writerows(data)
    audit = dict(source=BOOK, sha256=SHA, vintage="2026-11", housing="아파트",
                 sheets={"sale": "2.매매APT", "jeonse": "6.전세APT"},
                 definition="KB 월간 표본조사 가격지수, 조사개요 18~25행 및 37~38행, 2026.01=100",
                 continuity="동일 판본 내 전기대비. 조사개요 30~33행에 표본확대 설명. "
                            "구별 접속 대조 미확인으로 2022-11, 2026-04 진입 구간 제외",
                 reuse="미확인", switches={"scenario": False, "history": False},
                 permissions=[asdict(p) for p in permissions])
    for name, data in (("audit", audit), ("internal", stats)):
        (OUT / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2,
                                                    allow_nan=False), encoding="utf-8")
    print(len(monthly), len(quality), sum(r["valid"] for r in quality), len(stats))


if __name__ == "__main__":
    main()
