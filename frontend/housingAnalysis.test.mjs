import test from "node:test";
import assert from "node:assert/strict";
import { comparisonHighlights, EMPTY_FILTERS, activeFilters, matchingComplex, changePercent, searchComplexes, searchRegions }
  from "./housingAnalysis.mjs";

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
