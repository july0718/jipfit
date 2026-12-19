import test from "node:test";
import assert from "node:assert/strict";
import { EXCLUSIVE_BANDS, MEDIUM_CONFIDENCE_BADGE, MEDIUM_CONFIDENCE_NOTE, ONE_YEAR_FORECAST_CAUTION, PRICE_BANDS,
  PYEONG_BANDS, changeClass, changeTone, dongOf, exclusivePyeong, formatChange, formatEok, formatWon, groupPyeongLabel,
  forecastPeriodLabel, hasOneYearForecast, horizonExplanation, horizonGroups, horizonLabel, inExclusiveBand, inPriceBand, inPyeongBand,
  isMediumConfidence, isOneYearHorizon, markerGroup, markerPyeongLabel, oneYearCautionFor, perPyeong, pickReturn, pyeongBasis,
  schoolReferenceRows, targetMonth, targetWindow, tradePyeongLabel, unitTypeLines,
  TRADE_LABEL, BASE_LABEL, RANGE24_LABEL, forecastLabel, recentTradesLabel, rangeCoverageLabel, unitAreaLabel } from "./display.mjs";

const confirmed = (low, high = low) => ({pyeong_min: low, pyeong_max: high});

test("confirmed sizes read as supply pyeong, unconfirmed ones always say 전용", () => {
  assert.equal(exclusivePyeong(84.32), 25.5);
  assert.equal(exclusivePyeong(0), null);
  assert.equal(exclusivePyeong(null), null);
  assert.equal(groupPyeongLabel(confirmed(22, 23)), "22·23평");
  assert.equal(groupPyeongLabel(confirmed(33, 35)), "33~35평");
  assert.equal(groupPyeongLabel(confirmed(30)), "30평");
  assert.equal(groupPyeongLabel({pyeong_min: null, pyeong_max: null, representative_area: 84.43}), "전용 25.5평");
  // An older API answer without the new fields is also unconfirmed.
  assert.equal(groupPyeongLabel({representative_area: 84.43}), "전용 25.5평");
  assert.equal(groupPyeongLabel({}), "평형 미상");
});

test("the marker names the size of its own trade, then the area group", () => {
  assert.equal(markerPyeongLabel({last_pyeong: 22, last_area: 59.97, pyeong_min: 22, pyeong_max: 23}), "22평");
  assert.equal(markerPyeongLabel({last_pyeong: null, last_area: 84.32, representative_area: 84.43}), "전용 25.5평");
  assert.equal(markerPyeongLabel({representative_area: 84.43}), "전용 25.5평");
  assert.equal(markerPyeongLabel(confirmed(30)), "30평");
});

test("each trade shows its own size with the actual exclusive area", () => {
  assert.equal(tradePyeongLabel({pyeong: 22, area: 59.97}), "22평 (59.97㎡)");
  assert.equal(tradePyeongLabel({pyeong: null, area: 59.97}), "전용 18.1평 (59.97㎡)");
  assert.equal(tradePyeongLabel({area: 84.9686}), "전용 25.7평 (84.9686㎡)");
});

test("unit type lines list the confirmed types of one area group or say they are unconfirmed", () => {
  const types = [
    {exclusive_area: 59.97, supply_area: 74.0, units: 144, pyeong: 22, area_group: 60},
    {exclusive_area: 59.98, supply_area: 74.53, units: 156, pyeong: 23, area_group: 60},
    {exclusive_area: 84.96, supply_area: 99.9, units: 408, pyeong: 30, area_group: 85}
  ];
  assert.deepEqual(unitTypeLines(types, 60, 59.98),
    ["공급 74.0㎡ · 전용 59.97㎡ · 144세대", "공급 74.5㎡ · 전용 59.98㎡ · 156세대"]);
  assert.deepEqual(unitTypeLines([], 85, 84.43), ["전용 84.43㎡ · 공급면적 미확인"]);
  assert.deepEqual(unitTypeLines(undefined, 85, 84.43), ["전용 84.43㎡ · 공급면적 미확인"]);
});

test("price per pyeong follows one basis per tab", () => {
  assert.equal(pyeongBasis(confirmed(22, 23)), "supply");
  assert.equal(pyeongBasis({pyeong_min: null, pyeong_max: null}), "exclusive");
  const trade = {price_manwon: 2000, area: 3.305785, supply_area: 6.61157};
  assert.equal(perPyeong(trade, "exclusive"), 2000);
  assert.equal(perPyeong(trade, "supply"), 1000);
  assert.equal(perPyeong({price_manwon: 2000, area: 59, supply_area: null}, "supply"), null);
  assert.equal(perPyeong({price_manwon: 0, area: 59}, "exclusive"), null);
});

test("supply pyeong bands take only confirmed groups that fit one band", () => {
  assert.equal(PYEONG_BANDS.length, 4);
  assert.equal(inPyeongBand(confirmed(30, 39), ["p30"]), true);
  assert.equal(inPyeongBand(confirmed(29, 30), ["p20", "p30"]), false);
  assert.equal(inPyeongBand(confirmed(18), ["p10"]), true);
  assert.equal(inPyeongBand(confirmed(52), ["p40"]), true);
  assert.equal(inPyeongBand(confirmed(22, 23), ["p30", "p20"]), true);
  // 전용 25.5평 is a different unit and never enters a supply band.
  assert.equal(inPyeongBand({representative_area: 84.43}, ["p20"]), false);
  assert.equal(inPyeongBand({representative_area: 84.43}, []), true);
});

test("exclusive area and price bands include their stated boundaries", () => {
  assert.equal(EXCLUSIVE_BANDS.length, 4);
  const band = area => EXCLUSIVE_BANDS.find(b => inExclusiveBand({representative_area: area}, [b.key]))?.label;
  assert.deepEqual([60, 60.01, 85, 85.01, 135, 135.01].map(band),
    ["60㎡ 이하", "60~85㎡", "60~85㎡", "85~135㎡", "85~135㎡", "135㎡ 초과"]);
  assert.equal(inExclusiveBand({}, ["e60"]), false);
  assert.equal(inExclusiveBand({}, []), true);
  const price = manwon => PRICE_BANDS.find(b => inPriceBand({marker_price_manwon: manwon}, [b.key]))?.label;
  assert.deepEqual([49999, 50000, 100000, 150000, 199999, 200000].map(price),
    ["5억 미만", "5~10억", "10~15억", "15~20억", "15~20억", "20억 이상"]);
  assert.equal(inPriceBand({marker_price_manwon: null}, ["under5"]), false);
  assert.equal(inPriceBand({marker_price_manwon: null}, []), true);
});

test("the marker group is the latest priced trade and ties go to the smaller group", () => {
  const group = (area_group, date, price = 100000) =>
    ({area_group, last_contract_date: date, marker_price_manwon: price});
  const old = group(60, "2026-09-01"), recent = group(85, "2026-11-07"), tie = group(115, "2026-11-07");
  assert.equal(markerGroup([old, tie, recent]), recent);
  assert.equal(markerGroup([group(135, "2026-11-30", null), old]), old);
  assert.equal(markerGroup([group(60, null)]).area_group, 60);
  assert.equal(markerGroup([group(60, "2026-11-30", 0)]), null);
  assert.equal(markerGroup(undefined), null);
});

test("the legal dong comes from the complex id", () => {
  assert.equal(dongOf("서울특별시 중구 신당동|843|삼성"), "신당동");
  assert.equal(dongOf("서울특별시 성동구 성수동1가|1|서울 숲 아파트"), "성수동1가");
  assert.equal(dongOf(""), "");
});

test("horizons are named by years when whole and carry their target months", () => {
  assert.deepEqual([3, 6, 12, 24, 60].map(horizonLabel), ["3개월", "6개월", "1년", "2년", "5년"]);
  assert.equal(targetMonth("2026-11", 3), "2027-02");
  assert.equal(targetMonth("2026-11", 6), "2027-05");
  assert.equal(targetMonth("2026-11", 1), "2026-12");
  assert.equal(targetMonth("2026-11", 60), "2031-11");
  assert.equal(targetWindow("2026-11", 6), "2027-03~05");
  assert.equal(targetWindow("2026-11", 3), "2026-12~2027-02");
});

test("period tabs reflect the available horizons, including a single mid horizon", () => {
  const groups = (...months) => horizonGroups(months.map(months => ({months})));
  assert.equal(groups(3, 24, 36), null);
  assert.deepEqual(groups(3, 6).map(g => g.label), ["단기 3개월", "중기 6개월"]);
  assert.deepEqual(groups(3, 6, 12).map(g => g.label), ["단기 3개월", "중기 6·12개월"]);
  assert.deepEqual(groups(6, 24, 12).map(g => g.label), ["중기 6·12개월"]);
  assert.deepEqual(groups(6, 7, 12, 24, 25, 36).map(g => [g.key, g.forecasts.map(f => f.months)]),
    [["mid", [6, 12]]]);
});

test("period buttons and groups ignore legacy API classifications and research horizons", () => {
  const rows = [3, 6, 12, 24, 36, 48, 60].map(months => ({months, horizon_group: months === 3 ? "mid" : "short"}));
  assert.deepEqual(rows.map(forecastPeriodLabel), ["단기 3개월", "중기 6개월", "중기 12개월", "", "", "", ""]);
  assert.deepEqual(horizonGroups(rows).map(g => [g.key, g.forecasts.map(f => f.months)]),
    [["short", [3]], ["mid", [6, 12]]]);
  assert.equal(horizonGroups([rows[2]])[0].label, "중기 12개월");
});

test("amounts and changes follow the compact and full formats", () => {
  assert.equal(formatEok(152500), "15.25억");
  assert.equal(formatEok(150000), "15억");
  assert.equal(formatEok(8400), "8,400만");
  assert.equal(formatEok(9999.7), "1억");
  assert.equal(formatEok(null), "—");
  assert.equal(formatWon(158258.5), "15억 8,259만 원");
  assert.equal(formatWon(150000), "15억 원");
  assert.equal(formatWon(8400), "8,400만 원");
  assert.equal(formatWon(undefined), "—");
  assert.equal(formatChange(1.746), "+1.75%");
  assert.equal(formatChange(-0.4), "-0.40%");
  assert.equal(formatChange(0), "0.00%");
  assert.equal(formatChange(null), "—");
  assert.deepEqual([1.746, -3, 0.49, -0.49, 0.5].map(changeTone), ["up", "down", "flat", "flat", "up"]);
  assert.equal(changeTone(null), null);
});

test("changeClass colours only changes that show as non-zero", () => {
  assert.deepEqual([0.004, 0.005, -0.003, -0.005, 1.5, -2, 0].map(changeClass),
    ["", "positive", "", "negative", "positive", "negative", ""]);
  assert.deepEqual([null, undefined, NaN, "x"].map(changeClass), ["", "", "", ""]);
});

test("school context preserves each indicator's rank and hides missing disclosures", () => {
  assert.equal(schoolReferenceRows(null), null);
  assert.equal(schoolReferenceRows(undefined), null);
  const rows = schoolReferenceRows({
    middle_schools: [{name: "가중학교", distance_m: 1200, elite_rate: 0}],
    retake_rate: 0.483687, elite_share: 0.226593, univ4_rate: 0.446935,
    ranks: {retake_rate: 1, elite_share: 2, univ4_rate: 10}
  });
  assert.deepEqual(rows.schools, [{name: "가중학교", distance: "1,200m", rate: "0.0%"}]);
  assert.deepEqual(rows.group.map(item => [item.rate, item.rank]), [["48.4%", 1], ["22.7%", 2], ["44.7%", 10]]);
});

test("explanations match only the selected period and keep the API text and correction separate", () => {
  const factors = [{key: "price", percent_points: 0.4}, {key: "macro", percent_points: -1.2},
    {key: "correction", percent_points: 0}];
  const explanation = {horizons: [{months: 3, factors: []}, {months: 12, factors, sentences: ["응답 문장"]}]};
  assert.equal(horizonExplanation(null, 12), null);
  assert.equal(horizonExplanation(explanation, 6), null);
  const result = horizonExplanation(explanation, 12);
  assert.deepEqual(result.sentences, ["응답 문장"]);
  assert.deepEqual(result.factors.map(f => f.key), ["macro", "price"]);
  assert.equal(result.correction, factors[2]);
  assert.equal(factors[0].key, "price");
});

test("one-year forecast caution appears only when a 12-month forecast is present", () => {
  const expected =
    "1년 예측은 시장 방향이 바뀐 최근(2021~2025) 검증에서 단순 추세 예측보다 오차가 컸습니다. 방향을 가늠하는 참고로만 보세요.";
  assert.equal(ONE_YEAR_FORECAST_CAUTION, expected);

  assert.equal(isOneYearHorizon(12), true);
  assert.equal(isOneYearHorizon("12"), true);
  assert.deepEqual([3, 6, 24, null, undefined].map(isOneYearHorizon), [false, false, false, false, false]);

  assert.equal(hasOneYearForecast([{months: 3}, {months: 6}, {months: 12}]), true);
  assert.equal(hasOneYearForecast([{months: 12}]), true);
  assert.equal(hasOneYearForecast([{months: 3}, {months: 6}]), false);
  assert.equal(hasOneYearForecast([]), false);
  assert.equal(hasOneYearForecast(null), false);
  assert.equal(hasOneYearForecast(undefined), false);

  assert.equal(oneYearCautionFor({months: 12, price_manwon: 150000}), expected);
  assert.equal(oneYearCautionFor({months: 3, price_manwon: 140000}), null);
  assert.equal(oneYearCautionFor({months: 6, price_manwon: 145000}), null);
  assert.equal(oneYearCautionFor(null), null);
  assert.equal(oneYearCautionFor(undefined), null);
});

test("low-trade notices use the approved factual wording", () => {
  assert.equal(MEDIUM_CONFIDENCE_BADGE, "최근 1년 거래 2건 · 3개월 예측만 제공");
  assert.equal(MEDIUM_CONFIDENCE_NOTE, "거래가 적어 6개월·1년 예측은 제공하지 않습니다.");
  assert.equal(isMediumConfidence({confidence_tier: "medium"}), true);
  assert.deepEqual([null, undefined, {}, {confidence_tier: "high"}, {confidence_tier: null}].map(isMediumConfidence),
    [false, false, false, false, false]);
});

test("a missing selected horizon falls back to the longest available period for display", () => {
  assert.deepEqual(pickReturn({3: 2.1, 6: 3.4, 12: 5}, 6), {months: 6, value: 3.4});
  assert.deepEqual(pickReturn({3: 2.1}, 6), {months: 3, value: 2.1});
  assert.deepEqual(pickReturn({"3": 2.1, "6": null}, "6"), {months: 3, value: 2.1});
  assert.deepEqual(pickReturn({3: 1, 6: null, 12: 4}, 6), {months: 12, value: 4});
  assert.deepEqual(pickReturn({3: 0, 6: null}, 6), {months: 3, value: 0});
  assert.equal(pickReturn({}, 6), null);
  assert.equal(pickReturn(null, 6), null);
  assert.equal(pickReturn({3: null, 6: "x"}, 6), null);
});

test("shared UI labels name the basis of each price and keep the old horizon labels", () => {
  assert.deepEqual([TRADE_LABEL, BASE_LABEL, RANGE24_LABEL], ["최근 실거래", "예측 기준가", "24개월 참고 범위"]);
  assert.equal(forecastLabel(6), "6개월 예측");
  assert.equal(forecastLabel(24), "24개월 예측");
  assert.equal(recentTradesLabel(88), "최근 1년 거래 88건");
  assert.equal(recentTradesLabel(1234), "최근 1년 거래 1,234건");
  assert.equal(recentTradesLabel(0), "최근 1년 거래 0건");
  assert.equal(recentTradesLabel(null), "최근 1년 거래 0건");
  assert.equal(rangeCoverageLabel({coverage_pct: 63.8}), "과거 검증 포함률 약 64%");
  assert.equal(rangeCoverageLabel({coverage_pct: 70}), "과거 검증 포함률 약 70%");
  assert.equal(horizonLabel(12), "1년");
  assert.equal(horizonLabel(6), "6개월");
});

test("unitAreaLabel switches between supply pyeong and exclusive square metres", () => {
  const group = {pyeong_min: 33, pyeong_max: 33, representative_area: 84.32};
  assert.equal(unitAreaLabel(group, "pyeong"), groupPyeongLabel(group));
  assert.equal(unitAreaLabel(group, "m2"), "전용 84.32㎡");
  assert.equal(unitAreaLabel(group), groupPyeongLabel(group));
  assert.equal(unitAreaLabel({}, "m2"), "전용 —");
});
