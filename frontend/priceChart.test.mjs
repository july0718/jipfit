import { readFileSync } from "node:fs";
import { test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
const months = [3, 6, 12, 24, 36, 48, 60];
const data = {
  as_of: "2024-12", reference_price_manwon: 10000,
  forecasts: months.map(months => ({months, price_manwon: 10000 + months, return_percent: months / 100})),
  explanation: {school_reference: {count: 24},
    horizons: months.map(months => ({months, factors: [], sentences: [String(months)]}))}
};

const range = {months: 24, as_of: data.as_of, low_price_manwon: 123000, high_price_manwon: 174000,
  low_return_percent: -10, high_return_percent: 20, coverage_pct: 63.8, validation_n: 1500};

const {outputFiles} = buildSync({
  entryPoints: ["PriceCharts"].map(name => import.meta.dirname + "/" + name + ".jsx"),
  bundle: true, write: false, outdir: "out", platform: "node", external: ["react"]
});
const [{ForecastTimeline, spreadLabels, timelineMonthForKey, ComparisonChart}] = outputFiles.map(file => {
  const component = {exports: {}};
  new Function("module", "require", file.text)(component, createRequire(import.meta.url));
  return component.exports;
});
const render = (view, props) => renderToStaticMarkup(React.createElement(view, props));
const count = (html, pattern) => (html.match(pattern) || []).length;

test("24-month chart joins the one-year forecast to the interval even below 70% coverage", () => {
  const forecast = {...data, range_24: range, model_version: "W2"};
  const chart = render(ForecastTimeline, {rows: [], forecast, months: 24});
  assert.equal(count(chart, /class="forecast-dot"/g), 3);
  assert.equal(count(chart, /class="range-funnel"/g), 1);
  assert.match(chart, /2026-12/);
  assert.match(chart, /상단 17\.4억/);
  assert.match(chart, /하단 12\.3억/);
  assert.match(chart, /중간 달의 범위를 계산한 값은 아닙니다/);
  assert.doesNotMatch(chart, /<rect |80%|14\.85|내 보증금|하락 가정/);
  const short = render(ForecastTimeline, {rows: [], forecast, months: 12});
  assert.match(short, /forecast-dot/);
  assert.doesNotMatch(short, /<rect |24개월|range-funnel|chart-legend|labelled-chart/);
});

test("the funnel starts at the one-year point or its valid interval", () => {
  const start = fields => {
    const forecast = {...data, range_24: range, forecasts: data.forecasts.map(f => f.months === 12 ? {...f, ...fields} : f)};
    const html = render(ForecastTimeline, {rows: [], forecast, months: 24});
    const points = html.match(/class="range-funnel" points="([^"]+)"/)[1].split(" ").map(p => p.split(",").map(Number));
    assert.equal(points.length, 4);
    assert.equal(points[0][0], points[3][0]);
    assert.ok(points[1][0] > points[0][0] && points[1][1] < points[2][1]);
    return points[3][1] - points[0][1];
  };
  assert.equal(start({}), 0);
  assert.ok(start({low_price_manwon: 9000, high_price_manwon: 12000}) > 0);
  assert.equal(start({low_price_manwon: 12000, high_price_manwon: 9000}), 0);
});

test("without a one-year forecast the standalone bar remains", () => {
  const forecast = {...data, range_24: range, forecasts: data.forecasts.filter(f => f.months !== 12)};
  const html = render(ForecastTimeline, {rows: [], forecast, months: 24});
  assert.equal(count(html, /<rect /g), 1);
  assert.match(html, /파란 막대는 24개월 후/);
  assert.doesNotMatch(html, /range-funnel|이어 그린|forecast-caution/);
});

test("the deposit overlay starts at zero and survives a missing forecast or range", () => {
  const props = {rows: [], months: 24, saleBase: 100000, dropPrice: 80000, deposit: 80000, startMonth: "2026-12"};
  for (const forecast of [null, undefined]) {
    const html = render(ForecastTimeline, {...props, forecast});
    assert.match(html, />0\.00<\/text>/);
    assert.match(html, />2028-12<\/text>/);
    assert.match(html, /보증금 8억/);
    assert.match(html, /가정 8억/);
    assert.match(html, /내가 정한 하락 가정<\/li>/);
    assert.doesNotMatch(html, /range-funnel|24개월 참고 범위|forecast-dot/);
  }
  const noRange = render(ForecastTimeline, {...props, forecast: data});
  assert.equal(count(noRange, /class="forecast-dot"/g), 3);
  assert.doesNotMatch(noRange, /range-funnel|<rect |NaN/);
  const invalid = render(ForecastTimeline, {...props, deposit: null, forecast: {...data, range_24: range}});
  assert.match(invalid, /range-funnel/);
  assert.doesNotMatch(invalid, /보증금 |내 보증금<\/li>|NaN/);
});

test("end labels keep their order and never overlap", () => {
  for (const ats of [[50, 50, 50, 50], [20, 21, 150, 152], [152, 152], [100, 30, 31, 99]]) {
    const placed = spreadLabels(ats.map(at => ({at})), 16, 20, 152);
    assert.deepEqual(placed.map(l => l.at), [...ats].sort((a, b) => a - b));
    placed.forEach((l, i) => {
      assert.ok(l.y >= 20 && l.y <= 152);
      if (i) assert.ok(l.y - placed[i - 1].y >= 16);
    });
  }
  assert.equal(spreadLabels([{at: 60}], 16, 20, 152)[0].y, 60);
});

const trade = (contract_date, price_manwon, extra = {}) => ({contract_date, price_manwon, ...extra});
const toggleLabels = html => [...html.matchAll(/<label class="chart-toggle"><input[^>]*\/>([^<]+)<\/label>/g)].map(match => match[1]);

test("the timeline summary starts at the selected forecast point and shows no median for a future month", () => {
  const rows = [trade("2024-10-10", 10000), trade("2024-11-10", 11000), trade("2024-11-20", 12000),
    trade("2025-01-10", 13000)];
  const html = render(ForecastTimeline, {rows, forecast: data, months: 6});
  assert.match(html, /class="chart-summary" aria-live="polite"/);
  assert.match(html, /<strong>2025-06<\/strong>/);
  const summary = html.split('<div class="chart-toggles"')[0];
  assert.doesNotMatch(summary, /월 중앙값|거래 없음/);
  assert.match(summary, /6개월 예측/);
  assert.match(html, /기준가 대비/);
  assert.doesNotMatch(html, />0원</);
});

test("a missing selected forecast falls back to the last traded month, and forecasts are optional", () => {
  const rows = [trade("2024-10-10", 10000), trade("2025-01-10", 13000)];
  const noSix = {...data, forecasts: data.forecasts.filter(f => f.months !== 6)};
  const fallback = render(ForecastTimeline, {rows, forecast: noSix, months: 7});
  const summary = fallback.split('<div class="chart-toggles"')[0];
  assert.match(summary, /<strong>2025-01<\/strong>/);
  assert.match(summary, /거래 1건/);
  assert.doesNotMatch(summary, /개월 예측/);
  const historyOnly = render(ForecastTimeline, {rows, forecast: null, months: 6});
  assert.match(historyOnly, /<strong>2025-01<\/strong>/);
  assert.match(historyOnly, /class="chart-basis">실거래: 국토교통부 실거래가 월 중앙값<\/p>/);
  assert.doesNotMatch(historyOnly, /예측 기준|forecast-dot|forecast-end-label/);
});

test("only available series get checkboxes, and the 24-month range toggle is limited to that chart", () => {
  const rows = [trade("2024-10-10", 10000), trade("2024-11-10", 11000)];
  const full = {...data, range_24: range};
  assert.deepEqual(toggleLabels(render(ForecastTimeline, {rows, forecast: data, months: 6})), ["실거래", "예측"]);
  assert.deepEqual(toggleLabels(render(ForecastTimeline, {rows: [], forecast: data, months: 6})), ["예측"]);
  assert.deepEqual(toggleLabels(render(ForecastTimeline, {rows, forecast: null, months: 6})), ["실거래"]);
  assert.deepEqual(toggleLabels(render(ForecastTimeline, {rows, forecast: full, months: 24})),
    ["실거래", "예측", "24개월 참고 범위"]);
  assert.deepEqual(toggleLabels(render(ForecastTimeline, {rows: [], forecast: full, months: 24})),
    ["예측", "24개월 참고 범위"]);
  const once = render(ForecastTimeline, {rows, forecast: full, months: 12});
  assert.doesNotMatch(once, /<label class="chart-toggle"><input[^>]*\/>24개월 참고 범위<\/label>/);
  assert.doesNotMatch(once, /range-funnel|fill="#a6c8dc"/);
});

test("trade volume uses the shared month axis and states its maximum without inventing a zero for gaps", () => {
  const rows = [trade("2024-01-05", 100000), trade("2024-02-05", 110000), trade("2024-02-20", 120000),
    trade("2024-04-05", 100000)];
  const html = render(ForecastTimeline, {rows, forecast: null, months: 6});
  assert.match(html, /class="volume-bars"/);
  assert.match(html, />거래량\(건\)<\/text>/);
  assert.match(html, />최댓값 2건<\/text>/);
  assert.equal(count(html, /<rect class="volume-bar/g), 3);
  assert.match(html, /2024-02&quot;[^>]*거래&quot;,&quot;2건&quot;/);
  assert.match(html, /viewBox="0 0 460 245"/);
  const empty = render(ForecastTimeline, {rows: [], forecast: data, months: 6});
  assert.doesNotMatch(empty, /volume-bars|volume-bar|거래량\(건\)/);
});

test("monthly-median extremes, the forecast label and the historical gap rule are written explicitly", () => {
  const rows = [trade("2024-01-10", 100000), trade("2024-05-10", 120000), trade("2024-06-10", 110000)];
  const historyOnly = render(ForecastTimeline, {rows, forecast: null, months: 6});
  assert.match(historyOnly, />월 중앙값 최고 12억<\/text>/);
  assert.match(historyOnly, />월 중앙값 최저 10억<\/text>/);
  assert.equal(count(historyOnly, /stroke="#5B6673" stroke-width="1.6"/g), 1);
  const withForecast = render(ForecastTimeline, {rows, forecast: data, months: 6});
  assert.match(withForecast, /class="forecast-end-label draw-label"[^>]*>예측<\/text>/);
  assert.match(withForecast, /stroke="#047857" stroke-width="2.2" stroke-dasharray="5 4"/);
  assert.match(withForecast, /class="chart-basis">실거래: 국토교통부 실거래가 월 중앙값 · 예측 기준 2024-12<\/p>/);
});

test("the chart is one focus target and keyboard month movement clamps at both ends", () => {
  const rows = [trade("2024-01-10", 100000)];
  const html = render(ForecastTimeline, {rows, forecast: data, months: 6});
  assert.match(html, /<svg class="timeline-chart"[^>]*role="img" tabindex="0"/);
  assert.match(html, /좌우 화살표로 달을 이동하고 Home과 End로 처음과 끝을 선택합니다/);
  const times = [1, 2, 3];
  assert.equal(timelineMonthForKey(times, 2, "ArrowLeft"), 1);
  assert.equal(timelineMonthForKey(times, 2, "ArrowRight"), 3);
  assert.equal(timelineMonthForKey(times, 3, "ArrowRight"), 3);
  assert.equal(timelineMonthForKey(times, 1, "ArrowLeft"), 1);
  assert.equal(timelineMonthForKey(times, 2, "Home"), 1);
  assert.equal(timelineMonthForKey(times, 2, "End"), 3);
  assert.equal(timelineMonthForKey(times, 2, "Enter"), null);
  assert.equal(timelineMonthForKey([], 1, "ArrowRight"), null);
});

const compareColumn = (name, base, trades, forecasts, asOf = "2024-03") => ({
  item: {name, representative_area: 84, pyeong_min: 33, pyeong_max: 33},
  data: {trades, forecast: {as_of: asOf, reference_price_manwon: forecasts[0].price_manwon,
    forecasts: forecasts.map(f => ({return_percent: 0, ...f}))}}
});
const compareColumns = () => [
  compareColumn("가단지", 100000, [trade("2024-01-10", 100000), trade("2024-02-10", 110000), trade("2024-03-10", 120000)],
    [{months: 3, price_manwon: 126000}, {months: 6, price_manwon: 132000}]),
  compareColumn("나단지", 200000, [trade("2024-01-10", 200000), trade("2024-02-10", 180000), trade("2024-03-10", 190000)],
    [{months: 3, price_manwon: 190000}, {months: 6, price_manwon: 210000}])
];

test("the comparison chart can index every series to the first common traded month", () => {
  const price = render(ComparisonChart, {columns: compareColumns()});
  assert.match(price, />가격\(억\)<\/button>/);
  assert.match(price, />공통 시작월=100<\/button>/);
  assert.doesNotMatch(price, /<button[^>]*disabled=""[^>]*>공통 시작월=100/);
  assert.equal(count(price, /class="comparison-legend-number"/g), 2);
  assert.equal(count(price, /class="comparison-end-number draw-label"/g), 2);
  assert.match(price, /<rect x="[^"]+" y="[^"]+" width="[^"]+" height="[^"]+" rx="[^"]+" fill="#994b19"/);
  const indexed = render(ComparisonChart, {columns: compareColumns(), initialMode: "index"});
  assert.match(indexed, /aria-pressed="true">공통 시작월=100<\/button>/);
  assert.match(indexed, /공통 시작월 2024-01=100/);
  assert.match(indexed, /공통 시작월=2024-01을 100으로 환산/);
  assert.match(indexed, /가단지 33평&quot;[^>]*2024-03 월 중앙값&quot;,&quot;12억 원&quot;[^>]*&quot;120\.0&quot;/);
  assert.match(indexed, /나단지 33평&quot;[^>]*2024-03 월 중앙값&quot;,&quot;19억 원&quot;[^>]*&quot;95\.0&quot;/);
  assert.doesNotMatch(indexed, /NaN/);
});

test("without a common traded month the comparison toggle is disabled with a factual reason", () => {
  const columns = compareColumns();
  columns[1] = compareColumn("나단지", 200000, [trade("2024-07-10", 200000)], [{months: 3, price_manwon: 210000}], "2024-07");
  const html = render(ComparisonChart, {columns});
  assert.match(html, /<button[^>]*disabled=""[^>]*>공통 시작월=100<\/button>/);
  assert.match(html, /id="comparison-base-reason"[^>]*role="status">모든 단지에 거래가 있는 공통 달이 없어/);
  assert.doesNotMatch(html, /aria-pressed="true">공통 시작월=100/);
  assert.doesNotMatch(html, /NaN/);
});

const pathPoints = html => [...html.matchAll(/<path[^>]* d="([^"]+)"/g)].flatMap(([, d]) =>
  [...d.matchAll(/[MLC]\s*(-?[\d.eE+-]+)[\s,]+(-?[\d.eE+-]+)/g)].map(m => [Number(m[1]), Number(m[2]), d]));

test("a four-complex comparison keeps every path coordinate inside the chart in both modes", () => {
  const columns = [...compareColumns(),
    compareColumn("다단지", 150000, [trade("2024-01-10", 150000), trade("2024-02-10", 155000), trade("2024-03-10", 160000)],
      [{months: 3, price_manwon: 165000}, {months: 6, price_manwon: 170000}]),
    compareColumn("라단지", 90000, [trade("2024-01-10", 90000), trade("2024-02-10", 92000), trade("2024-03-10", 95000)],
      [{months: 3, price_manwon: 97000}, {months: 6, price_manwon: 99000}])];
  for (const initialMode of ["price", "index"]) {
    const html = render(ComparisonChart, {columns, initialMode});
    const points = pathPoints(html);
    assert.ok(points.length > 20, initialMode + " draws paths");
    for (const [x, y, d] of points) {
      assert.ok(Number.isFinite(x) && Number.isFinite(y), initialMode + " finite: " + d);
      assert.ok(x >= 0 && x <= 594, initialMode + " x in 0..594: " + d);
      assert.ok(y >= 0 && y <= 180, initialMode + " y in 0..180: " + d);
    }
    assert.equal(count(html, /class="comparison-end-number draw-label"/g), 4);
    assert.doesNotMatch(html, /NaN|Infinity/);
  }
});

test("a traded month keeps its median when no forecast month is selected", () => {
  const rows = [trade("2024-09-10", 10000), trade("2024-11-10", 11000)];
  const plain = render(ForecastTimeline, {rows, forecast: null, months: 6});
  assert.match(plain.split('<div class="chart-toggles"')[0], /월 중앙값<\/dt><dd>/);
  assert.doesNotMatch(plain.split('<div class="chart-toggles"')[0], /거래 없음/);
});

test("the comparison chart draws the one-year caution itself unless the screen draws it once for the page", () => {
  const columns = [compareColumn("가단지", 100000, [trade("2024-01-10", 100000), trade("2024-02-10", 101000)],
    [{months: 6, price_manwon: 105000}, {months: 12, price_manwon: 108000}])];
  const own = render(ComparisonChart, {columns});
  const hidden = render(ComparisonChart, {columns, hideCaution: true});
  assert.equal(count(own, /class="forecast-caution"/g), 1);
  assert.equal(count(hidden, /class="forecast-caution"/g), 0);
  assert.equal(count(hidden, /class="comparison-end-number draw-label"/g), 1);
});

test("the chart draws trades, forecast and labels in turn, and stands still with reduced motion", () => {
  const css = readFileSync(import.meta.dirname + "/style.css", "utf8");
  assert.match(css, /\.draw-history \{ animation:chart-draw 1s ease-out backwards; \}/);
  assert.match(css, /\.draw-forecast \{ animation:chart-draw \.6s ease-out \.95s backwards; \}/);
  assert.match(css, /prefers-reduced-motion:reduce\) \{ :is\(\.draw-history,\.draw-forecast,\.draw-label,\.volume-bars rect\) \{ animation:none; \}/);
});

test("a month with trades and a forecast says both, and a one-year point keeps its caution", () => {
  const html = render(ForecastTimeline, {rows: [trade("2026-12-05", 100000), trade("2027-06-05", 110000)], forecast: data, months: 12});
  const cards = [...html.matchAll(/class="chart-hit" data-hint="([^"]+)"/g)].map(m => JSON.parse(m[1].replaceAll("&quot;", '"')));
  assert.ok(cards.length >= 3);
  assert.ok(cards.some(card => card.rows.some(([label]) => label === "월 중앙값")));
  assert.ok(cards.filter(card => /12개월/.test(card.title)).every(card => card.note));
});
