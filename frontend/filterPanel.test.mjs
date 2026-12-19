import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { EMPTY_FILTERS } from "./housingAnalysis.mjs";

function load(file) {
  const {outputFiles} = buildSync({entryPoints: [import.meta.dirname + "/" + file], bundle: true, write: false,
    platform: "node", external: ["react"]});
  const module = {exports: {}};
  new Function("module", "require", outputFiles[0].text)(module, createRequire(import.meta.url));
  return module.exports;
}
const render = (view, props) => renderToStaticMarkup(React.createElement(view, props));
const noop = () => {};
const panelModule = load("FilterPanel.jsx");
const FilterPanel = panelModule.default;
const {FilterBar, AppliedFilters, priceChipLabel, sizeChipLabel, quickChipPatch, quickChipState, toggleBand, resetSection, priceError} = panelModule;

const districts = [{name: "광진구"}, {name: "송파구"}];
const panelProps = {filters: EMPTY_FILTERS, setFilters: noop, districts, scope: null, onScope: noop,
  count: 12, loading: false, onClose: noop};
const panel = (extra = {}) => render(FilterPanel, {...panelProps, ...extra});
const bar = (extra = {}) => render(FilterBar, {filters: EMPTY_FILTERS, setFilters: noop, onOpen: noop, ...extra});
const applied = (extra = {}) => render(AppliedFilters, {filters: EMPTY_FILTERS, setFilters: noop, ...extra});
const tagWith = (html, pattern) => (html.match(pattern) || [""])[0];

test("filter bar shows the quick chips and the active-condition count", () => {
  const html = bar();
  for (const label of ["가격", "면적", "역세권 500m", "신축 10년 이내", "1,000세대+", "상세 필터 0"])
    assert.ok(html.includes(">" + label + "</button>"), label);
  assert.match(html, /role="group" aria-label="빠른 조건"/);
  assert.ok(tagWith(html, /<button[^>]*>가격<\/button>/).includes('data-active="false"'));
  assert.ok(tagWith(html, /<button[^>]*>면적<\/button>/).includes('data-active="false"'));
  assert.equal(applied(), "");
  assert.doesNotMatch(html, /aria-label="켠 조건"|>초기화<\/button>/);
});

test("filter bar budget/size chips reflect their conditions and 상세 필터 counts every active condition", () => {
  const year = new Date().getFullYear();
  const filters = {...EMPTY_FILTERS, priceBands: ["from5"], exclusiveBands: ["e85"],
    station: "500", households: "1000", yearMin: String(year - 10), yearMax: ""};
  const html = bar({filters});
  // 예산(가격대+예산)·면적(전용면적)·세대수·역·준공 조건이 모두 켜져 있다.
  assert.ok(tagWith(html, /<button[^>]*>가격 5~10억<\/button>/).includes('data-active="true"'));
  assert.ok(tagWith(html, /<button[^>]*>면적 60~85㎡<\/button>/).includes('data-active="true"'));
  assert.ok(html.includes(">상세 필터 5</button>"));
  for (const label of ["역세권 500m", "신축 10년 이내", "1,000세대+"])
    assert.ok(html.includes('aria-pressed="true">' + label + "</button>"), label);
  const plain = bar();
  for (const label of ["역세권 500m", "신축 10년 이내", "1,000세대+"])
    assert.ok(plain.includes('aria-pressed="false">' + label + "</button>"), label);
});

test("active conditions appear as removable chips with a reset, using activeFilters", () => {
  const html = applied({filters: {...EMPTY_FILTERS, priceBands: ["from5"], station: "500"}});
  assert.match(html, /role="group" aria-label="켠 조건"/);
  assert.match(html, /aria-label="5~10억 조건 해제"/);
  assert.match(html, /aria-label="역 500m 이내 조건 해제"/);
  assert.match(html, /aria-label="역 500m 이내 조건 해제"[^>]*>역 500m 이내 <span aria-hidden="true">×<\/span>/);
  assert.match(html, /class="chip reset"[^>]*>초기화<\/button>/);
  assert.ok(bar({filters: {...EMPTY_FILTERS, priceBands: ["from5"], station: "500"}}).includes(">상세 필터 2</button>"));
});

test("quick chips toggle their presets immediately and leave other filters alone", () => {
  const year = 2026;
  assert.deepEqual(quickChipPatch(EMPTY_FILTERS, "station", year), {station: "500"});
  assert.deepEqual(quickChipPatch({...EMPTY_FILTERS, station: "500"}, "station", year), {station: ""});
  assert.deepEqual(quickChipPatch(EMPTY_FILTERS, "newBuild", year), {yearMin: "2016", yearMax: ""});
  assert.deepEqual(quickChipPatch({...EMPTY_FILTERS, yearMin: "2016", yearMax: ""}, "newBuild", year),
    {yearMin: "", yearMax: ""});
  assert.deepEqual(quickChipPatch(EMPTY_FILTERS, "households", year), {households: "1000"});
  assert.deepEqual(quickChipPatch({...EMPTY_FILTERS, households: "1000"}, "households", year), {households: ""});
  assert.deepEqual(quickChipPatch(EMPTY_FILTERS, "unknown", year), {});
  assert.equal(quickChipState({...EMPTY_FILTERS, yearMin: "2016", yearMax: ""}, "newBuild", year), true);
  assert.equal(quickChipState({...EMPTY_FILTERS, yearMin: "2016", yearMax: "2020"}, "newBuild", year), false);
  assert.equal(quickChipState({...EMPTY_FILTERS, station: "400"}, "station", year), false);
  // 다른 조건(onlyReady 등)은 건드리지 않는다.
  const patch = quickChipPatch({...EMPTY_FILTERS, onlyReady: true}, "station", year);
  assert.deepEqual(Object.keys(patch), ["station"]);
});

test("band chips are alternatives on one line: a second click turns the same chip off", () => {
  const first = toggleBand({...EMPTY_FILTERS, station: "400"}, "priceBands", "under5");
  assert.deepEqual(first.priceBands, ["under5"]);
  assert.equal(first.station, "400");
  const second = toggleBand(first, "priceBands", "from5");
  assert.deepEqual(second.priceBands, ["under5", "from5"]);
  assert.deepEqual(toggleBand(second, "priceBands", "under5").priceBands, ["from5"]);
  assert.deepEqual(toggleBand({...EMPTY_FILTERS, exclusiveBands: ["e85"]}, "exclusiveBands", "e85").exclusiveBands, []);
  assert.deepEqual(toggleBand(EMPTY_FILTERS, "pyeongBands", "p20").pyeongBands, ["p20"]);
  // 원본 필터를 바꾸지 않는다.
  assert.deepEqual(EMPTY_FILTERS.priceBands, []);
  assert.deepEqual(EMPTY_FILTERS.exclusiveBands, []);
  assert.deepEqual(EMPTY_FILTERS.pyeongBands, []);
});

test("filter panel renders every A-3 section with its own reset and the existing wording", () => {
  const html = panel();
  for (const heading of ["찾는 범위", "가격", "전용면적", "단지", "입지", "예측 가능한 평형만", "공급 평형대"])
    assert.ok(html.includes(heading), heading);
  for (const label of ["찾는 범위", "가격", "전용면적", "단지", "입지", "예측 가능한 평형만", "공급 평형대"])
    assert.ok(html.includes('aria-label="' + label + ' 초기화"'), label + " 초기화");
  for (const label of ["최소 (억 원)", "최대 (억 원)", "준공연도 최소", "준공연도 최대", "최소 세대수",
    "최소 세대당 주차(대)", "역까지 최대 직선거리(m)", "학교급", "학교까지 최대 직선거리(m)"])
    assert.ok(html.includes(label), label);
  assert.ok(html.includes("← 목록으로</button>"));
  assert.ok(html.includes(">전체 초기화</button>"));
  assert.ok(html.includes(">12개 단지 보기</button>"));
  assert.ok(html.includes("예측 가능한 평형만"));
  assert.match(html, /step="0\.01"/);
  assert.match(html, /step="0\.1"/);
  assert.match(html, /inputmode="decimal"/i);
  // 값이 없는 입력은 제한 없음으로 비워 둔다.
  assert.match(html, /placeholder="제한 없음"/);
  assert.doesNotMatch(html, /조건에 맞는 단지가 없습니다/);
});

test("supply pyeong bands stay folded with the existing 4% note", () => {
  const html = panel();
  const start = html.indexOf("<details");
  assert.ok(start >= 0, "details element");
  const details = html.slice(start, html.indexOf("</details>") + "</details>".length);
  const openTag = details.slice(0, details.indexOf(">") + 1);
  assert.ok(openTag.includes('class="filter-more filter-section"'));
  assert.ok(!/\bopen\b/.test(openTag), "collapsed by default");
  assert.ok(details.includes(">공급 평형대</summary>"));
  for (const label of ["20평대 미만", "20평대", "30평대", "40평대 이상"])
    assert.ok(details.includes(label), label);
  assert.ok(details.includes("공급면적이 확인된 단지만 해당됩니다(현재 면적군의 약 4%). 평형이 확인되지 않은 단지는 전용면적으로 찾아 주세요."));
});

test("scope shows map, Seoul-wide and the district picker without losing an unloaded district", () => {
  const map = panel({scope: null});
  assert.ok(tagWith(map, /<input[^>]*value="map"[^>]*>/).includes('checked=""'));
  assert.ok(!tagWith(map, /<input[^>]*value="seoul"[^>]*>/).includes("checked"));
  assert.ok(map.includes("지도 범위"));
  assert.ok(map.includes("서울 전체"));
  assert.ok(map.includes(">구 선택</option>"));

  const seoul = panel({scope: ""});
  assert.ok(tagWith(seoul, /<input[^>]*value="seoul"[^>]*>/).includes('checked=""'));
  assert.ok(!tagWith(seoul, /<input[^>]*value="map"[^>]*>/).includes("checked"));

  const district = panel({scope: "송파구"});
  assert.ok(!tagWith(district, /<input[^>]*value="map"[^>]*>/).includes("checked"));
  assert.ok(!tagWith(district, /<input[^>]*value="seoul"[^>]*>/).includes("checked"));
  assert.ok(tagWith(district, /<option[^>]*value="송파구"[^>]*>/).includes("selected"));
  for (const name of ["광진구", "송파구"]) assert.ok(district.includes(">" + name + "</option>"), name);

  // 구 목록을 아직 불러오지 못했어도 현재 구는 선택값으로 남는다.
  const waiting = panel({scope: "강남구", districts: []});
  assert.ok(tagWith(waiting, /<option[^>]*value="강남구"[^>]*>/).includes("selected"));
});

test("panel controls reflect the current filters", () => {
  const filters = {...EMPTY_FILTERS, priceBands: ["under5"], exclusiveBands: ["e85"], pyeongBands: ["p20"],
    yearMin: "2010", yearMax: "2020", households: "300", parking: "1.2", station: "500", school: "300",
    schoolLevel: "중학교", onlyReady: true, priceMin: "5", priceMax: "9"};
  const html = panel({filters, count: 1234});
  assert.equal((html.match(/aria-pressed="true"/g) || []).length, 3);
  assert.ok(html.includes('aria-pressed="true">5억 미만</button>'));
  assert.ok(html.includes('aria-pressed="true">60~85㎡</button>'));
  assert.ok(html.includes('aria-pressed="true">20평대</button>'));
  for (const value of ["2010", "2020", "300", "1.2", "500", "300", "5", "9"])
    assert.ok(html.includes('value="' + value + '"'), value);
  assert.ok(tagWith(html, /<input type="checkbox"[^>]*>/).includes('checked=""'));
  assert.ok(html.includes(">중학교</option>"));
  assert.ok(html.includes(">1,234개 단지 보기</button>"));
});

test("a zero count shows the empty message next to the count button, but not while loading", () => {
  const empty = panel({count: 0});
  assert.ok(empty.includes(">0개 단지 보기</button>"));
  assert.match(empty, /role="status">조건에 맞는 단지가 없습니다</);
  const busy = panel({count: 0, loading: true});
  assert.doesNotMatch(busy, /조건에 맞는 단지가 없습니다/);
  assert.match(busy, /role="status">단지를 불러오는 중…</);
  assert.match(busy, /aria-busy="true"/);
});

test("a minimum above the maximum shows the existing preferencesError wording once", () => {
  const html = panel({filters: {...EMPTY_FILTERS, priceMin: "12", priceMax: "5"}});
  assert.match(html, /role="alert">최대 예산을 최소 예산 이상으로 입력해 주세요\.<\/p>/);
  assert.equal((html.match(/최대 예산을 최소 예산 이상으로 입력해 주세요\./g) || []).length, 1);
  assert.equal((html.match(/aria-invalid="true"/g) || []).length, 2);
  assert.ok(html.includes('aria-describedby="filter-price-error"'));
  // 같은 값이면 오류가 아니다.
  assert.doesNotMatch(panel({filters: {...EMPTY_FILTERS, priceMin: "5", priceMax: "5"}}),
    /최대 예산을 최소 예산 이상으로 입력해 주세요\./);
  assert.doesNotMatch(panel({filters: {...EMPTY_FILTERS, priceMin: "5"}}),
    /최대 예산을 최소 예산 이상으로 입력해 주세요\./);
  assert.doesNotMatch(panel(), /role="alert"/);
  // 문구와 판단은 시작 화면의 preferencesError를 그대로 쓴다.
  const {preferencesError} = load("Experience.jsx");
  assert.equal(priceError({...EMPTY_FILTERS, priceMin: "12", priceMax: "5"}), preferencesError({price_min: 12, price_max: 5}));
  assert.equal(priceError({...EMPTY_FILTERS, priceMin: "5", priceMax: "12"}), "");
  assert.equal(priceError({...EMPTY_FILTERS, priceMin: "5"}), "");
});

test("each section reset clears only its own values", () => {
  const full = {...EMPTY_FILTERS, priceBands: ["under5"], priceMin: "3", priceMax: "9", exclusiveBands: ["e85"],
    yearMin: "2010", yearMax: "2020", households: "300", parking: "1.2", station: "500", school: "300",
    schoolLevel: "중학교", onlyReady: true, pyeongBands: ["p20"]};
  const price = resetSection(full, "price");
  assert.deepEqual([price.priceBands, price.priceMin, price.priceMax], [[], "", ""]);
  assert.deepEqual([price.exclusiveBands, price.station], [["e85"], "500"]);

  const size = resetSection(full, "exclusive");
  assert.deepEqual(size.exclusiveBands, []);
  assert.deepEqual([size.priceBands, size.priceMin], [["under5"], "3"]);

  const complex = resetSection(full, "complex");
  assert.deepEqual([complex.yearMin, complex.yearMax, complex.households, complex.parking], ["", "", "", ""]);
  assert.equal(complex.station, "500");

  const location = resetSection(full, "location");
  assert.deepEqual([location.station, location.school, location.schoolLevel], ["", "", "초등학교"]);
  assert.equal(location.households, "300");

  const ready = resetSection(full, "onlyReady");
  assert.equal(ready.onlyReady, false);
  assert.equal(ready.station, "500");

  const pyeong = resetSection(full, "pyeong");
  assert.deepEqual(pyeong.pyeongBands, []);
  assert.equal(pyeong.onlyReady, true);

  assert.deepEqual(resetSection(full, "unknown"), full);
  // 전체 초기화가 돌아가는 기본값은 모든 조건이 비어 있다.
  for (const key of ["priceBands", "exclusiveBands", "pyeongBands"]) assert.deepEqual(EMPTY_FILTERS[key], []);
  for (const key of ["priceMin", "priceMax", "yearMin", "yearMax", "households", "parking", "station", "school"])
    assert.equal(EMPTY_FILTERS[key], "");
  assert.equal(EMPTY_FILTERS.onlyReady, false);
  assert.equal(EMPTY_FILTERS.schoolLevel, "초등학교");
});

test("a zoomed-out map range explains the missing count instead of claiming no complexes match", () => {
  const zoomed = panel({count: 0, zoomedOut: true});
  assert.match(zoomed, /지도를 확대하거나 찾는 범위를 고르면 단지 수가 나옵니다/);
  assert.match(zoomed, />목록으로<\/button>/);
  assert.doesNotMatch(zoomed, /조건에 맞는 단지가 없습니다|0개 단지 보기/);
  // A chosen scope (Seoul or a district) is not affected by the map zoom.
  for (const scope of ["", "송파구"]) {
    const chosen = panel({count: 0, zoomedOut: true, scope});
    assert.match(chosen, /조건에 맞는 단지가 없습니다/);
    assert.match(chosen, />0개 단지 보기<\/button>/);
  }
  // Zoomed in with a real zero result keeps the factual message.
  assert.match(panel({count: 0, zoomedOut: false}), /조건에 맞는 단지가 없습니다/);
  assert.match(panel({count: 12, zoomedOut: true}), />12개 단지 보기<\/button>/);
});

test("the 상세 필터 chip leads the quick chip row", () => {
  const html = bar();
  const at = label => html.indexOf(">" + label + "</button>");
  assert.ok(at("상세 필터 0") > 0);
  for (const label of ["가격", "면적", "역세권 500m", "신축 10년 이내", "1,000세대+"])
    assert.ok(at("상세 필터 0") < at(label), label);
});

test("F-4 the price and area chips show the chosen values and count when there are several", () => {
  assert.equal(priceChipLabel(EMPTY_FILTERS), "가격");
  assert.equal(priceChipLabel({...EMPTY_FILTERS, priceBands: ["from10"]}), "가격 10~15억");
  assert.equal(priceChipLabel({...EMPTY_FILTERS, priceBands: ["from10", "from15"]}), "가격 2개");
  assert.equal(priceChipLabel({...EMPTY_FILTERS, priceMin: "8", priceMax: "12"}), "가격 8~12억");
  assert.equal(priceChipLabel({...EMPTY_FILTERS, priceMin: "8"}), "가격 8억 이상");
  assert.equal(priceChipLabel({...EMPTY_FILTERS, priceBands: ["from10"], priceMax: "20"}), "가격 2개");
  assert.equal(sizeChipLabel(EMPTY_FILTERS), "면적");
  assert.equal(sizeChipLabel({...EMPTY_FILTERS, exclusiveBands: ["e85"]}), "면적 60~85㎡");
  assert.equal(sizeChipLabel({...EMPTY_FILTERS, exclusiveBands: ["e60", "e85"]}), "면적 2개");
  const html = bar({filters: {...EMPTY_FILTERS, priceBands: ["from10"]}});
  assert.ok(html.includes(">가격 10~15억</button>"));
  // The small windows are closed until a chip is pressed; below 960px the chips open the full filter instead.
  assert.doesNotMatch(html, /filter-popover/);
  assert.ok(tagWith(bar({compact: true}), /<button[^>]*>가격<\/button>/) !== "");
  assert.doesNotMatch(tagWith(bar({compact: true}), /<button[^>]*>가격<\/button>/), /aria-haspopup/);
  assert.match(tagWith(bar(), /<button[^>]*>가격<\/button>/), /aria-haspopup="dialog"/);
});

test("F-4 the arrows are hidden until the row overflows and the row keeps its group name", () => {
  const html = bar();
  assert.equal((html.match(/class="map-filter-arrow"[^>]*hidden=""/g) || []).length, 2);
  assert.match(html, /aria-label="조건 줄 왼쪽으로 넘기기"/);
  assert.match(html, /aria-label="조건 줄 오른쪽으로 넘기기"/);
  assert.match(html, /role="group" aria-label="빠른 조건"/);
});
