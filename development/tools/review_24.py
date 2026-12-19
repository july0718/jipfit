"""Render the sealed 24R5 development records locally. No model or service imports."""

import csv
import hashlib
import io
import math
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "jipfit-model-lab/scripts/24R5"
OUTPUT = ROOT / "D0-D5/internal/review_24.html"
HASHES = {
    "04_joint/monthly.csv": "aabaa3a226cc7028f4766fd00c6394d36a8b706f106dbec5482aea6cd69e18d6",
    "04_joint/predictions.csv": "a038d5d86a9a363811c26077592d8b3caa1b531922523fe79627a91c2349f3b4",
    "05_sf/origins.csv": "27019d9f3c649d53b192cedfe38d989c4ae36944645bddfaa52e36c889a46677",
}
CASES = {
    "bond0": "채권 0% 대조",
    "bond50": "채권 50%",
    "demand50": "수요 50%",
    "joint": "수요+미시 50%",
}
NOTICE = "개발 표본 탐색 · 시점 적격 미판정 · 고객 공개 보류"


def shift(month, lag):
    year, m = map(int, month.split("-"))
    year, m = divmod(year * 12 + m - 1 + lag, 12)
    return f"{year:04}-{m+1:02}"


MONTHS = tuple(shift("2018-04", i) for i in range(78))


def read_rows(name):
    data = (SOURCE / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != HASHES[name]:
        raise ValueError(f"승인 기록 불일치 {name}")
    return csv.DictReader(io.StringIO(data.decode("utf-8-sig")))


def probability(value):
    p = float(value)
    if not 0 <= p <= 1:
        raise ValueError("확률 범위 오류")
    return p


def sf_values(row):
    t, lag = row["month"], int(row["lag"])
    # At issue t+lag, REB is available through issue−2 and training through issue−26.
    if lag not in (12, 14) or row["issue"] != shift(t, lag) or (
        row["seen"] != shift(t, lag - 2) or row["last_u"] != shift(t, lag - 26)
    ):
        raise ValueError("SF 발행·관측·훈련 시점 오류")
    return lag, (probability(row["base"]), probability(row["bond"]))


def records():
    initial = {t: {} for t in MONTHS}
    sf = {t: {} for t in MONTHS}
    for name in ("04_joint/monthly.csv", "04_joint/predictions.csv"):
        for row in read_rows(name):
            case = row.get("case", "joint")
            if case not in CASES or (name.endswith("monthly.csv") and case == "joint"):
                continue
            values = initial[row["month"]]
            # Only the forecast fields, never realized returns, labels or scores.
            lo, mid, hi = (float(row[key]) for key in ("q10", "q50", "q90"))
            if case in values or not -math.inf < lo <= mid <= hi < math.inf:
                raise ValueError("최초 전망 중복 또는 분위수 오류")
            values[case] = probability(row["p"]), lo, mid, hi
    for row in read_rows("05_sf/origins.csv"):
        lag, pair = sf_values(row)
        values = sf[row["month"]]
        if lag in values:
            raise ValueError("SF 중복")
        values[lag] = pair
    for t in MONTHS:
        if initial[t].keys() != CASES.keys() or sf[t].keys() != {12, 14}:
            raise ValueError(f"비교 자료 누락 {t}")
    return initial, sf


def panel(t, forecasts, sf):
    # Common percentage scale across the four forecasts at this single origin.
    left = min(0, *(v[1] for v in forecasts.values()))
    right = max(0, *(v[3] for v in forecasts.values()))

    def position(q):
        return (q - left) * 100 / (right - left)

    target = shift(t, 24)
    parts = [f"""<section hidden><h2>서울 최초 전망 · {t} → {target}</h2>
    <p>서울 공통 실거래 월평균 수익률(%) · 24개월 단일 만기 · 세로선은 0%, 점은 중앙값</p>"""]
    for key, label in CASES.items():
        p, lo, mid, hi = forecasts[key]
        parts.append(f"""<article><b>{label}</b><strong>하락확률 {p:.2%}</strong>
        <div aria-hidden="true"><i style="left:{position(lo)}%;width:{position(hi)-position(lo)}%"></i>
        <em style="left:{position(0)}%"></em><u style="left:{position(mid)}%"></u></div>
        q10 {lo:+.2f}% · q50 {mid:+.2f}% · q90 {hi:+.2f}%</article>""")
    parts.append(f"""<h2>서울지수 재평가</h2><p>서울 REB 매매지수가 {target}에
    {shift(t,-2)}보다 낮을 확률입니다. 최초 전망과 평가 대상이 다릅니다.</p>""")
    for lag, title in ((14, "원판"), (12, "참고")):
        base, bond = sf[lag]
        parts.append(f"""<article><b>{title} t+{lag} · 발행 {shift(t,lag)}</b><br>
        관측 상한 t+{lag-2} ({shift(t,lag-2)}) · 최종 훈련 원점 {shift(t,lag-26)}<br>
        기존 SF {base:.2%} · SF+채권 {bond:.2%}</article>""")
    parts.append("<p>SF+채권 교체 보류 · H4_B 기존 연구 분기 유지</p></section>")
    return "".join(parts)


def render():
    initial, sf = records()
    options = "".join(f"<option>{t}</option>" for t in reversed(MONTHS))
    panels = "".join(panel(t, initial[t], sf[t]) for t in reversed(MONTHS))
    return f"""<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'">
<title>24R5 내부 검토</title>
<style>
body{{max-width:720px;margin:auto;padding:1rem;background:#f2f6fa;color:#153049;font:16px/1.65 system-ui;font-variant-numeric:tabular-nums}}
header{{position:sticky;top:0;background:#fff0c6;color:#694400;padding:.6rem;z-index:1}}
article,select{{font:inherit;background:white;border:1px solid #d2dee9;padding:.8rem;border-radius:12px;margin:.5rem 0}}
strong{{display:inline-block;margin-left:1em;color:#006758}}
div{{position:relative;margin:1rem .3rem;height:10px;background:#e0e9ee}}
i,em,u{{position:absolute;height:100%;background:#049384;border-radius:6px}}
em,u{{height:20px;top:-5px;width:2px;background:#364754}}
u{{width:14px;height:14px;top:-2px;margin-left:-7px;border-radius:50%;background:#072f55}}
</style><header>{NOTICE}</header>
<p id="blocked">로컬 파일로 열어 주세요.</p>
<main hidden><h1>중기 · 24개월 서울시장 위험·범위</h1>
<label>기준월 t <select>{options}</select></label>
<label><input type="checkbox" disabled> 급락 가정 OFF</label>
<p>동일 모형에서 충격·고정 변수·범위 이탈을 검증한 별도 자료가 없어 사용할 수 없습니다.</p>
{panels}</main>
<script>
if (location.protocol === 'file:') {{
  const select = document.querySelector('select');
  const panels = document.querySelectorAll('section');
  function show() {{
    panels.forEach((panel, i) => panel.hidden = i !== select.selectedIndex);
  }}
  select.addEventListener('change', show);
  show();
  document.querySelector('#blocked').hidden = true;
  document.querySelector('main').hidden = false;
}}
</script></html>"""


if __name__ == "__main__":
    html = render()
    if OUTPUT.resolve() != OUTPUT:
        raise ValueError("로컬 출력 경로 변경 감지")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(html, encoding="utf-8")
