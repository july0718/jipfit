import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

function load(file) {
  const {outputFiles} = buildSync({entryPoints: [import.meta.dirname + "/" + file], bundle: true, write: false,
    platform: "node", external: ["react"]});
  const module = {exports: {}};
  new Function("module", "require", outputFiles[0].text)(module, createRequire(import.meta.url));
  return module.exports;
}

const render = (view, props) => renderToStaticMarkup(React.createElement(view, props));
const count = (html, pattern) => (html.match(pattern) || []).length;
const noop = () => {};

const home = {
  complex_id: "11710-1234",
  area_group: "A",
  name: "파크리오",
  representative_area: 109.12,
  pyeong_min: 33,
  pyeong_max: 33,
  predictable: true,
  marker_price_manwon: 275000
};
const latest = {
  contract_date: "2026-12-14",
  price_manwon: 275000,
  floor: 10,
  area: 109.12,
  pyeong: 33,
  is_cancelled: false
};
const range = {
  months: 24,
  as_of: "2026-12",
  low_price_manwon: 123000,
  high_price_manwon: 174000,
  low_return_percent: -10,
  high_return_percent: 20,
  coverage_pct: 63.8,
  validation_n: 1500
};
const months = [3, 6, 12];
const forecast = {
  as_of: "2026-12",
  reference_price_manwon: 291600,
  model_version: "W2",
  forecasts: [
    {months: 3, price_manwon: 310000, return_percent: 6.31, low_price_manwon: 290000, high_price_manwon: 330000},
    {months: 6, price_manwon: 324600, return_percent: 11.32, low_price_manwon: 300000, high_price_manwon: 350000},
    {months: 12, price_manwon: 340000, return_percent: 16.6, low_price_manwon: 310000, high_price_manwon: 370000}
  ],
  range_24: range,
  explanation: {
    school_reference: null,
    horizons: months.map(value => ({months: value, factors: [], sentences: []})),
    nearby: {
      mart: {name: "롯데마트", distance_m: 320, latitude: 37.5, longitude: 127},
      hospital: null,
      park: null,
      academy_count_1km: 12,
      note: "예측에 쓰지 않은 참고 정보입니다.",
      source: "생활시설 공공자료",
      as_of: "2020-01-01"
    },
    future_info: {
      radius_m: 1000,
      note: "예측에 쓰지 않은 사실 정보이며, 예정 일정은 바뀔 수 있습니다.",
      sources: {stations: "역 출처", projects: "정비사업 출처"},
      as_of: {stations: "2020-01-01", projects: "2020-01-01"},
      stations: [{line: "GTX-A", name: "삼성", status: "공사 중", opening: "2028-12", distance_m: 558,
        latitude: 37.5, longitude: 127}],
      projects: []
    }
  }
};
const complex = {
  complex_id: home.complex_id,
  name: "파크리오",
  address: "서울특별시 송파구 올림픽로 300",
  built: 2008,
  groups: [
    {...home},
    {area_group: "B", representative_area: 84.32, predictable: false, marker_price_manwon: null}
  ],
  facilities: {
    households: 1000,
    parking: 1.5,
    station: ["잠실역", "2호선", 211],
    schools: [["파크리오초등학교", "초등학교", 242], ["가락중학교", "중학교", 450]]
  },
  facility_sources: ["지하철역 좌표정보 2020-01-01", "학교 명부 2020-01-01", "생활시설 공공자료 2020-01-01"],
  holding: {
    construction: [{complex_id: home.complex_id, built: "2008", source: "공적장부", as_of: "2020-01-01"}],
    schedules: []
  }
};

test("B-1: the forecast and latest valid trade are compared in two columns with named bases", () => {
  const PriceOverview = load("PriceOverview.jsx").default;
  const html = render(PriceOverview, {home, data: forecast, forecast: forecast.forecasts[1],
    months: 6, count1y: 88, latest, unit: "pyeong"});
  assert.match(html, /class="price-overview"/);
  assert.ok(html.indexOf("price-overview-forecast") < html.indexOf("price-overview-trade"));
  assert.match(html, /6개월 예측 · 2027-06/);
  assert.match(html, />32\.46억</);
  assert.match(html, /예측 기준가 29\.16억 대비 \+11\.32%/);
  assert.match(html, /80% 예상 범위 30억 ~ 35억/);
  assert.match(html, /24개월 참고 범위 12\.3억 ~ 17\.4억/);
  assert.match(html, /최근 실거래 · 2026-12-14/);
  assert.match(html, />27\.5억</);
  assert.match(html, /33평 · 10층/);
  assert.match(html, /최근 1년 거래 88건/);
  assert.doesNotMatch(html, /→/);

  const noFloor = render(PriceOverview, {home, data: forecast, forecast: forecast.forecasts[1],
    months: 6, count1y: 88, latest: {...latest, floor: null}, unit: "pyeong"});
  const pyeongMeta = noFloor.match(/class="price-overview-meta">([^<]*)</);
  assert.equal(pyeongMeta?.[1], "33평");
  const squareMetres = render(PriceOverview, {home, data: forecast, forecast: forecast.forecasts[1],
    months: 6, count1y: 88, latest, unit: "m2"});
  assert.match(squareMetres, /전용 109\.12㎡ · 10층/);
});

test("B-1: the latest trade survives missing forecasts and distinguishes loading from no trades", () => {
  const PriceOverview = load("PriceOverview.jsx").default;
  const noForecast = render(PriceOverview, {home, data: null, forecast: null, months: 6,
    count1y: 88, latest, unit: "pyeong"});
  assert.match(noForecast, /최근 실거래 · 2026-12-14/);
  assert.match(noForecast, />27\.5억</);
  assert.match(noForecast, /33평 · 10층/);
  assert.match(noForecast, /최근 1년 거래 88건/);
  assert.doesNotMatch(noForecast, /32\.46억/);

  const empty = render(PriceOverview, {home, data: forecast, forecast: forecast.forecasts[1],
    months: 6, count1y: 0, latest: null, unit: "pyeong"});
  assert.match(empty, /유효 거래 없음/);
  assert.match(empty, /최근 1년 거래 0건/);
  const loading = render(PriceOverview, {home, data: forecast, forecast: forecast.forecasts[1],
    months: 6, count1y: null, latest: null, unit: "pyeong"});
  assert.doesNotMatch(loading, /유효 거래 없음|최근 1년 거래/);
  assert.match(loading, /최근 실거래</);
});

test("B-1: 24 months keeps the range summary class and uses the shared coverage label", () => {
  const PriceOverview = load("PriceOverview.jsx").default;
  const html = render(PriceOverview, {home, data: forecast, forecast: null, months: 24,
    count1y: 88, latest, unit: "pyeong"});
  assert.equal(count(html, /class="forecast-summary/g), 1);
  assert.match(html, /24개월 후 매매가 범위/);
  assert.match(html, />12\.3억 ~ 17\.4억</);
  assert.match(html, /과거 검증 포함률 약 64%/);
  assert.doesNotMatch(html, /참고용 · 실측 포함률/);
  assert.match(html, /최근 실거래 · 2026-12-14/);
  assert.match(html, />27\.5억</);
});

test("B-4: trade history marks one-trade extremes, badges only their rows and switches units", () => {
  const TradeHistory = load("TradeHistory.jsx").default;
  const rows = [
    {contract_date: "2026-11-20", price_manwon: 275000, floor: 10, area: 109.12, pyeong: 33},
    {contract_date: "2026-11-10", price_manwon: 250000, floor: 8, area: 109.12, pyeong: 33},
    {contract_date: "2026-11-01", price_manwon: 260000, floor: 7, area: 109.12, pyeong: 33},
    {contract_date: "2026-10-30", price_manwon: 990000, floor: 20, area: 109.12, pyeong: 33, is_cancelled: true}
  ];
  const html = render(TradeHistory, {rows, allRows: rows, error: "", retry: noop,
    basis: "supply", unit: "pyeong", years: 3});
  const extremes = html.match(/<ul class="trade-extremes"[\s\S]*?<\/ul>/)?.[0] || "";
  assert.match(extremes, /class="trade-extreme-high"/);
  assert.match(extremes, />최고<\/b>/);
  assert.match(extremes, />27\.5억</);
  assert.match(extremes, /\(2026-11-20\)/);
  assert.match(extremes, />최저<\/b>/);
  assert.match(extremes, />25억</);
  assert.match(extremes, /\(2026-11-10\)/);
  assert.doesNotMatch(extremes, /99억/);
  assert.equal(count(html, /class="trade-badge trade-badge-high"/g), 1);
  assert.equal(count(html, /class="trade-badge trade-badge-low"/g), 1);
  assert.match(html, />33평</);

  const squareMetres = render(TradeHistory, {rows, allRows: rows, error: "", retry: noop,
    basis: "supply", unit: "m2", years: 3});
  assert.match(squareMetres, />전용 109\.12㎡</);
  assert.doesNotMatch(squareMetres, />33평</);

  const equal = render(TradeHistory, {rows: rows.slice(1, 3).map(row => ({...row, price_manwon: 250000})),
    allRows: rows, error: "", retry: noop, basis: "supply", unit: "pyeong", years: 3});
  assert.doesNotMatch(equal, /trade-extremes|trade-badge/);
});

test("B-2/B-3/B-5/B-6: detail header is compact, data sits outside and the first tab is ordered", () => {
  const {default: ComplexDetail} = load("ComplexDetail.jsx");
  const html = render(ComplexDetail, {
    complex, home, forecastState: {data: forecast, error: "", retry: noop},
    initialMonths: 6, onChangeGroup: noop, onBack: noop, comparedGroup: null,
    onToggleCompare: noop, report: null, onOpenPerformance: noop, favorite: false,
    onToggleFavorite: noop, noteOpen: false, onToggleNote: noop, noteSlot: null
  });
  const header = html.match(/<header class="detail-head">[\s\S]*?<\/header>/)?.[0] || "";
  assert.match(header, /class="back-button" aria-label="목록으로"[^>]*>←<\/button>/);
  assert.match(header, /<div class="detail-heading"><h2>파크리오<\/h2><small class="detail-selection">33평 · 6개월<\/small><\/div>/);
  assert.match(header, /관심 ☆/);
  assert.match(header, /비교 담기/);
  assert.match(header, />메모</);
  assert.equal(count(header, /role="tab"/g), 5);
  assert.doesNotMatch(header, /detail-address|detail-meta/);
  const headerEnd = html.indexOf("</header>");
  assert.ok(html.indexOf("서울특별시 송파구 올림픽로 300") > headerEnd);
  assert.match(html, /서울특별시 송파구 올림픽로 300/);
  assert.match(html, /2008년 준공 · 1,000세대 · 세대당 1\.50대/);

  assert.match(html, /aria-label="면적 단위"/);
  assert.match(html, /aria-pressed="true">평<\/button>/);
  assert.match(html, /aria-pressed="false">㎡<\/button>/);
  assert.match(html, /<b>33평<\/b>/);
  assert.match(html, /<b>전용 25\.5평<\/b><small>전용 84\.32㎡<\/small><span class="tab-unpredictable">예측 없음<\/span>/);

  const summary = html.match(/<button type="button" class="facility-summary">([\s\S]*?)<\/button>/);
  assert.equal(summary?.[1], "역 211m · 초 242m · 세대수 1,000세대");

  const order = [
    'class="price-overview"',
    'class="facility-summary"',
    'class="forecast-timeline"',
    'class="forecast-drawer"',
    'class="scenario-drawer"'
  ].map(marker => html.indexOf(marker));
  assert.ok(order.every((index, position) => index >= 0 && (position === 0 || index > order[position - 1])), order.join(", "));
  assert.equal(count(html, /class="forecast-caution"/g), 1);

  const facilitiesIndex = html.indexOf('class="facility-directory"');
  const holdingIndex = html.indexOf('class="holding-conditions"');
  const collapsedIndex = html.indexOf('class="detail-facilities"');
  assert.ok(facilitiesIndex >= 0 && facilitiesIndex < holdingIndex && holdingIndex < collapsedIndex);
  assert.match(html, /class="facility-chips"[^>]*>.*aria-selected="true"[^>]*>지하철/);
  assert.match(html, />종류별 가장 가까운 곳 · 직선거리 기준</);
  const holding = html.slice(holdingIndex, html.indexOf("</section>", holdingIndex));
  assert.match(holding, /준공연도<\/dt><dd>2008년<small>공적장부 · 2020-01-01<\/small>/);
  assert.match(holding, />현재 연식</);
  assert.doesNotMatch(holding, /잠실역|파크리오초등학교|가락중학교|가장 가까운 역과 학교/);
});

test("B-5: holding conditions omit missing age rows and mark only complex.built as unverified", () => {
  const {HoldingConditions} = load("LongTerm.jsx");
  const unverified = render(HoldingConditions, {complex: {complex_id: "c", built: 2008, holding: {}}});
  assert.match(unverified, /class="holding-conditions"/);
  assert.match(unverified, /class="holding-built">준공연도 2008년 · 출처 미확인</);
  assert.doesNotMatch(unverified, /현재 연식|5년 후|10년 후/);

  const absent = render(HoldingConditions, {complex: {complex_id: "c", built: 0, holding: {}}});
  assert.doesNotMatch(absent, /준공연도|현재 연식|5년 후|10년 후|holding-built/);
});

test("the reference forecast shows where it starts, and each factor the inputs behind it", () => {
  const {default: ComplexDetail} = load("ComplexDetail.jsx");
  const explained = {...forecast, explanation: {...forecast.explanation, origin_help: "출발점 설명", reference_help: "기준 설명",
    usual: [{label: "연식", value: "16년"}],
    horizons: [{months: 6, reference_percent: 6.62, return_percent: 5.36, sentences: ["요약 문장"],
      origin: {percent: 5.89, condition_points: 0.73, rows: 743735},
      factors: [{key: "macro", label: "금리·거시", percent_points: -1.26,
        evidence: [{label: "물가 상승률", value: "2.8%", usual: "1.7%"}]},
        {key: "correction", label: "모델 보정", percent_points: 0}]}]}};
  const html = render(ComplexDetail, {complex, home, forecastState: {data: explained, error: "", retry: noop},
    initialMonths: 6, onChangeGroup: noop, onBack: noop, comparedGroup: null, onToggleCompare: noop, report: null,
    onToggleFavorite: noop, onToggleNote: noop, noteSlot: null});
  assert.match(html, /과거 평균에서 출발<small>서울 실거래 6개월 변화율 평균 · 학습 74만 건<\/small>/);
  assert.match(html, /\+5\.89%.*평범한 조건 반영.*\+0\.73%p.*평상시 예측.*\+6\.62%/);
  assert.match(html, /물가 상승률 <b>2\.8%<\/b> · 평상시 1\.7%/);
  assert.match(html, /평상시 예측은 어떻게 정하나요\?.*출발점 설명.*16년.*요약 문장/);
  assert.doesNotMatch(html, /모델 보정/);
});
