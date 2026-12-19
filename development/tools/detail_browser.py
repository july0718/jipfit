"""Offline Chrome check. Pass --baseline once before UI changes, then run without flags."""
import argparse
import json
import re
import subprocess
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
FRONT = ROOT / "frontend"
OUT = ROOT.parent / "D0-D5" / "browser"
ENTRY = """
import React from 'react';
import {createRoot} from 'react-dom/client';
import ComplexDetail, {useForecast} from './ComplexDetail';
import Performance from './Performance';
const first = {complex_id:'sample', area_group:85, representative_area:84.95, predictable:true,
  marker_price_manwon:80000, last_contract_date:'2026-08-01'};
function Demo() {
  const [open, setOpen] = React.useState(false);
  const [id, setId] = React.useState('sample');
  const [area, setArea] = React.useState(85);
  window.switchComplex = () => setId('second');
  const groups = [{...first, complex_id:id}, {...first, complex_id:id, area_group:60, representative_area:59.91}];
  const home = groups.find(g=>g.area_group===area);
  const complex = {...home, name:id==='sample'?'합성 예시 단지':'합성 변경 단지', groups, built:id==='sample'?2005:null,
    facilities:id==='sample'?{station:['합성역','1호선',325]}:null,
    facility_sources:id==='sample'?['지하철역 좌표정보 2026-08-01']:[]};
  const state = useForecast(home.complex_id, home.area_group);
  return <><aside className="side-panel detail"><ComplexDetail complex={complex} home={home}
    onChangeGroup={setArea}
    forecastState={state} report={window.report} onOpenPerformance={()=>setOpen(true)}/></aside>
    {open && <Performance close={()=>setOpen(false)}/>}</>;
}
createRoot(document.getElementById('root')).render(<Demo/>);
"""


def fixtures(baseline):
    horizons = (3, 6, 12)
    # Synthetic October origin with a two-month reporting lag through August.
    trades = [dict(contract_date=f"2026-{m:02}-01", floor=6, area=84.95,
                   price_manwon=76000 + m * 500) for m in range(8, 0, -1)]
    forecasts = [dict(months=h, price_manwon=80000 + 200*h, return_percent=h/4,
                      low_price_manwon=78000 + 100*h, high_price_manwon=82000 + 300*h)
                 for h in horizons]
    rows = [dict(horizon=h, model="seoul", mae_pp=h/2, bias_pp=-0.2,
                 scored=80, eligible=100, coverage_pct=80, direction_pct=60) for h in horizons]
    period = dict(test_start="2025-05", test_end="2025-06")
    official = dict(**period, by_horizon=rows,
                    by_district=[dict(r, district="11200", name="합성구") for r in rows])
    trend = dict(**period, by_month=[dict(r, month=m) for m in period.values() for r in rows])
    report = dict(backtest=dict(official=official, trend=trend), live=dict(by_horizon=[]),
                  current_model=dict(cutoff="2026-08", indexed_reference=False))
    if not baseline:
        for row in rows:
            row.update(price_status="ok", price_mape_pct=4.5, price_medape_pct=3.2, price_n=77,
                       interval80_coverage_pct=75, interval80_n=68, model_sha256="a"*64,
                       price_start="2025-05", price_end="2025-06", price_as_of="2026-10")
        report["live"] = dict(first_month="2026-01", next_result={"3":"2026-06", "24":"2099-01"},
            by_horizon=[dict(row, model_sha256="b"*64, price_start="2026-01", price_end="2026-01",
                             price_status=status, price_mape_pct=2.7 if status=="ok" else None,
                             price_medape_pct=2.1 if status=="ok" else None, price_n=61 if status=="ok" else 0,
                             interval80_n=0, interval80_coverage_pct=None, eligible=0 if status=="pending" else 100,
                             scored=61 if status=="ok" else 0)
                        for row, status in zip(rows, ("ok", "insufficient", "pending"))])
        for h in (24, 36, 48, 60):
            forecasts.append(dict(months=h, price_manwon=987654321, return_percent=98765))
            poison = dict(horizon=h, model="seoul", mae_pp=98765, name="비공개표본", month="2099-01")
            for collection in (rows, official["by_district"], trend["by_month"], report["live"]["by_horizon"]):
                collection.append(poison)
    return {"/api/complex": {}, "/api/trades": trades, "/api/performance": report,
            "/api/predict": dict(as_of="2026-10", reference_price_manwon=80000, forecasts=forecasts)}


def rentals(complex_id, area_group, months):
    area = 84.95 if area_group == 85 else 59.91
    def recent(month, deposit, rent=0, kind="new"):
        return dict(month=f"2026-{month:02}", area=area, floor=7, deposit_manwon=deposit,
                    monthly_rent_manwon=rent, rental_type="monthly" if rent else "jeonse", contract_kind=kind)

    item = dict(area=area,
        jeonse=dict(n=3, min=39000, median=40000, max=41000, recent=[
            recent(9, 41000), recent(8, 40000), recent(7, 39000), recent(6, 35000, kind="renewal")]),
        monthly=dict(n=1, bands=[dict(lower=10000, upper=15000, n=1, min=100, median=100, max=100)],
                     recent=[recent(9, 10000, 100)]),
        sale=dict(n=3, median=80000), comparison=dict(status="ok", ratio_pct=50,
                                                       gap_manwon=40000, ratio_label="일반 구간"),
        jeonse_change=dict(status="ok", previous_median_manwon=50000, current_n=3, previous_n=4,
                           change_pct=-20, difference_manwon=-10000, absolute_difference_manwon=10000,
                           label="역전세 압력 높음"),
        conversion=dict(status="ok", rate_pct=4, jeonse_n=3, monthly_n=1,
                        formula="100 × 12 × 월세 / (전세 중앙값 − 보증금)"))
    if area_group == 60:
        item["jeonse_change"] = dict(status="자료 부족", previous_median_manwon=None, current_n=3, previous_n=0,
                                     change_pct=None, difference_manwon=None, absolute_difference_manwon=None, label=None)
    types = [item]
    if months == 12 and area_group == 85:
        # Legacy labels deliberately remain strong even when one side has N=1.
        types = []
        for area, sale_n, previous_n in [(84.95, 1, 2), (84.96, 2, 1)]:
            types.append(dict(item, area=area,
                jeonse=dict(item["jeonse"], recent=[dict(row, area=area) for row in item["jeonse"]["recent"]]),
                monthly=dict(item["monthly"], recent=[recent(9, 10000, 100)]),
                sale=dict(n=sale_n, median=50000),
                comparison=dict(status="ok", ratio_pct=80, gap_manwon=10000, ratio_label="고전세가율 높음"),
                jeonse_change=dict(item["jeonse_change"], previous_n=previous_n)))
    return dict(complex_id=complex_id, area_group=area_group, months=months, source="국토교통부 실거래가",
                history_start_date="2024-09-01", history_end_date="2024-11-30",
                start_date="2026-05-01" if months==6 else "2025-11-01", end_date="2026-10-15",
                types=types if complex_id=="sample" else [])


def check_metrics(dialog, result):
    live = dialog.get_by_role("table", name="실서비스 확정분 가격 오차율")
    official = dialog.get_by_role("table", name="과거 공식 검증분 가격 오차율")
    for table, expected in [(live, ["2.7%", "2.1%", "61", "자료 부족", "집계 대기"]),
                            (official, ["4.5%", "3.2%", "77"])]:
        expect(table.locator(".price-values")).to_have_count(3)
        for token in ["MAPE", "MedAPE", "유효 N", *expected]:
            expect(table).to_contain_text(token)
    assert any("80% 구간 포함률" in rows[0] and "구간 N" in rows[0]
               and all("75.0%" in row and "68" in row for row in rows[1:]) and len(rows)==4
               for rows in result["tables"])
    dialog.get_by_role("combobox").select_option("12")
    expect(dialog.get_by_role("combobox").locator("option")).to_have_count(3)
    assert not re.search(r"(?:24|36|48|60)개월|[2345]년 후", dialog.text_content())


def check_notice(page):
    notice = page.locator(".rentals-notice")
    expect(notice).to_be_visible()
    for term in ("국토교통부", "판정하지 않습니다", "등기부등본", "선순위 근저당", "신탁", "체납", "전세보증보험"):
        expect(notice).to_contain_text(term)
    section = page.locator(".rentals")
    assert not re.search(r"안전|사기\s*(예측|위험|판정)|위험\s*없음", section.text_content())
    assert section.evaluate("el => el.scrollWidth <= el.clientWidth + 1")


def check_outlook(page, chart, result, folder, name, requests):
    def capture(target, label):
        target.screenshot(path=folder / f"{name}-{label}.png", style=".detail-head{position:static!important}")
        result[label] = target.inner_text()

    holding = page.get_by_role("region", name="시장 흐름 · 5~10년 보유 여건")
    rental = page.get_by_role("region", name="전월세 현황")
    capture(holding, "holding")
    assert all(term in result["holding"] for term in ("합성역", "325 m", "2026-08-01", "자료 부족"))
    assert not re.search("만원|예상가|KB", result["holding"])
    expect(rental).to_contain_text("2026-05-01")
    check_notice(page)
    expect(rental.locator(".rentals-risk-badge")).to_have_text(["일반 구간", "역전세 압력 높음"])
    expect(rental.locator(".rentals-change")).to_contain_text("50,000")
    capture(rental.locator(".rentals-risk"), "risk")
    for term in ("국토교통부 실거래가", "N=3", "N=1", "50%", "40,000만원", "4%"):
        expect(rental).to_contain_text(term)
    for toggle in rental.locator("summary").all():
        toggle.press("Enter")
    expect(rental.locator(".rentals-badge", has_text="갱신")).to_have_count(1)
    capture(rental, "rentals")
    short = page.get_by_role("tab", name="단기·중기 AI 예측")
    long = page.get_by_role("tab", name="장기 시나리오")
    short.press("ArrowRight")
    expect(long).to_have_attribute("aria-selected", "true")
    expect(chart).to_be_hidden()
    amount = page.get_by_label("기준금액 (만원)")
    rate = page.get_by_label("연변화율 (%)")
    calculate = page.get_by_role("button", name="계산하기")
    table = page.get_by_role("table", name="직접 입력 가정 비교")
    amount.fill("10000")
    rate.fill("-101")
    calculate.press("Enter")
    page.get_by_role("alert").wait_for()
    rate.fill("-10")
    calculate.press("Enter")
    expect(table).to_contain_text("7,290")
    expect(table).to_contain_text("5,904.9")
    capture(page.get_by_role("tabpanel").filter(has=table), "scenario")
    rental.get_by_role("button", name="최근 12개월").press("Enter")
    alert = rental.get_by_role("alert")
    alert.wait_for()
    check_notice(page)
    capture(rental, "rental-error")
    expect(rental.locator("select")).to_have_count(0)
    alert.get_by_role("button", name="다시 시도").press("Enter")
    expect(rental).to_contain_text("2025-11-01")
    risk = rental.locator(".rentals-risk")
    small = "소표본 참고 (거래 1건)"
    for index, sale_n, previous_n, labels in [
        (0, 1, 2, [small, "역전세 압력 높음"]),
        (1, 2, 1, ["고전세가율 높음", small]),
    ]:
        rental.locator("select").select_option(str(index))
        expect(risk.locator(".rentals-risk-badge")).to_have_text(labels)
        expect(risk.locator('.rentals-risk-badge[data-neutral="true"]')).to_have_text(small)
        expect(risk).to_contain_text("신규 전세 중앙값 40,000만원 · N=3")
        expect(risk.locator(".rentals-ratio")).to_contain_text(f"매매 중앙값 50,000만원 · N={sale_n}")
        expect(risk.locator(".rentals-change")).to_contain_text(f"신규 전세 중앙값 50,000만원 · N={previous_n}")
        expect(risk.locator("strong")).to_have_text(["80%", "-20% · 10,000만원 하락"])
        check_notice(page)
        capture(risk, f"risk-small-{index}")
    expect(holding).to_have_text(result["holding"], use_inner_text=True)
    expect(table).to_contain_text("5,904.9")
    long.press("ArrowLeft")
    expect(short).to_have_attribute("aria-selected", "true")
    expect(chart).to_be_visible()
    expect(page.locator(".forecast-summary")).to_have_text(result["states"][-1]["summary"], use_inner_text=True)
    rental.get_by_role("button", name="최근 6개월").press("Enter")
    expect(rental).to_contain_text("2026-05-01")
    page.locator(".pyeong-tab").last.press("Enter")
    expect(rental.locator("option")).to_have_text("59.91㎡")
    check_notice(page)
    expect(rental.locator(".rentals-change")).to_contain_text("자료 부족")
    expect(rental.locator(".rentals-change .rentals-risk-badge")).to_have_count(0)
    assert "84.95" not in rental.text_content()
    capture(rental, "area-change")
    page.evaluate("window.switchComplex()")
    expect(rental).to_contain_text("자료 부족")
    expect(rental).to_contain_text("N=0")
    check_notice(page)
    assert "59.91" not in rental.text_content() and "40,000" not in rental.text_content()
    assert "합성역" not in holding.inner_text()
    capture(rental, "rental-empty")
    capture(holding, "holding-empty")
    result["rental_requests"] = requests
    assert requests[-1] == ("second", 60, 6)


def check(browser, script, folder, name, width, height):
    context = browser.new_context(viewport=dict(width=width, height=height), offline=True,
                                  service_workers="block", locale="ko-KR")
    data = fixtures(baseline)
    errors = []
    requests = []
    initial = []

    def respond(route):
        url = urlsplit(route.request.url)
        if url.netloc == "sample.invalid" and route.request.method == "GET":
            if url.path == "/":
                return route.fulfill(content_type="text/html", body='<!doctype html><html lang="ko"><div id="root"></div></html>')
            if url.path == "/api/rentals":
                params = dict(parse_qsl(url.query))
                assert set(params) == {"area_group", "complex_id", "months"}
                args = (params["complex_id"], int(params["area_group"]), int(params["months"]))
                assert args[2] in (6, 12)
                requests.append(args)
                if len(requests) == 1:
                    initial.append(route)
                    return
                if args[2] == 12 and requests.count(args) == 1:
                    return route.fulfill(status=503, json={"detail":"합성 조회 오류"})
                return route.fulfill(json=rentals(*args))
            if url.path in data:
                return route.fulfill(json=data[url.path])
        errors.append(url.path)
        route.abort()

    context.route("**/*", respond)
    page = context.new_page()
    page.set_default_timeout(4000)
    page.on("pageerror", lambda e: print(e) or errors.append(str(e)))
    page.clock.set_fixed_time("2026-10-15T00:00:00Z")
    page.goto("https://sample.invalid/")
    page.add_style_tag(content=(FRONT / "style.css").read_text(encoding="utf8"))
    page.evaluate("report => window.report = report", data["/api/performance"])
    page.add_script_tag(content=script)
    page.locator(".trade-history tbody").wait_for()
    if not baseline:
        expect(page.locator(".rentals [role=status]")).to_be_visible()
        check_notice(page)
        initial.pop().fulfill(json=rentals(*requests[0]))
    chart = page.get_by_role("img", name="월별 실거래가 중앙값과 기간별 예측 매매가")
    buttons = page.locator(".forecast-periods button")
    expect(buttons).to_have_count(3)
    result = {"periods": buttons.all_text_contents(), "states": []}
    for i in range(3):
        buttons.nth(i).press("Enter")
        expect(buttons.nth(i)).to_have_attribute("aria-pressed", "true")
        dots = chart.get_by_role("button")
        expect(dots).to_have_count(i+1)
        if not baseline:
            dots.last.press("Enter")
            expect(page.locator(".chart-callout")).to_be_visible()
            expect(chart.locator('line[stroke-dasharray="5 4"]')).to_have_count(i+1)
        result["states"].append(dict(summary=page.locator(".forecast-summary").inner_text(),
                                     labels=[dot.get_attribute("aria-label") for dot in dots.all()]))
        chart.screenshot(path=folder / f"{name}-{(3,6,12)[i]}.png")
    page.locator(".forecast-all-periods summary").click()
    table = page.locator(".forecast-table")
    expect(table.locator("tbody tr")).to_have_count(3)
    result["forecast"] = table.inner_text()
    page.locator(".forecast-card").first.screenshot(path=folder / f"{name}-forecast.png",
        style=".detail-head{position:static!important}")
    if not baseline:
        expect(page.locator(".horizon-tabs button")).to_have_text(["전체", "단기 3개월", "중기 6·12개월"])
        page.locator(".horizon-tabs button").nth(2).click()
        expect(table.locator("tbody tr")).to_have_count(2)
        page.locator(".horizon-tabs button").nth(1).click()
        expect(table.locator("tbody tr")).to_have_count(1)
        page.locator(".horizon-tabs button").first.click()
        expect(table.locator("tbody tr")).to_have_count(3)
    page.get_by_role("button", name="예측 근거 보기").click()
    dialog = page.get_by_role("dialog", name="예측 성능")
    dialog.get_by_role("img", name="기준월별 3·6·12개월 예측의 MAE 추세").wait_for()
    result["tables"] = dialog.locator("table").evaluate_all(
        "tables => tables.map(t => Array.from(t.rows, r => Array.from(r.cells, c => c.textContent)))")
    assert len(result["tables"]) >= 3 and not errors, errors
    if not baseline:
        check_metrics(dialog, result)
        assert not re.search(r"98,?765|비공개표본|2099-01", page.locator("body").inner_html())
        dialog.evaluate("el => el.scrollTop = 0")
    page.screenshot(path=folder / f"{name}-performance.png")
    if not baseline:
        official = dialog.get_by_role("table", name="과거 공식 검증분 가격 오차율")
        official.evaluate("el => el.scrollIntoView({block:'center'})")
        page.screenshot(path=folder / f"{name}-official.png")
        interval = dialog.locator(".performance-scroll").filter(has_text="80% 구간 포함률").first
        interval.evaluate("el => {el.scrollIntoView({block:'center'}); el.scrollLeft=el.scrollWidth}")
        page.screenshot(path=folder / f"{name}-interval.png")
    dialog.get_by_role("button", name="닫기").click()
    expect(dialog).to_have_count(0)
    if not baseline:
        # A pre-migration response has only legacy MAE fields.
        data["/api/performance"] = fixtures(True)["/api/performance"]
        page.get_by_role("button", name="예측 근거 보기").click()
        legacy = dialog.get_by_role("table", name="과거 공식 검증분 가격 오차율")
        expect(legacy).to_contain_text("자료 부족")
        assert "%" not in legacy.locator("tbody").text_content()
        legacy.evaluate("el => el.scrollIntoView({block:'center'})")
        page.screenshot(path=folder / f"{name}-legacy.png")
        page.keyboard.press("Escape")
        expect(dialog).to_have_count(0)
        check_outlook(page, chart, result, folder, name, requests)
        assert not errors, errors
    context.close()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", action="store_true")
    baseline = parser.parse_args().baseline
    folder = OUT / ("D0" if baseline else "D5")
    folder.mkdir(parents=True, exist_ok=True)
    if baseline and (folder / "results.json").exists():
        raise SystemExit("D0 already recorded")
    script = subprocess.check_output(
        ["node", "-e", "process.stdout.write(require('esbuild').buildSync({stdin:{contents:"
         "require('fs').readFileSync(0,'utf8'),loader:'jsx',resolveDir:process.cwd()},"
         "bundle:true,write:false,minify:true}).outputFiles[0].text)"],
        input=ENTRY.encode(), cwd=FRONT).decode()
    with sync_playwright() as p:
        chrome = p.chromium.launch(channel="chrome", headless=True,
                                   args=["--host-resolver-rules=MAP * ~NOTFOUND"])
        results = {name: check(chrome, script, folder, name, w, h)
                   for name, w, h in [("desktop", 1440, 960), ("mobile", 390, 844)]}
        if not baseline:
            review = OUT.parent / "internal/review_24.html"
            local = chrome.new_page(viewport={"width": 1024, "height": 960})
            local.route("https://**/*", lambda route: route.abort())
            local.goto(review.resolve().as_uri())
            expect(local.get_by_role("main")).to_be_visible()
            expect(local.locator("section:visible")).to_have_count(1)
            expect(local.locator("select option")).to_have_count(78)
            expect(local.locator("input")).to_be_disabled()
            expect(local.locator("input")).not_to_be_checked()
            local.locator("select").select_option(index=77)
            expect(local.locator("section:visible")).to_contain_text("2018-04")
            assert "만원" not in local.locator("main").inner_text()
            local.screenshot(path=review.with_suffix(".png"), full_page=True)
            local.close()
        chrome.close()
    output = json.dumps(results, ensure_ascii=False, indent=2)
    (folder / "results.json").write_text(output, encoding="utf8")
    if not baseline:
        previous = json.loads((OUT / "D0/results.json").read_text(encoding="utf8"))
        for name, result in results.items():
            old = previous[name]
            assert result["periods"] == ["단기 3개월", "중기 6개월", "중기 12개월"], name
            assert result["forecast"].split() == old["forecast"].split(), name
            for current, initial in zip(result["states"], old["states"], strict=True):
                assert current["summary"].splitlines()[:3] == initial["summary"].splitlines()[:3]
                for actual, expected in zip(current["labels"], initial["labels"], strict=True):
                    assert actual.startswith(expected.split("%")[0] + "%")
            assert old["tables"][1] in result["tables"]
            assert old["tables"][2] in result["tables"]
            assert any([row[:6] for row in table[1:]] == [row[:6] for row in old["tables"][0][1:]]
                       for table in result["tables"])
    print("PASS", folder.name)
