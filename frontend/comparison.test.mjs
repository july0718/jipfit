import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { build } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MEDIUM_CONFIDENCE_BADGE, ONE_YEAR_FORECAST_CAUTION } from "./display.mjs";

// The comparison chart in PriceCharts.jsx is rendered by the parent part of session C. These tests
// cover the surrounding comparison screen only, so the chart is replaced by a small stand-in that
// records the columns passed to its one call site. Nothing else is mocked; the screen still mounts
// its real hooks and child components, and react-dom/server does not run effects or fetch.
const stubCharts = {
  name: "comparison-chart-stand-in",
  setup(build) {
    build.onResolve({filter: /^\.\/PriceCharts$/}, args => ({path: args.path, namespace: "chart-stand-in"}));
    build.onLoad({filter: /.*/, namespace: "chart-stand-in"}, () => ({
      contents: [
        'import React from "react";',
        'export const ComparisonChart = ({columns}) => React.createElement("figure", {"data-chart": "comparison", "data-columns": columns.length});',
        'export const ForecastTimeline = () => null;',
        'export const colors = ["#087e74", "#994b19", "#5952a4", "#9c3457"];',
        'export const ComparisonPoint = ({x, y, r}) => React.createElement("circle", {cx: x, cy: y, r});'
      ].join("\n"),
      loader: "js", resolveDir: import.meta.dirname
    }));
  }
};
const {outputFiles} = await build({
  entryPoints: [import.meta.dirname + "/Comparison.jsx"],
  bundle: true, write: false, outdir: "out", platform: "node", external: ["react"], plugins: [stubCharts]
});
const screen = {exports: {}};
new Function("module", "require", outputFiles[0].text)(screen, createRequire(import.meta.url));
const {default: Comparison, CompareToolbar, OutlookCandidate, comparisonBasisLabel, comparisonSummaryText,
  areasDifferBeyond} = screen.exports;
// The pictures are checked with the real chart shapes, so this second bundle keeps PriceCharts.
const {outputFiles: realFiles} = await build({
  entryPoints: [import.meta.dirname + "/Comparison.jsx"],
  bundle: true, write: false, outdir: "out", platform: "node", external: ["react"]
});
const real = {exports: {}};
new Function("module", "require", realFiles[0].text)(real, createRequire(import.meta.url));
const {RadarChart, PricePositions, PriceDistribution, columnRadar, positionValues, binLabel} = real.exports;

const render = (view, props) => plain(renderToStaticMarkup(React.createElement(view, props)));
// react-dom/server puts comment markers between adjacent text nodes, which would break text matching.
const plain = html => html.replace(/<!-- -->/g, "");
const count = (html, pattern) => (html.match(pattern) || []).length;
const noop = () => {};

const months = [3, 6, 12];
const home = (name, representative_area, extra = {}) => ({complex_id: "c-" + name, area_group: "a1", name,
  address: "서울 " + name + "로 1", representative_area, pyeong_min: 33, pyeong_max: 33, built: 2008,
  facilities: {}, ...extra});
const forecast = (asOf, extra = {}) => ({as_of: asOf, reference_price_manwon: 100000, confidence_tier: "high",
  forecasts: months.map(m => ({months: m, price_manwon: 100000 + m * 1000, return_percent: m})), ...extra});
const latest = {price_manwon: 98000, contract_date: "2026-12-14", pyeong: 33, area: 84.99, floor: 10};
const loaded = (item, forecastValue) => ({item, data: {latest, forecast: forecastValue, count: 4, trades: []}});
const comparisonProps = (items, extra = {}) => ({items, months: 6, setMonths: noop, remove: noop, close: noop,
  save: async () => true, busy: false, error: null, signedIn: false, saveLimit: 4, ...extra});

test("the fixed summary names the period, one forecast basis, selected areas and the single-trade basis", () => {
  const columns = [loaded(home("가단지", 84), forecast("2026-12")), loaded(home("나단지", 84), forecast("2026-12"))];
  const html = render(CompareToolbar, {columns, months: 6, horizons: [3, 6, 12], setMonths: noop});
  assert.match(html, /^<div class="compare-toolbar">/);
  assert.match(html, /<p class="compare-summary">예측 기간 6개월 · 예측 기준 2026-12 · 단지별 선택 면적 · 최근 실거래는 한 건 기준<\/p>/);
  assert.match(html, /<label class="compare-period">같은 예측 기간으로 보기<select/);
  assert.match(html, /<option value="3">3개월<\/option><option value="6" selected="">6개월<\/option><option value="12">1년<\/option><\/select><\/label>/);
  assert.doesNotMatch(html, /면적이 다른 단지를 비교하고 있습니다/);
  assert.equal(comparisonSummaryText(columns, 12),
    "예측 기간 1년 · 예측 기준 2026-12 · 단지별 선택 면적 · 최근 실거래는 한 건 기준");
});

test("forecast basis months are shared only when every complex has the same month", () => {
  const same = [loaded(home("가단지", 84), forecast("2026-12")), loaded(home("나단지", 84), forecast("2026-12")),
    loaded(home("다단지", 84), forecast("2026-12"))];
  assert.equal(comparisonBasisLabel(same), "예측 기준 2026-12");
  const different = [loaded(home("가단지", 84), forecast("2026-12")), loaded(home("나단지", 84), forecast("2027-01"))];
  const differing = render(CompareToolbar, {columns: different, months: 6, horizons: [3, 6, 12], setMonths: noop});
  assert.match(differing, /예측 기간 6개월 · 단지별 기준월 다름 · 단지별 선택 면적 · 최근 실거래는 한 건 기준/);
  assert.doesNotMatch(differing, /예측 기준 20/);
  assert.equal(comparisonBasisLabel(different), "단지별 기준월 다름");
  // A month that is still loading, failed, or has no forecast is unknown, never guessed as common.
  for (const data of [null, {error: "불러오지 못했어요"}, {...different[0].data, forecast: null}]) {
    const partial = [different[0], {item: different[1].item, data}];
    assert.equal(comparisonBasisLabel(partial), null);
    const html = render(CompareToolbar, {columns: partial, months: 6, horizons: [3, 6, 12], setMonths: noop});
    assert.doesNotMatch(html, /예측 기준|기준월 다름/);
    assert.match(html, /예측 기간 6개월 · 단지별 선택 면적 · 최근 실거래는 한 건 기준/);
  }
});

test("the summary and period selector sit at the top of the dialog and follow the existing months props", () => {
  const items = [home("가단지", 84), home("나단지", 84)];
  for (const [requested, label, value] of [[6, "6개월", 6], [12, "1년", 12], [3, "3개월", 3], [24, "6개월", 6]]) {
    const html = render(Comparison, comparisonProps(items, {months: requested}));
    assert.match(html, /^<dialog class="compare-dialog"/);
    const top = html.slice(html.indexOf('<div class="compare-top">'), html.indexOf('<div class="compare-body">'));
    assert.match(top, /class="compare-heading"/);
    assert.match(top, new RegExp(`예측 기간 ${label} · 단지별 선택 면적 · 최근 실거래는 한 건 기준`));
    assert.match(top, /같은 예측 기간으로 보기<select/);
    assert.ok(html.indexOf('class="compare-toolbar"') < html.indexOf('class="outlook-overview"'));
    assert.ok(html.indexOf('class="compare-toolbar"') < html.indexOf('class="compare-body"'));
    assert.match(top, new RegExp(`<option value="${value}" selected="">`));
  }
  const empty = render(Comparison, comparisonProps([]));
  assert.match(empty, /단지 상세에서 평형을 고른 뒤 ‘비교 담기’를 누르세요\./);
  assert.doesNotMatch(empty, /compare-toolbar/);
});

test("the chart keeps its one call with the columns, numbers follow the compared order like the map", () => {
  const items = [home("가단지", 84), home("나단지", 84), home("다단지", 84), home("라단지", 84)];
  const html = render(Comparison, comparisonProps(items));
  assert.equal(count(html, /<figure data-chart="comparison" data-columns="4"><\/figure>/g), 1);
  assert.equal(count(html, /class="compare-number"/g), 8);
  ["가단지", "나단지", "다단지", "라단지"].forEach((name, i) => {
    assert.ok(html.includes(`<h4><span class="compare-number">${i + 1}</span> ${name}</h4>`), "card " + name);
    assert.ok(html.includes(`<th><span class="compare-number">${i + 1}</span> ${name}<small>`), "table " + name);
  });
  const reversed = render(Comparison, comparisonProps([items[2], items[0]]));
  assert.match(reversed, /<h4><span class="compare-number">1<\/span> 다단지<\/h4>/);
  assert.match(reversed, /<h4><span class="compare-number">2<\/span> 가단지<\/h4>/);
});

test("the area-difference notice appears only when the selected areas differ by more than 10㎡", () => {
  assert.equal(areasDifferBeyond([home("가", 84.99), home("나", 74.99)]), false); // 10.00㎡ apart
  assert.equal(areasDifferBeyond([home("가", 84), home("나", 74)]), false); // exactly 10㎡
  assert.equal(areasDifferBeyond([home("가", 84.99), home("나", 74.98)]), true); // 10.01㎡ apart
  assert.equal(areasDifferBeyond([home("가", 85), home("나", 74.99)]), true); // 10.01㎡ apart
  assert.equal(areasDifferBeyond([home("가", 84), home("나", 84)]), false);
  assert.equal(areasDifferBeyond([home("가", 84)]), false);
  assert.equal(areasDifferBeyond([home("가", 84), home("나", undefined)]), false);
  const notice = /<p class="compare-area-note" role="note">면적이 다른 단지를 비교하고 있습니다\.<\/p>/g;
  assert.equal(count(render(Comparison, comparisonProps([home("가단지", 84.99), home("나단지", 74.99)])), notice), 0);
  assert.equal(count(render(Comparison, comparisonProps([home("가단지", 84), home("나단지", 74)])), notice), 0);
  const over = render(Comparison, comparisonProps([home("가단지", 85), home("나단지", 74.99)]));
  assert.equal(count(over, notice), 1);
  const top = over.slice(over.indexOf('class="compare-toolbar"'), over.indexOf('class="outlook-overview"'));
  assert.match(top, /면적이 다른 단지를 비교하고 있습니다\./);
  assert.match(top, /단지별 선택 면적/);
});

test("a candidate card reads recent trade, forecast basis, forecast price and the change from that basis", () => {
  const item = home("가단지", 84.99);
  const data = {latest, forecast: forecast("2026-12"), count: 4, trades: []};
  const html = render(OutlookCandidate, {item, number: 2, data, months: 6, retry: noop});
  assert.match(html, /^<article class="outlook-candidate">/);
  assert.match(html, /<h4><span class="compare-number">2<\/span> 가단지<\/h4>/);
  const dl = html.slice(html.indexOf('<dl class="outlook-price-path">'), html.indexOf("</dl>") + 5);
  const terms = [...dl.matchAll(/<dt>(.*?)<\/dt>/g)].map(match => match[1]);
  assert.deepEqual(terms.slice(0, 2), ["최근 실거래", "예측 기준가"]);
  assert.match(terms[2], /^6개월 후 예측가 · 2027-06$/);
  assert.ok(dl.indexOf("최근 실거래") < dl.indexOf("예측 기준가"));
  assert.ok(dl.indexOf("예측 기준가") < dl.indexOf("6개월 후 예측가"));
  assert.ok(dl.indexOf("6개월 후 예측가") < dl.indexOf("기준가 대비"));
  assert.match(dl, /<dt>최근 실거래<\/dt><dd>9억 8,000만 원<small>2026-12-14 · 33평 \(84\.99㎡\)<\/small><\/dd>/);
  assert.match(dl, /<dt>예측 기준가<\/dt><dd>10억 원<small>2026-12 기준<\/small><\/dd>/);
  assert.match(dl, /<dd>10억 6,000만 원<small>기준가 대비 \+6\.00%<\/small><\/dd>/);
  assert.match(html, /<p class="outlook-data-note">이 면적군 유효 거래 4건<\/p>/);
  assert.equal(html.includes(ONE_YEAR_FORECAST_CAUTION), false);
});

test("the medium-confidence wording and the empty, loading and error states are unchanged", () => {
  const item = home("가단지", 84);
  const data = {latest, count: 3, trades: [],
    forecast: {...forecast("2026-12"), confidence_tier: "medium",
      forecasts: [{months: 3, price_manwon: 103000, return_percent: 3}]}};
  const medium = render(OutlookCandidate, {item, number: 1, data, months: 3, retry: noop});
  assert.equal(MEDIUM_CONFIDENCE_BADGE, "최근 1년 거래 2건 · 3개월 예측만 제공");
  assert.ok(medium.includes(`<p class="outlook-data-note">이 면적군 유효 거래 3건 · ${MEDIUM_CONFIDENCE_BADGE}</p>`));
  assert.match(medium, /<dt>3개월 후 예측가/);
  assert.match(medium, /기준가 대비 \+3\.00%/);
  const none = render(OutlookCandidate, {item, number: 1, data: {...data, latest: null, forecast: null}, months: 6, retry: noop});
  assert.match(none, /<dt>최근 실거래<\/dt><dd>거래 없음<\/dd>/);
  assert.match(none, /<dt>예측 기준가<\/dt><dd>산정값 없음<\/dd>/);
  assert.match(none, /<dt>6개월 후 예측가<\/dt><dd>이 기간의 예측 없음<\/dd>/);
  assert.doesNotMatch(none, /기준가 대비|최근 1년 거래 2건/);
  assert.match(render(OutlookCandidate, {item, number: 1, data: null, months: 6, retry: noop}),
    /가격과 전망을 불러오는 중이에요\./);
  assert.match(render(OutlookCandidate, {item, number: 1, data: {error: "실패"}, months: 6, retry: noop}),
    /자료를 불러오지 못했어요\./);
});

test("the comparison screen itself adds no second one-year caution and keeps its disclaimers", () => {
  // ComparisonChart renders the one visible caution note for any compared one-year forecast.
  // The screen must not repeat it in the cards, the table or the evidence area.
  const item = home("가단지", 84);
  const data = {latest, forecast: forecast("2026-12"), count: 4, trades: []};
  const yearCard = render(OutlookCandidate, {item, number: 1, data, months: 12, retry: noop});
  assert.equal(yearCard.includes(ONE_YEAR_FORECAST_CAUTION), false);
  const html = render(Comparison, comparisonProps([item, home("나단지", 84)], {months: 12}));
  assert.equal(html.includes('class="forecast-caution"'), false);
  assert.equal(html.includes(ONE_YEAR_FORECAST_CAUTION), false);
  const source = readFileSync(import.meta.dirname + "/Comparison.jsx", "utf8");
  for (const kept of [
    "현재 조회한 자료의 단순 비교예요. 면적·거래 시점 차이가 있어 저평가나 매수 추천을 의미하지 않아요.",
    "서울 모델의 공통 과거 검증 자료이며, 이 단지의 정확도나 예상가격 범위를 뜻하지 않아요.",
    "과거 검증 성능이 미래 결과를 보장하지는 않아요. 금리·정책·거래량 변화와 실제 집 상태도 함께 확인하세요.",
    "면적과 거래 시점이 다를 수 있어요. 예상 차액은 예측 기준 가격 대비 변화이며 거래 비용은 포함하지 않습니다."
  ]) assert.ok(source.includes(kept), kept);
  assert.equal(ONE_YEAR_FORECAST_CAUTION,
    "1년 예측은 시장 방향이 바뀐 최근(2021~2025) 검증에서 단순 추세 예측보다 오차가 컸습니다. 방향을 가늠하는 참고로만 보세요.");
});

test("the evidence, different-only filter, save form and four-candidate limit keep their touch points", () => {
  const items = [home("가단지", 84), home("나단지", 84), home("다단지", 84), home("라단지", 84)];
  const html = render(Comparison, comparisonProps(items));
  assert.match(html, /class="outlook-evidence" aria-label="가격 전망의 검증 근거"/);
  assert.ok(html.includes("전망과 함께 확인할 근거"));
  assert.match(html, /<summary>검증 내용과 해석 보기<\/summary>/);
  assert.match(html, /<label class="compare-differences"><input type="checkbox"\/> 차이가 있는 항목만 보기<\/label>/);
  assert.ok(html.includes('<form class="comparison-save">'));
  assert.match(html, /<input[^>]*maxLength="80"[^>]*\/>/);
  assert.match(html, /<input[^>]*required=""[^>]*\/>/);
  assert.match(html, /<input[^>]*value="관심 후보 비교"[^>]*\/>/);
  assert.ok(html.includes('<button class="primary-button">비교 목록 저장</button>'));
  assert.ok(html.includes("로그인하면 이 후보들을 다음에도 다시 비교할 수 있어요."));
  assert.equal(count(html, /class="outlook-candidate"/g), 4);
  const one = render(Comparison, comparisonProps([home("가단지", 84)]));
  assert.match(one, /<button class="primary-button" disabled="">비교 목록 저장<\/button>/);
  const legacyLimit = render(Comparison, comparisonProps(items, {signedIn: true, saveLimit: 2}));
  assert.match(legacyLimit, /<button class="primary-button" disabled="">비교 목록 저장<\/button>/);
  assert.ok(legacyLimit.includes("현재 저장은 2개 단지까지 지원해요. 화면에서는 최대 4개를 비교할 수 있어요."));
  const saving = render(Comparison, comparisonProps(items, {busy: true, error: "저장에 실패했어요"}));
  assert.match(saving, /<button class="primary-button" disabled="">비교 목록 저장<\/button>/);
  assert.ok(saving.includes('<p role="alert">저장에 실패했어요</p>'));
});

// ---- 한눈에: radar, price positions and price distribution ----
const today = new Date("2026-12-20T00:00:00Z");
const tradeRow = (contract_date, price_manwon = 100000, extra = {}) => ({contract_date, price_manwon, is_cancelled: false, ...extra});
const richFacilities = {households: 1000, parking: 1, station: ["가역", "2호선", 320],
  schools: [["가초", "초등학교", 242], ["나중", "중학교", 900]]};
const richColumn = (name, extra = {}, trades = [tradeRow("2026-06-01"), tradeRow("2026-03-01", 98000), tradeRow("2025-10-01", 95000)]) =>
  ({item: home(name, 84, {facilities: richFacilities, ...extra}),
    data: {latest: {...latest, price_manwon: trades[0]?.price_manwon}, forecast: forecast("2026-12"), count: trades.length, trades, detail: {}}});
const svgNumbers = (html, box) => {
  const found = [];
  for (const [, tag, body] of html.matchAll(/<(circle|path|line|polygon|rect|text)\b([^>]*)>/g)) {
    for (const [, name, value] of body.matchAll(/\b(cx|cy|x1|x2|y1|y2|x|y|r)="([^"]+)"/g)) found.push([tag, name, value]);
    for (const [, value] of body.matchAll(/\b(?:d|points)="([^"]+)"/g))
      for (const n of value.match(/-?[\d.]+(?:e[+-]?\d+)?/gi)) found.push([tag, "path", n]);
  }
  for (const [tag, name, value] of found) {
    const n = Number(value);
    assert.ok(Number.isFinite(n), tag + " " + name + "=" + value);
    const horizontal = ["cx", "x1", "x2", "x"].includes(name);
    assert.ok(n >= 0 && n <= (horizontal ? box[0] : box[1]) + 1e-9 || name === "r" || name === "path", tag + " " + name + "=" + value);
  }
  return found.length;
};

test("the radar draws one shape per complex with a fixed scale and shows the original values, not scores", () => {
  const columns = [richColumn("가단지"), richColumn("나단지", {built: 2020})];
  const rows = columnRadar(columns[0], today);
  assert.deepEqual(rows.map(row => row.label), ["신축", "지하철", "초등학교", "중학교", "거래량"]);
  const before = columnRadar(columns[0], today).map(row => row.score);
  const after = columnRadar(richColumn("가단지"), today).map(row => row.score);
  assert.deepEqual(before, after); // another complex in the comparison never moves a score
  const html = render(RadarChart, {columns, today});
  assert.equal(count(html, /class="radar-shape"/g), 2);
  assert.ok(svgNumbers(html.slice(0, html.indexOf("</svg>") + 6), [320, 240]) > 30);
  for (const text of ["2008년", "역 320m", "학교 242m", "학교 900m", "거래 2건", "2020년"]) assert.ok(html.includes(text), text);
  assert.doesNotMatch(html, /NaN|Infinity|undefined/);
  assert.match(html, /정해진 기준으로 0~10 환산 · 가격 전망이나 매수 판단이 아님/);
  assert.match(html, /<summary>기준 보기<\/summary>/);
  assert.doesNotMatch(html, /총점|종합|순위|추천|1위|\d점수/);
  assert.equal(count(html, /stroke-dasharray="7 4"/g) >= 1, true); // the second complex has its own line pattern
});

test("a missing axis is dropped from the shape with 자료 없음, and under three values no shape is drawn", () => {
  const sparse = {item: home("가단지", 84, {facilities: {station: ["역", "2호선", 100]}, built: 2020}),
    data: {latest, forecast: forecast("2026-12"), count: 0, trades: [], detail: {}}};
  const columns = [richColumn("나단지"), sparse];
  const html = render(RadarChart, {columns, today});
  assert.equal(count(html, /class="radar-shape"/g), 2); // built + station + 0 trades = three scored axes
  const none = {item: home("다단지", 84, {built: 0, facilities: {}}),
    data: {latest, forecast: null, count: 0, trades: null, detail: {}}};
  const twoColumns = render(RadarChart, {columns: [richColumn("나단지"), {...none, data: {...none.data, trades: undefined}}], today});
  assert.equal(count(twoColumns, /class="radar-shape"/g), 1);
  assert.ok(twoColumns.includes("자료 없음"));
  assert.match(twoColumns, /다단지: 값이 3개보다 적어 도형을 그리지 않았어요\./);
  assert.doesNotMatch(twoColumns, /NaN/);
  const loading = render(RadarChart, {columns: [richColumn("나단지"), {item: home("라단지", 84), data: null}], today});
  assert.ok(loading.includes("조회 중"));
  assert.equal(count(loading, /class="radar-shape"/g), 1);
});

test("the legend and the focus control dim every other complex", () => {
  const columns = [richColumn("가단지"), richColumn("나단지")];
  const html = render(RadarChart, {columns, today, focus: 1});
  assert.match(html, /<g class="radar-shape" opacity="0.2">/);
  assert.match(html, /<g class="radar-shape" opacity="1">/);
  assert.match(html, /aria-pressed="true"/);
  assert.equal(count(html, /class="series-number"/g) >= 4, true);
});

test("price positions share one axis, mark the three prices and say so when there is no forecast", () => {
  const withForecast = richColumn("가단지");
  const noForecast = {...richColumn("나단지"), data: {...richColumn("나단지").data, forecast: null}};
  assert.deepEqual(positionValues(withForecast, 6), {latest: 100000, base: 100000, predicted: 106000, change: 6});
  assert.equal(positionValues({item: withForecast.item, data: null}, 6), null);
  const html = render(PricePositions, {columns: [withForecast, noForecast], months: 6});
  assert.ok(svgNumbers(html, [360, 30]) > 10);
  assert.match(html, /6\.00%|\+6\.00%/);
  assert.match(html, /이 기간의 예측 없음/);
  assert.equal(count(html, /<svg viewBox="0 0 360 30"/g), 2);
  assert.match(html, /최근 실거래 10억/);
  assert.match(html, /6개월 후 예측가/);
  assert.doesNotMatch(html, /NaN|Infinity/);
  const empty = render(PricePositions, {columns: [{item: home("다단지", 84), data: {latest: null, forecast: null, trades: [], count: 0}}], months: 6});
  assert.match(empty, /거래·예측 자료 없음/);
  const loading = render(PricePositions, {columns: [{item: home("다단지", 84), data: null}], months: 6});
  assert.match(loading, /조회 중/);
});

test("the price distribution uses the same bins, marks the busiest bin and warns below five trades", () => {
  const busy = richColumn("가단지", {}, [tradeRow("2026-06-01", 100000), tradeRow("2026-05-01", 100500), tradeRow("2026-04-01", 101000),
    tradeRow("2026-03-01", 112000), tradeRow("2025-10-01", 113000), tradeRow("2023-01-01", 90000), tradeRow("2026-02-01", 99000, {is_cancelled: true})]);
  const few = richColumn("나단지", {}, [tradeRow("2026-06-01", 105000), tradeRow("2025-10-01", 116000)]);
  const html = render(PriceDistribution, {columns: [busy, few], today});
  assert.ok(html.includes("실거래 가격대 분포"));
  assert.match(html, /거래 5건/); assert.match(html, /거래 2건/);
  assert.equal(count(html, /거래가 적어 분포를 읽기 어려움/g), 1);
  assert.equal(count(html, /<b class="dist-peak">최다<\/b>/g), 3); // 1 in the first, a tie of two in the second
  const bins = html.match(/class="dist-bin">[^<]+/g).map(text => text.replace('class="dist-bin">', ''));
  assert.equal(bins.length % 2, 0);
  assert.deepEqual(bins.slice(0, bins.length / 2), bins.slice(bins.length / 2));
  assert.ok(bins.length / 2 <= 8);
  assert.equal(binLabel({from: 100000, to: 105000}), "10~10.5억");
  assert.equal(binLabel({from: 105000, to: 110000}), "10.5~11억");
  assert.doesNotMatch(html, /호가|매물|NaN/);
  assert.match(render(PriceDistribution, {columns: [{item: home("다단지", 84), data: null}], today}), /조회 중/);
  assert.match(render(PriceDistribution, {columns: [richColumn("다단지", {}, [])], today}), /최근 3년 실거래가 있는 단지가 없어요/);
});
