import { test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { buildSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { adjacentForecastMonths, hasContinuousBand, publicComparisonProfile, sanitizeForecast } from "./publicForecast.mjs";
import { horizonExplanation, pickReturn } from "./display.mjs";
import { readHomes } from "./staticData.js";

const months = [3, 6, 12, 24, 36, 48, 60];
const data = {
  as_of: "2024-12", reference_price_manwon: 10000,
  forecasts: months.map(months => ({months, price_manwon: 10000 + months, return_percent: months / 100})),
  explanation: {school_reference: {count: 24},
    horizons: months.map(months => ({months, factors: [], sentences: [String(months)]}))}
};

const range = {months: 24, as_of: data.as_of, low_price_manwon: 123000, high_price_manwon: 174000,
  low_return_percent: -10, high_return_percent: 20, coverage_pct: 63.8, validation_n: 1500};

test("range_24 accepts only matching, complete intervals and strips point fields", () => {
  const clean = fields => sanitizeForecast({...data, range_24: {...range, ...fields}});
  const valid = clean({price_manwon: 145000, return_percent: 10, model_version: "private"});
  assert.deepEqual(valid.range_24, range);
  assert.deepEqual(sanitizeForecast(valid), valid);
  assert.deepEqual(valid.forecasts.map(f => f.months), [3, 6, 12]);
  for (const fields of [{months: 12}, {as_of: "2025-01"}, {low_price_manwon: 0},
    {high_price_manwon: 110000}, {low_return_percent: NaN}, {high_return_percent: -11},
    {coverage_pct: 101}, {coverage_pct: -1}, {validation_n: 0}, {validation_n: 1.5},
    ...Object.keys(range).map(key => ({[key]: null}))]) {
    assert.deepEqual(clean(fields), sanitizeForecast(data));
  }
});

const {outputFiles} = buildSync({
  entryPoints: ["ComplexDetail", "PriceCharts"].map(name => import.meta.dirname + "/" + name + ".jsx"),
  bundle: true, write: false, outdir: "out", platform: "node", external: ["react"]
});
const [{ForecastCard}, {ForecastTimeline, spreadLabels}] = outputFiles.map(file => {
  const component = {exports: {}};
  new Function("module", "require", file.text)(component, createRequire(import.meta.url));
  return component.exports;
});
const render = (view, props) => renderToStaticMarkup(React.createElement(view, props));
const count = (html, pattern) => (html.match(pattern) || []).length;

test("24-month sale card and chart join the one-year forecast to the interval even below 70% coverage", () => {
  const forecast = {...data, range_24: range, model_version: "W2"};
  const card = render(ForecastCard, {home: {}, data: forecast, months: 24});
  assert.match(card, /aria-pressed="true">24개월/);
  assert.match(card, /12\.3억 ~ 17\.4억/);
  assert.match(card, /-10\.0% ~ \+20\.0%/);
  assert.match(card, /참고용 · 실측 포함률 약 64%/);
  assert.match(card, /1,500건/);
  assert.doesNotMatch(card, /W2|80%|forecast-reasons|forecast-table|후 예상 가격/);
  const shortCard = render(ForecastCard, {home: {}, data: {...data, explanation: null}, months: 12});
  assert.doesNotMatch(shortCard, /24개월/);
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

test("the one-year caution appears exactly once across the 24-month card and chart", () => {
  const forecast = {...data, range_24: range};
  const html = render(ForecastCard, {home: {}, data: forecast, months: 24}) +
    render(ForecastTimeline, {rows: [], forecast, months: 24, hideCaution: false});
  assert.equal(count(html, /class="forecast-caution"/g), 1);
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

test("only served public forecasts and explanations survive a mixed cached response", () => {
  const result = sanitizeForecast(data);
  assert.deepEqual(result.forecasts, data.forecasts.slice(0, 3));
  assert.deepEqual(result.explanation.horizons, data.explanation.horizons.slice(0, 3));
  assert.equal(result.explanation.school_reference.count, 24);
  assert.equal(result.as_of, "2024-12");
  assert.equal(horizonExplanation(data.explanation, 24), null);
  assert.deepEqual(sanitizeForecast(result), result);
  assert.equal(sanitizeForecast({...data, forecasts: data.forecasts.slice(3)}), null);
  assert.equal(sanitizeForecast(undefined), undefined);
  assert.equal(sanitizeForecast(null), null);
  assert.equal(sanitizeForecast({...data, reference_price_manwon: Infinity}), null);
  assert.equal(sanitizeForecast({...data, forecasts: [null, {...data.forecasts[0], price_manwon: NaN}]}), null);
});

test("detail and comparison charts never bridge a missing forecast or interval", () => {
  const points = months => months.map(months => ({months, lowPrice: 10, highPrice: 20}));
  for (const [from, to] of [[0, 3], [3, 6], [6, 12]]) assert.ok(adjacentForecastMonths(from, to));
  for (const [from, to] of [[0, 6], [0, 12], [3, 12], [12, 24]]) assert.ok(!adjacentForecastMonths(from, to));
  for (const valid of [[3], [3, 6], [3, 6, 12]]) assert.ok(hasContinuousBand(points(valid)));
  for (const invalid of [[], [3, 12], [6, 12], [12]]) assert.ok(!hasContinuousBand(points(invalid)));
  const partial = points([3, 6, 12]);
  delete partial[1].lowPrice;
  assert.ok(!hasContinuousBand(partial));
});

test("invalid interval endpoints never replace the valid point forecast", () => {
  const point = data.forecasts[0];
  const result = (low, high) => sanitizeForecast({...data, forecasts: [{...point,
    low_price_manwon: low, high_price_manwon: high, low_return_percent: low, high_return_percent: high
  }]}).forecasts[0];
  for (const pair of [[1, null], [undefined, 2], [2, 1], [NaN, 1], [1, Infinity], ["1", 2]]) {
    assert.deepEqual(result(...pair), point);
  }
  assert.equal(result(1, 1).low_price_manwon, 1);
  assert.equal(result(1, 2).high_price_manwon, 2);
});

test("cached sort values and marker fallback ignore research horizons", async t => {
  const returns = {3: 0, 6: null, 24: 98, 60: 99};
  t.mock.method(globalThis, "fetch", async url => Response.json(url.startsWith("/api/complexes?")
    ? [{complex_id: "test", returns, sort_returns: returns}] : []));
  for (let i = 0; i < 2; i++) {
    const [row] = await readHomes(["test"]);
    assert.deepEqual(row.returns, {3: 0});
    assert.deepEqual(row.sort_returns, {3: 0});
  }
  assert.deepEqual(pickReturn(returns, 60), {months: 3, value: 0});
  assert.equal(pickReturn({24: 98}, 6), null);
});

test("saved comparisons retain compatibility with both account formats", () => {
  const comparisons = months.map(months => ({months}));
  const allowed = comparisons.slice(0, 3);
  assert.deepEqual(publicComparisonProfile({comparisons}), {comparisons: allowed});
  assert.deepEqual(publicComparisonProfile({comparison_lists: comparisons}), {comparison_lists: allowed});
});
