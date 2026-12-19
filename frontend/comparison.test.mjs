import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { build } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MEDIUM_CONFIDENCE_BADGE, ONE_YEAR_FORECAST_CAUTION } from "./display.mjs";

// These tests cover the comparison screen around the chart, so the chart is replaced by a small stand-in
// that records the columns passed to its one call site (the chart itself has its own tests). Nothing else is mocked; the screen still mounts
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
        'export const colors = ["#047857", "#994b19", "#5952a4", "#9c3457"];',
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
const {default: Comparison, CompareToolbar, CompareCard, ComparePanel, ConditionsTab, comparisonBasisLabel,
  comparisonSummaryText, areasDifferBeyond} = screen.exports;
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
// The screen hands each column its loaded result, which carries the item it was read for.
const loaded = (item, forecastValue) => ({item, data: {item, latest, forecast: forecastValue, count: 4, trades: []}});
const comparisonProps = (items, extra = {}) => ({items, months: 6, setMonths: noop, remove: noop, close: noop,
  save: async () => true, busy: false, error: null, signedIn: false, saveLimit: 4, ...extra});

test("the basis line names the period, one forecast basis, selected areas and the single-trade basis", () => {
  const columns = [loaded(home("가단지", 84), forecast("2026-12")), loaded(home("나단지", 84), forecast("2026-12"))];
  const html = render(CompareToolbar, {columns, months: 6});
  assert.match(html, /^<div class="compare-toolbar">/);
  assert.match(html, /<p class="compare-summary">예측 기간 6개월 · 예측 기준 2026-12 · 단지별 선택 면적 · 최근 실거래는 한 건 기준<\/p>/);
  assert.doesNotMatch(html, /<select|면적이 다른 단지를 비교하고 있습니다/);
  assert.equal(comparisonSummaryText(columns, 12),
    "예측 기간 1년 · 예측 기준 2026-12 · 단지별 선택 면적 · 최근 실거래는 한 건 기준");
});

test("forecast basis months are shared only when every complex has the same month", () => {
  const same = [loaded(home("가단지", 84), forecast("2026-12")), loaded(home("나단지", 84), forecast("2026-12")),
    loaded(home("다단지", 84), forecast("2026-12"))];
  assert.equal(comparisonBasisLabel(same), "예측 기준 2026-12");
  const different = [loaded(home("가단지", 84), forecast("2026-12")), loaded(home("나단지", 84), forecast("2027-01"))];
  const differing = render(CompareToolbar, {columns: different, months: 6});
  assert.match(differing, /예측 기간 6개월 · 단지별 기준월 다름 · 단지별 선택 면적 · 최근 실거래는 한 건 기준/);
  assert.doesNotMatch(differing, /예측 기준 20/);
  assert.equal(comparisonBasisLabel(different), "단지별 기준월 다름");
  // A month that is still loading, failed, or has no forecast is unknown, never guessed as common.
  for (const data of [null, {error: "불러오지 못했어요"}, {...different[0].data, forecast: null}]) {
    const partial = [different[0], {item: different[1].item, data}];
    assert.equal(comparisonBasisLabel(partial), null);
    const html = render(CompareToolbar, {columns: partial, months: 6});
    assert.doesNotMatch(html, /예측 기준|기준월 다름/);
    assert.match(html, /예측 기간 6개월 · 단지별 선택 면적 · 최근 실거래는 한 건 기준/);
  }
});

test("one fixed row holds the count, the period buttons, save and close; cards and the basis line sit under it", () => {
  const items = [home("가단지", 84), home("나단지", 84)];
  for (const [requested, label] of [[6, "6개월"], [12, "1년"], [3, "3개월"], [24, "6개월"]]) {
    const html = render(Comparison, comparisonProps(items, {months: requested}));
    assert.match(html, /^<dialog class="compare-dialog"/);
    const top = html.slice(html.indexOf('<div class="compare-top">'), html.indexOf('<div class="compare-body">'));
    assert.match(top, /<h2 id="compare-title"><span class="compare-title-long">단지 <\/span>비교 <span>2\/4<\/span><\/h2>/);
    assert.match(top, new RegExp(`<button type="button" aria-pressed="true">${label}</button>`));
    assert.equal(count(top, /aria-pressed="true"/g), 1);
    assert.match(top, /class="compare-save-open">저장<\/button>/);
    assert.match(top, /aria-label="비교 화면 닫기">×<\/button>/);
    assert.ok(top.indexOf("compare-bar") < top.indexOf("compare-cards"));
    assert.equal(count(top, /<article class="compare-card/g), 2);
    assert.equal(top.includes("compare-toolbar"), false); // the basis line scrolls with the body so the fixed part stays low
    const body = html.slice(html.indexOf('<div class="compare-body">'));
    assert.match(body, new RegExp(`^<div class="compare-body"><div class="compare-toolbar"><p class="compare-summary">예측 기간 ${label} · 단지별 선택 면적 · 최근 실거래는 한 건 기준`));
    assert.doesNotMatch(html, /<select|후보별 차이를 살펴보세요|후보 추가·변경|집핏 가격 전망 비교|지금과 .*후를 나란히|실거래 기반 단지 비교|후보별 차이 한눈에|세부 조건과 과거 추이/);
  }
  const buttons = render(Comparison, comparisonProps(items, {months: 6}));
  assert.equal(count(buttons.slice(0, buttons.indexOf('class="compare-save-open"')), /<button type="button" aria-pressed/g), 1); // only 6개월 is known without forecasts
  const empty = render(Comparison, comparisonProps([]));
  assert.match(empty, /단지 상세에서 평형을 고른 뒤 ‘비교 담기’를 누르세요\./);
  assert.match(empty, /비교 <span>0\/4<\/span>/);
  assert.doesNotMatch(empty, /compare-toolbar|compare-cards/);
});

test("the three tabs open on 한눈에 and each panel holds its own content", () => {
  const items = [home("가단지", 84), home("나단지", 84), home("다단지", 84), home("라단지", 84)];
  const html = render(Comparison, comparisonProps(items));
  assert.match(html, /role="tablist"/);
  const tabs = [...html.matchAll(/role="tab"[^>]*aria-selected="(true|false)"[^>]*>([^<]+)</g)].map(m => [m[2], m[1]]);
  assert.deepEqual(tabs, [["한눈에", "true"], ["가격", "false"], ["조건표", "false"]]);
  assert.match(html, /role="tabpanel" aria-labelledby="compare-tab-glance"/);
  assert.ok(html.includes("class=\"radar-block\"") && html.includes("price-positions"));
  assert.equal(html.includes("data-chart"), false);
  assert.equal(html.includes("price-distribution"), false);
  assert.equal(html.includes("compare-differences"), false);
  const glance = render(ComparePanel, {tab: "glance", columns: items.map(item => ({item, data: null})), months: 6});
  assert.ok(glance.includes("조회 중"));
  const columns = items.map(item => ({item, data: null}));
  const price = render(ComparePanel, {tab: "price", columns, months: 6});
  assert.equal(count(price, /<figure data-chart="comparison" data-columns="4"><\/figure>/g), 1);
  assert.ok(price.includes("실거래 가격대 분포"));
  assert.equal(price.indexOf("data-chart") < price.indexOf("price-distribution"), true);
  const table = render(ComparePanel, {tab: "table", columns, months: 6});
  assert.match(table, /<label class="compare-differences"><input type="checkbox"\/> 차이가 있는 항목만 보기<\/label>/);
  assert.equal(count(table, /class="series-number"/g), 4);
});

test("cards are numbered like the map, in the compared order, and carry the trade → forecast path", () => {
  const items = [home("가단지", 84), home("나단지", 84), home("다단지", 84), home("라단지", 84)];
  const html = render(Comparison, comparisonProps(items));
  assert.equal(count(html, /<article class="compare-card/g), 4);
  ["가단지", "나단지", "다단지", "라단지"].forEach((name, i) => {
    assert.ok(html.includes(`class="series-number" style="background:${["#047857", "#994b19", "#5952a4", "#9c3457"][i]}">${i + 1}</span> <span class="compare-card-name">${name}</span>`), "card " + name);
    assert.ok(html.includes(`aria-label="${name} 비교에서 빼기"`), "remove " + name);
  });
  const reversed = render(Comparison, comparisonProps([items[2], items[0]]));
  assert.match(reversed, />1<\/span> <span class="compare-card-name">다단지</);
  assert.match(reversed, />2<\/span> <span class="compare-card-name">가단지</);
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
  const body = over.slice(over.indexOf('class="compare-body"'));
  assert.ok(body.indexOf("면적이 다른 단지를 비교하고 있습니다") < body.indexOf('role="tablist"'));
  assert.match(body, /단지별 선택 면적/);
  assert.equal(body.indexOf("<details") > body.indexOf("면적이 다른 단지를 비교하고 있습니다"), true); // never folded away
});

test("a card reads recent trade, forecast price and the change from the forecast basis", () => {
  const item = home("가단지", 84.99);
  const data = {latest, forecast: forecast("2026-12"), count: 4, trades: []};
  const html = render(CompareCard, {item, number: 2, data, months: 6, retry: noop, remove: noop});
  assert.match(html, /^<article class="compare-card" style="--series:#994b19"/);
  assert.match(html, /<span class="compare-card-name">가단지<\/span>/);
  assert.match(html, /<p class="compare-card-area">33평<\/p>/);
  assert.match(html, /최근 실거래 <b>9\.8억<\/b>/);
  assert.match(html, /6개월 후 예측가 <b>10\.6억<\/b>/);
  assert.ok(html.indexOf("최근 실거래") < html.indexOf("6개월 후 예측가"));
  assert.match(html, /예측 기준가 대비 <strong class="[^"]*">\+6\.00%<\/strong>/);
  assert.doesNotMatch(html, /유효 거래|건수|ONE_YEAR/);
  assert.equal(html.includes(ONE_YEAR_FORECAST_CAUTION), false);
});

test("the medium-confidence badge stays small on the card and the empty, loading and error states read plainly", () => {
  const item = home("가단지", 84);
  const data = {latest, count: 3, trades: [],
    forecast: {...forecast("2026-12"), confidence_tier: "medium",
      forecasts: [{months: 3, price_manwon: 103000, return_percent: 3}]}};
  const medium = render(CompareCard, {item, number: 1, data, months: 3, retry: noop, remove: noop});
  assert.equal(MEDIUM_CONFIDENCE_BADGE, "최근 1년 거래 2건 · 3개월 예측만 제공");
  assert.ok(medium.includes(`<small class="compare-card-badge"> · ${MEDIUM_CONFIDENCE_BADGE}</small>`));
  assert.match(medium, /3개월 후 예측가 <b>10\.3억<\/b>/);
  assert.match(medium, /\+3\.00%/);
  const none = render(CompareCard, {item, number: 1, data: {...data, latest: null, forecast: null}, months: 6, retry: noop, remove: noop});
  assert.match(none, /최근 실거래 <b>거래 없음<\/b>/);
  assert.match(none, /6개월 후 예측가 <b>예측 없음<\/b>/);
  assert.match(none, /이 기간의 예측 없음/);
  assert.doesNotMatch(none, /기준가 대비|최근 1년 거래 2건/);
  assert.match(render(CompareCard, {item, number: 1, data: null, months: 6, retry: noop, remove: noop}), /불러오는 중이에요\./);
  assert.match(render(CompareCard, {item, number: 1, data: {error: "실패"}, months: 6, retry: noop, remove: noop}), /불러오지 못했어요\. <button/);
});

test("the one-year caution is shown once, outside the tabs, whichever tab is open", () => {
  const items = [home("가단지", 84), home("나단지", 84)];
  const once = html => count(html, /class="forecast-caution"/g);
  const year = render(Comparison, comparisonProps(items, {months: 12}));
  assert.equal(once(year), 1);
  assert.ok(year.includes(ONE_YEAR_FORECAST_CAUTION));
  assert.ok(year.indexOf("forecast-caution") < year.indexOf('role="tablist"'));
  assert.equal(once(render(Comparison, comparisonProps(items, {months: 6}))), 0);
  const columns = items.map(item => loaded(item, forecast("2026-12")));
  for (const tab of ["glance", "price", "table"]) {
    assert.equal(once(render(ComparePanel, {tab, columns, months: 12})), 0, tab + " panel adds no caution of its own");
  }
  const source = readFileSync(import.meta.dirname + "/PriceCharts.jsx", "utf8");
  assert.match(source, /export function ComparisonChart\(\{ columns, initialMode = "price", hideCaution = false \}\)/);
  assert.match(source, /\{!hideCaution && series\.some\(s => hasOneYearForecast\(s\.future\)\)/);
});

test("the disclaimers sit in one folded 근거·주의 and the average error stays on one visible line", () => {
  const items = [home("가단지", 84), home("나단지", 84)];
  const html = render(Comparison, comparisonProps(items, {months: 12}));
  const evidence = html.slice(html.indexOf('<section class="compare-evidence"'), html.indexOf("</section>", html.indexOf('<section class="compare-evidence"')));
  assert.match(evidence, /aria-label="가격 전망의 검증 근거"/);
  assert.equal(count(evidence, /<details/g), 1);
  assert.match(evidence, /<summary>근거·주의<\/summary>/);
  assert.ok(evidence.indexOf("공개 과거 검증 자료를 불러오고 있어요.") < evidence.indexOf("<details"));
  assert.equal(html.includes("<details open"), false);
  const source = readFileSync(import.meta.dirname + "/Comparison.jsx", "utf8");
  for (const kept of [
    "현재 조회한 자료의 단순 비교예요. 면적·거래 시점 차이가 있어 저평가나 매수 추천을 의미하지 않아요.",
    "서울 모델의 공통 과거 검증 자료이며, 이 단지의 정확도나 예상가격 범위를 뜻하지 않아요.",
    "과거 검증 성능이 미래 결과를 보장하지는 않아요. 금리·정책·거래량 변화와 실제 집 상태도 함께 확인하세요.",
    "면적과 거래 시점이 다를 수 있어요. 예상 차액은 예측 기준 가격 대비 변화이며 거래 비용은 포함하지 않습니다."
  ]) {
    assert.ok(source.includes(kept), kept);
    assert.ok(evidence.includes(kept), "inside the fold: " + kept);
  }
  assert.match(source, /`과거 평균오차 \$\{formatPp\(historicalError\)\}`/);
  assert.equal(ONE_YEAR_FORECAST_CAUTION,
    "1년 예측은 시장 방향이 바뀐 최근(2021~2025) 검증에서 단순 추세 예측보다 오차가 컸습니다. 방향을 가늠하는 참고로만 보세요.");
});

test("the save form lives in a small dialog and keeps its limits, login hint, error and done states", () => {
  const items = [home("가단지", 84), home("나단지", 84), home("다단지", 84), home("라단지", 84)];
  const html = render(Comparison, comparisonProps(items));
  const dialog = html.slice(html.indexOf('<dialog class="compare-save-dialog"'));
  assert.match(dialog, /aria-labelledby="compare-save-title"/);
  assert.ok(dialog.includes('<form class="comparison-save">'));
  assert.match(dialog, /<input[^>]*maxLength="80"[^>]*\/>/);
  assert.match(dialog, /<input[^>]*required=""[^>]*\/>/);
  assert.match(dialog, /<input[^>]*value="관심 후보 비교"[^>]*\/>/);
  assert.ok(dialog.includes('<button class="primary-button">비교 목록 저장</button>'));
  assert.ok(dialog.includes("로그인하면 이 후보들을 다음에도 다시 비교할 수 있어요."));
  assert.equal(html.indexOf('class="compare-body"') < html.indexOf('class="compare-save-dialog"'), true);
  assert.equal(count(html, /<article class="compare-card/g), 4);
  const one = render(Comparison, comparisonProps([home("가단지", 84)]));
  assert.match(one, /<button class="primary-button" disabled="">비교 목록 저장<\/button>/);
  const legacyLimit = render(Comparison, comparisonProps(items, {signedIn: true, saveLimit: 2}));
  assert.match(legacyLimit, /<button class="primary-button" disabled="">비교 목록 저장<\/button>/);
  assert.ok(legacyLimit.includes("현재 저장은 2개 단지까지 지원해요. 화면에서는 최대 4개를 비교할 수 있어요."));
  const signedIn = render(Comparison, comparisonProps(items, {signedIn: true}));
  assert.ok(signedIn.includes("저장한 목록은 내 집핏에서 다시 열 수 있어요."));
  const saving = render(Comparison, comparisonProps(items, {busy: true, error: "저장에 실패했어요"}));
  assert.match(saving, /<button class="primary-button" disabled="">비교 목록 저장<\/button>/);
  assert.ok(saving.includes('<p role="alert">저장에 실패했어요</p>'));
});

test("the best condition values are bold and underlined only when two or more differ, never in price rows", () => {
  const facilitiesOf = (households, station, school) => ({households, parking: households / 1000,
    station: ["역", "2호선", station], schools: [["초", "초등학교", school]]});
  const column = (name, built, facilities, price) => ({item: home(name, 84, {built, facilities}),
    data: {item: home(name, 84, {built, facilities}), latest: {...latest, price_manwon: price}, forecast: forecast("2026-12"), count: 4, trades: [], detail: {built}}});
  const columns = [column("가단지", 2008, facilitiesOf(1000, 300, 200), 98000), column("나단지", 2015, facilitiesOf(1000, 150, 200), 120000)];
  const html = render(ConditionsTab, {columns, months: 6, onlyDifferent: false});
  const rowOf = label => html.slice(html.indexOf(`<th scope="row">${label}</th>`)).split("</tr>")[0];
  assert.match(rowOf("준공연도"), /<td>2008년<\/td><td><span class="compare-best"[^>]*>2015년<\/span><\/td>/);
  assert.match(rowOf("가까운 지하철역"), /<td>역 · 2호선 · 300 m<\/td><td><span class="compare-best"[^>]*>역 · 2호선 · 150 m<\/span><\/td>/);
  assert.equal(count(rowOf("총세대수"), /compare-best/g), 0); // 1,000 and 1,000
  assert.equal(count(rowOf("가까운 초등학교"), /compare-best/g), 0);
  for (const label of ["최근 실거래", "예측 기준가", "6개월 후 예측가", "기준가 대비 변화율", "이 면적군 유효 거래"])
    assert.equal(count(rowOf(label), /compare-best/g), 0, label);
  const one = render(ConditionsTab, {columns: [columns[0]], months: 6, onlyDifferent: false});
  assert.equal(count(one, /compare-best/g), 0);
  const different = render(ConditionsTab, {columns, months: 6, onlyDifferent: true});
  assert.equal(different.includes('<th scope="row">총세대수</th>'), false);
  assert.ok(different.includes('<th scope="row">준공연도</th>'));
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

test("price positions share one axis in percent of the width, mark the three prices and say so when there is no forecast", () => {
  const withForecast = richColumn("가단지");
  const noForecast = {...richColumn("나단지"), data: {...richColumn("나단지").data, forecast: null}};
  assert.deepEqual(positionValues(withForecast, 6), {latest: 100000, base: 100000, predicted: 106000, change: 6});
  assert.equal(positionValues({item: withForecast.item, data: null}, 6), null);
  const html = render(PricePositions, {columns: [withForecast, noForecast], months: 6});
  // The drawing follows the column width (percent positions, no viewBox) so it is not capped to a part of it.
  assert.equal(html.includes("viewBox"), false);
  const positions = [...html.matchAll(/\b(?:cx|x1|x2|x)="([\d.]+)%"/g)].map(match => Number(match[1]));
  assert.ok(positions.length >= 8);
  assert.ok(positions.every(value => Number.isFinite(value) && value >= 0 && value <= 100), positions.join());
  assert.match(html, /\+6\.00%/);
  assert.match(html, /이 기간의 예측 없음/);
  assert.equal(count(html, /<svg height="30"/g), 2);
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
  assert.match(html, /<span class="dist-count none">–<\/span>/); // an empty bin is a dim dash, not 0건
  assert.doesNotMatch(html, />0건</);
  assert.doesNotMatch(html, /호가|매물|NaN/);
  assert.match(render(PriceDistribution, {columns: [{item: home("다단지", 84), data: null}], today}), /조회 중/);
  assert.match(render(PriceDistribution, {columns: [richColumn("다단지", {}, [])], today}), /최근 3년 실거래가 있는 단지가 없어요/);
});

test("the comparison drawings have the CSS they rely on and the positions fill the width", () => {
  const css = readFileSync(new URL("./style.css", import.meta.url), "utf8");
  assert.match(css, /\.radar-ring \{[^}]*stroke:/, "the pentagon grid is drawn only by this rule");
  for (const name of ["radar-axis-label", "position-change", "position-tick"])
    assert.match(css, new RegExp("\\." + name + "[^{]*\\{[^}]*fill:"), name);
  assert.match(css, /\.dist-count\.none \{/);
  assert.doesNotMatch(css.match(/\.position-row > svg \{[^}]*\}/)[0], /max-width/);
});
