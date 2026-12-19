import test from "node:test";
import assert from "node:assert/strict";
import { comparisonHighlights, EMPTY_FILTERS, activeFilters, matchingComplex, changePercent, searchComplexes, searchRegions,
  RADAR_AXES, ageScore, stationScore, elementaryScore, middleScore, volumeScore, radarValues, radarDrawable, radarPoint,
  recentTradeCount, tradesWithinYears, priceDistribution, bestIndexes } from "./housingAnalysis.mjs";

const small = {area_group: 60, representative_area: 59.98, marker_price_manwon: 152500, predictable: true,
  pyeong_min: 22, pyeong_max: 23};
const large = {area_group: 85, representative_area: 84.96, marker_price_manwon: 210000, predictable: false,
  pyeong_min: 30, pyeong_max: 30};
const old = {area_group: 75, representative_area: 76.79, marker_price_manwon: 312000, predictable: true,
  pyeong_min: null, pyeong_max: null};
const facilities = {households: 1000, parking: 1.2, station: ["역", "2호선", 300],
  schools: [["가초", "초등학교", 200], ["나중", "중학교", 900]]};
const complex = {built: 1999, groups: [small, large], facilities};
const match = (filters, target = complex) => matchingComplex(target, {...EMPTY_FILTERS, ...filters});

test("no condition keeps the same complex object", () => {
  assert.equal(match({}), complex);
});

test("custom budgets use eok inputs against manwon prices and include both boundaries", () => {
  assert.deepEqual(match({priceMin: "15.25", priceMax: "21"}).groups, [small, large]);
  assert.deepEqual(match({priceMin: "15.25", priceMax: "15.25"}).groups, [small]);
  assert.equal(match({priceMax: "15.2"}), null);
  assert.deepEqual(match({priceMin: "21"}).groups, [large]);
  assert.equal(match({priceMax: "0"}), null);
});

test("budget removal keeps area filters and budget requires a known price", () => {
  const filters={...EMPTY_FILTERS, exclusiveBands: ["e60"], priceMin: "15", priceMax: "16"};
  const cleared=activeFilters(filters).find(chip => chip.key === "budget").clear(filters);
  assert.deepEqual(cleared.exclusiveBands, ["e60"]);
  assert.equal(cleared.priceMin, "");assert.equal(cleared.priceMax, "");
  assert.equal(match({priceMin: "0"}, {groups: [{...small, marker_price_manwon: null}]}), null);
});

test("chips on one line are alternatives and different lines must hold for the same area group", () => {
  assert.deepEqual(match({priceBands: ["from20"]}).groups, [large]);
  assert.equal(match({priceBands: ["from15", "from20"]}), complex);
  assert.equal(match({priceBands: ["under5"]}), null);
  assert.deepEqual(match({pyeongBands: ["p20"], priceBands: ["from15", "from20"]}).groups, [small]);
  assert.equal(match({pyeongBands: ["p30"], priceBands: ["from15"]}), null);
  assert.deepEqual(match({exclusiveBands: ["e85"]}).groups, [large]);
  assert.equal(match({exclusiveBands: ["e60"], pyeongBands: ["p30"]}), null);
  assert.deepEqual(match({onlyReady: true}).groups, [small]);
});

test("a supply pyeong chip drops unconfirmed groups that an exclusive area chip keeps", () => {
  const eunma = {built: 1979, groups: [old]};
  assert.equal(match({pyeongBands: ["p20"]}, eunma), null);
  assert.equal(match({exclusiveBands: ["e85"]}, eunma), eunma);
});

test("complex conditions use construction year and facilities", () => {
  assert.equal(match({yearMin: "2000"}), null);
  assert.equal(match({yearMax: "1999", households: "1000", parking: "1.2", station: "300"}), complex);
  assert.equal(match({households: "1001"}), null);
  assert.equal(match({parking: "1.3"}), null);
  assert.equal(match({station: "299"}), null);
  assert.equal(match({school: "200"}), complex);
  assert.equal(match({school: "200", schoolLevel: "중학교"}), null);
});

test("unknown facts remain visible only while the corresponding condition is open", () => {
  const unknown = {built: null, groups: [{...small, marker_price_manwon: null}]};
  assert.equal(match({}, unknown), unknown);
  for (const filters of [{yearMax: "2026"}, {households: "0"}, {station: "500"}, {priceBands: ["under5"]}]) {
    assert.equal(match(filters, unknown), null);
  }
});

test("percentage uses actual values", () => {
  assert.equal(changePercent(75000, 100000), -25);
  assert.equal(changePercent(100000, 0), null);
});

test("each condition in force becomes one chip that removes only itself", () => {
  assert.deepEqual(activeFilters(EMPTY_FILTERS), []);
  const filters = {...EMPTY_FILTERS, pyeongBands: ["p30", "p20"], exclusiveBands: ["e85"], priceBands: ["from10"],
    yearMin: "2000", yearMax: "2010", school: "300", schoolLevel: "중학교", onlyReady: true};
  const chips = activeFilters(filters);
  assert.deepEqual(chips.map(c => [c.group, c.label]), [
    ["size", "20평대"], ["size", "30평대"], ["size", "전용 60~85㎡"], ["complex", "10~15억"],
    ["complex", "2000~2010년 준공"], ["complex", "중학교 300m 이내"], ["complex", "예측 가능만"]]);
  assert.deepEqual(chips[1].clear(filters).pyeongBands, ["p20"]);
  assert.deepEqual(chips[4].clear(filters), {...filters, yearMin: "", yearMax: ""});
  assert.equal(activeFilters({...EMPTY_FILTERS, yearMax: "1999"})[0].label, "1999년 이전 준공");
  assert.equal(activeFilters(chips.reduce((current, chip) => chip.clear(current), filters)).length, 0);
});

test("name search ignores spaces and lists the busiest complexes first", () => {
  const complex = (id, name, trade_count) => ({complex_id: id, name, trade_count});
  const list = [complex("서울특별시 강남구 대치동|1|은마", "은마", 2949), complex("서울특별시 중구 신당동|2|삼성", "삼성", 1189),
    complex("서울특별시 광진구 자양동|3|삼성 아파트", "삼성 아파트", 2000)];
  assert.deepEqual(searchComplexes(list, " 삼 성 ").map(c => c.name), ["삼성 아파트", "삼성"]);
  assert.deepEqual(searchComplexes(list, ""), []);
  assert.deepEqual(searchRegions(["중구", "중랑구", "강남구"], list, "중"),
    [{district: "중구", dong: ""}, {district: "중랑구", dong: ""}]);
  assert.deepEqual(searchRegions(["중구"], list, "신당"), [{district: "중구", dong: "신당동"}]);
  assert.equal(searchRegions(["가동", "나동", "다동", "라동", "마동", "바동"], list, "동").length, 5);
});

const comparisonHome = (name, price, area) => ({item: {name, representative_area: area}, latest: {price_manwon: price}});
test("comparison highlights use observed prices and selected exclusive areas independently", () => {
  const rows = [comparisonHome("A",100000,59), comparisonHome("B",120000,85)];
  rows[0].forecast = {forecasts: [{price_manwon: 99999999}]};
  const result = comparisonHighlights(rows);
  assert.match(result[0], /A의 최근 실거래가/);
  assert.match(result[1], /B의 선택한 전용면적/);
  assert.equal(result.length,2);
});
test("incomplete or failed comparisons do not declare a best candidate", () => {
  assert.deepEqual(comparisonHighlights([comparisonHome("A",100000,59),null]),[]);
  assert.deepEqual(comparisonHighlights([comparisonHome("A",100000,59),{error:"offline"}]),[]);
});
test("missing prices cannot win and equal values do not create a false distinction", () => {
  assert.deepEqual(comparisonHighlights([comparisonHome("A",100000,59),comparisonHome("B",null,59)]),[]);
  assert.deepEqual(comparisonHighlights([comparisonHome("A",100000,59),comparisonHome("B",100000,59)]),[]);
});
test("four-candidate comparisons preserve tied observed leaders", () => {
  const rows = [comparisonHome("A",100000,59),comparisonHome("B",100000,85),comparisonHome("C",120000,70),comparisonHome("D",150000,85)];
  const result = comparisonHighlights(rows);
  assert.match(result[0], /A · B의/);
  assert.match(result[1], /B · D의/);
});

const near = (value, expected) => assert.ok(Math.abs(value - expected) < 1e-9, value + " != " + expected);

test("radar scores use fixed ends and straight lines, so other complexes never move a score", () => {
  assert.deepEqual(RADAR_AXES.map(axis => axis.label), ["신축", "지하철", "초등학교", "중학교", "거래량"]);
  for (const [score, best, worst, mid] of [[ageScore, 0, 40, 20], [stationScore, 200, 1000, 600],
    [elementaryScore, 100, 700, 400], [middleScore, 200, 1200, 700]]) {
    near(score(best), 10); near(score(worst), 0); near(score(mid), 5);
    near(score(best - 1 > 0 ? best - 1 : 0), 10); near(score(worst + 500), 0);
    assert.equal(score(null), null); assert.equal(score(undefined), null); assert.equal(score(""), null);
    assert.equal(score(-1), null); assert.equal(score(NaN), null);
  }
  near(stationScore(320), 8.5); near(ageScore(10), 7.5);
  near(volumeScore(0), 0); near(volumeScore(24), 10); near(volumeScore(100), 10);
  near(volumeScore(4), 10 * Math.log(5) / Math.log(25));
  assert.ok(volumeScore(1) > 0 && volumeScore(1) < volumeScore(2));
  assert.equal(volumeScore(null), null); assert.equal(volumeScore(-3), null);
});

test("a missing axis has no score and no 0 point, and under three scored axes nothing is drawn", () => {
  const today = new Date("2026-12-20T00:00:00Z");
  const full = radarValues({built: 2008, tradeCount: 14, today,
    facilities: {station: ["역", "2호선", 320], schools: [["가초", "초등학교", 242], ["나중", "중학교", 900]]}}, today);
  assert.deepEqual(full.map(v => v.text), ["2008년", "역 320m", "학교 242m", "학교 900m", "거래 14건"]);
  assert.ok(full.every(v => v.score != null) && radarDrawable(full));
  near(full[0].score, 10 * (40 - 18) / 40);
  const none = radarValues({built: 0, facilities: {}, tradeCount: null}, today);
  assert.ok(none.every(v => v.score === null && v.text === "자료 없음"));
  assert.equal(radarDrawable(none), false);
  const two = radarValues({built: 2020, facilities: {station: ["역", "1호선", 100]}, tradeCount: null}, today);
  assert.equal(two.filter(v => v.score != null).length, 2);
  assert.equal(radarDrawable(two), false);
  const zeroTrades = radarValues({built: 2020, facilities: {station: ["역", "1호선", 100]}, tradeCount: 0}, today);
  assert.equal(zeroTrades[4].score, 0); assert.equal(zeroTrades[4].text, "거래 0건"); assert.equal(radarDrawable(zeroTrades), true);
  const future = radarValues({built: 2030, facilities: {}, tradeCount: 1}, today);
  assert.equal(future[0].score, 10);
});

test("radar vertices start at the top, go clockwise, and stay on the drawing area", () => {
  const [x0, y0] = radarPoint(0, 5, 10, 160, 150, 95);
  near(x0, 160); near(y0, 55);
  const [cx, cy] = radarPoint(2, 5, 0, 160, 150, 95);
  near(cx, 160); near(cy, 150);
  for (let i = 0; i < 5; i++) for (const score of [0, 3.3, 10, 14, -2]) {
    const [x, y] = radarPoint(i, 5, score, 160, 150, 95);
    assert.ok(Number.isFinite(x) && Number.isFinite(y) && x >= 65 && x <= 255 && y >= 55 && y <= 245, i + ":" + score);
  }
});

test("recent trades are the valid ones inside the last 12 months and 3 years", () => {
  const today = new Date("2026-12-20T00:00:00Z");
  const row = (contract_date, extra = {}) => ({contract_date, price_manwon: 100000, is_cancelled: false, ...extra});
  const rows = [row("2026-12-20"), row("2026-12-21"), row("2025-12-20"), row("2025-12-21"), row("2024-01-01"),
    row("2026-06-01", {is_cancelled: true}), row("2026-06-02", {price_manwon: 0}), {price_manwon: 1000}];
  assert.equal(recentTradeCount(rows, today), 2);
  assert.equal(recentTradeCount(null, today), 0);
  assert.equal(tradesWithinYears(rows, 3, today).length, 4);
  assert.equal(tradesWithinYears(rows, 3, today).every(r => !r.is_cancelled), true);
});

test("the price distribution gives every complex the same bins, at most eight, and marks the busiest", () => {
  const rows = prices => prices.map(price_manwon => ({price_manwon, contract_date: "2026-01-01"}));
  const small = priceDistribution([rows([100000, 104000, 112000]), rows([108000])]);
  assert.equal(small.width, 5000);
  assert.equal(small.bins.length, 3);
  assert.equal(small.bins[0].from, 100000);
  assert.deepEqual(small.series[0].counts.reduce((a, b) => a + b), 3);
  assert.equal(small.series[0].few, true);
  const wide = priceDistribution([rows([60000, 100000, 150000]), rows([250000])]);
  assert.equal(wide.width, 50000);
  assert.equal(wide.bins.length, 5);
  const mid = priceDistribution([rows([100000, 150000, 190000]), rows([60000])]);
  assert.equal(mid.width, 20000); // 0.5억 gives 27 bins, 1억 gives 14, 2억 gives 7
  assert.equal(mid.bins.length, 7);
  assert.equal(priceDistribution([[], null]), null);
  const partial = priceDistribution([rows([100000, 100000, 100000, 100000, 100000, 120000]), null]);
  assert.equal(partial.series[1], null);
  assert.equal(partial.series[0].few, false);
  assert.equal(partial.series[0].peak, 5);
  assert.equal(partial.series[0].counts.reduce((a, b) => a + b), 6);
});

test("the best value is marked only when two or more known values differ", () => {
  assert.deepEqual(bestIndexes([2008, 2015, 2015], "high"), [1, 2]);
  assert.deepEqual(bestIndexes([320, 150, 400], "low"), [1]);
  assert.deepEqual(bestIndexes([1000, 1000], "high"), []);
  assert.deepEqual(bestIndexes([1000, undefined], "high"), []);
  assert.deepEqual(bestIndexes([1000], "low"), []);
  assert.deepEqual(bestIndexes([null, 500, 300, NaN], "low"), [2]);
});
